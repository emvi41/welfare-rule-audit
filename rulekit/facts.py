"""사실 색인 facts-1(설계도 §9.3, M2).

- 파일 단위 순수 함수 `index_file`: (경로 이름, 내용, 프로필 지문, 파서 판) → 사실. 사실의 ID에 파일 경로가 들어가므로
  경로도 입력이다. 같은 입력이면 다시 파싱하지 않는다(내용 해시 + 열쇠가 같으면 건너뜀).
- 인코딩: BOM(UTF-8·UTF-16)이 있으면 따른다. 없으면 UTF-8 엄격 해석, 실패하면 CP949 엄격 해석, 둘 다 실패하면
  오류 장부에 둔다(글자를 바꿔 끼우지 않는다). 파일마다 인코딩을 기록한다.
- 줄 번호: CRLF·CR을 LF로 바꾼 뒤 파싱하므로 줄 끝 방식이 달라도 사실(줄 번호 포함)이 같다.
- 병렬: `multiprocessing`(spawn, Windows와 같은 방식). 적재: sqlite(WAL), 일괄 삽입. 주 프로세스는 파일 결과를
  모아 두지 않고 바로 적재한다.
- 색인은 언제나 전체다(대조만 사업 맥락으로 좁힌다).
"""
from __future__ import annotations

import fnmatch
import hashlib
import json
import multiprocessing as mp
import os
import sqlite3
import time
import zlib
from pathlib import Path

from . import codeatoms as ca

FACTS_VERSION = "facts-1"

# 사실 종류(파서 결과의 칸) → 색인 표. 목록 칸은 원소마다, 사전 칸은 열쇠마다 한 줄.
TABLES = {
    "classes": "types", "methods": "members", "calls": "call_sites", "strings": "strings",
    "dao_calls": "dao_candidates", "statements": "statements", "sql_fragments": "fragments",
    "submissions": "submissions", "screen": "ui_objects", "js_objects": "modules", "plsql_units": "plsql_units",
    "jobs": "jobs", "batch_jobs": "jobs", "atoms": "atoms",
    # M3(link-1): 형식 해석·화면 이벤트·상수
    "java_file": "java_files", "ui_events": "ui_events", "app_refs": "app_refs", "ui_controls": "ui_controls",
    "constants": "constants", "const_concat": "const_concat",
}
# 설계도 §9.3의 표 가운데 이 판의 파서가 아직 채우지 않는 것(M4에서 채움): 만들어만 둔다
LATER = ("predicates", "effects", "state_writes")


class FactsError(RuntimeError):
    pass


# ---------------------------------------------------------------- 파일 하나

def decode(raw: bytes) -> tuple[bytes | None, str, str | None]:
    """(UTF-8 바이트, 인코딩, 오류). 오류면 바이트는 None."""
    if raw.startswith(b"\xef\xbb\xbf"):
        try:
            raw[3:].decode("utf-8")
            return raw[3:], "utf-8-sig", None
        except UnicodeDecodeError as e:
            return None, "utf-8-sig", f"BOM은 UTF-8인데 UTF-8로 읽을 수 없음: {e.reason} @ {e.start}"
    if raw.startswith((b"\xff\xfe", b"\xfe\xff")):
        try:
            return raw.decode("utf-16").encode("utf-8"), "utf-16", None
        except UnicodeDecodeError as e:
            return None, "utf-16", f"UTF-16 BOM인데 읽을 수 없음: {e.reason}"
    try:
        raw.decode("utf-8")
        return raw, "utf-8", None
    except UnicodeDecodeError as e:
        first = f"{e.reason} @ {e.start}"
    try:
        return raw.decode("cp949").encode("utf-8"), "cp949", None
    except UnicodeDecodeError as e:
        return None, "unknown", f"UTF-8({first})·CP949({e.reason} @ {e.start}) 모두 실패"


def normalize_newlines(b: bytes) -> bytes:
    return b.replace(b"\r\n", b"\n").replace(b"\r", b"\n")


def profile_fingerprint(profile: dict | None) -> str:
    return hashlib.sha256(json.dumps(profile or {}, sort_keys=True, ensure_ascii=False).encode()).hexdigest()[:16]


def index_key(profile_fp: str) -> str:
    return f"{FACTS_VERSION}/{ca.PARSER_VERSION}/{profile_fp}"


