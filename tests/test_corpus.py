"""코퍼스 사례 시험(설계도 §13.2, §18 M0).

사례마다 층·통과 단계 표지가 있다. 입력·정답을 채운 층과 끝난 단계의 층은 정답과 같아야 하고, 끝나지 않은 단계의
빈 층은 엄격한 예상 실패다(예상 밖 통과는 실패). 엔진은 `rulekit.engine.corpus_runner.run(layer, input)`로 부른다.
"""
import json
import re
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
CASES = HERE / "corpus" / "cases"
PROGRESS = HERE / "corpus" / "progress.json"
DESIGN = HERE.parent / "docs" / "design.md"
LAYERS = ("ir", "code", "guideline", "align", "db", "e2e", "report")
STAGES = ("M0", "M1", "M1.5a", "M3.5", "M2", "M3", "M4", "M4.5", "M5", "M6", "M7", "M8", "M9", "M10", "M11")
EXPECT_KEYS = ("function", "verdict", "subtype", "warnings", "counterexample", "value", "excluded", "notes")


def load_cases():
    cases = []
    for p in sorted(CASES.glob("*.json")):
        cases.append((p.name, json.loads(p.read_text(encoding="utf-8"))))
    return cases


def done_stages():
    return set(json.loads(PROGRESS.read_text(encoding="utf-8"))["done"])


def flat_expects(exp):
    """정답 목록을 펼친다: 사례 하나(객체), 함수별 목록, 변형별 목록의 목록."""
    if exp is None:
        return []
    if isinstance(exp, dict):
        return [exp]
    out = []
    for e in exp:
        out.extend(flat_expects(e))
    return out


def _cx_match(want: dict, cx: dict) -> bool:
    if "what" in want and cx.get("what") != want["what"]:
        return False
    if "entry" in want and cx.get("entry") != want["entry"]:
        return False
    members = cx["household"]["members"]
    if "members" in want and len(members) != want["members"]:
        return False
    for t, v in (want.get("self") or {}).items():
        if members[0]["values"].get(t, "없음") != v:
            return False
    return True


def check_result(test, expect, got):
    """정답 대조: 판정은 같고, 하위 유형·제외 사유·근거 메모는 정답에 적은 것이 다 있어야 하고, 경고는 집합으로 같다.
    확정 판정의 반례는 엔진이 구체 가구로 다시 평가해 맞아야 하고, 정답에 적은 반례 모양(무엇·진입점·가구원 수·본인 값)이
    반례 중 하나와 맞아야 한다."""
    name = got.get("function")
    test.assertEqual(got.get("verdict"), expect["verdict"], name)
    if "subtype" in expect:
        want = expect["subtype"] if isinstance(expect["subtype"], list) else [expect["subtype"]]
        for w in want:
            test.assertIn(w, got.get("subtypes", []), name)
    test.assertEqual(sorted(got.get("warnings", [])), sorted(expect.get("warnings", [])), name)
    if "value" in expect:
        test.assertEqual(got.get("value"), expect["value"], name)
    for x in expect.get("excluded", []):
        test.assertIn(x, got.get("excluded", []), name)
    for x in expect.get("notes", []):
        test.assertTrue(any(x in n for n in got.get("notes", [])), f"{name}: 근거 메모 {x!r} 없음")
    cx = expect.get("counterexample")
    if cx is not None:
        test.assertTrue(got.get("counterexample_ok"), f"{name}: 반례 재평가 실패")
        if isinstance(cx, dict):
            test.assertTrue(any(_cx_match(cx, g) for g in got.get("counterexamples", [])),
                            f"{name}: 반례 모양 {cx} 없음")


def compare(test, expect, got):
    if isinstance(expect, list) and expect and isinstance(expect[0], list):      # 변형별
        test.assertIsInstance(got, list)
        test.assertEqual(len(got), len(expect))
        for e, g in zip(expect, got):
            compare(test, e, g)
        return
    expects = expect if isinstance(expect, list) else [expect]
    gots = got if isinstance(got, list) else [got]
    if all("function" in e for e in expects):
        by = {g.get("function"): g for g in gots}
        test.assertEqual(sorted(by), sorted(e["function"] for e in expects), "결정 함수 목록")
        for e in expects:
            check_result(test, e, by[e["function"]])
        return
    test.assertEqual(len(gots), len(expects))
    for e, g in zip(expects, gots):
        check_result(test, e, g)


def run_layer(test, case, layer):
    spec = case["layers"][layer]
    test.assertIsNotNone(spec["input"], "입력이 없다")
    test.assertIsNotNone(spec["expect"], "정답이 없다")
    from rulekit.engine import corpus_runner
    got = corpus_runner.run(layer, spec["input"])
    compare(test, spec["expect"], got)


class CorpusFormatTest(unittest.TestCase):
    def test_numbers_are_contiguous(self):
        ids = [c["id"] for _, c in load_cases()]
        self.assertEqual(ids, list(range(1, len(ids) + 1)))
        for name, c in load_cases():
            self.assertEqual(name, f"{c['id']:03d}.json")

    def test_layers_and_stages(self):
        for _, c in load_cases():
            self.assertTrue(c["layers"], c["id"])
            for layer, spec in c["layers"].items():
                self.assertIn(layer, LAYERS, c["id"])
                self.assertIn(spec["stage"], STAGES, c["id"])
                self.assertEqual(set(spec), {"stage", "input", "expect"}, c["id"])
                for e in flat_expects(spec["expect"]):
                    self.assertIn("verdict", e, c["id"])
                    self.assertLessEqual(set(e), set(EXPECT_KEYS), c["id"])

    def test_progress_stages_known(self):
        self.assertLessEqual(done_stages(), set(STAGES))

    def test_spec_matches_design(self):
        if not DESIGN.exists():
            self.skipTest("설계도가 없는 설치(반입본)")
        text = DESIGN.read_text(encoding="utf-8")
        seg = text[text.index("### 13.2"):text.index("### 13.3")]
        design = {int(m.group(1)): m.group(2) for m in re.finditer(r"^(\d+)\. (.*)$", seg, re.M)}
        cases = {c["id"]: c["spec"] for _, c in load_cases()}
        self.assertEqual(sorted(design), sorted(cases))
        for n in cases:
            self.assertEqual(cases[n], design[n], n)


