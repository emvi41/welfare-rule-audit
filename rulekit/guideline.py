"""Stage 1 ledger: every piece of the guideline text, its markers, and whether it was closed.

The tool cuts the extracted text (text layer, OCR or a person's transcription) into fragments and finds
the markers in each one: quantities, comparison words, exception words, modal words, references.
Qwen reads fragments, not pages, and writes one assignment per fragment:

  {"fragment": "p0077.3fa2c1", "class": "rule", "rules": ["G-..."],
   "markers": {"m1": "G-...:atoms[0].value", "m2": "explained: 예시 금액", "m3": "ref:p0081.9be01d"}}
  {"fragment": "p0077.b51e07", "class": "non_rule", "reason": "장 제목"}

class is rule | definition | reference | non_rule. The stage is complete only when
  - every fragment is closed and every marker is attached to a rule field, explained, or (references)
    resolved; a non_rule fragment that carries quantities, comparison or exception words explains each one;
  - every page's text is accounted for: the fragments hold exactly the page's characters, and the page's
    characters equal what the extractor measured independently (local-ocr: measured_chars + ocr_chars);
  - no page is missing, blank, unmeasured, or anything but 'pass' at the OCR quality gate unless a person
    confirmed that page (confirm_page), for the page text as it is now;
  - the document's page count is known (local-ocr pages-1 carries the PDF page tree's count; other input
    needs --page-count) and every page from 1 to that count is in the ledger.

The extractor's counts (measured_chars, ocr_chars, chars, quality) are read only from local-ocr's pages-1
contract: any other JSON is a transcription, unmeasured until a person confirms it.

Fragment IDs are p<page>.<6 hex of the fragment text> (doc/ in front for a second document): a corrected
or re-extracted page keeps the IDs of the fragments whose text did not change, and assignments to text
that changed become stale instead of silently pointing at different text.
"""
from __future__ import annotations

import re
from fractions import Fraction
from pathlib import Path

from . import store
from ._vendor import quantities as q

_LIST_START = re.compile(r"^\s*(?:[○◦●•▪■□◆◇▶►※\-*]|[①-⑳]|\(?\d{1,2}[.)]|\(?[가-하][.)]|제\s*\d+\s*[장절조])")
_COMPARE_WORDS = re.compile(r"이상|이하|초과|미만|이내|미달")
COMPARE_OP = {"이상": ">=", "이하": "<=", "초과": ">", "미만": "<", "이내": "<=", "미달": "<"}
_EXCEPTION_WORDS = re.compile(r"다만|단,|단서|제외|예외|불구하고|한하여|한정")
_REFERENCE = re.compile(r"제\s*\d+\s*장|제\s*\d+\s*절|별표\s*\d*|붙임\s*\d*|참조|참고|「[^」]{1,60}」|\d+\s*쪽|p\.?\s*\d+")
_BARE_NUMBER = re.compile(r"(?<![A-Za-z0-9_.,])(?:\d{1,3}(?:,\d{3})+(?:\.\d+)?|\d+\.\d+|\d{3,})(?![\d,]|\.\d)")
CLASSES = ("rule", "definition", "reference", "non_rule")
PAGE_SCHEMA = "local-ocr/pages-1"
PAGE_SCHEMA_2 = "local-ocr/pages-2"   # pages-1의 모든 칸 + 쪽마다 lines·numbers·tables·headings·gate, 문서 bookmarks
PAGE_SCHEMAS = (PAGE_SCHEMA, PAGE_SCHEMA_2)
# OCR 숫자를 사람 확인 전에 믿지 않는 문턱(설정: guideline_ingest(number_conf_min=...)). 두 번째 판독과 다르거나
# 소수점·쉼표만 다른 숫자(digits_only), 두 번째 판독이 없는 OCR 숫자도 같은 대기열에 오른다.
NUMBER_CONF_MIN = 0.9
# what a person may confirm about a page (confirm_page): the page is read correctly / has no text /
# its source is a transcription that nothing can measure
CONFIRM_KINDS = ("checked", "no_text", "unmeasured_ok")
# page_states keys that keep the stage open (confirmed_pages is information)
OPEN_PAGE_STATES = ("missing_source_pages", "blank_pages", "held_pages", "unmeasured_pages",
                    "char_accounting_mismatch_pages", "page_count_unknown_docs", "pages_beyond_count",
                    "unsure_number_pages")


