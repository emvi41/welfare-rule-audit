"""M1-a: 정규형(설계도 §6 정규형 1~5·7)과 증명 동치 병합(§9.8)."""
import itertools
import random
import unittest

from rulekit.engine import normal
from rulekit.engine.ir import (BOTTOM, FALSE, TRUE, And, Atom, Const, Count, Not, Or, Origin, Pred, RowBinding, Rule,
                               TermDef)

TERMS = {
    "T:A": TermDef("T:A", "int"),
    "T:B": TermDef("T:B", "int", nullable=True),
    "T:C": TermDef("T:C", "code", codes=(1, 2, 3)),
    "T:D": TermDef("T:D", "code", codes=(1, 2, 3), nullable=True),
    "T:M": TermDef("T:M", "money", unit="원"),
    "T:F": TermDef("T:F", "bool"),
}
U1 = Atom("unknown", "u1", Origin("ui:s#ds.u1", RowBinding("self")))
U2 = Atom("choice", "u2", Origin("ui:s#ds.u2", RowBinding("self")))


def P(t, op, v=None, s="self", **kw):
    return Pred(t, s, op, v, **kw)


def ev_pred(p, pt):
    v = pt[p.term]
    if p.op == "is_null":
        return v is BOTTOM
    if p.op == "not_null":
        return v is not BOTTOM
    if v is BOTTOM:
        return False   # 지침 의미(기본값 없음): 값 없는 사람은 비교어 술어를 만족하지 않는다
    k = p.value
    return {"=": v == k, "!=": v != k, "<": v < k if not isinstance(k, tuple) else None,
            "<=": v <= k if not isinstance(k, tuple) else None, ">": v > k if not isinstance(k, tuple) else None,
            ">=": v >= k if not isinstance(k, tuple) else None,
            "in": isinstance(k, tuple) and v in k, "not_in": isinstance(k, tuple) and v not in k,
            "between": isinstance(k, tuple) and len(k) == 2 and k[0] <= v <= k[1]}[p.op]


def ev(c, pt):
    if isinstance(c, Const):
        return c.value
    if isinstance(c, And):
        return all(ev(x, pt) for x in c.items)
    if isinstance(c, Or):
        return any(ev(x, pt) for x in c.items)
    if isinstance(c, Not):
        return not ev(c.item, pt)
    if isinstance(c, Atom):
        return pt[c.id]
    if isinstance(c, Pred):
        return ev_pred(c, pt)
    raise TypeError(c)


def ev_dnf(clauses, pt):
    return any(all(ev(lt, pt) for lt in cl) for cl in clauses)


def points():
    for a, b, c, d, u1, u2 in itertools.product(range(5), [BOTTOM, *range(5)], (1, 2, 3), (BOTTOM, 1, 2, 3),
                                                  (False, True), (False, True)):
        yield {"T:A": a, "T:B": b, "T:C": c, "T:D": d, U1.id: u1, U2.id: u2}


def rand_leaf(rng):
    t = rng.choice(["T:A", "T:B", "T:C", "T:D", "atom"])
    if t == "atom":
        return rng.choice([U1, U2])
    if t in ("T:A", "T:B"):
        op = rng.choice(["=", "!=", "<", "<=", ">", ">=", "between", "is_null"])
        if op == "between":
            lo = rng.randint(0, 4)
            return P(t, op, [lo, rng.randint(lo, 4)])
        if op == "is_null":
            return P(t, op)
        return P(t, op, rng.randint(-1, 5))
    op = rng.choice(["=", "!=", "in", "not_in", "is_null"])
    if op in ("in", "not_in"):
        return P(t, op, rng.sample([1, 2, 3], rng.randint(1, 3)))
    if op == "is_null":
        return P(t, op)
    return P(t, op, rng.randint(1, 3))


def rand_cond(rng, depth):
    if depth == 0 or rng.random() < 0.3:
        return rand_leaf(rng)
    k = rng.choice(["and", "or", "not"])
    if k == "not":
        return Not(rand_cond(rng, depth - 1))
    items = tuple(rand_cond(rng, depth - 1) for _ in range(rng.randint(2, 3)))
    return And(items) if k == "and" else Or(items)