class CorpusBuilderTest(unittest.TestCase):
    """사례 JSON의 IR층이 만드는 스크립트(corpus/ir_cases.py)의 결과와 같아야 한다(손으로 고친 JSON 방지)."""

    def test_ir_cases_match_builder(self):
        try:
            from tests.corpus import ir_cases
        except ImportError:
            self.skipTest("만드는 스크립트가 없는 설치(반입본)")
        cases = dict((c["id"], c) for _, c in load_cases())
        for n in sorted(ir_cases.CASE_FNS):
            inp, exp = ir_cases.build(n)
            lay = cases[n]["layers"]["ir"]
            self.assertEqual(lay["input"], inp, n)
            self.assertEqual(lay["expect"], exp, n)

    def test_db_cases_match_builder(self):
        try:
            from tests.corpus import db_cases
        except ImportError:
            self.skipTest("만드는 스크립트가 없는 설치(반입본)")
        cases = dict((c["id"], c) for _, c in load_cases())
        for n in sorted(db_cases.CASE_FNS):
            inp, exp = db_cases.build(n)
            lay = cases[n]["layers"]["db"]
            self.assertEqual(lay["input"], inp, n)
            self.assertEqual(lay["expect"], exp, n)

    def test_e2e_cases_match_builder(self):
        try:
            from tests.corpus import e2e_cases
        except ImportError:
            self.skipTest("만드는 스크립트가 없는 설치(반입본)")
        cases = dict((c["id"], c) for _, c in load_cases())
        for n in sorted(e2e_cases.CASE_FNS):
            inp, exp = e2e_cases.build(n)
            lay = cases[n]["layers"]["e2e"]
            self.assertEqual(lay["input"], inp, n)
            self.assertEqual(lay["expect"], exp, n)

    def test_align_cases_match_builder(self):
        try:
            from tests.corpus import align_cases
        except ImportError:
            self.skipTest("만드는 스크립트가 없는 설치(반입본)")
        cases = dict((c["id"], c) for _, c in load_cases())
        for n in sorted(align_cases.CASE_FNS):
            inp, exp = align_cases.build(n)
            lay = cases[n]["layers"]["align"]
            self.assertEqual(lay["input"], inp, n)
            self.assertEqual(lay["expect"], exp, n)

    def test_guide_cases_match_builder(self):
        try:
            from tests.corpus import guide_cases
        except ImportError:
            self.skipTest("만드는 스크립트가 없는 설치(반입본)")
        cases = dict((c["id"], c) for _, c in load_cases())
        for n in sorted(guide_cases.CASE_FNS):
            inp, exp = guide_cases.build(n)
            lay = cases[n]["layers"]["guideline"]
            self.assertEqual(lay["input"], inp, n)
            self.assertEqual(lay["expect"], exp, n)

    def test_code_cases_match_builder(self):
        try:
            from tests.corpus import code_cases
        except ImportError:
            self.skipTest("만드는 스크립트가 없는 설치(반입본)")
        cases = dict((c["id"], c) for _, c in load_cases())
        for n in sorted(code_cases.CASE_FNS):
            inp, exp = code_cases.build(n)
            lay = cases[n]["layers"]["code"]
            self.assertEqual(lay["input"], inp, n)
            self.assertEqual(lay["expect"], exp, n)


    def test_code_m4_cases_match_builder(self):
        try:
            from tests.corpus import code_m4_cases
        except ImportError:
            self.skipTest("만드는 스크립트가 없는 설치(반입본)")
        cases = dict((c["id"], c) for _, c in load_cases())
        for n in sorted(code_m4_cases.CASE_FNS):
            inp, exp = code_m4_cases.build(n)
            lay = cases[n]["layers"]["code"]
            self.assertEqual(lay["input"], inp, n)
            self.assertEqual(lay["expect"], exp, n)

    def test_report_cases_match_builder(self):
        try:
            from tests.corpus import report_cases
        except ImportError:
            self.skipTest("만드는 스크립트가 없는 설치(반입본)")
        cases = dict((c["id"], c) for _, c in load_cases())
        for n in sorted(report_cases.CASE_FNS):
            inp, exp = report_cases.build(n)
            lay = cases[n]["layers"]["report"]
            self.assertEqual(lay["input"], inp, n)
            self.assertEqual(lay["expect"], exp, n)


class CorpusCaseTest(unittest.TestCase):
    """사례·층마다 시험 하나. 이름: test_case_NNN_<layer>."""


def _make(case, layer):
    def test(self):
        run_layer(self, case, layer)
    return test


def _install():
    done = done_stages()
    for _, case in load_cases():
        for layer, spec in case["layers"].items():
            fn = _make(case, layer)
            fn.__doc__ = f"{case['id']} [{layer} {spec['stage']}] {case['spec'][:60]}"
            filled = spec["input"] is not None and spec["expect"] is not None
            if spec["stage"] not in done and not filled:
                fn = unittest.expectedFailure(fn)
            setattr(CorpusCaseTest, f"test_case_{case['id']:03d}_{layer}", fn)


_install()

if __name__ == "__main__":
    unittest.main()
