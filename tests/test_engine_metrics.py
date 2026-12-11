"""측정 틀(§18 M0-c) 시험."""
import unittest

from rulekit.engine import metrics


class SummarizeTest(unittest.TestCase):
    def test_warned_match_counted_apart(self):
        s = metrics.summarize([
            {"verdict": "일치"},
            {"verdict": "일치", "warnings": ["상태 이탈 순서 전제"]},
            {"verdict": "넓음"},
            {"verdict": "판단 불가", "subtype": "상태 쓰기 순서 의존"},
        ])
        self.assertEqual(s["total"], 4)
        self.assertEqual((s["match_clean"], s["match_warned"]), (1, 1))
        self.assertEqual(s["by_verdict"]["일치"], 2)
        self.assertEqual(s["by_subtype"], {"판단 불가/상태 쓰기 순서 의존": 1})
        self.assertEqual(s["by_warning"], {"상태 이탈 순서 전제": 1})


class DifferentialTest(unittest.TestCase):
    def test_kinds(self):
        allowed = frozenset({"미분류 조건 의존"})
        d = metrics.differential([
            (1, {"verdict": "일치"}, {"verdict": "일치"}),
            (2, {"verdict": "판단 불가", "subtype": "미분류 조건 의존"}, {"verdict": "넓음"}),
            (3, {"verdict": "판단 불가", "subtype": "계산 상한"}, {"verdict": "넓음"}),
            (4, {"verdict": "일치"}, {"verdict": "좁음"}),
        ], allowed)
        self.assertEqual((d["agree"], d["precision_loss"], d["mismatch"]), (1, 1, 2))
        self.assertEqual([m["case"] for m in d["mismatches"]], [3, 4])


class StartConditionTest(unittest.TestCase):
    def test_approximate_match_needs_warning(self):
        bad = metrics.unwarned_approximate_matches([
            {"verdict": "일치", "approximations": ["폐쇄 세계"]},
            {"verdict": "일치", "approximations": ["폐쇄 세계"], "warnings": ["폐쇄 세계 전제"]},
            {"verdict": "일치"},
        ])
        self.assertEqual(len(bad), 1)


if __name__ == "__main__":
    unittest.main()