class PredNormalTest(unittest.TestCase):
    def n(self, p):
        return normal.normalize_pred(p, TERMS.get(p.term))

    def test_int_strict(self):
        self.assertEqual(self.n(P("T:A", ">", 3)), P("T:A", ">=", 4))
        self.assertEqual(self.n(P("T:A", "<", 3)), P("T:A", "<=", 2))
        self.assertEqual(self.n(P("T:M", ">", 3)), P("T:M", ">=", 4))

    def test_decimal_strict_kept(self):
        t = TermDef("T:R", "decimal")
        self.assertEqual(normal.normalize_pred(P("T:R", ">", 3), t).op, ">")

    def test_date_not_shifted(self):
        t = TermDef("T:DT", "date")
        self.assertEqual(normal.normalize_pred(P("T:DT", ">", 20260131), t), P("T:DT", ">", 20260131))

    def test_between(self):
        self.assertEqual(self.n(P("T:A", "between", [1, 3])), And((P("T:A", ">=", 1), P("T:A", "<=", 3))))

    def test_code(self):
        self.assertEqual(self.n(P("T:C", "=", 2)), P("T:C", "in", [2]))
        self.assertEqual(self.n(P("T:C", "!=", 2)), P("T:C", "not_in", [2]))
        self.assertEqual(self.n(P("T:C", "in", [3, 1, 3])), P("T:C", "in", [1, 3]))
        with self.assertRaises(normal.NormalError):
            self.n(P("T:C", "in", [9]))

    def test_bool(self):
        self.assertEqual(self.n(P("T:F", "!=", True)), P("T:F", "=", False))


class NnfTest(unittest.TestCase):
    def test_negation_non_null(self):
        self.assertEqual(normal.nnf(Not(P("T:A", ">", 2)), TERMS), P("T:A", "<=", 2))
        self.assertEqual(normal.nnf(Not(P("T:C", "in", [1])), TERMS), P("T:C", "not_in", [1]))

    def test_negation_nullable_kept(self):
        self.assertEqual(normal.nnf(Not(P("T:B", ">", 2)), TERMS), Not(P("T:B", ">=", 3)))
        self.assertEqual(normal.nnf(Not(P("T:Z", ">", 2)), TERMS), Not(P("T:Z", ">", 2)))

    def test_de_morgan(self):
        c = Not(And((P("T:A", ">=", 1), Or((U1, P("T:C", "=", 1))))))
        self.assertEqual(normal.nnf(c, TERMS),
                         Or((P("T:A", "<=", 0), And((Not(U1), P("T:C", "not_in", [1]))))))

    def test_count(self):
        self.assertEqual(normal.nnf(Not(Count(">", 1, "rel:c")), TERMS), Count("<=", 1, "rel:c"))
        self.assertEqual(normal.nnf(Count("<", 3, None, P("T:A", ">", 64)), TERMS),
                         Count("<=", 2, None, P("T:A", ">=", 65)))


class UnitsTest(unittest.TestCase):
    def test_convert(self):
        c = normal.to_base_units(P("T:M", "<=", 82, unit="만원"), TERMS)
        self.assertEqual(c, P("T:M", "<=", 820000))
        c = normal.to_base_units(P("T:M", "<=", 1.5, unit="천원"), TERMS)
        self.assertEqual(c, P("T:M", "<=", 1500))

    def test_unknown_or_mismatch(self):
        with self.assertRaises(normal.NormalError):
            normal.to_base_units(P("T:M", "<=", 1, unit="달러"), TERMS)
        with self.assertRaises(normal.NormalError):
            normal.to_base_units(P("T:M", "<=", 1, unit="개월"), TERMS)

    def test_custom_units(self):
        u = dict(normal.DEFAULT_UNITS, 달러=("달러", 1))
        t = {"T:X": TermDef("T:X", "money", unit="달러")}
        self.assertEqual(normal.to_base_units(P("T:X", "<=", 3), t, u), P("T:X", "<=", 3))


