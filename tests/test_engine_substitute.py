"""M1-e: 상태 치환(설계도 §9.7, §13.2 116~133의 치환 부분). 판정까지의 사례 통과는 M1-f·M1-h에서 코퍼스로 본다."""
import itertools
import random
import unittest

from rulekit.engine import box as bx
from rulekit.engine import normal
from rulekit.engine import subject as sj
from rulekit.engine import substitute as su
from rulekit.engine import verdict as vd
from rulekit.engine.ir import BOTTOM, TRUE, And, Atom, Not, Or, Origin, Pred, RowBinding, StatePath, TermDef, walk

X = 100
TERMS = {
    "T:AGE": TermDef("T:AGE", "int"),
    "T:INC": TermDef("T:INC", "money", nullable=True),
    "T:DIS": TermDef("T:DIS", "bool"),
    "T:STAT": TermDef("T:STAT", "code", codes=("01", "03", "09", "Y", "N"), nullable=True, category="business"),
    "T:BIZ": TermDef("T:BIZ", "code", codes=("K", "P2")),
    "T:KIND": TermDef("T:KIND", "code", codes=("1", "2")),
    "T:SEQ": TermDef("T:SEQ", "int"),            # 차수 − MAX(차수): 0이면 최종 차수
    "T:AUTH": TermDef("T:AUTH", "bool", category="permission"),
    "T:HH": TermDef("T:HH", "int", default_subject="household"),
}
CFG = su.SubstConfig(business_keys=("T:BIZ",))
PICK = Atom("choice", "대상 선택", Origin("ui:stop#ds.chk", RowBinding("self")))


def P(t, op, v=None, s="self"):
    return Pred(t, s, op, v)


AGE65, AGE70, AGE18, INCX = P("T:AGE", ">=", 65), P("T:AGE", ">=", 70), P("T:AGE", ">=", 18), P("T:INC", ">", X)


def W(pid, vals, cond=TRUE, **kw):
    return StatePath(pid, "STAT", "write", vals, cond=cond, **kw)


def R(op, value=None, **kw):
    return su.StateRead("P", "STAT", op, value, term="T:STAT", **kw)


def same(c1, c2):
    """두 식이 같은 영역인가(코드 쪽 의미)."""
    sp = bx.Space(TERMS)
    a = sj.Converter(sp, "code").region(normal.normalize(c1, TERMS)[0])
    b = sj.Converter(sp, "code").region(normal.normalize(c2, TERMS)[0])
    return sp.equal(a, b)


class Sigma(unittest.TestCase):

    def test_read_sets(self):
        V = ("01", "03", "09")
        self.assertEqual(su.read_sigma(R("=", "03"), V), {"03"})
        self.assertEqual(su.read_sigma(R("!=", "09"), V), {"01", "03"})        # ⊥은 들지 않음(128)
        self.assertEqual(su.read_sigma(R("not_in", ("01", "09")), V), {"03"})
        self.assertEqual(su.read_sigma(R("is_null"), V), {BOTTOM})
        self.assertEqual(su.read_sigma(R("not_null"), V), set(V))

    def test_universe_without_codes(self):
        terms = dict(TERMS, **{"T:S2": TermDef("T:S2", "code", nullable=True)})
        rd = su.StateRead("P", "S2", "!=", "X", term="T:S2")
        paths = [StatePath("a", "S2", "write", ("A",)), StatePath("b", "S2", "write", ("B",), source_state=("C",))]
        cfg = su.SubstConfig(observed={"S2": ["D", None]})
        self.assertEqual(su.universe(rd, paths, terms, cfg), ("A", "B", "C", "D", "X"))


