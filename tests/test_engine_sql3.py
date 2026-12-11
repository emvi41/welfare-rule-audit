"""M1-c: SQL 조건식 → (참 집합, 거짓 집합)(설계도 §10.0.6 코드(SQL)). 3값 논리 진리표를 전수 대조한다."""
import itertools
import random
import unittest

from rulekit.engine import box as bx
from rulekit.engine import normal, sql3
from rulekit.engine.ir import BOTTOM, Atom, Pred, TermDef

TERMS = {
    "T:A": TermDef("T:A", "int", nullable=True),
    "T:N": TermDef("T:N", "int"),
    "T:C": TermDef("T:C", "code", codes=("1", "2", "3"), nullable=True),
    "T:INC": TermDef("T:INC", "money", nullable=True),
    "T:AGE": TermDef("T:AGE", "int"),
    "T:STAT": TermDef("T:STAT", "code", codes=("Y", "N", "09"), nullable=True),
}
RES = sql3.Resolver({"A": ("T:A", "self"), "N": ("T:N", "self"), "C": ("T:C", "self"), "t.inc": ("T:INC", "self"),
                     "AGE": ("T:AGE", "self"), "STAT": ("T:STAT", "self")})
SP = bx.Space(TERMS)
DIMS = {"A": ("v", "T:A", "self"), "N": ("v", "T:N", "self"), "C": ("v", "T:C", "self")}
GRID = {"A": [None, 0, 1, 2, 3, 4, 5], "N": [0, 1, 2, 3, 4, 5], "C": [None, "1", "2", "3"]}
POINTS = [dict(zip(GRID, v)) for v in itertools.product(*GRID.values())]


def region(c):
    cl, _ = normal.normalize(c, TERMS)
    return SP.region(cl)


def inside(R, row):
    pt = {DIMS[k]: (BOTTOM if v is None else v) for k, v in row.items()}
    return SP.contains(R, pt)


# ---- 독립 기준: 클레이니 3값 논리를 파이썬 값으로 직접 계산(None = NULL/unknown)

def k_and(a, b):
    if a is False or b is False:
        return False
    if a is None or b is None:
        return None
    return True


def k_or(a, b):
    if a is True or b is True:
        return True
    if a is None or b is None:
        return None
    return False


def k_not(a):
    return None if a is None else (not a)


def k_cmp(a, op, b):
    if a is None or b is None:
        return None
    return {"=": a == b, "<>": a != b, "<": a < b, "<=": a <= b, ">": a > b, ">=": a >= b}[op]


class Gen:
    """(SQL 글자, 기준 평가 함수) 쌍을 만든다."""

    def __init__(self, rng):
        self.rng = rng

    def leaf(self):
        r = self.rng
        k = r.randrange(11)
        n = r.randint(0, 5)
        op = r.choice(["=", "<>", "<", "<=", ">", ">="])
        if k == 0:
            return f"A {op} {n}", lambda x: k_cmp(x["A"], op, n)
        if k == 1:
            return f"N {op} {n}", lambda x: k_cmp(x["N"], op, n)
        if k == 2:
            v = r.choice("123")
            return f"C = '{v}'", lambda x: k_cmp(x["C"], "=", v)
        if k == 3:
            vals = r.sample([0, 1, 2, 3, 4, None], r.randint(1, 3))
            neg = r.random() < 0.5
            lst = ", ".join("NULL" if v is None else str(v) for v in vals)

            def f(x, vals=vals, neg=neg):
                acc = False
                for v in vals:
                    acc = k_or(acc, k_cmp(x["A"], "=", v))
                return k_not(acc) if neg else acc
            return f"A {'NOT ' if neg else ''}IN ({lst})", f
        if k == 4:
            lo = r.randint(0, 4)
            hi = r.randint(lo, 5)
            neg = r.random() < 0.5
            f = (lambda x: k_and(k_cmp(x["A"], ">=", lo), k_cmp(x["A"], "<=", hi)))
            return (f"A {'NOT ' if neg else ''}BETWEEN {lo} AND {hi}",
                    (lambda x: k_not(f(x))) if neg else f)
        if k == 5:
            neg = r.random() < 0.5
            col = r.choice("AC")
            return (f"{col} IS {'NOT ' if neg else ''}NULL",
                    lambda x: (x[col] is not None) if neg else (x[col] is None))
        if k == 6:
            d = r.choice([0, 3, None])
            ds = "NULL" if d is None else str(d)
            return (f"NVL(A, {ds}) {op} {n}",
                    lambda x: k_cmp(x["A"] if x["A"] is not None else d, op, n))
        if k == 7:
            els = r.random() < 0.6
            txt = f"CASE WHEN A > {n} THEN 'Y'{' ELSE ' + chr(39) + 'N' + chr(39) if els else ''} END = 'Y'"

            def f(x):
                c = k_cmp(x["A"], ">", n)
                v = "Y" if c is True else ("N" if els else None)
                return k_cmp(v, "=", "Y")
            return txt, f
        if k == 8:
            tgt = r.choice(["Y", "Z", "N"])

            def f(x):
                c = x["C"]
                v = "Y" if c == "1" else ("Z" if c is None else "N")
                return k_cmp(v, "=", tgt)
            return f"DECODE(C, '1', 'Y', NULL, 'Z', 'N') = '{tgt}'", f
        if k == 9:
            return f"NULL {op} A", lambda x: None
        return f"{n} {op} A", lambda x: k_cmp(n, op, x["A"])

    def expr(self, depth):
        r = self.rng
        if depth == 0 or r.random() < 0.3:
            return self.leaf()
        k = r.choice(["and", "or", "not"])
        if k == "not":
            s, f = self.expr(depth - 1)
            return f"NOT ({s})", lambda x: k_not(f(x))
        (s1, f1), (s2, f2) = self.expr(depth - 1), self.expr(depth - 1)
        if k == "and":
            return f"({s1}) AND ({s2})", lambda x: k_and(f1(x), f2(x))
        return f"({s1}) OR ({s2})", lambda x: k_or(f1(x), f2(x))


