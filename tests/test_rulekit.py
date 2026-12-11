"""rulekit end-to-end and unit tests on the virtual livelihood-income example.

Run: python -X utf8 -m unittest discover -s tests
The example is synthetic. Passing it shows the tools behave as designed on this example only; it is not a
measure of accuracy on real guidelines, source or Qwen output.
"""
from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

KIT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(KIT))

from rulekit import api, boundary, compare, guideline, mcp_server, store, terms as T  # noqa: E402

FIX = KIT / "tests" / "fixtures" / "income"
SERVICE_ATOM = "server/IncomeService.java:IncomeService.check:compare:c726f3ba"
VALID_ATOMS = ["mappers/IncomeMapper.xml:Income.findInputs:sql_predicate:d490180f",
               "mappers/IncomeMapper.xml:Income.findInputs:sql_predicate:caff69eb"]
DATE_KEY_ATOM = "mappers/IncomeMapper.xml:Income.storeRequirement:sql_predicate:890362f6"

STD_TERMS = [
    {"stndTrmId": "T001", "stndTrmNm": "소득인정액", "trmEngAbrvNm": "RECOGNIZED_INCOME"},
    {"stndTrmId": "T002", "stndTrmNm": "가구원수", "trmEngAbrvNm": "HOUSEHOLD_SIZE"},
    {"stndTrmId": "T003", "stndTrmNm": "생계급여선정기준액", "trmEngAbrvNm": "LIMIT_WON"},
    {"stndTrmId": "T004", "stndTrmNm": "소득요건충족여부", "trmEngAbrvNm": "INCOME_REQUIREMENT"},
]
STD_WORDS = [{"stndWrdNm": "결정", "wrdEngAbrvNm": "DECISION"}, {"stndWrdNm": "일자", "wrdEngAbrvNm": "DATE"}]
PAGE_77 = ("1. 생계급여 수급자 선정기준\n"
           "소득인정액이 생계급여 선정기준액 이하인 가구는 생계급여 소득 요건을 충족한다.\n"
           "| 가구규모 | 7인 | 3,044,848원 |\n\n"
           "※ 금융재산 조회는 금융정보시스템에 조회 요청하여 회신받은 결과를 반영한다.\n"
           "※ 금융정보시스템은 금융기관 자료로 금융재산을 산정한다.")
# fragment IDs are p<page>.<6 hex of the text>: the four fragments of PAGE_77, in order
F = [f["id"] for f in guideline.build_ledger([{"page": 77, "text": PAGE_77}])["fragments"]]
# what local-ocr writes for a text-layer page: its own glyph count comes with the text
PAGES_77 = {"schema": "local-ocr/pages-1", "doc_id": "test", "pages": [
    {"page": 77, "text": PAGE_77, "source": "text_layer", "measured_chars": len("".join(PAGE_77.split())),
     "ocr_chars": 0, "quality": {"gate": "pass", "reasons": []}}]}


def g_rules(prj_query, prj_asset):
    return [
        {"rule_id": "G-0001", "stage": "guideline",
         "statement": "소득인정액이 가구원수별 생계급여 선정기준액 이하이면 소득 요건을 충족한다",
         "rule_type": "ELIGIBILITY", "modality": "OBLIGATION", "implementability": "SYSTEM",
         "expected_locus": ["BACKEND_LOGIC", "DB_CRITERIA_TABLE"],
         "system_boundary": {"value": "TARGET", "system": "사회보장정보시스템"},
         "atoms": [{"item": "STD:T001", "op": "<=", "value": 3044848, "unit": "원",
                    "context": {"when": [{"item": "STD:T002", "op": "=", "value": 7}]}}],
         "effect": {"item": "STD:T004", "value": "충족"},
         "source": {"fragments": [F[0], F[1]],
                    "quote": "소득인정액이 생계급여 선정기준액 이하인 가구는 생계급여 소득 요건을 충족한다."}},
        {"rule_id": "G-0002", "stage": "guideline", "statement": "금융재산 조회 결과를 회신받아 반영한다",
         "rule_type": "DATA_REQUIREMENT", "modality": "OBLIGATION", "implementability": "SYSTEM",
         "expected_locus": ["EXTERNAL_INTERFACE"],
         "system_boundary": {"value": "TARGET", "system": "사회보장정보시스템",
                             "evidence": {"fragment": F[2], "quote": "조회 요청하여 회신받은 결과를 반영한다"},
                             "reason": "요청·수신·반영은 대상 시스템의 몫"},
         "atoms": [{"item": prj_query, "op": "exists"}],
         "source": {"fragments": [F[2]], "quote": "금융재산 조회는 금융정보시스템에 조회 요청하여 회신받은 결과를 반영한다"}},
        {"rule_id": "G-0003", "stage": "guideline", "statement": "금융정보시스템이 금융기관 자료로 금융재산을 산정한다",
         "rule_type": "CALCULATION", "modality": "CONSTITUTIVE", "implementability": "EXTERNAL_SYSTEM",
         "expected_locus": ["NONE"],
         "system_boundary": {"value": "EXTERNAL", "system": "금융정보시스템",
                             "evidence": {"fragment": F[3], "quote": "금융정보시스템은 금융기관 자료로 금융재산을 산정한다"},
                             "reason": "연계 기관 시스템 안의 산정"},
         "atoms": [{"item": prj_asset, "op": "assign", "value": "금융기관 자료 기준 산정"}],
         "source": {"fragments": [F[3]], "quote": "금융정보시스템은 금융기관 자료로 금융재산을 산정한다"}},
    ]


