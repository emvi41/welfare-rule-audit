r"""Make dist/rulekit-bundle.txt: the whole kit as one text file for a PC that accepts only .md/.txt.

The bundle is itself a Python program (standard library only). On the closed PC:
    py -3.14 rulekit-bundle.txt install C:\SSISFrameStudio\workspace\welfare-rule-audit
It writes every file listed in it, checks each file's sha256, and never deletes anything already there
(a work folder or edited settings stay as they are). Only source text is embedded, line by line: every content line starts with "#|", and only the markers
"#@FILE <path> <sha256>" and "#@END" start with "#@", so no source line (an "END PKG;" in a test) can end a file.
"""
from __future__ import annotations

import hashlib
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
INCLUDE = ["rk.py", "README.md", "make_bundle.py", "docs/p0-procedure.md", "docs/pilot-procedure.md",
           "rulekit/**/*.py", "rulekit/_vendor/ORIGIN.md",
           "skills/**/*.md", "contracts/**/*", "tests/*.py", "tests/fixtures/**/*", "tests/corpus/**/*",
           "tests/scale/*.py", "rulekit/platforms/*.json", "rulekit/engine/**/*.json"]

HEADER = r'''# rulekit bundle: run with  py -3.14 <this file> install <target folder>
import hashlib, sys
from pathlib import Path


def _files(text):
    cur, buf, out = None, [], []
    for line in text.split("\n"):
        if line.startswith("#@FILE "):
            if cur:
                out.append((cur, buf))
            cur, buf = line[7:].rsplit(" ", 1), []
        elif line == "#@END":
            if cur:
                out.append((cur, buf))
            cur = None
        elif cur is not None and line.startswith("#|"):
            buf.append(line[2:])
    return out


def main():
    if len(sys.argv) != 3 or sys.argv[1] not in ("install", "check"):
        print("usage: py -3.14 rulekit-bundle.txt install|check <target folder>")
        return 2
    me = Path(__file__).read_text(encoding="utf-8")
    target = Path(sys.argv[2])
    bad, missing, differ = 0, [], []
    for (rel, digest), lines in _files(me):
        data = ("\n".join(lines) + "\n").encode("utf-8")
        if hashlib.sha256(data).hexdigest() != digest:
            print("BAD", rel)
            bad += 1
            continue
        p = target / rel
        if sys.argv[1] == "install":
            p.parent.mkdir(parents=True, exist_ok=True)
            if not p.exists() or p.read_bytes() != data:
                p.write_bytes(data)
        if not p.exists():
            missing.append(rel)
        elif p.read_bytes() != data:
            differ.append(rel)
    for rel in missing:
        print("MISSING", rel)
    for rel in differ:
        print("DIFFERENT", rel)
    if bad:
        print("bad files in bundle: %d" % bad)
    elif missing or differ:
        print("target %s: missing %d, different %d" % (target, len(missing), len(differ)))
    else:
        print(("installed to " if sys.argv[1] == "install" else "ok: ") + str(target))
    return 1 if bad or missing or differ else 0


if __name__ == "__main__":
    sys.exit(main())
'''


def build(out: Path) -> dict:
    files = sorted({p for pat in INCLUDE for p in HERE.glob(pat) if p.is_file() and "__pycache__" not in p.parts},
                   key=lambda p: p.relative_to(HERE).as_posix())  # same order on Windows and Linux
    parts = [HEADER]
    for p in files:
        text = p.read_text(encoding="utf-8-sig").replace("\r\n", "\n")
        if text.endswith("\n"):
            text = text[:-1]
        lines = text.split("\n")
        if any(l.endswith((" ", "\t", "\r")) for l in lines):
            lines = [l.rstrip(" \t\r") for l in lines]
        data = ("\n".join(lines) + "\n").encode("utf-8")
        rel = p.relative_to(HERE).as_posix()
        parts.append(f"#@FILE {rel} {hashlib.sha256(data).hexdigest()}")
        parts += ["#|" + l for l in lines]
    parts.append("#@END")
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text("\n".join(parts) + "\n", encoding="utf-8", newline="\n")
    return {"bundle": str(out), "files": len(files), "bytes": out.stat().st_size}


if __name__ == "__main__":
    print(build(Path(sys.argv[1]) if len(sys.argv) > 1 else HERE / "dist" / "rulekit-bundle.txt"))
