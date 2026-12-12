"""Qwen 연결부(설계도 §11.1, M8): 1단계 판단(선별·1회차·2회차·값 표)을 묶음 요청으로 내고 답을 받아 검사한다.

두 방식이 같은 요청·지시문·답 스키마를 쓴다.
- 방식 1(`run`): 설정의 명령(`config.qwen.command`, 예: Qwen Code 비대화 실행)을 요청마다 자식 프로세스로 부른다.
  자식은 지시문 파일 하나를 받아 자기 출력 파일에 답만 쓴다. 답 검사와 저장은 이 부모 프로세스만 한다.
  명령이 없거나 시작되지 않으면 방식 2로 넘긴다(`fallback: "mcp"`).
- 방식 2(`next_batch`/`put`): Qwen Code 대화 안에서 MCP로 요청을 받아 답을 넘긴다.

요청 ID는 묶음 종류와 조각 지문(또는 값 표 ID·격자)에서 나오므로, 지침이 바뀌지 않은 묶음의 답은 계획을 다시 세워도
그대로 쓰인다. 입력(`engine/input.json`의 `guide.answers`)에 이미 있는 답은 묻지 않는다.

파일(`engine/qwen/`): `requests.jsonl`(요청), `answers/<요청 ID>.json`(검사를 통과한 답), `runs.jsonl`(방식 1 실행 기록),
`tmp/`(자식의 지시문·출력).
"""
from __future__ import annotations

import concurrent.futures as cf
import hashlib
import json
import os
import signal
import subprocess
import sys
import time
from pathlib import Path

from ..guidepath import plan as planmod
from ..guidepath import tables
from ..guidepath.base import C_DEF, C_RULE, CLASSES, FORMAT as GUIDE_FORMAT
from ..guidepath.markers import MarkerSet
from ..guidepath.oracle import Answers
from ..guidepath.segment import fragments as segment
from . import layout, prompts

LINK_KEYS = ("exception_of", "overrides", "extends", "depends_on")
DEFAULTS = {"timeout_s": 600, "parallel": 1, "retries": 1, "terms_max": 400, "inline_max": 30000}
ROUND = {"fill-1": 1, "fill-2": 2}


def _dir(work) -> Path:
    return layout.path(work, "qwen")


def _guide(work) -> dict:
    data = layout.read_json(layout.path(work, "input"))
    g = (data or {}).get("guide")
    if not isinstance(g, dict) or g.get("format") != GUIDE_FORMAT:
        raise ValueError(f"엔진 입력에 guide({GUIDE_FORMAT})가 없음: {layout.path(work, 'input')}")
    return g


def settings(work) -> dict:
    data = layout.read_json(layout.path(work, "input")) or {}
    return dict(DEFAULTS, **((data.get("config") or {}).get("qwen") or {}))


def _h(*parts) -> str:
    return hashlib.sha256(json.dumps(parts, ensure_ascii=False, sort_keys=True).encode("utf-8")).hexdigest()[:16]


def _terms(glossary: list, texts: list, cap: int) -> tuple[list, bool]:
    """지시문에 넣을 용어: 사전이 상한 이하면 전부, 넘으면 이름·뜻이 조각 글에 나오는 것만."""
    keep = ("id", "name", "names", "synonyms", "domain", "codes", "meanings", "unit", "default_subject")
    rows = [{k: e[k] for k in keep if e.get(k) not in (None, [], {})} for e in glossary]
    if len(rows) <= cap:
        return rows, False
    blob = "\n".join(texts)

    def hit(e):
        words = [e.get("name")] + list(e.get("names") or ()) + list(e.get("synonyms") or ())
        words += list((e.get("meanings") or {}).values())
        return any(isinstance(w, str) and len(w) > 1 and w in blob for w in words)
    return [e for e in rows if hit(e)][:cap], True


