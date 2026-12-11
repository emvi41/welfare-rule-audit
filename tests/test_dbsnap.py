"""DB 스냅샷 snapshot-1(설계도 §9.9, M2) 단위 시험. 사례 수준 시험은 코퍼스 db층(tests/corpus/db_cases.py)."""
import json
import re
import shutil
import tempfile
import unittest
from pathlib import Path

from rulekit import dbsnap as D
from rulekit import readonly as RO
from tests.corpus import db_cases as C

COLS = [{"name": "BIZ_CD", "type": "VARCHAR2", "data_length": 10}, {"name": "YEAR_CD", "type": "VARCHAR2", "data_length": 4},
        {"name": "AMT", "type": "NUMBER", "data_length": 22}, {"name": "REG_DT", "type": "DATE", "data_length": 7}]
NLS = {"NLS_CHARACTERSET": "KO16MSWIN949", "NLS_NCHAR_CHARACTERSET": "AL16UTF16"}


def spec(**kw):
    return {"table": "RK_TEST.CRIT_AMT", "columns": COLS, "keys": ["BIZ_CD", "YEAR_CD"], "where": "YEAR_CD = '2026'"} | kw


class SerializeTest(unittest.TestCase):
    def test_length_prefix_bytes(self):
        # 손으로 적은 바이트: '가나'는 CP949 4바이트, NULL은 -1:, 구분자 글자는 값의 일부
        self.assertEqual(D.serialize(["가나", None, "a|b"], "cp949"), b"4:\xb0\xa1\xb3\xaa-1:3:a|b")
        self.assertEqual(D.serialize(["가나"], "utf-8"), "6:가나".encode("utf-8"))
        self.assertNotEqual(D.serialize(["a|b", "c"], "utf-8"), D.serialize(["a", "b|c"], "utf-8"))

    def test_cesu8_outside_bmp_is_refused(self):
        self.assertEqual(D.encode("가", "cesu-8"), "가".encode("utf-8"))
        with self.assertRaises(UnicodeEncodeError):
            D.encode("\U0001F600", "cesu-8")

    def test_group_hash_is_hash_of_hex(self):
        cells = ["1", "가", None]
        g = [[0, 1], [2]]
        want = D.sha_hex((D.sha_hex(D.serialize(cells[:2], "cp949")) + D.sha_hex(D.serialize(cells[2:], "cp949"))).encode())
        self.assertEqual(D.row_hash(cells, g, "cp949"), want)


class QueryTest(unittest.TestCase):
    def setUp(self):
        self.p = D.Plan(spec(), NLS)

    def test_all_queries_are_read_only(self):
        p = self.p
        for q in (p.nls_sql(), p.scn_sql(), p.totals_sql(), p.totals_sql("123"), p.page_sql(), p.page_sql("123"),
                  p.page_sql("77", "AAAR3sAAEAAAACXAAA")):
            self.assertTrue(RO.check_sql(q)["ok"], q)

    def test_first_page_has_no_rowid_condition(self):
        self.assertNotIn("CHARTOROWID", self.p.page_sql("123"))
        q = self.p.page_sql("123", "AAAR3sAAEAAAACXAAA")
        self.assertIn("t.ROWID > CHARTOROWID('AAAR3sAAEAAAACXAAA')", q)
        self.assertIn("AS OF SCN 123 t", q)
        self.assertIn("WHERE RN <= 500", q)

    def test_same_condition_and_point_in_every_query(self):
        for q in (self.p.totals_sql("9"), self.p.page_sql("9"), self.p.page_sql("9", "AAAR3sAAEAAAACXAAA")):
            self.assertIn("WHERE (YEAR_CD = '2026')", q)
            self.assertIn("AS OF SCN 9 t", q)

    def test_fixed_formats(self):
        q = self.p.page_sql()
        self.assertIn("TO_CHAR(t.AMT, 'TM9', 'NLS_NUMERIC_CHARACTERS=''.,''')", q)
        self.assertIn("TO_CHAR(t.REG_DT, 'YYYYMMDDHH24MISS')", q)
        self.assertIn("STANDARD_HASH(", q)
        self.assertNotIn("ORA_HASH", q)

    def test_injection_refused(self):
        for bad in ("T; DROP TABLE X", "T t", "1T"):
            with self.assertRaises(D.SnapshotError):
                D.Plan(spec(table=bad))
        with self.assertRaises(D.SnapshotError):
            self.p.page_sql(None, "') OR 1=1 --")
        with self.assertRaises(D.SnapshotError):
            self.p.page_sql("1 OR 1=1")
        with self.assertRaises(D.SnapshotError):
            D.Plan(spec(columns=COLS + [{"name": "A B", "type": "NUMBER"}]))

    def test_groups_keep_each_expression_under_limit(self):
        cols = [{"name": f"D{i}", "type": "VARCHAR2", "data_length": 1500} for i in range(7)]
        p = D.Plan({"table": "T", "columns": cols, "keys": ["D0"]}, NLS)
        self.assertGreater(len(p.groups), 1)
        for g in p.groups:
            self.assertLessEqual(sum(p.max_bytes(p.values[i]) for i in g), p.limit)
        self.assertFalse(p.weak)

    def test_weak_reasons(self):
        self.assertTrue(D.Plan(spec(columns=COLS + [{"name": "NOTE", "type": "CLOB"}]), NLS).weak)
        self.assertTrue(D.Plan(spec(), {"NLS_CHARACTERSET": "XX_UNKNOWN"}).weak)
        self.assertTrue(D.Plan(spec(columns=COLS + [{"name": "NM", "type": "NVARCHAR2", "char_length": 10}]), NLS).weak)
        self.assertFalse(D.Plan(spec(columns=COLS + [{"name": "NM", "type": "NVARCHAR2", "char_length": 10}]),
                                {"NLS_CHARACTERSET": "AL32UTF8"}).weak)
        self.assertFalse(D.Plan(spec(), {"NLS_CHARACTERSET": "XX_UNKNOWN"}, codecs={"XX_UNKNOWN": "cp949"}).weak)

    def test_number_must_come_as_text(self):
        with self.assertRaises(D.SnapshotError):
            self.p.cells({"C1": "B1", "C2": "2026", "C3": 1.5, "C4": None})


