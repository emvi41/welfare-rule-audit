"""M1-d: 술어 주체와 양화(설계도 §10.0.6). 작은 가구 전수 대조와 실현 확인의 건전·완전성. 시드는 고정한다."""
import itertools
import random
import unittest

from rulekit.engine import box as bx
from rulekit.engine import normal
from rulekit.engine import subject as sj
from rulekit.engine.ir import BOTTOM, And, Count, Exists, Not, Or, Pred, TermDef

TERMS = {
    "T:AGE": TermDef("T:AGE", "int"),                                       # 값 없음 불가
    "T:INC": TermDef("T:INC", "money", nullable=True),                     # 값 없음 허용, 기본값 없음
    "T:WRK": TermDef("T:WRK", "money", nullable=True, null_default=0, has_null_default=True),  # 기본값 0
    "T:KND": TermDef("T:KND", "code", codes=("A", "B"), nullable=True),
}
VALS = {"T:AGE": [10, 65, 70], "T:INC": [BOTTOM, 0, 100], "T:WRK": [BOTTOM, 0, 100], "T:KND": [BOTTOM, "A", "B"]}
FILL = {"T:AGE": 30, "T:INC": 50, "T:WRK": 50, "T:KND": "A"}
CONSTS = {"T:AGE": [65, 30], "T:INC": [0, 100, 50], "T:WRK": [0, 100], "T:KND": ["A", "B"]}
RELS = ("spouse", "child", "other")
SUBJECTS = ("self", "any", "all", "any:rel:spouse", "all:rel:child", "any:rel:child", "all:rel:spouse")


def households(terms_used, max_others=2):
    """쓰인 용어만 바꾸는 작은 가구 전수(본인 + 가구원 0~max_others, 관계 3종)."""
    used = sorted(terms_used)
    combos = [dict(zip(used, vs)) for vs in itertools.product(*(VALS[t] for t in used))]

    def member(rel, combo):
        vals = dict(FILL)
        vals.update(combo)
        return sj.Member(rel, tuple(sorted(vals.items())))
    selves = [member(None, c) for c in combos]
    others = [member(r, c) for r in RELS for c in combos]
    for me in selves:
        for n in range(max_others + 1):
            for rest in itertools.combinations_with_replacement(range(len(others)), n):
                yield sj.Household((me,) + tuple(others[i] for i in rest))


def rand_leaf(rnd):
    k = rnd.random()
    if k < 0.08:
        return Exists("rel:" + rnd.choice(RELS[:2]))
    if k < 0.2:
        t = rnd.choice(["T:AGE", "T:INC", "T:WRK"])
        wop = rnd.choice([">=", "<", "is_null"])
        where = None if rnd.random() < 0.3 else (Pred(t, "self", wop) if wop == "is_null"
                                                  else Pred(t, "self", wop, rnd.choice(CONSTS[t])))
        rel = None if rnd.random() < 0.5 else "rel:" + rnd.choice(RELS[:2])
        return Count(rnd.choice([">=", "<=", "=", ">", "<"]), rnd.choice([0, 1, 2]), rel, where)
    t = rnd.choice(sorted(TERMS))
    subj = rnd.choice(SUBJECTS)
    if t == "T:KND":
        op = rnd.choice(["=", "!=", "in", "not_in", "is_null", "not_null"])
        if op in ("in", "not_in"):
            return Pred(t, subj, op, tuple(rnd.sample(["A", "B", BOTTOM], rnd.choice([1, 2]))))
    else:
        op = rnd.choice([">=", ">", "<=", "<", "=", "!=", "between", "is_null", "not_null"])
    if op in ("is_null", "not_null"):
        return Pred(t, subj, op)
    if op == "between":
        a, b = sorted(rnd.sample(CONSTS[t] + [CONSTS[t][0] + 1], 2))
        return Pred(t, subj, op, (a, b))
    return Pred(t, subj, op, rnd.choice(CONSTS[t]))


def rand_cond(rnd, depth=2):
    if depth == 0 or rnd.random() < 0.35:
        x = rand_leaf(rnd)
        return Not(x) if rnd.random() < 0.25 else x
    items = tuple(rand_cond(rnd, depth - 1) for _ in range(rnd.choice([2, 3])))
    x = And(items) if rnd.random() < 0.5 else Or(items)
    return Not(x) if rnd.random() < 0.2 else x


def terms_in(c):
    from rulekit.engine.ir import walk
    out = set()
    for x in walk(c):
        if isinstance(x, Pred):
            out.add(x.term)
        if isinstance(x, Count) and x.where is not None:
            out.add(x.where.term)
    return out


def point(hh, region, conv, space):
    pt = {}
    for d in space.dims_of(region):
        if d[0] == "atom":
            pt[d] = sj.evaluate(conv.bundles[d[1]], hh, conv.side, TERMS)
        else:
            pt[d] = sj.dim_value(d, hh, TERMS)
    return pt


def region(c, side, space):
    clauses, _ = normal.normalize(c, TERMS)
    conv = sj.Converter(space, side)
    return conv.region(clauses), conv


