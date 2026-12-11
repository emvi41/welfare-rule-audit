"""지침 → IR(M6, `rulekit.engine.guidepath`) 단위 시험. 사례 단위 정답은 코퍼스 지침층(tests/corpus/guide_cases.py)."""
from __future__ import annotations

import unittest

from rulekit.engine import guidepath as gp
from rulekit.engine.guidepath import check, markers, plan, segment
from rulekit.engine.guidepath.base import GuideError
from tests.corpus.guide_cases import AGE65, G, INC, P, R, SET, both, doc, fill


def ledger(data):
    return gp.run(data)[-1]["value"]


class MarkerTest(unittest.TestCase):
    def test_default_prohibition_and_risk(self):
        ms = markers.MarkerSet()
        m = ms.find("의료급여 수급자는 지원하지 아니한다.")
        self.assertTrue(ms.is_fill(m) and ms.is_risk(m))

    def test_enumeration_is_fill_not_risk(self):
        ms = markers.MarkerSet()
        m = ms.find("다음 각 호의 어느 하나에 해당하는 자")
        self.assertTrue(ms.is_fill(m))
        self.assertFalse(ms.is_risk(m))

    def test_profile_replaces_word_set(self):
        ms = markers.MarkerSet({"words": {"prohibition": ["불가하다"]}})
        self.assertTrue(ms.is_risk(ms.find("신청은 불가하다.")))
        self.assertFalse(ms.is_risk(ms.find("의료급여 수급자는 지원하지 아니한다.")))

    def test_bad_profile(self):
        with self.assertRaises(GuideError):
            markers.MarkerSet({"words": {"x": ["("]}})


class SegmentTest(unittest.TestCase):
    def test_outline_section_and_drop(self):
        ms = markers.MarkerSet()
        frs = segment.fragments(doc("D1", "1. 대상\n가. 65세 이상인 노인을 지급 대상으로 한다.\n나. 다만, 시설 입소자는 제외한다.\n- 12 -"), ms)
        by = {f.seq: f for f in frs}
        self.assertEqual(by["D1#2"].outline, ("1. 대상", "가. 65세 이상인 노인을 지급 대상으로 한다."))
        self.assertEqual(by["D1#2"].section, ("1. 대상",))
        self.assertEqual(by["D1#3"].section, ("1. 대상",))
        self.assertEqual([f.status for f in frs if f.status == "뺌"], ["뺌"])

    def test_document_needs_text(self):
        with self.assertRaises(GuideError):
            segment.fragments({"id": "D1"}, markers.MarkerSet())


class PlanTest(unittest.TestCase):
    def test_batches(self):
        ms = markers.MarkerSet()
        text = "\n\n".join(["지급 대상은 신청자 전원이다."] + [f"{65 + i}세 이상인 노인에게 지급한다." for i in range(6)])
        frs = segment.fragments(doc("D1", text), ms)
        p = plan.make(frs, {"batch": 3})
        self.assertEqual(p["screen"], [["D1#1"]])
        self.assertEqual(p["fill-1"], [["D1#2", "D1#3", "D1#4"], ["D1#5", "D1#6", "D1#7"]])
        self.assertEqual(p["fill-2"], [["D1#7", "D1#6"], ["D1#5", "D1#4"], ["D1#3", "D1#2"]])


