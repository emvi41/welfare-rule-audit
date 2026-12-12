"""M8: 진입점 묶음 내보내기(코드 규칙 저장소)와 이어 하기.

- 한 번에 메모리로 만든 결과(build)와 묶음마다 sqlite 저장소에 쌓은 결과가 규칙·경로·읽기·장부·근거·통계·접점까지 같다.
- 중간에 끊긴 뒤 같은 저장소로 다시 돌리면 끝난 묶음을 건너뛰고 같은 결과를 낸다.
- 저장소의 묶음은 허용한 자료형만 되살린다(임의 객체 거절). 입력 지문이 다르면 이어 하지 않는다.
- 작업 폴더 명령(engine code-rules)이 같은 결과를 내고, 두 번째 실행은 모든 묶음을 건너뛴다.
"""
import json
import pickle
import shutil
import sqlite3
import tempfile
import unittest
from pathlib import Path

from rulekit import facts as F, linker as L, platform as P, store
from rulekit.engine import codeside as C
from rulekit.engine.codepath import stream
from rulekit.engine.codepath.base import CodeError
from rulekit.engine.e2e import Glossary
from rulekit.engine.work import coderules as EC, layout as EL
from tests.scale import measure_paths as M, synth

UNITS = 6


def _make(work: Path):
    roots = {name: work / "src" / name for name in ("online", "batch")}
    for i, (name, root) in enumerate(roots.items()):
        synth.generate(root, UNITS, seed=i, traps=True, system=name)
    F.build([f"{k}={v}" for k, v in roots.items()], work / "facts.sqlite", profile=P.load(), workers=1)
    L.link(work / "facts.sqlite", work / "graph.sqlite", P.load())
    return [f"{k}={v}" for k, v in roots.items()]


def _side(work, g, batch=0):
    prof, db = M.model(work / "facts.sqlite", 7)
    return C.CodeSide(g, EC.reader(work / "facts.sqlite", [f"{k}={work / 'src' / k}" for k in ("online", "batch")]),
                      Glossary(M.GLOSSARY), prof, C._platform(prof), db, {"entry_batch": batch} if batch else None)


def _j(xs):
    return [json.loads(json.dumps(x, ensure_ascii=False, default=str)) for x in xs]


def _of_store(st):
    return {"rules": _j(st.iter_rules()), "paths": _j(st.iter_paths()), "reads": _j(st.iter_reads()),
            "ledger": _j(st.iter_ledger()), "evidence": _j(st.iter_evidence()), "stats": st.final_stats(),
            "points": sorted(map(str, st.points()))}


class StreamTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = Path(tempfile.mkdtemp())
        cls.work = cls.tmp / "w"
        cls.roots = _make(cls.work)
        cls.g = L.Graph(cls.work / "graph.sqlite")
        cs = _side(cls.work, cls.g)
        rules, paths, reads = cs.build()
        cls.ref = {"rules": _j(rules), "paths": _j(paths), "reads": _j(reads), "ledger": _j(cs.ledger),
                   "evidence": _j(cs.evidence.items()), "stats": dict(cs.stats),
                   "points": sorted(map(str, cs.points))}

    @classmethod
    def tearDownClass(cls):
        cls.g.close()
        shutil.rmtree(cls.tmp, ignore_errors=True)

    def _sql(self, name, batch, stop_after=0, fp="fp"):
        st = stream.SqlStore(self.tmp / name)
        cs = _side(self.work, self.g, batch)

        def prog(phase, k, n):
            if stop_after and phase == "walk" and k == stop_after:
                raise KeyboardInterrupt("멈춤 모의")
        try:
            cs.export(st, fingerprint=fp, progress=prog)
            return _of_store(st), st.done_count()
        finally:
            st.close()

    def test_reference_is_not_empty(self):
        self.assertGreater(len(self.ref["rules"]), 10)
        self.assertGreater(len(self.ref["paths"]), 5)

    def test_one_batch_and_many_batches_equal_build(self):
        for batch in (0, 3):
            out, _ = self._sql(f"s{batch}.sqlite", batch)
            for k in self.ref:
                self.assertEqual(out[k], self.ref[k], f"batch={batch} {k}")

    def test_interrupted_export_resumes_to_the_same_result(self):
        with self.assertRaises(KeyboardInterrupt):
            self._sql("r.sqlite", 2, stop_after=3)
        st = stream.SqlStore(self.tmp / "r.sqlite")
        try:
            self.assertEqual(st.done_count(), 3)
            self.assertFalse(st.finished())
        finally:
            st.close()
        out, done = self._sql("r.sqlite", 2)
        for k in self.ref:
            self.assertEqual(out[k], self.ref[k], k)

    def test_other_fingerprint_or_batch_is_refused(self):
        with self.assertRaises(KeyboardInterrupt):
            self._sql("f.sqlite", 2, stop_after=1)
        with self.assertRaises(CodeError):
            self._sql("f.sqlite", 2, fp="other")
        with self.assertRaises(CodeError):
            self._sql("f.sqlite", 3)

    def test_store_refuses_foreign_objects(self):
        import os
        for bad in (pickle.dumps(os.system, protocol=5), pickle.dumps(shutil.rmtree, protocol=5),
                    pickle.dumps(sqlite3.Row, protocol=5)):
            with self.assertRaises(CodeError):
                stream.loads(bad)
        self.assertEqual(stream.loads(stream.dumps({"a": (1, frozenset({2}))})), {"a": (1, frozenset({2}))})


class WorkFolderTest(unittest.TestCase):
    """engine code-rules: 작업 폴더의 색인·그래프·엔진 입력으로, 이어 하기와 입력 지문."""

    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.work = self.tmp / "w"
        self.roots = _make(self.work)
        for src, key in (("facts.sqlite", "code_facts"), ("graph.sqlite", "code_link")):
            dst = store.path(self.work, key)
            dst.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(self.work / src, dst)
        prof, db = M.model(self.work / "facts.sqlite", 7)
        EL.write_json(EL.path(self.work, "input"), {"code": {"format": C.FORMAT, "glossary": M.GLOSSARY,
                                                             "profile": prof, "db": db, "limits": {}}})

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def test_run_twice_resumes_everything_and_reads_back(self):
        a = EC.run(self.work, self.roots, batch=4)
        self.assertTrue(a["ok"])
        self.assertEqual(a["resumed_batches"], 0)
        b = EC.run(self.work, self.roots, batch=4)
        self.assertGreater(b["resumed_batches"], 0)
        self.assertEqual(a["counts"], b["counts"])
        rules, paths, reads, meta = C.from_store(EL.path(self.work, "code_store"))
        self.assertEqual(len(rules), a["counts"]["rules"])
        self.assertEqual(len(paths), a["counts"]["paths"])
        # 판정·보고서만 할 때(3단계)는 장부를 읽지 않는다. 나머지는 같다(§20.30)
        r2, p2, d2, m2 = C.from_store(EL.path(self.work, "code_store"), ledger=False)
        self.assertEqual((r2, p2, d2), (rules, paths, reads))
        self.assertIsNone(m2["ledger"])
        self.assertTrue(isinstance(meta["ledger"], list))
        self.assertEqual({k: v for k, v in m2.items() if k != "ledger"}, {k: v for k, v in meta.items() if k != "ledger"})
        # 묶음 크기가 다르면 저장소를 다시 쓰라고 거절, reset이면 처음부터
        with self.assertRaises(CodeError):
            EC.run(self.work, self.roots, batch=5)
        c = EC.run(self.work, self.roots, batch=5, reset=True)
        self.assertEqual(c["counts"], a["counts"])

    def test_missing_index_or_input_is_reported(self):
        store.path(self.work, "code_link").unlink()
        with self.assertRaises(ValueError):
            EC.run(self.work, self.roots)


if __name__ == "__main__":
    unittest.main()
