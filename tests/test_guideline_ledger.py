"""Regression tests for the guideline ledger v2 (review items C1, M1, M8).

Synthetic pages only: they show the closure rules hold on these cases, not extraction accuracy.
Run: python -X utf8 -m unittest discover -s tests
"""
from __future__ import annotations

import json
import shutil
import sys
import tempfile
import unittest
from pathlib import Path

KIT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(KIT))

from rulekit import api, guideline as G, store  # noqa: E402

TEXT = "생계급여 선정기준\n소득인정액이 3,044,848원 이하인 가구는 수급자로 정한다."


def page(n, text=TEXT, **extra):
    return {"page": n, "text": text, **extra}


def measured(n, text=TEXT, gate="pass", **extra):
    return page(n, text, source="text_layer", measured_chars=len("".join(text.split())), ocr_chars=0,
                quality={"gate": gate, "reasons": []}, **extra)


def frag_with(ledger, needle):
    return next(f for f in ledger["fragments"] if needle in f["text"])


def assign_all(ledger, rules=None):
    """Close every fragment as non_rule with every marker explained: the page states are then the only thing
    that can keep the ledger open."""
    rows = []
    for f in ledger["fragments"]:
        marks = {m["id"]: "explained: 시험용" for m in f["markers"] if m["type"] != "modality"}
        rows.append({"fragment": f["id"], "class": "non_rule", "reason": "시험용", "markers": marks})
    return rows


class Work(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="gl-"))
        self.work = self.tmp / "work"
        self.work.mkdir()

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def ingest(self, pages, name="pages.json", doc="", schema="local-ocr/pages-1", page_count=None, page_range="auto"):
        """page_range 'auto': the span of the pages given is the declared audit range (these tests are about
        one or two pages, not a whole document)."""
        p = self.tmp / name
        body = {"schema": schema, "doc_id": "t", "pages": pages} if schema else pages
        if schema and page_count:
            body["source"] = {"name": "t.pdf", "sha256": "0" * 64, "pages": page_count}
        p.write_text(json.dumps(body, ensure_ascii=False), encoding="utf-8")
        if page_range == "auto":
            nums = [x["page"] for x in pages]
            page_range = f"{min(nums)}-{max(nums)}" if nums and not page_count else None
        return api.guideline_ingest(self.work, p, doc=doc, page_range=page_range)

    def close_fragments(self):
        led = store.read_json(store.path(self.work, "guideline_ledger"))
        self.assertTrue(api.guideline_assign(self.work, assign_all(led))["ok"])
        return led


class PageStateTest(Work):
    def test_plain_json_is_unmeasured_until_a_person_confirms_it(self):
        out = self.ingest([page(77)], schema=None)
        self.assertEqual(out["unmeasured_pages"], [77])
        self.close_fragments()
        cov = api.guideline_coverage(self.work)
        self.assertFalse(cov["complete"])
        self.assertEqual(cov["unmeasured_pages"], [77])
        self.assertFalse(api.guideline_confirm_page(self.work, 77, "unmeasured_ok", "", "박")["ok"])  # no reason
        self.assertFalse(api.guideline_confirm_page(self.work, 77, "looks_fine", "원문 대조", "박")["ok"])
        self.assertTrue(api.guideline_confirm_page(self.work, 77, "unmeasured_ok", "원문 대조", "박")["ok"])
        cov = api.guideline_coverage(self.work)
        self.assertTrue(cov["complete"], cov)
        self.assertEqual(cov["confirmed_pages"], [77])

    def test_confirmation_is_void_when_the_page_text_changes(self):
        self.ingest([page(77)], schema=None)
        api.guideline_confirm_page(self.work, 77, "unmeasured_ok", "원문 대조", "박")
        self.ingest([page(77, TEXT + "\n추가 문장.")], schema=None)
        self.close_fragments()
        self.assertEqual(api.guideline_coverage(self.work)["unmeasured_pages"], [77])

    def test_held_page_needs_checked_not_no_text(self):
        out = self.ingest([measured(5, gate="hold")])
        self.assertEqual(out["held_pages"], [5])
        self.close_fragments()
        api.guideline_confirm_page(self.work, 5, "no_text", "글자 없음", "박")
        self.assertEqual(api.guideline_coverage(self.work)["held_pages"], [5])
        api.guideline_confirm_page(self.work, 5, "checked", "그림과 대조", "박")
        cov = api.guideline_coverage(self.work)
        self.assertEqual(cov["held_pages"], [])
        self.assertTrue(cov["complete"], cov)

    def test_missing_page_and_page_gap(self):
        out = self.ingest([measured(1), page(2, "", source="missing", measured_chars=0, ocr_chars=0,
                                             quality={"gate": "missing", "reasons": ["no glyphs"]}), measured(4)])
        self.assertEqual(out["page_gaps"], [3])
        self.assertEqual(sorted(out["missing_source_pages"]), [2, 3])
        self.close_fragments()
        api.guideline_confirm_page(self.work, 2, "no_text", "빈 쪽", "박")
        self.assertEqual(api.guideline_coverage(self.work)["missing_source_pages"], [3])
        self.assertTrue(api.guideline_confirm_page(self.work, 3, "no_text", "간지", "박")["ok"])
        self.assertFalse(api.guideline_confirm_page(self.work, 9, "no_text", "없는 쪽", "박")["ok"])
        self.assertTrue(api.guideline_coverage(self.work)["complete"])

    def test_extractor_count_that_disagrees_keeps_the_page_open(self):
        p = measured(7)
        p["measured_chars"] += 3  # the extractor saw three glyphs the text does not carry
        self.ingest([p])
        self.close_fragments()
        cov = api.guideline_coverage(self.work)
        self.assertEqual(cov["char_accounting_mismatch_pages"], [7])
        self.assertFalse(cov["complete"])
        api.guideline_confirm_page(self.work, 7, "checked", "원문과 대조, 빠진 글자 없음", "박")
        self.assertTrue(api.guideline_coverage(self.work)["complete"])