class LinkTest(unittest.TestCase):
    T = "1. 대상\n가. 65세 이상인 노인에게 지급한다.\n나. 다만, 시설 입소자는 그러하지 아니하다."

    def test_exception_parent_in_sibling(self):
        a, b = self.T.split("\n")[1:]
        v = ledger(G([doc("D1", self.T)], ["T:AGE", "T:FAC"],
                     both(a, [R("GRANT", AGE65)]) + both(b, [R("EXCEPTION", P("T:FAC", "=", "Y"))]),
                     select=[{"fragment": "1. 대상", "class": "안내"}]))
        self.assertEqual(v["규칙"]["D1#3"], ["D1#3.r1 EXCEPTION T:PAY=Y 예외:D1#2.r1"])

    def test_exception_parent_ambiguous(self):
        t = "가. 65세 이상인 노인에게 지급하고, 70세 이상인 노인에게도 지급한다.\n나. 다만, 시설 입소자는 그러하지 아니하다."
        a, b = t.split("\n")
        v = ledger(G([doc("D1", t)], ["T:AGE", "T:FAC"],
                     both(a, [R("GRANT", AGE65), R("GRANT", P("T:AGE", ">=", 70))])
                     + both(b, [R("EXCEPTION", P("T:FAC", "=", "Y"))])))
        self.assertEqual(v["상태"]["D1#2"], "사람 확인")
        self.assertIn("예외 부모 후보가 여럿(2)", v["사유"]["D1#2"])

    def test_link_answer_picks_parent_and_rounds_must_agree(self):
        t = "가. 65세 이상인 노인에게 지급하고, 70세 이상인 노인에게도 지급한다.\n나. 다만, 시설 입소자는 그러하지 아니하다."
        a, b = t.split("\n")
        base = both(a, [R("GRANT", AGE65), R("GRANT", P("T:AGE", ">=", 70))]) + both(b, [R("EXCEPTION", P("T:FAC", "=", "Y"))])
        same = [{"fragment": b, "rule": 1, "exception_of": [{"fragment": a, "rule": 1}]}]
        v = ledger(G([doc("D1", t)], ["T:AGE", "T:FAC"], base, links=same))
        self.assertEqual(v["규칙"]["D1#2"], ["D1#2.r1 EXCEPTION T:PAY=Y 예외:D1#1.r1"])
        split = [{"fragment": b, "round": 1, "rule": 1, "exception_of": [{"fragment": a, "rule": 1}]},
                 {"fragment": b, "round": 2, "rule": 1, "exception_of": [{"fragment": a, "rule": 2}]}]
        v = ledger(G([doc("D1", t)], ["T:AGE", "T:FAC"], base, links=split))
        self.assertEqual(v["사유"]["D1#2"], ["두 회차 연결 다름"])

    def test_parent_falls_out_then_child_falls_out(self):
        t = "가. 65세 이상인 노인에게 지급한다.\n나. 다만, 시설 입소자는 그러하지 아니하다."
        a, b = t.split("\n")
        v = ledger(G([doc("D1", t)], ["T:AGE", "T:FAC"],
                     [fill(a, [R("GRANT", AGE65)])] + both(b, [R("EXCEPTION", P("T:FAC", "=", "Y"))])))
        self.assertEqual(v["상태"], {"D1#1": "drafted", "D1#2": "사람 확인"})
        self.assertEqual(v["사유"]["D1#2"], ["예외 부모를 찾지 못함"])

    def test_same_doc_conflicting_values_are_contradiction(self):
        t = "가. 지급액은 월 800,000원으로 한다.\n나. 지급액은 월 820,556원으로 한다."
        a, b = t.split("\n")
        v = ledger(G([doc("D1", t)], ["T:AMT"], both(a, [SET("T:AMT", 800000)]) + both(b, [SET("T:AMT", 820556)])))
        self.assertEqual(v["모순 후보"], [["D1#1.r1", "D1#2.r1"]])

    def test_depends_on_needs_one_eligibility(self):
        t = ("가. 65세 이상인 노인을 지급 대상으로 한다.\n나. 65세 이상인 노인을 조사 대상으로 한다.\n"
             "다. 지급액은 월 820,556원으로 한다.")
        a, b, c = t.split("\n")
        fills = (both(a, [R("GRANT", AGE65, stage="PAY")]) + both(b, [R("GRANT", AGE65, term="T:INV", stage="PAY")])
                 + both(c, [SET("T:AMT", 820556)]))
        v = ledger(G([doc("D1", t)], ["T:AGE", "T:AMT", "T:INV"], fills))
        self.assertEqual(v["사유"]["D1#3"], ["값 규칙의 자격 효과 후보가 여럿(T:INV, T:PAY)"])
        pick = [{"fragment": c, "rule": 1, "depends_on": {"term": "T:PAY", "kind": "ELIGIBILITY"}}]
        v = ledger(G([doc("D1", t)], ["T:AGE", "T:AMT", "T:INV"], fills, links=pick))
        self.assertEqual(v["규칙"]["D1#3"], ["D1#3.r1 SET T:AMT=820556 기댐:T:PAY"])

    def test_extends_needs_confirmed_group(self):
        t = ("다음 각 호의 어느 하나에 해당하는 자에게 지급한다: 기초생활수급자\n\n"
             "한부모가족도 포함한다.")
        a, b = t.split("\n\n")
        fills = [fill(a, [R("GRANT", P("T:BAS", "=", "Y"), closed_group="A")])] + \
            both(b, [R("GRANT", P("T:SGL", "=", "Y"))])
        link = [{"fragment": b, "rule": 1, "extends": "D1#1:A"}]
        v = ledger(G([doc("D1", t)], ["T:BAS", "T:SGL"], fills, links=link))
        self.assertIn("extends는 확인된 closed_group을 가리키는 GRANT에만 있음(D1#1:A)", v["사유"]["D1#2"])
        conf = [{"fragment": a, "kind": "closed_group", "label": "A"}]
        v = ledger(G([doc("D1", t)], ["T:BAS", "T:SGL"], fills, links=link, confirmations=conf))
        self.assertEqual(v["상태"], {"D1#1": "closed", "D1#2": "closed"})


