"""정렬 항목 모으기(설계도 §7.2 대상): 수요 기반이다.

- 효과 항목: 같은 맥락 지침 규칙의 효과 용어 전부(결정 함수에 들어가는 규칙만, §7.2 "보류를 거는 항목")와 같은 맥락
  코드의 효과 지점 전부(코드 규칙의 효과, 상태 쓰기 경로의 열, 코드층이 따로 넘긴 효과 지점 `points`).
- 술어 항목: 규칙 조건(`when`·`population`)에 쓰인 미정 용어. 표준 용어로 이미 적힌 술어는 항목이 아니다.
- 그 밖의 식별자는 색인에만 남고 정렬 대기열에 오르지 않는다.
"""
from __future__ import annotations

from ..e2e import norm_name
from ..ir import canon_json
from .base import AlignError, Item, ctx_id

NOT_COMPARED = ("MANUAL", "EXTERNAL", "INFO")
EFFECT_KEYS = ("then",)


def walk_preds(x):
    """조건 JSON의 술어(`term`을 가진 객체)를 차례로 낸다."""
    if isinstance(x, list):
        for v in x:
            yield from walk_preds(v)
    elif isinstance(x, dict):
        if isinstance(x.get("term"), str) and "op" in x:
            yield x
        for k, v in x.items():
            if k != "term":
                yield from walk_preds(v)


def decides(rule: dict) -> bool:
    """결정 함수에 들어가는 규칙인가(정의 규칙·수동·외부·안내 제외)."""
    return rule.get("kind") != "DEFINITION" and rule.get("target") not in NOT_COMPARED


def collect(bundle: dict, data: dict, dictionary) -> dict:
    meta = data.get("items") or {}
    tech_cols = {norm_name(c) for c in ((data.get("profile") or {}).get("technical") or ())}
    items: dict = {}

    def get(tid, side):
        key = (side, tid)
        it = items.get(key)
        if it is None:
            m = meta.get(tid) or {}
            if m and m.get("side", side) != side:
                m = {}
            col = m.get("column")
            it = Item(id=tid, side=side, provisional=bool(m) and m.get("provisional", True),
                      text=m.get("text"), chunk=m.get("chunk"), column=col,
                      values={str(k): v for k, v in (m.get("values") or {}).items()},
                      technical=bool(m.get("technical")) or (col is not None and norm_name(col) in tech_cols))
            items[key] = it
        return it

    for tid, m in meta.items():
        if m.get("side") not in ("guide", "code"):
            raise AlignError(f"정렬 항목 {tid}: side는 guide·code")
    for r in bundle.get("rules") or ():
        side = r.get("side")
        if side not in ("guide", "code"):
            continue
        c = ctx_id(r.get("context"))
        if decides(r):
            for e in r.get("then") or ():
                if isinstance(e.get("term"), str):
                    it = get(e["term"], side)
                    it.effect_contexts.add(c)
                    if "value" in e:
                        it.used_values.add(canon_json(e["value"]))
        for k in ("when", "population"):
            for p in walk_preds(r.get(k)):
                it = get(p["term"], side)
                it.pred = True
                for v in (p["value"] if isinstance(p.get("value"), list) else [p.get("value")]):
                    if v is not None:
                        it.used_values.add(canon_json(v))
    for p in bundle.get("paths") or ():
        if isinstance(p.get("column"), str):
            get(p["column"], "code").effect_contexts.add(ctx_id(p.get("context")))
    for pt in data.get("points") or ():
        it = get(pt["term"], "code")
        it.effect_contexts.add(ctx_id(pt.get("context")))
        if pt.get("column") and it.column is None:
            it.column = pt["column"]
            it.technical = it.technical or norm_name(pt["column"]) in tech_cols
        if pt.get("technical"):
            it.technical = True
    for (side, tid), it in items.items():
        if it.provisional and dictionary.has(tid):
            raise AlignError(f"임시 용어 {tid}가 사전의 표준 용어 ID와 같다")
    return items
