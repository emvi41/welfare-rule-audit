"""정렬 이후 단계 전체 규모 실측(설계도 §15, §18 M9). 사람·개발자용, 시험 묶음에 들지 않는다.

    python -X utf8 -m tests.scale.measure_after <작업 폴더> <시스템당 업무 단위 수> [묶음 크기=2000] [--reuse] [--align]

M8과 같은 합성 소스(두 시스템, 함정 포함)를 색인·연결하고 코드 규칙을 작업 폴더 저장소(`SqlStore`, 묶음 처리)로 낸 뒤,
그 저장소를 읽는 뒤 단계를 단계별로 잰다: 저장소 읽기(`codeside.from_store`) → IR 묶음(`bundle_of`) → 판정
(`pipeline`) → 보고서 모형(`stage3.assemble`) → HTML(`stage3.render`). 단계마다 걸린 시간과 그때까지의 최대 메모리
(프로세스 최대 RSS)를 낸다. 지침 쪽은 합성 효과(지급 여부·조사 상태)마다 사업별 지침 규칙을 둔다(사내 값이 아니다).
`--reuse`는 같은 폴더의 색인·그래프·저장소를 다시 쓴다(뒤 단계만 다시 잴 때). `--align`은 3단계(`stage3.build`)와 같이
정렬 층(`align.build`)이 묶음을 다시 쓰고 짝을 만든 뒤 판정한다(사전은 합성 용어집).

용어가 합성 용어집의 물리 이름으로 이미 이어져 있어 정렬(`align`) 대기 항목은 없다. 정렬 층의 규모는 정렬 대기 항목 수에
비례하고(§20.27), 여기서 재는 것은 코드 규칙 전체를 읽는 묶음·판정·보고서다.
"""
from __future__ import annotations

import gc
import hashlib
import json
import sys
import time
from pathlib import Path

from rulekit import facts as F, linker as L, platform as P
from rulekit.engine import codeside as C
from rulekit.engine import pipeline as pl
from rulekit.engine import align, stage3
from rulekit.engine.codepath.stream import SqlStore
from rulekit.engine.e2e import Glossary
from tests.scale import synth
from tests.scale.measure_paths import GLOSSARY, model, reader


def _peak_mb():
    """이 프로세스의 최대 RSS(MB). Linux는 /proc의 VmHWM(exec 뒤 새로 셈), 없으면 getrusage, Windows는 None."""
    try:
        for line in Path("/proc/self/status").read_text().splitlines():
            if line.startswith("VmHWM:"):
                return round(int(line.split()[1]) / 1024, 1)
    except OSError:
        pass
    try:
        import resource
        return round(resource.getrusage(resource.RUSAGE_SELF).ru_maxrss / 1024, 1)
    except ImportError:                       # Windows: 작업 관리자 등으로 따로 잰다
        return None


def guide_rules(programs) -> list:
    """사업마다 지급 결정(Y·N)·조사 상태 지침 규칙(허용·필수 짝). 합성 소스의 효과 열(PAY_YN, INV_STAT)·맥락(사업)에 맞춘다."""
    old = {"term": "T:AGE", "subject": "self", "op": ">=", "value": 65}
    poor = {"term": "T:INC", "subject": "self", "op": "<=", "value": 100}
    out = []
    for prog in programs:
        for term, value, when in (("T:PAY", "Y", {"and": [old, poor]}), ("T:PAY", "N", {"not": {"and": [old, poor]}}),
                                  ("T:INV", "01", old)):
            for role in ("GRANT", "REQUIRE"):
                out.append({"id": f"g.{prog}.{term}.{value}.{role}", "kind": "ELIGIBILITY", "role": role, "when": when,
                            "then": [{"type": "decide", "term": term, "value": value}], "context": {"program": prog}})
    return out


def build_store(work: Path, units: int, batch: int, reuse: bool) -> dict:
    out = {}
    roots = {name: work / "src" / name for name in ("online", "batch")}
    if not reuse:
        t = time.perf_counter()
        out["generated"] = sum(synth.generate(root, units, seed=i, traps=True, system=name)
                               for i, (name, root) in enumerate(roots.items()))
        for p in list(work.glob("facts.sqlite*")) + list(work.glob("graph.sqlite*")) + list(work.glob("store.sqlite*")):
            p.unlink()
        prof = P.load()
        F.build([f"{k}={v}" for k, v in roots.items()], work / "facts.sqlite", profile=prof)
        L.link(work / "facts.sqlite", work / "graph.sqlite", prof)
        out["index_link_s"] = round(time.perf_counter() - t, 1)
    prof, db = model(work / "facts.sqlite")
    store = work / "store.sqlite"
    st = SqlStore(store)
    try:
        if not st.finished():
            t = time.perf_counter()
            g = L.Graph(work / "graph.sqlite")
            try:
                cs = C.CodeSide(g, reader(work / "facts.sqlite", work / "src"), Glossary(GLOSSARY), prof,
                                C._platform(prof), db, {"entry_batch": batch})
                cs.export(st, fingerprint=f"scale-{units}-{batch}")
            finally:
                g.close()
            out["export_s"] = round(time.perf_counter() - t, 1)
        out["store_mb"] = round(store.stat().st_size / 2 ** 20, 1)
        out["counts"] = {k: st.con.execute(f"SELECT count(*) FROM {k}").fetchone()[0] for k in ("rules", "paths")}
    finally:
        st.close()
    out["peak_mb_store"] = _peak_mb()
    return out, prof, db


