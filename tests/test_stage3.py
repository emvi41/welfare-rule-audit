"""3단계 대조·보고서(설계도 §10.2 3-9·3-10, §10.4~§10.6, §18 M7) 시험.

- 분류: 판정 유형마다 보고서 구분 하나, 일치 네 갈래, 모르는 유형은 "분류 없음"
- 판정에 든 규칙(`Pipeline.members`)이 모든 판정 이름을 덮고, 모든 코퍼스 판정이 분류된다
- 1·2단계 → 3단계 사슬: 보고서 입력의 세 길(묶음·정렬·지침(+코드))이 각 층을 따로 돌린 판정과 같다
- 기록 근거(지침 인용·쪽, 코드 진입점 → 효과 경로 파일:줄), 규칙군 대응표, 정밀도·재현율
- HTML: 같은 모형이면 같은 바이트, 글자 이스케이프, 덩어리 확인, 크기 상한 경고, 브라우저 압축 풀기(node가 있으면)
"""
import importlib
import json
import os
import re
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

from rulekit.engine import corpus_runner as cr
from rulekit.engine import pipeline as pl
from rulekit.engine import stage3
from rulekit.engine import verdict as vd
from rulekit.engine.stage3 import base, families, html as hm, records, score

s3run = importlib.import_module("rulekit.engine.stage3.run")

HERE = Path(__file__).resolve().parent
CASES = HERE / "corpus" / "cases"


def _cases():
    for p in sorted(CASES.glob("*.json")):
        yield json.loads(p.read_text(encoding="utf-8"))


def _inputs(layer):
    if not layer or not layer.get("input"):
        return []
    return layer["input"] if isinstance(layer["input"], list) else [layer["input"]]


def _key(rows):
    return sorted((r.get("function"), r.get("verdict"), tuple(sorted(r.get("warnings") or ())))
                  for r in rows if r.get("function") not in (s3run.REPORT_ROW, "지침 장부"))


def _ir_bundles():
    for c in _cases():
        for i in _inputs(c["layers"].get("ir")):
            if i.get("format") == "ir-case-1":
                yield c["id"], i


def _case(n):
    return json.loads((CASES / f"{n:03d}.json").read_text(encoding="utf-8"))


class ClassifyTest(unittest.TestCase):
    def test_every_known_kind_has_one_category(self):
        for kind, cat in base.KIND_CATEGORY.items():
            self.assertIn(cat, base.CATEGORIES, kind)
            self.assertEqual(base.classify({"verdict": kind}), cat, kind)

    def test_match_four_ways(self):
        self.assertEqual(base.classify({"verdict": vd.V_MATCH}), base.C_MATCH)
        self.assertEqual(base.classify({"verdict": vd.V_MATCH, "warnings": ["폐쇄 세계 전제"]}), base.C_MATCH_WARNED)
        self.assertEqual(base.classify({"verdict": vd.V_MATCH, "proof": "sampled"}), base.C_MATCH_SAMPLED)
        self.assertEqual(base.classify({"verdict": vd.V_MATCH_SAMPLED}), base.C_MATCH_SAMPLED)
        self.assertEqual(base.classify({"verdict": vd.V_MATCH, "warnings": [vd.W_SAMPLED]}), base.C_MATCH_SAMPLED)
        # 제외 영역이 가장 앞: 제외 영역 밖에서만 일치
        self.assertEqual(base.classify({"verdict": vd.V_MATCH, "excluded": ["특칙 충돌"], "proof": "sampled",
                                        "warnings": ["x"]}), base.C_MATCH_EXCL)

    def test_unknown_kind_is_kept(self):
        self.assertEqual(base.classify({"verdict": "새 판정"}), base.C_OTHER)

    def test_label(self):
        self.assertEqual(base.label({"verdict": vd.V_WIDE, "subtypes": ["a"], "excluded": ["e"]}),
                         "제외 영역 밖에서 넓음(a)")
        self.assertEqual(base.label({"verdict": vd.V_UNKNOWN, "excluded": ["e"]}), vd.V_UNKNOWN)
        self.assertEqual(base.label({"verdict": vd.V_MATCH, "label": "엔진 이름"}), "엔진 이름")