class PagesContractError(ValueError):
    pass


def _unsure_numbers(numbers, conf_min) -> list[dict]:
    out = []
    for n in numbers or []:
        if n.get("source") != "ocr":
            continue
        why = []
        if n.get("agree") is False:
            why.append("두 번째 판독과 다름")
        if n.get("digits_only"):
            why.append("두 번째 판독은 숫자만 같고 소수점·쉼표가 다름")
        if n.get("check") == "none":
            why.append("두 번째 판독 없음")
        if isinstance(n.get("conf"), (int, float)) and n["conf"] < conf_min:
            why.append(f"신뢰도 {n['conf']:.2f} < {conf_min}")
        if why:
            out.append({"value": n.get("value"), "raw": n.get("raw"), "why": why})
    return out


def _table_grid(t: dict) -> dict:
    cells = [{k: c.get(k) for k in ("row", "col", "rowspan", "colspan", "text", "header", "conf")}
             for c in sorted(t.get("cells") or [], key=lambda c: (c.get("row", 0), c.get("col", 0)))]
    return {"rows": t.get("rows"), "cols": t.get("cols"), "header_rows": t.get("header_rows"),
            "source": t.get("source"), "cells": cells}


def _nonspace(text: str) -> int:
    return len(re.sub(r"\s", "", text or ""))


def load_document(src: str | Path, number_conf_min: float = NUMBER_CONF_MIN) -> dict:
    """{"doc_id", "schema", "page_count", "pages": [{page, text, source, measured_chars?, ocr_chars?,
    declared_chars?, quality?, warnings?}]}.

    Accepts local-ocr's pages.json (schema local-ocr/pages-1 or pages-2: the PDF's page count, the extractor's own
    glyph count, its character total and the OCR quality gate come with it; pages-2 also brings tables, headings,
    bookmarks and per-number reading checks, and must satisfy contracts/pages-2.schema.json), any other JSON ([{page,text}] or
    {"pages": [...]}: text only, its counts are not taken), or a folder of .txt/.md files whose names hold
    the page number (p0077.txt, 77.md; 'manual' in the name marks a transcription)."""
    src = Path(src)
    if src.is_dir():
        pages = []
        for f in sorted(src.iterdir()):
            m = re.search(r"(\d+)", f.stem)
            if f.suffix.lower() in (".txt", ".md") and m:
                pages.append({"page": int(m.group(1)), "text": f.read_text(encoding="utf-8-sig"),
                              "source": "manual" if "manual" in f.stem else "text_layer"})
        return {"doc_id": "", "schema": "folder", "page_count": None, "pages": sorted(pages, key=lambda p: p["page"])}
    data = store.read_json(src)
    meta = data if isinstance(data, dict) else {}
    rows = meta.get("pages", []) if isinstance(data, dict) else data
    contract = meta.get("schema") in PAGE_SCHEMAS
    v2 = meta.get("schema") == PAGE_SCHEMA_2
    if v2:   # 계약 문서는 계약 스키마(두 저장소가 같은 바이트)를 지켜야 한다: 어긴 문서의 글자 수를 믿지 않는다
        from .engine import schema as _schema
        errs = _schema.errors(data, _schema.load("pages-2"))
        if errs:
            raise PagesContractError(f"{src}: pages-2 계약 위반 {len(errs)}건: " + "; ".join(errs[:5]))
    pages = []
    for i, p in enumerate(rows, 1):
        row = {"page": int(p.get("page", i)), "text": p.get("text") or "", "source": p.get("source", "text_layer")}
        if contract:
            # local-ocr's own counts: measured_chars = glyphs the PDF text layer draws (0 when the layer was
            # not used), ocr_chars = characters OCR added, chars = their total in this page's text
            for k in ("measured_chars", "ocr_chars"):
                if isinstance(p.get(k), int) and not isinstance(p.get(k), bool):
                    row[k] = p[k]
            if isinstance(p.get("chars"), int) and not isinstance(p.get("chars"), bool):
                row["declared_chars"] = p["chars"]
            q_ = p.get("quality") if isinstance(p.get("quality"), dict) else {}
            row["quality"] = {"gate": q_.get("gate"), "reasons": q_.get("reasons", []) or []}
        if p.get("warnings"):
            row["warnings"] = list(p["warnings"])
        if v2:
            g = p["gate"]["result"]
            if g != row["quality"]["gate"]:   # 두 칸이 다르면 엄격한 쪽(pass가 아닌 쪽)
                row["quality"] = {"gate": g if g != "pass" else row["quality"]["gate"],
                                  "reasons": row["quality"]["reasons"] + list(p["gate"]["reasons"])}
                row.setdefault("warnings", []).append("gate·quality.gate 값이 다름: 엄격한 쪽을 씀")
            row["unsure_numbers"] = _unsure_numbers(p.get("numbers"), number_conf_min)
            row["tables"] = [_table_grid(t) for t in p.get("tables") or []]
            row["headings"] = [{k: h.get(k) for k in ("text", "level", "level_basis")} for h in p.get("headings") or []]
            row["_table_lines"] = [(ln["text"].strip(), ln["table"]) for ln in p.get("lines") or []
                                   if isinstance(ln.get("table"), int) and ln.get("text", "").strip()]
        pages.append(row)
    n = (meta.get("source") or {}).get("pages") if contract and isinstance(meta.get("source"), dict) else None
    page_count = n if isinstance(n, int) and not isinstance(n, bool) and n > 0 else None
    out = {"doc_id": meta.get("doc_id", ""), "schema": meta.get("schema", "json"), "page_count": page_count,
           "source_sha256": (meta.get("source") or {}).get("sha256") if contract else None, "pages": pages}
    if v2:
        out["bookmarks"] = [{k: b.get(k) for k in ("title", "page", "level")} for b in meta.get("bookmarks") or []]
        out["number_conf_min"] = number_conf_min
    return out


