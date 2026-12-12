"""전체 규모 메모리를 줄인 변경이 결과를 바꾸지 않는지(설계도 §20.30, M9).

- 정렬 층(`Rewriter`): 입력 묶음을 고치지 않고, 바꾸지 않은 조건은 입력 객체를 그대로 쓴다. 같은 입력이면 같은 출력.
- 규칙 읽기(`Rule.from_dict(lean=True)`): 원래 조건 사전을 두지 않아도 `to_dict`·판정 지문(3-10)이 같다.
- 묶음 읽기(`pipeline.load(consume=True)`): 읽은 결과·판정이 같고, 묶음 목록의 자리를 모두 비운다.
- 보고서 덩어리: 기록 하나씩 흘려 압축한 것이 한 번에 압축한 것과 같은 바이트, 흘려 대조(`same_text`)가 다른 내용을
  잡고, 압축만 다른 같은 내용은 확인을 통과한다.
"""
import copy
import base64
import importlib
import json
import random
import unittest
import zlib
from pathlib import Path

from rulekit.engine import align, pipeline as pl, stage3
from rulekit.engine.ir import Rule, canon_json
from rulekit.engine.stage3 import html as hm, review as rv

s3run = importlib.import_module("rulekit.engine.stage3.run")
CASES = Path(__file__).resolve().parent / "corpus" / "cases"


def _inputs(fmt):
    for p in sorted(CASES.glob("*.json")):
        c = json.loads(p.read_text(encoding="utf-8"))
        for layer in c["layers"].values():
            ins = (layer or {}).get("input")
            for i in (ins if isinstance(ins, list) else [ins] if ins else []):
                if isinstance(i, dict) and i.get("format") == fmt:
                    yield c["id"], i


def _bundles():
    yield from _inputs("ir-case-1")
    for cid, a in _inputs("align-1"):
        yield f"{cid}/정렬", align.build(copy.deepcopy(a))["bundle"]


class RewriterSharingTest(unittest.TestCase):
    def test_input_is_not_changed_and_output_is_stable(self):
        n = 0
        for cid, a in _inputs("align-1"):
            before = canon_json(a)
            first = align.build(a)
            self.assertEqual(canon_json(a), before, f"{cid}: 입력 묶음이 바뀜")
            again = align.build(copy.deepcopy(a))
            self.assertEqual(canon_json(first["bundle"]), canon_json(again["bundle"]), cid)
            n += 1
        self.assertGreater(n, 5)

    def test_unchanged_conditions_are_the_input_objects(self):
        shared = 0
        for cid, a in _inputs("align-1"):
            src = {r["id"]: r for r in a["bundle"].get("rules") or ()}
            out = align.build(a)["bundle"]
            for r in out.get("rules") or ():
                w = src.get(r["id"], {}).get("when")
                if isinstance(w, dict) and canon_json(w) == canon_json(r.get("when")):
                    self.assertIs(r["when"], w, f"{cid} {r['id']}: 바뀌지 않은 조건을 새로 만듦")
                    shared += 1
        self.assertGreater(shared, 0)


class LeanRuleTest(unittest.TestCase):
    def test_lean_rule_keeps_to_dict_and_content(self):
        n = 0
        for cid, b in _bundles():
            for d in b.get("rules") or ():
                full, lean = Rule.from_dict(d), Rule.from_dict(d, lean=True)
                self.assertEqual(lean, full)
                self.assertNotIn("when", lean.data)
                self.assertEqual(lean.to_dict(), full.to_dict(), f"{cid} {d['id']}")
                self.assertEqual(lean.content_json, canon_json({k: v for k, v in d.items() if k != "id"}))
                self.assertEqual(lean.content_json, full.content_json)
                n += 1
        self.assertGreater(n, 100)

    def test_fingerprints_are_the_same(self):
        n = 0
        for cid, b in _bundles():
            full = {r["id"]: Rule.from_dict(r) for r in b.get("rules") or ()}
            lean = {r["id"]: Rule.from_dict(r, lean=True) for r in b.get("rules") or ()}
            members = {"f": {"guide": [k for k, r in full.items() if r.side == "guide"],
                             "code": [k for k, r in full.items() if r.side == "code"]}}
            rec = {"function": "f", "verdict": "x"}
            self.assertEqual(rv.fingerprint(rec, members, lean), rv.fingerprint(rec, members, full), cid)
            raw = {r["id"]: r for r in b["rules"]}             # 사전 규칙(IR 아님)도 같은 지문
            self.assertEqual(rv.fingerprint(rec, members, raw), rv.fingerprint(rec, members, full), cid)
            n += 1
        self.assertGreater(n, 20)