def plan(work) -> dict:
    """지금 지침 입력에서 요청 목록을 만든다(같은 내용이면 같은 ID). 이미 입력 답이 있는 조각·표는 빼고 쓴다."""
    g = _guide(work)
    profile = g.get("profile") or {}
    ms = MarkerSet(profile.get("guide_markers"))
    have = Answers(g.get("answers"))
    tdone = {a.get("table") for a in have.tables}
    glossary = g.get("glossary") or []
    cap = int(settings(work)["terms_max"])
    frags = [f for d in g.get("documents") or () for f in segment(d, ms)]
    by_seq = {f.seq: f for f in frags}
    batches_of = planmod.make(frags, profile)
    # 선별에서 규칙 있음·정의로 분류된 조각(표지 없음)도 1회차로 채운다. 분류는 입력 답 또는 저장된 선별 답에서 온다.
    screened = {}
    for r in _requests(work):
        s = _stored(work, r["id"]) if r["kind"] == "screen" else None
        for a in (s or {}).get("answer", {}).get("select") or ():
            screened[a["fid"]] = a["class"]
    cfg = dict(planmod.DEFAULTS, **{k: v for k, v in profile.items() if k in ("batch", "batch_chars")})
    ruled = [f for f in frags if f.status != "뺌" and f.table is None and not f.fill
             and (have.select(f) or screened.get(f.id)) in (C_RULE, C_DEF)]
    batches_of["fill-1"] = batches_of["fill-1"] + [[f.seq for f in b] for b in
                                                   planmod._chunks(ruled, cfg["batch"], cfg["batch_chars"])]
    reqs = []
    for kind, batches in batches_of.items():
        for b in batches:
            fs = [by_seq[s] for s in b]
            if kind == "screen":
                fs = [f for f in fs if have.select(f) is None]
            else:
                fs = [f for f in fs if not any((k, ROUND[kind]) in have.fill_ for k in (("id", f.id), ("text", f.quote())))]
            if not fs:
                continue
            items = [{"fid": f.id, "doc": f.doc, "page": f.page, "outline": list(f.outline), "text": f.quote(),
                      "markers": [{"type": m.get("type"), "text": m.get("text")} for m in f.markers][:20]} for f in fs]
            terms, cut = _terms(glossary, [i["text"] for i in items], cap)
            payload = {"kind": kind, "fragments": items, "terms": terms}
            if cut:
                payload["terms_cut"] = True
            reqs.append({"id": f"{kind}-{_h(kind, [f.id for f in fs])}", "kind": kind, "fids": [f.id for f in fs],
                         "payload": payload})
    for d in g.get("documents") or ():
        for tid, (page, grid) in tables.table_ids(d).items():
            if tid in tdone:
                continue
            terms, cut = _terms(glossary, [json.dumps(grid, ensure_ascii=False)], cap)
            payload = {"kind": "tables", "table": tid, "page": page, "grid": grid, "terms": terms}
            if cut:
                payload["terms_cut"] = True
            reqs.append({"id": f"tables-{_h(tid, grid)}", "kind": "tables", "table": tid, "payload": payload})
    layout.write_jsonl(_dir(work) / "requests.jsonl", reqs)
    return status(work)


def _requests(work) -> list:
    return layout.read_jsonl(_dir(work) / "requests.jsonl")


def _answer_path(work, rid: str) -> Path:
    if not rid or any(c in rid for c in "/\\:") or rid.startswith("."):
        raise ValueError(f"요청 ID가 이상함: {rid!r}")
    return _dir(work) / "answers" / f"{rid}.json"


