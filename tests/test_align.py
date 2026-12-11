"""정렬 층 단위 시험(설계도 §7.2·§7.3, M5): 자동 확정 조건, 표본 검사 중지, Qwen 제안, 통합 후보, 대기열 순서, 입력 검사."""
import unittest

from rulekit.engine import align
from rulekit.engine.align.base import AlignError, tokens
from rulekit.engine.align.dictionary import Dictionary
from tests.corpus import align_cases as ac
from tests.corpus.ir_cases import AGE65, C, G2, P, eff


def dec(rec, item):
    return next(d for d in rec["decisions"] if d["item"] == item)


def many_items(n):
    """미정 코드 식별자 n개, 모두 물리명 정확 일치 + 공통코드 근거(자동 확정 조건)."""
    terms, codes, rules, items, extra = [], {}, [*G2("g", AGE65)], {}, {}
    for i in range(n):
        col, tid, cid = f"FLAG{i}_YN", f"T:F{i}", f"C:FLAG{i}"
        terms.append({"id": tid, "name": f"표시{i}", "physical": [col], "values": {"Y": "예", "N": "아니오"},
                      "def": {"domain": "code", "codes": ["Y", "N"]}})
        codes[col] = {"Y": "예", "N": "아니오"}
        extra[cid] = {"id": cid, "domain": "code", "codes": ["Y", "N"]}
        rules.append(C(f"c{i}", P(cid, "=", "Y")))
        items[cid] = ac.CI(col)
    return rules, items, {"terms": terms, "codes": codes}, extra


class AutoConfirmTest(unittest.TestCase):
    def setUp(self):
        self._saved = dict(ac.EXTRA_TERMS)

    def tearDown(self):
        ac.EXTRA_TERMS.clear()
        ac.EXTRA_TERMS.update(self._saved)

    def _data(self, n=10, **kw):
        rules, items, dic, extra = many_items(n)
        ac.EXTRA_TERMS.update(extra)
        return ac.A(ac.B(rules), items=items, dictionary=dic, **kw)

    def test_physical_plus_common_code_auto(self):
        rec = align.build(self._data(3))
        for i in range(3):
            d = dec(rec, f"code:C:FLAG{i}")
            self.assertEqual((d["status"], d["term"], d["how"]), ("done", f"T:F{i}", "auto"))
            self.assertEqual(d["values"], {"Y": "Y"})
        self.assertEqual(rec["sample"]["auto"], [f"code:C:FLAG{i}" for i in range(3)])
        self.assertEqual(len(rec["sample"]["picked"]), 1)              # ceil(3 × 0.1)

    def test_physical_alone_is_not_auto(self):
        rules, items, dic, extra = many_items(1)
        ac.EXTRA_TERMS.update(extra)
        dic = dict(dic, codes={})
        for t in dic["terms"]:
            t["values"] = {}
        rec = align.build(ac.A(ac.B(rules), items=items, dictionary=dic))
        d = dec(rec, "code:C:FLAG0")
        self.assertEqual(d["status"], "pending")
        self.assertEqual([c["term"] for c in d["candidates"]], ["T:F0"])
        self.assertIn("code:C:FLAG0", rec["queue"])

    def test_two_strong_candidates_not_auto(self):
        rules, items, dic, extra = many_items(1)
        ac.EXTRA_TERMS.update(extra)
        twin = dict(dic["terms"][0], id="T:F0B")
        dic = dict(dic, terms=dic["terms"] + [twin])
        rec = align.build(ac.A(ac.B(rules), items=items, dictionary=dic))
        d = dec(rec, "code:C:FLAG0")
        self.assertEqual(d["status"], "pending")
        self.assertTrue(any("둘 이상" in n for n in d["notes"]))

    def test_sample_mismatch_halts_auto(self):
        base = align.build(self._data(10))
        picked = base["sample"]["picked"]
        self.assertEqual(len(picked), 1)
        rec = align.build(self._data(10, sample_checks={picked[0]: False}))
        self.assertTrue(rec["sample"]["halted"])
        for i in range(10):
            self.assertEqual(dec(rec, f"code:C:FLAG{i}")["status"], "pending")
        ok = align.build(self._data(10, sample_checks={picked[0]: True}))
        self.assertFalse(ok["sample"]["halted"])
        self.assertTrue(all(dec(ok, f"code:C:FLAG{i}")["status"] == "done" for i in range(10)))

    def test_threshold_is_config(self):
        rules, items, dic, extra = many_items(20)
        ac.EXTRA_TERMS.update(extra)
        data = ac.A(ac.B(rules), items=items, dictionary=dic)
        picked = align.build(data)["sample"]["picked"]
        self.assertEqual(len(picked), 2)
        data["sample_checks"] = {picked[0]: False, picked[1]: True}
        data["config"] = {"sample_max_mismatch": 0.6}
        rec = align.build(data)
        self.assertFalse(rec["sample"]["halted"])
        self.assertEqual(dec(rec, picked[0])["status"], "pending")      # 틀렸다고 한 항목은 되돌린다
        self.assertEqual(dec(rec, picked[1])["status"], "done")