class EvaluateSemantics(unittest.TestCase):
    """쪽별 ⊥ 의미(§10.0.6)의 대표 사례."""

    def hh(self, *others, me=None):
        def m(rel, **kv):
            vals = dict(FILL)
            vals.update({"T:" + k: v for k, v in kv.items()})
            return sj.Member(rel, tuple(sorted(vals.items())))
        return sj.Household((m(None, **(me or {})),) + tuple(m(r, **kv) for r, kv in others))

    def test_guide_bottom_without_default_fails_comparisons(self):
        h = self.hh(me={"INC": BOTTOM})
        self.assertFalse(sj.evaluate(Pred("T:INC", "self", "<", 100), h, "guide", TERMS))
        self.assertFalse(sj.evaluate(Pred("T:INC", "self", ">=", 0), h, "guide", TERMS))
        self.assertTrue(sj.evaluate(Pred("T:INC", "self", "is_null"), h, "guide", TERMS))

    def test_guide_default_applies(self):
        h = self.hh(me={"WRK": BOTTOM})
        self.assertTrue(sj.evaluate(Pred("T:WRK", "self", "<", 10), h, "guide", TERMS))
        self.assertFalse(sj.evaluate(Pred("T:WRK", "self", "<", 10), h, "code", TERMS))

    def test_all_semantics_differ_by_side(self):
        h = self.hh(("child", {"INC": BOTTOM}), ("child", {"INC": 0}))
        p = Pred("T:INC", "all:rel:child", "<", 10)
        self.assertFalse(sj.evaluate(p, h, "guide", TERMS))   # 지침: ⊥ 가구원은 비교어 불만족
        self.assertTrue(sj.evaluate(p, h, "code", TERMS))     # 코드: NOT EXISTS(… ¬φ)는 ⊥을 거르지 못함
        w = Pred("T:WRK", "all:rel:child", "<", 10)
        h2 = self.hh(("child", {"WRK": BOTTOM}))
        self.assertTrue(sj.evaluate(w, h2, "guide", TERMS))   # 기본값 0으로 평가

    def test_any_ignores_bottom_on_code_side(self):
        h = self.hh(("spouse", {"WRK": BOTTOM}))
        p = Pred("T:WRK", "any:rel:spouse", "<=", 0)
        self.assertTrue(sj.evaluate(p, h, "guide", TERMS))
        self.assertFalse(sj.evaluate(p, h, "code", TERMS))

    def test_empty_relation(self):
        h = self.hh()
        self.assertFalse(sj.evaluate(Pred("T:AGE", "any:rel:child", ">=", 0), h, "guide", TERMS))
        self.assertTrue(sj.evaluate(Pred("T:AGE", "all:rel:child", ">=", 99), h, "code", TERMS))
        self.assertTrue(sj.evaluate(Pred("T:AGE", "any", ">=", 30), h, "code", TERMS))   # any는 본인 포함

    def test_count_where(self):
        h = self.hh(("child", {"AGE": 10}), ("child", {"AGE": 70}), ("spouse", {"AGE": 70}))
        self.assertTrue(sj.evaluate(Count("=", 2, "rel:child"), h, "code", TERMS))
        self.assertTrue(sj.evaluate(Count("=", 2, None, Pred("T:AGE", "self", ">=", 65)), h, "code", TERMS))
        self.assertTrue(sj.evaluate(Count(">=", 4), h, "guide", TERMS))


class RegionMatchesEvaluation(unittest.TestCase):
    """무작위 조건식: 정규화 → 영역의 소속 == 구체 가구 평가(양쪽, 작은 가구 전수)."""

    def check(self, c, side):
        space = bx.Space(TERMS)
        reg, conv = region(c, side, space)
        for hh in households(terms_in(c) or {"T:AGE"}, max_others=2):
            got = space.contains(reg, point(hh, reg, conv, space))
            want = sj.evaluate(c, hh, side, TERMS)
            if got != want:
                self.fail(f"{side} {c} hh={hh.to_json()} 영역={got} 평가={want}")

    def test_single_leaves_exhaustive(self):
        rnd = random.Random(4)
        seen = set()
        for _ in range(400):
            leaf = rand_leaf(rnd)
            if leaf in seen:
                continue
            seen.add(leaf)
            for side in ("guide", "code"):
                with self.subTest(leaf=leaf, side=side):
                    self.check(leaf, side)
                    self.check(Not(leaf), side)

    def test_random_conditions(self):
        rnd = random.Random(11)
        n = 0
        while n < 60:
            c = rand_cond(rnd)
            if len(terms_in(c)) > 2:
                continue
            n += 1
            for side in ("guide", "code"):
                with self.subTest(c=c, side=side):
                    self.check(c, side)

    def test_unsupported_quantifier_becomes_bundle_atom(self):
        space = bx.Space(TERMS)
        p = Pred("T:AGE", "any:rel:child", "between", (60, 70))
        reg, conv = region(p, "code", space)
        self.assertEqual(len(conv.bundles), 1)
        a = sj.bundle_atom(p, "code", TERMS)
        self.assertIn(a.id, conv.bundles)
        self.assertEqual(a.id, sj.bundle_atom(Pred("T:AGE", "any:rel:child", "between", (60, 70)), "code", TERMS).id)
        self.assertEqual(a.id, sj.bundle_atom(p, "guide", TERMS).id)    # ⊥ 없는 용어: 두 쪽 의미가 같다
        q = Pred("T:INC", "any:rel:child", "between", (60, 70))
        self.assertNotEqual(sj.bundle_atom(q, "code", TERMS).id, sj.bundle_atom(q, "guide", TERMS).id)  # ⊥ 허용: 다르다

    def test_negated_quantifier_flips(self):
        c = Not(Pred("T:AGE", "any:rel:child", ">=", 65))
        clauses, _ = normal.normalize(c, TERMS)
        self.assertEqual(clauses, [frozenset({Pred("T:AGE", "all:rel:child", "<=", 64)})])
        c2 = Not(Pred("T:INC", "any", ">=", 65))                  # 값 없음 허용: 뒤집지 않음
        clauses2, _ = normal.normalize(c2, TERMS)
        self.assertIsInstance(next(iter(clauses2[0])), Not)

    def test_between_under_any_not_split(self):
        clauses, _ = normal.normalize(Pred("T:AGE", "any", "between", (60, 70)), TERMS)
        self.assertEqual(clauses, [frozenset({Pred("T:AGE", "any", "between", (60, 70))})])
        clauses, _ = normal.normalize(Pred("T:AGE", "all", "between", (60, 70)), TERMS)
        self.assertEqual(len(clauses[0]), 2)