class SessionTest(unittest.TestCase):
    def _db(self, n=12):
        return C.FakeOracle(C.COLS, C._rows(n))

    def test_resume_from_saved_state(self):
        db = self._db(1200 // 7 * 7)
        reps = [{"rows": db.nls}, {"rows": C.SCN}] + db.attempt(500)[0]
        s = D.Session(db.spec(["BIZ_CD", "YEAR_CD", "HHLD_CNT"]))
        s.next()
        for r in reps[:4]:
            s.put(r.get("rows"), r.get("failed"))
        saved = json.loads(json.dumps(s.state, ensure_ascii=False))
        s2 = D.Session(None, state=saved)
        nxt = s2.next()
        self.assertEqual(nxt["step"], "page")
        self.assertIn("CHARTOROWID", nxt["sql"])
        for r in reps[4:]:
            nxt = s2.put(r.get("rows"), r.get("failed"))
        self.assertEqual(nxt["status"], "accepted")
        self.assertEqual(s2.state["snapshot"]["scn"], "48151623")

    def test_stalled_cursor_and_oversized_page(self):
        db = self._db(1000)
        s = D.Session(db.spec(["BIZ_CD", "YEAR_CD", "HHLD_CNT"], size=10))
        s.next()
        s.put(db.nls)
        s.put(C.SCN)
        s.put(db.totals())
        page = db.page_rows(list(range(10)))
        s.put(page)
        with self.assertRaises(D.SnapshotError):
            s.put(page)                                    # 같은 쪽이 다시 옴: 커서가 나아가지 않음
        s = D.Session(db.spec(["BIZ_CD", "YEAR_CD", "HHLD_CNT"], size=5))
        s.next()
        s.put(db.nls)
        s.put(C.SCN)
        s.put(db.totals())
        with self.assertRaises(D.SnapshotError):
            s.put(db.page_rows(list(range(6))))

    def test_wrong_charset_is_caught(self):
        """도구가 문자 집합을 잘못 알면(한글 값) 행 해시가 맞지 않아 거부된다."""
        cols = C.COLS + [("BIZ_NM", "VARCHAR2", 100)]
        db = C.FakeOracle(cols, [r | {"BIZ_NM": "기초연금"} for r in C._rows(5)])
        reps = [{"rows": C.NLS_UTF8}, {"rows": C.SCN}] + db.attempt(500)[0]
        out = D.run_transcript({"spec": db.spec(["BIZ_CD", "YEAR_CD", "HHLD_CNT"]), "replies": reps})
        self.assertEqual(out["verdict"], "rejected")

    def test_weak_check_two_relays(self):
        cols = [{"name": "ID", "type": "NUMBER"}, {"name": "NOTE", "type": "CLOB"}, {"name": "AMT", "type": "NUMBER"}]
        rows = [{"C1": str(i), "C2": str(i * 10) if i % 2 else None, "RID": C.rowid(i), "RN": i + 1} for i in range(4)]
        tot = [{"CNT": 4, "N1": 4, "S1": "6", "N2": 2, "S2": "40"}]
        base = [{"rows": C.NLS_949}, C.NO_SCN, {"rows": tot}, {"rows": rows}, {"rows": tot}]
        out = D.run_transcript({"spec": {"table": "T", "columns": cols, "keys": ["ID"]}, "replies": base + [{"rows": rows[::-1]}]})
        self.assertEqual((out["verdict"], sorted(out["warnings"])), ("accepted", ["시점 미고정", "약한 검사"]))
        bad = [dict(r) for r in rows]
        bad[0]["C2"] = "999"
        reps = base + [{"rows": bad}]
        for _ in range(3):
            reps += [{"rows": tot}, {"rows": rows}, {"rows": tot}, {"rows": bad}]
        out = D.run_transcript({"spec": {"table": "T", "columns": cols, "keys": ["ID"]}, "replies": reps})
        self.assertEqual(out["verdict"], "failed")


class ApiTest(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="rkd-"))

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def test_start_put_until_snapshot(self):
        from rulekit import api
        db = C.FakeOracle(C.COLS, C._rows(30, years=("2025", "2026")))
        r = api.db_snap_start(self.tmp, db.spec(["BIZ_CD", "YEAR_CD", "HHLD_CNT"], size=25))
        self.assertTrue(r["ok"], r)
        sid = r["id"]
        reps = [{"rows": db.nls}, {"rows": C.SCN}] + db.attempt(25)[0]
        for rep in reps:
            self.assertTrue(re.match(r"SELECT ", r["next"]["sql"]))
            r = api.db_snap_put(self.tmp, sid, rep.get("rows"), rep.get("failed"))
            self.assertTrue(r["ok"], r)
        self.assertEqual(r["status"], "accepted")
        snap = json.loads(Path(r["snapshot_file"]).read_text(encoding="utf-8"))
        self.assertEqual((snap["count"], snap["version"]), (60, "snapshot-1"))
        self.assertFalse(api.db_snap_put(self.tmp, sid, [])["ok"])          # 끝난 받기
        self.assertFalse(api.db_snap_start(self.tmp, {"table": "T; DROP"})["ok"])


if __name__ == "__main__":
    unittest.main()
