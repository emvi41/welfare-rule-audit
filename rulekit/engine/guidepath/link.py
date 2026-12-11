"""예외·특칙·참조 연결(설계도 §8.2 1-9), 두 회차 연결 대조(1-9b), 연결 검증.

결정적으로 정하는 연결:
- `exception_of`: EXCEPTION 규칙의 부모는 같은 조각에서 같은 효과·같은 맥락의 GRANT·EXCLUDE가 하나일 때 그것,
  없으면 같은 개요의 앞 조각(형제 조각과 그 개요의 제목 조각)을 가까운 것부터 보며 그런 규칙이 하나인 첫 조각의 것. 여럿이거나 없으면 답(`links`)이
  정하고, 답도 없으면 사람 확인.
- `overrides`: 다른 문서의 같은 값 효과(SET)·같은 맥락·같은 조건 규칙이 값이 다르면 문서 등록부 우선순위(같으면
  시행일)가 높은 쪽이 낮은 쪽을 대체한다(§8.1 고시 값 대체). 우선순위·시행일이 같거나, 같은 문서 안이거나, 결정 효과
  값이 다르면 지침 내부 모순 후보다. 좁은 대상의 특칙 대체는 답(`links`)으로 단다.
- `depends_on`: 값 규칙(SET)은 같은 맥락의 자격 효과(ELIGIBILITY 결정)가 하나면 그것에 기대고, 여럿이면 답이 정하며,
  답이 없으면 사람 확인.
- `extends`는 답으로만 단다.
"""
from __future__ import annotations

import json

from .. import normal
from ..ir import Rule
from .check import _for_compare

LINK_KEYS = ("exception_of", "overrides", "extends", "depends_on")


def _ctx(r):
    c = r.get("context") or {}
    return (c.get("program"), c.get("stage"))


def _effects(r):
    return sorted(json.dumps({k: e.get(k) for k in ("type", "term", "value", "to")}, sort_keys=True)
                  for e in r.get("then") or ())


def _effect_terms(r):
    return sorted({(e.get("type"), e.get("term")) for e in r.get("then") or ()})


