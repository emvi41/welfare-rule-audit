"""M1-f: 결정 함수와 판정(설계도 §10.0~10.2). 시험 사례(§13.2)의 판정 사례를 규칙으로 만들어 판정표·값 효과를 본다."""
import unittest

from rulekit.engine import decision as dc
from rulekit.engine import verdict as vd
from rulekit.engine.ir import Rule, TermDef

TERMS = {
    "T:AGE": TermDef("T:AGE", "int"),
    "T:INC": TermDef("T:INC", "money", nullable=True),
    "T:INC0": TermDef("T:INC0", "money", nullable=True, null_default=0, has_null_default=True),
    "T:FAC": TermDef("T:FAC", "code", codes=("Y", "N")),
    "T:BAS": TermDef("T:BAS", "code", codes=("Y", "N")),
    "T:NEAR": TermDef("T:NEAR", "code", codes=("Y", "N")),
    "T:DIS": TermDef("T:DIS", "code", codes=("N", "M", "S")),
    "T:GRD": TermDef("T:GRD", "int", nullable=True),
    "T:PAY": TermDef("T:PAY", "code", codes=("Y", "N")),
    "T:AMT": TermDef("T:AMT", "money"),
}
PAY = [{"type": "decide", "term": "T:PAY", "value": "Y"}]
CTX = {"program": "T:PRG", "stage": "DECIDE"}


def P(term, op, value=None, subject="self"):
    d = {"term": term, "subject": subject, "op": op}
    if value is not None:
        d["value"] = value
    return d


def AND(*xs):
    return {"and": list(xs)}


def OR(*xs):
    return {"or": list(xs)}


def NOT(x):
    return {"not": x}


def OPQ(kind, text, site):
    return {"opaque": True, "kind": kind, "text": text, "site": site}


def rule(rid, side, role, when=True, *, then=PAY, kind="ELIGIBILITY", **extra):
    d = {"id": rid, "side": side, "kind": kind, "role": role, "when": when, "then": then, "context": dict(CTX)}
    d.update(extra)
    return Rule.from_dict(d)


def G(rid, role, when=True, **kw):
    return rule(rid, "guide", role, when, **kw)


def C(rid, when, entry="E1", role="GRANT", **kw):
    return rule(rid, "code", role, when, entry=entry, **kw)


def judge_bool(guide, code, *, cfg=None, menu=None, terms=TERMS, jcfg=None):
    j = vd.Judge(terms, jcfg)
    gg = dc.group_rules(guide)
    assert len(gg.bool_fns) <= 1, gg.bool_fns.keys()
    grules = next(iter(gg.bool_fns.values()), [])
    g = dc.build_guide_bool(grules, gg.exceptions, j, cfg)
    cg = dc.group_rules(code)
    crules = next(iter(cg.bool_fns.values()), [])
    c = dc.build_code_bool(crules, pop_terms=dc.population_terms(guide, terms), menu=menu, judge=j,
                           exceptions=cg.exceptions)
    return vd.judge_bool(j, g, c)


AGE65 = P("T:AGE", ">=", 65)
INC100 = P("T:INC", "<=", 100)


