"""M1-b: 상자 대수(설계도 §6 정규형 6, §10.0.6). 성질 기반 무작위 시험은 시드를 고정한다."""
import itertools
import random
import unittest
from decimal import Decimal

from rulekit.engine import box as bx
from rulekit.engine import normal
from rulekit.engine.ir import BOTTOM, Atom, Count, Exists, Not, Origin, Pred, RowBinding, TermDef

TERMS = {
    "T:A": TermDef("T:A", "int", nullable=True),
    "T:N": TermDef("T:N", "int"),
    "T:C": TermDef("T:C", "code", codes=("1", "2", "3"), nullable=True),
    "T:S": TermDef("T:S", "str"),
    "T:R": TermDef("T:R", "decimal", eps=Decimal("0.01")),
    "T:I": TermDef("T:I", "money", nullable=True, null_default=0, has_null_default=True),
}
U = Atom("unknown", "u", Origin("ui:x#ds.u", RowBinding("self")))
DA, DN, DC, DS, DU = ("v", "T:A", "self"), ("v", "T:N", "self"), ("v", "T:C", "self"), ("v", "T:S", "self"), ("atom", U.id)
GRID = {DA: [BOTTOM, *range(-2, 8)], DN: list(range(-2, 8)), DC: [BOTTOM, "1", "2", "3"], DS: ["a", "b", "c", "zz"],
        DU: [False, True]}


def P(t, op, v=None, s="self"):
    return Pred(t, s, op, v)


def ev_pred(p, v):
    if p.op == "is_null":
        return v is BOTTOM
    if p.op == "not_null":
        return v is not BOTTOM
    if v is BOTTOM:
        return False
    k = p.value
    return {"=": lambda: v == k, "!=": lambda: v != k, "<": lambda: v < k, "<=": lambda: v <= k,
            ">": lambda: v > k, ">=": lambda: v >= k, "in": lambda: v in k, "not_in": lambda: v not in k,
            "between": lambda: k[0] <= v <= k[1]}[p.op]()


def ev_lit(lit, pt):
    if isinstance(lit, Not):
        return not ev_lit(lit.item, pt)
    if isinstance(lit, Atom):
        return pt[("atom", lit.id)]
    return ev_pred(lit, pt[("v", lit.term, "self")])


def rand_lit(rng):
    k = rng.choice(["A", "N", "C", "S", "U"])
    if k == "U":
        lit = U
    elif k in ("A", "N"):
        op = rng.choice(["=", "!=", "<", "<=", ">", ">=", "between", "in", "not_in"] + (["is_null"] if k == "A" else []))
        t = "T:" + k
        if op == "between":
            lo = rng.randint(0, 5)
            lit = P(t, op, [lo, rng.randint(lo - 1, 5)])
        elif op in ("in", "not_in"):
            lit = P(t, op, rng.sample(range(6), rng.randint(1, 3)))
        elif op == "is_null":
            lit = P(t, op)
        else:
            lit = P(t, op, rng.randint(0, 5))
    elif k == "C":
        op = rng.choice(["in", "not_in", "is_null", "not_null"])
        lit = P("T:C", op, rng.sample(["1", "2", "3"], rng.randint(1, 3))) if op in ("in", "not_in") else P("T:C", op)
    else:
        op = rng.choice(["=", "!=", "in", "not_in"])
        v = rng.sample(["a", "b", "c"], rng.randint(1, 2))
        lit = P("T:S", op, v if op in ("in", "not_in") else v[0])
    return Not(lit) if rng.random() < 0.35 else lit


def rand_dnf(rng):
    return [frozenset(rand_lit(rng) for _ in range(rng.randint(1, 3))) for _ in range(rng.randint(0, 3))]


def all_points():
    ks = list(GRID)
    for vals in itertools.product(*(GRID[k] for k in ks)):
        yield dict(zip(ks, vals))


PTS = list(all_points())