class CheckTest(unittest.TestCase):
    def test_same_function_when_written_differently(self):
        terms = check.Terms([{"id": "T:AGE", "domain": "int"}, {"id": "T:PAY", "domain": "code", "codes": ["Y", "N"]}])
        a = [R("GRANT", P("T:AGE", "between", [65, 70]))]
        b = [R("GRANT", {"or": [{"and": [P("T:AGE", ">=", 65), P("T:AGE", "<=", 68)]},
                                {"and": [P("T:AGE", ">", 68), P("T:AGE", "<=", 70)]}]})]
        self.assertEqual(check.compare_rounds(a, b, terms), [])
        c = [R("GRANT", P("T:AGE", "between", [65, 71]))]
        self.assertEqual(check.compare_rounds(a, c, terms), ["지역 결정 함수 다름"])

    def test_tool_fields_refused(self):
        t = "65세 이상인 노인에게 지급한다."
        v = ledger(G([doc("D1", t)], ["T:AGE"], both(t, [dict(R("GRANT", AGE65), id="x")])))
        self.assertEqual(v["사유"]["D1#1"], ["1회차: 규칙 1: id는 도구가 다는 칸"])

    def test_temp_term_span(self):
        t = "65세 이상인 노인 중 섬 지역 거주자에게 지급한다."
        tmp = {"id": "tmp:섬", "domain": "code", "codes": ["Y", "N"], "span": "섬 지역 거주자"}
        rules = [R("GRANT", {"and": [AGE65, P("tmp:섬", "=", "Y")]})]
        ok = [fill(t, rules, temp_terms=[tmp]), fill(t, rules, 2, temp_terms=[tmp])]
        self.assertEqual(ledger(G([doc("D1", t)], ["T:AGE"], ok))["상태"], {"D1#1": "closed"})
        bad = dict(tmp, span="도서 지역")
        v = ledger(G([doc("D1", t)], ["T:AGE"], [fill(t, rules, temp_terms=[bad]), fill(t, rules, 2, temp_terms=[bad])]))
        self.assertIn("1회차: 임시 용어 tmp:섬: 조각 글 구간이 아님", v["사유"]["D1#1"])

    def test_human_review_picks_round(self):
        t = "의료급여 수급자는 지원하지 아니한다."
        x = [R("EXCLUDE", P("T:MED", "=", "Y"))]
        y = [R("EXCLUDE", P("T:MED", "=", "Y"), stage="PAY")]
        conf = [{"fragment": t, "kind": "review", "round": 2, "by": "검토자"}]
        v = ledger(G([doc("D1", t)], ["T:MED"], [fill(t, x), fill(t, y, 2)], confirmations=conf))
        self.assertEqual(v["상태"], {"D1#1": "closed"})
        self.assertEqual(gp.build(G([doc("D1", t)], ["T:MED"], [fill(t, x), fill(t, y, 2)],
                                    confirmations=conf))["rules"][0]["context"]["stage"], "PAY")