class BooleanTable(unittest.TestCase):
    def test_match_and_joint_warning(self):                       # 35
        v = judge_bool([G("g", "GRANT", AGE65), G("r", "REQUIRE", INC100)], [C("c", AND(AGE65, INC100))])
        self.assertEqual(v.kind, vd.V_MATCH)
        self.assertIn(vd.W_JOINT, v.warnings)
        self.assertFalse(v.counted_as_match)

    def test_exact_match_counts(self):
        v = judge_bool([G("g", "GRANT", AGE65), G("r", "REQUIRE", AGE65)], [C("c", AGE65)])
        self.assertEqual(v.kind, vd.V_MATCH)
        self.assertTrue(v.counted_as_match)

    def test_wide_and_counterexample(self):                        # 6·81 유형
        v = judge_bool([G("g", "GRANT", AGE65), G("r", "REQUIRE", AND(AGE65, INC100))], [C("c", AGE65)])
        self.assertEqual(v.kind, vd.V_WIDE)
        hh = v.counterexamples[0]["household"]["members"][0]["values"]
        self.assertGreaterEqual(hh["T:AGE"], 65)

    def test_narrow(self):                                         # 5
        v = judge_bool([G("g", "GRANT", AGE65), G("r", "REQUIRE", AGE65)], [C("c", P("T:AGE", ">=", 70))])
        self.assertEqual(v.kind, vd.V_NARROW)
        self.assertEqual(v.counterexamples[0]["household"]["members"][0]["values"]["T:AGE"], 65)

    def test_overlap(self):
        v = judge_bool([G("g", "GRANT", AGE65), G("r", "REQUIRE", AGE65)],
                       [C("c", P("T:AGE", "between", [60, 69]))])
        self.assertEqual(v.kind, vd.V_OVERLAP)

    def test_require_only_upper_ok(self):                          # 31
        v = judge_bool([G("r", "REQUIRE", INC100)], [C("c", AND(AGE65, INC100))])
        self.assertEqual(v.kind, vd.V_UPPER_OK)

    def test_independent_grant(self):                              # 36
        dis = P("T:DIS", "in", ["M", "S"])
        v = judge_bool([G("g", "GRANT", AGE65), G("r", "REQUIRE", INC100), G("i", "GRANT", dis, independent=True)],
                       [C("c", OR(AND(AGE65, INC100), dis))])
        self.assertEqual(v.kind, vd.V_MATCH)
        self.assertIn(dc.N_INDEPENDENT, v.notes)

    def test_input_dependent_flag_is_unknown(self):                # 37
        flag = OPQ("unknown", "flag == 'Y'", "A.java:10")
        code = OR(AND(flag, P("T:AGE", ">=", 70)), AND(NOT(flag), P("T:AGE", "between", [65, 69])))
        v = judge_bool([G("g", "GRANT", AGE65), G("r", "REQUIRE", AGE65)], [C("c", code)])
        self.assertEqual(v.kind, vd.V_UNKNOWN)
        self.assertIn(vd.S_OPAQUE, v.subtypes)

    def test_grant_only_lower_ok(self):                            # 38
        v = judge_bool([G("g", "GRANT", P("T:BAS", "=", "Y"))], [C("c", OR(P("T:BAS", "=", "Y"), P("T:NEAR", "=", "Y")))])
        self.assertEqual(v.kind, vd.V_LOWER_OK)

    def test_closed_group_closes_upper(self):                      # 39
        cfg = dc.GuideConfig(confirmed_groups=frozenset({"B-1"}))
        v = judge_bool([G("g", "GRANT", P("T:BAS", "=", "Y"), closed_group="B-1")],
                       [C("c", OR(P("T:BAS", "=", "Y"), P("T:NEAR", "=", "Y")))], cfg=cfg)
        self.assertEqual(v.kind, vd.V_WIDE)

    def test_extends_widens_closed_group(self):                    # 68
        cfg = dc.GuideConfig(confirmed_groups=frozenset({"B-1"}), confirmed_extends=frozenset({"e"}))
        guide = [G("g1", "GRANT", P("T:BAS", "=", "Y"), closed_group="B-1"),
                 G("g2", "GRANT", P("T:NEAR", "=", "Y"), closed_group="B-1"),
                 G("e", "GRANT", P("T:FAC", "=", "Y"), extends="B-1")]
        code = OR(P("T:BAS", "=", "Y"), P("T:NEAR", "=", "Y"), P("T:FAC", "=", "Y"))
        v = judge_bool(guide, [C("c", code)], cfg=cfg)
        self.assertEqual(v.kind, vd.V_MATCH)
        self.assertFalse(v.excluded)

    def test_exception_denies(self):                               # 42
        v = judge_bool([G("g", "GRANT", AGE65), G("x", "EXCEPTION", P("T:FAC", "=", "Y"), exception_of=["g"])],
                       [C("c", AGE65)])
        self.assertEqual(v.kind, vd.V_WIDE)
        self.assertEqual(v.counterexamples[0]["household"]["members"][0]["values"]["T:FAC"], "Y")

    def test_exception_of_exception(self):                         # 28
        guide = [G("g", "GRANT", AGE65), G("x", "EXCEPTION", P("T:FAC", "=", "Y"), exception_of=["g"]),
                 G("xx", "EXCEPTION", P("T:DIS", "=", "S"), exception_of=["x"])]
        code = AND(AGE65, OR(P("T:FAC", "=", "N"), P("T:DIS", "=", "S")))
        v = judge_bool(guide, [C("c", code)])
        self.assertEqual(v.kind, vd.V_LOWER_OK)

    def test_no_code_effect(self):                                 # 53
        v = judge_bool([G("r", "REQUIRE", INC100)], [])
        self.assertEqual(v.kind, vd.V_NO_EFFECT)

    def test_exclude_open_upper(self):                             # 54·55
        guide = [G("g", "GRANT", P("T:BAS", "=", "Y")), G("x", "EXCLUDE", P("T:FAC", "=", "Y"))]
        ok = AND(OR(P("T:BAS", "=", "Y"), P("T:NEAR", "=", "Y")), P("T:FAC", "=", "N"))
        self.assertEqual(judge_bool(guide, [C("c", ok)]).kind, vd.V_LOWER_OK)
        bad = OR(P("T:BAS", "=", "Y"), P("T:NEAR", "=", "Y"))
        self.assertEqual(judge_bool(guide, [C("c", bad)]).kind, vd.V_WIDE)

    def test_program_level_exclude_inherited(self):                # 29
        guide = [G("g", "GRANT", AGE65), G("r", "REQUIRE", AGE65),
                 G("x", "EXCLUDE", P("T:FAC", "=", "Y"), then=[{"type": "decide", "term": "T:OTHER", "value": "Y"}],
                   context={"program": "T:PRG", "stage": "DECIDE", "program_level": True})]
        gg = dc.group_rules(guide)
        key = [k for k in gg.bool_fns if k[0] == "T:PAY"][0]
        self.assertIn("x", [r.id for r in gg.bool_fns[key]])
        j = vd.Judge(TERMS)
        g = dc.build_guide_bool(gg.bool_fns[key], gg.exceptions, j)
        c = dc.build_code_bool([C("c", AGE65)], judge=j)
        self.assertEqual(vd.judge_bool(j, g, c).kind, vd.V_WIDE)

    def test_manual_choice(self):                                  # 80
        v = judge_bool([G("g", "GRANT", AGE65), G("r", "REQUIRE", AGE65)],
                       [C("c", OPQ("choice", "지급 선택", "ui:pay#cmb"))])
        self.assertEqual(v.kind, vd.V_MANUAL)
        self.assertIn(vd.S_MANUAL_DEP, v.subtypes)

    def test_not_compared_targets(self):                           # 14
        gg = dc.group_rules([G("m", "GRANT", AGE65, target={"value": "MANUAL"})])
        self.assertEqual(gg.not_compared, [("m", "MANUAL")])
        self.assertFalse(gg.bool_fns)

    def test_exception_cycle(self):
        guide = [G("g", "GRANT", AGE65), G("x", "EXCEPTION", P("T:FAC", "=", "Y"), exception_of=["g", "y"]),
                 G("y", "EXCEPTION", P("T:DIS", "=", "S"), exception_of=["x"])]
        v = judge_bool(guide, [C("c", AGE65)])
        self.assertEqual(v.kind, vd.V_UNKNOWN)
        self.assertIn(dc.R_CYCLE, v.reasons)