def after(work: Path, prof: dict, db: dict, aligned: bool = False) -> dict:
    """저장소를 읽는 뒤 단계. 이 함수만 따로 새 프로세스에서 돌려야 최대 메모리가 뒤 단계의 값이다."""
    steps = {}

    def mark(name, t):
        gc.collect()
        steps[name] = {"s": round(time.perf_counter() - t, 1), "peak_mb": _peak_mb()}

    progs = sorted({v["program"] for v in prof.get("menu", {}).values()})
    data = {"format": C.FORMAT, "glossary": GLOSSARY, "profile": prof, "db": db, "guide": guide_rules(progs),
            "store": str(work / "store.sqlite")}
    t = time.perf_counter()
    crules, paths, reads, meta = C.from_store(data["store"], ledger=False)     # 3단계와 같이 장부는 읽지 않음
    mark("store_read", t)
    sizes = {"code_rules": len(crules), "paths": len(paths), "reads": len(reads)}
    t = time.perf_counter()
    bundle, meas = C.bundle_of(data, Glossary(GLOSSARY), crules, paths, reads, meta)
    del crules, paths, reads, meta
    mark("bundle", t)
    finish = None
    if aligned:                                # 3단계와 같은 순서: 정렬 층이 묶음을 다시 쓰고 짝을 만든다
        t = time.perf_counter()
        bundle.pop("pairs", None)
        bundle.pop("align", None)
        rec = align.build({"format": align.FORMAT, "bundle": bundle, "points": list(meas["points"]),
                           "dictionary": {"terms": [dict(g, name=g["id"]) for g in GLOSSARY]}})
        bundle = rec.pop("bundle")
        finish = lambda got, pipe: align.finish(rec, got, pipe)  # noqa: E731
        sizes["pairs"] = len(rec["pairs"])
        mark("align", t)
    t = time.perf_counter()
    p = pl.Pipeline(pl.load(bundle, consume=True))
    del bundle
    out = p.run()
    if finish is not None:
        out = finish(out, p)
    members = dict(p.members())
    mark("judge", t)
    sizes["verdicts"] = len(out)
    t = time.perf_counter()
    model_ = stage3.assemble(out, members, {r.id: r for r in p.b.rules}, code_ev=meas["evidence"])
    mark("assemble", t)
    t = time.perf_counter()
    html = stage3.render(model_)
    bad = stage3.check_html(model_, html)
    mark("render", t)
    sizes["html_mb"] = round(len(html.encode("utf-8")) / 2 ** 20, 1)
    sizes["html_check"] = bad or "통과"
    sizes["verdicts_sha"] = hashlib.sha256(json.dumps(out, ensure_ascii=False, sort_keys=True, default=str)
                                           .encode("utf-8")).hexdigest()[:16]
    sizes["html_sha"] = hashlib.sha256(html.encode("utf-8")).hexdigest()[:16]
    sizes["by_category"] = model_["summary"]["by_category"]
    return {"steps": steps, "sizes": sizes}


def main(argv):
    args = [a for a in argv if not a.startswith("--")]
    work, units = Path(args[0]), int(args[1])
    batch = int(args[2]) if len(args) > 2 else 2000
    work.mkdir(parents=True, exist_ok=True)
    if "--after-only" in argv:                 # 새 프로세스: 뒤 단계만(최대 메모리를 섞지 않음)
        prof, db = model(work / "facts.sqlite")
        return after(work, prof, db, "--align" in argv)
    res, _, _ = build_store(work, units, batch, "--reuse" in argv)
    import subprocess
    t = time.perf_counter()
    r = subprocess.run([sys.executable, "-X", "utf8", "-m", "tests.scale.measure_after", str(work), str(units),
                        str(batch), "--after-only"] + (["--align"] if "--align" in argv else []), capture_output=True, text=True, encoding="utf-8")
    if r.returncode:
        raise SystemExit(r.stderr[-3000:])
    res["after"] = json.loads(r.stdout)
    res["after_total_s"] = round(time.perf_counter() - t, 1)
    return res


if __name__ == "__main__":
    print(json.dumps(main(sys.argv[1:]), ensure_ascii=False, indent=1))
