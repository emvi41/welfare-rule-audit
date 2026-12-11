"""정렬 결정(설계도 §7.2 방법 4~7).

우선순위: 사람 확인 > 프로필(기술 열) > 자동 확정 > 미완. Qwen의 답은 후보 중 고른 제안으로만 남고 확정이 아니다
(사람 확인 대기열에 제안과 근거 문장을 붙인다). 한 번 확정하면 그 항목을 쓰는 모든 규칙에 반영된다.

- 자동 확정: 물리명 정확 일치 + 값 근거나 공통코드 근거 하나 더, 그리고 항목이 쓰는 값이 모두 용어 값으로 대응할 때.
  같은 조건을 만족하는 후보가 둘 이상이면 자동 확정하지 않는다.
- 표본 검사: 자동 확정분에서 비율(설정 `sample_rate`, 기본 0.1)만큼 결정적으로 뽑는다(항목 ID의 해시 순).
  사람이 틀렸다고 한 항목은 되돌리고, 검사한 표본의 불일치율이 문턱(설정 `sample_max_mismatch`, 기본 0.05)을 넘으면
  자동 확정을 모두 멈추고 대기열로 돌린다.
- 대기열: 미완 항목 전부. 효과 항목(같은 글자 임시 효과 통합 후보 포함)을 맨 앞에, 그다음 영향(그 항목을 쓰는 결정
  함수 수) 큰 순서.
"""
from __future__ import annotations

import hashlib
import json
import math

from .base import CLOSED, EVIDENCE, STRONG, AlignError, Decision, Item, norm_text
from .candidates import value_map

DEFAULTS = {"sample_rate": 0.1, "sample_max_mismatch": 0.05, "sample_seed": "rk-align"}


def _key(item: Item) -> str:
    return ("code:" if item.side == "code" else "") + item.id


def _identity(item: Item, term: str, dictionary, bundle_terms: dict):
    codes = (dictionary.ir_def(term) or bundle_terms.get(term) or {}).get("codes")
    vals = {str(json.loads(v)) for v in item.used_values}
    if codes is None:
        return {str(json.loads(v)): json.loads(v) for v in sorted(item.used_values)}
    if vals <= {str(c) for c in codes}:
        return {v: v for v in sorted(vals)}
    return None


def _values_for(item, term, given, cands, dictionary, bundle_terms):
    if given is not None:
        return {str(k): v for k, v in given.items()}
    for c in cands:
        if c.term == term and c.values is not None:
            return dict(c.values)
    if item.side == "guide":
        vm, _ = value_map(item, term, dictionary)
        if vm is not None:
            return vm
    return _identity(item, term, dictionary, bundle_terms)