class TruthTableTest(unittest.TestCase):
    def test_random_expressions(self):
        """무작위 SQL 식 200개 × 격자 168점: T·F 집합이 클레이니 3값 논리와 같다."""
        rng = random.Random(20261211)
        g = Gen(rng)
        for i in range(200):
            s, f = g.expr(3)
            p = sql3.pair(s, RES)
            RT, RF = region(p.T), region(p.F)
            for x in POINTS:
                want = f(x)
                self.assertEqual(inside(RT, x), want is True, msg=f"#{i} T {s} {x}")
                self.assertEqual(inside(RF, x), want is False, msg=f"#{i} F {s} {x}")

    def test_unknown_is_neither(self):
        p = sql3.pair("A > 3", RES)
        self.assertFalse(inside(region(p.T), {"A": None, "N": 0, "C": None}))
        self.assertFalse(inside(region(p.F), {"A": None, "N": 0, "C": None}))


class DesignCasesTest(unittest.TestCase):
    """§13.2 127·128의 SQL 부분."""

    def test_127_not_gt_excludes_bottom(self):
        T = sql3.filter_cond("AGE >= 65 AND NOT (t.inc > 1000)", RES)
        R = region(T)
        inc, age = ("v", "T:INC", "self"), ("v", "T:AGE", "self")
        self.assertFalse(SP.contains(R, {age: 70, inc: BOTTOM}))      # 근로소득 ⊥은 걸러짐
        self.assertTrue(SP.contains(R, {age: 70, inc: 1000}))
        self.assertFalse(SP.contains(R, {age: 70, inc: 1001}))
        # 지침 쪽 "X 초과 제외"(기본값 없음): ⊥은 "X 초과"를 만족하지 않으므로 지급 → 두 쪽이 ⊥에서 갈림(좁음)
        guide = SP.intersect(SP.literal(Pred("T:AGE", "self", ">=", 65)),
                             SP.complement(SP.literal(Pred("T:INC", "self", ">=", 1001))))
        self.assertTrue(SP.contains(guide, {age: 70, inc: BOTTOM}))
        self.assertFalse(SP.subset(guide, R))

    def test_128_not_equal_excludes_bottom(self):
        st = ("v", "T:STAT", "self")
        R = region(sql3.filter_cond("STAT <> 'Y'", RES))
        self.assertFalse(SP.contains(R, {st: BOTTOM}))
        self.assertTrue(SP.contains(R, {st: "N"}))
        R2 = region(sql3.filter_cond("STAT NOT IN ('Y', '09')", RES))
        self.assertFalse(SP.contains(R2, {st: BOTTOM}))
        Rn = region(sql3.filter_cond("STAT IS NULL", RES))
        self.assertTrue(SP.contains(Rn, {st: BOTTOM}))


class ParserTest(unittest.TestCase):
    def test_paren_value_vs_bool(self):
        self.assertIsInstance(sql3.parse("(A) = 1"), sql3.Cmp)
        self.assertIsInstance(sql3.parse("(A + 1) > 2"), sql3.Cmp)
        self.assertIsInstance(sql3.parse("(A = 1)"), sql3.Cmp)
        self.assertIsInstance(sql3.parse("(A = 1 OR N = 2) AND C = '1'"), sql3.BoolOp)

    def test_binds_and_opaque(self):
        p = sql3.pair("A = #{year} AND UPPER(C) = 'X'", RES)
        atoms = [x for x in p.T.items if isinstance(x, Atom)]
        self.assertEqual(len(atoms), 2)
        self.assertTrue(all(a.by_site and a.side == "code" for a in atoms))
        q = sql3.pair("NOT (UPPER(C) = 'X')", RES)
        self.assertEqual(q.F, sql3.pair("UPPER(C) = 'X'", RES).T)   # 같은 글자는 같은 원자

    def test_const_resolver_and_origin(self):
        from rulekit.engine.ir import Origin, RowBinding
        o = Origin("req:gbn", RowBinding("self"))
        res = sql3.Resolver({"A": ("T:A", "self")}, consts={"#{one}": 1}, origins={"FLAG = 'Y'": o})
        self.assertEqual(sql3.filter_cond("A = #{one}", res), Pred("T:A", "self", "=", 1))
        a = sql3.filter_cond("FLAG = 'Y'", res)
        self.assertFalse(a.by_site)

    def test_exists_resolver(self):
        class R(sql3.Resolver):
            def exists(self, body, neg):
                return Pred("T:N", "self", ">=", 1) if "member" in body else None
        p = sql3.pair("NOT EXISTS (SELECT 1 FROM member m WHERE m.id = t.id)", R())
        self.assertEqual(p.T, sql3._not(Pred("T:N", "self", ">=", 1)))
        u = sql3.filter_cond("EXISTS (SELECT 1 FROM other)", R())
        self.assertIsInstance(u, Atom)

    def test_errors(self):
        for s in ("A >", "A IN (SELECT x FROM t)", "A NOT = 1", "CASE END = 1", "A = 1 B"):
            with self.assertRaises(sql3.SQLError, msg=s):
                sql3.pair(s, RES)

    def test_like(self):
        self.assertEqual(sql3.filter_cond("C LIKE '1'", RES), Pred("T:C", "self", "=", "1"))
        self.assertIsInstance(sql3.filter_cond("C LIKE '1%'", RES), Atom)


if __name__ == "__main__":
    unittest.main()