class MarkerTest(unittest.TestCase):
    def ledger(self, text):
        return G.build_ledger([measured(1, text)], page_count=1)

    def rule(self, op, value=3044848):
        return {"rule_id": "G-1", "modality": "OBLIGATION",
                "atoms": [{"item": "STD:T001", "op": op, "value": value}], "source": {"fragments": []}}

    def cov(self, led, marks, rule=None, cls="rule"):
        f = frag_with(led, "소득인정액")
        a = [{"fragment": x["id"], "class": "non_rule", "reason": "제목"} for x in led["fragments"] if x is not f]
        row = {"fragment": f["id"], "class": cls, "markers": marks}
        if cls == "rule":
            row["rules"] = ["G-1"]
            rule["source"]["fragments"] = [f["id"]]
        else:
            row["reason"] = "예시"
        return G.coverage(led, a + [row], [rule] if rule else [])

    def test_quantity_must_match_value_and_its_comparator_the_op(self):
        led = self.ledger(TEXT)
        ids = {m["type"]: m["id"] for m in frag_with(led, "소득인정액")["markers"]}
        self.assertTrue(self.cov(led, {ids["quantity"]: "G-1:atoms[0].value"}, self.rule("<="))["complete"])
        c = self.cov(led, {ids["quantity"]: "G-1:atoms[0].value"}, self.rule("<"))
        self.assertFalse(c["complete"])
        self.assertIn("비교 <=", " ".join(p["problem"] for p in c["problems"]))
        c = self.cov(led, {ids["quantity"]: "G-1:atoms[0].op"}, self.rule("<="))
        self.assertIn("값(value)에 연결", " ".join(p["problem"] for p in c["problems"]))
        c = self.cov(led, {ids["quantity"]: "G-1:atoms[0].value"}, self.rule("<=", 3000000))
        self.assertFalse(c["complete"])

    def test_comparison_word_maps_to_op(self):
        led = self.ledger("생계급여 선정기준\n소득인정액이 선정기준액 이하인 가구는 수급자로 정한다.")
        m = next(x for x in frag_with(led, "소득인정액")["markers"] if x["type"] == "comparison")
        self.assertEqual(m["op"], "<=")
        self.assertTrue(self.cov(led, {m["id"]: "G-1:atoms[0].op"}, self.rule("<="))["complete"])
        c = self.cov(led, {m["id"]: "G-1:atoms[0].op"}, self.rule(">="))
        self.assertIn("이하", " ".join(p["problem"] for p in c["problems"]))
        c = self.cov(led, {m["id"]: "G-1:atoms[0].value"}, self.rule("<="))
        self.assertIn("op에 연결", " ".join(p["problem"] for p in c["problems"]))

    def test_non_rule_fragment_explains_each_amount(self):
        led = self.ledger(TEXT)
        m = next(x for x in frag_with(led, "소득인정액")["markers"] if x["type"] == "quantity")
        c = self.cov(led, {}, cls="non_rule")
        self.assertFalse(c["complete"])
        self.assertIn(f"{frag_with(led, '소득인정액')['id']}#{m['id']}", c["open_markers"])
        c = self.cov(led, {m["id"]: "G-1:atoms[0].value"}, cls="non_rule")
        self.assertIn("explained:로만", " ".join(p["problem"] for p in c["problems"]))
        c = self.cov(led, {m["id"]: "explained:"}, cls="non_rule")
        self.assertFalse(c["complete"])
        c = self.cov(led, {x["id"]: "explained: 예시 금액" for x in frag_with(led, "소득인정액")["markers"]},
                     cls="non_rule")
        self.assertTrue(c["complete"], c)