def c_rules(prj_period):
    return [
        {"rule_id": "C-0001", "stage": "code", "statement": "소득인정액이 가구원수별 기준액 미만이면 소득 요건 충족",
         "rule_type": "ELIGIBILITY",
         "atoms": [{"item": "STD:T001", "code_atom": SERVICE_ATOM, "code_side": "left", "code_branch": "then",
                    "unit": "원", "value_ref": {"kind": "db", "table": "INCOME_LIMIT", "column": "LIMIT_WON",
                                               "key": {"HOUSEHOLD_SIZE": {"item": "STD:T002"}}}}],
         "effect": {"item": "STD:T004", "value": "충족"}, "source": {"atoms": [SERVICE_ATOM]}},
        {"rule_id": "C-0002", "stage": "code", "statement": "결정일이 기준의 적용 기간 안에 있는 기준액만 쓴다",
         "rule_type": "VALIDATION",
         "atoms": [{"item": prj_period, "code_atom": VALID_ATOMS[0], "code_side": "right", "code_branch": "then",
                    "value_ref": {"kind": "db", "table": "INCOME_LIMIT", "column": "VALID_FROM"}},
                   {"item": prj_period, "code_atom": VALID_ATOMS[1], "code_side": "right", "code_branch": "then",
                    "value_ref": {"kind": "db", "table": "INCOME_LIMIT", "column": "VALID_UNTIL"}}],
         "source": {"atoms": VALID_ATOMS}},
    ]


ASSIGN = [
    {"fragment": F[0], "class": "rule", "rules": ["G-0001"], "markers": {"m1": "G-0001:atoms[0].op"}},
    {"fragment": F[1], "class": "rule", "rules": ["G-0001"],
     "markers": {"m1": "G-0001:atoms[0].context.when[0].value", "m2": "G-0001:atoms[0].value"}},
    {"fragment": F[2], "class": "rule", "rules": ["G-0002"]},
    {"fragment": F[3], "class": "rule", "rules": ["G-0003"]},
]
SNAPSHOT = [{"table": "INCOME_LIMIT", "column": "LIMIT_WON", "key": {"HOUSEHOLD_SIZE": 7}, "value": 3044848,
             "queried_at": "2026-12-11T10:00:00+09:00", "sql": "SELECT LIMIT_WON FROM INCOME_LIMIT WHERE HOUSEHOLD_SIZE = 7"}]