def index_file(rel: str, raw: bytes, profile_fp: str = "", profile: dict | None = None) -> dict:
    """순수 함수. status: ok | skipped | error. profile: 플랫폼 프로필(없으면 키트 기본값), 지문은 profile_fp."""
    out = {"rel": rel, "sha256": hashlib.sha256(raw).hexdigest(), "bytes": len(raw), "key": index_key(profile_fp)}
    src, enc, err = decode(raw)
    out["encoding"] = enc
    if err:
        return out | {"status": "error", "error": f"인코딩: {err}"}
    r = ca.scan_bytes(normalize_newlines(src), rel, enc, profile)
    if "error" in r:
        return out | {"status": "error", "error": r["error"]}
    if "skipped" in r:
        return out | {"status": "skipped", "why": r["skipped"]}
    r.pop("encoding", None)
    return out | {"status": "ok", "facts": r}


_PROFILE = None


def _init(profile):
    global _PROFILE
    _PROFILE = profile


def _work(task):
    rel, path, size, mtime, old_sha, key, profile_fp = task
    try:
        raw = ca._open_path(Path(path)).read_bytes()
    except OSError as e:
        return {"rel": rel, "status": "error", "error": f"읽기: {e}", "size": size, "mtime": mtime, "sha256": None,
                "bytes": 0, "encoding": None, "key": key}
    if old_sha is not None and hashlib.sha256(raw).hexdigest() == old_sha:
        return {"rel": rel, "same": True, "size": size, "mtime": mtime}
    r = index_file(rel, raw, profile_fp, _PROFILE)
    r["size"], r["mtime"] = size, mtime
    if "facts" in r:
        r["facts"] = zlib.compress(json.dumps(r["facts"], ensure_ascii=False, separators=(",", ":")).encode(), 6)
    return r


# ---------------------------------------------------------------- 색인 데이터베이스

_SCHEMA = """
CREATE TABLE IF NOT EXISTS meta(k TEXT PRIMARY KEY, v TEXT);
CREATE TABLE IF NOT EXISTS files(rel TEXT PRIMARY KEY, system TEXT, size INTEGER, mtime INTEGER, sha256 TEXT,
  bytes INTEGER, encoding TEXT, status TEXT, error TEXT, key TEXT, facts BLOB);
CREATE INDEX IF NOT EXISTS files_status ON files(status);
"""


def _tables():
    return sorted(set(TABLES.values()) | set(LATER))


def connect(db: Path) -> sqlite3.Connection:
    db.parent.mkdir(parents=True, exist_ok=True)
    con = sqlite3.connect(str(db))
    con.execute("PRAGMA journal_mode=WAL")
    con.execute("PRAGMA synchronous=NORMAL")
    con.executescript(_SCHEMA)
    for t in _tables():
        con.execute(f"CREATE TABLE IF NOT EXISTS {t}(rel TEXT, seq INTEGER, id TEXT, line INTEGER, data TEXT)")
        con.execute(f"CREATE INDEX IF NOT EXISTS {t}_id ON {t}(id)")
        con.execute(f"CREATE INDEX IF NOT EXISTS {t}_rel ON {t}(rel)")
    return con


def _rows(rel, facts):
    for field, table in TABLES.items():
        v = facts.get(field)
        if v is None:
            continue
        if isinstance(v, list):
            items = list(enumerate(v))
        elif isinstance(v, dict):
            items = [(i, {"key": k} | (x if isinstance(x, dict) else {"value": x})) for i, (k, x) in enumerate(sorted(v.items()))]
        else:
            items = [(0, {"value": v})]
        for i, x in items:
            if not isinstance(x, dict):
                x = {"value": x}
            rid = str(x.get("id") or x.get("key") or x.get("value") or "")
            line = x.get("line") if isinstance(x.get("line"), int) else None
            yield table, (rel, i, rid, line, json.dumps(_slim(x, rel, rid, line), ensure_ascii=False,
                                                        separators=(",", ":")))


def _slim(x, rel, rid, line):
    """열(rel·id·line)과 같은 값은 data에서 뺀다(20만 파일에서 색인 크기의 약 3분의 1). rows()가 되돌린다."""
    drop = {k for k, v in (("file", rel), ("id", rid), ("line", line)) if k in x and x[k] == v and v is not None}
    return {k: v for k, v in x.items() if k not in drop} | ({"~": sorted(drop)} if drop else {})


