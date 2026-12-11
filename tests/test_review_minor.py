"""Re-review of 1a42ca3: items fixed without their own test until now (M1 sqlMap warning, M3 loop counters and the
person's sample of technical atoms)."""
from __future__ import annotations

import shutil
import sys
import tempfile
import unittest
from pathlib import Path

KIT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(KIT))

from rulekit import api, store  # noqa: E402

JAVA = """package a;
public class Months {
  public int sum(java.util.List<Integer> pays, int maxMonths, String name) {
    int t = 0;
    for (int i = 0; i < pays.size(); i++) { t += pays.get(i); }
    for (int m = 0; m < maxMonths; m++) { t += 1; }
    if (name == null) { return 0; }
    return t;
  }
}
"""
SQLMAP = """<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE sqlMap PUBLIC "-//ibatis.apache.org//DTD SQL Map 2.0//EN" "http://ibatis.apache.org/dtd/sql-map-2.dtd">
<sqlMap namespace="Old">
  <select id="find" resultClass="map">select a from t where b = #b#</select>
</sqlMap>
"""


class MinorTest(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        src = self.tmp / "src"
        (src / "a").mkdir(parents=True)
        (src / "a" / "Months.java").write_text(JAVA, encoding="utf-8")
        (src / "old.xml").write_text(SQLMAP, encoding="utf-8")
        self.work = self.tmp / "work"
        self.res = api.code_scan(self.work, str(src))
        self.atoms = store.read_jsonl(store.path(self.work, "code_atoms"))

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def by_text(self, text):
        return next(a for a in self.atoms if a["text"] == text)

    def test_loop_counter_against_a_size_is_technical_against_a_limit_is_business(self):
        self.assertEqual(self.by_text("i < pays.size()").get("technical_reason"), "반복 변수")
        self.assertFalse(self.by_text("m < maxMonths").get("technical"))  # may be the business limit

    def test_technical_atoms_go_to_a_person_as_a_sample(self):
        sample = store.read_jsonl(store.path(self.work, "code_technical_sample"))
        self.assertTrue(sample)
        self.assertEqual({r["technical_reason"] for r in sample}, set(self.res["technical_by_reason"]))

    def test_ibatis_sqlmap_is_counted_as_a_warning(self):
        self.assertEqual(self.res["ibatis_sqlmap_files"], 1)


if __name__ == "__main__":
    unittest.main()
