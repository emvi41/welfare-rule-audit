"""코퍼스 사례 시험(설계도 §13.2, §18 M0).

사례마다 층·통과 단계 표지가 있다. 끝난 단계의 층은 정답과 같아야 하고, 끝나지 않은 단계의 층은
엄격한 예상 실패다(예상 밖 통과는 실패). 엔진은 `rulekit.engine.corpus_runner.run(layer, input)`로 부른다.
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
EXPECT_KEYS = ("verdict", "subtype", "warnings", "counterexample", "value", "notes")


def load_cases():
    cases = []
    for p in sorted(CASES.glob("*.json")):
        cases.append((p.name, json.loads(p.read_text(encoding="utf-8"))))
    return cases


def done_stages():
    return set(json.loads(PROGRESS.read_text(encoding="utf-8"))["done"])


def check_result(test, expect, got):
    """정답 대조: 판정·하위 유형은 같아야 하고, 경고는 집합으로 같아야 한다. 확정 판정의 반례는 엔진이 다시 평가해 맞아야 한다."""
    test.assertEqual(got.get("verdict"), expect["verdict"])
    if "subtype" in expect:
        test.assertEqual(got.get("subtype"), expect["subtype"])
    test.assertEqual(sorted(got.get("warnings", [])), sorted(expect.get("warnings", [])))
    if "value" in expect:
        test.assertEqual(got.get("value"), expect["value"])
    if expect.get("counterexample") is not None:
        test.assertTrue(got.get("counterexample_ok"), "반례 재평가 실패")


def run_layer(test, case, layer):
    spec = case["layers"][layer]
    test.assertIsNotNone(spec["input"], "입력이 없다")
    test.assertIsNotNone(spec["expect"], "정답이 없다")
    from rulekit.engine import corpus_runner  # M1에서 생긴다
    got = corpus_runner.run(layer, spec["input"])
    expects = spec["expect"] if isinstance(spec["expect"], list) else [spec["expect"]]
    gots = got if isinstance(got, list) else [got]
    test.assertEqual(len(gots), len(expects))
    for e, g in zip(expects, gots):
        check_result(test, e, g)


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
                exp = spec["expect"]
                for e in (exp if isinstance(exp, list) else [exp] if exp else []):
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
            if spec["stage"] not in done:
                fn = unittest.expectedFailure(fn)
            setattr(CorpusCaseTest, f"test_case_{case['id']:03d}_{layer}", fn)


_install()

if __name__ == "__main__":
    unittest.main()