class Realize(unittest.TestCase):

    def test_design_example_infeasible(self):
        """지침 '본인 65세 이상' − 코드 '본인 65세 이상 ∧ 가구원 중 65세 이상'은 실현 불가(본인이 가구원)."""
        space = bx.Space(TERMS)
        g, _ = region(Pred("T:AGE", "self", ">=", 65), "guide", space)
        c, _ = region(And((Pred("T:AGE", "self", ">=", 65), Pred("T:AGE", "any", ">=", 65))), "code", space)
        diff = space.minus(g, c)
        self.assertTrue(diff)                       # 상자로는 비어 있지 않다
        for b in diff:
            self.assertEqual(sj.realize(b, space).status, sj.INFEASIBLE)
        self.assertFalse(space.minus(c, g))

    def test_found_household_is_in_box(self):
        space = bx.Space(TERMS)
        reg, _ = region(And((Pred("T:INC", "all:rel:child", "<", 100), Count(">=", 2, "rel:child"),
                             Pred("T:AGE", "any:rel:spouse", ">=", 65))), "code", space)
        found = [sj.realize(b, space) for b in reg]
        self.assertTrue(found)
        for b, r in zip(reg, found):
            self.assertEqual(r.status, "found")
            self.assertTrue(space.contains([b], sj.household_point(r.household, [d for d, _ in b.dims], TERMS)))
        smallest = min((r.household for r in found), key=lambda h: len(h.members))
        self.assertEqual(len(smallest.members), 4)       # 본인 + 자녀 2 + 배우자 1(가장 작은 가구)

    def test_single_relation_limit(self):
        space = bx.Space(TERMS)
        reg, _ = region(Count(">=", 2, "rel:spouse"), "code", space)
        self.assertEqual(sj.realize(reg[0], space).status, "found")
        self.assertEqual(sj.realize(reg[0], space, single_rels=("rel:spouse",)).status, sj.INFEASIBLE)

    def test_node_limit(self):
        space = bx.Space(TERMS)
        reg, _ = region(Count(">=", 2, "rel:child"), "code", space)
        r = sj.realize(reg[0], space, limits=sj.RealizeLimits(max_nodes=1))
        self.assertEqual(r.status, sj.LIMIT)

    def test_sound_and_complete_against_brute_force(self):
        """무작위 영역의 상자마다: 실현 확인이 찾으면 상자 안이고, 전수 탐색이 찾으면 실현 확인도 찾는다."""
        rnd = random.Random(23)
        checked = n = 0
        while n < 40:
            c = rand_cond(rnd)
            used = terms_in(c)
            if len(used) > 2:
                continue
            n += 1
            for side in ("guide", "code"):
                space = bx.Space(TERMS)
                reg, conv = region(c, side, space)
                hhs = list(households(used or {"T:AGE"}, max_others=2))
                for b in reg[:6]:
                    dims = [d for d, _ in b.dims]
                    if any(d[0] == "atom" for d in dims):
                        continue
                    brute = next((h for h in hhs if space.contains([b], sj.household_point(h, dims, TERMS))), None)
                    r = sj.realize(b, space, extra=sj.constant_candidates(c))
                    with self.subTest(c=c, side=side, box=b.dims):
                        if r.status == "found":
                            self.assertTrue(space.contains([b], sj.household_point(r.household, dims, TERMS)))
                        if brute is not None:
                            self.assertEqual(r.status, "found")
                        checked += 1
        self.assertGreater(checked, 40)


if __name__ == "__main__":
    unittest.main()
