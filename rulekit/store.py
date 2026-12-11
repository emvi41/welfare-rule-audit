"""Work folder, JSON/JSONL files and fingerprints shared by every rulekit step.

Every step reads and writes plain UTF-8 JSON in one work folder so that Qwen Code, the person and later
runs see the same facts. Files whose content did not change are not rewritten (later steps compare
modification times).
"""
from __future__ import annotations

import hashlib
import json
import os
import re
import unicodedata
from pathlib import Path

LAYOUT = {
    "terms": "terms/terms.json",
    "guideline_ledger": "guideline/ledger.json",
    "guideline_assign": "guideline/assignments.jsonl",
    "guideline_rules": "guideline/rules.jsonl",
    "page_confirmations": "guideline/page_confirmations.jsonl",
    "guideline_assign_stale": "guideline/assignments.stale.jsonl",
    "code_atoms": "code/atoms.jsonl",
    "code_technical_sample": "code/technical_sample.jsonl",
    "code_graph": "code/graph.json",
    "code_cache": "code/cache",
    "code_db_source": "code/db_source",
    "code_source_cache": "code/source_cache",
    "code_scope": "code/scope.json",
    "code_rules": "code/rules.jsonl",
    "boundary": "config/boundary.json",
    "mcp_tools": "config/mcp_tools.json",
    "compare": "compare/verdicts.jsonl",
    "summary": "compare/summary.json",
    "report": "report/index.html",
    "jobs": "jobs",
}


def path(work: str | os.PathLike, key: str) -> Path:
    return Path(work) / LAYOUT[key]


def norm_text(text: str) -> str:
    """NFKC, collapse whitespace: the form fingerprints and term lookups use."""
    return re.sub(r"\s+", " ", unicodedata.normalize("NFKC", text or "")).strip()


def fingerprint(text: str, length: int = 16) -> str:
    return hashlib.sha256(norm_text(text).encode("utf-8")).hexdigest()[:length]


def file_digest(p: str | os.PathLike) -> str:
    h = hashlib.sha256()
    with open(p, "rb") as f:
        for block in iter(lambda: f.read(1 << 20), b""):
            h.update(block)
    return h.hexdigest()


def read_json(p: str | os.PathLike, default=None):
    p = Path(p)
    if not p.exists():
        return default
    return json.loads(p.read_text(encoding="utf-8-sig"))


def dumps(obj, ascii_only: bool = False) -> str:
    """ascii_only: Korean as \\uXXXX escapes, for a console whose code page (cp949) would garble UTF-8."""
    return json.dumps(obj, ensure_ascii=ascii_only, indent=1, sort_keys=False) + "\n"


def write_if_changed(p: str | os.PathLike, text: str) -> bool:
    p = Path(p)
    if p.exists() and p.read_text(encoding="utf-8") == text:
        return False
    p.parent.mkdir(parents=True, exist_ok=True)
    tmp = p.with_name(f"{p.name}.{os.getpid()}.tmp")  # two processes writing the same file never share a tmp
    tmp.write_text(text, encoding="utf-8", newline="\n")
    os.replace(tmp, p)
    return True


def write_json(p: str | os.PathLike, obj) -> bool:
    return write_if_changed(p, dumps(obj))


def read_jsonl(p: str | os.PathLike) -> list[dict]:
    p = Path(p)
    if not p.exists():
        return []
    rows = []
    for n, line in enumerate(p.read_text(encoding="utf-8-sig").splitlines(), 1):
        line = line.strip()
        if not line:
            continue
        try:
            rows.append(json.loads(line))
        except json.JSONDecodeError as e:
            raise ValueError(f"{p}:{n}: JSON 한 줄이 깨졌습니다: {e.msg}") from None
    return rows


def write_jsonl(p: str | os.PathLike, rows) -> bool:
    return write_if_changed(p, "".join(json.dumps(r, ensure_ascii=False, sort_keys=False) + "\n" for r in rows))
