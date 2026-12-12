"""코드 쪽 규칙화의 진입점 묶음 내보내기와 이어 하기(설계도 §11.2·§15, M8).

규칙화는 두 단계다.

- 가 단계(걷기): 진입점을 묶음(설정 `entry_batch`)으로 나눠 경로를 걷고 효과 행(raw)을 만든다. 묶음이 끝날 때마다
  행·장부·효과 지점·통계·요약(사업별 용어, 결정 열, 조건에 나온 용어)을 한 트랜잭션으로 저장한다. 중단되면 끝난 묶음을
  건너뛰고 다음 묶음부터 이어 한다. 진입점은 서로 독립이고 캐시는 다시 만들 수 있는 값뿐이라 이어 한 결과가 같다.
- 나 단계(정리): 저장한 행을 순서대로 읽어 맥락 원자·규칙(중복 제거 표)·쓰기 경로·읽기 묶음·근거를 만든다. 중간에
  멈추면 나 단계만 처음부터 다시 한다(가 단계의 몇 분의 일).

저장소는 둘이다. `MemStore`는 메모리(사례·시험, 기존 `build()`와 같은 결과), `SqlStore`는 작업 폴더의 sqlite
파일이다(전체 규모: 메모리에는 묶음 하나와 요약만 든다). 두 저장소의 산출물은 같다(`tests/test_code_stream.py`).

행은 조건 객체(IR 자료형)를 담으므로 pickle로 저장한다. 읽을 때는 이 엔진의 자료형(dataclass)과 몇 가지 내장 형식만
허용하는 제한 해제기를 쓴다(작업 폴더 파일이 바뀌어 임의 코드가 실행되는 일을 막음).
"""
from __future__ import annotations

import dataclasses
import hashlib
import importlib
import io
import json
import pickle
import sqlite3
from pathlib import Path

from .base import CodeError

STORE_FORMAT = "code-stream-1"
_BUILTINS = {"set", "frozenset", "tuple", "list", "dict", "bytes", "bytearray", "complex"}


class _SafeUnpickler(pickle.Unpickler):
    def find_class(self, module, name):
        if module == "builtins" and name in _BUILTINS:
            return getattr(__import__("builtins"), name)
        if (module, name) == ("decimal", "Decimal"):
            import decimal
            return decimal.Decimal
        if module.startswith("rulekit.engine."):
            obj = getattr(importlib.import_module(module), name, None)
            if isinstance(obj, type) and (dataclasses.is_dataclass(obj) or name == "_Bottom"):
                return obj
        raise CodeError(f"저장 행에 허용하지 않는 형식: {module}.{name}")


def dumps(obj) -> bytes:
    return pickle.dumps(obj, protocol=5)


def loads(b: bytes):
    return _SafeUnpickler(io.BytesIO(b)).load()


def fingerprint(*parts) -> str:
    """입력 지문: 설정·프로필·용어집·테이블 명세·그래프 파일 같은 값을 넣는다(바뀌면 이어 하지 않음)."""
    h = hashlib.sha256()
    for p in parts:
        h.update(json.dumps(p, ensure_ascii=False, sort_keys=True, default=str).encode("utf-8"))
        h.update(b"\0")
    return h.hexdigest()


class _Summary:
    """가 단계 요약: 나 단계가 전체를 보기 전에 알아야 하는 값(사업별 용어, 결정 열, 조건에 나온 용어)."""

    def __init__(self):
        self.progs: dict = {}
        self.written: set = set()
        self.pterms: set = set()

    def merge(self, d: dict):
        for t, ps in d["progs"].items():
            self.progs.setdefault(t, set()).update(ps)
        self.written |= d["written"]
        self.pterms |= d["pterms"]

    def state(self) -> set:
        return self.pterms & self.written