class MembersTest(unittest.TestCase):
    def test_members_cover_every_verdict_and_every_verdict_is_classified(self):
        n = 0
        for cid, b in _ir_bundles():
            with self.subTest(case=cid):
                p = pl.Pipeline(pl.load(b))
                out = p.run()
                mem = p.members()
                ids = {r.id for r in p.b.rules}
                for o in out:
                    n += 1
                    self.assertNotEqual(base.classify(o), base.C_OTHER, (cid, o["function"], o["verdict"]))
                    if o["function"].startswith("병합:"):
                        continue
                    self.assertIn(o["function"], mem, (cid, o["function"]))
                    m = mem[o["function"]]
                    self.assertTrue(m["guide"] or m["code"], (cid, o["function"]))
                    self.assertLessEqual(set(m["guide"]) | set(m["code"]), ids)
                    if o["verdict"] == pl.V_CODE_ONLY:
                        self.assertFalse(m["guide"])
                    if o["verdict"] == pl.V_UNIMPL:
                        self.assertFalse(m["code"])
        self.assertGreater(n, 100)

    def test_members_do_not_change_verdicts(self):
        for cid, b in list(_ir_bundles())[:40]:
            p = pl.Pipeline(pl.load(b))
            p.members()
            self.assertEqual(p.run(), pl.Pipeline(pl.load(b)).run(), cid)


class ChainTest(unittest.TestCase):
    """보고서 입력의 세 길이 각 층을 따로 돌린 판정과 같다(1·2단계 → 3단계)."""

    def test_report_equals_layer_outputs(self):
        n = 0
        for c in _cases():
            ways = (("align", lambda i: {"align": i}), ("guideline", lambda i: {"guide": i, "code": i.get("code")}),
                    ("ir", lambda i: {"bundle": i}))
            for layer, mk in ways:
                for i in _inputs(c["layers"].get(layer)):
                    if layer == "guideline" and not i.get("code"):
                        continue
                    if layer == "ir" and i.get("format") != "ir-case-1":
                        continue
                    direct = cr.run(layer, i)
                    rows = stage3.run(dict({"format": base.FORMAT}, **mk(i)))
                    n += 1
                    with self.subTest(case=c["id"], layer=layer):
                        self.assertEqual(_key(direct if isinstance(direct, list) else [direct]), _key(rows))
                        self.assertEqual(rows[-1]["value"]["HTML 확인"], "통과")
                        self.assertNotIn(base.C_OTHER, rows[-1]["value"]["구분별"])
        self.assertGreater(n, 140)

    def test_guide_and_code_sources_end_to_end(self):
        """사례 1: 지침 글(1단계)과 합성 소스(2단계)에서 바로 보고서. IR층 정답과 같은 판정·반례, 근거가 양쪽에 있다."""
        c = _case(1)
        g = dict(_inputs(c["layers"]["guideline"])[0])
        g.pop("code")
        code = _inputs(c["layers"]["code"])[0]
        m = stage3.build({"format": base.FORMAT, "guide": g, "code": code})
        want = _inputs(c["layers"]["ir"]) and c["layers"]["ir"]["expect"]
        want = want[0] if isinstance(want, list) else want
        r = [x for x in m["records"] if x["function"] == want["function"]][0]
        self.assertEqual(r["verdict"], want["verdict"])
        self.assertTrue(r["counterexample_ok"])
        self.assertTrue(all(x.get("quote") and x.get("page") for x in r["guide"]))
        ev = r["code"][0]["evidence"][0]
        self.assertEqual(ev["entry"], r["code"][0]["entry"])
        self.assertTrue(ev["statement_at"])
        self.assertTrue(any(re.search(r"\.java:\d+$", s["at"]) for s in ev["steps"]), ev)
        self.assertTrue(any(n.startswith("지침 장부") for n in m["notes"]))

    def test_one_source_only(self):
        b = next(_ir_bundles())[1]
        with self.assertRaises(stage3.Stage3Error):
            stage3.build({"format": base.FORMAT, "bundle": b, "guide": {}})
        with self.assertRaises(stage3.Stage3Error):
            stage3.build({"format": "x", "bundle": b})


class RecordsTest(unittest.TestCase):
    def test_sorted_by_category_then_name_and_duplicate_names_numbered(self):
        outs = [{"function": "b", "verdict": vd.V_MATCH}, {"function": "a", "verdict": vd.V_WIDE},
                {"function": "a", "verdict": vd.V_WIDE}, {"function": "c", "verdict": "새 판정"}]
        recs = records.make(outs, {}, {})
        self.assertEqual([r["id"] for r in recs], ["a", "a#2", "b", "c"])
        self.assertEqual(recs[-1]["category"], base.C_OTHER)
        self.assertNotIn("guide", recs[0])                 # 규칙에 없는 근거는 지어내지 않는다

    def test_contradictions_become_guide_internal_records(self):
        cid, b = next(_ir_bundles())
        rid = [r["id"] for r in b["rules"] if r.get("side") == "guide"][0]
        m = stage3.build({"format": base.FORMAT, "bundle": b, "contradictions": [[rid, "없는 규칙"]]})
        r = [x for x in m["records"] if x["verdict"] == s3run.V_CONTRADICTION][0]
        self.assertEqual(r["category"], base.C_GUIDE)
        self.assertEqual([g["rule"] for g in r["guide"]], [rid])


