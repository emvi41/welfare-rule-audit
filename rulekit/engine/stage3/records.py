"""판정 기록(설계도 §10.5): 판정 한 건 + 근거.

- 지침 근거: 규칙 ID, 문서·쪽·조각·인용(1단계가 규칙 `evidence`에 남긴 것), 효과 종류·역할·대상 구분
- 코드 근거: 규칙 ID, 진입점, 맥락(사업·단계), 진입점 → 효과 경로(걸음마다 파일:줄, 끝 문장 위치). 경로는 2단계
  (`codeside`)가 규칙 밖 장부로 넘긴 것(`evidence`), 규칙에 `evidence`가 있으면 그것
- 판정: 판정 유형·하위 유형·경고·제외 영역·증명/표본·반례(구체 가구)·근거 메모·값 효과의 진입점 판정

판정에 든 규칙은 `Pipeline.members()`가 판정과 같은 열쇠·짝으로 준다. 규칙에 없는 근거는 지어내지 않고 비워 둔다.
"""
from __future__ import annotations

from .. import decision as dc
from .base import CATEGORIES, classify, label

_GUIDE_EV = ("doc", "page", "fragment", "seq", "quote", "also")


def _guide(rule: dict) -> dict:
    ev = rule.get("evidence") or {}
    d = {"rule": rule["id"], "kind": rule.get("kind"), "role": rule.get("role")}
    tgt = rule.get("target")
    if isinstance(tgt, dict) and tgt.get("value"):
        d["target"] = tgt["value"]
    for k in _GUIDE_EV:
        if ev.get(k) not in (None, "", []):
            d[k] = ev[k]
    return d


def _code(rule, code_ev: dict) -> dict:
    data = rule.data or {}
    d = {"rule": rule.id, "entry": dc.entry_of(rule), "kind": rule.kind, "role": rule.role}
    ctx = data.get("context") or {}
    if ctx:
        d["context"] = {k: v for k, v in ctx.items() if v is not None}
    ev = data.get("evidence") or code_ev.get(rule.id)
    if ev:
        d["evidence"] = ev
    return d


def make(outputs: list, members: dict, rules: dict, code_ev: dict | None = None) -> list:
    """outputs: 판정 목록(`pipeline` 출력 모양), members: 판정 이름 → {guide, code} 규칙 ID, rules: 규칙 ID → `Rule`,
    code_ev: 코드 규칙 ID → 경로 근거 목록(2단계 장부, 없으면 비움).
    돌려줌: 구분 순서·판정 이름 순으로 정렬한 기록 목록. 같은 이름이 둘 이상이면(합침·정의 비교 등) 순번을 붙인다."""
    order = {c: i for i, c in enumerate(CATEGORIES)}
    code_ev = code_ev or {}
    recs = []
    for o in outputs:
        name = o.get("function") or ""
        m = members.get(name) or {}
        r = {"function": name, "category": classify(o), "label": label(o), "verdict": o.get("verdict"),
             "proof": o.get("proof") or "exact"}
        for k in ("subtypes", "warnings", "excluded", "notes", "counterexamples", "findings"):
            if o.get(k):
                r[k] = list(o[k])
        if "counterexample_ok" in o:
            r["counterexample_ok"] = o["counterexample_ok"]
        if isinstance(o.get("value"), dict) and o.get("verdict") is not None:
            r["entries"] = o["value"]
        g = [_guide(rules[x].data) for x in m.get("guide") or () if x in rules and isinstance(rules[x].data, dict)]
        c = [_code(rules[x], code_ev) for x in m.get("code") or () if x in rules]
        if g:
            r["guide"] = g
        if c:
            r["code"] = c
        recs.append(r)
    recs.sort(key=lambda r: (order.get(r["category"], len(order)), r["function"]))
    seen: dict = {}
    for r in recs:
        n = seen.get(r["function"], 0) + 1
        seen[r["function"]] = n
        r["id"] = f"{r['function']}" if n == 1 else f"{r['function']}#{n}"
    return recs


__all__ = ["make"]