class ConsumeLoadTest(unittest.TestCase):
    def test_same_bundle_same_verdicts_and_lists_emptied(self):
        n = 0
        for cid, b in _bundles():
            keep = pl.load(copy.deepcopy(b))
            d = copy.deepcopy(b)
            used = pl.load(d, consume=True)
            for k in ("terms", "rules", "paths", "path_ctx", "reads", "pairs"):
                self.assertEqual(getattr(used, k), getattr(keep, k), f"{cid} {k}")
            self.assertEqual([r.data for r in used.rules], [r.data for r in keep.rules], cid)
            for k in ("rules", "paths", "reads"):
                self.assertTrue(all(x is None for x in d.get(k) or ()), f"{cid} {k}: 자리가 남음")
            self.assertEqual(canon_json(pl.Pipeline(used).run()), canon_json(pl.Pipeline(keep).run()), cid)
            n += 1
        self.assertGreater(n, 20)

    def test_report_does_not_consume_a_given_bundle(self):
        cid, b = next(_inputs("ir-case-1"))
        data = {"format": stage3.FORMAT, "bundle": b}
        before = canon_json(b)
        stage3.build(data)
        self.assertEqual(canon_json(b), before)


class StreamedChunkTest(unittest.TestCase):
    @staticmethod
    def _one_shot(records, level=9):
        raw = json.dumps(records, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode("utf-8")
        return base64.b64encode(zlib.compress(raw, level)).decode("ascii")

    def _records(self, rng):
        words = ["판단 불가", "T:AGE", "self", "<", "경로", "x" * 40, " ", "😀"]

        def v(depth=0):
            if depth > 3 or rng.random() < 0.3:
                return rng.choice([rng.randint(-10 ** 9, 10 ** 9), rng.random(), rng.choice(words), None, True])
            if rng.random() < 0.5:
                return [v(depth + 1) for _ in range(rng.randint(0, 5))]
            return {rng.choice(words) + str(rng.randint(0, 9)): v(depth + 1) for _ in range(rng.randint(0, 5))}
        recs = [v() for _ in range(rng.randint(0, 20))]
        return recs * rng.choice((1, 1, 40))

    def test_streamed_equals_one_shot_and_detects_changes(self):
        rng = random.Random(30)
        for _ in range(120):
            recs = self._records(rng)
            blob = hm.chunk(recs)
            self.assertEqual(blob, self._one_shot(recs))
            self.assertEqual(hm.unchunk(blob), recs)
            self.assertTrue(hm.same_text(blob, recs))
            self.assertFalse(hm.same_text(blob, recs + [0]))
            if recs:
                self.assertFalse(hm.same_text(blob, recs[:-1]))
        self.assertFalse(hm.same_text("not base64!", []))
        self.assertFalse(hm.same_text(base64.b64encode(b"xx").decode(), []))

    def test_check_html_accepts_other_compression_of_same_content(self):
        recs = [{"function": "T:A=1", "category": "일치", "id": "a"}]
        model = {"families": [{"id": "F0001"}], "records_by_family": {"F0001": recs},
                 "summary": {"by_category": {}}}
        for blob, ok in ((self._one_shot(recs, 1), True), (hm.chunk(recs + recs), False)):
            text = f'<script type="application/octet-stream" id="d-F0001">{blob}</script>'
            self.assertEqual(s3run.check_html(model, text) == [], ok)


if __name__ == "__main__":
    unittest.main()