class MemStore:
    """메모리 저장소(이어 하기 없음). 산출물은 목록 그대로 `rules`·`paths`·`reads`·`ledger`·`evidence`."""

    resumable = False

    def __init__(self):
        self.rows, self.ledger_a, self.points, self.pending, self.stats_a = [], [], set(), [], {}
        self.summary = _Summary()
        self.rules, self.paths, self.evidence = [], [], {}
        self._seen, self._groups = {}, {}
        self.led = {"ctx": [], "rules": [], "paths": []}
        self.reads: list = []

    # 가 단계
    def begin(self, nbatches, size, fp, entries_fp) -> None:
        pass

    def done(self, i) -> bool:
        return False

    def finished(self) -> bool:
        return False

    def put_batch(self, i, rows, ledger, points, pending, stats, summary) -> None:
        self.rows.extend(rows)
        self.ledger_a.extend(ledger)
        self.points |= points
        self.pending.extend(pending)
        for k, v in stats.items():
            self.stats_a[k] = self.stats_a.get(k, 0) + v
        self.summary.merge(summary)

    def load_a(self) -> tuple:
        return self.stats_a, self.points, self.pending, self.summary

    # 나 단계
    def begin_b(self) -> None:
        pass

    def iter_rows(self):
        return iter(self.rows)

    def sink(self, phase):
        return self.led[phase]

    def rule_id(self, key, rule) -> tuple[str, bool]:
        rid = self._seen.get(key)
        if rid is not None:
            return rid, False
        rid = f"code.{len(self.rules) + 1}"
        rule["id"] = rid
        self._seen[key] = rid
        self.rules.append(rule)
        return rid, True

    def add_evidence(self, rid, make, cap) -> None:
        lst = self.evidence.setdefault(rid, [])
        if len(lst) < cap:
            ev = make()
            if ev not in lst:
                lst.append(ev)

    def npaths(self) -> int:
        return len(self.paths)

    def add_path(self, d) -> None:
        self.paths.append(d)

    def group(self, key, make, rid) -> None:
        g = self._groups.get(key)
        if g is None:
            g = self._groups[key] = dict(make(), rules=set())
        g["rules"].add(rid)

    def end_b(self, stats) -> None:
        self.reads = [_read(i, g, sorted(g["rules"])) for i, (_, g) in enumerate(sorted(self._groups.items()), 1)]
        self.stats = stats

    def ledger(self) -> list:
        return self.ledger_a + self.led["ctx"] + self.led["rules"] + self.led["paths"]


def _read(i, g, rules) -> dict:
    """읽기 묶음 → 읽기 레코드(키 순서는 기존 `_reads`와 같다)."""
    d = {"id": f"R{i}", "column": g["column"], "op": g["op"], "term": g["term"], "pred": g["pred"], "rules": rules}
    if "value" in g:
        d["value"] = g["value"]
    if g.get("keys"):
        d["keys"] = g["keys"]
    if g.get("current") is not None:
        d["current"] = g["current"]
    if g.get("of_path"):
        d["of_path"] = g["of_path"]
    if g.get("table"):
        d["table"] = g["table"]
    if g["mode"] != "row":
        d["mode"], d["members"] = g["mode"], False
    return d


_SCHEMA = """
CREATE TABLE IF NOT EXISTS meta(k TEXT PRIMARY KEY, v TEXT);
CREATE TABLE IF NOT EXISTS batches(i INTEGER PRIMARY KEY, summary BLOB);
CREATE TABLE IF NOT EXISTS rows(i INTEGER, seq INTEGER, blob BLOB, PRIMARY KEY(i, seq)) WITHOUT ROWID;
CREATE TABLE IF NOT EXISTS rules(n INTEGER PRIMARY KEY, key TEXT UNIQUE, data BLOB);
CREATE TABLE IF NOT EXISTS paths(n INTEGER PRIMARY KEY, data BLOB);
CREATE TABLE IF NOT EXISTS groups(gid INTEGER PRIMARY KEY, key TEXT UNIQUE, data BLOB);
CREATE TABLE IF NOT EXISTS group_rules(gid INTEGER, rid TEXT, PRIMARY KEY(gid, rid)) WITHOUT ROWID;
CREATE TABLE IF NOT EXISTS evidence(rid INTEGER, n INTEGER, data BLOB, PRIMARY KEY(rid, n)) WITHOUT ROWID;
CREATE TABLE IF NOT EXISTS ledger(phase INTEGER, seq INTEGER, data BLOB, PRIMARY KEY(phase, seq)) WITHOUT ROWID;
"""
_PHASES = {"ctx": 1, "rules": 2, "paths": 3}
_B_TABLES = ("rules", "paths", "groups", "group_rules", "evidence", "ledger")