class InputTest(unittest.TestCase):
    def test_answer_for_missing_fragment(self):
        with self.assertRaises(GuideError):
            gp.run(G([doc("D1", "65세 이상인 노인에게 지급한다.")], ["T:AGE"], [fill("70세 이상", [R("GRANT", AGE65)])]))

    def test_format_and_duplicate_docs(self):
        with self.assertRaises(GuideError):
            gp.run({"format": "x"})
        d = G([doc("D1", "가"), doc("D1", "나")], [], [])
        with self.assertRaises(GuideError):
            gp.run(d)

    def test_screen_needs_answer(self):
        v = ledger(G([doc("D1", "지급 대상은 신청자 전원이다.")], [], []))
        self.assertEqual(v["사유"], {"D1#1": ["선별 답 없음"]})

    def test_rules_carry_evidence(self):
        t = "소득인정액이 100만원 이하인 경우에 한하여 지급한다."
        res = gp.build(G([doc("D1", t)], ["T:INC"], both(t, [R("REQUIRE", INC)])))
        ev = res["rules"][0]["evidence"]
        self.assertEqual((ev["doc"], ev["seq"], ev["quote"]), ("D1", "D1#1", t))


if __name__ == "__main__":
    unittest.main()


TID = "D1#p1.t1"
_HEAD = "1. 선정기준액\n소득인정액이 아래 표의 기준액 이하인 가구에 지급한다."


def _grid(conf2=0.99, cells_drop=False, size2="2인"):
    cells = [{"row": 0, "col": 0, "text": "가구원수", "header": True, "conf": 1.0},
             {"row": 0, "col": 1, "text": "기준액", "header": True, "conf": 1.0},
             {"row": 1, "col": 0, "text": "1인", "conf": 0.99}, {"row": 1, "col": 1, "text": "100만원", "conf": 0.99},
             {"row": 2, "col": 0, "text": size2, "conf": 0.99}, {"row": 2, "col": 1, "text": "150만원", "conf": conf2}]
    if cells_drop:
        cells.pop()
    return {"rows": 3, "cols": 2, "header_rows": 1, "cells": cells}


def _table_input(tans=True, confirm=False, **grid):
    d = doc("D1", _HEAD + "\n\n가구원수 | 기준액\n1인 | 100만원\n2인 | 150만원")
    d["pages"][0]["tables"] = [_grid(**grid)]
    d["pages"][0]["lines"] = [{"text": t, "table": 0} for t in ("가구원수 | 기준액", "1인 | 100만원", "2인 | 150만원")]
    rule = R("GRANT", {"term": "T:HINC", "subject": "household", "op": "<=", "ref": TID})
    g = G([d], ["T:HINC", "T:SIZE", "T:BASE", "T:PAY"], both(_HEAD, [rule]),
          confirmations=[{"kind": "table", "table": TID}] if confirm else ())
    if tans:
        g["answers"]["tables"] = [{"table": TID, "keys": [{"term": "T:SIZE", "col": 0}],
                                   "value": {"term": "T:BASE", "col": 1}}]
    return g