class ReferenceTest(unittest.TestCase):
    def test_reference_resolves_or_explains(self):
        led = G.build_ledger([measured(1, "1. 개요\n세부 기준은 별표 2 참조"), measured(2, "별표 2\n기준표")], page_count=2)
        f = frag_with(led, "세부 기준")
        refs = [m["id"] for m in f["markers"] if m["type"] == "reference"]
        self.assertEqual(len(refs), 2)
        others = [{"fragment": x["id"], "class": "non_rule", "reason": "제목"} for x in led["fragments"] if x is not f]

        def cov(marks):
            return G.coverage(led, others + [{"fragment": f["id"], "class": "reference", "markers": marks}], [])
        c = cov({})
        self.assertEqual(c["open_references_count"], 2)
        self.assertFalse(c["complete"])
        target = frag_with(led, "기준표")["id"]
        c = cov({refs[0]: f"ref:{target}", refs[1]: "ref:page:2"})
        self.assertTrue(c["complete"], c)
        c = cov({refs[0]: "ref:p9999.abcdef", refs[1]: "ref:page:9"})
        self.assertEqual(c["open_references_count"], 2)
        self.assertIn("장부에 없는 쪽", " ".join(p["problem"] for p in c["problems"]))
        c = cov({refs[0]: "ref:external:국민기초생활보장법 시행령", refs[1]: "explained: 같은 문장의 반복"})
        self.assertTrue(c["complete"], c)
        self.assertFalse(cov({refs[0]: "ref:external:", refs[1]: "explained:"})["complete"])


class IdentityTest(Work):
    def test_ids_follow_text_not_position(self):
        a = G.build_ledger([page(1, "가. 첫 문장이다.\n나. 둘째 문장이다.")])
        b = G.build_ledger([page(1, "가. 새로 넣은 문장이다.\n나. 첫 문장이다.\n다. 둘째 문장이다.")])
        ida = {f["text"].split(". ", 1)[1]: f["id"] for f in a["fragments"]}
        idb = {f["text"].split(". ", 1)[1]: f["id"] for f in b["fragments"]}
        self.assertNotEqual(ida["첫 문장이다."], idb["첫 문장이다."])  # the list letter is part of the text
        a = G.build_ledger([page(1, "첫 문장이다.\n\n둘째 문장이다.")])
        b = G.build_ledger([page(1, "새 문장이다.\n\n첫 문장이다.\n\n둘째 문장이다.")])
        ida = {f["text"]: f["id"] for f in a["fragments"]}
        idb = {f["text"]: f["id"] for f in b["fragments"]}
        self.assertEqual(ida["첫 문장이다."], idb["첫 문장이다."])
        self.assertEqual(ida["둘째 문장이다."], idb["둘째 문장이다."])

    def test_repeated_text_on_one_page_gets_distinct_ids(self):
        led = G.build_ledger([page(1, "※ 위와 같음\n\n본문\n\n※ 위와 같음")])
        ids = [f["id"] for f in led["fragments"]]
        self.assertEqual(len(ids), len(set(ids)))
        self.assertTrue(any(i.endswith("~2") for i in ids))

    def test_reingest_of_one_document_keeps_the_other_and_moves_stale_assignments(self):
        self.ingest([measured(1)], name="a.json", doc="A")
        self.ingest([measured(1, "다른 문서\n본문이다.")], name="b.json", doc="B")
        led = store.read_json(store.path(self.work, "guideline_ledger"))
        b_before = [f["id"] for f in led["fragments"] if f["doc"] == "B"]
        self.assertEqual(sorted(led["docs"]), ["A", "B"])
        self.assertTrue(all(f["id"].startswith(("A/", "B/")) for f in led["fragments"]))
        self.assertTrue(api.guideline_assign(self.work, assign_all(led))["ok"])
        out = self.ingest([measured(1, TEXT.replace("3,044,848", "3,100,000"))], name="a2.json", doc="A")
        self.assertEqual(out["other_docs_kept"], ["B"])
        self.assertEqual(out["stale_assignments_count"], 1)  # only the changed sentence; the title kept its ID
        stale = store.read_jsonl(store.path(self.work, "guideline_assign_stale"))
        self.assertEqual(len(stale), 1)
        led = store.read_json(store.path(self.work, "guideline_ledger"))
        self.assertEqual([f["id"] for f in led["fragments"] if f["doc"] == "B"], b_before)
        cov = api.guideline_coverage(self.work)
        self.assertEqual(cov["open_fragments_count"], 1)
        self.assertTrue(cov["open_fragments"][0].startswith("A/"))
        self.assertEqual(api.guideline_next(self.work, 10, doc="A")["count"], 1)