class FamiliesTest(unittest.TestCase):
    def _rec(self, fn, cat, guide=(), code=()):
        return {"function": fn, "category": cat, "guide": [{"rule": x} for x in guide] or None,
                "code": [{"rule": x} for x in code] or None}

    def test_groups_coverage_and_shared(self):
        recs = [self._rec("T:PAY=Y@DECIDE", base.C_MATCH, ["g1", "g2"], ["c1"]),
                self._rec("T:SUP=Y@DECIDE", base.C_UNIMPL, ["g3"]),
                self._rec("T:SUP=N@DECIDE", base.C_NOT_COMPARED, ["g4"]),
                self._rec("code:T:SUP=H@DECIDE", base.C_CODE_ONLY, (), ["c2"])]
        for r in recs:
            r.update({k: v for k, v in r.items() if v is not None})
            for k in ("guide", "code"):
                if r[k] is None:
                    del r[k]
        groups = [{"outline": "가", "effect": "T:PAY@DECIDE", "program": "P", "rules": ["g1"]},
                  {"outline": "나", "effect": "T:PAY@DECIDE", "program": "P", "rules": ["g2"]},
                  {"outline": "다", "effect": "T:SUP@DECIDE", "program": "", "rules": ["g3", "g4"]}]
        fams = families.make(recs, groups, {})
        by = {f["name"]: f for f in fams}
        self.assertEqual(by["가"]["total"], 1)
        self.assertEqual((by["나"]["total"], by["나"]["shared"]), (0, 1))      # 판정은 앞 묶음에서만 센다
        self.assertIsNone(by["나"]["guide_rate"])
        # 다: 지침 함수 둘 중 적용 제외는 분모에서 빼고, 미구현 후보는 덮이지 않음. 코드 단독은 같은 효과로 들어온다
        self.assertEqual((by["다"]["guide_functions"], by["다"]["guide_covered"]), (1, 0))
        self.assertEqual((by["다"]["code_functions"], by["다"]["code_covered"], by["다"]["code_rate"]), (1, 0, 0.0))
        self.assertEqual(recs[0]["families"], [by["나"]["id"]])
        mem = families.members(recs, fams)
        self.assertEqual(mem[by["나"]["id"]], [recs[0]])
        tot = families.totals(fams)
        self.assertEqual((tot["guide_functions"], tot["guide_covered"], tot["code_functions"]), (2, 1, 2))

    def test_fallback_by_effect_and_program(self):
        recs = [{"function": "T:PAY=Y@DECIDE", "category": base.C_MATCH, "guide": [{"rule": "g"}],
                 "code": [{"rule": "c"}]},
                {"function": "code:T:PAY=N@DECIDE", "category": base.C_CODE_ONLY, "code": [{"rule": "c2"}]}]
        rule_data = {"g": {"context": {"program": "P"}}, "c": {"context": {"program": "P"}},
                     "c2": {"context": {"program": "P"}}}
        fams = families.make(recs, None, rule_data)
        self.assertEqual(len(fams), 1)
        self.assertEqual((fams[0]["effect"], fams[0]["program"], fams[0]["total"]), ("T:PAY@DECIDE", "P", 2))


class ScoreTest(unittest.TestCase):
    def test_precision_recall_by_kind(self):
        pred = [{"function": "a", "verdict": "넓음"}, {"function": "b", "verdict": "일치"},
                {"function": "c", "verdict": "넓음"}, {"function": "x", "verdict": "일치"}]
        gold = [{"function": "a", "verdict": "넓음"}, {"function": "b", "verdict": "좁음"},
                {"function": "c", "verdict": "넓음"}, {"function": "d", "verdict": "좁음"}]
        s = score.score(pred, gold)
        self.assertEqual(s["by_kind"]["넓음"], {"tp": 2, "fp": 0, "fn": 0, "precision": 1.0, "recall": 1.0})
        self.assertEqual(s["by_kind"]["좁음"], {"tp": 0, "fp": 0, "fn": 2, "precision": None, "recall": 0.0})
        self.assertEqual(s["by_kind"]["일치"]["fp"], 2)
        self.assertEqual((s["agree"], s["total"], s["missing"], s["extra"]), (2, 5, ["d"], ["x"]))
        with self.assertRaises(ValueError):
            score.score(pred + pred[:1], gold)

    def test_report_scores_corpus_gold(self):
        """보고서층 사례의 정답표로 판정 유형별 지표가 모형과 HTML에 들어간다."""
        c = _case(119)
        i = dict(_inputs(c["layers"]["report"])[0])
        gold = [{"function": e["function"], "verdict": e["verdict"]} for e in c["layers"]["report"]["expect"][0]
                if e["function"] != s3run.REPORT_ROW]
        m = stage3.build(dict(i, gold=gold))
        self.assertEqual(m["score"]["agree"], len(gold))
        self.assertIn("정답표 대조", stage3.render(m))


