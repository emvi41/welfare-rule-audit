"""개요 트리와 분절(설계도 §8.2 1-1·1-2).

쪽 글을 1단계 장부(`rulekit.guideline.build_ledger`)와 같은 규칙으로 조각내고(표 칸 줄은 표 밖 줄과 합치지 않음),
조각마다 지문 ID·쪽·개요 경로·표지·저신뢰 숫자를 단다. 개요 경로는 번호 체계(프로필 `outline` 패턴)로 만든다.
뺄 것(쪽 번호 등, 프로필 `drop`)은 상태 `뺌`으로 남겨 개수를 센다(§8.2 1-12).
"""
from __future__ import annotations

from ... import guideline as gl
from .base import Fragment, GuideError, S_DROPPED, norm
from .markers import MarkerSet


def _pages(doc: dict) -> list:
    if "pages" in doc:
        pages = doc["pages"]
    elif "text" in doc:
        pages = [{"page": 1, "text": doc["text"]}]
    else:
        raise GuideError(f"문서 {doc.get('id')}: pages 또는 text가 필요함")
    out = []
    for i, p in enumerate(pages, 1):
        if not isinstance(p, dict) or not isinstance(p.get("text"), str):
            raise GuideError(f"문서 {doc.get('id')} 쪽 {i}: text가 필요함")
        row = dict(p, page=int(p.get("page", i)))
        if "_table_lines" not in row and row.get("lines"):   # pages-2 줄 → 표 번호(0부터)
            row["_table_lines"] = [(ln["text"].strip(), ln["table"]) for ln in row["lines"]
                                   if isinstance(ln.get("table"), int) and str(ln.get("text", "")).strip()]
        out.append(row)
    return out


def _unsure_in(text: str, unsure: list) -> list:
    hit = []
    flat = text.replace(" ", "")
    for u in unsure:
        raw = str(u.get("raw") if u.get("raw") is not None else u.get("value", "")).replace(" ", "")
        if raw and raw in flat:
            hit.append({"raw": raw, "why": list(u.get("why") or [])})
    return hit


def fragments(doc: dict, ms: MarkerSet) -> list:
    did = doc.get("id")
    if not did:
        raise GuideError("문서에 id가 필요함")
    pages = _pages(doc)
    led = gl.build_ledger(pages, doc=did)
    unsure = {p["page"]: p.get("unsure_numbers") or [] for p in pages}
    out = []
    stack: list = []                     # (수준, 제목 글)
    n = 0
    for row in led["fragments"]:
        text = row["text"]
        first = text.split("\n", 1)[0]
        if ms.dropped(norm(text)):
            out.append(Fragment(f"{did}#-{len(out) + 1}", row["id"], did, row["page"], row["kind"], text,
                                status=S_DROPPED))
            continue
        n += 1
        lv = ms.level(first)
        if lv is not None:
            while stack and stack[-1][0] >= lv:
                stack.pop()
        section = tuple(t for _, t in stack)
        if lv is not None:
            stack.append((lv, norm(first)[:60]))
        marks = ms.find(norm(text))
        fr = Fragment(f"{did}#{n}", row["id"], did, row["page"], row["kind"], text,
                      outline=tuple(t for _, t in stack), section=section, markers=marks,
                      unsure=_unsure_in(text, unsure.get(row["page"], [])), table=row.get("table"))
        fr.fill = ms.is_fill(marks)
        fr.risk = ms.is_risk(marks)
        out.append(fr)
    return out


__all__ = ["fragments"]
