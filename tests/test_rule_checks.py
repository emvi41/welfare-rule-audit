"""Regression tests for review items M2 (code rule vs the atoms it cites) and M7 (system boundary lists).

Synthetic atoms and rules: they show the deterministic checks hold on these cases only.
"""
from __future__ import annotations

import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from rulekit import boundary as B, rules as R  # noqa: E402


def atom(op, literals=(), constants=None):
    a = {"id": "x", "op": op, "literals": list(literals)}
    if constants:
        a["constants"] = constants
    return a


def rule(*atoms):
    return {"rule_id": "C-1", "stage": "code", "atoms": list(atoms)}


class CodeAtomTest(unittest.TestCase):
    def probs(self, r, cited):
        return R.code_atom_problems(r, cited)

    def test_same_or_mirrored_comparison(self):
        self.assertEqual(self.probs(rule({"op": "<", "value_ref": {"kind": "item"}}), [atom("<")]), [])
        self.assertEqual(self.probs(rule({"op": ">", "value_ref": {"kind": "item"}}), [atom("<")]), [])  # limit > income
        self.assertTrue(self.probs(rule({"op": "<=", "value_ref": {"kind": "item"}}), [atom("<")]))

    def test_negated_branch_must_say_so(self):
        r = rule({"op": ">=", "value_ref": {"kind": "item"}})
        self.assertTrue(self.probs(r, [atom("<")]))
        r["atoms"][0]["code_form"] = "negated"
        self.assertEqual(self.probs(r, [atom("<")]), [])

    def test_equality_and_membership(self):
        self.assertEqual(self.probs(rule({"op": "=", "value": "Y"}), [atom("==", ["Y"])]), [])
        self.assertEqual(self.probs(rule({"op": "in", "value": ["01", "02"]}), [atom("contains", ["01", "02"])]), [])
        self.assertTrue(self.probs(rule({"op": "<", "value_ref": {"kind": "item"}}), [atom("==")]))

    def test_between_needs_two_bounds(self):
        r = rule({"op": "between", "value": "VALID_FROM~VALID_UNTIL"})
        self.assertTrue(self.probs(r, [atom("<=")]))
        self.assertEqual(self.probs(r, [atom("<="), atom(">")]), [])
        self.assertEqual(self.probs(r, [atom("BETWEEN")]), [])

    def test_literal_value_must_be_in_the_code(self):
        self.assertEqual(self.probs(rule({"op": "<=", "value": 3044848}), [atom("<=", ["3044848"])]), [])
        self.assertEqual(self.probs(rule({"op": "<=", "value": 3044848}),
                                    [atom("<=", [], {"LIMIT": "3_044_848".replace("_", "")})]), [])
        msg = self.probs(rule({"op": "<=", "value": 3000000}), [atom("<=", ["3044848"])])
        self.assertIn("리터럴·상수에 없습니다", msg[0])
        self.assertEqual(self.probs(rule({"op": "<=", "value": 300, "unit": "만원"}), [atom("<=", ["3000000"])]), [])
        self.assertEqual(self.probs(rule({"op": ">=", "value": 30, "unit": "%"}), [atom(">=", ["0.3"])]), [])
        self.assertTrue(self.probs(rule({"op": "=", "value": "N"}), [atom("==", ["Y"])]))

    def test_value_ref_is_not_a_literal_claim(self):
        self.assertEqual(self.probs(rule({"op": "<", "value_ref": {"kind": "db", "table": "T", "column": "C"}}),
                                    [atom("<")]), [])


class BoundaryListTest(unittest.TestCase):
    CFG = {"target_systems": [{"name": "사회보장정보시스템", "aliases": []}],
           "external_systems": [{"name": "금융정보시스템", "aliases": ["금융정보"]}]}
    FR = {"p1.a": {"text": "금융정보시스템은 금융재산을 산정한다"}}

    def g(self, value, **b):
        return {"implementability": "EXTERNAL_SYSTEM" if value == "EXTERNAL" else "UNKNOWN",
                "system_boundary": {"value": value, "evidence": {"fragment": "p1.a", "quote": "금융재산을 산정한다"},
                                    "reason": "이유", **b}}

    def test_external_name_must_be_in_the_list(self):
        self.assertEqual(B.check_rule(self.g("EXTERNAL", system="금융정보시스템"), self.FR, self.CFG), [])
        self.assertEqual(B.check_rule(self.g("EXTERNAL", system="금융정보"), self.FR, self.CFG), [])
        p = B.check_rule(self.g("EXTERNAL", system="국세청시스템"), self.FR, self.CFG)
        self.assertIn("연계 시스템 목록", p[0])

    def test_unknown_names_candidates(self):
        self.assertIn("candidates", B.check_rule(self.g("UNKNOWN"), self.FR, self.CFG)[0])
        self.assertTrue(B.check_rule(self.g("UNKNOWN", candidates=["UNKNOWN"]), self.FR, self.CFG))
        self.assertEqual(B.check_rule(self.g("UNKNOWN", candidates=["TARGET", "EXTERNAL"]), self.FR, self.CFG), [])


