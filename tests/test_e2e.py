"""M3.5 수직 조각(`rulekit.engine.e2e`)의 단위 시험. 사례 1·32 자체는 코퍼스 시험(`e2e` 층)이 본다."""
import copy
import json
import unittest

from rulekit.engine import e2e, pipeline, schema
from rulekit.engine.ir import Atom, Not, Pred, cond_from_json
from tests.corpus import e2e_cases as ec


def _case1(body=None, sql=None, js=None):
    inp, _ = ec.c1()
    inp = copy.deepcopy(inp)
    if body is not None:
        inp["code"]["files"]["server/ElderPayService.java"] = ec.service("ElderPayService", "decide", body)
    if sql is not None:
        inp["code"]["files"]["mappers/ElderPayMapper.xml"] = ec.mapper("ElderPay", "decide", sql)
    if js is not None:
        inp["code"]["files"]["ui/ElderPay.js"] = js
    return inp


def _code_when(inp):
    b, st = e2e.build(inp)
    ws = [cond_from_json(r["when"]) for r in b["rules"] if r["side"] == "code"]
    return ws, st


UPD = '            commonDao.update("ElderPay.decide", param);'


class GuardTest(unittest.TestCase):
    def test_early_return_negates(self):
        body = ('        int age = Integer.parseInt(String.valueOf(param.get("age")));\n'
                '        if (age <= 65) {\n            return;\n        }\n' + UPD)
        (w,), _ = _code_when(_case1(body))
        self.assertEqual(w, Not(Pred("T:AGE", "self", "<=", 65)))

    def test_else_branch(self):
        body = ('        if (65 >= Integer.parseInt(String.valueOf(param.get("age")))) {\n'
                '            throw new IllegalStateException("x");\n        } else {\n' + UPD + '\n        }')
        (w,), _ = _code_when(_case1(body))
        self.assertEqual(w, Not(Pred("T:AGE", "self", "<=", 65)))     # 리터럴이 왼쪽이면 연산자를 뒤집는다

    def test_equals_both_sides(self):
        body = ('        if ("Y".equals(param.get("payYn")) && param.getString("age").equals("70")) {\n'
                + UPD + '\n        }')
        (w,), _ = _code_when(_case1(body))
        self.assertIn(Pred("T:PAY", "self", "=", "Y"), w.items)
        self.assertIn(Pred("T:AGE", "self", "=", "70"), w.items)

    def test_unknown_condition_is_position_atom(self):
        body = '        if (helper.check(param)) {\n' + UPD + '\n        }'
        (w,), st = _code_when(_case1(body))
        self.assertIsInstance(w, Atom)
        self.assertTrue(w.by_site)
        self.assertEqual(st["code"]["opaque"], 1)
        got = pipeline.run(e2e.build(_case1(body))[0])
        self.assertEqual(got[0]["verdict"], "판단 불가")

    def test_loop_is_unresolved_path(self):
        body = '        for (int i = 0; i < 2; i++) {\n' + UPD + '\n        }'
        ws, st = _code_when(_case1(body))
        self.assertEqual(ws, [])
        self.assertEqual(st["code"]["unresolved_paths"], 1)
        self.assertTrue(any("반복문" in x for x in st["code"]["unresolved"]))

    def test_screen_guard_composes(self):
        js = ('function onBtnDecideClick(e) {\n    var dm = app.lookup("dmAppl");\n'
              '    if (dm.getValue("age") < 65) {\n        return;\n    }\n    app.lookup("subDecide").send();\n}\n')
        inp = _case1(js=js)
        inp["profile"]["map_getters"].append("getValue")
        (w,), _ = _code_when(inp)
        self.assertIn(Not(Pred("T:AGE", "self", "<", 65)), w.items)      # 화면 guard
        self.assertIn(Pred("T:AGE", "self", ">", 65), w.items)           # 서버 guard

    def test_row_selection_and_sql_guard(self):
        sql = "UPDATE ELDER_APPL SET PAY_YN = 'Y' WHERE APPL_ID = #{applId} AND AGE >= 70 AND YEAR_CD = #{year}"
        (w,), _ = _code_when(_case1(sql=sql))
        self.assertIn(Pred("T:AGE", "self", ">=", 70), w.items)
        self.assertTrue(any(isinstance(x, Atom) for x in w.items))     # 용어가 없는 열은 버리지 않고 원자
        self.assertFalse(any("APPL_ID" in json.dumps(str(x)) for x in w.items))

    def test_bundle_conforms_to_contract(self):
        for n in (1, 32):
            inp, _ = ec.build(n)
            for x in inp if isinstance(inp, list) else [inp]:
                b, _ = e2e.build(x)
                self.assertEqual(schema.errors(b, schema.load("ir-1")), [])


class GuideCheckTest(unittest.TestCase):
    def _ledger(self, inp):
        return e2e.build(inp)[1]["guide_ledger"]

    def test_wrong_operator_goes_to_person(self):
        inp = _case1()
        inp["guide"]["answers"][0]["rules"][0]["when"]["op"] = ">"
        led = self._ledger(inp)
        self.assertEqual(led[1]["status"], "사람 확인")
        self.assertTrue(any("연산자" in r for r in led[1]["reasons"]))
        self.assertFalse([r for r in e2e.build(inp)[0]["rules"] if r["side"] == "guide"])

    def test_number_not_in_fragment(self):
        inp = _case1()
        inp["guide"]["answers"][0]["rules"][1]["when"]["value"] = 60
        self.assertTrue(any("수치 60" in r for r in self._ledger(inp)[1]["reasons"]))

    def test_code_meaning_must_be_in_fragment(self):
        inp, _ = ec.c32()
        inp = copy.deepcopy(inp[0])
        inp["guide"]["answers"][1]["rules"][0]["when"]["value"] = "N"
        led = self._ledger(inp)
        self.assertEqual(led[3]["status"], "사람 확인")
        self.assertTrue(any("뜻" in r for r in led[3]["reasons"]))

    def test_role_marker(self):
        inp = _case1()
        inp["guide"]["text"] = "1. 지급 대상\n가. 65세 이상인 노인에 한한다."
        inp["guide"]["answers"][0]["fragment"] = "가. 65세 이상인 노인에 한한다."
        inp["guide"]["answers"][0]["rules"] = inp["guide"]["answers"][0]["rules"][:1]     # GRANT만
        led = self._ledger(inp)
        self.assertTrue(any("REQUIRE" in r for r in led[1]["reasons"]))

    def test_marked_fragment_without_answer_stays_open(self):
        inp = _case1()
        inp["guide"]["text"] += "\n나. 소득이 100만원 이하인 자는 우선 지원한다."
        self.assertEqual(self._ledger(inp)[2]["status"], "open")

    def test_answer_for_missing_fragment_is_error(self):
        inp = _case1()
        inp["guide"]["answers"][0]["fragment"] = "없는 문장"
        with self.assertRaises(e2e.E2EError):
            e2e.build(inp)


class NameTest(unittest.TestCase):
    def test_norm_name(self):
        self.assertEqual(e2e.norm_name("APPL_ID"), e2e.norm_name("applId"))
        g = e2e.Glossary([{"id": "T:A", "domain": "int", "physical": ["X_Y"]},
                          {"id": "T:B", "domain": "int", "physical": ["XY"]}][:1])
        self.assertEqual(g.term_of("xY"), "T:A")
        with self.assertRaises(e2e.E2EError):
            e2e.Glossary([{"id": "T:A", "domain": "int", "physical": ["X_Y"]},
                          {"id": "T:B", "domain": "int", "physical": ["XY"]}])


if __name__ == "__main__":
    unittest.main()
