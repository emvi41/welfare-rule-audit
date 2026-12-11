"""통합(설계도 §8.2 1-10)과 규칙군(1-11).

통합은 `proof: exact`이고 위치로 정한 원자가 없는 규칙끼리, 규칙 정규형 해시가 같을 때만 한다(`normal.merge_equivalent`,
코드 쪽 §9.8과 같은 함수). 대표는 가장 작은 ID이고, 합친 규칙을 가리키던 연결은 대표로 바꾼다. 근거(조각)는 합친다.
"""
from __future__ import annotations

from .. import normal
from ..ir import Rule


def merge(rules: list, tdefs: dict) -> tuple:
    objs = [Rule.from_dict(r) for r in rules]
    m = normal.merge_equivalent(objs, tdefs)
    rep = {}
    groups = []
    for g in m.merged:
        if len(g.members) < 2:
            continue
        head = g.rule.id
        groups.append(sorted(g.members))
        for x in g.members:
            rep[x] = head
    by_id = {r["id"]: r for r in rules}
    out = []
    for r in rules:
        if rep.get(r["id"], r["id"]) != r["id"]:
            continue
        r = dict(r)
        if r["id"] in rep:
            ev = [by_id[x]["evidence"] for x in sorted(x for x in rep if rep[x] == r["id"])]
            r["evidence"] = dict(ev[0], also=[e["fragment"] for e in ev[1:]])
        for k in ("exception_of", "overrides"):
            if r.get(k):
                r[k] = sorted({rep.get(x, x) for x in r[k]})
        out.append(r)
    return out, groups


def groups(rules: list, seq_outline: dict) -> list:
    """규칙군: 개요 트리 맨 위 제목 1차, 효과 용어·단계·사업 2차."""
    acc: dict = {}
    for r in rules:
        ol = seq_outline.get(r["evidence"]["seq"]) or ()
        top = ol[0] if ol else ""
        ctx = r.get("context") or {}
        for e in r.get("then") or ():
            key = (top, f"{e.get('term')}@{ctx.get('stage')}", ctx.get("program") or "")
            acc.setdefault(key, []).append(r["id"])
    return [{"outline": k[0], "effect": k[1], "program": k[2], "rules": sorted(set(v))} for k, v in sorted(acc.items())]


__all__ = ["merge", "groups"]