if __name__ == "__main__":
    unittest.main()


class _Dict:
    """Minimal stand-in for terms.Dictionary: every STD:/PRJ- ID is known, none is an alias."""
    def canonical(self, t):
        return t

    def known(self, t):
        return str(t).startswith(("STD:", "PRJ-"))


class ValueRefTest(unittest.TestCase):
    """Review M9: a factor or a formula in value_ref."""
    SNAP = [{"table": "MEDIAN", "column": "AMT", "key": {"HH": 1}, "value": 2000000, "queried_at": "2026-12-11"}]

    def cmp(self, ga, ca):
        from rulekit import compare as C
        return C.compare_atom(_Dict(), ga, ca, C.Snapshot(self.SNAP))

    def test_db_value_times_factor(self):
        g = {"item": "STD:A", "op": "<=", "value": 600000, "unit": "원"}
        c = {"item": "STD:A", "op": "<=", "unit": "원",
             "value_ref": {"kind": "db", "table": "MEDIAN", "column": "AMT", "key": {"HH": 1}, "multiplier": "3/10"}}
        diffs, unresolved, prov = self.cmp(g, c)
        self.assertEqual((diffs, unresolved), ([], []))
        self.assertEqual(prov["code"]["multiplier"], "3/10")
        c["value_ref"]["multiplier"] = 0.32
        self.assertEqual(self.cmp(g, c)[0][0]["field"], "값")

    def test_item_factor_must_match(self):
        g = {"item": "STD:A", "op": "<=", "value_ref": {"kind": "item", "item": "STD:M", "multiplier": 0.3}}
        c = {"item": "STD:A", "op": "<=", "value_ref": {"kind": "item", "item": "STD:M", "multiplier": "0.30"}}
        self.assertEqual(self.cmp(g, c)[:2], ([], []))
        c["value_ref"]["multiplier"] = 0.4
        self.assertTrue(self.cmp(g, c)[0])

    def test_formula_same_spelling_matches_other_spelling_goes_to_a_person(self):
        g = {"item": "STD:A", "op": "<=", "value_ref": {"kind": "expr", "expr": "STD:M * 0.30 + 1,000"}}
        c = {"item": "STD:A", "op": "<=", "value_ref": {"kind": "expr", "expr": "STD:M*0.3+1000"}}
        self.assertEqual(self.cmp(g, c)[:2], ([], []))
        c["value_ref"]["expr"] = "0.3 * STD:M + 1000"
        diffs, unresolved, _ = self.cmp(g, c)
        self.assertEqual(diffs, [])
        self.assertIn("사람이 확인", unresolved[0]["reason"])

    def test_rule_checks_for_value_ref_and_optional_fields(self):
        base = {"rule_id": "C-1", "stage": "code", "statement": "s", "rule_type": "ELIGIBILITY",
                "source": {"atoms": ["a"]}}
        def probs(atom, **extra):
            return R.check(dict(base, atoms=[atom], **extra), dictionary=_Dict(), fragments={}, atom_ids={"a"}, cfg={})
        ok = {"item": "STD:A", "op": "<=", "value_ref": {"kind": "expr", "expr": "STD:M * 0.3"}}
        self.assertEqual(probs(ok), [])
        self.assertTrue(probs({"item": "STD:A", "op": "<=", "value_ref": {"kind": "expr", "expr": "중위소득 * 0.3"}}))
        self.assertTrue(probs({"item": "STD:A", "op": "<=", "value_ref": {"kind": "item", "item": "STD:M",
                                                                           "multiplier": -1}}))
        self.assertTrue(probs({"item": "STD:A", "op": "<=", "value_ref": {"kind": "guess"}}))
        self.assertEqual(probs(ok, aspect="INC", exceptions=["G-2"], timing={"basis": "STD:D", "from": "2026-01-01"}), [])
        self.assertTrue(probs(ok, aspect="소득"))
        self.assertTrue(probs(ok, timing={"basis": "결정일"}))