class _Sink:
    """나 단계 장부: 모아 두었다가 일정 수마다 저장소에 쓴다(순서 유지)."""

    def __init__(self, con, phase):
        self.con, self.phase, self.buf, self.n = con, phase, [], 0

    def append(self, item):
        self.buf.append(item)
        if len(self.buf) >= 5000:
            self.flush()

    def flush(self):
        self.con.executemany("INSERT INTO ledger VALUES(?,?,?)",
                             [(self.phase, self.n + k, dumps(x)) for k, x in enumerate(self.buf)])
        self.n += len(self.buf)
        self.buf = []


class SqlStore:
    """작업 폴더의 sqlite 저장소. 같은 지문·묶음 크기로 다시 열면 끝난 가 단계 묶음과 끝난 나 단계를 건너뛴다."""

    resumable = True

    def __init__(self, path):
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.con = sqlite3.connect(self.path, isolation_level=None)
        self.con.execute("PRAGMA journal_mode=WAL")
        self.con.execute("PRAGMA synchronous=NORMAL")
        self.con.executescript(_SCHEMA)
        self._sinks: dict = {}
        self._group_lru: dict = {}
        self.stats: dict = {}

    def close(self):
        self.con.close()

    def _meta(self, k, default=None):
        r = self.con.execute("SELECT v FROM meta WHERE k=?", (k,)).fetchone()
        return json.loads(r[0]) if r else default

    def _set(self, k, v):
        self.con.execute("INSERT OR REPLACE INTO meta VALUES(?,?)", (k, json.dumps(v, ensure_ascii=False)))

    # 가 단계
    def begin(self, nbatches, size, fp, entries_fp) -> None:
        want = {"format": STORE_FORMAT, "fingerprint": fp, "entries": entries_fp, "batch": size, "nbatches": nbatches}
        have = {k: self._meta(k) for k in want}
        if any(v is not None for v in have.values()) and have != want:
            diff = sorted(k for k in want if have[k] != want[k])
            raise CodeError(f"저장소의 이전 실행과 입력·설정이 다름({', '.join(diff)}): 새 폴더에서 다시 시작하거나 reset")
        self.con.execute("BEGIN")
        for k, v in want.items():
            self._set(k, v)
        self.con.execute("COMMIT")

    def reset(self) -> None:
        self.con.execute("BEGIN")
        for t in ("meta", "batches", "rows") + _B_TABLES:
            self.con.execute(f"DELETE FROM {t}")
        self.con.execute("COMMIT")

    def done(self, i) -> bool:
        return self.con.execute("SELECT 1 FROM batches WHERE i=?", (i,)).fetchone() is not None

    def done_count(self) -> int:
        return self.con.execute("SELECT count(*) FROM batches").fetchone()[0]

    def finished(self) -> bool:
        return bool(self._meta("b_done"))

    def put_batch(self, i, rows, ledger, points, pending, stats, summary) -> None:
        self.con.execute("BEGIN")
        self.con.execute("DELETE FROM rows WHERE i=?", (i,))
        self.con.executemany("INSERT INTO rows VALUES(?,?,?)", [(i, k, dumps(r)) for k, r in enumerate(rows)])
        blob = dumps({"ledger": ledger, "points": points, "pending": pending, "stats": stats, "summary": summary})
        self.con.execute("INSERT OR REPLACE INTO batches VALUES(?,?)", (i, blob))
        self.con.execute("COMMIT")

    def _batches(self):
        for (blob,) in self.con.execute("SELECT summary FROM batches ORDER BY i"):
            yield loads(blob)

    def load_a(self) -> tuple:
        stats, points, pending, summ = {}, set(), [], _Summary()
        for b in self._batches():
            for k, v in b["stats"].items():
                stats[k] = stats.get(k, 0) + v
            points |= b["points"]
            pending.extend(b["pending"])
            summ.merge(b["summary"])
        return stats, points, pending, summ

    # 나 단계
    def begin_b(self) -> None:
        self.con.execute("BEGIN")
        for t in _B_TABLES:
            self.con.execute(f"DELETE FROM {t}")
        self._set("b_done", False)
        self.con.execute("COMMIT")
        self.con.execute("BEGIN")
        self._nrules = self._npaths = 0
        self._sinks = {}

    def iter_rows(self):
        cur = self.con.cursor()
        cur.execute("SELECT blob FROM rows ORDER BY i, seq")
        for (blob,) in cur:
            yield loads(blob)

    def sink(self, phase):
        if phase not in self._sinks:
            self._sinks[phase] = _Sink(self.con, _PHASES[phase])
        return self._sinks[phase]

    def rule_id(self, key, rule) -> tuple[str, bool]:
        r = self.con.execute("SELECT n FROM rules WHERE key=?", (key,)).fetchone()
        if r is not None:
            return f"code.{r[0]}", False
        self._nrules += 1
        rule["id"] = f"code.{self._nrules}"
        self.con.execute("INSERT INTO rules VALUES(?,?,?)", (self._nrules, key, dumps(rule)))
        return rule["id"], True

    def add_evidence(self, rid, make, cap) -> None:
        n = int(rid.split(".", 1)[1])
        have = [loads(j) for (j,) in self.con.execute("SELECT data FROM evidence WHERE rid=? ORDER BY n", (n,))]
        if len(have) >= cap:
            return
        ev = make()
        if ev not in have:
            self.con.execute("INSERT INTO evidence VALUES(?,?,?)", (n, len(have), dumps(ev)))

    def npaths(self) -> int:
        return self._npaths

    def add_path(self, d) -> None:
        self._npaths += 1
        self.con.execute("INSERT INTO paths VALUES(?,?)", (self._npaths, dumps(d)))

    def group(self, key, make, rid) -> None:
        gid = self._group_lru.get(key)
        if gid is None:
            r = self.con.execute("SELECT gid FROM groups WHERE key=?", (key,)).fetchone()
            if r is None:
                cur = self.con.execute("INSERT INTO groups(key, data) VALUES(?,?)",
                                       (key, dumps(make())))
                gid = cur.lastrowid
            else:
                gid = r[0]
            if len(self._group_lru) > 20000:
                self._group_lru.clear()
            self._group_lru[key] = gid
        self.con.execute("INSERT OR IGNORE INTO group_rules VALUES(?,?)", (gid, rid))

    def end_b(self, stats) -> None:
        for s in self._sinks.values():
            s.flush()
        self._set("stats", stats)
        self._set("b_done", True)
        self.con.execute("COMMIT")

    # 산출물(나 단계가 끝난 뒤)
    def iter_rules(self):
        for (j,) in self.con.execute("SELECT data FROM rules ORDER BY n"):
            yield loads(j)

    def iter_paths(self):
        for (j,) in self.con.execute("SELECT data FROM paths ORDER BY n"):
            yield loads(j)

    def iter_reads(self):
        cur = self.con.cursor()
        cur.execute("SELECT gid, data FROM groups ORDER BY key")
        for i, (gid, j) in enumerate(cur, 1):
            rules = [r for (r,) in self.con.execute("SELECT rid FROM group_rules WHERE gid=? ORDER BY rid", (gid,))]
            yield _read(i, loads(j), rules)

    def iter_ledger(self):
        for b in self._batches():
            yield from b["ledger"]
        for (j,) in self.con.execute("SELECT data FROM ledger ORDER BY phase, seq"):
            yield loads(j)

    def iter_evidence(self):
        """(규칙 ID, 근거 목록), 규칙 번호 순."""
        cur, lst = None, []
        for n, j in self.con.execute("SELECT rid, data FROM evidence ORDER BY rid, n"):
            if n != cur and cur is not None:
                yield f"code.{cur}", lst
                lst = []
            cur = n
            lst.append(loads(j))
        if cur is not None:
            yield f"code.{cur}", lst

    def final_stats(self) -> dict:
        return self._meta("stats") or {}

    def points(self) -> set:
        return self.load_a()[1]


__all__ = ["MemStore", "SqlStore", "STORE_FORMAT", "fingerprint", "dumps", "loads"]
