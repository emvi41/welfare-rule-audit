"""M9 변이 시험(설계도 §13.5, §18 M9 "변이 점수"): 일치하는 코드를 한 곳 바꿔 엔진이 다름을 찾는지.

세 층으로 본다. 변이 연산자는 `tests/mutation.py`.
1. 생성 함수: 지침과 똑같이 구현한 코드(기준 구현도 일치)를 만들고 코드 조건을 바꾼다. 정답은 기준 구현
   (`rulekit.engine.reference`, 가구 전수)이다. 기준이 '일치'면 동등 변이로 빼고, 다르면 엔진이 '일치'로 내면
   놓친 변이다. 엔진이 동등 변이에 확정 불일치를 내면 거짓 경보다. 둘 다 0이어야 한다.
2. 코퍼스: IR층 사례 중 경고 없는 일치 판정이 있는 묶음의 코드 규칙을 바꿔 파이프라인 전체로 판정한다. 규칙 수준에서
   의미가 같은 변이(기준 구현의 점 공간에서 참·거짓이 모두 같음)는 동등으로 뺀다. 일치가 그대로인 변이는 파이프라인이
   만든 함수 식(특칙 충돌 영역 제외·depends_on 정의역·진입점 합 포함)을 기준 구현으로 다시 판정해, 기준도 일치면 함수 수준
   동등(다른 진입점이 같은 영역을 덮는 등)으로 세고, 아니면 살아남은 변이(엔진 결함)로 센다.
3. 소스: 코퍼스 사례 32(조사 → 결정 두 화면)의 SQL·사례 1의 Java 조건을 바꿔 1·2·3단계 전체(e2e)로 판정한다.
   변이의 의미는 만든 쪽이 안다(정수 나이 위의 다른 조건). 모두 일치가 아니어야 한다.

개수는 환경 변수 RULEKIT_MUT_N(생성 함수 수, 기본 12), 기준 구현 가구 수 상한은 RULEKIT_MUT_POINTS(기본 8000)로
바꾼다. 상한을 넘은 변이는 건너뛰고 따로 센다. 점수는 표준 출력에 낸다.
"""
import collections
import copy
import itertools
import json
import os
import unittest
from pathlib import Path

from rulekit.engine import decision as dc
from rulekit.engine import e2e, pipeline
from rulekit.engine import reference as ref
from rulekit.engine import verdict as vd
from rulekit.engine.ir import Rule, cond_from_json
from tests import mutation as M
from tests.corpus import e2e_cases as ec
from tests.test_differential import APPROX, CTX, PAY, SINGLE, TERMS, Gen

N = int(os.environ.get("RULEKIT_MUT_N", "12"))
MAX_POINTS = int(os.environ.get("RULEKIT_MUT_POINTS", "8000"))   # 기준 구현 가구 수 상한(넘으면 그 변이는 건너뜀·셈)
CASES = Path(__file__).resolve().parent / "corpus" / "cases"
CODES = {"T:FAC": ["Y", "N"]}


def _rule(rid, side, cond, entry=None, role="GRANT"):
    d = {"id": rid, "side": side, "kind": "ELIGIBILITY", "role": role, "when": cond, "then": PAY, "context": dict(CTX)}
    if entry:
        d["entry"] = entry
    return Rule.from_dict(d)


def _judge(guide_cond, code_cond, ref_cfg=None):
    j = vd.Judge(TERMS, vd.JudgeConfig(single_rels=SINGLE))
    gg = dc.group_rules([_rule("g0", "guide", guide_cond), _rule("r0", "guide", guide_cond, role="REQUIRE")])  # 상한·하한 모두
    g = dc.build_guide_bool(next(iter(gg.bool_fns.values())), gg.exceptions, j)
    cg = dc.group_rules([_rule("c0", "code", code_cond, "E0")])
    c = dc.build_code_bool(next(iter(cg.bool_fns.values())), judge=j, exceptions=cg.exceptions)
    v = vd.judge_bool(j, g, c)
    rv = ref.judge_bool(TERMS, g, c, cfg=ref_cfg or ref.RefConfig(single_rels=SINGLE, max_points=MAX_POINTS))
    return v, rv