def load_pages(src: str | Path) -> list[dict]:
    return load_document(src)["pages"]


def split_fragments(text: str, table_of=None) -> list[dict]:
    """Table rows (lines with |) are one fragment each; other lines join until a blank line or a new item.
    table_of (pages-2): line text → the table it lies in; a fragment never joins lines in and out of a table."""
    frags, buf = [], []
    cur = [None]

    def flush():
        if buf:
            frags.append({"kind": "text", "text": "\n".join(buf)})
            buf.clear()

    for line in text.splitlines():
        s = line.rstrip()
        if not s.strip():
            flush()
        elif "|" in s:
            flush()
            frags.append({"kind": "table_row", "text": s.strip()})
        else:
            where = table_of(s.strip()) if table_of else None
            if _LIST_START.match(s) or (buf and where != cur[0]):
                flush()
            cur[0] = where
            buf.append(s.strip())
    flush()
    return frags


def find_markers(text: str) -> list[dict]:
    out = []
    taken = []
    for x in q.find_quantities(text):
        item = {"type": "quantity", "kind": x["kind"], "text": x["text"], "value": x["value"], "unit": x["unit"]}
        if "op" in x:
            item["op"] = x["op"]
        out.append(item)
        taken.append((x["start"], x["end"] + len(x.get("comparator", "")) + 2))
    # numbers without a unit (a table read line by line: '선정기준액 820,556 1,343,773') are amounts too until
    # someone says what they are: grouped digits, decimals, and three or more digits
    refs = [(m.start(), m.end()) for m in _REFERENCE.finditer(text)]
    for m in _BARE_NUMBER.finditer(text):
        if any(a < m.end() and m.start() < b for a, b in taken + refs):
            continue
        if re.fullmatch(r"(?:19|20)\d\d", m.group(0)) and re.match(r"\s*(?:년|\.\s*\d)", text[m.end():]):
            continue  # a year (2026년, 2026. 1. 1.), not an amount
        out.append({"type": "quantity", "kind": "bare_number", "text": m.group(0),
                    "value": float(m.group(0).replace(",", "")) if "." in m.group(0) else int(m.group(0).replace(",", "")),
                    "unit": ""})
        taken.append((m.start(), m.end()))
    for m in _COMPARE_WORDS.finditer(text):
        if not any(a <= m.start() < b for a, b in taken):
            out.append({"type": "comparison", "text": m.group(0), "op": COMPARE_OP[m.group(0)]})
    for m in _EXCEPTION_WORDS.finditer(text):
        out.append({"type": "exception", "text": m.group(0)})
    for fam in sorted(q.modal_families(text)):
        out.append({"type": "modality", "kind": fam})
    for m in _REFERENCE.finditer(text):
        out.append({"type": "reference", "text": m.group(0)})
    for i, mk in enumerate(out, 1):
        mk["id"] = f"m{i}"
    return out


