"""M9 두 저장소 통합 시험(설계도 §14, §18 M9 "계약 왕복"): local-ocr-mcp가 실제 지침으로 낸 결과를 이 도구가 받는다.

local-ocr-mcp 작업본(`LOCAL_OCR_MCP` 또는 `../local-ocr-mcp`)의 `results/*/pages-2.json`(50MB를 넘으면 `.gz`)마다 본다.
CI는 그 저장소의 main을 `_peer/local-ocr-mcp`에 받아 두고 돌린다. 작업본이 없으면 건너뛴다.

- 시간: 1단계 넣기(`guideline ingest`, 명령 그대로)가 문서마다 정해진 시간 안에 끝난다(숫자 많은 쪽에서 멈추던 결함의 회귀).
- 쪽: 쪽 수가 PDF 쪽 수와 같고 1부터 빠짐없으며, 쪽 글이 OCR 결과와 글자까지 같다.
- 글자 회계: 조각이 쪽 글자를 모두 담고 OCR이 센 글자 수와 이 도구가 센 글자 수가 같다(불일치 쪽 0).
- 판정 전달: OCR이 pass가 아니라고 한 쪽과 이 도구가 사람 확인으로 잡은 쪽이 같다.
- 분절: 엔진 지침 경로(`guidepath.segment`)가 같은 조각을 같은 수로 낸다.
- 같은 결과 폴더의 `pages.json`(pages-1)은 쪽 글이 pages-2와 같다.

수치(쪽 수, 확인 필요 쪽 수)는 OCR 쪽이 바뀌면 바뀌므로 고정하지 않고 두 저장소 사이의 관계만 본다.
"""
import gzip
import json
import os
import shutil
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path

from rulekit import guideline as gl
from rulekit.engine.guidepath.markers import MarkerSet
from rulekit.engine.guidepath.segment import fragments

ROOT = Path(__file__).resolve().parent.parent
LIMIT = float(os.environ.get("RULEKIT_INGEST_LIMIT", "120"))   # 문서 하나 넣기 시간 상한(초). 지금 545쪽 2~3초


def peer() -> Path:
    return Path(os.environ.get("LOCAL_OCR_MCP") or ROOT.parent / "local-ocr-mcp")


def results() -> list:
    out = []
    for d in sorted((peer() / "results").glob("*")):
        for name in ("pages-2.json", "pages-2.json.gz"):
            if (d / name).is_file():
                out.append(d / name)
                break
    return out


def _key(k) -> int:
    return int(str(k).rsplit("/", 1)[-1])


class TwoReposTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.docs = results()
        if not cls.docs:
            raise unittest.SkipTest("local-ocr-mcp 결과 없음(LOCAL_OCR_MCP로 작업본 지정)")
        cls.tmp = Path(tempfile.mkdtemp(prefix="rk-two-"))

    @classmethod
    def tearDownClass(cls):
        shutil.rmtree(cls.tmp, ignore_errors=True)

    def plain(self, src: Path) -> Path:
        if src.suffix != ".gz":
            return src
        out = self.tmp / src.parent.name / src.stem
        if not out.is_file():
            out.parent.mkdir(parents=True, exist_ok=True)
            with gzip.open(src, "rb") as f, open(out, "wb") as g:
                shutil.copyfileobj(f, g)
        return out

    def test_ingest_command_in_time(self):
        for src in self.docs:
            with self.subTest(src.parent.name):
                work = self.tmp / ("work-" + src.parent.name)
                t = time.monotonic()
                r = subprocess.run([sys.executable, "-X", "utf8", str(ROOT / "rk.py"), "--work", str(work),
                                    "guideline", "ingest", "--pages", str(self.plain(src))],
                                   capture_output=True, text=True, encoding="utf-8", timeout=LIMIT * 2)
                took = time.monotonic() - t
                self.assertEqual(r.returncode, 0, r.stderr[-2000:])
                self.assertLess(took, LIMIT, f"넣기 {took:.1f}초")
                print(f"\n두 저장소: {src.parent.name} 넣기 {took:.1f}초")

    def test_pages_accounting_and_gate(self):
        for src in self.docs:
            with self.subTest(src.parent.name):
                path = self.plain(src)
                raw = json.loads(path.read_text(encoding="utf-8-sig"))
                doc = gl.load_document(path)                     # 계약 스키마 검사 포함(어기면 예외)
                n = raw["page_count"]
                self.assertEqual(doc["page_count"], n)
                self.assertEqual([p["page"] for p in doc["pages"]], list(range(1, n + 1)))
                self.assertEqual([p["text"] for p in doc["pages"]], [p["text"] for p in raw["pages"]])
                led = gl.build_ledger(doc["pages"], doc="g", page_count=doc["page_count"])
                st = gl.page_states(led, [])
                self.assertEqual(st["char_accounting_mismatch_pages"], [])
                self.assertEqual(st["missing_source_pages"], [])
                self.assertEqual(st["pages_beyond_count"], [])
                self.assertEqual(led["docs"]["g"]["page_gaps"], [])
                peer_hold = {p["page"] for p in raw["pages"] if p["gate"]["result"] != "pass" and p["chars"]}
                self.assertEqual({_key(k) for k in st["held_pages"]}, peer_hold)
                frs = fragments({"id": "g", "pages": doc["pages"]}, MarkerSet(None))
                self.assertEqual(len(frs), len(led["fragments"]))
                self.assertEqual([f.text for f in frs], [f["text"] for f in led["fragments"]])
                print(f"\n두 저장소: {src.parent.name} {n}쪽, 조각 {len(frs)}, OCR 보류 {len(peer_hold)}쪽 = 도구 확인 대상, "
                      f"저신뢰 숫자 쪽 {len(st['unsure_number_pages'])}")

    def test_pages1_same_text(self):
        for src in self.docs:
            p1 = src.parent / "pages.json"
            if not p1.is_file():
                continue
            with self.subTest(src.parent.name):
                a = gl.load_document(p1)
                b = gl.load_document(self.plain(src))
                self.assertIn(a["schema"], gl.PAGE_SCHEMAS)
                self.assertEqual([p["text"] for p in a["pages"]], [p["text"] for p in b["pages"]])


if __name__ == "__main__":
    unittest.main()