def check(req: dict, ans) -> list:
    """답이 요청의 스키마에 맞는지(결정적 검사). 규칙 내용의 검증은 1단계 엔진(1-8)이 한다."""
    if not isinstance(ans, dict):
        return ["답이 JSON 객체가 아님"]
    kind, bad = req["kind"], []
    if kind == "tables":
        keys, val = ans.get("keys"), ans.get("value")
        if not isinstance(keys, list) or not keys:
            bad.append("keys가 비었음")
        for k in (keys if isinstance(keys, list) else []) + ([val] if val is not None else []):
            if not isinstance(k, dict) or not isinstance(k.get("term"), str) or not isinstance(k.get("col"), int) \
                    or isinstance(k.get("col"), bool) or k["col"] < 0:
                bad.append(f"열 지정은 {{term, col(0 이상 정수)}}: {k}")
        if not isinstance(val, dict):
            bad.append("value가 없음")
        sk = ans.get("skip_rows", [])
        if not isinstance(sk, list) or any(not isinstance(x, int) or isinstance(x, bool) for x in sk):
            bad.append("skip_rows는 정수 목록")
        return bad
    want = set(req["fids"])
    if kind == "screen":
        rows = ans.get("select")
        if not isinstance(rows, list):
            return ["select가 목록이 아님"]
        seen = []
        for a in rows:
            if not isinstance(a, dict) or a.get("fid") not in want:
                bad.append(f"요청에 없는 조각: {a}")
                continue
            if a.get("class") not in CLASSES:
                bad.append(f"{a['fid']}: 분류 {a.get('class')!r}는 {'·'.join(CLASSES)} 중 하나가 아님")
            seen.append(a["fid"])
    else:
        rows = ans.get("fill")
        if not isinstance(rows, list):
            return ["fill이 목록이 아님"]
        seen, nrules = [], {}
        for a in rows:
            if not isinstance(a, dict) or a.get("fid") not in want:
                bad.append(f"요청에 없는 조각: {a if not isinstance(a, dict) else a.get('fid')}")
                continue
            if a.get("round", ROUND[kind]) != ROUND[kind]:
                bad.append(f"{a['fid']}: 회차가 {ROUND[kind]}이 아님")
            rs = a.get("rules")
            if not isinstance(rs, list) or any(not isinstance(r, dict) for r in rs):
                bad.append(f"{a['fid']}: rules는 규칙 객체 목록")
                rs = []
            for f in ("temp_terms", "closed"):
                if f in a and not (isinstance(a[f], list) and all(isinstance(x, dict) for x in a[f])):
                    bad.append(f"{a['fid']}: {f}는 객체 목록")
            nrules[a["fid"]] = len(rs)
            seen.append(a["fid"])
        for k in ans.get("links") or ():
            if not isinstance(k, dict) or k.get("fid") not in want:
                bad.append(f"연결의 조각이 요청에 없음: {k}")
                continue
            n = k.get("rule")
            if not isinstance(n, int) or isinstance(n, bool) or not 1 <= n <= nrules.get(k["fid"], 0):
                bad.append(f"{k['fid']}: 연결 규칙 순번 {n!r}가 그 조각 규칙 수 밖")
            if sum(1 for x in LINK_KEYS if x in k) != 1:
                bad.append(f"{k['fid']}: 연결 종류는 {'·'.join(LINK_KEYS)} 중 하나")
    dup = sorted({x for x in seen if seen.count(x) > 1})
    if dup:
        bad.append(f"같은 조각의 답이 둘: {dup}")
    miss = sorted(want - set(seen))
    if miss:
        bad.append(f"답이 없는 조각: {miss}")
    return bad


def _store(work, req, ans, method) -> None:
    layout.write_json(_answer_path(work, req["id"]), {"id": req["id"], "kind": req["kind"], "method": method,
                                                    "at": time.strftime("%Y-%m-%d %H:%M:%S"), "answer": ans})


def _stored(work, rid):
    p = _answer_path(work, rid)
    return layout.read_json(p) if p.exists() else None


def prompt_of(work, req: dict) -> str:
    g = _guide(work)
    return prompts.render(req["kind"], req["payload"], (g.get("profile") or {}).get("qwen_prompts"))


def next_batch(work, limit=1) -> dict:
    """답이 없는 요청(방식 2). 지시문 전체를 돌려준다: 그대로 판단하고 답 JSON을 `put`으로 넘긴다."""
    reqs = [r for r in _requests(work) if _stored(work, r["id"]) is None]
    out = [{"id": r["id"], "kind": r["kind"], "prompt": prompt_of(work, r)} for r in reqs[:max(1, int(limit))]]
    return {"ok": True, "pending": len(reqs), "items": out,
            "note": "각 prompt를 판단하고 답 JSON만 put(id, answer)으로 넘긴다" if out else "남은 요청 없음"}


