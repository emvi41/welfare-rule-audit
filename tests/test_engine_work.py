"""M8: 엔진 작업 폴더(engine/) — Qwen 연결부(방식 1·2), 판정·보고서 교체, 사람 확인 이월, 명령줄·MCP.

- Qwen 연결: 코퍼스의 모든 지침 입력(guide-1)에서 답을 지우고, 대역 Qwen(정답표)으로 방식 1(자식 프로세스)과
  방식 2(next/put)로 다시 물어 얻은 결과가 원래 답의 결과와 조각 장부·규칙까지 같다.
- 답 검사: 요청에 없는 조각·빠진 조각·분류 밖·회차 다름·연결 순번 밖은 저장하지 않는다.
- 판정: 엔진 입력이 있는 작업 폴더의 compare run·report는 엔진 판정이다. 코드 규칙은 작업 폴더 저장소에서 읽는다.
- 사람 확인: 지문이 같으면 이어 붙고, 판정이나 근거 규칙이 바뀌면 '다시 확인'으로, 사라진 판정의 확인은 따로 센다.
- 사람 전용: 판정 확인 기록은 콘솔 확인 숫자를 거치고(파이프 입력 거절), MCP 서버 어디에도 없다.
"""
import copy
import json
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from rulekit import api, mcp_server as MS, platform as PL
from rulekit.engine import guidepath as gp
from rulekit.engine import stage3
from rulekit.engine.work import coderules as EC, layout as EL, prompts, qwen as EQ

REPO = Path(__file__).resolve().parent.parent
CASES = REPO / "tests" / "corpus" / "cases"
FAKE = str(REPO / "tests" / "fixtures" / "fake_qwen.py")


def _guides():
    for p in sorted(CASES.glob("*.json")):
        out = []

        def walk(o):
            if isinstance(o, dict):
                if o.get("format") == "guide-1":
                    out.append(o)
                    return
                for v in o.values():
                    walk(v)
            elif isinstance(o, list):
                for v in o:
                    walk(v)
        walk(json.loads(p.read_text(encoding="utf-8")))
        for i, g in enumerate(out):
            yield f"{p.stem}#{i}", g


def _same(a, b):
    def j(x):
        return json.dumps(x, ensure_ascii=False, sort_keys=True, default=str)
    return j(a["rules"]) == j(b["rules"]) and [f.to_json() for f in a["fragments"]] == [f.to_json() for f in b["fragments"]]


