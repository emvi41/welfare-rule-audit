"""M8 완료 기준(설계도 §18): 2분 제한 모의, 고아 프로세스 시험, 작업 장부(심장 박동·중복 정지·중단 뒤 이어 하기).

Qwen Code는 전경 명령을 2분에 끊는다. 오래 걸리는 명령은 job start가 곧바로 작업 ID를 돌려주고, job status는
100초 넘게 기다리지 않는다. 작업 프로세스가 죽으면 상태는 '중단됨(이어서 가능)'이고, 같은 명령을 다시 시작하면
코드 규칙 저장소의 끝난 묶음부터 이어 한다.
"""
import json
import os
import shutil
import signal
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path

from rulekit import jobs, store
from rulekit.engine import codeside as C
from rulekit.engine.work import layout as EL, qwen as EQ
from tests.scale import measure_paths as M
from tests.test_code_stream import _make

REPO = Path(__file__).resolve().parent.parent
FAKE = str(REPO / "tests" / "fixtures" / "fake_qwen.py")


def _kill(pid):
    if os.name == "nt":
        subprocess.run(["taskkill", "/F", "/PID", str(pid)], capture_output=True)   # 그 프로세스만(/T 없음)
    else:
        os.kill(pid, signal.SIGKILL)


def _alive(pid):
    return jobs._alive(pid)


