"""M1-g2: 상태 치환 차등 시험(설계도 §13.5). 엔진의 치환 식(`substitute_deep`)과 경로를 실행하는 기준 구현을 대조한다.

합격 기준
- 건전성: 모든 가구에서 엔진의 하한 ≤ 기준의 하한, 엔진의 상한 ≥ 기준의 상한(엔진이 확정한 값은 기준과 같다).
- 기준에서 실행 순서에 따라 결과가 갈리는 가구는 엔진도 확정하지 않는다(위 기준에 들어 있다).
- 엔진이 확정하지 못했는데 기준은 확정한 가구는 정밀도 손실로 따로 센다.

생성기는 본인 행 하나를 읽는 경우만 만든다(키·현재 행·가구원 행은 단위 시험과 코퍼스가 본다). 쓰기는 행이 없으면
만드는 MERGE로, `inserts` 경로는 행이 없을 때만 실행되는 INSERT로 본다. 환경 변수 RULEKIT_DIFF_N(기본 150)·RULEKIT_DIFF_START로 개수와 시작 시드를 바꾼다.
"""
import os
import random
import unittest

from rulekit.engine import reference as ref
from rulekit.engine import substitute as su
from rulekit.engine import verdict as vd
from rulekit.engine.ir import BOTTOM, TRUE, And, Origin, Pred, StatePath, TermDef

CODES = ("01", "03", "04", "09")
TERMS = {
    "T:AGE": TermDef("T:AGE", "int"),
    "T:INC": TermDef("T:INC", "money", nullable=True),
    "T:HH": TermDef("T:HH", "int", default_subject="household"),
    "T:AUTH": TermDef("T:AUTH", "bool", category="permission"),
    "T:STAT": TermDef("T:STAT", "code", codes=CODES, nullable=True, category="business"),
}
N = int(os.environ.get("RULEKIT_DIFF_N", "150"))
START = int(os.environ.get("RULEKIT_DIFF_START", "0"))


class Gen:
    def __init__(self, seed):
        self.r = random.Random(seed)
        self.ages = self.r.sample([60, 65, 70], 2)
        self.incs = [self.r.choice([100, 150])]

    def leaf(self):
        r = self.r
        k = r.randrange(6)
        if k == 0:
            return Pred("T:AGE", "self", r.choice([">=", "<"]), r.choice(self.ages))
        if k == 1:
            return Pred("T:INC", "self", r.choice([">", "<="]), r.choice(self.incs))
        if k == 2:
            return Pred("T:INC", "self", r.choice(["is_null", "not_null"]))
        if k == 3:
            return Pred("T:HH", "household", r.choice([">=", "<"]), 2)
        if k == 4:
            return Pred("T:AUTH", "self", "=", True)
        return Pred("T:AGE", "self", ">=", r.choice(self.ages))

    def cond(self):
        n = self.r.choice([0, 1, 1, 2])
        if n == 0:
            return TRUE
        xs = [self.leaf() for _ in range(n)]
        return xs[0] if n == 1 else And(tuple(xs))

    def path(self, i, written):
        r = self.r
        pid = f"p{i}"
        src = None
        if r.random() < 0.45:
            pool = sorted(written, key=str) if written and r.random() < 0.75 else list(CODES + (BOTTOM,))
            src = tuple(sorted(r.sample(pool, min(len(pool), r.choice([1, 1, 2]))), key=lambda v: (v is BOTTOM, str(v))))
        if r.random() < 0.1:
            return StatePath(pid, "STAT", "delete", (), cond=self.cond(), source_state=src)
        if r.random() < 0.15:
            vals = tuple(sorted(r.sample(CODES, 2)))
            return StatePath(pid, "STAT", "write", vals, via="choice", value_origin=Origin(f"ui:{pid}"),
                             cond=self.cond(), source_state=src)
        v = r.choice(CODES + ((BOTTOM,) if r.random() < 0.1 else ()))
        ins = src is None and r.random() < 0.3              # 행을 새로 만드는 INSERT(첫 값)
        return StatePath(pid, "STAT", "write", (v,), cond=self.cond(), source_state=src, inserts=ins)

    def case(self):
        """읽는 값 집합에 쓰는 경로가 하나는 있는 사례(없으면 엔진은 늘 "작성자 없음"이다)."""
        r = self.r
        paths, written = [], set()
        for i in range(r.randint(1, 4)):
            p = self.path(i, written)
            paths.append(p)
            if p.action == "write":
                written |= set(p.values)
        for _ in range(30):
            op = r.choice(["=", "=", "in", "!=", "not_in", "not_null", "is_null"])
            val = {"=": r.choice(CODES), "!=": r.choice(CODES), "in": tuple(sorted(r.sample(CODES, 2))),
                   "not_in": tuple(sorted(r.sample(CODES, 2)))}.get(op)
            if written & ref.state_sigma(op, val, CODES):
                break
        return op, val, paths