class Specials(unittest.TestCase):
    def guide(self, prio=False):
        dis, old = P("T:DIS", "in", ["M", "S"]), AGE65
        s1 = dict(population=dis, overrides=["g"], specificity="special")
        s2 = dict(population=old, overrides=["g"], specificity="special")
        if prio:
            s1["overrides"] = ["g", "s2"]
        return [G("g", "GRANT", INC100), G("s1", "GRANT", P("T:INC", "<=", 150), **s1),
                G("s2", "GRANT", P("T:INC", "<=", 130), **s2)]

    def test_conflict_region_excluded(self):                       # 40
        code = OR(AND(P("T:DIS", "in", ["M", "S"]), P("T:INC", "<=", 150)),
                  AND(P("T:DIS", "=", "N"), AGE65, P("T:INC", "<=", 130)),
                  AND(P("T:DIS", "=", "N"), P("T:AGE", "<", 65), INC100))
        v = judge_bool(self.guide(), [C("c", code)])
        self.assertIn(dc.C_SPECIAL, v.excluded)
        self.assertTrue(v.label.startswith("제외 영역 밖에서"))
        self.assertEqual(v.kind, vd.V_LOWER_OK)

    def test_explicit_priority(self):                              # 41
        code_narrow = OR(AND(P("T:DIS", "in", ["M", "S"]), P("T:AGE", "<", 65), P("T:INC", "<=", 150)),
                         AND(AGE65, P("T:INC", "<=", 130)),
                         AND(P("T:DIS", "=", "N"), P("T:AGE", "<", 65), INC100))
        v = judge_bool(self.guide(prio=True), [C("c", code_narrow)])
        self.assertNotIn(dc.C_SPECIAL, v.excluded)
        self.assertEqual(v.kind, vd.V_NARROW)          # 장애·노인 131~150을 빠뜨림

    def test_chain(self):                                          # 57
        def fam(role, tag):
            return [G(f"g{tag}", role, INC100),
                    G(f"s1{tag}", role, P("T:INC", "<=", 150), population=P("T:DIS", "in", ["M", "S"]),
                      overrides=[f"g{tag}"]),
                    G(f"s2{tag}", role, P("T:INC", "<=", 200), population=P("T:DIS", "=", "S"),
                      overrides=[f"s1{tag}"])]
        code = OR(AND(P("T:DIS", "=", "N"), INC100), AND(P("T:DIS", "=", "M"), P("T:INC", "<=", 150)),
                  AND(P("T:DIS", "=", "S"), P("T:INC", "<=", 200)))
        v = judge_bool(fam("GRANT", "a") + fam("REQUIRE", "b"), [C("c", code)])
        self.assertEqual(v.kind, vd.V_MATCH)
        self.assertFalse(v.excluded)

    def test_special_exception_selected_area(self):                # 69
        guide = [G("g", "GRANT", INC100), G("x", "EXCEPTION", P("T:FAC", "=", "Y"), exception_of=["g"]),
                 G("s", "GRANT", P("T:INC", "<=", 150), population=P("T:DIS", "=", "S"), overrides=["g"])]
        j = vd.Judge(TERMS)
        gg = dc.group_rules(guide)
        g = dc.build_guide_bool(next(iter(gg.bool_fns.values())), gg.exceptions, j)
        code = OR(AND(P("T:DIS", "=", "S"), P("T:INC", "<=", 150)), AND(P("T:DIS", "!=", "S"), INC100,
                                                                         P("T:FAC", "=", "N")))
        v = vd.judge_bool(j, g, dc.build_code_bool([C("c", code)], judge=j))
        self.assertNotIn(dc.C_GUIDE, v.excluded)
        self.assertEqual(v.kind, vd.V_LOWER_OK)

    def test_override_cycle(self):
        guide = [G("g", "GRANT", INC100), G("a", "GRANT", INC100, overrides=["b"]),
                 G("b", "GRANT", INC100, overrides=["a"])]
        v = judge_bool(guide, [C("c", INC100)])
        self.assertIn(dc.R_CYCLE, v.reasons)