class JobBase(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.work = self.tmp / "w"
        self.work.mkdir()
        self._env = {k: os.environ.get(k) for k in ("RULEKIT_JOB_BEAT", "RULEKIT_JOB_STALE")}
        os.environ["RULEKIT_JOB_BEAT"] = "0.2"

    def tearDown(self):
        for k, v in self._env.items():
            if v is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = v
        shutil.rmtree(self.tmp, ignore_errors=True)

    def wait_done(self, jid, limit=120):
        end = time.time() + limit
        while time.time() < end:
            st = jobs.status(self.work, jid, wait=5)
            if st["state"] != "running":
                return st
        self.fail(f"작업이 {limit}초 안에 끝나지 않음: {jid}")


class CodeRulesJobTest(JobBase):
    def setUp(self):
        super().setUp()
        self.roots = _make(self.work)
        for src, key in (("facts.sqlite", "code_facts"), ("graph.sqlite", "code_link")):
            dst = store.path(self.work, key)
            dst.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(self.work / src, dst)
        prof, db = M.model(self.work / "facts.sqlite", 7)
        EL.write_json(EL.path(self.work, "input"), {"code": {"format": C.FORMAT, "glossary": M.GLOSSARY,
                                                             "profile": prof, "db": db, "limits": {}}})
        self.args = ["engine", "code-rules", *sum((["--root", r] for r in self.roots), []), "--batch", "1"]

    def test_start_returns_at_once_and_status_wait_is_bounded(self):
        t = time.perf_counter()
        st = jobs.start(self.work, self.args)
        self.assertLess(time.perf_counter() - t, 5)
        self.assertEqual(st["state"], "running")
        again = jobs.start(self.work, self.args)                 # 같은 명령: 새 프로세스 없이 같은 작업
        self.assertTrue(again.get("duplicate"))
        self.assertEqual(again["id"], st["id"])
        t = time.perf_counter()
        jobs.status(self.work, st["id"], wait=0.5)
        self.assertLess(time.perf_counter() - t, 5)
        t = time.perf_counter()
        old, jobs.WAIT_MAX = jobs.WAIT_MAX, 1.0                  # 상한(기본 100초)을 넘는 wait는 상한까지만
        try:
            jobs.status(self.work, st["id"], wait=1000)
        finally:
            jobs.WAIT_MAX = old
        self.assertLess(time.perf_counter() - t, 10)
        done = self.wait_done(st["id"])
        self.assertEqual(done["state"], "done", done.get("log_tail"))
        self.assertTrue(done["result"]["ok"])
        self.assertIn("progress", done)

    def test_killed_job_is_interrupted_and_resumes(self):
        st = jobs.start(self.work, self.args)
        db = EL.path(self.work, "code_store")
        end = time.time() + 120
        killed = False
        while time.time() < end:                                # 묶음이 몇 개 끝나면 작업 프로세스를 죽인다
            if db.exists():
                try:
                    import sqlite3
                    con = sqlite3.connect(str(db), timeout=1)
                    n = con.execute("SELECT count(*) FROM batches").fetchone()[0]
                    con.close()
                except sqlite3.Error:
                    n = 0
                if n >= 3:
                    _kill(st["pid"])
                    killed = True
                    break
            time.sleep(0.02)
        self.assertTrue(killed, "묶음이 저장되기 전에 끝났거나 시작하지 못함")
        end = time.time() + 30
        while time.time() < end and _alive(st["pid"]):
            time.sleep(0.1)
        cur = jobs.status(self.work, st["id"])
        self.assertEqual(cur["state"], "interrupted")
        self.assertIn("이어서 가능", cur["note"])
        st2 = jobs.start(self.work, self.args)                  # 죽은 작업은 중복이 아니다: 새로 시작해 이어 한다
        self.assertNotEqual(st2["id"], st["id"])
        done = self.wait_done(st2["id"])
        self.assertEqual(done["state"], "done", done.get("log_tail"))
        self.assertGreaterEqual(done["result"]["resumed_batches"], 3)
        ref = jobs.start(self.work, self.args[:-2] + ["--batch", "1000", "--reset"])
        full = self.wait_done(ref["id"])
        self.assertEqual(full["result"]["counts"], done["result"]["counts"])

    def test_second_process_of_the_same_command_stops(self):
        st = jobs.start(self.work, self.args)
        jid = "second"
        store.write_json(jobs._dir(self.work) / f"{jid}.json", {"id": jid, "args": self.args,
                                                                 "key": jobs.key_of(self.args), "state": "running"})
        end = time.time() + 30
        while time.time() < end and not (jobs._dir(self.work) / f"{jobs.key_of(self.args)}.lock").exists():
            time.sleep(0.02)
        r = subprocess.run([sys.executable, "-X", "utf8", "-m", "rulekit", "--work", str(self.work), "_runjob", jid,
                            "--", *self.args], cwd=str(REPO), capture_output=True, text=True, encoding="utf-8")
        first = jobs.status(self.work, st["id"])
        if first["state"] == "running":                        # 첫 작업이 아직 돌면 나중 것이 멈춰야 한다
            self.assertEqual(r.returncode, 3, r.stdout + r.stderr)
            self.assertEqual(jobs.status(self.work, jid)["result"]["duplicate_of"], st["id"])
        self.wait_done(st["id"])


@unittest.skipUnless(os.name == "nt" or sys.platform.startswith("linux"), "부모 사망 연동은 Windows·Linux만")
class QwenOrphanTest(JobBase):
    """방식 1의 자식(Qwen 실행)은 작업 프로세스가 죽으면 함께 끝난다. 제한 시간을 넘긴 자식은 멈춘다."""

    def _input(self, mode, timeout=600, pidfile=None):
        g = {"format": "guide-1", "documents": [{"id": "D1", "kind": "사업안내", "priority": 1, "effective": "2026-01-01",
                                                 "pages": [{"page": 1, "text": "1. 지급 대상\n가. 65세 이상인 노인을 지급 대상으로 한다."}]}],
             "glossary": [{"id": "T:AGE", "domain": "int"}], "profile": {}, "confirmations": []}
        table = self.tmp / "table.json"
        table.write_text(json.dumps({"select": [{"fragment": "1. 지급 대상", "class": "안내"}]}), encoding="utf-8")
        cmd = EQ.python_command(FAKE, "{prompt_file}", str(table), mode, *([str(pidfile)] if pidfile else []))
        EL.write_json(EL.path(self.work, "input"), {"guide": g, "config": {"qwen": {
            "command": cmd, "timeout_s": timeout, "retries": 0}}})
        EQ.plan(self.work)

    def test_child_dies_with_the_job(self):
        pidfile = self.tmp / "grandchild.pid"
        self._input("spawn", pidfile=pidfile)
        st = jobs.start(self.work, ["engine", "qwen", "run"])
        tmp = EL.path(self.work, "qwen") / "tmp"
        end = time.time() + 60
        while time.time() < end and not (pidfile.exists() and pidfile.read_text().strip()):
            time.sleep(0.05)
        self.assertTrue(pidfile.exists(), "대역 자식이 시작하지 않음")
        prompts = list(tmp.glob("*.prompt.txt"))
        self.assertTrue(prompts)
        child = self._child_pid(prompts)
        _kill(st["pid"])
        end = time.time() + 20
        while time.time() < end and child and _alive(child):
            time.sleep(0.1)
        self.assertFalse(child and _alive(child), "작업 프로세스가 죽은 뒤에도 Qwen 자식이 남음")
        gc = int(pidfile.read_text().strip())
        if _alive(gc):                                          # 손자는 Windows 작업 개체만 함께 끝낸다
            if os.name == "nt":
                self.fail("손자 프로세스가 남음")
            os.kill(gc, signal.SIGKILL)

    def _child_pid(self, prompts):
        """자식 pid: 지시문 파일 이름이 명령줄에 든 프로세스(Linux /proc, Windows는 작업 개체 시험으로 대신)."""
        if os.name == "nt":
            return None
        name = prompts[0].name
        for d in Path("/proc").iterdir():
            if d.name.isdigit():
                try:
                    if name in (d / "cmdline").read_bytes().decode("utf-8", "replace"):
                        return int(d.name)
                except OSError:
                    continue
        return None

    def test_timeout_stops_the_child_and_gives_up_to_method_2(self):
        self._input("sleep", timeout=1)
        t = time.perf_counter()
        res = EQ.run(self.work)
        self.assertLess(time.perf_counter() - t, 30)
        self.assertFalse(res["ok"])
        self.assertEqual(res["failures"][0]["status"], "timeout")
        self.assertEqual(len(res["gave_up"]), res["asked"])
        self.assertEqual(EQ.next_batch(self.work)["pending"], res["asked"])     # 방식 2로 남음


if __name__ == "__main__":
    unittest.main()