class StateCases(unittest.TestCase):

    def test_116_shared_table_keys(self):
        paths = [W("I_K", ("03",), AGE65, keys={"T:BIZ": ["K"]}), W("I_P2", ("03",), AGE18, keys={"T:BIZ": ["P2"]})]
        a = su.substitute(R("=", "03", keys={"T:BIZ": ["K"]}), paths, TERMS, CFG)
        self.assertTrue(a.ok)
        self.assertTrue(same(a.cond, AGE65))
        b = su.substitute(R("=", "03", mode="exists", members=False, keys={"T:BIZ": None}), paths, TERMS, CFG)
        self.assertTrue(b.ok)
        self.assertTrue(same(b.cond, AGE18))                     # P2 쓰기 경로를 받는다(넓음의 원인)
        self.assertEqual(b.write_paths, ("I_K", "I_P2"))
        c = su.substitute(R("=", "03"), paths, TERMS, CFG)        # 키 조건 없는 한 행 읽기는 행 미결정
        self.assertFalse(c.ok)

    def test_117_transition_exit(self):
        paths = [W("W", ("Y",), AGE65), W("Z", ("09",), INCX, source_state=("Y",))]
        s = su.substitute(R("=", "Y"), paths, TERMS, CFG)
        self.assertTrue(s.ok)
        self.assertTrue(same(s.cond, And((AGE65, Not(INCX)))))
        self.assertIn(su.W_ORDER, s.warnings)
        self.assertIn(su.W_CLOSED, s.warnings)
        self.assertEqual(s.exit_kinds, ("transition",))

    def test_118_order_undetermined_exit(self):
        paths = [W("W", ("Y",), AGE65), W("Z", ("09",), INCX)]
        s = su.substitute(R("=", "Y"), paths, TERMS, CFG)
        self.assertEqual(s.exit_kinds, ("order",))
        taus = [a for a in walk(s.cond) if isinstance(a, Atom) and a.kind == "timing"]
        self.assertEqual(len(taus), 1)
        self.assertNotIn(su.W_ORDER, s.warnings)

    def test_119_manual_exit(self):
        paths = [W("W", ("Y",), AGE65), W("M", ("09",), And((PICK, P("T:AUTH", "=", True))))]
        s = su.substitute(R("=", "Y"), paths, TERMS, CFG)
        self.assertTrue(same(s.cond, AGE65))
        self.assertEqual(s.manual_paths, ("M",))
        self.assertIn(su.W_MANUAL, s.warnings)

    def test_128_bottom_not_in_negation(self):
        paths = [W("INS", (BOTTOM,), TRUE, inserts=True), W("I", ("03",), AGE65), W("M", ("09",), PICK)]
        s = su.substitute(R("!=", "09"), paths, TERMS, CFG)
        self.assertTrue(same(s.cond, AGE65))                     # 상태 없는 64세 이하가 들어오지 않음
        self.assertIn(su.W_MANUAL, s.warnings)
        roles = {(r.path, r.role) for r in s.roles}
        self.assertIn(("INS", "not_exit"), roles)

    def test_130_read_value_set_and_manual(self):
        paths = [W("W1", ("Y",), P("T:AGE", ">=", 55)), W("W2", ("N",), P("T:AGE", "<", 55)), W("M", ("09",), PICK)]
        s = su.substitute(R("not_in", ("N", "09")), paths, TERMS, CFG)
        self.assertTrue(s.ok)
        self.assertTrue(same(s.cond, P("T:AGE", ">=", 55)))      # 지침 60세와 비교하면 넓음(57세)
        self.assertEqual(s.manual_paths, ("M",))
        self.assertFalse([a for a in walk(s.cond) if isinstance(a, Atom) and a.kind == "choice"])

    def test_60_single_choice_path(self):
        vo = Origin("ui:dec#ds.stat", RowBinding("self"))
        paths = [StatePath("C", "STAT", "write", ("03", "09"), vo, "choice")]
        s = su.substitute(R("=", "03"), paths, TERMS, CFG)
        self.assertTrue(s.ok)
        self.assertEqual(s.manual_paths, ())                     # 자기 이탈로 세지 않음
        self.assertNotIn(su.W_MANUAL, s.warnings)
        self.assertEqual([a.kind for a in walk(s.cond) if isinstance(a, Atom)], ["choice"])

    def test_122_member_conjunction_is_bundle(self):
        paths = [W("B", ("Y",), And((AGE65, P("T:DIS", "=", True))), row_subject="member")]
        s = su.substitute(R("=", "Y", mode="exists"), paths, TERMS, CFG)
        atoms = [a for a in walk(s.cond) if isinstance(a, Atom)]
        self.assertEqual(len(atoms), 1)
        self.assertEqual(atoms[0].kind, "unknown")
        self.assertFalse([x for x in walk(s.cond) if isinstance(x, Pred) and x.subject.startswith("any")])

    def test_member_single_leaf_rebinds(self):
        paths = [W("B", ("Y",), AGE65, row_subject="member")]
        own = su.substitute(R("=", "Y"), paths, TERMS, CFG)
        self.assertEqual(own.cond, AGE65)                         # 본인 행: t(본인) ≥ 65, max가 아님
        ex = su.substitute(R("=", "Y", mode="exists", rel="rel:child"), paths, TERMS, CFG)
        self.assertEqual(ex.cond, P("T:AGE", ">=", 65, "any:rel:child"))
        nx = su.substitute(R("=", "Y", mode="not_exists"), paths, TERMS, CFG)
        self.assertEqual(nx.cond, Not(P("T:AGE", ">=", 65, "any")))

    def test_129_chi_before_quantifying(self):
        paths = [W("W", ("Y",), AGE65, row_subject="member"),
                 W("Z", ("N",), INCX, source_state=("Y",), row_subject="member")]
        s = su.substitute(R("=", "Y", mode="exists"), paths, TERMS, CFG)
        atoms = [a for a in walk(s.cond) if isinstance(a, Atom)]
        self.assertEqual([a.kind for a in atoms], ["unknown"])    # 한 가구원에 대한 묶음(판단 불가의 원인)
        self.assertIn(su.W_ORDER, s.warnings)

    def test_132_history_current_row(self):
        cur = P("T:SEQ", "=", 0)
        paths = [W("I", ("03",), AGE70, current="new_latest", inserts=True),
                 W("B", ("03",), AGE65, current="filter", current_filter=P("T:SEQ", "<", 0))]
        s = su.substitute(R("=", "03", current=cur), paths, TERMS, CFG)
        self.assertTrue(same(s.cond, AGE70))
        self.assertIn(("B", "dropped_current"), {(r.path, r.role) for r in s.roles})
        paths[1] = W("B", ("03",), AGE65, current="unknown")
        s = su.substitute(R("=", "03", current=cur), paths, TERMS, CFG)
        self.assertEqual([a.kind for a in walk(s.cond) if isinstance(a, Atom)], ["row"])

    def test_new_latest_insert_out_value_is_exit_only_for_current_reads(self):
        paths = [W("I", ("03",), AGE65, current="new_latest", inserts=True),
                 W("I2", ("09",), INCX, current="new_latest", inserts=True)]
        cur = su.substitute(R("=", "03", current=P("T:SEQ", "=", 0)), paths, TERMS, CFG)
        self.assertEqual(cur.exit_kinds, ("order",))
        allrows = su.substitute(R("=", "03"), paths, TERMS, CFG)
        self.assertEqual(allrows.exit_kinds, ())

    def test_124_unknown_key_value(self):
        ko = {"T:KIND": Origin("req:kindCd")}
        paths = [W("I_K", ("03",), AGE65, keys={"T:BIZ": ["K"], "T:KIND": None}, key_origins=ko,
                   current="new_latest", inserts=True),
                 W("I_P2", ("03",), AGE18, keys={"T:BIZ": ["P2"], "T:KIND": ["1"]})]
        s = su.substitute(R("=", "03", keys={"T:BIZ": ["K"], "T:KIND": ["1"]}, current=P("T:SEQ", "=", 0)),
                          paths, TERMS, CFG)
        kinds = [a.kind for a in walk(s.cond) if isinstance(a, Atom)]
        self.assertEqual(kinds, ["row"])                         # 급여 종류는 사업 키가 아님: 행 원자
        paths[0] = W("I_K", ("03",), AGE65, keys={"T:BIZ": None}, key_origins={"T:BIZ": Origin("req:bizCd")})
        s = su.substitute(R("=", "03", keys={"T:BIZ": ["K"]}), paths, TERMS, CFG)
        self.assertEqual([a.kind for a in walk(s.cond) if isinstance(a, Atom)], ["context"])

    def test_unresolved_and_no_writer(self):
        s = su.substitute(R("=", "03"), [W("A", None, AGE65)], TERMS, CFG)
        self.assertEqual((s.status, s.reasons[0]), ("unresolved", su.R_UNRESOLVED))
        s = su.substitute(R("=", "03"), [W("A", ("03",), AGE65, resolved=False)], TERMS, CFG)
        self.assertEqual(s.reasons[0], su.R_UNRESOLVED)
        s = su.substitute(R("=", "03"), [W("A", ("09",), AGE65)], TERMS, CFG)
        self.assertEqual(s.reasons, [su.R_NO_WRITER])
        s = su.substitute(R("=", "03"), [W("A", ("03",), AGE65, row_subject="household")], TERMS, CFG)
        self.assertFalse(s.ok)                                   # 쓰는 행의 사람과 읽는 행의 주체 관계 미정

    def test_source_state_outside_sigma_is_not_exit(self):
        paths = [W("I", ("03",), AGE65), W("Z", ("09",), INCX, source_state=("01",))]
        s = su.substitute(R("=", "03"), paths, TERMS, CFG)
        self.assertTrue(same(s.cond, AGE65))
        self.assertEqual(s.exit_kinds, ())

    def test_write_from_prior_state_keeps_nested_read(self):
        paths = [W("I", ("03",), AGE65, source_state=("01",))]
        s = su.substitute(R("=", "03"), paths, TERMS, CFG)
        self.assertEqual(s.nested_reads, (("I", ("01",)),))
        self.assertIn(P("T:STAT", "in", ("01",)), list(walk(s.cond)))

    def test_delete_and_end_current(self):
        paths = [W("I", ("03",), AGE65), StatePath("D", "STAT", "delete", cond=INCX, source_state=("03",)),
                 StatePath("E", "STAT", "end_current", cond=P("T:AGE", ">=", 90))]
        s = su.substitute(R("=", "03"), paths, TERMS, CFG)
        self.assertEqual(s.exit_kinds, ("transition",))         # 현재 행을 읽지 않으면 E는 이탈이 아님
        s = su.substitute(R("=", "03", current=P("T:SEQ", "=", 0)), paths, TERMS, CFG)
        self.assertEqual(s.exit_kinds, ("order", "transition"))

    def test_volatile_terms_warning(self):
        cfg = su.SubstConfig(volatile_terms=("T:INC",))
        s = su.substitute(R("=", "Y"), [W("W", ("Y",), INCX)], TERMS, cfg)
        self.assertIn(su.W_TIME, s.warnings)

    def test_transition_exit_partial_source(self):
        """Σ = {03, 04}, 전이 Z는 03에서만 09로: 04를 쓴 행은 Z로 빠지지 않는다(M1-g2 차등 시험이 찾음)."""
        paths = [W("A", ("03",), AGE65), W("B", ("04",), AGE18), W("Z", ("09",), INCX, source_state=("03",))]
        s = su.substitute(R("in", ("03", "04")), paths, TERMS, CFG)
        self.assertEqual(s.nested_reads, (("Z", ("03",)),))      # 이탈 조건에 실행 직전 상태가 붙는다
        d = su.substitute_deep(R("in", ("03", "04")), paths, TERMS, CFG)
        self.assertTrue(d.ok)
        # 18세 이상이면 04를 쓰는 B가 있으므로, 소득 > X여도 B가 쓴 뒤에는 빠지지 않을 수 있다(순서 미정)
        self.assertFalse(same(d.cond, And((AGE18, Not(INCX)))))
        whole = su.substitute_deep(R("=", "03"), paths[:1] + paths[2:], TERMS, CFG)
        self.assertTrue(same(whole.cond, And((AGE65, Not(INCX)))))   # Σ ⊆ 원래 상태면 그대로

    def test_deep_competing_transitions(self):
        """같은 상태에서 갈리는 두 전이는 어느 쪽이 먼저인지 정해지지 않는다."""
        paths = [W("I", ("01",), AGE65), W("T", ("04",), P("T:DIS", "=", True), source_state=("01",)),
                 StatePath("D", "STAT", "delete", cond=INCX, source_state=("01",))]
        d = su.substitute_deep(R("=", "04"), paths, TERMS, CFG)
        self.assertTrue(d.ok)
        kinds = {a.kind for a in walk(d.cond) if isinstance(a, Atom)}
        self.assertEqual(kinds, {"timing"})

    def test_deep_inner_manual_is_order(self):
        """안쪽 읽기(전이 직전 상태)에서는 사람이 바꾸는 경로를 빼지 않는다."""
        paths = [W("I", ("03",), AGE65), W("M", ("01",), PICK, via="choice"),
                 W("T", ("04",), P("T:DIS", "=", True), source_state=("03",))]
        d = su.substitute_deep(R("=", "04"), paths, TERMS, CFG)
        self.assertTrue(d.ok)
        self.assertIn("timing", {a.kind for a in walk(d.cond) if isinstance(a, Atom)})

    def test_deep_prestate_without_writer_is_opaque(self):
        paths = [W("I", ("03",), AGE65, source_state=("01",))]
        d = su.substitute_deep(R("=", "03"), paths, TERMS, CFG)
        self.assertTrue(d.ok)
        self.assertEqual({a.kind for a in walk(d.cond) if isinstance(a, Atom)}, {"unknown"})
        self.assertEqual(d.nested_reads, ())

    def test_deep_chain(self):
        """01 → 03 → 04 사슬: 04를 읽으면 세 경로의 조건이 모두 붙는다."""
        paths = [W("A", ("01",), AGE18, inserts=True), W("B", ("03",), AGE65, source_state=("01",)),
                 W("C", ("04",), P("T:DIS", "=", True), source_state=("03",))]
        d = su.substitute_deep(R("=", "04"), paths, TERMS, CFG)
        self.assertTrue(d.ok)
        self.assertTrue(same(d.cond, And((AGE18, AGE65, P("T:DIS", "=", True)))))
        short = su.substitute_deep(R("=", "04"), paths, TERMS, CFG, depth=1)   # 깊이를 넘은 직전 상태는 opaque
        self.assertEqual({a.kind for a in walk(short.cond) if isinstance(a, Atom)}, {"unknown"})

    def test_competing_inserts(self):
        """Σ 밖의 값을 넣는 INSERT는 뒤의 쓰기에 대해 이탈이 아니지만, Σ 안의 값을 넣는 INSERT와는 먼저 행을 만드는
        쪽이 정해지지 않는다."""
        paths = [W("A", ("03",), AGE65, inserts=True), W("B", ("01",), AGE18, inserts=True)]
        s = su.substitute(R("=", "03"), paths, TERMS, CFG)
        self.assertTrue(s.ok)
        self.assertEqual({a.kind for a in walk(s.cond) if isinstance(a, Atom)}, {"timing"})
        paths = [W("A", ("03",), AGE65, inserts=True), W("U", ("01",), AGE18)]       # UPDATE 쪽은 순서 미정 이탈
        self.assertEqual(su.substitute(R("=", "03"), paths, TERMS, CFG).exit_kinds, ("order",))
        paths = [W("A", ("01",), AGE18, inserts=True), W("U", ("03",), AGE65)]       # 첫 값 01 뒤에 03을 씀
        self.assertTrue(same(su.substitute(R("=", "03"), paths, TERMS, CFG).cond, AGE65))

    def test_exit_then_rewrite(self):
        """04를 쓰고 Z가 04→03, 다시 선택 경로가 03→01: 01은 Z 뒤에 써지므로 Z로 빠지지 않는다(차등 시험 1341)."""
        HH2 = P("T:HH", ">=", 2, "household")
        paths = [W("A", ("04",), TRUE), W("Z", ("03",), HH2, source_state=("04",)),
                 W("B", ("01", "03"), AGE65, via="choice", value_origin=Origin("ui:b"), source_state=("03",))]
        d = su.substitute_deep(R("not_in", ("03", "09")), paths, TERMS, CFG)
        self.assertTrue(d.ok)
        j = vd.Judge(TERMS, vd.JudgeConfig())
        hh = sj.Household((sj.Member(None, (("T:AGE", 65),)),), (("T:HH", 2),))
        self.assertTrue(j.eval(vd.Bound.of("code", d.cond), "hi", hh))     # 01을 고르면 Σ 안

    def test_plain_writers_with_different_exits_race(self):
        """01을 쓰는 W1(이탈 없음)과 04를 쓰는 W2(04→03 이탈)는 어느 쪽이 마지막인지 정해지지 않는다."""
        paths = [W("W1", ("01",), AGE18), W("W2", ("04",), AGE65), W("Z", ("03",), INCX, source_state=("04",))]
        d = su.substitute(R("in", ("01", "04")), paths, TERMS, CFG)
        self.assertTrue(d.ok)
        self.assertIn("timing", {a.kind for a in walk(d.cond) if isinstance(a, Atom)})
        one = su.substitute(R("in", ("01", "04")), paths[1:], TERMS, CFG)     # 쓰기 경로 하나면 순서 원자 없음
        self.assertTrue(same(one.cond, And((AGE65, Not(INCX)))))

    def test_deterministic(self):
        paths = [W("W", ("Y",), AGE65, row_subject="member"),
                 W("Z", ("N",), INCX, source_state=("Y",), row_subject="member")]
        a = su.substitute(R("=", "Y", mode="exists"), paths, TERMS, CFG)
        b = su.substitute(R("=", "Y", mode="exists"), list(reversed(paths)), TERMS, CFG)
        self.assertEqual(a.cond, b.cond)