class TableTest(unittest.TestCase):
    """1-5: 표 칸 격자 → 값 표, 규칙 ref에 붙임, 칸 수·신뢰도 검사."""

    def test_table_builds_and_attaches(self):
        r = gp.build(_table_input())
        self.assertEqual(r["tables"][TID]["rows"], [[1, 1000000], [2, 1500000]])
        self.assertEqual([x["id"] for x in r["rules"]], ["D1#1.r1"])
        self.assertEqual(r["rules"][0]["values"][TID]["value"], "T:BASE")
        self.assertTrue(all(f.status == "closed" for f in r["fragments"]))
        self.assertEqual([f.klass for f in r["fragments"][1:]], ["값 표"] * 3)

    def test_low_confidence_needs_confirmation(self):
        r = gp.build(_table_input(conf2=0.5))
        self.assertEqual({f.status for f in r["fragments"]}, {"사람 확인"})
        self.assertIn("신뢰도 0.50", " ".join(r["fragments"][0].reasons))
        r = gp.build(_table_input(conf2=0.5, confirm=True))
        self.assertEqual({f.status for f in r["fragments"]}, {"closed"})

    def test_cell_count_mismatch(self):
        r = gp.build(_table_input(cells_drop=True))
        self.assertNotIn(TID, r["tables"])
        self.assertIn("표 칸 수가 원문과 다름", " ".join(r["fragments"][1].reasons))
        self.assertEqual(r["fragments"][1].status, "사람 확인")
        self.assertNotEqual(r["fragments"][0].status, "closed")

    def test_unreadable_key(self):
        r = gp.build(_table_input(size2="두 사람"))
        self.assertIn("수를 읽지 못함", " ".join(r["fragments"][1].reasons))

    def test_missing_answer_stays_open(self):
        r = gp.build(_table_input(tans=False))
        self.assertEqual([f.status for f in r["fragments"][1:]], ["open"] * 3)
        self.assertIn("검증되지 않음", " ".join(r["fragments"][0].reasons))

    def test_answer_cannot_supply_values(self):
        g = _table_input()
        for a in g["answers"]["fill"]:
            a["rules"][0]["values"] = {TID: {"keys": ["T:SIZE"], "value": "T:BASE", "rows": [[1, 9]]}}
        r = gp.build(g)
        self.assertIn("values는 도구가 다는 칸", " ".join(r["fragments"][0].reasons))

    def test_answer_for_unknown_table(self):
        g = _table_input()
        g["answers"]["tables"][0]["table"] = "D1#p9.t1"
        with self.assertRaises(GuideError):
            gp.build(g)

    def test_code_key_by_meaning(self):
        from rulekit.engine.guidepath import tables
        from rulekit.engine.guidepath.check import Terms
        from tests.corpus.guide_cases import glossary
        terms = Terms(glossary("T:DIS", "T:BASE"))
        grid = {"rows": 2, "cols": 2, "header_rows": 0, "cells": [
            {"row": 0, "col": 0, "text": "중증장애인"}, {"row": 0, "col": 1, "text": "20만원"},
            {"row": 1, "col": 0, "text": "경증장애인"}, {"row": 1, "col": 1, "text": "10만원"}]}
        tbl, why, _ = tables.build("X#p1.t1", 1, grid, {"keys": [{"term": "T:DIS", "col": 0}],
                                                          "value": {"term": "T:BASE", "col": 1}}, terms, 0.9)
        self.assertEqual(why, [])
        self.assertEqual(tbl["rows"], [["S", 200000], ["M", 100000]])


class DecisionMatchTest(unittest.TestCase):
    """§18 M6 기준 "결정 함수 일치율": 지침층이 만든 지침 규칙의 결정 함수가 같은 사례 IR층의 손으로 적은 지침 규칙과
    모두 같다(소득 값은 원 단위로 바꿔 비교)."""

    def test_guide_rules_match_ir_layer(self):
        from rulekit.engine.ir import Rule, TermDef
        from tests.corpus import guide_cases as gc, ir_cases as irc
        done = []
        for n in sorted(gc.CASE_FNS):
            if not hasattr(irc, f"c{n}"):
                continue
            inp = gc.build(n)[0]
            inp = inp[0] if isinstance(inp, list) else inp
            if "code" not in inp:
                continue
            res = gp.build(inp)
            ir_in = irc.__dict__[f"c{n}"]()[0]
            ir_in = ir_in[0] if isinstance(ir_in, list) else ir_in
            tdefs = {t["id"]: TermDef.from_dict(t) for t in ir_in["terms"]}
            tdefs.update({t["id"]: TermDef.from_dict(t) for t in res["terms"]})
            mine = [Rule.from_dict(r) for r in res["rules"]]
            theirs = [Rule.from_dict(gc._scale(r)) for r in ir_in["rules"] if r["side"] == "guide"]
            self.assertIs(check.same_function(mine, theirs, tdefs), True, n)
            done.append(n)
        self.assertEqual(done, [1, 2, 12, 14, 15, 19, 23, 35, 36, 39, 42])