class Entries(unittest.TestCase):
    CHILD = P("T:AGE", "<", 18)

    def test_entry_narrow(self):                                   # 58·59
        v = judge_bool([G("g", "GRANT", AGE65), G("r", "REQUIRE", AGE65)],
                       [C("c1", AGE65, "E1"), C("c2", P("T:AGE", ">=", 70), "E2")])
        self.assertEqual(v.kind, vd.V_ENTRY_NARROW)
        self.assertEqual(v.counterexamples[0]["entry"], "E2")

    def split_guide(self, with_pop=True):
        if with_pop:
            return [G("ga", "GRANT", self.CHILD, population=P("T:FAC", "=", "Y")),
                    G("gb", "GRANT", self.CHILD, population=P("T:FAC", "=", "N")),
                    G("r", "REQUIRE", self.CHILD)]
        return [G("g", "GRANT", self.CHILD), G("r", "REQUIRE", self.CHILD)]

    def test_split_by_population(self):                            # 45
        code = [C("a", AND(P("T:FAC", "=", "Y"), self.CHILD), "A"), C("b", AND(P("T:FAC", "=", "N"), self.CHILD), "B")]
        v = judge_bool(self.split_guide(), code)
        self.assertEqual(v.kind, vd.V_MATCH)
        self.assertIn("A: 경로 조건 근거", v.notes)

    def test_no_population_term(self):                             # 88
        code = [C("a", AND(P("T:FAC", "=", "Y"), self.CHILD), "A"), C("b", AND(P("T:FAC", "=", "N"), self.CHILD), "B")]
        v = judge_bool(self.split_guide(False), code)
        self.assertEqual(v.kind, vd.V_ENTRY_NARROW)

    def test_one_entry_without_basis(self):                        # 76
        code = [C("a", AND(P("T:FAC", "=", "Y"), P("T:AGE", "<", 12)), "A"), C("b", self.CHILD, "B")]
        v = judge_bool(self.split_guide(), code)
        self.assertEqual(v.kind, vd.V_ENTRY_NARROW)
        self.assertEqual([x["entry"] for x in v.counterexamples], ["A"])

    def test_absorbed_omission_shows_in_union(self):               # 77
        code = [C("a", AND(P("T:FAC", "=", "Y"), P("T:AGE", "<", 12)), "A"),
                C("b", AND(P("T:FAC", "=", "N"), self.CHILD), "B")]
        v = judge_bool(self.split_guide(), code)
        self.assertEqual(v.kind, vd.V_NARROW)

    def test_menu_basis_must_cover_code(self):
        code = [C("a", AND(P("T:FAC", "=", "Y"), self.CHILD), "A"), C("b", self.CHILD, "B")]
        menu = {"A": rule_cond(P("T:FAC", "=", "Y")), "B": rule_cond(P("T:FAC", "=", "N"))}
        v = judge_bool(self.split_guide(), code, menu=menu)
        self.assertTrue(any("메뉴 대상 밖" in n for n in v.notes))

    def test_context_entry_upper_only(self):                       # 94~96
        ctx = OPQ("context", "사업 = 잡 매개변수", "B.xml:1")
        guide = [G("g", "GRANT", AGE65), G("r", "REQUIRE", AGE65)]
        # 95: B도 지침 상한 안이면 일치
        v = judge_bool(guide, [C("a", AGE65, "A"), C("b", AND(ctx, AGE65), "B")])
        self.assertEqual(v.kind, vd.V_MATCH)
        # 96: A가 65~69세만, B가 70세 이상 → 합은 B를 넣어야 충족, A의 진입점 좁음
        v = judge_bool(guide, [C("a", P("T:AGE", "between", [65, 69]), "A"), C("b", AND(ctx, P("T:AGE", ">=", 70)), "B")])
        self.assertEqual(v.kind, vd.V_ENTRY_NARROW)
        # 94: B가 소득 조건 없이 지급 → 판단 불가(맥락 미상 경로 의존)
        guide2 = [G("g", "GRANT", AGE65), G("r", "REQUIRE", AND(AGE65, INC100))]
        v = judge_bool(guide2, [C("a", AND(AGE65, INC100), "A"), C("b", AND(ctx, AGE65), "B")])
        self.assertEqual(v.kind, vd.V_UNKNOWN)
        self.assertIn(vd.S_KIND["context"], v.subtypes)


