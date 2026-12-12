"""M10 파일럿 도구(설계도 §13.4): 표본·답안지·집계와 집계만 내보내기."""
import copy
import json
import random
import unittest

from rulekit import api
from rulekit.engine.pilot import base as B, measure as M, population as P, run as R, sample as S, sheets as SH
from rulekit.engine.stage3 import base as sb
from rulekit.engine.work import layout as EL

from tests import test_engine_work as TW


def _pop_records(n_fn=60, seed=3):
    """합성 모집단과 판정 기록: 함수마다 지침 규칙 1~2개, 코드 효과 지점 1~3개(사업 둘로 나눔)."""
    rng = random.Random(seed)
    pop, recs = [], []
    cats = list(sb.CATEGORIES)
    for i in range(n_fn):
        prog = "A" if i % 2 else "B"
        term = f"T:E{i % 7}"
        g = [f"g{i}a"] + ([f"g{i}b"] if i % 3 == 0 else [])
        c = [f"c{i}_{k}" for k in range(1 + i % 3)]
        for r in g:
            pop.append({"item": f"G-{r}", "side": "guide", "rules": [r], "target": "SYSTEM" if i % 5 else "EXTERNAL",
                        "terms": [term], "effects": [f"{term} GRANT"], "program": prog, "stage": "s",
                        "doc": "지침", "page": i, "quote": f"인용 {i}"})
        for r in c:
            pop.append({"item": f"C-{r}", "side": "code", "rules": [r], "entry": f"/e{i}/{r}", "terms": [term],
                        "effects": [f"{term} GRANT"], "program": prog, "stage": "s"})
        if i % 11 == 10:
            continue                                       # 판정에 들지 않은 함수(판정 없음)
        cat = cats[rng.randrange(len(cats))]
        recs.append({"id": f"F{i}", "function": f"F{i}", "category": cat, "label": cat, "verdict": cat,
                     "guide": [{"rule": r, "doc": "지침", "page": i, "quote": f"인용 {i}"} for r in g],
                     "code": [{"rule": r, "entry": f"/e{i}/{r}"} for r in c]})
    pop.sort(key=lambda x: x["item"])
    return pop, recs


def _oracle(key, recs, flip=()):
    """도구 묶음을 그대로 답으로(flip 번호는 다른 답으로) 채운 답."""
    tg = M.tool_groups(recs)
    by_id = {r["id"]: r for r in recs}
    prec, rec = {}, {}
    for e in key["precision"]:
        g = B.group(by_id[e["record"]]["category"])
        a = B.as_answer(g) if g in B.ANSWERS else B.A_UNSURE
        prec[e["no"]] = {"answer": a, "minutes": 2.0, "memo": ""}
    for e in key["recall"]:
        g = B.first(set().union(*(tg.get(x, set()) for x in e["rules"])))
        a = B.as_answer(g) if B.as_answer(g) in B.ANSWERS else B.A_UNSURE
        if a in B.NOT_FOR_SIDE[e["side"]]:
            a = B.A_UNSURE
        if e["no"] in flip:
            a = B.G_MATCH if a != B.G_MATCH else B.G_MISMATCH
        rec[e["no"]] = {"answer": a, "minutes": 3.0, "memo": ""}
    return prec, rec


class BaseTest(unittest.TestCase):
    def test_every_report_category_has_a_group_and_answers_are_groups(self):
        self.assertEqual(set(B.CATEGORY_GROUP), set(sb.CATEGORIES))
        self.assertTrue(set(B.ANSWERS) - {B.A_UNSURE} <= set(B.GROUPS))
        self.assertTrue(set(B.DEFECT_ANSWERS) <= set(B.DEFECT_TOOL))

    def test_wilson_interval_known_values(self):
        self.assertIsNone(B.wilson(0, 0))
        lo, hi = B.wilson(90, 100)
        self.assertAlmostEqual(lo, 0.8256, places=3)       # 윌슨 구간 공식값
        self.assertAlmostEqual(hi, 0.9448, places=3)
        self.assertEqual(B.wilson(0, 10)[0], 0.0)
        self.assertEqual(B.wilson(10, 10)[1], 1.0)
        for n in (1, 5, 37):
            for k in range(n + 1):
                lo, hi = B.wilson(k, n)
                self.assertTrue(0 <= lo <= k / n <= hi <= 1)

    def test_first_prefers_a_defect_and_same_counts_candidate_as_mismatch(self):
        self.assertEqual(B.first({B.G_MATCH, B.G_CANDIDATE}), B.G_CANDIDATE)
        self.assertEqual(B.first({B.G_OTHER, B.G_MATCH}), B.G_MATCH)
        self.assertEqual(B.first(set()), B.G_NONE)
        self.assertTrue(B.same(B.G_CANDIDATE, B.G_MISMATCH))
        self.assertFalse(B.same(B.G_MISMATCH, B.G_CANDIDATE))


