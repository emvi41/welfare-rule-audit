"""local-ocr pages-2 입력(설계도 §8.1): 두 저장소가 같은 바이트로 둔 계약 예제를 감사 도구 1단계가 읽는다."""
import copy
import json
import shutil
import tempfile
import unittest
from pathlib import Path

from rulekit import api, store
from rulekit import guideline as G

KIT = Path(__file__).resolve().parent.parent
EX = KIT / "contracts" / "examples"


class Pages2Test(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="rkp2-"))

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def test_ocr_example_counts_and_numbers(self):
        d = G.load_document(EX / "pages-2-ocr.json")
        self.assertEqual((d["schema"], d["page_count"]), ("local-ocr/pages-2", 4))
        p2 = d["pages"][1]
        self.assertIn("measured_chars", p2)            # 계약 문서의 추출기 글자 수를 읽는다(pages-1과 같다)
        self.assertEqual(p2["quality"]["gate"], "hold")
        self.assertEqual([n["value"] for n in p2["unsure_numbers"]], ["30"])   # 두 번째 판독과 다른 숫자만
        self.assertEqual(d["pages"][0]["unsure_numbers"], [])                # 글자층 숫자는 대상 아님

    def test_ingest_states(self):
        res = api.guideline_ingest(self.tmp, str(EX / "pages-2-ocr.json"))
        self.assertEqual(res["unsure_numbers"], 2)
        self.assertEqual(res["unsure_number_pages"], [2, 4])
        self.assertIn(2, res["held_pages"])
        led = store.read_json(store.path(self.tmp, "guideline_ledger"))
        self.assertEqual(led["docs"][""]["bookmarks"], [])
        # 문턱을 높이면 신뢰도 0.96 숫자도 대기열에 오른다
        res = api.guideline_ingest(self.tmp, str(EX / "pages-2-ocr.json"), number_conf_min=0.97)
        self.assertEqual(res["unsure_numbers"], 4)

    def test_tables_headings_bookmarks(self):
        res = api.guideline_ingest(self.tmp, str(EX / "pages-2-text-layer.json"))
        self.assertGreater(res["tables"], 0)
        self.assertGreater(res["table_fragments"], 0)
        self.assertGreater(res["headings"], 0)
        self.assertGreater(res["bookmarks"], 0)
        self.assertEqual(res["char_accounting_mismatch_pages"], [])          # 표가 있어도 글자 회계는 그대로
        nxt = api.guideline_next(self.tmp, 500)
        rows = nxt if isinstance(nxt, list) else nxt.get("fragments", nxt.get("next", []))
        tab = [f for f in rows if "table" in f]
        self.assertTrue(tab)
        grids = [f for f in tab if "table_grid" in f]
        self.assertEqual(len(grids), len({(f["page"], f["table"]) for f in tab}))   # 표마다 격자는 한 번
        g = grids[0]["table_grid"]
        self.assertEqual(len({(c["row"], c["col"]) for c in g["cells"]}), len(g["cells"]))
        self.assertTrue(any(c["rowspan"] > 1 or c["colspan"] > 1 for c in g["cells"]))     # 합친 칸이 남는다

    def test_contract_violation_refused(self):
        d = json.loads((EX / "pages-2-ocr.json").read_text(encoding="utf-8"))
        bad = copy.deepcopy(d)
        del bad["pages"][0]["gate"]
        p = self.tmp / "bad.json"
        p.write_text(json.dumps(bad, ensure_ascii=False), encoding="utf-8")
        res = api.guideline_ingest(self.tmp / "w", str(p))
        self.assertFalse(res["ok"])
        self.assertIn("pages-2 계약 위반", res["error"])
        # 같은 내용을 pages-1로 표시하면 예전처럼 읽는다(이전 형식 유지)
        old = copy.deepcopy(bad)
        old["schema"] = "local-ocr/pages-1"
        p.write_text(json.dumps(old, ensure_ascii=False), encoding="utf-8")
        self.assertEqual(G.load_document(p)["schema"], "local-ocr/pages-1")

    def test_confirm_closes_unsure_page(self):
        api.guideline_ingest(self.tmp, str(EX / "pages-2-ocr.json"))
        led = store.read_json(store.path(self.tmp, "guideline_ledger"))
        p2 = next(p for p in led["pages"] if p["page"] == 2)
        st = G.page_states(led, [{"doc": "", "page": 2, "kind": "checked", "fingerprint": p2["fingerprint"]}])
        self.assertNotIn(2, st["unsure_number_pages"])
        self.assertIn(4, st["unsure_number_pages"])


if __name__ == "__main__":
    unittest.main()