class Base(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="rk-"))
        self.work = self.tmp / "work"
        self.work.mkdir()
        (self.tmp / "terms.json").write_text(json.dumps(STD_TERMS, ensure_ascii=False), encoding="utf-8")
        (self.tmp / "words.json").write_text(json.dumps(STD_WORDS, ensure_ascii=False), encoding="utf-8")
        (self.tmp / "pages.json").write_text(json.dumps(PAGES_77, ensure_ascii=False),
                                             encoding="utf-8")

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def build_all(self, snapshot=True):
        w = self.work
        api.terms_import(w, self.tmp / "terms.json")
        api.terms_import(w, self.tmp / "words.json", kind="word")
        cfg = json.loads(json.dumps(boundary.load_config(w)))
        cfg["external_systems"] = [{"name": "금융정보시스템", "aliases": []}]
        store.write_json(store.path(w, "boundary"), cfg)
        api.guideline_ingest(w, self.tmp / "pages.json", page_range="77")
        q = api.terms_add(w, "금융재산 조회 결과")["id"]
        a = api.terms_add(w, "금융재산")["id"]
        per = api.terms_add(w, "기준 적용기간", physical=["VALID_FROM"])["id"]
        self.ids = {"query": q, "asset": a, "period": per}
        r = api.rules_put(w, g_rules(q, a))
        self.assertTrue(r["ok"], r)
        self.assertTrue(api.guideline_assign(w, ASSIGN)["ok"])
        api.code_scan(w, FIX)
        api.code_scope(w, entries=["Income.clx"], terms=["STD:T001"])
        r = api.rules_put(w, c_rules(per))
        self.assertTrue(r["ok"], r)
        self.assertTrue(api.code_mark(w, [{"atom": DATE_KEY_ATOM, "reason": "결과 행을 찾는 결정일자 키"}])["ok"])
        if snapshot:
            self.assertTrue(api.db_snapshot_put(w, SNAPSHOT)["ok"])
        return api.compare_run(w)


class TermsTest(Base):
    def test_resolve_name_physical_camel_and_composed(self):
        api.terms_import(self.work, self.tmp / "terms.json")
        api.terms_import(self.work, self.tmp / "words.json", kind="word")
        api.terms_add(self.work, "결정일자")
        res = {r["query"]: r for r in api.terms_resolve(self.work, ["소득 인정액", "recognizedIncome", "HOUSEHOLD_SIZE",
                                                                    "decisionDate", "limit"])["results"]}
        self.assertEqual(res["소득 인정액"]["id"], "STD:T001")
        self.assertEqual(res["recognizedIncome"]["match"], "physical")
        self.assertEqual(res["HOUSEHOLD_SIZE"]["id"], "STD:T002")
        self.assertEqual(res["decisionDate"]["match"], "composed")
        self.assertEqual(res["decisionDate"]["id"], "PRJ-0001")
        self.assertEqual(res["limit"]["match"], "none")

    def test_provisional_not_duplicated_and_alias_conflict(self):
        api.terms_import(self.work, self.tmp / "terms.json")
        r = api.terms_add(self.work, "소득인정액")
        self.assertFalse(r["created"])
        self.assertEqual(r["id"], "STD:T001")
        r = api.terms_add(self.work, "근로능력 평가결과", synonyms=["근로능력판정"])
        self.assertTrue(r["created"])
        with self.assertRaises(T.TermError):
            api.terms_alias(self.work, r["id"], "소득인정액")

    def test_promote_rewrites_both_stages(self):
        self.build_all()
        api.terms_import(self.work, self.tmp / "terms.json")
        d = T.Dictionary.load(self.work)
        d.upsert_standard(name="금융재산조회내역", physical=["FIN_ASSET_RSLT"], source_id="T009")
        d.save(self.work)
        out = api.terms_promote(self.work, self.ids["query"], "STD:T009")
        self.assertEqual(out["rules_rewritten"], 1)
        g = {r["rule_id"]: r for r in store.read_jsonl(store.path(self.work, "guideline_rules"))}
        self.assertEqual(g["G-0002"]["atoms"][0]["item"], "STD:T009")
        self.assertEqual(api.terms_resolve(self.work, ["금융재산 조회 결과"])["results"][0]["id"], "STD:T009")

    def test_standard_arriving_later_absorbs_same_named_provisional(self):
        self.build_all()
        p = self.tmp / "later.json"
        p.write_text(json.dumps([{"stndTrmId": "T010", "stndTrmNm": "금융재산", "trmEngAbrvNm": "FIN_ASSET"}],
                                ensure_ascii=False), encoding="utf-8")
        out = api.terms_import(self.work, p)
        self.assertEqual(out["auto_promoted"], [{"provisional": self.ids["asset"], "standard": "STD:T010"}])
        self.assertEqual(out["rules_rewritten"], 1)
        g = {r["rule_id"]: r for r in store.read_jsonl(store.path(self.work, "guideline_rules"))}
        self.assertEqual(g["G-0003"]["atoms"][0]["item"], "STD:T010")

    def test_free_words_rejected_with_suggestion(self):
        self.build_all()
        bad = g_rules(self.ids["query"], self.ids["asset"])[0]
        bad["rule_id"] = "G-0099"
        bad["atoms"][0]["item"] = "소득인정액"
        bad["atoms"][0]["context"]["when"][0]["item"] = "가구원 수"
        res = api.rules_put(self.work, [bad])
        self.assertFalse(res["ok"])
        sug = {p["where"]: p["suggest"] for p in res["term_problems"]}
        self.assertEqual(sug["atoms[0].item"], "STD:T001")
        self.assertEqual(sug["atoms[0].context.when[0].item"], "STD:T002")

    def test_one_side_only_terms_reported(self):
        self.build_all()
        chk = api.terms_check(self.work)
        self.assertTrue(chk["ok"], chk)
        self.assertIn(self.ids["period"], chk["used_on_one_side_only"])
        self.assertNotIn("STD:T001", chk["used_on_one_side_only"])

    def test_import_unknown_fields_explains(self):
        p = self.tmp / "odd.json"
        p.write_text(json.dumps([{"a": "소득인정액", "b": "RECOGNIZED_INCOME"}], ensure_ascii=False), encoding="utf-8")
        with self.assertRaises(T.TermError) as cm:
            api.terms_import(self.work, p)
        self.assertIn("있는 필드", str(cm.exception))
        r = api.terms_import(self.work, p, map=["name=a", "physical=b"])
        self.assertEqual(r["imported"], 1)


