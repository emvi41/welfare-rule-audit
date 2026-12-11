"""효과 정렬과 짝(설계도 §7.2 1·2단계, §10.2 3-0·3-2).

결과:
- `code_map`: 코드 항목(용어 ID) → (표준 용어, 값 대응). 코드 규칙·경로·읽기를 표준 용어로 다시 쓴다.
- `pairs`: 지침 임시 효과 (용어, 값) ↔ 코드 효과 (용어, 값)과 그 효과 지점의 경로. 다른 장의 임시 효과가 같은 코드
  효과로 확정되면 짝이 여럿 생기고 `pipeline`이 한 함수로 다시 묶는다(3-0).
- `align`: 맥락 → 항목 → 상태. 지침 효과는 용어 ID 그대로, 코드 효과 지점은 `code:` + 용어 ID로 적는다.
  표준 용어로 적힌 지침 효과는 용어 ID가 곧 정렬이다(같은 맥락에 코드 효과 지점이 없으면 미구현 후보이지 미정렬이
  아니다). 코드 효과 지점은 같은 맥락의 지침 효과와 맞거나 "없음"·"기술"·"범위 밖"으로 닫혀야 끝난다.
"""
from __future__ import annotations

import json

from .base import CLOSED


def build(items: dict, decisions: dict, bundle: dict) -> dict:
    code_map = {}
    for (side, tid), d in decisions.items():
        it = items[(side, tid)]
        if side == "code" and it.provisional and d.status == "done":
            code_map[tid] = (d.term, d.values or {})

    def code_term(t):
        return code_map[t][0] if t in code_map else t

    guide_target = {}                    # 지침 임시 효과 → (코드 용어, 값 대응)
    for (side, tid), d in decisions.items():
        it = items[(side, tid)]
        if side == "guide" and it.provisional and it.effect_contexts and d.status == "done":
            guide_target[tid] = (d.term, d.values or {})
    pairs = []
    for tid, (term, vm) in sorted(guide_target.items()):
        it = items[("guide", tid)]
        for vj in sorted(it.used_values):
            v = json.loads(vj)
            cv = vm.get(str(v), v)
            paths = [p["id"] for p in bundle.get("paths") or () if code_term(p.get("column")) == term]
            pairs.append({"guide": {"term": tid, "value": v}, "code": {"term": term, "value": cv, "paths": paths}})
    contexts: dict = {}
    for (side, tid), it in items.items():
        for c in it.effect_contexts:
            ent = contexts.setdefault(c, {"guide": set(), "code": set()})
            ent[side].add(tid)
    align: dict = {}
    for c, ent in sorted(contexts.items()):
        m: dict = {}
        g_terms = set()
        for tid in sorted(ent["guide"]):
            it, d = items[("guide", tid)], decisions[("guide", tid)]
            if it.provisional:
                m[tid] = d.status if d.status in CLOSED else "pending"
                if d.status == "done":
                    g_terms.add(d.term)
            else:
                g_terms.add(tid)
                if d.how == "human" and d.status in CLOSED:
                    m[tid] = d.status
        for tid in sorted(ent["code"]):
            it, d = items[("code", tid)], decisions[("code", tid)]
            term = code_term(tid)
            key = "code:" + term
            if term in g_terms and d.status == "done":
                m[key] = "done"
            elif d.how in ("human", "profile") and d.status in CLOSED and d.status != "done":
                m[key] = d.status
            else:
                m[key] = "pending"
        for tid in sorted(ent["guide"]):
            it = items[("guide", tid)]
            if not it.provisional and tid not in m and any(code_term(t) == tid for t in ent["code"]):
                m[tid] = "done"
        if m:
            align[c] = m
    return {"code_map": code_map, "pairs": pairs, "align": align}