class SampleTest(unittest.TestCase):
    def setUp(self):
        self.pop, self.recs = _pop_records()
        self.cfg = S.check_config({"seed": 7, "precision_n": 12, "recall_n": 10, "recall_guide_share": 0.4,
                                   "strata": [{"name": "가 사업", "program": ["A"]}, {"name": "나 사업", "program": ["B"]}]})

    def test_same_config_same_sample_and_seed_changes_it(self):
        a = S.draw(self.pop, self.recs, self.cfg)
        b = S.draw(copy.deepcopy(self.pop)[::-1], list(reversed(self.recs)), self.cfg)
        self.assertEqual(a, b)                             # 입력 순서와 무관
        c = S.draw(self.pop, self.recs, dict(self.cfg, seed=8))
        self.assertNotEqual([e["record"] for e in a["precision"]], [e["record"] for e in c["precision"]])

    def test_counts_per_stratum_targets_and_share(self):
        k = S.draw(self.pop, self.recs, self.cfg)
        for i in range(2):
            p = [e for e in k["precision"] if e["stratum"] == i]
            self.assertEqual(len(p), min(12, k["counts"]["precision_pool"][i]))
            r = [e for e in k["recall"] if e["stratum"] == i]
            self.assertEqual(len(r), 10)
            self.assertEqual(sum(e["side"] == "guide" for e in r), 4)
        guide_items = {it["item"]: it for it in self.pop}
        self.assertTrue(all(guide_items[e["item"]]["target"] == "SYSTEM" for e in k["recall"] if e["side"] == "guide"))
        self.assertEqual(sorted(int(e["no"][1:]) for e in k["recall"]), list(range(1, len(k["recall"]) + 1)))

    def test_short_side_gives_the_rest_to_the_other(self):
        cfg = dict(self.cfg, recall_n=10_000)
        k = S.draw(self.pop, self.recs, cfg)
        pool = k["counts"]["recall_pool"]
        self.assertEqual(len(k["recall"]), sum(p["guide"] + p["code"] for p in pool))

    def test_recall_rows_are_blind_to_tool_verdicts(self):
        k = S.draw(self.pop, self.recs, self.cfg)
        tool = {r[f] for r in self.recs for f in ("label", "category", "verdict", "function", "id")}
        for e in k["recall"]:
            self.assertEqual(list(e["row"]), S.RECALL_COLUMNS)
            for v in e["row"].values():
                self.assertNotIn(v, tool)
            self.assertNotIn("record", e)

    def test_bad_config_is_refused(self):
        for bad in ({"precision_n": -1}, {"recall_guide_share": 2}, {"targets": []}, {"extra": 1},
                    {"strata": [{"name": "x", "programme": ["A"]}]}, {"strata": [{"name": "x"}, {"name": "x"}]},
                    {"strata": [{"name": "x", "term": "T"}]}):
            with self.assertRaises(B.PilotError, msg=bad):
                S.check_config(bad)


