"""정렬 결과를 IR 묶음에 반영한다(설계도 §7.2 3단계 술어 정렬, 방법 7).

- 코드 쪽: 확정된 미정 식별자를 표준 용어로 바꾸고 값을 대응표로 옮긴다(효과·조건·상태 경로·상태 읽기 모두).
- 지침 쪽: 술어에만 쓰인 임시 용어가 확정되면 표준 용어로 바꾼다. 표준 용어 술어의 값이 코드가 아니라 뜻 글자이면
  (예: "중증") 그 용어 값 뜻과 정확히 같은 코드 하나로 바꾼다. 효과로 쓰인 임시 용어는 그대로 두고 짝으로 잇는다.
- 정해지지 않은 술어는 추측으로 맞추지 않고 opaque 원자로 남긴다(사유: 용어 미정 / 공통코드 뜻 없음).

바꾸지 않은 조건 부분은 새로 만들지 않고 입력의 객체를 그대로 쓴다(전체 규모 메모리, §20.30). 이 층과 뒤 단계는
묶음의 조건 객체를 제자리에서 고치지 않는다(바꿀 때는 새 객체를 만든다).
"""
from __future__ import annotations

import copy
import json

from ..ir import canon_json
from .base import R_NO_MEANING, R_TERM_OPEN


def _opaque(p: dict, side: str, reason: str, label: str) -> dict:
    v = p.get("value")
    text = f"{label} {p.get('op')}" + (f" {json.dumps(v, ensure_ascii=False)}" if v is not None else "")
    # 위치 = 정렬 항목: 같은 미정 용어의 같은 술어는 어느 규칙에서나 같은 원자다
    return {"opaque": True, "kind": "unknown", "text": text, "reason": reason, "side": side,
            "site": f"align:{side}:{label}"}


def _map_value(v, vm: dict):
    if isinstance(v, list):
        out = []
        for x in v:
            y = _map_value(x, vm)
            if y is _MISS:
                return _MISS
            out.append(y)
        return out
    if v is None:
        return v
    return vm.get(str(v), _MISS) if vm else v


_MISS = object()


class Rewriter:
    def __init__(self, items: dict, decisions: dict, code_map: dict, dictionary, bundle_terms: dict):
        self.items, self.dec, self.code_map, self.dic, self.terms = items, decisions, code_map, dictionary, bundle_terms
        self.guide_pred = {}
        for (side, tid), d in decisions.items():
            it = items[(side, tid)]
            if side == "guide" and it.provisional and not it.effect_contexts and d.status == "done":
                self.guide_pred[tid] = (d.term, d.values or {})
        self.added_terms: set = set()

    # 조건 하나 다시 쓰기
    def cond(self, x, side):
        """조건 다시 쓰기. 바뀐 곳이 없으면 입력 객체를 그대로 돌려준다."""
        if isinstance(x, list):
            out = [self.cond(v, side) for v in x]
            return x if all(a is b for a, b in zip(out, x)) else out
        if not isinstance(x, dict):
            return x
        if isinstance(x.get("term"), str) and "op" in x:
            return self.pred(x, side)
        out = {k: self.cond(v, side) for k, v in x.items()}
        return x if all(out[k] is v for k, v in x.items()) else out

    def pred(self, p: dict, side: str):
        tid = p["term"]
        it = self.items.get((side, tid))
        if side == "code" and tid in self.code_map:
            return self._renamed(p, side, *self.code_map[tid], label=it.column or tid)
        if side == "guide" and tid in self.guide_pred:
            return self._renamed(p, side, *self.guide_pred[tid], label=it.text or tid)
        if it is not None and it.provisional and not it.effect_contexts:
            return _opaque(p, side, R_TERM_OPEN, (it.text if side == "guide" else it.column) or tid)
        if side == "guide":
            return self._labels(p)
        return p

    def _renamed(self, p, side, term, vm, label):
        q = dict(p, term=term)
        self.added_terms.add(term)
        if "value" in p:
            v = _map_value(p["value"], vm)
            if v is _MISS:
                return _opaque(p, side, R_NO_MEANING, label)
            q["value"] = v
        return self._labels(q) if side == "guide" else q

    def _labels(self, p: dict):
        """지침 술어 값이 용어 값의 뜻 글자면 코드로 바꾼다."""
        tdef = self.dic.ir_def(p["term"]) or self.terms.get(p["term"]) or {}
        codes = tdef.get("codes")
        if not codes or "value" not in p:
            return p
        codes = {str(c) for c in codes}
        vals = p["value"] if isinstance(p["value"], list) else [p["value"]]
        out, same = [], True
        for v in vals:
            if str(v) in codes:
                out.append(v)
                continue
            c = self.dic.code_of_label(p["term"], str(v))
            if c is None:
                return _opaque(p, "guide", R_NO_MEANING, p["term"])
            out.append(c)
            same = False
        if same:
            return p
        return dict(p, value=out if isinstance(p["value"], list) else out[0])

    def effects(self, effs: list, side: str) -> list:
        out = []
        for e in effs or ():
            e = dict(e)
            if side == "code" and isinstance(e.get("term"), str) and e["term"] in self.code_map:
                term, vm = self.code_map[e["term"]]
                self.added_terms.add(term)
                if "value" in e:
                    e["value"] = vm.get(str(e["value"]), e["value"])
                e["term"] = term
            if "when" in e:
                e["when"] = self.cond(e["when"], side)
            out.append(e)
        return out

    def bundle(self, b: dict) -> dict:
        # 규칙·경로·읽기는 아래에서 바깥 객체를 새로 만든다(바뀌지 않은 조건은 입력과 같은 객체). 나머지는 복사한다.
        b = {k: (v if k in ("rules", "paths", "reads") else copy.deepcopy(v)) for k, v in b.items()}
        rules = []
        for r in b.get("rules") or ():
            side = r.get("side")
            r = dict(r)
            for k in ("when", "population"):
                if k in r:
                    r[k] = self.cond(r[k], side)
            r["then"] = self.effects(r.get("then"), side)
            rules.append(r)
        b["rules"] = rules
        paths = []
        for p in b.get("paths") or ():
            p = dict(p)
            if p.get("column") in self.code_map:
                term, vm = self.code_map[p["column"]]
                p["column"] = term
                p["values"] = [vm.get(str(v), v) for v in p.get("values") or ()]
                self.added_terms.add(term)
            if "cond" in p:
                p["cond"] = self.cond(p["cond"], "code")
            paths.append(p)
        if paths:
            b["paths"] = paths
        reads = []
        for r in b.get("reads") or ():
            r = dict(r)
            if r.get("term") in self.code_map:
                term, vm = self.code_map[r["term"]]
                r["term"] = term
                if "value" in r:
                    r["value"] = _map_value(r["value"], vm) if _map_value(r["value"], vm) is not _MISS else r["value"]
            if "pred" in r:
                r["pred"] = self.cond(r["pred"], "code")
            reads.append(r)
        if reads:
            b["reads"] = reads
        have = {t["id"] for t in b.get("terms") or ()}
        for t in sorted(self.added_terms - have):
            d = self.dic.ir_def(t)
            if d is not None:
                b.setdefault("terms", []).append(d)
        b["terms"] = sorted(b.get("terms") or (), key=lambda t: t["id"])
        return b


def canon(x) -> str:
    return canon_json(x)
