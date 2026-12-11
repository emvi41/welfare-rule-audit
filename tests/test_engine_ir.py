"""M1-a: IR-1 형식(설계도 §6, §9.7) 왕복과 검사."""
import json
import unittest

from rulekit.engine import ir
from rulekit.engine.ir import (BOTTOM, And, Atom, Count, Exists, IRError, Not, Or, Origin, Pred, RowBinding, Rule,
                               StatePath, TermDef, cond_from_json, cond_to_json)


def sample_rule():
    return {
        "id": "G-000123", "side": "guide", "ir": 1, "kind": "ELIGIBILITY", "role": "GRANT",
        "exception_of": [], "overrides": [], "specificity": "general", "independent": False,
        "target": {"value": "SYSTEM", "reason": "r", "evidence": "c-1"},
        "context": {"program": "T:PGM", "program_level": False, "stage": "DECIDE", "system": "online",
                    "period": {"year": 2026, "param": False}, "derived_from": ["guide-outline"]},
        "when": {"and": [
            {"term": "T:AGE", "subject": "self", "op": ">=", "value": 65},
            {"or": [{"term": "T:INCM", "subject": "household", "op": "<=", "ref": "V-12"},
                    {"opaque": "", "kind": "unknown", "text": "param.get(\"gbn\") == \"1\"",
                     "origin": {"source": "ui:scr#ds.col", "row": {"role": "self", "select": ["사업 = 'K'", "현재 행"]}}}]},
            {"subject": "exists:rel:spouse"},
            {"subject": "count:rel:child", "op": ">=", "value": 2,
             "where": {"term": "T:AGE", "subject": "self", "op": "<", "value": 18}}]},
        "then": [{"type": "decide", "term": "T:ELIG", "value": "Y"}],
        "values": {"V-12": {"kind": "table", "keys": ["T:YEAR", "T:HH"], "value": "T:STD",
                            "rows": [[2026, 1, 820556]], "source": {"doc": "D-02", "loc": "p77.t2"}}},
        "evidence": {"guide": [{"doc": "D-01", "chunk": "c-p077-003", "page": 77}]},
        "premises": [{"term": "T:PRCS", "op": "in", "value": ["A"], "category": "procedure", "confirmed_by": "person"}],
        "status": "draft",
    }


class RoundTripTest(unittest.TestCase):
    def test_rule_round_trip(self):
        r = Rule.from_dict(sample_rule())
        d = r.to_dict()
        r2 = Rule.from_dict(json.loads(json.dumps(d, ensure_ascii=False)))
        self.assertEqual(r, r2)
        self.assertEqual(r2.to_dict(), d)
        self.assertEqual(d["values"], sample_rule()["values"])

    def test_cond_kinds(self):
        r = Rule.from_dict(sample_rule())
        items = r.when.items
        self.assertIsInstance(items[0], Pred)
        self.assertIsInstance(items[1], Or)
        self.assertIsInstance(items[1].items[1], Atom)
        self.assertEqual(items[1].items[1].side, "guide")
        self.assertIsInstance(items[2], Exists)
        self.assertIsInstance(items[3], Count)
        self.assertEqual(items[3].rel, "rel:child")
        self.assertEqual(items[3].where.op, "<")

    def test_bottom_in_lists(self):
        c = cond_from_json({"term": "T:S", "subject": "self", "op": "in", "value": ["Y", None]})
        self.assertIn(BOTTOM, c.value)
        self.assertEqual(cond_to_json(c)["value"], ["Y", None])

    def test_state_path_round_trip(self):
        d = {"id": "W-1", "column": "T:STAT", "action": "write", "values": ["Y"], "via": "const",
             "cond": {"term": "T:AGE", "subject": "self", "op": ">=", "value": 65},
             "source_state": ["N", None], "keys": {"T:BIZ": ["K"], "T:KIND": None},
             "key_origins": {"T:KIND": {"source": "req:kind"}}, "current": "filter",
             "current_filter": {"term": "T:SEQ", "subject": "self", "op": "<", "value": 3},
             "row_subject": "member", "resolved": True, "sites": ["a.xml:3"]}
        p = StatePath.from_dict(d)
        self.assertEqual(p.key_map["T:KIND"], None)
        self.assertEqual(p.source_state, ("N", BOTTOM))
        p2 = StatePath.from_dict(p.to_dict())
        self.assertEqual(p, p2)
        self.assertIsNone(StatePath.from_dict({"id": "W-2", "column": "T:S", "values": None}).values)

    def test_term_def_round_trip(self):
        d = {"id": "T:INC", "domain": "money", "unit": "원", "eps": 1, "null": {"nullable": True, "default": 0},
             "count": {"rels": ["rel:child"], "where": {"term": "T:AGE", "subject": "self", "op": "<", "value": 18}}}
        t = TermDef.from_dict(d)
        self.assertTrue(t.has_null_default)
        self.assertEqual(TermDef.from_dict(t.to_dict()), t)
        self.assertFalse(TermDef.from_dict({"id": "T:X", "domain": "int", "null": {"nullable": True}}).has_null_default)


