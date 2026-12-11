"""Work folder, JSON/JSONL files and fingerprints shared by every rulekit step.

Every step reads and writes plain UTF-8 JSON in one work folder so that Qwen Code, the person and later
runs see the same facts. Files whose content did not change are not rewritten (later steps compare
modification times).
"""
from __future__ import annotations

import hashlib
import contextlib
import json
import time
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
    "code_facts": "code/facts.sqlite",
    "code_link": "code/graph.sqlite",
    "code_deps": "code/deps_plan.json",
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
    for i in range(50):  # Windows refuses to replace a file another process is reading at that moment
        try:
            os.replace(tmp, p)
            break
        except PermissionError:
            if i == 49:
                raise
            time.sleep(0.1)
    return True


class LockTimeout(RuntimeError):
    pass


_held: dict[str, int] = {}


@contextlib.contextmanager
def work_lock(work, timeout: float = 60.0, stale_after: float = 600.0):
    """One writer at a time in a work folder (re-review: jsonl writes had no lock). The MCP server, a background
    job and a command line can run together; each read-modify-write of the ledgers happens under this lock.
    Re-entrant in one process. A lock file older than stale_after (a killed process) is taken over."""
    key = str(Path(work).resolve())
    if _held.get(key):
        _held[key] += 1
        try:
            yield
        finally:
            _held[key] -= 1
        return
    lp = Path(work) / ".rulekit.lock"
    lp.parent.mkdir(parents=True, exist_ok=True)
    end = time.monotonic() + timeout
    while True:
        try:
            fd = os.open(str(lp), os.O_CREAT | os.O_EXCL | os.O_WRONLY)
            os.write(fd, f"{os.getpid()} {time.time():.0f}".encode())
            os.close(fd)
            break
        except FileExistsError:
            try:
                if time.time() - lp.stat().st_mtime > stale_after:
                    lp.unlink()
                    continue
            except FileNotFoundError:
                continue
            if time.monotonic() > end:
                raise LockTimeout(f"작업 폴더를 다른 명령이 쓰고 있습니다({lp}). 잠시 뒤 다시 합니다") from None
            time.sleep(0.1)
    _held[key] = 1
    try:
        yield
    finally:
        _held.pop(key, None)
        try:
            lp.unlink()
        except FileNotFoundError:
            pass


def write_json(p: str | os.PathLike, obj) -> bool:
    return write_if_changed(p, dumps(obj))


def iter_jsonl(p: str | os.PathLike):
    """One row at a time: the atom ledger of a 100,000-file source does not fit in memory as a list."""
    p = Path(p)
    if not p.exists():
        return
    with open(p, encoding="utf-8-sig") as f:
        for n, line in enumerate(f, 1):
            line = line.strip()
            if not line:
                continue
            try:
                yield json.loads(line)
            except json.JSONDecodeError as e:
                raise ValueError(f"{p}:{n}: JSON 한 줄이 깨졌습니다: {e.msg}") from None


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