def rows(db, table, rel=None, id=None) -> list[dict]:
    """사실 표 질의(M3 연결이 쓴다). 뺀 열 값을 되돌려 파서가 낸 사실 그대로 준다."""
    if table not in _tables():
        raise ValueError(f"사실 표가 아닙니다: {table}")
    q, args = f"SELECT rel, id, line, data FROM {table}", []
    conds = [(c, v) for c, v in (("rel", rel), ("id", id)) if v is not None]
    if conds:
        q += " WHERE " + " AND ".join(f"{c} = ?" for c, _ in conds)
        args = [v for _, v in conds]
    con = sqlite3.connect(str(db))
    out = []
    for r, rid, line, data in con.execute(q + " ORDER BY rel, seq", args):
        x = json.loads(data)
        back = {"file": r, "id": rid, "line": line}
        out.append({k: back[k] for k in x.pop("~", ())} | x)
    con.close()
    return out


def _delete(con, rels):
    for t in _tables():
        con.executemany(f"DELETE FROM {t} WHERE rel = ?", [(r,) for r in rels])
    con.executemany("DELETE FROM files WHERE rel = ?", [(r,) for r in rels])


# ---------------------------------------------------------------- 전체 색인(증분)

def walk(roots, include=None, exclude=None):
    """(rel, path, size, mtime_ns) 목록, 순서 고정. roots: codeatoms.parse_roots 형식."""
    include = include or ca.DEFAULT_INCLUDE
    exclude = ca.DEFAULT_EXCLUDE + list(exclude or [])
    out = []
    for label, root in ca.parse_roots(roots):
        for dp, dn, fn in os.walk(root):
            dn[:] = sorted(d for d in dn if d not in (".git", "node_modules"))
            for f in sorted(fn):
                p = Path(dp) / f
                rel = p.relative_to(root).as_posix()
                if label:
                    rel = f"{label}/{rel}"
                r = "/" + rel
                if not any(fnmatch.fnmatch(r, "*" + x if not x.startswith("*") else x) for x in include):
                    continue
                if any(fnmatch.fnmatch(r, x) for x in exclude):
                    continue
                st = p.stat()
                out.append((rel, str(p), st.st_size, st.st_mtime_ns))
    return out