def fragment_id(doc: str, page: int, text: str, seen: dict) -> str:
    base = f"{doc + '/' if doc else ''}p{page:04d}.{store.fingerprint(text, 6)}"
    seen[base] = seen.get(base, 0) + 1
    return base if seen[base] == 1 else f"{base}~{seen[base]}"


def parse_page_range(text: str | None) -> list[int] | None:
    """'77' / '1-150,160-170' -> sorted page numbers; None for no range."""
    if text is None or not str(text).strip():
        return None
    out = set()
    for part in str(text).split(","):
        m = re.fullmatch(r"\s*(\d+)\s*(?:-\s*(\d+)\s*)?", part)
        if not m or int(m.group(1)) < 1 or (m.group(2) and int(m.group(2)) < int(m.group(1))):
            raise ValueError(f"쪽 범위 형식: 77 또는 1-150,160-170 ({part!r})")
        out.update(range(int(m.group(1)), int(m.group(2) or m.group(1)) + 1))
    return sorted(out)


def build_ledger(pages: list[dict], hint_fn=None, doc: str = "", page_count: int | None = None,
                 page_range: list[int] | None = None) -> dict:
    """page_count: the document's number of pages (the PDF page tree, or --page-count). Every page from 1 to
    it that the input lacks is a gap; without it the stage cannot show the end pages are there.
    page_range: the pages this audit covers, declared (--page-range): gaps are counted inside it, and the
    range is kept in the ledger and printed on the report so a partial audit never reads as a whole one."""
    fragments, page_rows = [], []
    for p in pages:
        tline: dict = {}
        for t, k in p.get("_table_lines", ()):
            tline.setdefault(t, set()).add(k)
        frags = split_fragments(p["text"], (lambda t: min(tline[t]) if t in tline else None) if tline else None)
        page_chars = _nonspace(p["text"])
        frag_chars = 0
        seen: dict = {}
        for f in frags:
            fid = fragment_id(doc, p["page"], f["text"], seen)
            frag_chars += _nonspace(f["text"])
            row = {"id": fid, "doc": doc, "page": p["page"], "kind": f["kind"], "text": f["text"],
                   "fingerprint": store.fingerprint(f["text"]), "markers": find_markers(f["text"])}
            if tline:   # pages-2: 표 칸에서 온 줄만으로 된 조각은 그 표 번호를 단다(Qwen은 칸 격자를 함께 읽는다)
                ks = [tline.get(ln.strip(), set()) for ln in f["text"].split("\n") if ln.strip()]
                if ks and all(ks):
                    common = set.intersection(*ks)
                    if len(common) == 1:
                        row["table"] = next(iter(common))
            if hint_fn:
                hints = hint_fn(f["text"])
                if hints:
                    row["boundary_hints"] = hints
            fragments.append(row)
        measured = "measured_chars" in p
        expected = p.get("measured_chars", 0) + p.get("ocr_chars", 0) if measured else None
        row = {"doc": doc, "page": p["page"], "source": p.get("source", "text_layer"), "chars": page_chars,
               "fragment_chars": frag_chars, "fragments": len(frags), "empty": page_chars == 0,
               "measured": measured, "expected_chars": expected, "fingerprint": store.fingerprint(p["text"])}
        for k in ("measured_chars", "ocr_chars", "declared_chars", "quality", "warnings", "unsure_numbers",
                  "tables", "headings"):
            if k in p:
                row[k] = p[k]
        page_rows.append(row)
    nums = sorted(p["page"] for p in pages)
    have = set(nums)
    last = page_count if page_count else (nums[-1] if nums else 0)
    expected = [n for n in page_range if not page_count or n <= page_count] if page_range else range(1, last + 1)
    gaps = [n for n in expected if n not in have]
    beyond = [n for n in nums if page_count and (n > page_count or n < 1)]
    if page_range and page_count:
        beyond += [n for n in page_range if n > page_count]
    return {"version": 2, "docs": {doc: {"pages": len(pages), "page_count": page_count, "page_gaps": gaps,
                                         "pages_beyond_count": sorted(set(beyond)),
                                         "page_range": _range_text(page_range) if page_range else None,
                                         "pages_outside_range": [n for n in nums if page_range and n not in set(page_range)]}},
            "pages": page_rows, "fragments": fragments}


