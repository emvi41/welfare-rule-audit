"""표 → 값 표(설계도 §8.2 1-5).

`pages-2`의 표 칸 격자(`rulekit.guideline.load_document`가 쪽마다 `tables`로 넘김)에서 값 표 초안을 결정적으로 만든다.
표마다 어느 열이 키(용어)이고 어느 열이 값(용어·단위)인지는 판단 답(`answers.tables`)이 정한다. 도구가 검사하는 것:

- 칸 수: 격자의 모든 (행, 열) 자리가 칸 하나로 정확히 한 번 덮인다(합친 칸 포함). 어긋나면 표 칸 수가 원문과 다르다.
- 값 읽기: 키 칸은 용어 영역이 수면 첫 정수, 코드면 사전의 뜻 → 코드(정확히 같은 뜻 하나), 값 칸은 금액 읽기
  (`parse_amount`, "만"·"천원"·쉼표). 읽지 못하는 칸은 사유로 남는다.
- 숫자 신뢰도: 칸 신뢰도가 문턱(설정 `number_conf_min`, 기본 0.9)보다 낮으면 사람이 표를 확인(`confirmations` kind
  `table`)하기 전에는 그 표를 쓰는 규칙이 validated가 되지 못한다.

값 표 ID는 `문서#p쪽.t순번`이다. 규칙은 술어 `ref`로 값 표를 가리키고, 도구가 규칙 `values`에 표를 붙인다.
"""
from __future__ import annotations

import re

from ... import guideline as gl
from ..._vendor import quantities as q
from .base import norm

_INT = re.compile(r"-?\d+")


def table_ids(doc: dict) -> dict:
    """문서의 표 → {값 표 ID: (쪽, 격자)}."""
    out = {}
    for p in doc.get("pages") or ():
        for k, t in enumerate(p.get("tables") or (), 1):
            out[f"{doc['id']}#p{int(p.get('page', 1))}.t{k}"] = (int(p.get("page", 1)), t)
    return out


def _coverage(grid: dict) -> list:
    rows, cols = grid.get("rows"), grid.get("cols")
    if not isinstance(rows, int) or not isinstance(cols, int) or rows < 1 or cols < 1:
        return ["표 크기(rows·cols)가 없음"]
    seen = {}
    for c in grid.get("cells") or ():
        r0, c0 = c.get("row"), c.get("col")
        rs, cs = c.get("rowspan") or 1, c.get("colspan") or 1
        if not isinstance(r0, int) or not isinstance(c0, int):
            return ["칸 위치가 없음"]
        for r in range(r0, r0 + rs):
            for k in range(c0, c0 + cs):
                seen[(r, k)] = seen.get((r, k), 0) + 1
    want = {(r, k) for r in range(rows) for k in range(cols)}
    bad = []
    missing = sorted(want - set(seen))
    extra = sorted(x for x in seen if x not in want)
    twice = sorted(x for x, n in seen.items() if n > 1)
    if missing or extra or twice:
        bad.append(f"표 칸 수가 원문과 다름(빈 자리 {len(missing)}, 밖 {len(extra)}, 겹침 {len(twice)})")
    return bad


def _cell(grid, r, c):
    for x in grid.get("cells") or ():
        r0, c0 = x["row"], x["col"]
        if r0 <= r < r0 + (x.get("rowspan") or 1) and c0 <= c < c0 + (x.get("colspan") or 1):
            return x
    return None


