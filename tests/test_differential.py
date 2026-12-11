"""M1-g: 차등 시험(설계도 §13.5). 합성 결정 함수를 상자 대수 엔진과 기준 구현(가구 전수)으로 따로 판정해 대조한다.

합격 기준: 엔진의 확정 판정 = 기준 구현 판정. 엔진이 판단 불가인데 기준이 확정이면, 그 사유가 설계가 정한 근사
(계산 상한·묶음 원자 실현 확인 실패)일 때만 허용하고 정밀도 손실로 센다. 확정 반례는 기준 의미로 다시 평가한다.
시드 고정. 개수는 환경 변수 RULEKIT_DIFF_N(기본 150)으로 늘린다.
"""
import os
import random
import unittest

from rulekit.engine import decision as dc
from rulekit.engine import reference as ref
from rulekit.engine import verdict as vd
from rulekit.engine.ir import Rule, TermDef

TERMS = {
    "T:AGE": TermDef("T:AGE", "int"),
    "T:INC": TermDef("T:INC", "money", nullable=True),
    "T:INC0": TermDef("T:INC0", "money", nullable=True, null_default=0, has_null_default=True),
    "T:FAC": TermDef("T:FAC", "code", codes=("Y", "N")),
    "T:GRD": TermDef("T:GRD", "int", nullable=True),
}
SINGLE = ("rel:sp",)
PAY = [{"type": "decide", "term": "T:PAY", "value": "Y"}]
CTX = {"program": "T:PRG", "stage": "DECIDE"}
APPROX = {vd.R_LIMIT, vd.R_REALIZE}
N = int(os.environ.get("RULEKIT_DIFF_N", "150"))


def P(term, op, value=None, subject="self"):
    d = {"term": term, "subject": subject, "op": op}
    if value is not None:
        d["value"] = value
    return d


class Gen:
    """합성 결정 함수 생성기. 주체·값 없음·opaque·예외·진입점을 섞는다."""

    MAX_QUANT = 2        # 한 사례의 양화·인원 잎 종류 상한(기준 구현의 가구 목록을 작게 둔다)

    def __init__(self, seed):
        self.r = random.Random(seed)
        self.quant = []
        r = self.r
        # 사례마다 상수·잎 종류를 좁게 골라 기준 구현의 입력 공간을 작게 둔다(사례 사이에서는 고루 섞인다)
        self.ages = sorted(r.sample([60, 65, 70], 2))
        self.inc = r.choice([100, 150])
        self.kinds = set(r.sample(range(13), 5))

    def leaf(self, allow_atoms=True):
        r = self.r
        opts = [
            lambda: P("T:AGE", r.choice([">=", "<", "="]), r.choice(self.ages)),
            lambda: P("T:AGE", "between", self.ages),
            lambda: P("T:INC", r.choice(["<=", ">"]), self.inc),
            lambda: P("T:INC", "is_null"),
            lambda: P("T:FAC", r.choice(["=", "!="]), r.choice(["Y", "N"])),
            lambda: P("T:INC0", "<=", 100, "household"),
            lambda: P("T:AGE", r.choice([">=", "<="]), r.choice([18, 65]), "any"),
            lambda: P("T:AGE", ">=", 18, "all"),
            lambda: P("T:GRD", "<=", 3, r.choice(["all", "any"])),
            lambda: P("T:AGE", ">=", 30, "any:rel:sp"),
            lambda: {"subject": "count", "op": ">=", "value": r.choice([2, 3])},
            lambda: {"subject": "count:rel:child", "op": ">=", "value": 1, "where": P("T:AGE", "<", 18)},
            lambda: P("T:AGE", "between", [30, 40], "any"),          # 상자로 못 나눔(묶음 원자)
        ]
        if allow_atoms:
            opts.append(lambda: {"opaque": True, "kind": r.choice(["unknown", "choice"]), "text": "f",
                                 "site": r.choice(["A:1", "A:2"])})
        weights = [3, 1, 3, 1, 2, 1, 1, 1, 1, 1, 1, 1, 1]
        weights = [w if k in self.kinds else 0 for k, w in enumerate(weights)] + ([1] if allow_atoms else [])
        i = r.choices(range(len(opts)), weights)[0]
        if 6 <= i <= 12:                                  # 양화·인원 잎
            if i not in self.quant and len(self.quant) >= self.MAX_QUANT:
                i = r.choice(self.quant)
            elif i not in self.quant:
                self.quant.append(i)
        return opts[i]()

    def cond(self, depth=2, atoms=True):
        r = self.r
        if depth == 0 or r.random() < 0.35:
            return self.leaf(atoms)
        k = r.choice(["and", "or", "not"])
        if k == "not":
            return {"not": self.cond(depth - 1, atoms)}
        return {k: [self.cond(depth - 1, atoms) for _ in range(r.randint(2, 3))]}

    def rule(self, rid, side, role, entry=None, **kw):
        d = {"id": rid, "side": side, "kind": "ELIGIBILITY", "role": role, "when": self.cond(atoms=side == "code"),
             "then": PAY, "context": dict(CTX)}
        if entry:
            d["entry"] = entry
        d.update(kw)
        return Rule.from_dict(d)

    def case(self):
        r = self.r
        guide = [self.rule(f"g{i}", "guide", "GRANT") for i in range(r.randint(0, 2))]
        guide += [self.rule(f"r{i}", "guide", "REQUIRE") for i in range(r.randint(0, 1))]
        guide += [self.rule(f"x{i}", "guide", "EXCLUDE") for i in range(r.randint(0, 1))]
        if guide and guide[0].role == "GRANT" and r.random() < 0.3:
            guide.append(self.rule("e0", "guide", "EXCEPTION", exception_of=["g0"]))
        if not guide:
            guide = [self.rule("g0", "guide", "GRANT")]
        code = []
        for i in range(r.randint(1, 2)):
            code.append(self.rule(f"c{i}", "code", "GRANT", entry=f"E{i}"))
            if r.random() < 0.3:
                code.append(self.rule(f"c{i}x", "code", r.choice(["REQUIRE", "EXCLUDE"]), entry=f"E{i}"))
        return guide, code