def put(work, rid: str, answer, method="mcp") -> dict:
    """답 한 개를 검사해 저장한다(방식 1·2 공통). answer는 JSON 객체 또는 모델 출력 글."""
    req = {r["id"]: r for r in _requests(work)}.get(rid)
    if req is None:
        return {"ok": False, "error": f"지금 요청 목록에 없는 ID: {rid}(plan을 다시 세웠으면 next로 새 ID를 받음)"}
    if isinstance(answer, str):
        try:
            answer = prompts.answer_of(answer)
        except ValueError as e:
            return {"ok": False, "id": rid, "problems": [str(e)]}
    bad = check(req, answer)
    if bad:
        return {"ok": False, "id": rid, "problems": bad, "note": "답을 고쳐 다시 put(저장하지 않음)"}
    _store(work, req, answer, method)
    out = {"ok": True, "id": rid, "stored": True}
    if req["kind"] == "screen" and any(a["class"] in (C_RULE, C_DEF) for a in answer["select"]):
        out["planned"] = plan(work)["pending"]          # 규칙 있음·정의로 분류된 조각의 1회차 요청이 새로 생김
    return out


def merged(work, guide: dict | None = None) -> dict:
    """입력 답 + 저장된 답(지금 요청 목록에 있는 것만) → `oracle.Answers` 형식."""
    g = guide if guide is not None else _guide(work)
    base = g.get("answers") or {}
    out = {k: list(base.get(k) or ()) for k in ("select", "fill", "links", "tables")}
    for req in _requests(work):
        s = _stored(work, req["id"])
        if s is None:
            continue
        a = s["answer"]
        if req["kind"] == "screen":
            out["select"] += [{"fid": x["fid"], "class": x["class"]} for x in a["select"]]
        elif req["kind"] == "tables":
            out["tables"].append(dict({k: a[k] for k in ("keys", "value", "skip_rows") if k in a}, table=req["table"]))
        else:
            rnd = ROUND[req["kind"]]
            out["fill"] += [dict({k: v for k, v in x.items() if k != "round"}, round=rnd) for x in a["fill"]]
            out["links"] += [dict({k: v for k, v in x.items() if k != "round"}, round=rnd) for x in a.get("links") or ()]
    return out


def status(work) -> dict:
    reqs = _requests(work)
    by = {}
    for r in reqs:
        k = by.setdefault(r["kind"], {"requests": 0, "answered": 0})
        k["requests"] += 1
        k["answered"] += _stored(work, r["id"]) is not None
    return {"ok": True, "requests": len(reqs), "pending": sum(v["requests"] - v["answered"] for v in by.values()),
            "by_kind": by, "settings": {k: v for k, v in settings(work).items() if k != "prompts"}}


# ------------------------------------------------------------------ 방식 1: 자식 프로세스

def _kill_tree(p: subprocess.Popen) -> None:
    if os.name == "nt":
        subprocess.run(["taskkill", "/T", "/F", "/PID", str(p.pid)], capture_output=True)
    else:
        try:
            os.killpg(p.pid, signal.SIGKILL)
        except (ProcessLookupError, PermissionError):
            pass
    try:
        p.wait(timeout=10)
    except subprocess.TimeoutExpired:
        p.kill()


def _argv(cmd: list, prompt_file: Path, out_file: Path, text: str, inline_max: int) -> tuple[list, bool]:
    if not isinstance(cmd, list) or not cmd or not all(isinstance(x, str) for x in cmd):
        raise ValueError("config.qwen.command는 문자열 목록(실행 파일과 인자)")
    if any("{prompt}" in x for x in cmd) and len(text) > inline_max:
        raise ValueError(f"지시문이 {inline_max}자를 넘어 명령줄에 넣을 수 없음: {{prompt_file}}을 쓰는 명령으로")
    argv = [x.replace("{prompt_file}", str(prompt_file)).replace("{out_file}", str(out_file)).replace("{prompt}", text)
            for x in cmd]
    return argv, any("{out_file}" in x for x in cmd)