class NumSetTest(unittest.TestCase):
    def mk(self, ivs, bot=False, integer=True, dlo=None, nullable=True):
        return bx.NumSet(tuple(ivs), bot, integer, dlo, nullable)

    def test_int_open_to_closed(self):
        s = self.mk([(1, False, 5, False)])
        self.assertEqual(s.ivs, ((2, True, 4, True),))

    def test_int_adjacent_merge(self):
        s = self.mk([(1, True, 3, True), (4, True, 6, True)])
        self.assertEqual(s.ivs, ((1, True, 6, True),))

    def test_decimal_gap_point(self):
        s = self.mk([(None, False, 3, False), (3, False, None, False)], integer=False)
        self.assertEqual(len(s.ivs), 2)
        self.assertFalse(s.contains(3))
        self.assertEqual(s.complement().ivs, ((3, True, 3, True),))

    def test_complement_bottom(self):
        s = self.mk([(1, True, 2, True)])
        c = s.complement()
        self.assertTrue(c.bot)
        self.assertTrue(c.contains(BOTTOM))
        self.assertTrue(s.union(c).full())
        self.assertTrue(s.intersect(c).empty())

    def test_count_floor(self):
        s = self.mk([(None, False, 3, True)], dlo=0, nullable=False)
        self.assertEqual(s.ivs, ((0, True, 3, True),))
        self.assertEqual(s.complement().ivs, ((4, True, None, False),))

    def test_candidates(self):
        s = self.mk([(3, True, 5, True)])
        self.assertEqual(set(s.candidates()), {2, 3, 4, 5, 6, BOTTOM})
        d = self.mk([(Decimal("0.5"), True, None, False)], integer=False, nullable=False)
        self.assertIn(Decimal("0.49"), d.candidates(Decimal("0.01")))

    def test_date_shift(self):
        self.assertEqual(bx._shift(20260131, 1), 20260201)
        self.assertEqual(bx._shift("2026-03-01", -1), "2026-02-28")


class CoSetTest(unittest.TestCase):
    def test_ops(self):
        a = bx.CoSet(frozenset({"a", "b"}))
        b = bx.CoSet(frozenset({"b"}), neg=True)
        self.assertEqual(a.intersect(b).key(), bx.CoSet(frozenset({"a"})).key())
        self.assertTrue(a.union(a.complement()).full())
        self.assertTrue(b.contains("zz"))
        n = bx.CoSet(frozenset({"a"}), nullable=True)
        self.assertTrue(n.complement().contains(BOTTOM))


class LiteralTest(unittest.TestCase):
    def test_literal_matches_evaluation(self):
        sp = bx.Space(TERMS)
        rng = random.Random(7)
        for _ in range(300):
            lit = rand_lit(rng)
            R = sp.literal(lit)
            for pt in PTS[:: 97]:
                self.assertEqual(sp.contains(R, pt) if R else False, ev_lit(lit, pt), msg=f"{lit} {pt}")

    def test_null_default_guide(self):
        sp = bx.Space(TERMS)
        d = ("v", "T:I", "self")
        le = sp.literal(P("T:I", "<=", 100), null_default=True)
        gt = sp.literal(P("T:I", ">", 100), null_default=True)
        self.assertTrue(sp.contains(le, {d: BOTTOM}))      # 소득 없음 = 0 ≤ 100
        self.assertFalse(sp.contains(gt, {d: BOTTOM}))
        self.assertFalse(sp.contains(sp.literal(P("T:I", "<=", 100)), {d: BOTTOM}))   # 코드(SQL): ⊥은 참 집합 밖

    def test_count_exists_atom(self):
        sp = bx.Space(TERMS)
        r = sp.literal(Count(">=", 2, "rel:child"))
        self.assertTrue(sp.contains(r, {("cnt", "rel:child", None): 2}))
        self.assertFalse(sp.contains(r, {("cnt", "rel:child", None): 1}))
        hh = sp.literal(Count("<=", 0))
        self.assertTrue(sp.is_empty(hh))                    # 가구원 수는 1 이상
        e = sp.literal(Not(Exists("rel:spouse")))
        self.assertTrue(sp.contains(e, {("exists", "rel:spouse"): False}))

    def test_not_simple(self):
        sp = bx.Space(TERMS)
        with self.assertRaises(bx.NotSimple):
            sp.literal(P("T:A", ">=", 1, s="any"))