def rule_cond(d):
    from rulekit.engine.ir import cond_from_json
    return cond_from_json(d)


class Subjects(unittest.TestCase):
    GUIDE = [G("g", "GRANT", AGE65), G("r", "REQUIRE", AGE65)]

    def test_any_member_is_wide(self):                             # 81
        v = judge_bool(self.GUIDE, [C("c", P("T:AGE", ">=", 65, "any"))])
        self.assertEqual(v.kind, vd.V_WIDE)
        self.assertEqual(len(v.counterexamples[0]["household"]["members"]), 2)

    def test_unrealizable_narrow_box(self):                        # 82
        v = judge_bool(self.GUIDE, [C("c", AND(AGE65, P("T:AGE", ">=", 65, "any")))])
        self.assertEqual(v.kind, vd.V_MATCH)

    def test_any_matches_any(self):                                # 83
        g = P("T:AGE", ">=", 65, "any")
        v = judge_bool([G("g", "GRANT", g), G("r", "REQUIRE", g)], [C("c", g)])
        self.assertEqual(v.kind, vd.V_MATCH)

    def test_four_member_counterexample(self):                     # 99
        code = AND(P("T:AGE", "between", [20, 64]), P("T:AGE", ">=", 30, "any:rel:sp"), P("T:AGE", "<=", 40, "any:rel:sp"),
                   P("T:AGE", ">=", 90, "any"), P("T:AGE", "<=", 5, "any"))
        v = judge_bool(self.GUIDE, [C("c", code)], jcfg=vd.JudgeConfig(single_rels=("rel:sp",)))
        self.assertEqual(v.kind, vd.V_OVERLAP)        # 코드 영역이 지침과 겹치지 않음: 넓음 반례 + 좁음 반례
        wide = [x for x in v.counterexamples if x["what"] == vd.V_WIDE][0]
        self.assertEqual(len(wide["household"]["members"]), 4)

    def test_bundled_quantifier_is_not_opaque(self):
        """상자로 못 나누는 양화 술어(아무 가구원 구간)는 opaque가 아니다: 구체 가구로 다시 평가한다."""
        sp = P("T:AGE", "between", [30, 40], "any")
        v = judge_bool([G("g", "GRANT", sp), G("r", "REQUIRE", sp)], [C("c", sp)])
        self.assertEqual(v.kind, vd.V_MATCH)
        self.assertNotIn(vd.S_OPAQUE, v.subtypes)
        v = judge_bool([G("g", "GRANT", sp), G("r", "REQUIRE", sp)], [C("c", P("T:AGE", "between", [30, 50], "any"))])
        self.assertNotEqual(v.kind, vd.V_MATCH)
        self.assertNotIn(vd.S_OPAQUE, v.subtypes)

    def test_child_relation(self):                                 # 100
        g = P("T:AGE", "<", 18, "any:rel:child")
        v = judge_bool([G("g", "GRANT", g), G("r", "REQUIRE", g)], [C("c", g)])
        self.assertEqual(v.kind, vd.V_MATCH)

    def test_filler_members(self):                                 # 107
        three = {"subject": "count", "op": ">=", "value": 3}
        v = judge_bool([G("g", "GRANT", three), G("r", "REQUIRE", three)],
                       [C("c", AND(three, P("T:AGE", ">=", 65, "any")))])
        self.assertEqual(v.kind, vd.V_NARROW)
        self.assertEqual(len(v.counterexamples[0]["household"]["members"]), 3)

    def test_counts(self):                                         # 109
        kids = {"subject": "count:rel:child", "op": ">=", "value": 2, "where": P("T:AGE", "<", 18)}
        guide = [G("g", "GRANT", kids), G("r", "REQUIRE", kids)]
        self.assertEqual(judge_bool(guide, [C("c", kids)]).kind, vd.V_MATCH)
        v = judge_bool(guide, [C("c", {"subject": "count:rel:child", "op": ">=", "value": 2})])
        self.assertEqual(v.kind, vd.V_WIDE)

    def test_null_default_sides(self):                             # 111
        g = P("T:INC0", "<=", 100, "household")
        guide = [G("g", "GRANT", g), G("r", "REQUIRE", g)]
        self.assertEqual(judge_bool(guide, [C("c", g)]).kind, vd.V_NARROW)   # SQL은 값 없음 행을 거름
        nvl = OR(g, P("T:INC0", "is_null", subject="household"))
        self.assertEqual(judge_bool(guide, [C("c", nvl)]).kind, vd.V_MATCH)

    def test_all_members_null(self):                               # 120
        g = P("T:GRD", "in", [1, 2, 3], "all")
        guide = [G("g", "GRANT", g), G("r", "REQUIRE", g)]
        v = judge_bool(guide, [C("c", g)])     # 코드 ∀(NOT EXISTS … NOT IN)은 값 없는 가구원을 거르지 못함
        self.assertEqual(v.kind, vd.V_WIDE)

    def test_null_not_greater(self):                               # 127
        guide = [G("g", "GRANT", AGE65), G("r", "REQUIRE", AGE65), G("x", "EXCLUDE", P("T:INC", ">", 100))]
        v = judge_bool(guide, [C("c", AND(AGE65, P("T:INC", "<=", 100)))])
        self.assertEqual(v.kind, vd.V_NARROW)
        self.assertIsNone(v.counterexamples[0]["household"]["members"][0]["values"]["T:INC"])


