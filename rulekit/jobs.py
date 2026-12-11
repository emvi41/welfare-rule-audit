"""Long steps run in the background: start returns at once, status is read separately.

Qwen Code on Windows cuts a foreground shell command at 2 minutes and an MCP call at 10 minutes; a scan of
100,000 files can take longer. `job start` launches the same command detached and returns a job ID;
`job status <id> --wait 100` waits at most 100 seconds and reports running/done/failed.
"""
from __future__ import annotations

import json
import os
import subprocess
import sys
import time
import uuid
from pathlib import Path

from . import store


def _dir(work) -> Path:
    p = store.path(work, "jobs")
    p.mkdir(parents=True, exist_ok=True)
    return p


def start(work, args: list[str]) -> dict:
    jid = time.strftime("%Y%m%d-%H%M%S-") + uuid.uuid4().hex[:6]
    d = _dir(work)
    status = {"id": jid, "args": args, "state": "running", "started": time.strftime("%Y-%m-%d %H:%M:%S")}
    store.write_json(d / f"{jid}.json", status)
    log = open(d / f"{jid}.log", "w", encoding="utf-8")
    cmd = [sys.executable, "-X", "utf8", "-m", "rulekit", "--work", str(work), "_runjob", jid, "--", *args]
    kw = {"stdout": log, "stderr": subprocess.STDOUT, "stdin": subprocess.DEVNULL,
          "cwd": str(Path(__file__).resolve().parent.parent)}
    if os.name == "nt":
        kw["creationflags"] = 0x00000008 | 0x00000200 | 0x08000000  # DETACHED, NEW_PROCESS_GROUP, NO_WINDOW
    else:
        kw["start_new_session"] = True
    env = dict(os.environ)
    env["PYTHONPATH"] = str(Path(__file__).resolve().parent.parent) + os.pathsep + env.get("PYTHONPATH", "")
    env["PYTHONIOENCODING"] = "utf-8"
    proc = subprocess.Popen(cmd, env=env, **kw)
    status["pid"] = proc.pid
    # the pid goes to its own file: a fast job may already have written 'done' to the status file, and
    # rewriting that file here would turn it back to 'running' (review: jobs.py race)
    (d / f"{jid}.pid").write_text(str(proc.pid), encoding="utf-8")
    return status


def finish(work, jid: str, ok: bool, result) -> None:
    p = _dir(work) / f"{jid}.json"
    st = store.read_json(p, {"id": jid})
    st.update(state="done" if ok else "failed", finished=time.strftime("%Y-%m-%d %H:%M:%S"), result=result)
    store.write_json(p, st)


def status(work, jid: str, wait: float = 0) -> dict:
    p = _dir(work) / f"{jid}.json"
    deadline = time.time() + wait
    while True:
        st = store.read_json(p)
        if st is None:
            return {"id": jid, "state": "unknown", "error": "없는 작업 ID"}
        pid_file = _dir(work) / f"{jid}.pid"
        if "pid" not in st and pid_file.exists():
            try:
                st["pid"] = int(pid_file.read_text(encoding="utf-8").strip())
            except ValueError:
                pass
        if st["state"] != "running" or time.time() >= deadline:
            break
        time.sleep(1)
    log = _dir(work) / f"{jid}.log"
    if log.exists():
        lines = log.read_text(encoding="utf-8", errors="replace").splitlines()
        st["log_tail"] = lines[-15:]
    if st["state"] == "running" and st.get("pid") and not _alive(st["pid"]):
        st["state"] = "stopped"
        st["note"] = "프로세스가 결과를 남기지 않고 끝났습니다(강제 종료 가능성). 같은 명령으로 다시 시작하세요"
    return st


def _alive(pid: int) -> bool:
    if os.name == "nt":
        out = subprocess.run(["tasklist", "/FI", f"PID eq {pid}", "/NH"], capture_output=True, text=True)
        return str(pid) in out.stdout
    try:
        os.kill(pid, 0)
    except OSError:
        return False
    try:
        with open(f"/proc/{pid}/stat") as f:
            return f.read().split()[2] != "Z"
    except OSError:
        return True


def dumps(obj) -> str:
    return json.dumps(obj, ensure_ascii=False, indent=1)