class AlgebraTest(unittest.TestCase):
    def test_random_algebra_against_grid(self):
        """무작위 영역 두 개의 교·합·차·여·포함·같음을 격자 전수 평가와 대조한다(격자는 모든 경계 부류를 덮음)."""
        sp = bx.Space(TERMS)
        rng = random.Random(20261211)
        for i in range(120):
            c1, c2 = rand_dnf(rng), rand_dnf(rng)
            R1, R2 = sp.region(c1), sp.region(c2)
            f1 = [any(all(ev_lit(lt, pt) for lt in cl) for cl in c1) for pt in PTS]
            f2 = [any(all(ev_lit(lt, pt) for lt in cl) for cl in c2) for pt in PTS]
            ops = {"and": (sp.intersect(R1, R2), [a and b for a, b in zip(f1, f2)]),
                   "or": (sp.union(R1, R2), [a or b for a, b in zip(f1, f2)]),
                   "minus": (sp.minus(R1, R2), [a and not b for a, b in zip(f1, f2)]),
                   "not": (sp.complement(R1), [not a for a in f1])}
            for name, (R, f) in ops.items():
                got = [sp.contains(R, pt) for pt in PTS[:: 13]]
                self.assertEqual(got, f[:: 13], msg=f"#{i} {name}")
                self.assertEqual(sp.is_empty(R), not any(f), msg=f"#{i} {name} empty")
            self.assertEqual(sp.subset(R1, R2), all(b or not a for a, b in zip(f1, f2)), msg=f"#{i} subset")
            self.assertEqual(sp.equal(R1, R2), f1 == f2, msg=f"#{i} equal")

    def test_disjoint_union(self):
        sp = bx.Space(TERMS)
        R = sp.union(sp.literal(P("T:N", ">=", 1)), sp.literal(P("T:N", "<=", 3)))
        for a, b in itertools.combinations(R, 2):
            self.assertIsNone(sp.intersect_box(a, b))

    def test_too_large(self):
        sp = bx.Space(TERMS, max_boxes=8)
        A = []
        with self.assertRaises(bx.TooLarge):
            for i in range(12):
                A = sp.union(A, sp.region([frozenset((P("T:N", "=", i), Atom("unknown", f"x{i}", site=str(i))))]))

    def test_witness_and_candidates(self):
        sp = bx.Space(TERMS)
        R = sp.region([frozenset((P("T:N", ">=", 3), P("T:N", "<=", 5), Not(U)))])
        w = sp.witness(R[0])
        self.assertTrue(sp.contains(R, w))
        self.assertEqual(set(sp.candidates(DN, R)), {2, 3, 4, 5, 6})


class EquivOracleTest(unittest.TestCase):
    """normal.merge_equivalent에 상자 동치를 넘기면 글자가 달라도 같은 영역의 규칙을 합친다."""

    def test_box_equiv_merges(self):
        from rulekit.engine.ir import Rule

        def rule(rid, when):
            return Rule.from_dict({"id": rid, "side": "code", "kind": "ELIGIBILITY", "role": "GRANT", "when": when,
                                   "then": [{"type": "decide", "term": "T:E", "value": "Y"}]})
        r1 = rule("C-1", {"and": [{"term": "T:N", "subject": "self", "op": ">=", "value": 65},
                                  {"term": "T:N", "subject": "self", "op": ">=", "value": 60}]})
        r2 = rule("C-2", {"term": "T:N", "subject": "self", "op": ">=", "value": 65})
        r3 = rule("C-3", {"term": "T:A", "subject": "self", "op": ">=", "value": 65})
        sp = bx.Space(TERMS)

        def equiv(a, b):
            ra = sp.region(normal.normalize(a.when, TERMS)[0])
            rb = sp.region(normal.normalize(b.when, TERMS)[0])
            return sp.equal(ra, rb)
        m = normal.merge_equivalent([r1, r2, r3], TERMS, equiv=equiv)
        self.assertEqual(sorted(g.members for g in m.merged), [["C-1", "C-2"], ["C-3"]])


if __name__ == "__main__":
    unittest.main()