class GeneratedMutationTest(unittest.TestCase):
    def test_mutation_score(self):
        st = collections.Counter()
        by_op = collections.defaultdict(collections.Counter)
        missed, alarms = [], []
        seed = 0
        while st["bases"] < N and seed < N * 20:
            gen = Gen(seed)
            seed += 1
            cond = gen.cond(atoms=False)
            try:
                v, rv = _judge(cond, cond)
            except (ref.RefLimit, dc.DecisionError):
                continue
            if v.kind != vd.V_MATCH or rv.kind != vd.V_MATCH:   # 값 없음 규칙이 두 쪽에서 달라 같은 식도 일치가 아닌 것은 뺀다
                st["base_not_match"] += 1
                continue
            st["bases"] += 1
            for op, mut, _ in M.mutants(cond, CODES):
                try:
                    v, rv = _judge(cond, mut)
                except ref.RefLimit:
                    st["ref_limit"] += 1
                    continue
                except dc.DecisionError:
                    st["decision_error"] += 1
                    continue
                if rv.kind == vd.V_MATCH:
                    st["equivalent"] += 1
                    if v.kind not in (vd.V_MATCH, vd.V_UNKNOWN):
                        alarms.append((seed - 1, op, mut, v.label))
                    continue
                st["mutants"] += 1
                by_op[op]["mutants"] += 1
                if v.kind == vd.V_MATCH:
                    missed.append((seed - 1, op, mut, rv.label))
                    continue
                st["killed"] += 1
                by_op[op]["killed"] += 1
                if v.kind == rv.kind:
                    st["exact"] += 1
                elif v.kind == vd.V_UNKNOWN and set(v.reasons) <= APPROX:
                    st["approx"] += 1
        score = st["killed"] / st["mutants"] if st["mutants"] else 0
        per_op = {k: "%d/%d" % (c["killed"], c["mutants"]) for k, c in sorted(by_op.items())}
        print(f"\n변이 시험(생성 함수 {st['bases']}개): 변이 {st['mutants']}, 찾음 {st['killed']}({score:.3f}), "
              f"판정까지 같음 {st['exact']}, 근사로 판단 불가 {st['approx']}, 동등 {st['equivalent']}, 상한으로 건너뜀 {st['ref_limit']}, "
              f"연산자별 {per_op}")
        self.assertGreaterEqual(st["bases"], N)
        self.assertEqual(missed, [], "기준 구현은 다르다는데 엔진이 일치로 낸 변이")
        self.assertEqual(alarms, [], "기준 구현은 같다는데 엔진이 확정 불일치를 낸 변이")
        self.assertEqual(st["exact"] + st["approx"], st["killed"], st)


class CountExistsSweepTest(unittest.TestCase):
    """관계 존재·양화·인원(조건 있음·없음)·가구원 수 술어를 지침·코드 두 쪽에 모두 짝지어 기준 구현과 대조한다.
    코퍼스 변이(사례 110 '자녀 수 = 1')가 찾은 결함의 일반 회귀: 인원 집합에 틈({0} ∪ [2, ∞))이 있으면 실현 가구원 수를
    덜 세어 좁음을 일치로 냈다. 기준 구현은 가구원 5명까지(자녀 3명 이상 + 다른 자녀 반례가 4명으로는 안 보임)."""

    def test_sweep(self):
        w = {"term": "T:AGE", "subject": "self", "op": "<", "value": 18}
        preds = [{"subject": "exists:rel:child"}, {"term": "T:AGE", "subject": "any:rel:child", "op": "<", "value": 18},
                 {"term": "T:AGE", "subject": "all:rel:child", "op": "<", "value": 18}]
        for op in ("=", "!=", ">=", "<=", ">", "<"):
            for k in (0, 1, 2):
                preds += [{"subject": "count:rel:child", "op": op, "value": k},
                          {"subject": "count:rel:child", "op": op, "value": k, "where": w}]
        for op in ("=", ">=", "<=", "!="):
            for k in (1, 2, 3):
                preds.append({"subject": "count", "op": op, "value": k})
        cfg = ref.RefConfig(single_rels=SINGLE, max_members=5)
        n, bad = 0, []
        for g, c in itertools.product(preds, preds):
            try:
                v, rv = _judge(g, c, cfg)
            except (ref.RefLimit, dc.DecisionError):
                continue
            n += 1
            if v.kind != rv.kind and v.kind != vd.V_UNKNOWN:
                bad.append((g, c, v.kind, rv.kind))
        print(f"\n인원·존재 술어 짝 {n}개: 기준 구현과 다름 {len(bad)}")
        self.assertGreater(n, 2000)
        self.assertEqual(bad, [])


def _clean_matches(expect) -> set:
    return {x["function"] for x in expect if x.get("verdict") == vd.V_MATCH and not x.get("warnings")}