# 부모(작업 프로세스)가 죽으면 자식도 끝나게 한다(고아 방지, §18 M8). Windows: 작업 개체(닫히면 안의 프로세스를 끝냄),
# Linux: 부모 사망 신호. 둘 다 안 되는 곳(macOS 등)은 제한 시간과 `_kill_tree`만 쓴다.
_JOB = None


def _win_job():
    global _JOB
    if _JOB is None:
        import ctypes
        from ctypes import wintypes

        class Basic(ctypes.Structure):
            _fields_ = [("PerProcessUserTimeLimit", ctypes.c_int64), ("PerJobUserTimeLimit", ctypes.c_int64),
                        ("LimitFlags", wintypes.DWORD), ("MinimumWorkingSetSize", ctypes.c_size_t),
                        ("MaximumWorkingSetSize", ctypes.c_size_t), ("ActiveProcessLimit", wintypes.DWORD),
                        ("Affinity", ctypes.c_size_t), ("PriorityClass", wintypes.DWORD),
                        ("SchedulingClass", wintypes.DWORD)]

        class IO(ctypes.Structure):
            _fields_ = [(n, ctypes.c_uint64) for n in ("r", "w", "o", "rb", "wb", "ob")]

        class Ext(ctypes.Structure):
            _fields_ = [("Basic", Basic), ("Io", IO), ("ProcessMemoryLimit", ctypes.c_size_t),
                        ("JobMemoryLimit", ctypes.c_size_t), ("PeakProcessMemoryUsed", ctypes.c_size_t),
                        ("PeakJobMemoryUsed", ctypes.c_size_t)]
        k32 = ctypes.WinDLL("kernel32", use_last_error=True)
        k32.CreateJobObjectW.restype = wintypes.HANDLE
        k32.SetInformationJobObject.argtypes = [wintypes.HANDLE, ctypes.c_int, ctypes.c_void_p, wintypes.DWORD]
        k32.AssignProcessToJobObject.argtypes = [wintypes.HANDLE, wintypes.HANDLE]
        h = k32.CreateJobObjectW(None, None)
        info = Ext()
        info.Basic.LimitFlags = 0x2000                       # JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE
        if not h or not k32.SetInformationJobObject(h, 9, ctypes.byref(info), ctypes.sizeof(info)):
            _JOB = False
        else:
            _JOB = (k32, h)
    return _JOB


def _bind(p: subprocess.Popen) -> bool:
    if os.name != "nt":
        return sys.platform.startswith("linux")
    try:
        j = _win_job()
        return bool(j) and bool(j[0].AssignProcessToJobObject(j[1], int(p._handle)))
    except (OSError, AttributeError, ValueError):
        return False


def _pdeathsig():
    if not sys.platform.startswith("linux"):
        return None
    try:
        import ctypes
        prctl = ctypes.CDLL(None, use_errno=True).prctl        # 포크 전에 찾아 둔다(자식에서는 부르기만)
    except (OSError, AttributeError):
        return None
    return lambda: prctl(1, int(signal.SIGKILL))               # PR_SET_PDEATHSIG


def _child(argv, writes_out, out_file: Path, err_file: Path, timeout: float, cwd: Path):
    """자식 하나를 돌린다. 출력은 자식 자기 파일에만 간다. (상태, 출력 글, 오류 글, 초)."""
    t = time.perf_counter()
    kw = {"start_new_session": True, "preexec_fn": _pdeathsig()} if os.name != "nt" else {
        "creationflags": getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0)}
    with open(err_file, "wb") as ef, open(os.devnull if writes_out else out_file, "wb") as of:
        try:
            p = subprocess.Popen(argv, stdin=subprocess.DEVNULL, stdout=of, stderr=ef, cwd=str(cwd), **kw)
        except OSError as e:
            return "start_failed", "", f"{type(e).__name__}: {e}", 0.0
        _bind(p)
        try:
            code = p.wait(timeout=timeout)
        except subprocess.TimeoutExpired:
            _kill_tree(p)
            return "timeout", "", f"{timeout}초 넘음(자식과 그 하위 프로세스를 멈춤)", time.perf_counter() - t
    out = out_file.read_text(encoding="utf-8", errors="replace") if out_file.exists() else ""
    err = err_file.read_text(encoding="utf-8", errors="replace")[-2000:]
    return ("ok" if code == 0 else f"exit {code}"), out, err, time.perf_counter() - t