VALS = {"T:AGE": [10, 67, 70], "T:INC": [BOTTOM, X + 1], "T:DIS": [False, True]}
FILL = {"T:AGE": 30, "T:INC": 0, "T:DIS": False}


def households(used):
    used = sorted(used)
    combos = [dict(zip(used, vs)) for vs in itertools.product(*(VALS[t] for t in used))]

    def m(rel, c):
        v = dict(FILL)
        v.update(c)
        return sj.Member(rel, tuple(sorted(v.items())))
    others = [m(r, c) for r in ("child", "other") for c in combos]
    for c in combos:
        for n in range(3):
            for rest in itertools.combinations_with_replacement(range(len(others)), n):
                for hv in (0, 2):
                    yield sj.Household((m(None, c),) + tuple(others[i] for i in rest), (("T:HH", hv),))


def rotated(hh, i):
    ms = list(hh.members)
    me = ms[i]
    return sj.Household((sj.Member(None, me.values),) + tuple(ms[:i] + ms[i + 1:]), hh.house, hh.atoms)


class ExistsMember(unittest.TestCase):
    """∃m∈R χ(m)의 결과가 '가구원 m마다 χ를 평가한 OR'과 같은가(묶음 원자가 없는 경우, 작은 가구 전수)."""

    def leaf(self, rnd):
        if rnd.random() < 0.25:
            return P("T:HH", ">=", 2, "household")          # m에 매이지 않는 ψ
        return rnd.choice([AGE65, P("T:AGE", "<", 65), AGE70, INCX, P("T:INC", "is_null"), P("T:DIS", "=", True)])

    def test_random_chi(self):
        rnd = random.Random(7)
        tested = 0
        while tested < 120:
            lits = [self.leaf(rnd) for _ in range(rnd.choice([1, 2, 3]))]
            lits = [Not(x) if rnd.random() < 0.3 else x for x in lits]
            chi = And(tuple(lits)) if rnd.random() < 0.5 else Or(tuple(lits))
            rel = rnd.choice([None, "rel:child"])
            read = R("=", "Y", mode="exists", rel=rel)
            q = su.exists_member(chi, rel, read, "k", TERMS)
            if any(isinstance(a, Atom) for a in walk(q)):
                continue
            tested += 1
            for hh in households({"T:AGE", "T:INC", "T:DIS"}):
                idx = [i for i, mm in enumerate(hh.members) if rel is None or (i > 0 and mm.rel == rel.split(":")[1])]
                want = any(sj.evaluate(chi, rotated(hh, i), "code", TERMS) for i in idx)
                got = sj.evaluate(q, hh, "code", TERMS)
                if want != got:
                    self.fail(f"χ={chi} rel={rel} q={q} hh={hh.to_json()} want={want}")
        self.assertGreater(tested, 100)


if __name__ == "__main__":
    unittest.main()