def _corpus_bundles():
    for p in sorted(CASES.glob("*.json")):
        lay = json.loads(p.read_text(encoding="utf-8"))["layers"].get("ir")
        if not lay or lay.get("input") is None:
            continue
        many = isinstance(lay["input"], list)
        for i, (b, e) in enumerate(zip(lay["input"] if many else [lay["input"]], lay["expect"] if many else [lay["expect"]])):
            fns = _clean_matches(e)
            if fns:
                yield f"{p.stem}.{i}", b, fns


def _codes(bundle) -> dict:
    return {t["id"]: list(t["codes"]) for t in bundle.get("terms") or [] if t.get("codes")}


def _same_meaning(terms, a, b) -> bool:
    """규칙 수준 동등: 기준 구현의 점 공간(두 식의 상수 ±1, ⊥, 가구 목록)과 원자 참·거짓 조합에서 코드 의미가 같다."""
    ca, cb = cond_from_json(a), cond_from_json(b)
    space = ref.build_space([ca, cb], terms, ref.RefConfig(single_rels=SINGLE))
    atoms = sorted(set(ref._atoms(ca)) | set(ref._atoms(cb)))
    for hh in space.points:
        for bits in itertools.product((False, True), repeat=len(atoms)):
            env = dict(zip(atoms, bits))
            if ref.holds(ca, hh, "code", terms, env) != ref.holds(cb, hh, "code", terms, env):
                return False
    return True


def _verdicts(bundle) -> dict:
    return {x["function"]: x for x in pipeline.run(bundle)}


def _function_reference(bundle) -> list:
    """파이프라인이 판정한 함수마다(만든 지침·코드 식 그대로) 기준 구현의 판정. 함수 수준 동등(다른 규칙·진입점이 같은 영역을
    덮음, 특칙 충돌로 판정에서 뺀 영역, depends_on으로 정의역 밖)을 엔진과 따로 가린다."""
    seen = []
    eb, ev = vd.judge_bool, vd.judge_value

    def jb(judge, g, c, D=None, warnings=()):
        try:
            seen.append(ref.judge_bool(judge.terms, g, c, D, cfg=ref.RefConfig(single_rels=SINGLE)).kind)
        except ref.RefLimit:
            seen.append(None)
        return eb(judge, g, c, D, warnings)

    def jv(judge, g, c, *, term_eps=None, dep=None, D=None):
        try:
            seen.append(ref.judge_value(judge.terms, g, c, term_eps=term_eps, dep=dep,
                                        cfg=ref.RefConfig(single_rels=SINGLE)).kind)
        except ref.RefLimit:
            seen.append(None)
        return ev(judge, g, c, term_eps=term_eps, dep=dep, D=D)
    vd.judge_bool, vd.judge_value = jb, jv
    try:
        pipeline.run(bundle)
    finally:
        vd.judge_bool, vd.judge_value = eb, ev
    return seen


class CorpusMutationTest(unittest.TestCase):
    def test_corpus_mutation_score(self):
        st = collections.Counter()
        survived = []
        for name, bundle, fns in _corpus_bundles():
            terms = pipeline.load(bundle).terms
            base = _verdicts(bundle)
            st["bundles"] += 1
            for k, r in enumerate(bundle["rules"]):
                if r.get("side") != "code" or "when" not in r:
                    continue
                for op, mut, _ in M.mutants(r["when"], _codes(bundle)):
                    b2 = copy.deepcopy(bundle)
                    b2["rules"][k]["when"] = mut
                    try:
                        equal = _same_meaning(terms, r["when"], mut)
                    except ref.RefLimit:
                        st["ref_limit"] += 1
                        continue
                    try:
                        got = _verdicts(b2)
                    except Exception as e:     # 변이가 IR 형식을 깨면(예: 묶음 원자 밖의 not) 엔진이 거절한다
                        st["refused"] += 1
                        if equal:
                            self.fail(f"{name} {op}: 같은 의미의 변이를 엔진이 거절 {e}")
                        continue
                    if equal:
                        st["equivalent"] += 1
                        for f in fns:
                            self.assertEqual(got.get(f, {}).get("verdict"), base[f]["verdict"], (name, op, mut))
                        continue
                    hit = [f for f in fns if got.get(f, {}).get("verdict") != vd.V_MATCH or got[f].get("warnings")]
                    touched = [f for f in fns if _touches(r, f)]
                    if not touched:
                        st["other_function"] += 1      # 이 규칙은 경고 없는 일치 함수에 들지 않음
                        continue
                    if hit:
                        st["mutants"] += 1
                        st["killed"] += 1
                        continue
                    refs = _function_reference(b2)
                    if refs and all(k == vd.V_MATCH for k in refs):
                        st["equivalent_function"] += 1   # 규칙은 달라도 함수로는 같음(기준 구현 확인)
                        continue
                    st["mutants"] += 1
                    survived.append((name, r["id"], op, mut, refs))
        score = st["killed"] / st["mutants"] if st["mutants"] else 0
        print(f"\n변이 시험(코퍼스 IR 묶음 {st['bundles']}개): 변이 {st['mutants']}, 찾음 {st['killed']}({score:.3f}), "
              f"동등 {st['equivalent']}, 함수 수준 동등 {st['equivalent_function']}, 엔진 거절 {st['refused']}, 다른 함수 규칙 {st['other_function']}, 살아남음 {len(survived)}")
        for s in survived:
            print("  살아남음:", json.dumps(s, ensure_ascii=False))
        self.assertGreater(st["mutants"], 100)
        self.assertEqual(survived, [], "의미가 다른 변이인데 일치가 그대로")