class ProposalAndQueueTest(unittest.TestCase):
    def test_qwen_pick_is_only_a_proposal(self):
        inp = ac.build(48)[0][1]
        rec = align.build(inp)
        d = dec(rec, "code:C:GBN_CD")
        self.assertEqual(d["status"], "pending")
        self.assertEqual(d["proposal"]["pick"], "T:PAY")
        self.assertEqual([c["term"] for c in d["candidates"]], ["T:PAY"])
        self.assertEqual(d["candidates"][0]["values"], {"01": "Y"})

    def test_qwen_pick_outside_candidates_dropped(self):
        inp = dict(ac.build(48)[0][1], qwen={"code:C:GBN_CD": {"pick": "T:AGE"}})
        d = dec(align.build(inp), "code:C:GBN_CD")
        self.assertNotIn("proposal", d)
        self.assertTrue(any("후보 밖" in n for n in d["notes"]))

    def test_same_text_other_chunk_is_merge_candidate_first(self):
        inp = ac.build(65)[0][0]
        rec = align.build(inp)
        self.assertEqual(rec["queue"][0], "T:TB")
        self.assertTrue(any("통합 후보" in n for n in dec(rec, "T:TB")["notes"]))
        self.assertEqual(rec["align"]["T:PRG|DECIDE"]["T:TB"], "pending")

    def test_effect_items_before_predicates(self):
        rules = [*G2("g", P("C:DIS_GRD_CD", "=", "S")), C("c", AGE65, then=eff("C:GBN_CD", "01"))]
        inp = ac.A(ac.B(rules), items={"C:GBN_CD": ac.CI("GBN_CD"), "C:DIS_GRD_CD": dict(ac.GI("장애 등급", "A"))},
                   dictionary=dict(ac.DICT, codes={}))
        rec = align.build(inp)
        self.assertEqual(rec["queue"], ["code:C:GBN_CD", "C:DIS_GRD_CD"])


class RewriteTest(unittest.TestCase):
    def test_guide_label_without_code_is_opaque(self):
        rules = [*G2("g", P("T:DIS", "=", "최중증")), C("c", P("T:DIS", "=", "S"))]
        rec = align.build(ac.A(ac.B(rules)))
        g = next(r for r in rec["bundle"]["rules"] if r["id"] == "g")
        self.assertEqual(g["when"]["reason"], "공통코드 뜻 없음")
        got = align.run(ac.A(ac.B(rules)))
        self.assertEqual(got[0]["verdict"], "판단 불가")

    def test_code_rename_keeps_rule_ids_and_maps_values(self):
        rec = align.build(ac.build(48)[0][0])
        c = next(r for r in rec["bundle"]["rules"] if r["id"] == "c")
        self.assertEqual(c["then"], [{"type": "decide", "term": "T:PAY", "value": "Y"}])
        self.assertEqual(rec["align"]["T:PRG|DECIDE"], {"T:PAY": "done", "code:T:PAY": "done"})


