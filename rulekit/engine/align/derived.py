"""파생 개념 정의 비교(설계도 §7.3, §10.2 3-8).

정의는 `kind: DEFINITION` 규칙이다(효과 `compute`의 `expr` 또는 `assign`의 `value`). 정의 규칙은 결정 함수에 넣지
않고 여기서 따로 비교한다.
- 양쪽 정의가 다 있으면 정의끼리 비교한다. 정규형(교환 연산 인자 정렬, 정렬된 용어 ID)이 같으면 "일치", 다르면
  "정의 다름"(불일치, §10.4)이고 다른 인자를 근거에 적는다. 그 용어를 같은 ID로 비교한 결정 함수에는 경고
  "정의 다름(용어)"를 붙여 경고 없는 일치로 세지 않는다. [한계] 두 정의를 각자 펼쳐 다시 판정하는 일은 날짜 함수처럼
  상자 대수로 풀 수 없는 정의가 많아 하지 않는다. 그래서 정의가 다르면 결정 함수 판정은 같은 ID 비교 결과에 경고를
  붙인 것이고, 정의 다름 판정이 따로 나온다.
- 한쪽만 있으면 펼치지 않고 같은 ID로 비교하며, 그 용어를 쓴 결정 함수에 경고 "정의 미대조(용어)"를 붙인다.
"""
from __future__ import annotations

import json

from .. import formula as fm
from ..ir import canon_json

V_DEF_DIFF = "정의 다름"
V_MATCH = "일치"
W_DEF_DIFF = "정의 다름({})"
W_DEF_ONE = "정의 미대조({})"


def split(bundle: dict):
    """(정의 규칙을 뺀 묶음, {(쪽, 용어): (규칙 ID, 정의 식)})."""
    defs, rules = {}, []
    for r in bundle.get("rules") or ():
        if r.get("kind") != "DEFINITION":
            rules.append(r)
            continue
        for e in r.get("then") or ():
            if isinstance(e.get("term"), str):
                expr = e.get("expr") if "expr" in e else e.get("value")
                key = (r.get("side"), e["term"])
                if key in defs:
                    raise ValueError(f"{key[0]} 쪽 {key[1]} 정의가 둘")
                defs[key] = (r.get("id"), expr)
    return dict(bundle, rules=rules), defs


def _norm(e):
    try:
        return fm.normalize(e)
    except fm.FormulaError:
        pass
    if isinstance(e, dict) and "op" in e:
        args = [_norm(a) for a in e.get("args") or ()]
        if e["op"] in fm.COMMUTATIVE:
            args = sorted(args, key=canon_json)
        return dict(e, args=args)
    return e


def _diff(a, b, path="") -> list:
    if canon_json(a) == canon_json(b):
        return []
    if isinstance(a, dict) and isinstance(b, dict) and "op" in a and a.get("op") == b.get("op") \
            and len(a.get("args") or ()) == len(b.get("args") or ()):
        out = []
        for i, (x, y) in enumerate(zip(a["args"], b["args"])):
            out += _diff(x, y, f"{path}{a['op']}.{i + 1}/")
        return out
    show = lambda v: json.dumps(v, ensure_ascii=False, default=str)   # noqa: E731
    return [f"{path or '식'}: 지침 {show(a)} ↔ 코드 {show(b)}"]


def compare(defs: dict) -> tuple[list, dict]:
    """(정의 판정 목록, 용어 → 경고)."""
    out, warn = [], {}
    for term in sorted({t for _, t in defs}):
        g, c = defs.get(("guide", term)), defs.get(("code", term))
        if g is None or c is None:
            warn[term] = W_DEF_ONE.format(term)
            continue
        na, nb = _norm(g[1]), _norm(c[1])
        d = _diff(na, nb)
        if not d:
            out.append({"function": f"def:{term}", "verdict": V_MATCH, "subtypes": [], "warnings": [],
                        "notes": [f"지침 {g[0]} ↔ 코드 {c[0]}"]})
        else:
            out.append({"function": f"def:{term}", "verdict": V_DEF_DIFF, "subtypes": [], "warnings": [],
                        "notes": [f"지침 {g[0]} ↔ 코드 {c[0]}"] + d})
            warn[term] = W_DEF_DIFF.format(term)
    return out, warn
