"""Common codes from ssis-api (WiseMeta) and non-numeric values as sets (review M4)."""
import json
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from rulekit import api, compare as C, terms as T


class CodeTest(unittest.TestCase):
    def setUp(self):
        self.work = tempfile.mkdtemp()
        f = Path(self.work) / "codes.json"
        f.write_text(json.dumps({"list": [
            {"cdGrpId": "BSC_SPRT_GBN_CD", "cdVal": "01", "cdValNm": "생계급여"},
            {"cdGrpId": "BSC_SPRT_GBN_CD", "cdVal": "02", "cdValNm": "의료급여"},
            {"cdGrpId": "BSC_SPRT_GBN_CD", "cdVal": "03", "cdValNm": "주거급여"}]}, ensure_ascii=False), encoding="utf-8")
        r = api.terms_import(self.work, str(f), kind="code")
        self.assertEqual(r["imported"], 3)
        d = T.Dictionary.load(self.work)
        d.upsert_standard(name="기초보장구분코드", physical=["BSC_SPRT_GBN_CD"])
        d.save(self.work)
        self.d = T.Dictionary.load(self.work)
        self.tid = "STD:BSC_SPRT_GBN_CD"

    def cmp(self, g, c):
        return C.compare_atom(self.d, {"item": self.tid} | g, {"item": self.tid} | c, C.Snapshot([]))

    def test_code_value_read_by_meaning(self):
        diffs, unres, prov = self.cmp({"op": "=", "value": "생계급여"}, {"op": "=", "value": "01"})
        self.assertEqual((diffs, unres), ([], []))
        self.assertEqual(prov["code"]["codes"]["meanings"], {"01": "생계급여"})
        diffs, unres, _ = self.cmp({"op": "=", "value": "생계급여"}, {"op": "=", "value": "02"})
        self.assertEqual(diffs[0]["meaning"], {"02": "의료급여"})

    def test_unknown_code_is_not_guessed(self):
        diffs, unres, _ = self.cmp({"op": "=", "value": "교육급여"}, {"op": "=", "value": "04"})
        self.assertEqual(diffs, [])
        self.assertIn("공통코드 뜻 미확보", unres[0]["reason"])
        self.assertEqual(unres[0]["ref"]["group"], "BSC_SPRT_GBN_CD")

    def test_lists_are_sets(self):
        diffs, unres, _ = self.cmp({"op": "in", "value": ["의료급여", "생계급여"]},
                                   {"op": "in", "value": ["01", "02", "01"]})
        self.assertEqual((diffs, unres), ([], []))
        diffs, _, _ = self.cmp({"op": "in", "value": ["생계급여", "주거급여"]}, {"op": "in", "value": ["01", "02"]})
        self.assertEqual(diffs[0]["field"], "값")

    def test_list_against_single_value_is_for_a_person(self):
        diffs, unres, _ = self.cmp({"op": "in", "value": ["생계급여", "의료급여"]}, {"op": "=", "value": "01"})
        self.assertEqual(diffs, [])
        self.assertIn("값 목록", unres[0]["reason"])

    def test_codes_list_and_bad_map(self):
        self.assertEqual(api.codes_list(self.work)["groups"]["BSC_SPRT_GBN_CD"]["codes"], 3)
        self.assertEqual(api.codes_list(self.work, "bscSprtGbnCd")["codes"]["03"], "주거급여")
        f = Path(self.work) / "bad.json"
        f.write_text(json.dumps([{"x": 1, "cdValNm": "생계급여"}]), encoding="utf-8")
        with self.assertRaises(T.TermError):
            api.terms_import(self.work, str(f), kind="code")


class EffectTest(unittest.TestCase):
    """Review M4: a code rule is the negated branch only when the effect has two values."""
    def pair(self, gv, cv, d=None):
        from test_rule_checks import _Dict
        g = {"rule_id": "G-1", "atoms": [{"item": "STD:A", "op": "<=", "value": 100}], "effect": {"item": "STD:E", "value": gv}}
        c = {"rule_id": "C-1", "atoms": [{"item": "STD:A", "op": ">", "value": 100}], "effect": {"item": "STD:E", "value": cv}}
        return C.compare_pair(d or _Dict(), g, c, C.Snapshot([]))

    def test_two_valued_effects_negate(self):
        for gv, cv in ((True, False), ("충족", "미충족"), ("Y", "N")):
            p = self.pair(gv, cv)
            self.assertEqual((p["effect"], p["verdict"]), ("opposite", "일치"), (gv, cv))

    def test_third_value_is_not_a_negation(self):
        p = self.pair("지급", "지급정지")
        self.assertEqual((p["effect"], p["verdict"]), ("other_value", "다른 효과"))


if __name__ == "__main__":
    unittest.main()
