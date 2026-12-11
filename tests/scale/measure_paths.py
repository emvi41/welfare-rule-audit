"""경로 합성 규모 실측(설계도 §18 M4.5). 사람·개발자용, 시험 묶음에는 작은 규모만 든다(`tests/test_scale_paths.py`).

    python -X utf8 -m tests.scale.measure_paths <작업 폴더> <시스템당 업무 단위 수> [작업자 수] [--reuse]

시스템 두 개(online·batch)를 함정 포함으로 합성해 사실 색인 → 연결 → 코드 규칙(`code-1` 경로 합성)까지 돌리고,
진입점마다 경로 수, 상한 초과(`truncated`) 비율, 효과·규칙·장부 종류, 경로 합성 시간과 최대 메모리를 잰다.
`--reuse`는 같은 폴더의 사실 색인·그래프를 다시 쓴다(경로 합성만 다시 잴 때).

용어 사전·테이블 명세·메뉴는 합성 소스의 열 이름에서 만든다(사내 값이 아니다). 메뉴는 화면 열에 하나를 비워 맥락 미상
경로가 장부로 가는지도 본다.
"""
from __future__ import annotations

import json
import sqlite3
import statistics
import sys
import time
from collections import Counter
from pathlib import Path

from rulekit import facts as F, linker as L, platform as P
from rulekit.engine import codeside as C
from rulekit.engine.e2e import Glossary
from rulekit.engine.ir import cond_from_json
from tests.scale import synth

GLOSSARY = [
    {"id": "T:AGE", "domain": "int", "physical": ["AGE"]},
    {"id": "T:INC", "domain": "money", "null": {"nullable": True}, "physical": ["INCOME_AMT"]},
    {"id": "T:PROP", "domain": "money", "physical": ["PROPERTY_AMT"]},
    {"id": "T:PAY", "domain": "code", "codes": ["Y", "N"], "physical": ["PAY_YN"]},
    {"id": "T:INV", "domain": "code", "codes": ["01", "09", "Y"], "null": {"nullable": True}, "physical": ["INV_STAT"]},
    {"id": "T:STOP", "domain": "code", "codes": ["01", "02"], "null": {"nullable": True}, "physical": ["STOP_RSN_CD"]},
    {"id": "T:BIZ", "domain": "code", "physical": ["BIZ_CD"]},
    {"id": "T:YEAR", "domain": "int", "physical": ["YEAR_CD"]},
    {"id": "T:DSBL", "domain": "code", "codes": ["Y", "N"], "physical": ["DSBL_YN"]},
    {"id": "T:DCDT", "domain": "date", "null": {"nullable": True}, "physical": ["DECIDE_DT"]},
]

PROFILE = {
    "map_getters": ["get", "getString", "getInt", "getValue"],
    "value_preserving_calls": ["Integer.parseInt", "Long.parseLong", "String.valueOf"],
    "row_binding": {"applicant_keys": ["APPL_ID"]},
}


def _peak_mb():
    try:
        import resource
        return round(resource.getrusage(resource.RUSAGE_SELF).ru_maxrss / 1024, 1)
    except ImportError:
        return None


def _q(xs, p):
    if not xs:
        return 0
    xs = sorted(xs)
    return xs[min(len(xs) - 1, int(p * len(xs)))]


class _Measured(C.CodeSide):
    """진입점마다 경로 수와 걷기 시간을 적는다(동작은 그대로)."""

    def __init__(self, *a, **k):
        super().__init__(*a, **k)
        self.per_entry, self.walk_s = [], 0.0

    def trails(self, entry):
        t = time.perf_counter()
        before = self.stats["truncated"]
        out = super().trails(entry)
        self.walk_s += time.perf_counter() - t
        self.per_entry.append((len(out), self.stats["truncated"] - before))
        return out


def reader(facts_db, base):
    """(시스템, 상대 경로) → 글자. 상대 경로는 색인 뿌리들의 공통 상위(base) 기준이고, 사실 색인이 정한 인코딩으로
    읽는다(합성 소스의 CP949 파일)."""
    con = sqlite3.connect(facts_db)
    enc = {(s, r): e for s, r, e in con.execute("SELECT system, rel, encoding FROM files")}
    con.close()

    def read(system, rel):
        e = enc.get((system, rel))
        p = base / rel
        if e is None or not p.exists():
            return None
        return p.read_bytes().decode(e)
    return read


