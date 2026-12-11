"""M1-f: 판정 기본기(설계도 §10.0.6~10.0.7, §10.4). 상하한 근사, 3값 판정, 판정 이름·경고."""
import unittest

from rulekit.engine import verdict as vd
from rulekit.engine.ir import TermDef, cond_from_json

TERMS = {"T:AGE": TermDef("T:AGE", "int"), "T:INC": TermDef("T:INC", "money", nullable=True)}


def c(d):
    return cond_from_json(d)


AGE65 = {"term": "T:AGE", "subject": "self", "op": ">=", "value": 65}
FLAG = {"opaque": True, "kind": "unknown", "text": "f == 'Y'", "site": "A.java:1"}


def guide(cond):
    b = vd.Bound.of("guide", c(cond))
    return vd.GuideBool(b, b, False, False)


def code(cond, entry="E1"):
    return vd.CodeBool((vd.Entry(entry, vd.Bound.of("code", c(cond))),))


class Bounds(unittest.TestCase):
    def test_opaque_lo_hi(self):
        j = vd.Judge(TERMS)
        b = vd.Bound.of("code", c({"and": [AGE65, FLAG]}))
        self.assertTrue(j.space.is_empty(j.region(b, "lo")))                # 어느 조합에서나 참인 곳 없음
        self.assertFalse(j.space.is_empty(j.region(b, "hi")))
        b = vd.Bound.of("code", c({"or": [AGE65, FLAG]}))
        self.assertFalse(j.space.is_empty(j.region(b, "lo")))               # 65세 이상은 늘 참

    def test_neg_swaps(self):
        b = vd.Bound("guide", c(AGE65), c({"term": "T:AGE", "subject": "self", "op": ">=", "value": 60}))
        n = b.neg()
        self.assertEqual(n.lo.key(), c({"not": {"term": "T:AGE", "subject": "self", "op": ">=", "value": 60}}).key())

    def test_atom_limit_is_unknown(self):
        j = vd.Judge(TERMS, vd.JudgeConfig(max_atoms=1))
        f2 = dict(FLAG, site="A.java:2")
        v = vd.judge_bool(j, guide(AGE65), code({"and": [AGE65, FLAG, f2]}))
        self.assertEqual(v.kind, vd.V_UNKNOWN)
        self.assertIn(vd.R_LIMIT, v.reasons)


class Table(unittest.TestCase):
    def test_first_rows(self):
        j = vd.Judge(TERMS)
        self.assertEqual(vd.judge_bool(j, guide(AGE65), vd.CodeBool(())).kind, vd.V_NARROW)    # 하한 있음
        b = vd.Bound.of("guide", c(AGE65))
        g = vd.GuideBool(vd.Bound.of("guide", c(False)), b, no_lower=True, open_upper=False)
        self.assertEqual(vd.judge_bool(j, g, vd.CodeBool(())).kind, vd.V_NO_EFFECT)
        self.assertEqual(vd.judge_bool(j, guide(AGE65), code(AGE65)).kind, vd.V_MATCH)

    def test_guide_open(self):
        j = vd.Judge(TERMS)
        b = vd.Bound.of("guide", c(AGE65))
        g = vd.GuideBool(b, vd.Bound.of("guide", c(True)), no_lower=True, open_upper=True)
        self.assertEqual(vd.judge_bool(j, g, code(AGE65)).kind, vd.V_GUIDE_OPEN)

    def test_label_and_json(self):
        v = vd.Verdict(vd.V_LOWER_OK, excluded=["특칙 충돌"])
        self.assertEqual(v.label, "제외 영역 밖에서 " + vd.V_LOWER_OK)
        self.assertEqual(v.to_json()["excluded"], ["특칙 충돌"])
        self.assertFalse(vd.Verdict(vd.V_MATCH, warnings=[vd.W_JOINT]).counted_as_match)
        self.assertTrue(vd.Verdict(vd.V_MATCH).counted_as_match)


class Values(unittest.TestCase):
    def test_same_value(self):
        self.assertTrue(vd.same_value(100, 100.4, 0.5))
        self.assertFalse(vd.same_value(100, 101, 0.5))
        self.assertIsNone(vd.same_value({"f": "a*b"}, {"f": "b*a"}))       # 산식 비교는 §10.2 3-6
        self.assertTrue(vd.same_value("Y", "Y"))


if __name__ == "__main__":
    unittest.main()