class GuidelineTest(Base):
    def test_ledger_markers_and_hints(self):
        api.terms_import(self.work, self.tmp / "terms.json")
        out = api.guideline_ingest(self.work, self.tmp / "pages.json", page_range="77")
        self.assertEqual(out["fragments"], 4)
        frags = {f["id"]: f for f in api.guideline_next(self.work, 10)["fragments"]}
        vals = [m["value"] for m in frags[F[1]]["markers"] if m["type"] == "quantity"]
        self.assertEqual(vals, [7, 3044848.0])
        self.assertTrue(any(h["suggests"] == "SPLIT_EXCHANGE" for h in frags[F[2]]["boundary_hints"]))

    def test_coverage_closes_only_when_everything_attached(self):
        self.build_all()
        cov = api.guideline_coverage(self.work)
        self.assertTrue(cov["complete"], cov)
        self.assertEqual(cov["markers_attached"], 3)
        # a wrong value target reopens the marker
        bad = [dict(ASSIGN[1], markers={"m1": "G-0001:atoms[0].context.when[0].value", "m2": "G-0001:atoms[0].context.when[0].value"})]
        api.guideline_assign(self.work, bad)
        cov = api.guideline_coverage(self.work)
        self.assertFalse(cov["complete"])
        self.assertIn(F[1] + "#m2", cov["open_markers"])

    def test_quote_and_boundary_checks(self):
        self.build_all()
        g = g_rules(self.ids["query"], self.ids["asset"])
        g[2]["rule_id"] = "G-0098"
        g[2]["system_boundary"] = {"value": "EXTERNAL", "evidence": {"fragment": F[3], "quote": "없는 문장"}}
        g[0]["rule_id"] = "G-0097"
        g[0]["source"]["quote"] = "소득인정액이 기준 미만이면"
        res = api.rules_put(self.work, [g[2], g[0]])
        msgs = " / ".join(p["problem"] for p in res["problems"])
        self.assertIn(f"근거 인용이 조각 {F[3]} 원문에 없습니다", msgs)
        self.assertIn("reason이 필요합니다", msgs)
        self.assertIn("연계 시스템 이름", msgs)
        self.assertIn("source.quote가 원문 조각에 없습니다", msgs)

    def test_previous_edition_reuse(self):
        self.build_all()
        new = self.tmp / "work2"
        new.mkdir()
        shutil.copytree(self.work / "terms", new / "terms")
        shutil.copytree(self.work / "config", new / "config")
        changed = PAGE_77.replace("3,044,848원", "3,100,000원")
        (self.tmp / "pages2.json").write_text(json.dumps({"pages": [{"page": 80, "text": changed}]}, ensure_ascii=False),
                                              encoding="utf-8")
        out = api.guideline_ingest(new, self.tmp / "pages2.json", previous_work=self.work)
        self.assertEqual(out["reused_fragments"], 2)  # the two 금융재산 fragments → page 80; G-0001 spans a changed row
        self.assertEqual(out["changed_fragments"], 2)
        ids = [r["rule_id"] for r in store.read_jsonl(store.path(new, "guideline_rules"))]
        self.assertEqual(sorted(ids), ["G-0002", "G-0003"])
        f80 = [f["id"] for f in guideline.build_ledger([{"page": 80, "text": changed}])["fragments"]]
        self.assertEqual([f["id"] for f in api.guideline_next(new, 10)["fragments"]], f80[:2])
        self.assertEqual(f80[2:], [F[2].replace("p0077", "p0080"), F[3].replace("p0077", "p0080")])