class Tmp(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def work_with(self, guide, table, cfg=None):
        w = self.tmp / f"w{len(list(self.tmp.iterdir()))}"
        w.mkdir()
        tp = w / "table.json"
        tp.write_text(json.dumps(table, ensure_ascii=False), encoding="utf-8")
        EL.write_json(EL.path(w, "input"), {"guide": guide, "config": {"qwen": cfg or {}}})
        return w, str(tp)


class QwenRoundTripTest(Tmp):
    def _roundtrip(self, method):
        n = 0
        for name, g in _guides():
            ref = gp.build(copy.deepcopy(g))
            g2 = copy.deepcopy(g)
            table = g2.pop("answers", None) or {}
            w, tp = self.work_with(g2, table)
            if method == 1:
                cfg = {"command": EQ.python_command(FAKE, "{prompt_file}", tp), "parallel": 2, "retries": 0}
                EL.write_json(EL.path(w, "input"), {"guide": g2, "config": {"qwen": cfg}})
            EQ.plan(w)
            if method == 1:
                EQ.run(w)
            else:
                for _ in range(200):
                    nb = EQ.next_batch(w, 1)
                    if not nb["items"]:
                        break
                    it = nb["items"][0]
                    pf = w / "p.txt"
                    pf.write_text(it["prompt"], encoding="utf-8")
                    out = subprocess.run([sys.executable, "-X", "utf8", FAKE, str(pf), tp], capture_output=True,
                                         text=True, encoding="utf-8").stdout
                    if not EQ.put(w, it["id"], out)["ok"]:
                        break           # 정답표에 그 회차 답이 없는 조각(사례가 일부러 비워 둠): 열린 채로 남는다
            g3 = copy.deepcopy(g2)
            g3["answers"] = EQ.merged(w, g2)
            self.assertTrue(_same(ref, gp.build(g3)), f"방식 {method}: {name}")
            n += 1
        self.assertGreaterEqual(n, 20)

    def test_method_2_next_put_reproduces_every_corpus_guide(self):
        self._roundtrip(2)

    def test_method_1_child_process_reproduces_every_corpus_guide(self):
        self._roundtrip(1)

    def test_no_command_falls_back_to_method_2_and_bad_command_too(self):
        name, g = next(_guides())
        g2 = copy.deepcopy(g)
        g2.pop("answers", None)
        w, _ = self.work_with(g2, {})
        EQ.plan(w)
        self.assertEqual(EQ.run(w)["fallback"], "mcp")
        EL.write_json(EL.path(w, "input"), {"guide": g2, "config": {"qwen": {
            "command": [str(self.tmp / "없는-실행-파일.exe"), "{prompt_file}"]}}})
        res = EQ.run(w)
        self.assertEqual(res["fallback"], "mcp")
        self.assertGreater(EQ.next_batch(w)["pending"], 0)


class QwenCheckTest(Tmp):
    def setUp(self):
        super().setUp()
        g = {"format": "guide-1", "glossary": [{"id": "T:AGE", "domain": "int"}], "profile": {}, "confirmations": [],
             "documents": [{"id": "D1", "kind": "사업안내", "priority": 1, "effective": "2026-01-01", "pages": [
                 {"page": 1, "text": "1. 지급 대상\n가. 65세 이상인 노인을 지급 대상으로 한다.\n나. 다만, 시설 입소자는 제외한다."}]}]}
        self.g = g
        self.w, _ = self.work_with(g, {})
        EQ.plan(self.w)
        self.reqs = {r["kind"]: r for r in EQ._requests(self.w)}

    def test_screen_answers_are_checked(self):
        r = self.reqs["screen"]
        fid = r["fids"][0]
        self.assertFalse(EQ.put(self.w, r["id"], {"select": [{"fid": fid, "class": "모름"}]})["ok"])
        self.assertFalse(EQ.put(self.w, r["id"], {"select": []})["ok"])
        self.assertFalse(EQ.put(self.w, r["id"], {"select": [{"fid": "다른", "class": "안내"}]})["ok"])
        self.assertFalse(EQ.put(self.w, r["id"], {"select": [{"fid": fid, "class": "안내"}] * 2})["ok"])
        self.assertFalse(EQ.put(self.w, "없는-ID", {"select": []})["ok"])
        self.assertTrue(EQ.put(self.w, r["id"], "설명\n```json\n" + json.dumps(
            {"select": [{"fid": fid, "class": "안내"}]}) + "\n```")["ok"])

    def test_fill_answers_are_checked(self):
        r = self.reqs["fill-1"]
        rule = {"kind": "ELIGIBILITY", "role": "GRANT", "when": True, "then": []}
        fills = [{"fid": f, "rules": [rule]} for f in r["fids"]]
        self.assertFalse(EQ.put(self.w, r["id"], {"fill": fills[:-1]})["ok"])
        self.assertFalse(EQ.put(self.w, r["id"], {"fill": [dict(x, round=2) for x in fills]})["ok"])
        self.assertFalse(EQ.put(self.w, r["id"], {"fill": [dict(fills[0], rules="규칙")] + fills[1:]})["ok"])
        bad_link = {"fid": r["fids"][0], "rule": 5, "exception_of": {"fid": r["fids"][0], "rule": 1}}
        self.assertFalse(EQ.put(self.w, r["id"], {"fill": fills, "links": [bad_link]})["ok"])
        two_kinds = dict(bad_link, rule=1, overrides={"fid": r["fids"][0], "rule": 1})
        self.assertFalse(EQ.put(self.w, r["id"], {"fill": fills, "links": [two_kinds]})["ok"])
        self.assertTrue(EQ.put(self.w, r["id"], {"fill": fills, "links": [dict(bad_link, rule=1)]})["ok"])
        self.assertEqual(EQ.status(self.w)["by_kind"]["fill-1"]["answered"], 1)

    def test_screen_rule_class_adds_a_fill_request(self):
        r = self.reqs["screen"]
        before = {x["id"] for x in EQ._requests(self.w)}
        res = EQ.put(self.w, r["id"], {"select": [{"fid": f, "class": "규칙 있음"} for f in r["fids"]]})
        self.assertIn("planned", res)
        new = [x for x in EQ._requests(self.w) if x["id"] not in before]
        self.assertEqual([x["kind"] for x in new], ["fill-1"])
        self.assertEqual(new[0]["fids"], r["fids"])

    def test_changed_text_makes_new_requests_and_drops_old_answers(self):
        r = self.reqs["screen"]
        EQ.put(self.w, r["id"], {"select": [{"fid": f, "class": "안내"} for f in r["fids"]]})
        self.assertEqual(len(EQ.merged(self.w)["select"]), 1)
        g = copy.deepcopy(self.g)
        g["documents"][0]["pages"][0]["text"] = g["documents"][0]["pages"][0]["text"].replace("1. 지급 대상", "1. 지원 대상")
        EL.write_json(EL.path(self.w, "input"), {"guide": g})
        EQ.plan(self.w)
        self.assertEqual(EQ.merged(self.w)["select"], [])
        self.assertNotIn(r["id"], {x["id"] for x in EQ._requests(self.w)})

    def test_prompt_round_trip_and_answer_extraction(self):
        r = self.reqs["fill-1"]
        text = EQ.prompt_of(self.w, r)
        self.assertEqual(prompts.payload_of(text), r["payload"])
        self.assertEqual(prompts.answer_of('앞말 {"a": 1} 뒷말'), {"a": 1})
        with self.assertRaises(ValueError):
            prompts.answer_of("답 없음")
        with self.assertRaises(ValueError):
            prompts.render("screen", {}, {"screen": "입력 자리가 없는 지시문"})


def _case(n):
    return json.loads((CASES / f"{n:03d}.json").read_text(encoding="utf-8"))


def _first(layer):
    x = layer["input"]
    return copy.deepcopy(x[0] if isinstance(x, list) else x)


def case1_work(self):
    """사례 1(지침 글 + 합성 소스)의 작업 폴더(색인·연결·코드 규칙 저장소·엔진 입력)를 `self.tmp/w`에 만든다(파일럿 시험도 씀)."""
    c = _case(1)
    self.g = _first(c["layers"]["guideline"])
    self.g.pop("code", None)
    self.code = _first(c["layers"]["code"])
    self.want = c["layers"]["ir"]["expect"]
    self.want = self.want[0] if isinstance(self.want, list) else self.want
    self.w = self.tmp / "w"
    src = self.w / "src"
    for rel, text in self.code["code"]["files"].items():
        p = src / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_bytes(text.encode("utf-8"))
    prof = self.w / "profiles"                          # 사례 프로필의 플랫폼 열쇠는 작업 폴더 프로필로(색인·연결이 씀)
    prof.mkdir()
    for k, v in self.code.get("profile", {}).items():
        if k in PL.load() and isinstance(v, dict):
            (prof / f"{k}.json").write_text(json.dumps(v, ensure_ascii=False), encoding="utf-8")
    self.assertTrue(api.code_index(self.w, [str(src)], workers=1)["ok"])
    api.code_link(self.w)
    cin = {k: v for k, v in self.code.items() if k not in ("code",)}
    cin["from_work"] = True
    self.input = {"format": stage3.FORMAT, "guide": self.g, "code": cin}
    EL.write_json(EL.path(self.w, "input"), self.input)
    self.assertTrue(EC.run(self.w, [str(src)])["ok"])


class ReportReviewTest(Tmp):
    """사례 1 작업 폴더의 색인·그래프·코드 규칙 저장소로 판정하고 사람 확인을 이어 붙인다."""

    def setUp(self):
        super().setUp()
        case1_work(self)

    def test_engine_replaces_compare_and_report_and_matches_inline_code(self):
        res = api.compare_run(self.w)
        self.assertTrue(res["engine"] and res["ok"], res)
        rep = api.report_build(self.w)
        self.assertTrue(Path(rep["report"]).exists())
        recs = {r["function"]: r for r in EL.read_jsonl(EL.path(self.w, "verdicts"))}
        self.assertEqual(recs[self.want["function"]]["verdict"], self.want["verdict"])
        inline = stage3.build({"format": stage3.FORMAT, "guide": copy.deepcopy(self.g), "code": copy.deepcopy(self.code)})
        self.assertEqual(sorted((r["function"], r["verdict"]) for r in inline["records"]),
                         sorted((r["function"], r["verdict"]) for r in recs.values()))
        st = api.status(self.w)["engine"]
        self.assertGreater(st["code"]["counts"]["rules"], 0)
        self.assertEqual(st["report"]["summary"], res["summary"])

    def test_reviews_carry_over_go_stale_and_orphan(self):
        api.engine_report(self.w)
        nxt = api.engine_review_next(self.w, 50)
        self.assertGreater(nxt["waiting"], 0)
        item = next(x for x in nxt["items"] if x["function"] == self.want["function"])
        with self.assertRaises(Exception):
            api.engine_review_put(self.w, item["fp"], "모름", "검토자")
        self.assertFalse(api.engine_review_put(self.w, "v1:없는지문", "확인", "검토자")["ok"])
        self.assertTrue(api.engine_review_put(self.w, item["fp"], "확인", "검토자", "원문과 대조함")["ok"])
        res = api.engine_report(self.w)
        self.assertEqual(res["reviews"]["carried"], 1)
        rec = {r["function"]: r for r in EL.read_jsonl(EL.path(self.w, "verdicts"))}[self.want["function"]]
        self.assertEqual(rec["review"]["decision"], "확인")
        self.assertNotIn(self.want["function"], [x["function"] for x in api.engine_review_next(self.w, 50)["items"]])
        # 지침의 경계를 바꾸면 판정 지문이 바뀐다: 이전 확인은 '다시 확인'으로
        g2 = json.loads(json.dumps(self.g, ensure_ascii=False).replace('"op": ">="', '"op": ">"'))
        EL.write_json(EL.path(self.w, "input"), dict(self.input, guide=g2))
        res = api.engine_report(self.w)
        recs = EL.read_jsonl(EL.path(self.w, "verdicts"))
        stale = [r for r in recs if r.get("review_stale")]
        self.assertEqual(res["reviews"]["carried"], 0)
        if stale:
            self.assertEqual(stale[0]["review_stale"]["decision"], "확인")
            self.assertIn(stale[0]["function"], [x["function"] for x in api.engine_review_next(self.w, 50)["items"]])
        else:                                                  # 함수 이름까지 바뀌면 사라진 판정의 확인으로 센다
            self.assertEqual(res["reviews"]["orphaned"], 1)

    def test_review_put_is_for_a_person_at_the_console(self):
        api.engine_report(self.w)
        fp = api.engine_review_next(self.w, 1)["items"][0]["fp"]
        r = subprocess.run([sys.executable, "-X", "utf8", "-m", "rulekit", "--work", str(self.w), "engine", "review", "put",
                            "--fp", fp, "--decision", "확인", "--by", "모델"], cwd=str(REPO), input="1234\n",
                           capture_output=True, text=True, encoding="utf-8")
        out = json.loads(r.stdout)
        self.assertFalse(out["ok"])
        self.assertIn("사람이 콘솔", out["error"])
        self.assertEqual(EL.read_jsonl(EL.path(self.w, "reviews")), [])


class McpTest(Tmp):
    """MCP 연기 시험: 분야 서버마다 실제 프로세스를 띄워 초기화·도구 목록·호출을 한다."""

    def _talk(self, server, msgs):
        args = [sys.executable, "-X", "utf8", "-m", "rulekit", "--work", str(self.tmp), "mcp"]
        if server:
            args += ["--server", server]
        text = "\n".join(json.dumps(m, ensure_ascii=False) for m in msgs) + "\n"
        r = subprocess.run(args, cwd=str(REPO), input=text, capture_output=True, text=True, encoding="utf-8", timeout=60)
        return [json.loads(x) for x in r.stdout.splitlines() if x.strip()]

    def test_every_server_starts_lists_and_calls(self):
        init = {"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {"protocolVersion": "2025-06-18"}}
        seen = set()
        for server in list(MS.SERVERS) + [None]:
            out = self._talk(server, [init, {"jsonrpc": "2.0", "id": 2, "method": "tools/list"},
                                      {"jsonrpc": "2.0", "id": 3, "method": "tools/call",
                                       "params": {"name": "status", "arguments": {}}}])
            self.assertEqual(out[0]["result"]["serverInfo"]["name"], server or "rulekit")
            names = {t["name"] for t in out[1]["result"]["tools"]}
            self.assertFalse(out[2]["result"]["isError"])
            self.assertNotIn("engine_review_put", names)           # 사람 전용(§11.2)
            self.assertNotIn("guideline_confirm_page", names)
            seen |= names
        self.assertEqual(seen, set(MS.BY_NAME))

    def test_tool_of_another_server_is_unknown_and_long_tools_start_jobs(self):
        out = self._talk("rk-audit", [{"jsonrpc": "2.0", "id": 1, "method": "tools/call",
                                       "params": {"name": "engine_qwen_next", "arguments": {}}}])
        self.assertTrue(out[0]["result"]["isError"])
        for name in MS.JOB_ONLY:
            self.assertIn(name, MS._CLI)
        partition = {}
        for t in MS.TOOLS:
            partition.setdefault(MS.server_of(t["name"]), []).append(t["name"])
        self.assertEqual(set(partition) - {None}, set(MS.SERVERS))


if __name__ == "__main__":
    unittest.main()