class InputTest(unittest.TestCase):
    def test_pairs_in_input_rejected(self):
        inp = ac.build(75)[0][0]
        bad = dict(inp, bundle=dict(inp["bundle"], pairs=[{"guide": {"term": "T:PAY"}, "code": {"term": "T:PAY"}}]))
        with self.assertRaises(AlignError):
            align.build(bad)

    def test_confirm_with_missing_values_rejected(self):
        inp = ac.build(48)[0][0]
        bad = dict(inp, confirm=[{"item": "code:C:GBN_CD", "term": "T:PAY", "values": {"02": "N"}}])
        with self.assertRaises(AlignError):
            align.build(bad)

    def test_provisional_id_cannot_be_standard(self):
        inp = ac.build(75)[0][0]
        with self.assertRaises(AlignError):
            align.build(dict(inp, items={"T:PAY": ac.GI("지급", "A")}))

    def test_tokens_and_words(self):
        self.assertEqual(tokens("disGrdCd"), frozenset({"DIS", "GRD", "CD"}))
        d = Dictionary(ac.DICT)
        self.assertEqual(d.worded("dis_grd_cd"), {"T:DIS"})
        self.assertEqual(d.physical("disGrdCd"), {"T:DIS"})
        self.assertEqual(d.code_of_label("T:DIS", "중 증"), "S")


if __name__ == "__main__":
    unittest.main()


class CodePointsTest(unittest.TestCase):
    """코드층이 용어집에 없는 열 쓰기를 규칙으로 만들지 않고 효과 지점으로 넘기고, 정렬 층이 그 지점을 닫거나 막는다."""

    def _code(self, extra_set):
        from tests.corpus import code_m4_cases as cm
        inp = dict(cm.build(1)[0])
        inp.pop("alignment", None)
        files = dict(inp["code"]["files"])
        files["mappers/Pay.xml"] = files["mappers/Pay.xml"].replace("SET PAY_YN = 'Y'", "SET PAY_YN = 'Y'" + extra_set)
        inp["code"] = dict(inp["code"], files=files)
        return inp

    def test_unglossed_columns_become_points_only(self):
        from rulekit.engine import codeside
        plain, _ = codeside.build(self._code(""))
        b, meta = codeside.build(self._code(", UPD_DT = SYSDATE, PROC_FLAG = 'D'"))
        self.assertEqual(b["rules"], plain["rules"])                  # 규칙은 그대로
        self.assertEqual([p["column"] for p in meta["points"]], ["PROC_FLAG", "UPD_DT"])
        self.assertEqual(meta["points"][0]["context"], {"program": "T:PRG", "stage": "DECIDE"})

    def test_points_close_or_block(self):
        from rulekit.engine import codeside
        b, meta = codeside.build(self._code(", UPD_DT = SYSDATE, PROC_FLAG = 'D'"))
        data = {"format": "align-1", "bundle": b, "points": meta["points"], "profile": {"technical": ["UPD_DT"]}}
        rec = align.build(data)
        self.assertEqual(rec["align"]["T:PRG|DECIDE"],
                         {"T:PAY": "done", "code:T:PAY": "done", "code:C:UPD_DT": "technical", "code:C:PROC_FLAG": "pending"})
        self.assertEqual(align.run(data)[0]["subtypes"], ["통합 대기(효과 정렬 미완)"])
        data["confirm"] = [{"item": "code:C:PROC_FLAG", "status": "none"}]
        plain, _ = codeside.build(self._code(""))
        want = align.run({"format": "align-1", "bundle": plain})
        self.assertEqual(align.run(data), want)
