"""사실 색인 facts-1(설계도 §9.3, M2): 인코딩·줄 끝·증분·병렬·오류 장부."""
import shutil
import sqlite3
import tempfile
import unittest
from pathlib import Path

from rulekit import facts as F
from tests.scale import synth

JAVA = """package p;
// 노인 지급 판단
public class S {
    public void decide(java.util.Map m) {
        if (m.get("age") != null) {
            commonDao.update("Pay.decide", m);
        }
    }
}
"""


class DecodeTest(unittest.TestCase):
    def test_policy(self):
        self.assertEqual(F.decode("가".encode("utf-8"))[1], "utf-8")
        self.assertEqual(F.decode(b"\xef\xbb\xbf" + "가".encode("utf-8"))[1], "utf-8-sig")
        self.assertEqual(F.decode("가".encode("utf-16"))[1], "utf-16")
        b, enc, err = F.decode("노인".encode("cp949"))
        self.assertEqual((b.decode("utf-8"), enc, err), ("노인", "cp949", None))
        b, enc, err = F.decode(b"\x80\xff\xfe\x81")
        self.assertIsNone(b)
        self.assertIn("모두 실패", err)                               # 글자를 바꿔 끼우지 않고 오류 장부로

    def test_newline_independent(self):
        lf = F.index_file("a/S.java", JAVA.encode("utf-8"))
        crlf = F.index_file("a/S.java", JAVA.replace("\n", "\r\n").encode("utf-8"))
        cr = F.index_file("a/S.java", JAVA.replace("\n", "\r").encode("utf-8"))
        cp = F.index_file("a/S.java", JAVA.replace("\n", "\r\n").encode("cp949"))
        self.assertEqual(lf["status"], "ok")
        self.assertEqual(lf["facts"], crlf["facts"])
        self.assertEqual(lf["facts"], cr["facts"])
        self.assertEqual(lf["facts"], cp["facts"])                   # 인코딩이 달라도 사실은 같다
        upd = next(c for c in lf["facts"]["calls"] if c["name"] == "update")
        self.assertEqual((upd["line"], upd["str_args"]), (6, [[0, [["lit", "Pay.decide"]]]]))
        self.assertNotIn("dao_calls", lf["facts"])                   # DAO 여부는 파서가 이름으로 정하지 않는다(연결이 배움)
        self.assertNotEqual(lf["sha256"], crlf["sha256"])


class BuildTest(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="rkf-"))
        self.src = self.tmp / "src"
        self.n = synth.generate(self.src / "online", units=6, seed=1)
        synth.generate(self.src / "batch", units=4, seed=2)
        self.roots = [f"online={self.src / 'online'}", f"batch={self.src / 'batch'}"]

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def test_incremental_and_parallel(self):
        db = self.tmp / "facts.sqlite"
        a = F.build(self.roots, db, workers=1)
        self.assertEqual(a["parsed"], a["files"])
        self.assertGreater(a["tables"]["call_sites"], 0)
        self.assertGreater(a["tables"]["statements"], 0)
        self.assertGreater(a["tables"]["submissions"], 0)
        self.assertEqual(set(a["by_status"]) - {"ok", "skipped", "error"}, set())
        self.assertIn("cp949", a["encodings"])
        self.assertEqual(len(F.error_ledger(db)), a["by_status"].get("error", 0))
        self.assertGreaterEqual(a["by_status"].get("error", 0), 1)        # 생성기가 둔 깨진 파일
        # 다시 돌리면 아무것도 읽지 않는다
        b = F.build(self.roots, db, workers=1)
        self.assertEqual((b["unchanged"], b["parsed"]), (b["files"], 0))
        # 바꾸기·지우기·더하기·시각만 바뀐 파일
        files = sorted(p for p in (self.src / "online").rglob("*.java") if p.name != "Broken.java")
        files[0].write_bytes(files[0].read_bytes() + b"\n// changed\n")
        files[1].unlink()
        (self.src / "online" / "New.java").write_text(JAVA, encoding="utf-8")
        t = files[2].stat()
        import os
        os.utime(files[2], ns=(t.st_atime_ns, t.st_mtime_ns + 10_000_000_000))
        c = F.build(self.roots, db, workers=1)
        self.assertEqual((c["parsed"], c["removed"], c["hash_same"]), (2, 1, 1))
        con = sqlite3.connect(str(db))
        gone = files[1].relative_to(self.src / "online").as_posix()
        self.assertEqual(con.execute("SELECT COUNT(*) FROM members WHERE rel = ?", ("online/" + gone,)).fetchone()[0], 0)
        con.close()
        # 병렬(spawn)과 직렬의 결과가 같다
        db2 = self.tmp / "par.sqlite"
        p = F.build(self.roots, db2, workers=2, batch=7, min_parallel=1)
        self.assertEqual(p["workers"], 2)
        self.assertEqual(F.results(db), F.results(db2))
        self.assertEqual(F.digest(db), F.digest(db2))

    def test_api_index(self):
        from rulekit import api
        work = self.tmp / "w"
        r = api.code_index(work, self.roots, workers=1)
        self.assertTrue(r["ok"], r)
        self.assertEqual(r["errors_total"], r["by_status"].get("error", 0))
        self.assertTrue(all("why" in e or "error" in e for e in r["errors"]))
        self.assertFalse(api.code_index(work, [])["ok"])
        self.assertFalse(api.code_index(work, [str(self.src / "online"), str(self.src / "batch")])["ok"])  # 이름 없음

    def test_rows_give_back_parser_facts(self):
        db = self.tmp / "facts.sqlite"
        F.build(self.roots, db, workers=1)
        res = F.results(db)
        n = 0
        for field, table in F.TABLES.items():
            got = {}
            for x in F.rows(db, table):
                got.setdefault(x["file"] if "file" in x else None, []).append(x)
            for rel, r in res.items():
                v = r.get(field)
                if isinstance(v, list) and v and all(isinstance(e, dict) and e.get("file") == rel for e in v):
                    self.assertEqual(got.get(rel), v, (table, rel))
                    n += 1
        self.assertGreater(n, 0)
        one = F.rows(db, "atoms")[0]
        self.assertEqual(F.rows(db, "atoms", rel=one["file"], id=one["id"])[0], one)
        with self.assertRaises(ValueError):
            F.rows(db, "files; DROP TABLE x")

    def test_system_split_and_results(self):
        db = self.tmp / "facts.sqlite"
        F.build(self.roots, db, workers=1)
        r = F.results(db)
        self.assertTrue(all(k.startswith(("online/", "batch/")) for k in r))
        self.assertNotEqual(F.digest(db, "online"), F.digest(db, "batch"))


if __name__ == "__main__":
    unittest.main()
