"""Stage 1 ledger: every piece of the guideline text, its markers, and whether it was closed.

The tool cuts the extracted text (text layer, OCR or a person's transcription) into fragments and finds
the markers in each one: quantities, comparison words, exception words, modal words, references.
Qwen reads fragments, not pages, and writes one assignment per fragment:

  {"fragment": "p0077.003", "class": "rule", "rules": ["G-..."],
   "markers": {"m1": "G-...:atoms[0].value", "m2": "explained: 예시 금액"}}
  {"fragment": "p0077.001", "class": "non_rule", "reason": "장 제목"}

class is rule | definition | reference | non_rule. The stage is complete only when every fragment is
closed and every marker of a rule fragment is attached to a rule field or explained (coverage()).
"""
from __future__ import annotations

import re
from fractions import Fraction
from pathlib import Path

from . import store
from ._vendor import quantities as q

_LIST_START = re.compile(r"^\s*(?:[○◦●•▪■□◆◇▶►※\-*]|[①-⑳]|\(?\d{1,2}[.)]|\(?[가-하][.)]|제\s*\d+\s*[장절조])")
_COMPARE_WORDS = re.compile(r"이상|이하|초과|미만|이내|미달")
_EXCEPTION_WORDS = re.compile(r"다만|단,|단서|제외|예외|불구하고|한하여|한정")
_REFERENCE = re.compile(r"제\s*\d+\s*장|제\s*\d+\s*절|별표\s*\d*|붙임\s*\d*|참조|참고|「[^」]{1,60}」|\d+\s*쪽|p\.?\s*\d+")
CLASSES = ("rule", "definition", "reference", "non_rule")


def load_pages(src: str | Path) -> list[dict]:
    """Pages as [{"page": n, "text": str, "source": text_layer|ocr|manual}].

    Accepts a JSON file ([{page,text}] or {"pages": [...]}) or a folder of .txt/.md files whose names
    hold the page number (p0077.txt, 77.md)."""
    src = Path(src)
    if src.is_dir():
        pages = []
        for f in sorted(src.iterdir()):
            m = re.search(r"(\d+)", f.stem)
            if f.suffix.lower() in (".txt", ".md") and m:
                pages.append({"page": int(m.group(1)), "text": f.read_text(encoding="utf-8-sig"),
                              "source": "manual" if "manual" in f.stem else "text_layer"})
        return sorted(pages, key=lambda p: p["page"])
    data = store.read_json(src)
    if isinstance(data, dict):
        data = data.get("pages", [])
    pages = []
    for i, p in enumerate(data, 1):
        pages.append({"page": int(p.get("page", i)), "text": p.get("text", ""), "source": p.get("source", "text_layer")})
    return pages


def split_fragments(text: str) -> list[dict]:
    """Table rows (lines with |) are one fragment each; other lines join until a blank line or a new item."""
    frags, buf = [], []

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
            if _LIST_START.match(s):
                flush()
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
    for m in _COMPARE_WORDS.finditer(text):
        if not any(a <= m.start() < b for a, b in taken):
            out.append({"type": "comparison", "text": m.group(0)})
    for m in _EXCEPTION_WORDS.finditer(text):
        out.append({"type": "exception", "text": m.group(0)})
    for fam in sorted(q.modal_families(text)):
        out.append({"type": "modality", "kind": fam})
    for m in _REFERENCE.finditer(text):
        out.append({"type": "reference", "text": m.group(0)})
    for i, mk in enumerate(out, 1):
        mk["id"] = f"m{i}"
    return out


def build_ledger(pages: list[dict], hint_fn=None) -> dict:
    fragments, page_rows = [], []
    for p in pages:
        frags = split_fragments(p["text"])
        page_chars = len(re.sub(r"\s", "", p["text"]))
        frag_chars = 0
        for n, f in enumerate(frags, 1):
            fid = f"p{p['page']:04d}.{n:03d}"
            frag_chars += len(re.sub(r"\s", "", f["text"]))
            row = {"id": fid, "page": p["page"], "kind": f["kind"], "text": f["text"],
                   "fingerprint": store.fingerprint(f["text"]), "markers": find_markers(f["text"])}
            if hint_fn:
                hints = hint_fn(f["text"])
                if hints:
                    row["boundary_hints"] = hints
            fragments.append(row)
        page_rows.append({"page": p["page"], "source": p.get("source", "text_layer"), "chars": page_chars,
                          "fragment_chars": frag_chars, "fragments": len(frags),
                          "empty": page_chars == 0})
    return {"version": 1, "pages": page_rows, "fragments": fragments}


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