def _range_text(nums: list[int]) -> str:
    out, start, prev = [], None, None
    for n in nums + [None]:
        if start is None:
            start = prev = n
        elif n is not None and n == prev + 1:
            prev = n
        else:
            out.append(f"{start}" if start == prev else f"{start}-{prev}")
            start = prev = n
    return ",".join(out)


def merge_ledger(old: dict | None, new: dict, doc: str) -> dict:
    """Replace one document's pages and fragments; every other document stays as it was."""
    if not old:
        return new
    keep_p = [p for p in old.get("pages", []) if p.get("doc", "") != doc]
    keep_f = [f for f in old.get("fragments", []) if f.get("doc", "") != doc]
    docs = {k: v for k, v in (old.get("docs") or {}).items() if k != doc} | new["docs"]
    return {"version": 2, "docs": docs, "pages": keep_p + new["pages"], "fragments": keep_f + new["fragments"]}


# ----- page confirmations
def page_states(ledger: dict, confirmations: list[dict]) -> dict:
    """Pages that cannot close the stage as they are, each unless a person confirmed it for its current text:
    missing (the extractor got no text where there is some / a page number absent from the file / a page
    between 1 and the page count), blank (no character at all, whatever the gate says), held (any quality
    gate value but 'pass': hold, fail, low_confidence, none ...), unmeasured (no extractor count: anything
    but local-ocr pages-1), character mismatches (the page's characters against the extractor's own total and
    against measured + OCR, and the ledger's fragments against the page), and documents whose page count is
    unknown."""
    conf = {}
    for c in confirmations:
        conf[(c.get("doc", ""), c.get("page"))] = c

    def ok(p, kinds):
        c = conf.get((p.get("doc", ""), p["page"]))
        return bool(c and c.get("fingerprint") == p.get("fingerprint") and c.get("kind") in kinds)

    out = {"missing_source_pages": [], "blank_pages": [], "held_pages": [], "unmeasured_pages": [],
           "char_accounting_mismatch_pages": [], "page_count_unknown_docs": [], "pages_beyond_count": [],
           "unsure_number_pages": [], "confirmed_pages": []}
    # the ledger's own fragments, counted again: an edited or truncated ledger does not keep its page totals
    frag_chars: dict = {}
    for f in ledger.get("fragments", []):
        k = (f.get("doc", ""), f["page"])
        frag_chars[k] = frag_chars.get(k, 0) + _nonspace(f.get("text", ""))
    for p in ledger.get("pages", []):
        key = f"{p['doc']}/{p['page']}" if p.get("doc") else p["page"]
        gate = (p.get("quality") or {}).get("gate")
        if frag_chars.get((p.get("doc", ""), p["page"]), 0) != p.get("chars"):
            out["char_accounting_mismatch_pages"].append(key)  # the fragments do not hold the page's text
            continue
        if not ok(p, ("checked",)):
            if "declared_chars" in p and p["declared_chars"] != p.get("chars"):
                out["char_accounting_mismatch_pages"].append(key)  # text lost or added between extractor and here
            elif p.get("measured") and p.get("expected_chars") != p.get("chars"):
                out["char_accounting_mismatch_pages"].append(key)
        if p.get("source") == "missing" or gate == "missing":
            if not ok(p, ("checked", "no_text")):
                out["missing_source_pages"].append(key)
        elif not p.get("chars"):
            if not ok(p, ("checked", "no_text")):
                out["blank_pages"].append(key)  # 'empty' with gate pass is still a page nobody has looked at
        elif p.get("measured") and gate != "pass" and not ok(p, ("checked",)):
            out["held_pages"].append(key)  # only 'pass' closes: hold, fail, low_confidence, no gate ...
        if not p.get("measured") and not ok(p, ("checked", "unmeasured_ok", "no_text")):
            out["unmeasured_pages"].append(key)
        if p.get("unsure_numbers") and not ok(p, ("checked",)):
            out["unsure_number_pages"].append(key)   # pages-2: 믿지 못할 OCR 숫자가 있는 쪽은 사람이 확인한 뒤에만
        if (p.get("doc", ""), p["page"]) in conf:
            out["confirmed_pages"].append(key)
    for doc, d in (ledger.get("docs") or {}).items():
        if not d.get("page_count") and not d.get("page_range"):
            out["page_count_unknown_docs"].append(doc)  # nothing shows where the document ends
        for n in d.get("pages_beyond_count", []) or []:
            out["pages_beyond_count"].append(f"{doc}/{n}" if doc else n)
        for n in d.get("page_gaps", []):
            fake = {"doc": doc, "page": n, "fingerprint": store.fingerprint("")}
            if not ok(fake, ("no_text", "checked")):
                out["missing_source_pages"].append(f"{doc}/{n}" if doc else n)
    return out


