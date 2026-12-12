"""Long steps run in the background: start returns at once, status is read separately (design §11.2).

Qwen Code on Windows cuts a foreground shell command at 2 minutes and an MCP call at 10 minutes; a scan of
100,000 files can take longer. `job start` launches the same command detached and returns a job ID;
`job status <id> --wait 100` waits at most 100 seconds and reports the state.

Job ledger (folder `jobs/` in the work folder):
- `<id>.json` status (args, key, state, result), `<id>.pid` process ID, `<id>.log` output,
  `<id>.beat` heartbeat (time and progress, rewritten every few seconds by the running job).
- `<key>.lock` the one running process of a command; the key is a fingerprint of the command's arguments.

States: running / done / failed / interrupted ("중단됨(이어서 가능)": the process is gone without a result).
A running job whose heartbeat is older than the stale limit is reported with `stale` (hang suspected).
Steps that keep checkpoints (code rules export) resume from them when the same command is started again.

Duplicates: `start` returns the live job of the same command instead of starting a second process. If two
processes still start (two callers at once), the later one finds the lock held by a live job and stops itself
before doing any work.
"""
from __future__ import annotations

import hashlib
import json
import os
import subprocess
import sys
import threading
import time
import uuid
import warnings
from pathlib import Path

from . import store

BEAT_S = float(os.environ.get("RULEKIT_JOB_BEAT", "5"))       # heartbeat interval
STALE_S = float(os.environ.get("RULEKIT_JOB_STALE", "60"))    # a heartbeat older than this is stale
WAIT_MAX = 100.0                                              # status waits at most this long (2-minute limit)
INTERRUPTED_NOTE = "중단됨(이어서 가능): 같은 명령으로 다시 시작하면 저장된 지점부터 이어 합니다"

_current: dict = {}


def _dir(work) -> Path:
    p = store.path(work, "jobs")
    p.mkdir(parents=True, exist_ok=True)
    return p


def key_of(args: list[str]) -> str:
    return hashlib.sha256(json.dumps(list(args), ensure_ascii=False).encode("utf-8")).hexdigest()[:16]


def start(work, args: list[str]) -> dict:
    key = key_of(args)
    for live in _live_with_key(work, key):
        return dict(live, duplicate=True, note="같은 명령이 이미 실행 중입니다: 이 작업 ID로 상태를 보세요")
    jid = time.strftime("%Y%m%d-%H%M%S-") + uuid.uuid4().hex[:6]
    d = _dir(work)
    status = {"id": jid, "args": args, "key": key, "state": "running", "started": time.strftime("%Y-%m-%d %H:%M:%S")}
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
    log.close()
    status["pid"] = proc.pid
    with warnings.catch_warnings():             # the job outlives this handle on purpose (detached)
        warnings.simplefilter("ignore", ResourceWarning)
        del proc
    # the pid goes to its own file: a fast job may already have written 'done' to the status file, and
    # rewriting that file here would turn it back to 'running' (review: jobs.py race)
    (d / f"{jid}.pid").write_text(str(status["pid"]), encoding="utf-8")
    return status


def _live_with_key(work, key):
    for p in sorted(_dir(work).glob("*.json")):
        st = store.read_json(p) or {}
        if st.get("key") == key and st.get("state") == "running":
            cur = status(work, st["id"])
            if cur["state"] == "running":
                yield cur


# ---------------------------------------------------------------- inside the job process

def claim(work, jid: str) -> dict | None:
    """Take the command's lock and start the heartbeat. Returns None when taken; when a live job already holds
    the lock, returns that job's status (the caller stops). A lock left by a finished or dead job is taken over."""
    d = _dir(work)
    st = store.read_json(d / f"{jid}.json") or {}
    key = st.get("key") or key_of(st.get("args") or [jid])
    lock = d / f"{key}.lock"
    for _ in range(5):
        try:
            fd = os.open(lock, os.O_CREAT | os.O_EXCL | os.O_WRONLY)
        except FileExistsError:
            try:
                owner = json.loads(lock.read_text(encoding="utf-8") or "{}")
            except (OSError, ValueError):
                owner = {}
            if owner.get("id") and owner["id"] != jid:
                o = status(work, owner["id"])
                if o["state"] == "running":
                    return o
            try:
                lock.unlink()
            except FileNotFoundError:
                pass
            continue
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            f.write(json.dumps({"id": jid, "pid": os.getpid()}))
        _current.update(work=work, id=jid, lock=lock, progress={})
        _beat()
        threading.Thread(target=_beater, daemon=True).start()
        return None
    raise RuntimeError("작업 잠금을 얻지 못함")


def _beat() -> None:
    cur = dict(_current)
    if not cur:
        return
    p = _dir(cur["work"]) / f"{cur['id']}.beat"
    tmp = p.with_name(p.name + ".tmp")
    tmp.write_text(json.dumps({"at": time.time(), "progress": cur.get("progress") or {}}, ensure_ascii=False),
                   encoding="utf-8")
    os.replace(tmp, p)


def _beater() -> None:
    while _current:
        time.sleep(BEAT_S)
        try:
            _beat()
        except OSError:
            pass


def progress(phase: str, done, total=None) -> None:
    """Steps report progress here; it goes into the heartbeat file (no effect outside a job)."""
    if _current:
        _current["progress"] = {"phase": phase, "done": done, "total": total}


def release() -> None:
    lock = _current.get("lock")
    _current.clear()
    if lock is not None:
        try:
            lock.unlink()
        except FileNotFoundError:
            pass


def finish(work, jid: str, ok: bool, result) -> None:
    p = _dir(work) / f"{jid}.json"
    st = store.read_json(p, {"id": jid})
    st.update(state="done" if ok else "failed", finished=time.strftime("%Y-%m-%d %H:%M:%S"), result=result)
    store.write_json(p, st)


# ---------------------------------------------------------------- status

def status(work, jid: str, wait: float = 0) -> dict:
    p = _dir(work) / f"{jid}.json"
    deadline = time.time() + max(0.0, min(float(wait or 0), WAIT_MAX))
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
        if st.get("pid") and not _alive(st["pid"]):
            again = store.read_json(p) or st       # it may have finished just now
            again.setdefault("pid", st["pid"])
            st = again
            break
        time.sleep(1)
    log = _dir(work) / f"{jid}.log"
    if log.exists():
        lines = log.read_text(encoding="utf-8", errors="replace").splitlines()
        st["log_tail"] = lines[-15:]
    beat = _dir(work) / f"{jid}.beat"
    if beat.exists():
        try:
            b = json.loads(beat.read_text(encoding="utf-8"))
            st["progress"], st["beat_age_s"] = b.get("progress") or {}, round(time.time() - b["at"], 1)
        except (OSError, ValueError, KeyError):
            pass
    if st["state"] == "running":
        if st.get("pid") and not _alive(st["pid"]):
            st["state"], st["note"] = "interrupted", INTERRUPTED_NOTE
        elif st.get("beat_age_s") is not None and st["beat_age_s"] > STALE_S:
            st["stale"] = True
            st["note"] = f"심장 박동이 {st['beat_age_s']:.0f}초 없음: 멈춤 의심(프로세스는 살아 있음, 직접 끝낸 뒤 다시 시작)"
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