class CodeTest(Base):
    def test_scan_graph_and_incremental_cache(self):
        out = api.code_scan(self.work, FIX)
        self.assertEqual((out["files"], out["errors"], out["atoms"], out["technical_atoms"]), (7, 0, 7, 3))
        again = api.code_scan(self.work, FIX)
        self.assertEqual(again["cache_hits"], 7)
        atoms = {a["id"]: a for a in store.read_jsonl(store.path(self.work, "code_atoms"))}
        self.assertEqual(atoms[SERVICE_ATOM]["text"], "recognizedIncome < limit")
        reasons = sorted(a.get("technical_reason") for a in atoms.values() if a["technical"])
        self.assertEqual(reasons, ["같은 컬럼 조인", "식별자 조회 조건", "식별자 조회 조건"])

    def test_scope_traces_entry_from_data(self):
        api.terms_import(self.work, self.tmp / "terms.json")
        api.code_scan(self.work, FIX)
        res = api.code_scope(self.work, terms=["STD:T001"])
        self.assertEqual(res["traced_entries"], ["screen:ui/Income.clx"])
        path = res["trace_paths"]["screen:ui/Income.clx"]
        self.assertEqual(path[:4], ["screen:ui/Income.clx", "sub:checkIncome", "url:/income.do", "java:IncomeCtr.check"])
        self.assertEqual(res["atoms"]["business_in_scope"], 4)
        res = api.code_scope(self.work, entries=["NoSuchScreen.clx"], terms=["STD:T001"])
        self.assertEqual(res["designated_not_found"], ["NoSuchScreen.clx"])
        self.assertEqual(res["traced_not_designated"], ["screen:ui/Income.clx"])
        full = api.code_scope(self.work, all_code=True)
        self.assertEqual((full["mode"], full["atoms"]["business_in_scope"]), ("all_code", 4))

    def test_code_coverage_requires_reasons(self):
        self.build_all()
        cov = api.code_coverage(self.work)
        self.assertTrue(cov["complete"], cov)
        self.assertFalse(api.code_mark(self.work, [{"atom": SERVICE_ATOM, "reason": " "}])["ok"])
        bad = api.code_mark(self.work, [{"atom": "atom:없는파일.java:1:x", "reason": "있는 이유"}])
        self.assertFalse(bad["ok"])
        self.assertEqual(bad["unknown"], 1)

    def test_screen_script_needs_the_exact_name(self):
        src = self.tmp / "src"
        shutil.copytree(FIX, src)
        (src / "ui" / "Income2.js").write_text("function other(){ return 1; }\n", encoding="utf-8")
        out = api.code_scan(self.work, src)
        self.assertIn("files_excluded_by_pattern", out)
        graph = store.read_json(store.path(self.work, "code_graph"))
        scripts = sorted(e["to"] for e in graph["edges"]
                         if e["via"] == "screen_script" and e["from"] == "screen:ui/Income.clx")
        self.assertEqual(scripts, ["js:ui/Income.clx.js", "js:ui/Income.js"])


