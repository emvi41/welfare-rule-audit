"""Regression tests for review items M2/K3 (code rule from the atoms it cites) and M7 (system boundary lists).

Synthetic atoms and rules: they show the deterministic checks hold on these cases only.
"""
from __future__ import annotations

import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from rulekit import boundary as B, codeatoms, rules as R  # noqa: E402


JAVA = b"""
class Elig {
    static final long LIMIT = 3044848L;
    void f(long income, long limit, int age, String code) {
        if (income < limit) { ok(); } else { no(); }
        if (age > 65 && income <= 3044848) { ok(); } else { no(); }
        if (age >= 65 || code.equals("Y")) { ok(); }
        if (!(income > LIMIT)) { ok(); }
        boolean big = 300 < income;
    }
}
"""


def scanned():
    return {a["text"]: a for a in codeatoms.scan_java(JAVA, "Elig.java")["atoms"]}


def code_rule(*atoms):
    ids = [a["code_atom"] for a in atoms]
    return {"rule_id": "C-1", "stage": "code", "atoms": [dict(a) for a in atoms], "source": {"atoms": ids}}


class CodeAtomTest(unittest.TestCase):
    """Re-review K3: one code atom per rule condition; the tool reads op, negation and value from it."""

    def setUp(self):
        self.a = scanned()
        self.get = {a["id"]: a for a in self.a.values()}.get

    def fill(self, **ra):
        r = code_rule(ra)
        return R.fill_code_rule(r, self.get), r["atoms"][0]

    def cite(self, text, side="left", branch="then", **more):
        return dict(code_atom=self.a[text]["id"], code_side=side, code_branch=branch, item="STD:T001", **more)

    def test_op_comes_from_the_atom_and_its_side(self):
        p, a = self.fill(**self.cite("income < limit", value_ref={"kind": "item", "item": "STD:T002"}))
        self.assertEqual((p, a["op"]), ([], "<"))
        p, a = self.fill(**self.cite("income < limit", side="right", value_ref={"kind": "item", "item": "STD:T002"}))
        self.assertEqual((p, a["op"]), ([], ">"))  # the rule's item is 'limit': limit > income
        p, _ = self.fill(**self.cite("income < limit", op="<=", value_ref={"kind": "item", "item": "STD:T002"}))
        self.assertIn("도구가 원자에서 읽은 비교는 <", p[0])

    def test_negation_is_read_from_the_tree(self):
        p, a = self.fill(**self.cite("income < limit", branch="else", value_ref={"kind": "item", "item": "STD:T002"}))
        self.assertEqual((p, a["op"]), ([], ">="))
        self.a["income > LIMIT"]["constants"] = {"LIMIT": "3044848"}  # what link() adds from the static final field
        p, a = self.fill(**self.cite("income > LIMIT", branch="then"))
        self.assertEqual((p, a["op"], a["value"]), ([], "<=", "3044848"))  # !(income > LIMIT)
        p, _ = self.fill(**self.cite("income < limit", branch="else", code_form="as_written",
                                     value_ref={"kind": "item", "item": "STD:T002"}))
        self.assertTrue(any("code_form" in x for x in p))

    def test_a_joined_condition_does_not_decide_one_atom_in_every_branch(self):
        p, a = self.fill(**self.cite("age > 65", value=65))
        self.assertEqual((p, a["op"]), ([], ">"))  # && in then: each part holds
        p, _ = self.fill(**self.cite("age > 65", branch="else", value=65))
        self.assertIn("혼자 정해지지 않습니다", p[0])  # else of &&: not age>65 OR not income<=...
        p, _ = self.fill(**self.cite("age >= 65", value=65))
        self.assertIn("혼자 정해지지 않습니다", p[0])  # then of ||

    def test_the_k3_bypass_is_refused(self):
        # 1a42ca3 let a rule '연령 >= 65' cite both atoms of 'age > 65 && income <= 3044848' and pass
        both = [self.a["age > 65"]["id"], self.a["income <= 3044848"]["id"]]
        r = {"rule_id": "C-1", "stage": "code", "source": {"atoms": both},
             "atoms": [{"item": "STD:T003", "op": ">=", "value": 65, "code_atom": both[0], "code_side": "left",
                        "code_branch": "then"}]}
        self.assertIn("도구가 원자에서 읽은 비교는 >", R.fill_code_rule(r, self.get)[0])
        r["atoms"].append(dict(r["atoms"][0], op=None))
        self.assertTrue(any("같은 원자" in x for x in R.fill_code_rule(r, self.get)))
        r = {"rule_id": "C-1", "stage": "code", "source": {"atoms": both}, "atoms": [{"item": "STD:T003", "op": ">="}]}
        self.assertIn("code_atom", R.fill_code_rule(r, self.get)[0])

    def test_value_comes_from_a_literal_or_constant(self):
        p, a = self.fill(**self.cite("income <= 3044848"))
        self.assertEqual((p, a["value"]), ([], 3044848))
        p, _ = self.fill(**self.cite("income <= 3044848", value=3000000))
        self.assertIn("원자의 literal은(는) 3044848", p[0])
        p, _ = self.fill(**self.cite("income <= 3044848", value=304.4848, unit="만원"))
        self.assertEqual(p, [])
        p, a = self.fill(**self.cite("300 < income", side="right"))
        self.assertEqual((p, a["op"], a["value"]), ([], ">", 300))

    def test_a_variable_needs_value_ref(self):
        p, _ = self.fill(**self.cite("income < limit"))
        self.assertIn("value_ref", p[0])
        p, _ = self.fill(**self.cite("income < limit", value=3044848))
        self.assertIn("value_ref", p[0])
        p, _ = self.fill(**self.cite("income <= 3044848", value_ref={"kind": "item", "item": "STD:T002"}))
        self.assertIn("value_ref가 아니라 value", p[0])

    def test_equality_and_membership(self):
        p, a = self.fill(**self.cite('code.equals("Y")', branch="then"))
        self.assertIn("혼자 정해지지 않습니다", p[0])  # it is OR-joined in the fixture
        atoms = codeatoms.scan_java(b'class A{ static final java.util.List<String> CODES = java.util.List.of("01","02");'
                                    b' void f(String c){ if (CODES.contains(c)) { ok(); } } }', "A.java")["atoms"]
        con = next(a for a in atoms if a["op"] == "contains")
        con["constants"] = {"CODES": ["01", "02"]}
        r = code_rule({"code_atom": con["id"], "code_side": "left", "code_branch": "then", "item": "STD:T009"})
        self.assertEqual(R.fill_code_rule(r, {con["id"]: con}.get), [])
        self.assertEqual((r["atoms"][0]["op"], r["atoms"][0]["value"]), ("in", ["01", "02"]))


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