AMT = [{"type": "assign", "term": "T:AMT", "value": 820556}]


def judge_value(guide, code, *, dep=None, terms=TERMS):
    j = vd.Judge(terms)
    gg = dc.group_rules(guide)
    g = dc.build_guide_value(next(iter(gg.value_fns.values())), gg.exceptions, j)
    cg = dc.group_rules(code)
    c = dc.build_code_value(next(iter(cg.value_fns.values()), []))
    D = None
    if dep is not None:
        D = vd.Domain(((vd.Bound.of("guide", rule_cond(dep[0])), "hi"), (vd.Bound.of("code", rule_cond(dep[1])), "hi")))
    return vd.judge_value(j, g, c, term_eps=0, dep=D)


def S(rid, side, when, amt, entry="E1", **kw):
    then = [{"type": "assign", "term": "T:AMT", "value": amt}]
    if side == "code":
        kw["entry"] = entry
    return rule(rid, side, "SET", when, then=then, kind="CALCULATION", **kw)


class Values(unittest.TestCase):
    def test_value_mismatch(self):                                 # 43
        v = judge_value([S("g", "guide", True, 820556)], [S("c", "code", True, 820000)])
        self.assertEqual(v.kind, vd.V_VALUE_MISMATCH_NODOM)
        v = judge_value([S("g", "guide", True, 820556)], [S("c", "code", True, 820000)], dep=(True, True))
        self.assertEqual(v.kind, vd.V_VALUE_MISMATCH)

    def test_dep_domain_match(self):                               # 44
        v = judge_value([S("g", "guide", True, 820556)], [S("c", "code", AGE65, 820556)], dep=(AGE65, AGE65))
        self.assertEqual(v.kind, vd.V_MATCH)
        v = judge_value([S("g", "guide", True, 820556)], [S("c", "code", AGE65, 820556)])
        self.assertEqual(v.kind, vd.V_UNKNOWN)
        self.assertIn(dc.vd.R_NO_DOMAIN, v.reasons)

    def test_flag_value_unknown(self):                             # 56
        flag = OPQ("unknown", "flag == 'Y'", "A.java:3")
        v = judge_value([S("g", "guide", True, 820556)], [S("c", "code", flag, 820556)], dep=(True, True))
        self.assertEqual(v.kind, vd.V_UNKNOWN)
        self.assertNotIn(vd.V_GUIDE_ONLY, v.findings)

    def test_online_batch(self):                                   # 78
        v = judge_value([S("g", "guide", True, 820556)],
                        [S("on", "code", True, 820556, "ONLINE"), S("bt", "code", True, 820000, "BATCH")],
                        dep=(True, True))
        self.assertEqual(v.entries["ONLINE"].kind, vd.V_MATCH)
        self.assertEqual(v.entries["BATCH"].kind, vd.V_VALUE_MISMATCH)
        self.assertEqual(v.kind, vd.V_VALUE_MISMATCH)

    def test_internal_conflict(self):                              # 79
        v = judge_value([S("g", "guide", True, 820556)],
                        [S("q1", "code", AGE65, 820556), S("q2", "code", P("T:AGE", ">=", 70), 800000)],
                        dep=(True, True))
        self.assertEqual(v.entries["E1"].kind, vd.V_UNKNOWN)
        self.assertIn(vd.R_VALUE_CONFLICT, v.entries["E1"].findings)

    def test_no_area(self):                                        # 92
        v = judge_value([S("g", "guide", AGE65, 820556)], [S("c", "code", P("T:AGE", "<", 65), 820556)],
                        dep=(AGE65, AGE65))
        self.assertEqual(v.kind, vd.V_GUIDE_ONLY)
        v = judge_value([S("g", "guide", AGE65, 820556)], [S("c", "code", P("T:AGE", "<", 18), 820556)],
                        dep=(P("T:AGE", ">=", 70), P("T:AGE", "<", 60)))
        self.assertEqual(v.kind, vd.V_NO_AREA)

    def test_guide_value_conflict_excluded(self):                  # 30
        guide = [S("a", "guide", AGE65, 100), S("b", "guide", P("T:AGE", ">=", 70), 200)]
        v = judge_value(guide, [S("c", "code", AGE65, 100)], dep=(True, True))
        self.assertIn("지침 값 구간 충돌", v.excluded)

    def test_special_value_chain(self):                            # 27
        guide = [S("g", "guide", True, 100), S("s", "guide", True, 150, population=P("T:DIS", "=", "S"),
                                                overrides=["g"])]
        code = [S("c1", "code", P("T:DIS", "=", "S"), 150), S("c2", "code", P("T:DIS", "!=", "S"), 100)]
        v = judge_value(guide, code, dep=(True, True))
        self.assertEqual(v.kind, vd.V_MATCH)