class World:
    """한 회차 관점의 규칙 전체(1-9b는 회차마다 World를 하나씩 만든다)."""

    def __init__(self, frags, rules_of, docs, terms, answers, rnd):
        self.frags = frags                      # 조각 순서
        self.rules_of = rules_of                # seq → [규칙 dict(id 포함)]
        self.docs = docs
        self.terms = terms
        self.answers = answers
        self.rnd = rnd
        self.by_id = {r["id"]: (fr, r) for fr in frags for r in rules_of.get(fr.seq, ())}
        self.reasons: dict = {}                 # seq → [사유]
        self.contradictions: list = []

    def _bad(self, fr, msg):
        self.reasons.setdefault(fr.seq, []).append(msg)

    def _ref(self, fr, ref) -> str | None:
        seq = None
        for g in self.frags:
            if (ref.get("fid") and g.id == ref["fid"]) or (ref.get("fragment") is not None
                                                           and g.quote() == " ".join(ref["fragment"].split())):
                seq = g.seq
                break
        if seq is None:
            return None
        rs = self.rules_of.get(seq) or []
        k = ref.get("rule", 1)
        return rs[k - 1]["id"] if isinstance(k, int) and 1 <= k <= len(rs) else None

    def apply(self):
        for fr in self.frags:
            for a in self.answers.links(fr, self.rnd):
                rs = self.rules_of.get(fr.seq) or []
                k = a.get("rule", 1)
                if not (isinstance(k, int) and 1 <= k <= len(rs)):
                    self._bad(fr, f"연결 답의 규칙 순번 {k}가 없음")
                    continue
                r = rs[k - 1]
                for key in ("exception_of", "overrides"):
                    if key in a:
                        ids = [self._ref(fr, x) for x in a[key]]
                        if None in ids:
                            self._bad(fr, f"연결 답 {key}의 대상 규칙을 찾지 못함")
                        else:
                            r[key] = ids
                            if key == "overrides":
                                r["specificity"] = "special"
                if "extends" in a:
                    r["extends"] = a["extends"]
                if "depends_on" in a:
                    r["depends_on"] = a["depends_on"]
        self._exceptions()
        self._overrides()
        self._depends()

    def _exceptions(self):
        for i, fr in enumerate(self.frags):
            for r in self.rules_of.get(fr.seq) or ():
                if r.get("role") != "EXCEPTION" or r.get("exception_of"):
                    continue
                pool = [fr] + [g for g in reversed(self.frags[:i]) if g.doc == fr.doc and fr.section in (g.section, g.outline)]
                found = None
                for g in pool:
                    cands = [p for p in self.rules_of.get(g.seq) or ()
                             if p is not r and p.get("role") in ("GRANT", "EXCLUDE")
                             and _effects(p) == _effects(r) and _ctx(p) == _ctx(r)]
                    if len(cands) == 1:
                        found = cands[0]
                        break
                    if len(cands) > 1:
                        self._bad(fr, f"예외 부모 후보가 여럿({len(cands)})")
                        found = False
                        break
                if found:
                    r["exception_of"] = [found["id"]]
                elif found is None:
                    self._bad(fr, "예외 부모를 찾지 못함")

    def _prio(self, fr):
        d = self.docs.get(fr.doc) or {}
        return (d.get("priority", 0), d.get("effective") or "")

    def _cond_hash(self, r):
        d = _for_compare(r, 0)
        for k in ("then", "overrides", "specificity", "depends_on"):
            d.pop(k, None)
        d["then"] = []
        return normal.rule_canonical(Rule.from_dict(d), self.terms).hash

    def _overrides(self):
        items = [(fr, r) for fr in self.frags for r in self.rules_of.get(fr.seq) or () if r.get("role") != "EXCEPTION"]
        for i, (fa, a) in enumerate(items):
            for fb, b in items[i + 1:]:
                if a.get("role") != b.get("role") or _ctx(a) != _ctx(b) or _effect_terms(a) != _effect_terms(b):
                    continue
                if a.get("kind") != b.get("kind"):
                    continue
                if self._cond_hash(a) != self._cond_hash(b):
                    continue
                if _effects(a) == _effects(b):
                    continue
                if a.get("role") != "SET" or fa.doc == fb.doc:
                    # 같은 조건에 다른 결정 값, 또는 한 문서 안의 같은 조건 다른 값: 지침 내부 모순 후보(1-10)
                    self.contradictions.append([a["id"], b["id"]])
                    continue
                pa, pb = self._prio(fa), self._prio(fb)
                if pa == pb:
                    self.contradictions.append([a["id"], b["id"]])
                    continue
                hi, lo = (a, b) if pa > pb else (b, a)
                hi["overrides"] = sorted(set(hi.get("overrides") or []) | {lo["id"]})
                hi["specificity"] = "special"

    def _depends(self):
        elig = {}
        for fr in self.frags:
            for r in self.rules_of.get(fr.seq) or ():
                if r.get("kind") == "ELIGIBILITY":
                    for e in r.get("then") or ():
                        if e.get("type") == "decide":
                            elig.setdefault(_ctx(r), set()).add(e.get("term"))
        for fr in self.frags:
            for r in self.rules_of.get(fr.seq) or ():
                if r.get("role") != "SET" or r.get("depends_on"):
                    continue
                c = sorted(elig.get(_ctx(r), ()))
                if len(c) == 1:
                    r["depends_on"] = {"term": c[0], "kind": "ELIGIBILITY"}
                elif len(c) > 1:
                    self._bad(fr, f"값 규칙의 자격 효과 후보가 여럿({', '.join(c)})")

    def validate(self, groups: set):
        """연결 검증(1-9b 뒤)."""
        for fr in self.frags:
            for r in self.rules_of.get(fr.seq) or ():
                exc = r.get("exception_of")
                if exc and r.get("role") != "EXCEPTION":     # EXCEPTION인데 부모가 없는 것은 _exceptions가 이미 적음
                    self._bad(fr, "exception_of는 EXCEPTION에만 있음")
                for p in exc or ():
                    if p not in self.by_id:
                        self._bad(fr, f"예외 부모 {p}가 없음")
                for o in r.get("overrides") or ():
                    if o not in self.by_id:
                        self._bad(fr, f"대체 대상 {o}가 없음")
                        continue
                    t = self.by_id[o][1]
                    if t.get("role") != r.get("role") or _effect_terms(t) != _effect_terms(r) or _ctx(t) != _ctx(r):
                        self._bad(fr, f"overrides는 같은 효과·같은 역할 사이에만 있음({o})")
                ext = r.get("extends")
                if ext is not None and (r.get("role") != "GRANT" or ext not in groups):
                    self._bad(fr, f"extends는 확인된 closed_group을 가리키는 GRANT에만 있음({ext})")

    def shape(self, seq) -> list:
        """1-9b 비교용: 조각 규칙마다 (규칙 모양, 연결 대상 모양) 목록."""
        out = []
        for r in self.rules_of.get(seq) or ():
            links = {}
            for k in ("exception_of", "overrides"):
                links[k] = sorted(self._shape_of(x) for x in r.get(k) or ())
            links["extends"] = r.get("extends") is not None
            links["depends_on"] = r.get("depends_on")
            out.append(json.dumps([self._shape_of(r["id"]), links], sort_keys=True, ensure_ascii=False))
        return sorted(out)

    def _shape_of(self, rid):
        fr, r = self.by_id[rid]
        d = _for_compare(r, 0)
        for k in LINK_KEYS + ("specificity",):
            d.pop(k, None)
        return [fr.seq, normal.rule_canonical(Rule.from_dict(d), self.terms).hash]


__all__ = ["World", "LINK_KEYS"]