class DnfTest(unittest.TestCase):
    def test_distribution(self):
        c = And((Or((U1, U2)), P("T:A", ">=", 1)))
        cl = normal.dnf(normal.nnf(c, TERMS))
        self.assertEqual(len(cl), 2)

    def test_contradiction_and_absorption(self):
        c = Or((And((U1, Not(U1))), U2, And((U2, P("T:A", ">=", 1)))))
        self.assertEqual(normal.dnf(c), [frozenset((U2,))])

    def test_constants(self):
        self.assertEqual(normal.dnf(TRUE), [frozenset()])
        self.assertEqual(normal.dnf(FALSE), [])
        self.assertEqual(normal.dnf(Or((FALSE, U1))), [frozenset((U1,))])

    def test_limit(self):
        c = And(tuple(Or((Atom("unknown", f"a{i}", site=f"s{i}"), Atom("unknown", f"b{i}", site=f"s{i}")))
                      for i in range(8)))
        with self.assertRaises(normal.TooLarge):
            normal.dnf(c, max_clauses=100)
        cn = normal.canonical(c, TERMS, limits=normal.Limits(max_clauses=100))
        self.assertEqual(cn.proof, "sampled")

    def test_random_equivalence(self):
        """무작위 조건식(⊥ 허용 용어·원자 포함)에서 NNF·DNF가 의미를 바꾸지 않는다(시드 고정)."""
        rng = random.Random(20261211)
        pts = list(points())
        for i in range(150):
            c = rand_cond(rng, 3)
            cl = normal.dnf(normal.nnf(c, TERMS))
            for pt in pts:
                self.assertEqual(ev(c, pt), ev_dnf(cl, pt), msg=f"#{i} {c} at {pt}")


class ValuesTest(unittest.TestCase):
    TBL = {"V-1": {"keys": ["T:Y", "T:H"], "value": "T:STD",
                   "rows": [[2026, 1, 100], [2026, 2, 150], [2026, 7, 400]],
                   "open_key": {"term": "T:H", "from": 8, "step": 50}, "key_subjects": {"T:H": "household"},
                   "source": {"doc": "D"}}}
    TT = {"T:Y": TermDef("T:Y", "int"), "T:H": TermDef("T:H", "int", default_subject="household")}

    def test_expand(self):
        notes = normal.Notes()
        c = normal.expand_values(P("T:INC", "<=", s="household", ref="V-1"), self.TBL, self.TT, notes,
                                 normal.Limits(open_key_cap=9))
        self.assertIsInstance(c, Or)
        rows = {(a.items[0].value, a.items[1].value, a.items[2].value) for a in c.items}
        self.assertIn((2026, 8, 450), rows)
        self.assertIn((2026, 9, 500), rows)
        self.assertNotIn((2026, 10, 550), rows)
        self.assertEqual(c.items[0].items[1].subject, "household")
        self.assertTrue(notes.sampled)

    def test_snapshot_cap(self):
        notes = normal.Notes()
        c = normal.expand_values(P("T:INC", "<=", ref="V-1"), self.TBL, self.TT, notes, normal.Limits(open_key_cap=8),
                                 snapshot_max={"T:H": 12})
        self.assertIn(12, {a.items[1].value for a in c.items})

    def test_formula_step_is_sampled(self):
        tbl = {"V-1": dict(self.TBL["V-1"], open_key={"term": "T:H", "from": 8, "step_expr": "x*0.1"})}
        notes = normal.Notes()
        normal.expand_values(P("T:INC", "<=", ref="V-1"), tbl, self.TT, notes)
        self.assertTrue(notes.sampled)

    def test_no_open_key_exact(self):
        tbl = {"V-1": {k: v for k, v in self.TBL["V-1"].items() if k != "open_key"}}
        cn = normal.canonical(P("T:INC", "<=", ref="V-1"), self.TT, values=tbl)
        self.assertEqual(cn.proof, "exact")


class DerivedTest(unittest.TestCase):
    def test_bool_derived(self):
        defs = {"T:RCPT": P("T:C", "in", [1, 2])}
        c = normal.expand_derived(P("T:RCPT", "=", True, s="household"), defs)
        self.assertEqual(c, P("T:C", "in", [1, 2], s="household"))
        c = normal.expand_derived(P("T:RCPT", "=", False), defs)
        self.assertEqual(c, Not(P("T:C", "in", [1, 2])))
        self.assertEqual(normal.expand_derived(P("T:RCPT", "=", True, s="any"), defs), P("T:RCPT", "=", True, s="any"))

    def test_cycle(self):
        defs = {"T:X": P("T:Y", "=", True), "T:Y": P("T:X", "=", True)}
        with self.assertRaises(normal.NormalError):
            normal.expand_derived(P("T:X", "=", True), defs)


def rule(rid, when, side="code", **extra):
    d = {"id": rid, "side": side, "kind": "ELIGIBILITY", "role": "GRANT", "when": when,
         "then": [{"type": "decide", "term": "T:E", "value": "Y"}],
         "evidence": {"code": [{"path": [rid], "sites": [rid + ".java:1"]}]}}
    d.update(extra)
    return Rule.from_dict(d)


