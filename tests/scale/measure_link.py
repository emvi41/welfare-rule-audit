"""연결(link-1) 규모 실측(설계도 §18 M3). 사람·개발자용, 시험 묶음에 들지 않는다.

    python -X utf8 -m tests.scale.measure_link <작업 폴더> <시스템당 업무 단위 수> [작업자 수]

시스템 두 개(online·batch)를 함정 포함으로 합성하고 생성 규칙의 정답 간선을 모은 뒤, 사실 색인 → 연결 시간과
최대 메모리, 정답 간선 누락·잘못 이은 간선 수를 잰다.
"""
from __future__ import annotations

import json
import sys
import time
from pathlib import Path

from rulekit import facts as F, linker as L, platform as P
from tests.scale import synth


def _peak_mb():
    try:
        import resource
        return round(resource.getrusage(resource.RUSAGE_SELF).ru_maxrss / 1024, 1)
    except ImportError:
        return None


def main(work, units, workers=None):
    work = Path(work)
    truth, roots, n = [], [], 0
    t0 = time.perf_counter()
    for i, name in enumerate(("online", "batch")):
        root = work / "src" / name
        n += synth.generate(root, units, seed=i, traps=True, truth=truth, system=name)
        roots.append(f"{name}={root}")
    gen = time.perf_counter() - t0
    prof = P.load()
    for p in list(work.glob("facts.sqlite*")) + list(work.glob("graph.sqlite*")):
        p.unlink()
    t = time.perf_counter()
    a = F.build(roots, work / "facts.sqlite", profile=prof, workers=workers)
    idx = time.perf_counter() - t
    mem_before = _peak_mb()
    t = time.perf_counter()
    st = L.link(work / "facts.sqlite", work / "graph.sqlite", prof)
    lk = time.perf_counter() - t
    g = L.Graph(work / "graph.sqlite")
    missing = [x for x in truth if x[2] and x[2] not in g.edge(x[0], x[1])]
    wrong = [x for x in truth if x[2] is None and g.edge(x[0], x[1])]
    gaps = g.gaps()
    g.close()
    out = {"files": a["files"], "generated": n, "generate_s": round(gen, 1), "index_s": round(idx, 1),
           "link_s": round(lk, 1), "peak_mb_before_link": mem_before, "peak_mb": _peak_mb(),
           "graph_mb": round(sum(p.stat().st_size for p in work.glob("graph.sqlite*")) / 1e6, 1),
           "truth_edges": sum(1 for x in truth if x[2]), "truth_absent": sum(1 for x in truth if x[2] is None),
           "missing": len(missing), "wrong": len(wrong), "missing_examples": missing[:5], "wrong_examples": wrong[:5],
           "gaps": [(x["kind"], x["ref"], x["count"]) for x in gaps[:20]], "gap_kinds": st["gaps"],
           "nodes": st["nodes"], "edges": st["edges"], "edges_by_via": st["edges_by_via"],
           "dao_learned": st["dao_learned"], "link_stats": {k: v for k, v in st.items() if k.endswith("_s")}}
    print(json.dumps(out, ensure_ascii=False, indent=1))


if __name__ == "__main__":
    main(sys.argv[1], int(sys.argv[2]), int(sys.argv[3]) if len(sys.argv) > 3 else None)
