"""Re-review K2: a guideline value table (선정기준액 by 가구원수 and 연도) against code that reads the value
from a criteria table (the query returns the amount, or its WHERE compares it) and against hardcoded branches."""
from __future__ import annotations

import sys
import unittest
from pathlib import Path

KIT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(KIT))

from rulekit import compare, rules, terms  # noqa: E402

D = terms.Dictionary({"terms": {
    "STD:INC": {"name": "소득인정액", "status": "standard", "physical": ["RCGN_INCM_AMT"]},
    "STD:SIZE": {"name": "가구원수", "status": "standard", "physical": ["HHLD_MBR_CNT"]},
    "STD:YEAR": {"name": "기준연도", "status": "standard", "physical": ["CRTR_YR"]},
    "STD:LIM": {"name": "선정기준액", "status": "standard", "physical": ["SLCT_CRTR_AMT"]},
}})
TABLE = {"kind": "table", "keys": ["STD:SIZE", "STD:YEAR"], "constants": {"STD:YEAR": 2026}, "unit": "원",
         "rows": [{"key": {"STD:SIZE": 1}, "value": 820556}, {"key": {"STD:SIZE": 2}, "value": 1343773}]}
G = {"rule_id": "G-0001", "atoms": [{"item": "STD:INC", "op": "<=", "value_ref": TABLE}],
     "effect": {"item": "STD:ELIG", "value": True}}
Q = "2026-12-11T15:00:00+09:00"


def snap(rows):
    return compare.Snapshot([{"table": "TB_SLCT_CRTR", "column": "SLCT_CRTR_AMT", "key": k, "value": v,
                              "queried_at": Q} for k, v in rows])


DB_REF = {"kind": "db", "table": "TB_SLCT_CRTR", "column": "SLCT_CRTR_AMT", "unit": "원",
          "key": {"HHLD_MBR_CNT": {"item": "STD:SIZE"}, "CRTR_YR": {"item": "STD:YEAR"}}}
ROWS_OK = [({"HHLD_MBR_CNT": 1, "CRTR_YR": 2026}, 820556), ({"HHLD_MBR_CNT": 2, "CRTR_YR": 2026}, 1343773),
           ({"HHLD_MBR_CNT": 3, "CRTR_YR": 2026}, 1714043), ({"HHLD_MBR_CNT": 1, "CRTR_YR": 2025}, 765444)]


def code(atom, rid="C-0001"):
    return {"rule_id": rid, "atoms": [atom], "effect": {"item": "STD:ELIG", "value": True}}