# ----- assignments and closure
def _parse_target(target: str):
    """'G-1:atoms[0].value' -> ('G-1', ['atoms', 0, 'value'])."""
    m = re.match(r"^([^:]+):(.+)$", target or "")
    if not m:
        return None, None
    parts = []
    for tok in re.finditer(r"([A-Za-z_]\w*)|\[(\d+)\]", m.group(2)):
        parts.append(tok.group(1) if tok.group(1) else int(tok.group(2)))
    return m.group(1), parts


def _get(obj, parts):
    for p in parts:
        if isinstance(p, int):
            if not isinstance(obj, list) or p >= len(obj):
                return None
            obj = obj[p]
        else:
            if not isinstance(obj, dict) or p not in obj:
                return None
            obj = obj[p]
    return obj


def _same_value(marker: dict, value) -> bool:
    if value is None:
        return False
    if isinstance(value, dict) and "value" in value:
        value = value["value"]
    try:
        a = Fraction(str(marker["value"]))
        b = Fraction(str(value).replace(",", ""))
        return a == b
    except (ValueError, ZeroDivisionError, KeyError):
        return str(marker.get("value")) == str(value) or marker.get("text") == str(value)


def _explained(target) -> bool | None:
    """True: a non-empty explanation; False: 'explained:' with nothing after it; None: not an explanation."""
    t = str(target or "")
    if not t.startswith("explained:"):
        return None
    return len(t[len("explained:"):].strip()) > 0


def _resolve_ref(target: str, frag_ids: set, pages: set) -> str | None:
    """None when the reference target is valid, else the problem."""
    body = target[len("ref:"):].strip()
    if body.startswith("external:"):
        return None if body[len("external:"):].strip() else "외부 참조 이름이 비었습니다"
    if body.startswith("page:"):
        doc, _, n = body[len("page:"):].rpartition("/")
        return None if n.isdigit() and (doc, int(n)) in pages else f"장부에 없는 쪽: {body}"
    return None if body in frag_ids else f"장부에 없는 조각: {body}"