def build(roots, db, profile=None, workers=None, batch=500, rehash=False, include=None, exclude=None,
          progress=None, min_parallel=200) -> dict:
    """전체 색인. 바뀌지 않은 파일(크기·수정 시각이 같고 열쇠가 같음)은 읽지 않는다. rehash=True면 모두 해시를 다시 본다.
    바뀐 파일도 내용 해시가 같으면 다시 파싱하지 않는다. 사라진 파일은 지운다."""
    t0 = time.perf_counter()
    db = Path(db)
    fp = profile_fingerprint(profile)
    key = index_key(fp)
    con = connect(db)
    con.execute("INSERT OR REPLACE INTO meta VALUES('version', ?)", (FACTS_VERSION,))
    # 연결(link-1)이 시스템 이름을 안다: 이름 없는 최상위 하나면 [""], 여럿이면 붙인 이름들
    con.execute("INSERT OR REPLACE INTO meta VALUES('roots', ?)",
                (json.dumps([lb for lb, _ in ca.parse_roots(roots)]),))
    files = walk(roots, include, exclude)
    t_walk = time.perf_counter() - t0
    old = {r: (s, m, h, k) for r, s, m, h, k in con.execute("SELECT rel, size, mtime, sha256, key FROM files")}
    seen = {f[0] for f in files}
    gone = sorted(set(old) - seen)
    tasks, unchanged = [], 0
    for rel, path, size, mtime in files:
        o = old.get(rel)
        if o and o[3] == key and not rehash and o[0] == size and o[1] == mtime:
            unchanged += 1
            continue
        tasks.append((rel, path, size, mtime, o[2] if o and o[3] == key else None, key, fp))
    stats = {"files": len(files), "unchanged": unchanged, "removed": len(gone), "hash_same": 0, "parsed": 0,
             "ok": 0, "skipped": 0, "errors": 0}
    with con:
        _delete(con, gone)
    n = workers if workers is not None else (os.cpu_count() or 1)
    t1 = time.perf_counter()
    if n > 1 and len(tasks) >= min_parallel:
        ctx = mp.get_context("spawn")
        pool = ctx.Pool(n, initializer=_init, initargs=(profile,))
        it = pool.imap_unordered(_work, tasks, chunksize=max(1, min(64, len(tasks) // (n * 8) or 1)))
    else:
        pool = None
        _init(profile)
        it = map(_work, tasks)
    try:
        buf = []
        for i, r in enumerate(it, 1):
            buf.append(r)
            if len(buf) >= batch:
                _flush(con, buf, stats)
                buf = []
            if progress and i % 5000 == 0:
                progress(i, len(tasks))
        _flush(con, buf, stats)
    finally:
        if pool is not None:
            pool.close()
            pool.join()
    t_parse = time.perf_counter() - t1
    con.execute("PRAGMA wal_checkpoint(TRUNCATE)")
    agg = dict(con.execute("SELECT status, COUNT(*) FROM files GROUP BY status").fetchall())
    enc = dict(con.execute("SELECT encoding, COUNT(*) FROM files GROUP BY encoding").fetchall())
    counts = {t: con.execute(f"SELECT COUNT(*) FROM {t}").fetchone()[0] for t in _tables()}
    con.close()
    return stats | {"walk_s": round(t_walk, 2), "parse_load_s": round(t_parse, 2),
                    "total_s": round(time.perf_counter() - t0, 2), "workers": n if pool is not None else 1,
                    "by_status": agg, "encodings": {str(k): v for k, v in enc.items()}, "tables": counts,
                    "not_filled_yet": list(LATER), "db_bytes": db.stat().st_size}


def _flush(con, buf, stats):
    if not buf:
        return
    with con:
        same = [r for r in buf if r.get("same")]
        con.executemany("UPDATE files SET size = ?, mtime = ? WHERE rel = ?",
                        [(r["size"], r["mtime"], r["rel"]) for r in same])
        stats["hash_same"] += len(same)
        new = [r for r in buf if not r.get("same")]
        _delete(con, [r["rel"] for r in new])
        rows = {}
        for r in new:
            stats["parsed"] += 1
            stats[{"ok": "ok", "skipped": "skipped", "error": "errors"}[r["status"]]] += 1
            if r["status"] == "ok":
                for t, row in _rows(r["rel"], json.loads(zlib.decompress(r["facts"]))):
                    rows.setdefault(t, []).append(row)
        con.executemany("INSERT INTO files VALUES(?,?,?,?,?,?,?,?,?,?,?)",
                        [(r["rel"], r["rel"].split("/", 1)[0] if "/" in r["rel"] else "", r["size"], r["mtime"],
                          r["sha256"], r["bytes"], r["encoding"], r["status"], r.get("error") or r.get("why"),
                          r["key"], r.get("facts")) for r in new])
        for t, rs in rows.items():
            con.executemany(f"INSERT INTO {t} VALUES(?,?,?,?,?)", rs)


# ---------------------------------------------------------------- 읽기

def results(db) -> dict:
    """{rel: 파서 결과} — codeatoms.link가 받는 형식(연결은 M3)."""
    con = sqlite3.connect(str(db))
    out = {}
    for rel, status, err, blob in con.execute("SELECT rel, status, error, facts FROM files ORDER BY rel"):
        if status == "ok":
            out[rel] = json.loads(zlib.decompress(blob))
        elif status == "skipped":
            out[rel] = {"skipped": err}
        else:
            out[rel] = {"error": err}
    con.close()
    return out


def error_ledger(db) -> list[dict]:
    con = sqlite3.connect(str(db))
    rows = [{"rel": r, "encoding": e, "error": m} for r, e, m in
            con.execute("SELECT rel, encoding, error FROM files WHERE status = 'error' ORDER BY rel")]
    con.close()
    return rows


def digest(db, system: str | None = None) -> str:
    """확보한 소스의 내용 지문: (경로, 내용 해시)를 정렬해 합친 SHA-256. 출처 장부에 적는다."""
    con = sqlite3.connect(str(db))
    q = "SELECT rel, sha256 FROM files" + (" WHERE system = ?" if system is not None else "") + " ORDER BY rel"
    h = hashlib.sha256()
    for rel, sha in con.execute(q, (system,) if system is not None else ()):
        h.update(f"{rel}\0{sha}\n".encode())
    con.close()
    return h.hexdigest()


__all__ = ["FACTS_VERSION", "TABLES", "decode", "normalize_newlines", "index_file", "build", "results", "rows",
           "error_ledger", "digest", "profile_fingerprint", "connect", "walk"]