class SheetTest(unittest.TestCase):
    def setUp(self):
        import tempfile
        from pathlib import Path
        self.d = tempfile.TemporaryDirectory()
        self.p = Path(self.d.name) / "r.tsv"
        self.rows = {"R1": {"번호": "R1", "층": "가", "종류": "지침 규칙", "역할": "E/GRANT", "효과": "T:A GRANT", "근거": "탭\t있는\n인용"},
                     "R2": {"번호": "R2", "층": "가", "종류": "코드 효과", "역할": "E/GRANT", "효과": "T:B GRANT", "근거": "진입점 /x"}}
        SH.write(self.p, S.RECALL_COLUMNS, list(self.rows.values()), ["안내"])
        self.side = {"R1": "guide", "R2": "code"}

    def tearDown(self):
        self.d.cleanup()

    def _fill(self, fn):
        lines = self.p.read_text(encoding="utf-8-sig").splitlines()
        head = None
        for i, ln in enumerate(lines):
            if ln.startswith("#"):
                continue
            cells = ln.split("\t")
            if head is None:
                head = cells
                continue
            row = dict(zip(head, cells))
            fn(row)
            lines[i] = "\t".join(row[h] for h in head)
        self.p.write_text("\n".join(lines) + "\n", encoding="utf-8-sig")

    def test_round_trip_blank_then_filled(self):
        got = SH.answers(self.p, self.rows, self.side)
        self.assertEqual({k: v["answer"] for k, v in got.items()}, {"R1": None, "R2": None})
        self._fill(lambda r: r.update({"정답": "미구현" if r["번호"] == "R1" else "코드 단독", "분": "4.5"}))
        got = SH.answers(self.p, self.rows, self.side)
        self.assertEqual(got["R1"], {"answer": "미구현", "minutes": 4.5, "memo": ""})

    def test_edited_sample_cell_bad_answer_and_side_rule_are_refused(self):
        cases = [lambda r: r.update({"효과": "바꿈"}), lambda r: r.update({"정답": "아마 일치"}),
                 lambda r: r.update({"정답": "코드 단독"} if r["번호"] == "R1" else {}),
                 lambda r: r.update({"정답": "미구현"} if r["번호"] == "R2" else {}),
                 lambda r: r.update({"분": "열"}), lambda r: r.update({"번호": "R9"} if r["번호"] == "R2" else {})]
        keep = self.p.read_bytes()
        for fn in cases:
            self.p.write_bytes(keep)
            self._fill(fn)
            with self.assertRaises(B.PilotError):
                SH.answers(self.p, self.rows, self.side)

    def test_missing_row_is_refused(self):
        lines = self.p.read_text(encoding="utf-8-sig").splitlines()
        self.p.write_text("\n".join(lines[:-1]) + "\n", encoding="utf-8-sig")
        with self.assertRaises(B.PilotError):
            SH.answers(self.p, self.rows, self.side)


class MeasureTest(unittest.TestCase):
    def setUp(self):
        self.pop, self.recs = _pop_records(n_fn=120)
        self.cfg = S.check_config({"seed": 1, "precision_n": 40, "recall_n": 40,
                                   "strata": [{"name": "가 사업 비밀명", "program": ["A"]}, {"name": "나", "term": ["T:E1", "T:E2"]}]})
        self.key = S.draw(self.pop, self.recs, self.cfg)

    def test_oracle_answers_give_full_agreement(self):
        prec, rec = _oracle(self.key, self.recs)
        result, summary = M.score(self.key, self.recs, self.pop, prec, rec)
        a = summary["all"]
        self.assertEqual(a["precision"]["all"]["rate"], 1.0)
        self.assertEqual(a["recall"]["agree"]["rate"], 1.0)
        if a["recall"]["defect"]["n"]:
            self.assertEqual(a["recall"]["defect"]["rate"], 1.0)
        self.assertEqual(a["recall"]["confusion"], [])
        self.assertEqual(a["time"]["recall"]["minutes"], 3.0 * len(self.key["recall"]))

    def test_flipped_answers_count_exactly(self):
        nos = [e["no"] for e in self.key["recall"]][:7]
        prec, rec = _oracle(self.key, self.recs, flip=set(nos))
        _, summary = M.score(self.key, self.recs, self.pop, prec, rec)
        q = summary["all"]["recall"]
        flipped = sum(rec[n]["answer"] != B.A_UNSURE for n in nos)
        self.assertEqual(q["agree"]["n"] - q["agree"]["k"], flipped)
        self.assertEqual(sum(c["n"] for c in q["confusion"]), flipped)

    def test_whole_ratios_and_no_verdict_from_population(self):
        prec, rec = _oracle(self.key, self.recs)
        _, summary = M.score(self.key, self.recs, self.pop, prec, rec)
        tg = M.tool_groups(self.recs)
        strata = self.cfg["strata"]
        want = sum(1 for it in self.pop if it["side"] == "code" and P.stratum_of(it, strata) is not None
                   and not any(tg.get(x) for x in it["rules"]))
        self.assertEqual(summary["all"]["whole"]["no_verdict_code"]["k"], want)
        self.assertGreater(want, 0)

    def test_summary_is_aggregate_only(self):
        prec, rec = _oracle(self.key, self.recs)
        _, summary = M.score(self.key, self.recs, self.pop, prec, rec)
        blob = json.dumps(summary, ensure_ascii=False)
        for secret in ["비밀명", "인용", "/e1", "F1", "g1a", "T:E1", "지침"]:
            self.assertNotIn(secret, blob)
        self.assertEqual(set(summary["strata"]), {"S1", "S2"})
        M.check_export(summary, {"S1", "S2"})
        txt = M.text(summary)
        self.assertNotIn("비밀명", txt)
        for bad in ({"x": "인용 1"}, {"비밀": 1}, {"x": [{"y": object()}]}):
            with self.assertRaises(B.PilotError):
                M.check_export(dict(summary, extra=bad), {"S1", "S2"})

    def test_changed_verdicts_are_refused(self):
        prec, rec = _oracle(self.key, self.recs)
        gone = self.key["precision"][0]["record"]
        with self.assertRaises(B.PilotError):
            M.score(self.key, [r for r in self.recs if r["id"] != gone], self.pop, prec, rec)