if __name__ == "__main__":
    unittest.main()


class ExtractorContractTest(Work):
    """Review of 1a42ca3, K1: the local-ocr pages-1 contract, end pages, the gate allowlist, blank pages, counts
    taken only from the contract, and numbers without a unit. The fixture is local-ocr 1547f27's own pages.json
    from its test engines (tests/fixtures/local-ocr-pages-1.json): it shows the two tools agree on the format,
    not OCR accuracy."""
    FIX = KIT / "tests" / "fixtures" / "local-ocr-pages-1.json"

    def load_fixture(self):
        return json.loads(self.FIX.read_text(encoding="utf-8"))

    def write(self, body, name="lo.json"):
        p = self.tmp / name
        p.write_text(json.dumps(body, ensure_ascii=False), encoding="utf-8")
        return p

    def test_local_ocr_output_is_read_as_the_contract(self):
        body = self.load_fixture()
        doc = G.load_document(self.FIX)
        self.assertEqual(doc["page_count"], body["source"]["pages"])
        self.assertEqual(doc["source_sha256"], body["source"]["sha256"])
        for row, src in zip(doc["pages"], body["pages"]):
            self.assertEqual(row["declared_chars"], src["chars"])
            self.assertEqual(row["measured_chars"] + row["ocr_chars"], src["chars"])
            self.assertEqual(row["quality"]["gate"], src["quality"]["gate"])
        out = api.guideline_ingest(self.work, self.FIX)
        self.assertEqual(out["page_count"], 4)
        self.assertEqual(out["page_gaps"], [])
        self.assertEqual(out["char_accounting_mismatch_pages"], [])
        self.assertEqual(out["blank_pages"], [3])  # source 'empty', gate 'pass': still not looked at
        self.close_fragments()
        self.assertFalse(api.guideline_coverage(self.work)["complete"])
        api.guideline_confirm_page(self.work, 3, "no_text", "빈 쪽(그림 없음) 확인", "박")
        self.assertTrue(api.guideline_coverage(self.work)["complete"])

    def test_end_pages_missing_from_the_input_are_found(self):
        body = self.load_fixture()
        body["pages"] = body["pages"][:2]  # the extraction stopped after page 2 of 4
        out = api.guideline_ingest(self.work, self.write(body))
        self.assertEqual(out["page_gaps"], [3, 4])
        self.assertEqual(sorted(out["missing_source_pages"]), [3, 4])
        # a declared range keeps the audit partial on purpose, and the ledger says so
        out = api.guideline_ingest(self.work, self.write(body), page_range="1-2")
        self.assertEqual((out["page_range"], out["page_gaps"]), ("1-2", []))
        with self.assertRaises(ValueError):
            api.guideline_ingest(self.work, self.write(body), page_count=9)  # the PDF says 4

    def test_only_pass_closes_the_gate(self):
        for gate in ("fail", "low_confidence", None, "hold"):
            with self.subTest(gate=gate):
                p = measured(1)
                p["quality"] = {"gate": gate, "reasons": []} if gate else {}
                out = self.ingest([p])
                self.assertEqual(out["held_pages"], [1])

    def test_counts_are_taken_only_from_the_contract(self):
        p = measured(1)
        out = self.ingest([p], schema="something-else/1")
        self.assertEqual(out["unmeasured_pages"], [1])  # a JSON that only claims to have measured
        q_ = measured(1)
        q_["chars"] = q_["measured_chars"] + 5  # local-ocr counted text this file no longer carries
        out = self.ingest([q_])
        self.assertEqual(out["char_accounting_mismatch_pages"], [1])

    def test_unknown_page_count_keeps_the_stage_open(self):
        out = self.ingest([measured(1)], page_range=None)
        self.assertEqual(out["page_count_unknown_docs"], [""])
        out = self.ingest([measured(1)], page_range=None, page_count=1)
        self.assertEqual(out["page_count_unknown_docs"], [])

    def test_an_edited_ledger_does_not_keep_its_page_totals(self):
        self.ingest([measured(1)])
        path = store.path(self.work, "guideline_ledger")
        led = store.read_json(path)
        led["fragments"][0]["text"] = led["fragments"][0]["text"][:10]  # a fragment cut short by hand
        store.write_json(path, led)
        self.assertEqual(api.guideline_coverage(self.work)["char_accounting_mismatch_pages"], [1])

    def test_numbers_without_a_unit_are_markers(self):
        led = G.build_ledger([measured(1, "생계급여 선정기준액\n1인 가구 820,556 2인 가구 1,343,773\n2026년 기준")],
                             page_count=1)
        nums = [m["text"] for f in led["fragments"] for m in f["markers"] if m.get("kind") == "bare_number"]
        self.assertEqual(nums, ["820,556", "1,343,773"])  # the year is not an amount
