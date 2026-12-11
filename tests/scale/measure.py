"""사실 색인 규모 실측(설계도 §15 목표 대조). 사람·개발자용, 시험 묶음에 들지 않는다.

    python -X utf8 -m tests.scale.measure <작업 폴더> <시스템당 업무 단위 수> [작업자 수]

시스템 두 개(online·batch)를 합성해 전체 색인 → 변경 없음 재실행 → 1% 변경 재실행 시간을 잰다.
"""
from __future__ import annotations

import json
import os
import sys
import time
from pathlib import Path

from rulekit import facts as F
from tests.scale import synth


def _peak_mb():
    try:
        import resource
        r = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
        c = resource.getrusage(resource.RUSAGE_CHILDREN).ru_maxrss
        return {"self_mb": round(r / 1024, 1), "children_max_mb": round(c / 1024, 1)}
    except ImportError:
        return None


def main(work, units, workers=None):
    work = Path(work)
    src = work / "src"
    roots = {}
    t0 = time.perf_counter()
    n = 0
    for i, sysname in enumerate(("online", "batch")):
        root = src / sysname
        if not root.exists():
            n += synth.generate(root, units, seed=i)
        roots[sysname] = root
    roots = [f"{k}={v}" for k, v in roots.items()]
    gen = time.perf_counter() - t0
    db = work / "facts.sqlite"
    for p in work.glob("facts.sqlite*"):
        p.unlink()
    t = time.perf_counter()
    a = F.build(roots, db, workers=workers)
    full = time.perf_counter() - t
    t = time.perf_counter()
    b = F.build(roots, db, workers=workers)
    noop = time.perf_counter() - t
    files = sorted(p for p in (src / "online").rglob("*Service.java"))
    k = max(1, a["files"] // 100)                       # 전체 파일의 약 1%
    for p in files[:k]:
        p.write_bytes(p.read_bytes() + b"\n// changed\n")
    t = time.perf_counter()
    c = F.build(roots, db, workers=workers)
    inc = time.perf_counter() - t
    size = sum(p.stat().st_size for p in work.glob("facts.sqlite*"))
    out = {"files": a["files"], "generated_now": n, "generate_s": round(gen, 1), "workers": a["workers"],
           "full_s": round(full, 1), "noop_s": round(noop, 1), "changed": k, "incremental_s": round(inc, 1),
           "by_status": a["by_status"], "tables": a["tables"], "db_mb": round(size / 2**20, 1),
           "peak": _peak_mb(), "cpus": os.cpu_count(), "noop_parsed": b["parsed"], "inc_parsed": c["parsed"]}
    print(json.dumps(out, ensure_ascii=False, indent=1))
    return out


if __name__ == "__main__":
    main(sys.argv[1], int(sys.argv[2]), int(sys.argv[3]) if len(sys.argv) > 3 else None)