class JobTest(Base):
    def test_a_fast_job_keeps_its_result(self):
        from rulekit import jobs
        jid = "fast-job"
        d = jobs._dir(self.work)
        store.write_json(d / f"{jid}.json", {"id": jid, "state": "running"})
        jobs.finish(self.work, jid, True, {"n": 1})
        (d / f"{jid}.pid").write_text("12345", encoding="utf-8")
        st = jobs.status(self.work, jid)
        self.assertEqual((st["state"], st["result"], st["pid"]), ("done", {"n": 1}, 12345))


class CompareTest(Base):
    def test_end_to_end_verdicts(self):
        summary = self.build_all()
        v = {r["rule_id"]: r for r in store.read_jsonl(store.path(self.work, "compare"))}
        self.assertEqual(v["G-0001"]["verdict"], "불일치")
        diff = v["G-0001"]["differences"][0]
        self.assertEqual(diff["field"], "경계")
        self.assertEqual(diff["sample"], {"input": "3044848", "guideline": True, "code": False})
        self.assertEqual(v["G-0001"]["values"][0]["values"]["code"]["queried_at"], SNAPSHOT[0]["queried_at"])
        self.assertEqual(v["G-0002"]["verdict"], "미구현 후보")
        self.assertEqual(v["G-0002"]["scope_searched"]["mode"], "entries")  # where it was looked for (design §8)
        self.assertGreater(v["G-0002"]["scope_searched"]["programs"], 0)
        self.assertEqual(v["G-0003"]["verdict"], "적용 제외(연계 시스템: 금융정보시스템)")
        self.assertEqual(v["C-0001"]["verdict"], "대응 있음")
        self.assertEqual(v["C-0002"]["verdict"], "지침 근거 없음 후보")
        g = summary["guideline_to_code"]
        self.assertEqual((g["denominator"], g["excluded"]), (2, 1))
        self.assertEqual(summary["worst"], "불일치")
        html = Path(api.report_build(self.work)["report"]).read_text(encoding="utf-8")
        self.assertIn("적용 제외", html)
        self.assertIn("3044848", html)
        self.assertIn("지침 감사 범위 지침: 77쪽", html)
        # one self-contained file: no external script/style/image, embedded data parses
        import re, json as _j
        self.assertIsNone(re.search(r'(?:src|href)\s*=\s*["\']?(?:https?:)?//', html))
        self.assertNotIn("<link", html)
        data = re.search(r'<script type="application/json" id="data">(.*?)</script>', html, re.S).group(1)
        self.assertNotIn("</", data)  # cannot close the script early
        self.assertIn("rows", _j.loads(data))

    def test_incomplete_run_is_marked_in_the_report(self):
        self.build_all()
        rows = store.read_jsonl(store.path(self.work, "guideline_assign"))
        store.write_jsonl(store.path(self.work, "guideline_assign"), rows[1:])
        self.assertFalse(compare.run(self.work)["ok"])
        summary = compare.run(self.work, allow_incomplete=True)
        self.assertTrue(summary["incomplete"])
        html = Path(api.report_build(self.work)["report"]).read_text(encoding="utf-8")
        self.assertIn("미완료 상태의 대조", html)
        self.assertIn("배정 안 된 조각 1", html)
        self.assertIn('"cr": "C-0001"', html)  # per-pair result in the drill-down data

    def test_missing_db_value_is_not_guessed(self):
        self.build_all(snapshot=False)
        v = {r["rule_id"]: r for r in store.read_jsonl(store.path(self.work, "compare"))}
        self.assertEqual(v["G-0001"]["verdict"], "판단 불가(기준값 미확보)")

    def test_equal_threshold_matches(self):
        self.build_all()
        rows = store.read_jsonl(store.path(self.work, "code_rules"))
        rows[0]["atoms"][0]["op"] = "<="
        # the code says '<': a code rule that says '<=' is refused before any comparison (review M2)
        r = api.rules_put(self.work, [rows[0]])
        self.assertFalse(r["ok"])
        self.assertIn("도구가 원자에서 읽은 비교는 <", r["problems"][0]["problem"])
        store.write_jsonl(store.path(self.work, "code_rules"), rows)
        self.assertFalse(compare.run(self.work)["ok"])  # the stored rule fails rules_check: no comparison
        # the same rule over code that really says '<=' matches
        fix = self.tmp / "fix"
        shutil.copytree(FIX, fix)
        java = fix / "server/IncomeService.java"
        java.write_text(java.read_text(encoding="utf-8").replace("recognizedIncome < limit", "recognizedIncome <= limit"),
                        encoding="utf-8")
        api.code_scan(self.work, fix)
        atom = next(a["id"] for a in store.read_jsonl(store.path(self.work, "code_atoms"))
                    if a.get("text") == "recognizedIncome <= limit")
        rows[0]["source"] = {"atoms": [atom]}
        rows[0]["atoms"][0]["code_atom"] = atom
        self.assertTrue(api.rules_put(self.work, [rows[0]])["ok"])
        api.code_scope(self.work, entries=["Income.clx"], terms=["STD:T001"])
        self.assertTrue(api.code_mark(self.work, [{"atom": DATE_KEY_ATOM, "reason": "결과 행을 찾는 결정일자 키"}])["ok"])
        res = compare.run(self.work)
        self.assertTrue(res.get("ok", True), res)
        v = {r["rule_id"]: r for r in store.read_jsonl(store.path(self.work, "compare"))}
        self.assertEqual(v["G-0001"]["verdict"], "일치")

    def test_unit_conversion(self):
        rows = compare.boundary_test("<=", compare._num(304, "만원")[0], "<=", compare._num(3040000, "원")[0], "원")
        self.assertEqual(rows, [])

    def test_unknown_boundary_never_compared(self):
        self.build_all()
        rows = store.read_jsonl(store.path(self.work, "guideline_rules"))
        rows[0]["system_boundary"] = {"value": "UNKNOWN", "evidence": {"fragment": F[0], "quote": "소득인정액이"},
                                      "reason": "어느 시스템인지 문장에 없음"}
        store.write_jsonl(store.path(self.work, "guideline_rules"), rows)
        self.assertFalse(compare.run(self.work)["ok"])  # UNKNOWN without candidates fails rules_check (M7)
        rows[0]["system_boundary"]["candidates"] = ["TARGET", "EXTERNAL"]
        store.write_jsonl(store.path(self.work, "guideline_rules"), rows)
        compare.run(self.work)
        v = {r["rule_id"]: r for r in store.read_jsonl(store.path(self.work, "compare"))}
        self.assertEqual(v["G-0001"]["verdict"], "판단 불가(경계 미확정)")
        self.assertEqual(v["C-0001"]["verdict"], "판단 불가(대응 지침의 경계 미확정)")