def _touches(rule, function) -> bool:
    """규칙이 판정 함수(`용어=값@단계` 또는 `용어@단계`)의 효과를 내는지."""
    stage = (rule.get("context") or {}).get("stage")
    for t in rule.get("then") or []:
        name = f"{t.get('term')}={t.get('value')}@{stage}" if t.get("type") == "decide" else f"{t.get('term')}@{stage}"
        if name == function or function.startswith(f"{t.get('term')}=") and function.endswith(f"@{stage}"):
            return True
    return False


SQL_AGE = [(">= 64", "64세도 조사"), (">= 66", "65세 빠짐"), ("> 65", "65세 빠짐"), ("<= 65", "방향 반대"),
           ("< 65", "방향 반대"), ("= 65", "65세만"), ("<> 65", "65세만 빠짐")]
SQL_STAT = [("<> 'Y'", "적합 아닌 자에게 지급"), ("= 'N'", "부적합 자에게 지급")]
JAVA_AGE = [("age > 65", "65세 빠짐"), ("age >= 66", "65세 빠짐"), ("age >= 64", "64세 포함"), ("age <= 65", "방향 반대"),
            ("age != 65", "65세만 빠짐"), ("!(age >= 65)", "부정")]


class SourceMutationTest(unittest.TestCase):
    """소스 글자를 바꾼 변이를 1·2·3단계 전체로. 기준(바꾸기 전)은 모두 일치다."""

    def verdicts(self, inp):
        b, _ = e2e.build(inp)
        return {x["function"]: x["verdict"] for x in pipeline.run(b)}

    def test_sql_mutants_case32(self):
        base = ec._two_stage()
        self.assertEqual(set(self.verdicts(base).values()), {vd.V_MATCH})
        killed = []
        for new, why in SQL_AGE:
            got = self.verdicts(ec._two_stage(new))
            self.assertNotEqual(got["T:INV=Y@INVESTIGATE"], vd.V_MATCH, (new, why, got))
            killed.append(new)
        for new, why in SQL_STAT:
            inp = ec._two_stage()
            f = "mappers/ElderPayMapper.xml"
            inp["code"]["files"][f] = inp["code"]["files"][f].replace("INV_STAT = 'Y'", f"INV_STAT {new}")
            self.assertIn(f"INV_STAT {new}", inp["code"]["files"][f])
            got = self.verdicts(inp)
            self.assertNotEqual(got["T:PAY=Y@DECIDE"], vd.V_MATCH, (new, why, got))
            killed.append(new)
        print(f"\n변이 시험(소스, 사례 32 SQL): {len(killed)}/{len(SQL_AGE) + len(SQL_STAT)} 찾음")

    def test_java_mutants_case1(self):
        inp, _ = ec.c1()
        f = "server/ElderPayService.java"
        good = copy.deepcopy(inp)
        good["code"]["files"][f] = good["code"]["files"][f].replace("age > 65", "age >= 65")
        self.assertEqual(self.verdicts(good)["T:PAY=Y@DECIDE"], vd.V_MATCH)
        n = 0
        for new, why in JAVA_AGE:
            m = copy.deepcopy(good)
            m["code"]["files"][f] = m["code"]["files"][f].replace("age >= 65", new)
            got = self.verdicts(m)["T:PAY=Y@DECIDE"]
            self.assertNotEqual(got, vd.V_MATCH, (new, why))
            n += 1
        print(f"\n변이 시험(소스, 사례 1 Java): {n}/{len(JAVA_AGE)} 찾음")


if __name__ == "__main__":
    unittest.main()