def coverage(ledger: dict, assignments: list[dict], rules: list[dict]) -> dict:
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
    for fid in by_frag:
        if fid not in frag_ids:
            problems.append({"fragment": fid, "problem": "장부에 없는 조각 ID"})
    counts = {c: 0 for c in CLASSES}
    open_frags, markers_total, markers_attached, markers_explained, markers_open = [], 0, 0, 0, []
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
        if cls == "non_rule" and not (a.get("reason") or "").strip():
            problems.append({"fragment": f["id"], "problem": "비규칙에는 reason이 필요합니다"})
        if cls in ("rule", "definition"):
            for rid in a.get("rules", []) or []:
                r = rules_by_id.get(rid)
                if not r:
                    problems.append({"fragment": f["id"], "problem": f"없는 규칙 ID: {rid}"})
                elif f["id"] not in (r.get("source", {}) or {}).get("fragments", []):
                    problems.append({"fragment": f["id"], "problem": f"{rid}의 source.fragments에 이 조각이 없습니다"})
            if not a.get("rules"):
                problems.append({"fragment": f["id"], "problem": f"{cls}에는 rules가 필요합니다"})
        if cls != "rule":
            continue
        marks = a.get("markers", {}) or {}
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
            if str(target).startswith("explained:"):
                if len(str(target)) <= len("explained:") + 1:
                    problems.append({"fragment": f["id"], "problem": f"{m['id']} 설명이 비었습니다"})
                markers_explained += 1
                continue
            rid, parts = _parse_target(target)
            r = rules_by_id.get(rid)
            val = _get(r, parts) if r and parts else None
            if r is None or val is None:
                problems.append({"fragment": f["id"], "problem": f"{m['id']}의 대상 {target}이(가) 규칙에 없습니다"})
                markers_open.append(f"{f['id']}#{m['id']}")
                continue
            if m["type"] == "quantity" and not _same_value(m, val):
                problems.append({"fragment": f["id"], "problem": f"{m['id']} 값 {m['value']}과 {target} 값 {val}이 다릅니다"})
                markers_open.append(f"{f['id']}#{m['id']}")
                continue
            markers_attached += 1
    pages_bad = [p["page"] for p in ledger["pages"] if p["chars"] != p["fragment_chars"]]
    errors = [p for p in problems if p.get("severity") != "warning"]
    total = len(ledger["fragments"])
    return {
        "complete": not open_frags and not markers_open and not errors and not pages_bad,
        "fragments": total, "closed": total - len(open_frags), "by_class": counts,
        "markers": markers_total, "markers_attached": markers_attached, "markers_explained": markers_explained,
        "open_fragments": open_frags[:200], "open_fragments_count": len(open_frags),
        "open_markers": markers_open[:200], "open_markers_count": len(markers_open),
        "char_accounting_mismatch_pages": pages_bad,
        "empty_pages": [p["page"] for p in ledger["pages"] if p["empty"]],
        "problems": problems[:300], "problems_count": len(problems),
    }


def next_batch(ledger: dict, assignments: list[dict], limit: int = 20, page: int | None = None) -> list[dict]:
    """Fragments not yet assigned, in page order, with their markers: what Qwen reads next."""
    done = {a.get("fragment") for a in assignments}
    out = []
    for f in ledger["fragments"]:
        if f["id"] in done or (page is not None and f["page"] != page):
            continue
        out.append({k: f[k] for k in ("id", "page", "kind", "text", "markers") if k in f}
                   | ({"boundary_hints": f["boundary_hints"]} if f.get("boundary_hints") else {}))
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