class InterfaceTest(Base):
    def rk(self, *args):
        env = dict(os.environ, PYTHONIOENCODING="utf-8")
        p = subprocess.run([sys.executable, "-X", "utf8", str(KIT / "rk.py"), "--work", str(self.work), *args],
                           capture_output=True, text=True, encoding="utf-8", env=env, timeout=60)
        return p.returncode, (json.loads(p.stdout) if p.stdout.strip() else None), p.stderr

    def test_cli_status_and_errors(self):
        code, out, _ = self.rk("terms", "import", "--file", str(self.tmp / "terms.json"))
        self.assertEqual((code, out["imported"]), (0, 4))
        code, out, _ = self.rk("guideline", "coverage")
        self.assertEqual(code, 2)
        self.assertIn("ingest", out["error"])
        code, out, _ = self.rk("status")
        self.assertEqual((code, out["terms_count"]["standard"]), (0, 4))

    def test_ascii_output_for_a_cp949_console(self):
        self.build_all()
        env = dict(os.environ, PYTHONIOENCODING="utf-8")
        p = subprocess.run([sys.executable, "-X", "utf8", str(KIT / "rk.py"), "--work", str(self.work), "--ascii",
                            "guideline", "coverage"], capture_output=True, env=env, timeout=60)
        self.assertTrue(all(b < 128 for b in p.stdout), p.stdout[:200])
        self.assertTrue(json.loads(p.stdout.decode("ascii"))["complete"])

    def test_job_runs_in_background(self):
        code, out, _ = self.rk("job", "start", "--", "code", "scan", "--root", str(FIX))
        self.assertEqual(code, 0)
        code, st, _ = self.rk("job", "status", out["id"], "--wait", "50")
        self.assertEqual(st["state"], "done", st)
        self.assertEqual(st["result"]["atoms"], 7)

    def test_mcp_round_trip(self):
        msgs = [
            {"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {"protocolVersion": "2025-06-18"}},
            {"jsonrpc": "2.0", "method": "notifications/initialized"},
            {"jsonrpc": "2.0", "id": 2, "method": "tools/list"},
            {"jsonrpc": "2.0", "id": 3, "method": "tools/call",
             "params": {"name": "terms_import", "arguments": {"file": str(self.tmp / "terms.json")}}},
            {"jsonrpc": "2.0", "id": 4, "method": "tools/call",
             "params": {"name": "terms_resolve", "arguments": {"words": ["recognizedIncome"]}}},
            {"jsonrpc": "2.0", "id": 5, "method": "tools/call", "params": {"name": "guideline_coverage", "arguments": {}}},
        ]
        env = dict(os.environ, PYTHONIOENCODING="utf-8")
        p = subprocess.run([sys.executable, "-X", "utf8", str(KIT / "rk.py"), "--work", str(self.work), "mcp"],
                           input="\n".join(json.dumps(m, ensure_ascii=False) for m in msgs) + "\n",
                           capture_output=True, text=True, encoding="utf-8", env=env, timeout=60)
        out = {r["id"]: r for r in map(json.loads, p.stdout.splitlines())}
        self.assertEqual(sorted(out), [1, 2, 3, 4, 5])
        self.assertEqual(out[1]["result"]["serverInfo"]["name"], "rulekit")
        names = {t["name"] for t in out[2]["result"]["tools"]}
        self.assertTrue({"terms_resolve", "code_scope", "rules_put", "compare_run", "job_status"} <= names)
        res = json.loads(out[4]["result"]["content"][0]["text"])
        self.assertEqual(res["results"][0]["id"], "STD:T001")
        self.assertTrue(out[5]["result"]["isError"])

    def test_mcp_tool_schemas_are_plain_json(self):
        for t in mcp_server.TOOLS:
            json.dumps({k: v for k, v in t.items() if k != "_fn"})
            self.assertEqual(t["inputSchema"]["type"], "object")


class BundleTest(unittest.TestCase):
    def test_text_bundle_installs_a_working_kit(self):
        tmp = Path(tempfile.mkdtemp(prefix="rkb-"))
        try:
            sys.path.insert(0, str(KIT))
            import make_bundle
            info = make_bundle.build(tmp / "rulekit-bundle.txt")
            text = (tmp / "rulekit-bundle.txt").read_text(encoding="utf-8")
            self.assertFalse(any(l.endswith((" ", "\t", "\r")) for l in text.split("\n")))
            run = lambda *a: subprocess.run([sys.executable, "-X", "utf8", *a], capture_output=True, text=True,
                                            encoding="utf-8", timeout=120)
            p = run(str(tmp / "rulekit-bundle.txt"), "install", str(tmp / "kit"))
            self.assertEqual(p.returncode, 0, p.stdout + p.stderr)
            self.assertTrue((tmp / "kit" / "rulekit" / "cli.py").exists())
            (tmp / "kit" / "rule-work").mkdir()
            p = run(str(tmp / "kit" / "rk.py"), "--work", str(tmp / "kit" / "rule-work"), "code", "scan", "--root",
                    str(tmp / "kit" / "tests" / "fixtures" / "income"))
            self.assertEqual(json.loads(p.stdout)["atoms"], 7, p.stderr)
            self.assertGreater(info["files"], 20)
            p = run(str(tmp / "rulekit-bundle.txt"), "check", str(tmp / "kit"))
            self.assertEqual(p.returncode, 0, p.stdout)
            (tmp / "kit" / "rulekit" / "cli.py").write_text("# edited\n", encoding="utf-8")
            (tmp / "kit" / "rulekit" / "store.py").unlink()
            p = run(str(tmp / "rulekit-bundle.txt"), "check", str(tmp / "kit"))
            self.assertEqual(p.returncode, 1)
            self.assertIn("DIFFERENT rulekit/cli.py", p.stdout)
            self.assertIn("MISSING rulekit/store.py", p.stdout)
            p = run(str(tmp / "rulekit-bundle.txt"), "install", str(tmp / "kit"))
            self.assertEqual(p.returncode, 0, p.stdout)
        finally:
            shutil.rmtree(tmp, ignore_errors=True)


if __name__ == "__main__":
    unittest.main()