def coverage(ledger: dict, assignments: list[dict], rules: list[dict], confirmations: list[dict] | None = None) -> dict:
    """Closure of the guideline ledger. Deterministic; reports every open item by id."""
    rules_by_id = {r.get("rule_id"): r for r in rules}
    by_frag = {}
    problems = []
    for a in assignments:
        fid = a.get("fragment")
        if fid in by_frag:
            problems.append({"fragment": fid, "problem": "같은 조각에 배정이 두 번 있습니다"})
        by_frag[fid] = a
    frag_ids = {f["id"] for f in ledger["fragments"]}
    pages = {(p.get("doc", ""), p["page"]) for p in ledger["pages"]}
    for fid in by_frag:
        if fid not in frag_ids:
            problems.append({"fragment": fid, "problem": "장부에 없는 조각 ID"})
    counts = {c: 0 for c in CLASSES}
    open_frags, markers_total, markers_attached, markers_explained, markers_open = [], 0, 0, 0, []
    refs_total, refs_open = 0, []
    for f in ledger["fragments"]:
        a = by_frag.get(f["id"])
        if not a:
            open_frags.append(f["id"])
            continue
        cls = a.get("class")
        if cls not in CLASSES:
            problems.append({"fragment": f["id"], "problem": f"class 값이 잘못됨: {cls}"})
            open_frags.append(f["id"])
            continue
        counts[cls] += 1
        marks = a.get("markers", {}) or {}
        if cls == "non_rule":
            if not (a.get("reason") or "").strip():
                problems.append({"fragment": f["id"], "problem": "비규칙에는 reason이 필요합니다"})
            # a fragment with amounts, comparison or exception words is not set aside without saying why
            # each one is not a rule (an example amount, a table of contents number ...)
            for m in f["markers"]:
                if m["type"] in ("quantity", "comparison", "exception"):
                    markers_total += 1
                    ex = _explained(marks.get(m["id"]))
                    if ex:
                        markers_explained += 1
                    else:
                        markers_open.append(f"{f['id']}#{m['id']}")
                        if ex is None and marks.get(m["id"]):
                            problems.append({"fragment": f["id"], "problem":
                                             f"비규칙 조각의 {m['id']}는 explained:로만 닫습니다"})
            continue
        if cls in ("rule", "definition"):
            for rid in a.get("rules", []) or []:
                r = rules_by_id.get(rid)
                if not r:
                    problems.append({"fragment": f["id"], "problem": f"없는 규칙 ID: {rid}"})
                elif f["id"] not in (r.get("source", {}) or {}).get("fragments", []):
                    problems.append({"fragment": f["id"], "problem": f"{rid}의 source.fragments에 이 조각이 없습니다"})
            if not a.get("rules"):
                problems.append({"fragment": f["id"], "problem": f"{cls}에는 rules가 필요합니다"})
        # references: every class but non_rule resolves or explains each one
        for m in f["markers"]:
            if m["type"] != "reference":
                continue
            refs_total += 1
            t = str(marks.get(m["id"]) or "")
            if t.startswith("ref:"):
                err = _resolve_ref(t, frag_ids, pages)
                if err:
                    problems.append({"fragment": f["id"], "problem": f"{m['id']} {err}"})
                    refs_open.append(f"{f['id']}#{m['id']}")
            elif not _explained(t):
                refs_open.append(f"{f['id']}#{m['id']}")
        if cls not in ("rule", "definition"):
            continue
        fam = {m["kind"] for m in f["markers"] if m["type"] == "modality"}
        for rid in a.get("rules", []) or []:
            r = rules_by_id.get(rid)
            if r and fam and r.get("modality") and r["modality"] not in fam:
                problems.append({"fragment": f["id"], "problem": f"{rid} modality {r['modality']}가 원문 양태어 {sorted(fam)}와 다릅니다",
                                 "severity": "warning"})
        for m in f["markers"]:
            if m["type"] in ("modality", "reference"):
                continue
            markers_total += 1
            target = marks.get(m["id"])
            if not target:
                markers_open.append(f"{f['id']}#{m['id']}")
                continue
            ex = _explained(target)
            if ex is not None:
                if not ex:
                    problems.append({"fragment": f["id"], "problem": f"{m['id']} 설명이 비었습니다"})
                    markers_open.append(f"{f['id']}#{m['id']}")
                    continue
                markers_explained += 1
                continue
            rid, parts = _parse_target(target)
            r = rules_by_id.get(rid)
            val = _get(r, parts) if r and parts else None
            if r is None or val is None:
                problems.append({"fragment": f["id"], "problem": f"{m['id']}의 대상 {target}이(가) 규칙에 없습니다"})
                markers_open.append(f"{f['id']}#{m['id']}")
                continue
            err = _check_marker(m, target, parts, val, r)
            if err:
                problems.append({"fragment": f["id"], "problem": f"{m['id']} {err}"})
                markers_open.append(f"{f['id']}#{m['id']}")
                continue
            markers_attached += 1
    states = page_states(ledger, confirmations or [])
    errors = [p for p in problems if p.get("severity") != "warning"]
    total = len(ledger["fragments"])
    page_open = any(states[k] for k in OPEN_PAGE_STATES)
    return {
        "complete": not open_frags and not markers_open and not refs_open and not errors and not page_open,
        "fragments": total, "closed": total - len(open_frags), "by_class": counts,
        "markers": markers_total, "markers_attached": markers_attached, "markers_explained": markers_explained,
        "open_fragments": open_frags[:200], "open_fragments_count": len(open_frags),
        "open_markers": markers_open[:200], "open_markers_count": len(markers_open),
        "references": refs_total, "open_references": refs_open[:200], "open_references_count": len(refs_open),
        **states,
        "empty_pages": [p["page"] for p in ledger["pages"] if p["empty"]],
        "problems": problems[:300], "problems_count": len(problems),
    }