class AtomIdTest(unittest.TestCase):
    def a(self, text, src="ui:s#ds.c", role="self", select=(), site=None, kind="unknown"):
        o = Origin(src, RowBinding(role, tuple(select))) if src else None
        return Atom(kind, text, o, site)

    def test_whitespace_same(self):
        self.assertEqual(self.a("x == '1'").id, self.a("x   ==  '1' ").id)

    def test_quoted_space_differs(self):
        self.assertNotEqual(self.a("x == 'a b'").id, self.a("x == 'a  b'").id)

    def test_origin_differs(self):
        self.assertNotEqual(self.a("flag = 'Y'", "tbl:A.FLAG").id, self.a("flag = 'Y'", "tbl:B.FLAG").id)

    def test_row_role_differs(self):
        self.assertNotEqual(self.a("FLAG='Y'", "tbl:T.FLAG", "self").id, self.a("FLAG='Y'", "tbl:T.FLAG", "any:rel:spouse").id)

    def test_row_select_differs_and_order_free(self):
        k = self.a("S='Y'", "tbl:T.S", "self", ["BIZ = 'K'", "LAST = 'Y'"])
        k2 = self.a("S='Y'", "tbl:T.S", "self", ["LAST='Y'", "BIZ='K'"])
        p2 = self.a("S='Y'", "tbl:T.S", "self", ["BIZ = 'P2'", "LAST = 'Y'"])
        self.assertEqual(k.id, k2.id)
        self.assertNotEqual(k.id, p2.id)

    def test_site_atom(self):
        x = self.a("a == b", src=None, site="A.java:10")
        y = self.a("a == b", src=None, site="B.java:10")
        self.assertTrue(x.by_site)
        self.assertNotEqual(x.id, y.id)
        self.assertFalse(self.a("a == b").by_site)

    def test_kind_and_side_differ(self):
        self.assertNotEqual(self.a("v", kind="choice").id, self.a("v", kind="unknown").id)
        g = Rule.from_dict({"id": "G-1", "side": "guide", "kind": "ELIGIBILITY", "role": "GRANT",
                            "when": {"opaque": "", "kind": "unknown", "text": "t", "site": "p1"}})
        c = Rule.from_dict({"id": "C-1", "side": "code", "kind": "ELIGIBILITY", "role": "GRANT",
                            "when": {"opaque": "", "kind": "unknown", "text": "t", "site": "p1"}})
        self.assertNotEqual(g.when.id, c.when.id)

    def test_given_id_checked(self):
        with self.assertRaises(IRError):
            cond_from_json({"opaque": "U-wrong", "kind": "unknown", "text": "t", "site": "x:1"})
        a = cond_from_json({"opaque": "U-given", "kind": "unknown"})
        self.assertEqual(a.id, "U-given")


class ValidationTest(unittest.TestCase):
    def bad(self, **change):
        d = sample_rule()
        d.update(change)
        with self.assertRaises(IRError):
            Rule.from_dict(d)

    def test_enums(self):
        self.bad(kind="X")
        self.bad(role="MAYBE")
        self.bad(side="both")
        self.bad(ir=2)
        self.bad(status="final")

    def test_exception_needs_parent(self):
        self.bad(role="EXCEPTION", exception_of=[])

    def test_values_need_source(self):
        d = sample_rule()
        del d["values"]["V-12"]["source"]
        with self.assertRaises(IRError):
            Rule.from_dict(d)

    def test_missing_ref(self):
        self.bad(values={})

    def test_premise_confirmed(self):
        self.bad(premises=[{"term": "T:P", "op": "=", "value": 1}])

    def test_pred_shapes(self):
        for d in ({"term": "T:A", "subject": "who", "op": "=", "value": 1},
                  {"term": "T:A", "subject": "self", "op": "~", "value": 1},
                  {"term": "T:A", "subject": "self", "op": "in", "value": []},
                  {"term": "T:A", "subject": "self", "op": "between", "value": [1]},
                  {"term": "T:A", "subject": "self", "op": "is_null", "value": 1},
                  {"term": "T:A", "subject": "self", "op": "="},
                  {"subject": "count", "op": ">=", "value": 1.5},
                  {"subject": "count:rel:c", "op": ">=", "value": 1,
                   "where": {"term": "T:A", "subject": "any", "op": "=", "value": 1}},
                  {"foo": 1}):
            with self.assertRaises(IRError, msg=str(d)):
                cond_from_json(d)

    def test_subjects(self):
        for s in ("self", "household", "any", "all", "any:rel:01", "all:rel:spouse"):
            Pred("T:A", s, "=", 1)
        for s in ("any:01", "rel:01", "self:x", "exists:rel:a"):
            with self.assertRaises(IRError):
                Pred("T:A", s, "=", 1)

    def test_state_path_checks(self):
        for d in ({"id": "W", "column": "T:S", "action": "move"},
                  {"id": "W", "column": "T:S", "values": []},
                  {"id": "W", "column": "T:S", "values": ["Y"], "current": "filter"},
                  {"id": "W", "column": "T:S", "values": ["Y"], "row_subject": "spouse"}):
            with self.assertRaises(IRError, msg=str(d)):
                StatePath.from_dict(d)


class HelpersTest(unittest.TestCase):
    def test_walk_atoms_terms(self):
        r = Rule.from_dict(sample_rule())
        self.assertEqual(ir.terms(r.when), {"T:AGE", "T:INCM"})
        self.assertEqual(len(ir.atoms(r.when)), 1)
        c = And((Not(Pred("T:A", "self", "=", 1)), Pred("T:A", "self", "=", 1)))
        self.assertEqual(ir.terms(c), {"T:A"})

    def test_canon_json_stable(self):
        self.assertEqual(ir.canon_json({"b": 1, "a": "가"}), '{"a":"가","b":1}')


if __name__ == "__main__":
    unittest.main()