def decide(items: dict, cands: dict, data: dict, dictionary, bundle_terms: dict, impact: dict) -> dict:
    cfg = dict(DEFAULTS, **(data.get("config") or {}))
    human: dict = {}
    for c in data.get("confirm") or ():
        k = c.get("item")
        if not isinstance(k, str):
            raise AlignError(f"확인 항목 없음: {c}")
        human[k] = c
    qwen = data.get("qwen") or {}
    for ev in data.get("evidence") or ():
        if ev.get("kind", "value") not in EVIDENCE:
            raise AlignError(f"근거 종류 {ev.get('kind')!r}")
    out: dict = {}
    autos = []

    def lookup(it):
        return human.get(_key(it)) or human.get(it.id) if it.side == "code" else human.get(it.id)

    pending_same = []
    for (side, tid), it in sorted(items.items()):
        cs = cands.get((side, tid)) or []
        d = Decision(_key(it), "pending", candidates=cs)
        h = lookup(it)
        if h is not None:
            if "same_as" in h:
                pending_same.append((d, it, h))
            elif "status" in h:
                if h["status"] not in CLOSED or h["status"] == "done":
                    raise AlignError(f"{d.item}: 확인 상태는 none·technical·outside 또는 term")
                d.status, d.how = h["status"], "human"
            elif "term" in h:
                vm = _values_for(it, h["term"], h.get("values"), cs, dictionary, bundle_terms)
                if vm is None:
                    raise AlignError(f"{d.item} → {h['term']}: 값 대응이 모자람(쓰인 값 {sorted(it.used_values)})")
                missing = [v for v in it.used_values if str(json.loads(v)) not in vm]
                if missing:
                    raise AlignError(f"{d.item} → {h['term']}: 값 대응 없음 {sorted(missing)}")
                d.status, d.term, d.values, d.how = "done", h["term"], vm, "human"
            else:
                raise AlignError(f"{d.item}: 확인은 term·status·same_as 중 하나")
        elif it.technical:
            d.status, d.how = "technical", "profile"
        elif not it.provisional:
            d.status, d.term, d.how = "done", it.id, "same_id"
        else:
            strong = [c for c in cs if "physical" in c.kinds() and c.kinds() & set(STRONG)]
            ok = []
            for c in strong:
                vm = c.values if c.values is not None else _identity(it, c.term, dictionary, bundle_terms)
                if vm is not None and all(str(json.loads(v)) in vm for v in it.used_values):
                    ok.append((c, vm))
            if len(ok) == 1:
                c, vm = ok[0]
                d.status, d.term, d.values, d.how = "done", c.term, vm, "auto"
                autos.append(d)
            elif len(ok) > 1:
                d.notes.append("자동 확정 후보 둘 이상: " + ", ".join(c.term for c, _ in ok))
        q = qwen.get(d.item) or qwen.get(it.id)
        if q is not None and d.status == "pending":
            pick = q.get("pick")
            if pick == "none" or any(c.term == pick for c in cs):
                d.proposal = {"pick": pick, "reason": q.get("reason", "")}
            else:
                d.notes.append(f"Qwen 선택 {pick!r}는 후보 밖이라 버림")
        out[(side, tid)] = d
    for d, it, h in pending_same:
        other = next((x for (s, t), x in out.items() if x.item in (h["same_as"], "code:" + h["same_as"]) and s == it.side),
                     None)
        if other is None:
            raise AlignError(f"{d.item}: same_as {h['same_as']} 항목 없음")
        d.status, d.term, d.values, d.how = other.status, other.term, other.values, "same_as"
        if d.status == "done":
            vm = _values_for(it, d.term, h.get("values"), [], dictionary, bundle_terms)
            if vm is None:
                raise AlignError(f"{d.item}: same_as {h['same_as']} 값 대응이 모자람")
            d.values = vm
    sample = _sample(autos, data.get("sample_checks") or {}, cfg)
    merge = _merge_candidates(items, out)
    queue = sorted((d for d in out.values() if d.status == "pending"),
                   key=lambda d: (0 if d.item in merge else 1 if _is_effect(items, d) else 2,
                                  -impact.get(d.item, 0), d.item))
    return {"decisions": out, "sample": sample, "queue": [d.item for d in queue]}


def _merge_candidates(items: dict, out: dict) -> set:
    """같은 맥락·같은 글자인 다른 조각의 임시 효과 용어(§7.2 방법 1): 사람이 확인해야 합치므로 대기열 맨 앞에 둔다."""
    eff = [it for it in items.values() if it.side == "guide" and it.provisional and it.effect_contexts and it.text]
    found = set()
    for a in eff:
        for b in eff:
            if a.id >= b.id or norm_text(a.text) != norm_text(b.text) or a.chunk == b.chunk \
                    or not (a.effect_contexts & b.effect_contexts):
                continue
            da, db = out[("guide", a.id)], out[("guide", b.id)]
            if da.how == "same_as" or db.how == "same_as":
                continue
            for d, other in ((da, b), (db, a)):
                if d.status == "pending":
                    d.notes.append(f"통합 후보(같은 글자, 다른 조각): {other.id}")
                    found.add(d.item)
    return found


def _is_effect(items, d) -> bool:
    for it in items.values():
        if _key(it) == d.item:
            return bool(it.effect_contexts)
    return False


def _sample(autos: list, checks: dict, cfg: dict) -> dict:
    n = len(autos)
    k = math.ceil(n * float(cfg["sample_rate"])) if n else 0
    order = sorted(autos, key=lambda d: hashlib.sha256(f"{cfg['sample_seed']}|{d.item}".encode()).hexdigest())
    picked = [d.item for d in order[:k]]
    checked = {i: bool(checks[i]) for i in picked if i in checks}
    bad = [i for i, ok in checked.items() if not ok]
    for d in autos:
        if d.item in checks and not checks[d.item]:
            d.status, d.term, d.values, d.how = "pending", None, None, None
            d.notes.append("표본 검사 불일치로 되돌림")
    rate = len(bad) / len(checked) if checked else 0.0
    halted = bool(checked) and rate > float(cfg["sample_max_mismatch"])
    if halted:
        for d in autos:
            if d.status == "done":
                d.status, d.term, d.values, d.how = "pending", None, None, None
                d.notes.append(f"자동 확정 중지(표본 불일치율 {rate:.3f})")
    return {"auto": [d.item for d in autos], "picked": picked, "checked": len(checked), "mismatch": len(bad),
            "rate": rate, "halted": halted}