def _check_marker(m: dict, target: str, parts: list, val, rule: dict) -> str | None:
    """A marker attached to a rule field must say what the field says: the amount equals the value, a
    comparison word or the comparator next to an amount equals the atom's op."""
    if m["type"] == "quantity":
        if parts and parts[-1] == "op":
            return f"수량 표지는 값(value)에 연결합니다: {target}"
        if not _same_value(m, val):
            return f"값 {m['value']}과 {target} 값 {val}이 다릅니다"
        if m.get("op") and parts and parts[-1] == "value":
            atom = _get(rule, parts[:-1])
            op = atom.get("op") if isinstance(atom, dict) else None
            if op and op != m["op"]:
                return f"원문 '{m['text']}'의 비교 {m['op']}와 {target[:-len('value')]}op {op}가 다릅니다"
        return None
    if m["type"] == "comparison":
        if not parts or parts[-1] != "op":
            return f"비교어 '{m['text']}'는 op에 연결합니다: {target}"
        if str(val) != m["op"]:
            return f"비교어 '{m['text']}'({m['op']})와 {target} 값 {val}이 다릅니다"
        return None
    return None


def next_batch(ledger: dict, assignments: list[dict], limit: int = 20, page: int | None = None,
               doc: str | None = None) -> list[dict]:
    """Fragments not yet assigned, in page order, with their markers: what Qwen reads next."""
    done = {a.get("fragment") for a in assignments}
    out, shown = [], set()
    pages = {(p.get("doc", ""), p["page"]): p for p in ledger.get("pages", [])}
    for f in ledger["fragments"]:
        if f["id"] in done or (page is not None and f["page"] != page) or (doc is not None and f.get("doc", "") != doc):
            continue
        row = ({k: f[k] for k in ("id", "page", "kind", "text", "markers", "table") if k in f}
               | ({"boundary_hints": f["boundary_hints"]} if f.get("boundary_hints") else {}))
        if "table" in f:
            tk = (f.get("doc", ""), f["page"], f["table"])
            if tk not in shown:   # 표 칸 격자는 묶음에서 그 표의 첫 조각에만
                shown.add(tk)
                pg = pages.get((f.get("doc", ""), f["page"])) or {}
                tabs = pg.get("tables") or []
                if f["table"] < len(tabs):
                    row["table_grid"] = tabs[f["table"]]
        out.append(row)
        if len(out) >= limit:
            break
    return out


def reuse_previous(ledger: dict, prev_ledger: dict, prev_assignments: list[dict]) -> dict:
    """Assignments of an earlier edition whose fragment text is identical (same fingerprint).

    Only text-identical fragments are reused; the rules they point to are copied by the caller."""
    prev_by_fp = {}
    prev_frag = {f["id"]: f for f in prev_ledger.get("fragments", [])}
    for a in prev_assignments:
        f = prev_frag.get(a.get("fragment"))
        if f:
            prev_by_fp.setdefault(f["fingerprint"], a)
    reused, changed = [], []
    for f in ledger["fragments"]:
        a = prev_by_fp.get(f["fingerprint"])
        if a and len(f["markers"]) == len(prev_frag[a["fragment"]]["markers"]):
            b = dict(a)
            b["fragment"] = f["id"]
            b["reused_from"] = a["fragment"]
            reused.append(b)
        else:
            changed.append(f["id"])
    return {"reused": reused, "changed": changed}