class Expansion(unittest.TestCase):
    """§10.1 중간 술어 펼침과 치환 수준."""

    def test_guide_expansion_polarity(self):
        mid = P("T:OK", "=", "Y")
        target = vd.Bound("guide", rule_cond(AGE65), rule_cond(P("T:AGE", ">=", 60)))
        b = vd.Bound.of("guide", rule_cond(AND(mid, NOT(mid))))
        e = dc.expand(b, {dc.match_key(rule_cond(mid)): target})
        self.assertEqual(e.lo, rule_cond(AND(AGE65, NOT(P("T:AGE", ">=", 60)))))
        self.assertEqual(e.hi, rule_cond(AND(P("T:AGE", ">=", 60), NOT(AGE65))))

    def test_depth_limit(self):
        mid = rule_cond(P("T:OK", "=", "Y"))
        loop = {dc.match_key(mid): vd.Bound.of("guide", mid)}
        with self.assertRaises(dc.DecisionError):
            dc.expand(vd.Bound.of("guide", mid), loop, depth=3)

    def test_expanded_guide_vs_code(self):                         # 32·103 유형: 앞 효과를 펼쳐 비교
        terms = dict(TERMS, **{"T:OK": TermDef("T:OK", "code", codes=("Y", "N"))})
        j = vd.Judge(terms)
        inv = dc.build_guide_bool([G("i", "GRANT", AGE65), G("ir", "REQUIRE", AGE65)], {}, j)
        mid = rule_cond(P("T:OK", "=", "Y"))
        cfg = dc.GuideConfig(expand={dc.match_key(mid): dc.guide_target(inv)})
        g = dc.build_guide_bool([G("d", "GRANT", P("T:OK", "=", "Y")), G("dr", "REQUIRE", P("T:OK", "=", "Y"))],
                                {}, j, cfg)
        c = dc.build_code_bool([C("c", AND(AGE65, INC100))], judge=j)
        self.assertEqual(vd.judge_bool(j, g, c).kind, vd.V_NARROW)   # 103: 코드가 조사 조건 밖 소득 조건을 더함
        c = dc.build_code_bool([C("c", AGE65)], judge=j)
        self.assertEqual(vd.judge_bool(j, g, c).kind, vd.V_MATCH)

    def test_choose_level(self):
        from rulekit.engine.substitute import PathRole, Substitution
        w = Substitution("r", "ok", rule_cond(AGE65), write_paths=("W",), roles=[PathRole("W", (), "write")])
        self.assertEqual(dc.choose_level([w], aligned=True, all_read=True, paired_paths={"W"}).level, "state")
        self.assertEqual(dc.choose_level([w], aligned=True, all_read=False, paired_paths={"W"}).level, "expand")
        w2 = Substitution("r", "ok", rule_cond(AGE65), write_paths=("W",), exit_kinds=("transition",))
        self.assertEqual(dc.choose_level([w2], aligned=True, all_read=True, paired_paths={"W"}).level, "expand")
        w3 = Substitution("r", "ok", rule_cond(AGE65), write_paths=("W",), exit_kinds=("manual",))
        lv = dc.choose_level([w3], aligned=True, all_read=True, paired_paths={"W"})
        self.assertEqual((lv.level, lv.warnings), ("state", [dc.W_MANUAL]))
        bad = Substitution("r", "unresolved", reasons=["단계 간 미해석"])
        self.assertEqual(dc.choose_level([bad], aligned=True, all_read=True).level, "unresolved")
        ctx = Substitution("r", "ok", rule_cond(AGE65), write_paths=("W",),
                           roles=[PathRole("W", (), "write", ("context",))])
        self.assertEqual(dc.choose_level([ctx], aligned=True, all_read=True, paired_paths={"W"}).level, "expand")

    def test_symmetric_exit(self):                                 # 125·126·133
        terms = dict(TERMS, **{"T:ST": TermDef("T:ST", "code", codes=("03", "09"))})
        j = vd.Judge(terms)
        # 코드: 조사 I(65세 이상 → '03'), 중지 Z('03' ∧ 소득 > X → '09') → 치환식 65세 이상 ∧ ¬(소득 > X)
        sub = rule_cond(AND(AGE65, NOT(P("T:INC", ">", 100))))
        read = rule_cond(P("T:ST", "=", "03"))
        cmap = {dc.match_key(read): vd.Bound.of("code", sub)}
        code = dc.build_code_bool([C("p", P("T:ST", "=", "03"))], judge=j)
        code = vd.CodeBool(tuple(vd.Entry(e.id, dc.expand(e.C, cmap), e.P, e.context) for e in code.entries),
                           warnings=("상태 이탈 순서 전제",))
        inv = dc.build_guide_bool([G("i", "GRANT", AGE65), G("ir", "REQUIRE", AGE65)], {}, j)
        mid = rule_cond(P("T:OK", "=", "Y"))
        guide_rules = [G("d", "GRANT", P("T:OK", "=", "Y")), G("dr", "REQUIRE", P("T:OK", "=", "Y"))]
        terms2 = dict(terms, **{"T:OK": TermDef("T:OK", "code", codes=("Y", "N"))})
        j.terms.update(terms2)
        # 126: 지침에 중지 장 없음 → 좁음
        g = dc.build_guide_bool(guide_rules, {}, j, dc.GuideConfig(expand={dc.match_key(mid): dc.guide_target(inv)}))
        v = vd.judge_bool(j, g, code)
        self.assertEqual(v.kind, vd.V_NARROW)
        self.assertIn("상태 이탈 순서 전제", v.warnings)
        # 133: 지침 중지 함수(소득 > X)를 대칭으로 빼면 일치
        stop = dc.build_guide_bool([G("z", "GRANT", P("T:INC", ">", 100)), G("zr", "REQUIRE", P("T:INC", ">", 100))],
                                   {}, j)
        g = dc.build_guide_bool(guide_rules, {}, j,
                                dc.GuideConfig(expand={dc.match_key(mid): dc.guide_target(inv, stop)}))
        v = vd.judge_bool(j, g, code)
        self.assertEqual(v.kind, vd.V_MATCH)