def build(guide, code, j):
    gg = dc.group_rules(guide)
    g = dc.build_guide_bool(next(iter(gg.bool_fns.values())), gg.exceptions, j)
    cg = dc.group_rules(code)
    c = dc.build_code_bool(next(iter(cg.bool_fns.values()), []), judge=j, exceptions=cg.exceptions)
    return g, c


def compare(g, c, j, stats):
    """엔진과 기준 판정을 대조한다. 어긋나면 설명 문자열, 맞으면 None."""
    try:
        v = vd.judge_bool(j, g, c)
    except vd.VerdictError as e:              # 엔진 예외도 불일치로 센다(시험 전체를 멈추지 않는다)
        stats["engine_error"] += 1
        return f"엔진 오류: {e}"
    try:
        rv = ref.judge_bool(TERMS, g, c, cfg=ref.RefConfig(single_rels=SINGLE))
    except ref.RefLimit:
        stats["ref_limit"] += 1
        return None
    if v.kind == vd.V_UNKNOWN:
        if rv.kind == vd.V_UNKNOWN:
            stats["both_unknown"] += 1
            return None if set(v.subtypes) == set(rv.subtypes) or v.reasons else \
                f"판단 불가 하위 유형: 엔진 {v.subtypes} 기준 {rv.subtypes}"
        if v.reasons and set(v.reasons) <= APPROX:
            stats["precision_loss"] += 1
            return None
        return f"엔진 판단 불가 {v.label} {v.reasons}, 기준 {rv.label}"
    if v.kind != rv.kind or (v.kind == vd.V_MANUAL and set(v.subtypes) != set(rv.subtypes)):
        return f"엔진 {v.label}, 기준 {rv.label}"
    C = vd.any_of("code", (e.C for e in c.entries))
    ents = {e.id: e for e in c.entries}
    for cx in v.counterexamples:
        hh = ref.household_from_json(cx["household"])
        if not ref.counterexample_holds(TERMS, cx["what"], g, ents.get(cx.get("entry")), C, hh):
            return f"반례가 기준 의미에서 성립하지 않음: {cx}"
    stats["confirmed"] += 1
    return None