def run_case(seed):
    op, val, paths = Gen(seed).case()
    read = su.StateRead("R", "STAT", op, val, term="T:STAT")
    res = su.substitute_deep(read, paths, TERMS, su.SubstConfig(), depth=6)
    if not res.ok:
        return "unresolved", None
    try:
        space = ref.build_space([p.cond for p in paths], TERMS)
    except ref.RefLimit:
        return "ref_limit", None
    j = vd.Judge(TERMS, vd.JudgeConfig())
    b = vd.Bound.of("code", res.cond)
    loss = 0
    for hh in space.points:
        try:
            rlo, rhi, _ = ref.state_bounds(op, val, paths, hh, TERMS, CODES)
        except ref.RefCycle:
            return "ref_cycle", None
        try:
            elo, ehi = j.eval(b, "lo", hh), j.eval(b, "hi", hh)
        except vd.JudgeLimit:
            return "engine_limit", None
        if (elo and not rlo) or (rhi and not ehi):
            return "mismatch", (hh, (elo, ehi), (rlo, rhi), op, val, paths, res.cond)
        if (elo, ehi) != (rlo, rhi):
            loss += 1
    return ("precision_loss" if loss else "confirmed"), loss


class DifferentialState(unittest.TestCase):

    def test_substitution_matches_reference(self):
        stats, bad = {}, []
        for seed in range(START, START + N):
            kind, info = run_case(seed)
            stats[kind] = stats.get(kind, 0) + 1
            if kind == "mismatch":
                bad.append((seed, info))
        print(f"\n상태 치환 차등 시험 {N}개: {stats}")
        if bad:
            seed, (hh, e, r, op, val, paths, cond) = bad[0]
            self.fail(f"{len(bad)}건 불일치. 첫 시드 {seed}: 읽기 {op} {val}, 가구 {hh}, 엔진(lo,hi)={e}, 기준={r}\n"
                      f"경로: {paths}\n치환 식: {cond}")
        self.assertGreater(stats.get("confirmed", 0) + stats.get("precision_loss", 0), N // 3)


class ReferenceState(unittest.TestCase):
    """기준 구현 자체의 의미(§9.7 예시를 실행으로)."""

    def hh(self, age, inc):
        from rulekit.engine.subject import Household, Member
        return Household((Member(None, (("T:AGE", age), ("T:INC", inc))),), ())

    def test_transition_exit_runs_after_write(self):
        w = StatePath("W", "STAT", "write", ("03",), cond=Pred("T:AGE", "self", ">=", 65))
        z = StatePath("Z", "STAT", "write", ("09",), cond=Pred("T:INC", "self", ">", 100), source_state=("03",))
        b = lambda a, i: ref.state_bounds("=", "03", [w, z], self.hh(a, i), TERMS, CODES)[:2]
        self.assertEqual(b(70, 50), (True, True))
        self.assertEqual(b(70, 200), (False, False))
        self.assertEqual(b(70, BOTTOM), (True, True))     # 소득 ⊥이면 이탈 조건이 참이 아니다
        self.assertEqual(b(60, 50), (False, False))

    def test_unordered_overwrite_depends_on_order(self):
        w = StatePath("W", "STAT", "write", ("03",), cond=Pred("T:AGE", "self", ">=", 65))
        o = StatePath("O", "STAT", "write", ("09",), cond=Pred("T:INC", "self", ">", 100))
        lo, hi, dep = ref.state_bounds("=", "03", [w, o], self.hh(70, 200), TERMS, CODES)
        self.assertEqual((lo, hi, dep), (False, True, True))

    def test_manual_exit_not_run(self):
        w = StatePath("W", "STAT", "write", ("03",), cond=Pred("T:AGE", "self", ">=", 65))
        m = StatePath("M", "STAT", "write", ("09",), source_state=("03",))
        self.assertEqual(ref.state_bounds("=", "03", [w, m], self.hh(70, 0), TERMS, CODES)[:2], (True, True))


if __name__ == "__main__":
    unittest.main()