class Premises(unittest.TestCase):
    def test_split(self):                                          # 20
        new = [{"term": "T:PRC", "op": "=", "value": "NEW", "confirmed_by": "profile"}]
        chg = [{"term": "T:PRC", "op": "=", "value": "CHG", "confirmed_by": "profile"}]
        rs = [C("a", AND(AGE65, INC100), premises=new), C("b", AGE65, premises=chg), C("c", P("T:AGE", ">=", 90))]
        combos, reasons = dc.split_premises(rs)
        self.assertEqual(len(combos), 2)
        self.assertEqual(sorted(len(v) for v in combos.values()), [2, 2])
        self.assertFalse(reasons)

    def test_premise_in_or_is_sampled(self):
        new = [{"term": "T:PRC", "op": "=", "value": "NEW", "confirmed_by": "profile"}]
        rs = [C("a", OR(AGE65, P("T:PRC", "=", "CHG")), premises=new)]
        _, reasons = dc.split_premises(rs)
        self.assertTrue(reasons)


class Hold(unittest.TestCase):
    def test_hold(self):                                           # 65·75·97·98
        self.assertEqual(dc.hold(["K", "M"], {"K": "done", "M": "pending"}), ["M"])
        self.assertEqual(dc.hold(["K", "T"], {"K": "done", "T": "technical"}), [])
        v = vd.Verdict(vd.V_MATCH)
        h = dc.held(v, ["M"])
        self.assertEqual((h.kind, h.reasons), (vd.V_UNKNOWN, [dc.R_HOLD]))
        self.assertIn("막은 맥락: M", h.notes)


if __name__ == "__main__":
    unittest.main()