def build(tid: str, page: int, grid: dict, answer: dict, terms, conf_min: float) -> tuple:
    """(값 표 dict 또는 None, 사유 목록, 저신뢰 칸 목록)."""
    bad = list(_coverage(grid))
    keys = answer.get("keys") or []
    val = answer.get("value") or {}
    if not keys or not val.get("term") or not isinstance(val.get("col"), int):
        return None, bad + ["표 답에 keys·value(term·col)가 필요함"], []
    for k in keys:
        if not terms.known(k.get("term", ""), {}) or not isinstance(k.get("col"), int):
            bad.append(f"표 키 {k.get('term')}: 사전에 없거나 열이 없음")
    if not terms.known(val["term"], {}):
        bad.append(f"표 값 용어 {val['term']}가 사전에 없음")
    if bad:
        return None, bad, []
    head = grid.get("header_rows") or 0
    skip = set(answer.get("skip_rows") or ())
    rows, unsure = [], []
    for r in range(head, grid["rows"]):
        if r in skip:
            continue
        row = []
        for k in keys:
            c = _cell(grid, r, k["col"])
            v, why = _key_value(c, k["term"], terms)
            if why:
                bad.append(f"{r}행 {k['col']}열: {why}")
            row.append(v)
        c = _cell(grid, r, val["col"])
        txt = (c or {}).get("text") or ""
        amt = q.parse_amount(txt) if txt else None
        if amt is None:
            bad.append(f"{r}행 {val['col']}열: 값을 읽지 못함({norm(txt) or '빈 칸'})")
        row.append(int(amt) if amt is not None and float(amt).is_integer() else amt)
        for x in [_cell(grid, r, k["col"]) for k in keys] + [c]:
            if x and isinstance(x.get("conf"), (int, float)) and x["conf"] < conf_min:
                unsure.append(f"{r}행 {x['col']}열 신뢰도 {x['conf']:.2f}")
        rows.append(row)
    if not rows:
        bad.append("값 행이 없음")
    if bad:
        return None, bad, unsure
    tbl = {"keys": [k["term"] for k in keys], "value": val["term"], "rows": rows,
           "source": {"table": tid, "page": page}}
    return tbl, [], unsure


def _key_value(cell, tid, terms):
    txt = norm((cell or {}).get("text") or "")
    if not txt:
        return None, "키 칸이 빔"
    dom = terms.defs[tid].domain if tid in terms.defs else None
    if dom in ("int", "decimal", "money"):
        m = _INT.search(txt.replace(",", ""))
        return (int(m.group(0)), None) if m else (None, f"키 {txt}에서 수를 읽지 못함")
    hits = [code for code, meaning in ((terms.entries.get(tid) or {}).get("meanings") or {}).items()
            if norm(meaning) == txt]
    if len(hits) == 1:
        return hits[0], None
    return None, f"키 {txt}의 코드를 정하지 못함(뜻 일치 {len(hits)}개)"


def conf_min(profile: dict) -> float:
    v = profile.get("number_conf_min")
    return float(v) if isinstance(v, (int, float)) else gl.NUMBER_CONF_MIN


def refs(rule: dict) -> set:
    out = set()

    def walk(x):
        if isinstance(x, dict):
            if "ref" in x and "term" in x:
                out.add(x["ref"])
            for v in x.values():
                walk(v)
        elif isinstance(x, list):
            for v in x:
                walk(v)
    walk([rule.get("when"), rule.get("population")])
    return out


def attach(rules: list, built: dict) -> list:
    """규칙 `values`에 가리킨 값 표를 붙인다(이미 있는 values는 답이 적은 것이라 쓰지 않음: 도구 칸)."""
    reasons = []
    for k, r in enumerate(rules, 1):
        if not isinstance(r, dict):
            continue
        if r.get("values"):
            reasons.append(f"규칙 {k}: values는 도구가 다는 칸(값 표는 ref로 가리킴)")
            continue
        vs = {}
        for ref in sorted(refs(r)):
            if ref not in built:
                reasons.append(f"규칙 {k}: 값 표 {ref}가 없음")
            elif built[ref]["table"] is None:
                reasons.append(f"규칙 {k}: 값 표 {ref}가 검증되지 않음")
            else:
                vs[ref] = built[ref]["table"]
                if built[ref]["unsure"] and not built[ref]["confirmed"]:
                    reasons.append(f"규칙 {k}: 값 표 {ref} 숫자 신뢰도 낮음({', '.join(built[ref]['unsure'])})")
        if vs:
            r["values"] = vs
    return reasons


__all__ = ["table_ids", "build", "attach", "refs", "conf_min"]