def run(work, limit=None, progress=None) -> dict:
    """방식 1: 답이 없는 요청마다 설정의 명령을 자식으로 부른다. 검사를 통과한 답만 저장한다."""
    cfg = settings(work)
    cmd = cfg.get("command")
    if cfg.get("method", "child") != "child" or not cmd:
        return {"ok": False, "fallback": "mcp", "note": "방식 1 명령(config.qwen.command)이 없음: 방식 2(qwen next/put)로"}
    d = _dir(work)
    tmp = d / "tmp"
    tmp.mkdir(parents=True, exist_ok=True)
    limit_tries = int(cfg["retries"]) + 1

    def tries():
        n = {}
        for r in layout.read_jsonl(d / "runs.jsonl"):
            if r.get("status") != "ok" or r.get("problems"):
                n[r["id"]] = n.get(r["id"], 0) + 1
        return n

    asked = stored = start_failed = 0
    failures = []
    while True:          # 선별 답이 1회차 요청을 새로 만들고, 실패한 요청은 상한까지 다시 묻는다
        t = tries()
        todo = [r for r in _requests(work) if _stored(work, r["id"]) is None and t.get(r["id"], 0) < limit_tries]
        if limit:
            todo = todo[:max(0, int(limit) - asked)]
        if not todo:
            break
        jobs = []
        for r in todo:
            text = prompt_of(work, r)
            pf, of, ef = tmp / f"{r['id']}.prompt.txt", tmp / f"{r['id']}.out.txt", tmp / f"{r['id']}.err.txt"
            pf.write_text(text, encoding="utf-8")
            if of.exists():
                of.unlink()
            argv, writes = _argv(cmd, pf, of, text, int(cfg["inline_max"]))
            jobs.append((r, argv, writes, of, ef))
        asked += len(jobs)
        with cf.ThreadPoolExecutor(max_workers=max(1, int(cfg["parallel"]))) as ex:
            futs = {ex.submit(_child, argv, writes, of, ef, float(cfg["timeout_s"]), tmp): r
                    for r, argv, writes, of, ef in jobs}
            for fu in cf.as_completed(futs):
                r = futs[fu]
                st, out, err, secs = fu.result()
                rec = {"id": r["id"], "status": st, "seconds": round(secs, 1), "at": time.strftime("%Y-%m-%d %H:%M:%S")}
                if st == "ok":
                    res = put(work, r["id"], out, method="child")
                    if res["ok"]:
                        stored += 1
                    else:
                        rec["problems"] = res["problems"][:20]
                else:
                    rec["error"] = err[-500:]
                    start_failed += st == "start_failed"
                if st != "ok" or rec.get("problems"):
                    failures.append(rec)
                layout.append_jsonl(d / "runs.jsonl", rec)       # 기록은 부모만 쓴다
                if progress:
                    progress("qwen", stored, asked)
        if start_failed and start_failed == asked:
            break
    t = tries()
    left = sorted(r["id"] for r in _requests(work) if _stored(work, r["id"]) is None and t.get(r["id"], 0) >= limit_tries)
    out = {"ok": not left and start_failed == 0, "asked": asked, "stored": stored, "failed_tries": len(failures),
           "gave_up": left[:50], "failures": failures[-20:], "status": status(work)}
    if asked and start_failed == asked:
        out |= {"fallback": "mcp", "note": "명령을 시작하지 못함: 방식 2(qwen next/put)로"}
    elif left:
        out["note"] = f"{limit_tries}번 물어도 검사를 통과하지 못한 요청은 방식 2(qwen next/put)나 사람 확인으로 남는다"
    return out


def python_command(script: str, *args: str) -> list:
    """시험·대역용: 지금 파이썬으로 스크립트를 부르는 명령 목록."""
    return [sys.executable, "-X", "utf8", script, *args]


__all__ = ["plan", "next_batch", "put", "merged", "status", "run", "check", "prompt_of", "settings"]
