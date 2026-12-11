"""Rows a guideline gives by formula ('8인 이상: 7인 기준에 7인과 6인의 차이를 더한다'), computed by the tool."""
from __future__ import annotations

import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from rulekit import compare, rules  # noqa: E402
from test_value_table import D, Q, DB_REF, code  # noqa: E402

FORMULA = {"key": "STD:SIZE", "from": 8, "to": 9, "expr": "v(7) + (k - 7) * (v(7) - v(6))", "round": "floor"}
TABLE = {"kind": "table", "keys": ["STD:SIZE", "STD:YEAR"], "constants": {"STD:YEAR": 2026}, "unit": "원",
         "rows": [{"key": {"STD:SIZE": 6}, "value": 2700000}, {"key": {"STD:SIZE": 7}, "value": 3044848}],
         "formula": FORMULA}
G = {"rule_id": "G-0001", "atoms": [{"item": "STD:INC", "op": "<=", "value_ref": TABLE}],
     "effect": {"item": "STD:ELIG", "value": True}}


def snap(vals):
    return compare.Snapshot([{"table": "TB_SLCT_CRTR", "column": "SLCT_CRTR_AMT",
                              "key": {"HHLD_MBR_CNT": n, "CRTR_YR": 2026}, "value": v, "queried_at": Q}
                             for n, v in vals.items()])


class FormulaRowsTest(unittest.TestCase):
    def test_rows_are_computed(self):
        rows, probs = rules.expand_formula(TABLE)
        self.assertEqual(probs, [])
        self.assertEqual([(r["key"]["STD:SIZE"], r["value"]) for r in rows], [(8, "3389696"), (9, "3734544")])
        self.assertEqual(rules.table_problems(TABLE, "t", D), [])

    def test_rounding_is_applied(self):
        t = dict(TABLE, formula=dict(FORMULA, expr="v(7) * 1.0001"))
        self.assertEqual(rules.expand_formula(t)[0][0]["value"], "3045152")  # 3045152.4848 floored
        t = dict(TABLE, formula=dict(FORMULA, expr="v(7) * 1.0002", round="half_up"))
        self.assertEqual(rules.expand_formula(t)[0][0]["value"], "3045457")  # 3045456.9696 rounded half up

    def test_bad_formulas_are_refused(self):
        cases = {"round": dict(FORMULA, round="ceil"), "겹칩니다": dict(FORMULA, **{"from": 7}),
                 "쓸 수 없는": dict(FORMULA, expr="__import__('os')"), "v(5)": dict(FORMULA, expr="v(5) + 1"),
                 "괄호": dict(FORMULA, expr="(v(7) + 1"), "최대": dict(FORMULA, to=100)}
        for word, f in cases.items():
            probs = rules.table_problems(dict(TABLE, formula=f), "t", D)
            self.assertTrue(any(word in p for p in probs), (word, probs))
        two_keys = dict(TABLE, constants={})
        self.assertTrue(any("하나인 표" in p for p in rules.expand_formula(two_keys)[1]))

    def test_code_rows_compared_with_computed_values(self):
        vals = {6: 2700000, 7: 3044848, 8: 3389696, 9: 3734544}
        c = code({"item": "STD:INC", "op": "<=", "value_ref": DB_REF})
        p = compare.compare_pair(D, G, c, snap(vals))
        self.assertEqual(p["verdict"], "일치", p)
        derived = [r for r in p["table"][0]["rows"] if r.get("derived")]
        self.assertEqual(len(derived), 2)
        p = compare.compare_pair(D, G, c, snap(vals | {9: 3734540}))
        self.assertEqual(p["verdict"], "불일치")
        self.assertEqual([x["table_row"] for x in p["differences"]], ["STD:SIZE=9, STD:YEAR=2026"])


if __name__ == "__main__":
    unittest.main()