def model(facts_db, menu_skip=7):
    """색인된 합성 소스에서 경로 합성에 넣을 (프로필, 테이블 명세, 메뉴)를 만든다."""
    con = sqlite3.connect(facts_db)
    rels = [(s, r) for s, r in con.execute("SELECT system, rel FROM files WHERE rel LIKE '%.clx'")]
    mappers = [r for s, r in con.execute("SELECT system, rel FROM files WHERE rel LIKE '%Mapper.xml'")]
    con.close()
    menu = {}
    for i, (s, r) in enumerate(sorted(rels)):
        if menu_skip and i % menu_skip == menu_skip - 1:
            continue                       # 맥락 미상(메뉴에 없는 화면)
        menu[f"{s}:{r}"] = {"program": f"P{i % 5}"}
    cols = [synth._col(f) for f in synth.FIELDS]
    tables = sorted({f"T_{Path(m).stem[:-len('Mapper')].upper()}" for m in mappers})
    db = {"tables": [{"table": t, "keys": ["APPL_ID"], "columns": [{"name": c} for c in cols]} for t in tables]}
    prof = dict(PROFILE, menu=menu)
    return prof, db


def paths(work, cfg=None, menu_skip=7) -> dict:
    facts_db, graph_db = work / "facts.sqlite", work / "graph.sqlite"
    prof, db = model(facts_db, menu_skip)
    plat = C._platform(prof)
    g = L.Graph(graph_db)
    try:
        t = time.perf_counter()
        cs = _Measured(g, reader(facts_db, work / "src"), Glossary(GLOSSARY), prof, plat, db, cfg)
        rules, ps, reads = cs.build()
        total = time.perf_counter() - t
    finally:
        g.close()
    per = [n for n, _ in cs.per_entry]
    trunc_entries = sum(1 for _, k in cs.per_entry if k)
    kinds = Counter(x["kind"] for x in cs.ledger)
    reasons = Counter(x.get("reason", "")[:60] for x in cs.ledger if x["kind"] == "unresolved_statement")
    opaque = Counter(a.kind for r in rules for a in C._walk_atoms(cond_from_json(r["when"])))
    return {"entries": len(per), "trails": sum(per), "trails_per_entry": {
                "mean": round(statistics.fmean(per), 2) if per else 0, "p50": _q(per, .5), "p99": _q(per, .99),
                "max": max(per or [0])},
            "truncated_events": cs.stats["truncated"], "truncated_entries": trunc_entries,
            "truncated_ratio": round(trunc_entries / len(per), 6) if per else 0,
            "limits": cs.cfg, "stats": cs.stats, "rules": len(rules), "paths": len(ps), "reads": len(reads),
            "atoms_in_rules": dict(opaque), "rules_with_atoms": sum(
                1 for r in rules if next(C._walk_atoms(cond_from_json(r["when"])), None)), "ledger": dict(kinds), "unresolved_reasons": dict(reasons.most_common(10)),
            "walk_s": round(cs.walk_s, 1), "build_s": round(total, 1),
            "ms_per_entry": round(1000 * total / len(per), 2) if per else 0, "peak_mb": _peak_mb()}


def main(work, units, workers=None, reuse=False, cfg=None):
    work = Path(work)
    roots = {name: work / "src" / name for name in ("online", "batch")}
    out = {}
    if not reuse:
        t0 = time.perf_counter()
        n = sum(synth.generate(root, units, seed=i, traps=True, system=name)
                for i, (name, root) in enumerate(roots.items()))
        out["generated"], out["generate_s"] = n, round(time.perf_counter() - t0, 1)
        for p in list(work.glob("facts.sqlite*")) + list(work.glob("graph.sqlite*")):
            p.unlink()
        prof = P.load()
        t = time.perf_counter()
        a = F.build([f"{k}={v}" for k, v in roots.items()], work / "facts.sqlite", profile=prof, workers=workers)
        out["files"], out["index_s"] = a["files"], round(time.perf_counter() - t, 1)
        t = time.perf_counter()
        L.link(work / "facts.sqlite", work / "graph.sqlite", prof)
        out["link_s"] = round(time.perf_counter() - t, 1)
        out["peak_mb_before_paths"] = _peak_mb()
    out.update(paths(work, cfg))
    return out


if __name__ == "__main__":
    args = [a for a in sys.argv[1:] if not a.startswith("--")]
    print(json.dumps(main(args[0], int(args[1]), int(args[2]) if len(args) > 2 else None, "--reuse" in sys.argv),
                     ensure_ascii=False, indent=1))