class CorpusScoreTest(unittest.TestCase):
    def test_every_verdict_kind_scored_on_the_corpus(self):
        """M7 완료 기준의 측정 경로: 코퍼스 전체를 판정 유형별로 센다(합성 사례라 모두 맞아야 한다)."""
        from tests.scale import score_corpus
        pred, gold = score_corpus.collect()
        s = score.score(pred, gold)
        self.assertEqual(s["agree"], s["total"], s["confusion"])
        self.assertGreaterEqual(len(s["by_kind"]), 15)


class HtmlTest(unittest.TestCase):
    def _model(self, **cfg):
        return stage3.build(dict(_inputs(_case(119)["layers"]["report"])[0], config=cfg))

    def test_same_model_same_bytes(self):
        a, b = stage3.render(self._model()), stage3.render(self._model())
        self.assertEqual(a, b)
        self.assertEqual(s3run.check_html(self._model(), a), [])

    def test_text_is_escaped(self):
        m = self._model(title='<script>alert("x")</script>', subtitle="a&b")
        t = stage3.render(m)
        self.assertNotIn('<script>alert', t)
        self.assertIn("&lt;script&gt;alert(&quot;x&quot;)&lt;/script&gt;", t)
        self.assertIn("a&amp;b", t)
        # 덩어리는 base64라 </script>가 끼어들 수 없다
        for blob in re.findall(r'id="d-[^"]+">([^<]*)</script>', t):
            self.assertRegex(blob, r"^[A-Za-z0-9+/=]*$")

    def test_check_html_finds_missing_or_changed_chunks(self):
        m = self._model()
        t = stage3.render(m)
        fid = m["families"][0]["id"]
        cut = re.sub(rf'<script type="application/octet-stream" id="d-{fid}">[^<]*</script>', "", t)
        self.assertIn(f"덩어리 없음: {fid}", s3run.check_html(m, cut))
        other = hm.chunk([{"function": "다른 것"}])
        swapped = re.sub(rf'(id="d-{fid}">)[^<]*', lambda x: x.group(1) + other, t)
        self.assertIn(f"덩어리 내용 다름: {fid}", s3run.check_html(m, swapped))

    def test_size_cap_alert(self):
        m = self._model()
        t = stage3.render(m, max_bytes=100)
        self.assertIn("상한 100바이트를 넘음", t)
        self.assertEqual(len(m["alerts"]), 1)

    def test_chunk_round_trip(self):
        recs = [{"function": "한글 <b>&", "n": 1, "x": [1, 2]}]
        self.assertEqual(hm.unchunk(hm.chunk(recs)), recs)


def _node():
    return os.environ.get("RULEKIT_NODE") or shutil.which("node")


@unittest.skipUnless(_node(), "node 없음: 브라우저 압축 풀기 시험 건너뜀")
class BrowserDecodeTest(unittest.TestCase):
    """보고서 스크립트가 문법에 맞고, 그 `load`가 덩어리를 브라우저 API(atob·Blob·DecompressionStream)로 풀어
    모형과 같은 기록을 낸다(node 18+는 같은 API를 갖는다)."""

    def test_page_script_parses_and_load_decodes(self):
        m = stage3.build(dict(_inputs(_case(119)["layers"]["report"])[0]))
        t = stage3.render(m)
        js = re.findall(r"<script>(.*?)</script>", t, re.S)[-1]
        fid = m["families"][0]["id"]
        blob = re.search(rf'id="d-{fid}">([^<]*)</script>', t).group(1)
        load = re.search(r"async function load\(id\)\{.*?\n\}\n", js, re.S).group(0)
        prog = ("var document={getElementById:function(i){return i==='d-%s'?{textContent:%s}:null;}};\n%s\n"
                "load('%s').then(function(r){process.stdout.write(JSON.stringify(r));});\n"
                % (fid, json.dumps(blob), load, fid))
        with tempfile.TemporaryDirectory() as td:
            page = Path(td, "page.js")
            page.write_text(js, encoding="utf-8")
            chk = subprocess.run([_node(), "--check", str(page)], capture_output=True, text=True)
            self.assertEqual(chk.returncode, 0, chk.stderr)
            f = Path(td, "load.js")
            f.write_text(prog, encoding="utf-8")
            r = subprocess.run([_node(), str(f)], capture_output=True, text=True, encoding="utf-8")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(json.loads(r.stdout), m["records_by_family"][fid])


if __name__ == "__main__":
    unittest.main()