class WorkFolderTest(TW.Tmp):
    """사례 1 작업 폴더: 보고서 → 표본 → 재현율 답안지 → 정밀도 답안지 → 집계(명령줄과 같은 api)."""

    def setUp(self):
        super().setUp()
        TW.case1_work(self)

    def _fill_all(self, path, answer):
        lines = path.read_text(encoding="utf-8-sig").splitlines()
        head = None
        for i, ln in enumerate(lines):
            if ln.startswith("#"):
                continue
            cells = ln.split("\t")
            if head is None:
                head = cells
                continue
            row = dict(zip(head, cells))
            row["정답"] = answer(row)
            row["분"] = "1"
            lines[i] = "\t".join(row[h] for h in head)
        path.write_text("\n".join(lines) + "\n", encoding="utf-8-sig")

    def test_whole_procedure(self):
        with self.assertRaises(ValueError):
            api.engine_pilot_sample(self.w)                # 보고서 전
        api.engine_report(self.w)
        pop = EL.read_jsonl(EL.path(self.w, "population"))
        self.assertTrue(any(x["side"] == "guide" for x in pop) and any(x["side"] == "code" for x in pop))
        res = api.engine_pilot_sample(self.w)
        self.assertTrue(res["ok"] and res["recall_items"] > 0, res)
        with self.assertRaises(ValueError):
            api.engine_pilot_sample(self.w)                # 이미 있음
        with self.assertRaises(ValueError):
            api.engine_pilot_precision(self.w)             # 재현율 답 전
        self.assertFalse(R.path(self.w, "precision").exists())
        self._fill_all(R.path(self.w, "recall"), lambda r: "모름")
        res = api.engine_pilot_precision(self.w)
        self.assertTrue(res["ok"] and res["precision_items"] > 0)
        self._fill_all(R.path(self.w, "precision"), lambda r: "불일치" if "불일치" in r["구분"] else "일치")
        res = api.engine_pilot_score(self.w)
        self.assertTrue(res["ok"], res)
        summary = EL.read_json(R.path(self.w, "summary"))
        M.check_export(summary, {"S1"})
        self.assertEqual(summary["all"]["recall"]["unsure"], summary["all"]["recall"]["answered"] +
                         summary["all"]["recall"]["unsure"])
        self.assertTrue(R.path(self.w, "summary_txt").read_text(encoding="utf-8").startswith("파일럿 요약"))
        api.engine_report(self.w)                          # 같은 입력이면 같은 판정·모집단: 표본 그대로 유효
        self.assertTrue(api.engine_pilot_score(self.w)["ok"])
        EL.write_jsonl(EL.path(self.w, "verdicts"), EL.read_jsonl(EL.path(self.w, "verdicts"))[1:])
        with self.assertRaises(ValueError):
            api.engine_pilot_score(self.w)                 # 판정 기록이 바뀜
        res = api.engine_pilot_sample(self.w, replace=True)
        self.assertTrue(res["ok"])
        self.assertFalse(R.path(self.w, "summary").exists())


if __name__ == "__main__":
    unittest.main()