A65 = {"term": "T:A", "subject": "self", "op": ">=", "value": 65}
A64 = {"term": "T:A", "subject": "self", "op": ">", "value": 64}
C1 = {"term": "T:C", "subject": "self", "op": "=", "value": 1}
C1IN = {"term": "T:C", "subject": "self", "op": "in", "value": [1]}


class CanonicalTest(unittest.TestCase):
    def test_order_and_form_free(self):
        h1 = normal.canonical(rule("C-1", {"and": [A65, C1]}).when, TERMS).hash
        h2 = normal.canonical(rule("C-2", {"and": [C1IN, A64]}).when, TERMS).hash
        self.assertEqual(h1, h2)

    def test_subject_matters(self):
        a = normal.canonical(P("T:A", ">=", 65), TERMS).hash
        b = normal.canonical(P("T:A", ">=", 65, s="any"), TERMS).hash
        self.assertNotEqual(a, b)

    def test_rule_hash_includes_effect_and_role(self):
        r1 = rule("C-1", A65)
        r2 = rule("C-2", A65, then=[{"type": "decide", "term": "T:E", "value": "N"}])
        r3 = rule("C-3", A65, role="REQUIRE")
        h = {normal.rule_canonical(r, TERMS).hash for r in (r1, r2, r3)}
        self.assertEqual(len(h), 3)


class MergeTest(unittest.TestCase):
    def test_merge_exact(self):
        rs = [rule("C-2", {"and": [C1IN, A64]}), rule("C-1", {"and": [A65, C1]}), rule("C-3", C1)]
        m = normal.merge_equivalent(rs, TERMS)
        groups = sorted(g.members for g in m.merged)
        self.assertEqual(groups, [["C-1", "C-2"], ["C-3"]])
        g = [g for g in m.merged if len(g.members) == 2][0]
        self.assertEqual(g.rule.id, "C-1")
        self.assertEqual(len(g.uses), 2)
        self.assertEqual(m.candidates, [])

    def test_site_atoms_not_merged(self):
        w = {"opaque": "", "kind": "unknown", "text": "x == 1", "site": "S.java:1"}
        rs = [rule("C-1", w), rule("C-2", w)]
        m = normal.merge_equivalent(rs, TERMS)
        self.assertEqual(len(m.merged), 2)
        self.assertEqual(m.candidates, [["C-1", "C-2"]])

    def test_origin_atoms_merged(self):
        w = {"opaque": "", "kind": "unknown", "text": "x == 1", "origin": {"source": "ui:s#ds.x", "row": {"role": "self"}}}
        m = normal.merge_equivalent([rule("C-1", w), rule("C-2", w)], TERMS)
        self.assertEqual([g.members for g in m.merged], [["C-1", "C-2"]])

    def test_sampled_not_merged(self):
        tbl = {"V-1": {"keys": ["T:H"], "value": "T:S", "rows": [[1, 10]],
                       "open_key": {"term": "T:H", "from": 2, "step_expr": "?"}, "source": {"doc": "D"}}}
        w = {"term": "T:M", "subject": "self", "op": "<=", "ref": "V-1"}
        m = normal.merge_equivalent([rule("C-1", w, values=tbl), rule("C-2", w, values=tbl)], TERMS)
        self.assertEqual(len(m.merged), 2)
        self.assertEqual(m.candidates, [["C-1", "C-2"]])

    def test_equiv_oracle(self):
        r1 = rule("C-1", {"and": [A65, {"term": "T:A", "subject": "self", "op": ">=", "value": 60}]})
        r2 = rule("C-2", A65)
        self.assertEqual(len(normal.merge_equivalent([r1, r2], TERMS).merged), 2)
        m = normal.merge_equivalent([r1, r2], TERMS, equiv=lambda a, b: True)
        self.assertEqual([g.members for g in m.merged], [["C-1", "C-2"]])

    def test_equiv_only_same_effect(self):
        r1 = rule("C-1", A65)
        r2 = rule("C-2", A65, role="REQUIRE")
        m = normal.merge_equivalent([r1, r2], TERMS, equiv=lambda a, b: True)
        self.assertEqual(len(m.merged), 2)


if __name__ == "__main__":
    unittest.main()