class Differential(unittest.TestCase):
    def test_random_functions(self):
        stats = dict(confirmed=0, both_unknown=0, precision_loss=0, ref_limit=0, engine_error=0)
        fails = []
        for seed in range(int(os.environ.get("RULEKIT_DIFF_START", "0")), int(os.environ.get("RULEKIT_DIFF_START", "0")) + N):
            gen = Gen(seed)
            guide, code = gen.case()
            j = vd.Judge(TERMS, vd.JudgeConfig(single_rels=SINGLE))
            try:
                g, c = build(guide, code, j)
            except dc.DecisionError:
                continue
            msg = compare(g, c, j, stats)
            if msg:
                fails.append(f"seed {seed}: {msg}")
        self.assertFalse(fails, "\n".join(fails[:20]) + f"\n{stats}")
        # 대부분 확정 판정이어야 시험이 의미 있다.
        self.assertGreater(stats["confirmed"], N // 3, stats)
        print(f"\n차등 시험 {N}개: {stats}")


def value_case(gen):
    r = gen.r

    def S(rid, side, entry=None):
        d = {"id": rid, "side": side, "kind": "CALCULATION", "role": "SET", "when": gen.cond(1, atoms=side == "code"),
             "then": [{"type": "assign", "term": "T:AMT", "value": r.choice([100, 200])}], "context": dict(CTX)}
        if entry:
            d["entry"] = entry
        return Rule.from_dict(d)
    guide = [S(f"g{i}", "guide") for i in range(r.randint(1, 2))]
    code = [S(f"c{i}", "code", r.choice(["E0", "E1"])) for i in range(r.randint(1, 3))]
    dep = None
    if r.random() < 0.7:
        from rulekit.engine.ir import cond_from_json
        dep = vd.Domain(((vd.Bound.of("guide", cond_from_json(gen.cond(1, atoms=False))), "hi"),))
    return guide, code, dep


def compare_value(guide, code, dep, j, stats):
    gg = dc.group_rules(guide)
    g = dc.build_guide_value(next(iter(gg.value_fns.values())), gg.exceptions, j)
    c = dc.build_code_value(code)
    v = vd.judge_value(j, g, c, term_eps=0, dep=dep)
    try:
        rv = ref.judge_value(TERMS, g, c, term_eps=0, dep=dep, cfg=ref.RefConfig(single_rels=SINGLE))
    except ref.RefLimit:
        stats["ref_limit"] += 1
        return None
    if v.kind == vd.V_UNKNOWN and rv.kind != vd.V_UNKNOWN:
        if v.reasons and set(v.reasons) <= APPROX | {vd.R_NO_DOMAIN}:
            stats["precision_loss"] += 1
            return None
        if all(set(e.reasons) <= APPROX for e in v.entries.values() if e.kind == vd.V_UNKNOWN) and v.entries:
            stats["precision_loss"] += 1
            return None
    approx_entry = any(e.kind == vd.V_UNKNOWN and e.reasons and set(e.reasons) <= APPROX for e in v.entries.values())
    if v.kind != rv.kind and approx_entry:
        stats["precision_loss"] += 1          # 근사로 판단 불가인 진입점이 더 높은 순위 판정을 가렸을 수 있음
    elif v.kind != rv.kind:
        return f"값: 엔진 {v.label} {v.reasons}, 기준 {rv.label}"
    for eid, ev in v.entries.items():
        re_ = rv.witness.get("entries", {}).get(eid)
        if re_ is None:
            continue
        rk = re_.kind
        if ev.kind != rk and not (ev.kind == vd.V_UNKNOWN and set(ev.reasons) <= APPROX):
            return f"값 진입점 {eid}: 엔진 {ev.label} {ev.reasons}, 기준 {rk}"
    stats["confirmed"] += 1
    return None


class DifferentialValue(unittest.TestCase):
    def test_random_value_functions(self):
        stats = dict(confirmed=0, precision_loss=0, ref_limit=0)
        fails = []
        start = int(os.environ.get("RULEKIT_DIFF_START", "0"))
        for seed in range(start, start + N):
            gen = Gen(10_000 + seed)
            guide, code, dep = value_case(gen)
            j = vd.Judge(TERMS, vd.JudgeConfig(single_rels=SINGLE))
            msg = compare_value(guide, code, dep, j, stats)
            if msg:
                fails.append(f"seed {seed}: {msg}")
        self.assertFalse(fails, "\n".join(fails[:20]) + f"\n{stats}")
        self.assertGreater(stats["confirmed"], N // 3, stats)
        print(f"\n값 차등 시험 {N}개: {stats}")


# 확대 차등 시험(RULEKIT_DIFF_N=2000, START=150)이 찾은 불일치 시드. 고친 뒤 회귀 시험으로 둔다(§13.5).
FOUND_BOOL = (1268, 1352)       # 진입점에만 남은 opaque를 판정표 전제에서 빠뜨림(§20.19)
FOUND_VALUE = (2061,)           # 값 없음을 허용하지 않는 용어에 ⊥ 후보를 넣음(§20.19)


class FoundSeeds(unittest.TestCase):
    def test_bool_seeds(self):
        stats = dict(confirmed=0, both_unknown=0, precision_loss=0, ref_limit=0, engine_error=0)
        for seed in FOUND_BOOL:
            with self.subTest(seed=seed):
                guide, code = Gen(seed).case()
                j = vd.Judge(TERMS, vd.JudgeConfig(single_rels=SINGLE))
                g, c = build(guide, code, j)
                self.assertIsNone(compare(g, c, j, stats))
        self.assertEqual(stats["engine_error"], 0)

    def test_value_seeds(self):
        stats = dict(confirmed=0, precision_loss=0, ref_limit=0)
        for seed in FOUND_VALUE:
            with self.subTest(seed=seed):
                guide, code, dep = value_case(Gen(10_000 + seed))
                j = vd.Judge(TERMS, vd.JudgeConfig(single_rels=SINGLE))
                self.assertIsNone(compare_value(guide, code, dep, j, stats))
                self.assertEqual(stats["confirmed"] + stats["precision_loss"], 1)
                stats.update(confirmed=0, precision_loss=0)


class ReferenceSemantics(unittest.TestCase):
    """기준 구현 자체의 ⊥ 의미(§10.0.6) 점검."""

    def test_bottom_by_side(self):
        from rulekit.engine.ir import BOTTOM, cond_from_json
        from rulekit.engine.subject import Household, Member
        hh = Household((Member(None, (("T:INC", BOTTOM),)),), (("T:INC0", BOTTOM),))
        le = cond_from_json(P("T:INC", "<=", 100))
        self.assertFalse(ref.holds(le, hh, "guide", TERMS, {}))
        self.assertFalse(ref.holds(le, hh, "code", TERMS, {}))
        self.assertTrue(ref.holds(cond_from_json({"not": P("T:INC", "<=", 100)}), hh, "code", TERMS, {}))  # IR NOT = 참 집합의 여집합
        h0 = cond_from_json(P("T:INC0", "<=", 100, "household"))
        self.assertTrue(ref.holds(h0, hh, "guide", TERMS, {}))       # 용어 형식 기본값 0
        self.assertFalse(ref.holds(h0, hh, "code", TERMS, {}))       # SQL: NULL <= 100은 unknown
        hh2 = Household((Member(None, (("T:GRD", 2),)), Member("sp", (("T:GRD", BOTTOM),))))
        all3 = cond_from_json(P("T:GRD", "<=", 3, "all"))
        self.assertFalse(ref.holds(all3, hh2, "guide", TERMS, {}))
        self.assertTrue(ref.holds(all3, hh2, "code", TERMS, {}))     # NOT EXISTS(… NOT (GRD <= 3))


if __name__ == "__main__":
    unittest.main()