class ValueTableTest(unittest.TestCase):
    def test_table_shape_is_checked(self):
        self.assertEqual(rules.table_problems(TABLE, "t", D), [])
        bad = dict(TABLE, rows=[{"key": {"STD:SIZE": 1}, "value": 1}, {"key": {"STD:SIZE": 1}, "value": 2},
                                {"key": {"STD:SIZE": 3, "STD:YEAR": 2026}, "value": 3}])
        probs = rules.table_problems(bad, "t", D)
        self.assertTrue(any("같은 키의 행이 둘" in x for x in probs))
        self.assertTrue(any("rows[2].key" in x for x in probs))

    def test_query_returns_the_amount_two_layers(self):
        # pattern (a): the query returns SLCT_CRTR_AMT by household size and year, Java compares income <= it;
        # pattern (b) is the same atom read from the WHERE: the comparison is the same
        p = compare.compare_pair(D, G, code({"item": "STD:INC", "op": "<=", "value_ref": DB_REF}), snap(ROWS_OK))
        self.assertEqual(p["verdict"], "일치", p)
        t = p["table"][0]
        self.assertEqual(t["layer"]["structure"]["code_keys"], {"STD:SIZE": "HHLD_MBR_CNT", "STD:YEAR": "CRTR_YR"})
        self.assertEqual((t["layer"]["values"]["compared"], t["layer"]["values"]["queried_at"]), (2, [Q]))
        extra = t["layer"]["values"]["db_rows_not_in_guideline"]
        self.assertEqual([x["key"] for x in extra], [{"HHLD_MBR_CNT": 3, "CRTR_YR": 2026}])  # 2025 is another year

    def test_one_row_differs(self):
        rows = [ROWS_OK[0], ({"HHLD_MBR_CNT": 2, "CRTR_YR": 2026}, 1343770)]
        p = compare.compare_pair(D, G, code({"item": "STD:INC", "op": "<=", "value_ref": DB_REF}), snap(rows))
        self.assertEqual(p["verdict"], "불일치")
        self.assertEqual([(x["field"], x["table_row"]) for x in p["differences"]],
                         [("값", "STD:SIZE=2, STD:YEAR=2026")])

    def test_operator_differs_on_every_row(self):
        p = compare.compare_pair(D, G, code({"item": "STD:INC", "op": "<", "value_ref": DB_REF}), snap(ROWS_OK))
        self.assertEqual({x["field"] for x in p["differences"]}, {"경계"})

    def test_year_key_missing_when_the_table_has_a_year_column(self):
        ref = dict(DB_REF, key={"HHLD_MBR_CNT": {"item": "STD:SIZE"}})
        p = compare.compare_pair(D, G, code({"item": "STD:INC", "op": "<=", "value_ref": ref}), snap(ROWS_OK))
        d = [x for x in p["differences"] if x["field"] == "조회 키"]
        self.assertTrue(d and d[0]["evidence"][0]["column"] == "CRTR_YR" and d[0]["evidence"][0]["by"] == "용어")

    def test_table_without_a_year_column_is_year_independent(self):
        ref = dict(DB_REF, key={"HHLD_MBR_CNT": {"item": "STD:SIZE"}})
        rows = [({"HHLD_MBR_CNT": 1}, 820556), ({"HHLD_MBR_CNT": 2}, 1343773)]
        p = compare.compare_pair(D, G, code({"item": "STD:INC", "op": "<=", "value_ref": ref}), snap(rows))
        self.assertEqual(p["verdict"], "일치", p)
        self.assertIn("year_independent", p["table"][0]["layer"]["structure"])

    def test_year_by_name_pattern_only_goes_to_a_person(self):
        ref = dict(DB_REF, key={"HHLD_MBR_CNT": {"item": "STD:SIZE"}})
        rows = [({"HHLD_MBR_CNT": 1, "BSE_YR": 2026}, 820556), ({"HHLD_MBR_CNT": 2, "BSE_YR": 2026}, 1343773)]
        p = compare.compare_pair(D, G, code({"item": "STD:INC", "op": "<=", "value_ref": ref}), snap(rows))
        self.assertEqual(p["verdict"], "판단 불가")
        self.assertIn("사람 확인", p["unresolved"][0]["reason"])

    def test_fixed_year_in_the_query_is_compared(self):
        ref = dict(DB_REF, key={"HHLD_MBR_CNT": {"item": "STD:SIZE"}, "CRTR_YR": "2025"})
        p = compare.compare_pair(D, G, code({"item": "STD:INC", "op": "<=", "value_ref": ref}), snap(ROWS_OK))
        self.assertIn("연도", {x["field"] for x in p["differences"]})

    def test_hardcoded_branches_cover_rows(self):
        c1 = code({"item": "STD:INC", "op": "<=", "value": 820556, "unit": "원",
                   "context": {"when": [{"item": "STD:SIZE", "value": 1}]}}, "C-0001")
        c9 = code({"item": "STD:INC", "op": "<=", "value": 1, "unit": "원",
                   "context": {"when": [{"item": "STD:SIZE", "value": 9}]}}, "C-0009")
        p1 = compare.compare_pair(D, G, c1, snap([]))
        self.assertEqual(p1["verdict"], "일치", p1)
        self.assertEqual(compare.table_rows_missing(D, G, [p1]), {0: ["STD:SIZE=2"]})
        p9 = compare.compare_pair(D, G, c9, snap([]))
        self.assertEqual(p9["verdict"], "판단 불가")  # no 9-person row in the guideline table: not a difference
        wrong = code({"item": "STD:INC", "op": "<=", "value": 1343000, "unit": "원",
                      "context": {"when": [{"item": "STD:SIZE", "value": 2}]}}, "C-0002")
        self.assertEqual(compare.compare_pair(D, G, wrong, snap([]))["verdict"], "불일치")

    def test_same_when_key_other_value_is_left_out(self):
        g1 = {"rule_id": "G-0002", "effect": {"item": "STD:ELIG", "value": True},
              "atoms": [{"item": "STD:INC", "op": "<=", "value": 820556, "unit": "원",
                         "context": {"when": [{"item": "STD:SIZE", "value": 1}]}}]}
        c2 = code({"item": "STD:INC", "op": "<=", "value": 1343773, "unit": "원",
                   "context": {"when": [{"item": "STD:SIZE", "value": 2}]}})
        p = compare.compare_pair(D, g1, c2, snap([]))
        self.assertEqual((p["differences"], len(p["excluded_pairs"])), ([], 1))
        self.assertEqual(p["verdict"], "대응 원자 없음")


if __name__ == "__main__":
    unittest.main()
