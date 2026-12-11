"""DB 스냅샷 snapshot-1(설계도 §9.9, M2): 오라클 MCP로 받은 기준 테이블 행이 DB의 그 행과 같은지 바깥에서 다시 계산해 확인한다.

도구는 DB에 접속하지 않는다. 도구가 읽기 전용 SELECT를 만들고(모두 readonly.check_sql 통과), Qwen이 oracle19c-mcp로
실행해 결과를 돌려주면, 도구가 다음 조회를 내거나 검사 결과를 낸다(`Session`의 단계 기계).

검사(하나라도 어기면 스냅샷 거부, §9.9)
1. 행마다 받은 값으로 `길이:값`(길이 = DB 문자 집합 바이트 수, NULL = `-1:`) 직렬화와 SHA-256을 다시 계산해 DB가 준 해시와 대조
2. 모든 쪽에 걸쳐 키(직렬화 바이트)가 유일
3. 받은 행 수·행 해시 앞 12자리 합의 누계 = 전체 합계 조회
4. 시작·끝 합계가 같음. 3·4가 어긋나면 테이블이 바뀐 것으로 보고 처음부터 다시 받는다(상한, 기본 3회)

오라클 동작(분석 함수는 WHERE 뒤 계산, STANDARD_HASH는 DB 문자 집합 바이트로 해시, `AS OF SCN` 문법)은 문서에 근거한
[추론]이고 P0에서 사내 19c로 확인한다(§19.1).
"""
from __future__ import annotations

import hashlib
import json
import math
import re
from decimal import Decimal, InvalidOperation

from . import readonly as RO

SNAPSHOT_VERSION = "snapshot-1"

# 오라클 문자 집합 → 파이썬 코덱(공개 표준 대응, 사내 값 아님). 설정 codecs로 더하거나 바꾼다.
# UTF8은 CESU-8이라 기본 다국어 평면 밖 글자는 바이트가 다르다: 그런 값이 있으면 약한 검사로 보낸다.
CHARSETS = {"AL32UTF8": "utf-8", "UTF8": "cesu-8", "KO16MSWIN949": "cp949", "KO16KSC5601": "euc_kr",
            "US7ASCII": "ascii", "WE8MSWIN1252": "cp1252", "WE8ISO8859P1": "latin-1", "JA16SJIS": "shift_jis",
            "ZHS16GBK": "gbk"}
MAX_BYTES_PER_CHAR = {"utf-8": 4, "cesu-8": 3, "cp949": 2, "euc_kr": 2, "shift_jis": 2, "gbk": 2}
UNICODE_CODECS = ("utf-8", "cesu-8")

TEXT = ("VARCHAR2", "CHAR", "VARCHAR")
NTEXT = ("NVARCHAR2", "NCHAR")
NUMBER = ("NUMBER", "FLOAT", "BINARY_FLOAT", "BINARY_DOUBLE", "INTEGER")
LOB = ("CLOB", "NCLOB", "BLOB", "LONG", "LONG RAW", "BFILE")

DEFAULTS = {"page_size": 500, "string_limit": 4000, "retries": 3}

_NAME = re.compile(r"[A-Za-z][A-Za-z0-9_$#]{0,127}")
_TABLE = re.compile(r"[A-Za-z][A-Za-z0-9_$#]{0,127}(\.[A-Za-z][A-Za-z0-9_$#]{0,127})?")
_ROWID = re.compile(r"[A-Za-z0-9+/]{18}")


class SnapshotError(ValueError):
    pass


# ---------------------------------------------------------------- 직렬화(도구 쪽 다시 계산)

def encode(text: str, codec: str) -> bytes:
    if codec == "cesu-8":
        if any(ord(ch) > 0xFFFF for ch in text):
            raise UnicodeEncodeError("cesu-8", text, 0, 1, "기본 다국어 평면 밖 글자")
        return text.encode("utf-8")
    return text.encode(codec)


def serialize(cells, codec: str) -> bytes:
    out = []
    for v in cells:
        if v is None:
            out.append(b"-1:")
        else:
            b = encode(str(v), codec)
            out.append(str(len(b)).encode("ascii") + b":" + b)
    return b"".join(out)


def sha_hex(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest().upper()


def row_hash(cells, groups, codec: str) -> str:
    """groups: 열 위치 묶음 목록. 묶음이 하나면 직렬화의 해시, 여럿이면 묶음 해시(16진 대문자)를 이은 문자열의 해시."""
    if len(groups) == 1:
        return sha_hex(serialize(cells, codec))
    return sha_hex("".join(sha_hex(serialize([cells[i] for i in g], codec)) for g in groups).encode("ascii"))


def hash_part(h: str) -> int:
    return int(h[:12], 16)


# ---------------------------------------------------------------- 조회문 만들기

def _codec(nls: dict | None, codecs: dict | None):
    if not nls:
        return None
    cs = str(nls.get("NLS_CHARACTERSET") or "").upper()
    return {**CHARSETS, **(codecs or {})}.get(cs)


class Plan:
    """spec: {table, columns:[{name, type, data_length?, char_length?}], keys:[열 이름], unique_key, where, page_size,
    string_limit, iot}. 열 정보는 ALL_TAB_COLUMNS(DATA_TYPE·DATA_LENGTH·CHAR_LENGTH), 키는 기본 키·유일 키."""

    def __init__(self, spec: dict, nls: dict | None = None, codecs: dict | None = None):
        self.spec = spec = dict(spec)
        t = str(spec.get("table") or "")
        if not _TABLE.fullmatch(t):
            raise SnapshotError(f"테이블 이름이 올바르지 않습니다: {t!r}")
        self.table = t.upper()
        cols = spec.get("columns") or []
        if not cols:
            raise SnapshotError("columns(열 명세)가 필요합니다")
        for c in cols:
            if not _NAME.fullmatch(str(c.get("name") or "")):
                raise SnapshotError(f"열 이름이 올바르지 않습니다: {c.get('name')!r}")
        self.columns = [dict(c, name=c["name"].upper(), type=str(c.get("type") or "").upper()) for c in cols]
        names = [c["name"] for c in self.columns]
        if len(set(names)) != len(names):
            raise SnapshotError("열 이름이 겹칩니다")
        self.keys = [k.upper() for k in spec.get("keys") or []]
        missing = [k for k in self.keys if k not in names]
        if missing:
            raise SnapshotError(f"키 열이 columns에 없습니다: {missing}")
        self.unique_key = bool(spec.get("unique_key", bool(self.keys)))
        self.where = str(spec.get("where") or "").strip() or "1 = 1"
        self.page_size = int(spec.get("page_size") or DEFAULTS["page_size"])
        self.limit = int(spec.get("string_limit") or DEFAULTS["string_limit"])
        if self.page_size < 1:
            raise SnapshotError("page_size는 1 이상입니다")
        self.iot = bool(spec.get("iot"))
        if self.iot and len(self.keys) != 1:
            raise SnapshotError("인덱스 구성 테이블은 키 열 하나로만 나눠 받습니다(복합 키는 아직 없음)")
        self.nls = nls
        self.codec = _codec(nls, codecs)
        self.weak_reasons = []
        if nls is not None and self.codec is None:
            self.weak_reasons.append(f"문자 집합 {nls.get('NLS_CHARACTERSET')}의 코덱을 정하지 못함")
        self.values = [c for c in self.columns if c["type"].split("(")[0] not in LOB]
        lobs = [c["name"] for c in self.columns if c["type"].split("(")[0] in LOB]
        if lobs:
            self.weak_reasons.append(f"LOB 열은 해시하지 않음: {lobs}")
        for c in self.values:
            base = c["type"].split("(")[0]
            if base in NTEXT and self.codec is not None and self.codec not in UNICODE_CODECS:
                self.weak_reasons.append(f"{c['name']}: 각국어 문자 열을 비유니코드 DB 문자 집합으로 바꾸면 손실될 수 있음")
            if base not in TEXT + NTEXT + NUMBER and base not in ("DATE",) and not base.startswith("TIMESTAMP"):
                self.weak_reasons.append(f"{c['name']}: 형식 {c['type']}의 고정 직렬화가 없음")
        self.groups = self._groups()

    # 열마다 고정 문자열 식과 최대 바이트
    def text_expr(self, c) -> str:
        n, base = f"t.{c['name']}", c["type"].split("(")[0]
        if base in NUMBER:
            return f"TO_CHAR({n}, 'TM9', 'NLS_NUMERIC_CHARACTERS=''.,''')"
        if base == "DATE":
            return f"TO_CHAR({n}, 'YYYYMMDDHH24MISS')"
        if base.startswith("TIMESTAMP"):
            return f"TO_CHAR({n}, 'YYYYMMDDHH24MISSFF9')"
        if base in NTEXT:
            return f"TO_CHAR({n})"
        return n

    def max_bytes(self, c) -> int:
        base = c["type"].split("(")[0]
        if base in NUMBER:
            m = 64
        elif base == "DATE":
            m = 14
        elif base.startswith("TIMESTAMP"):
            m = 23
        elif base in NTEXT:
            m = int(c.get("char_length") or c.get("data_length") or 4000) * MAX_BYTES_PER_CHAR.get(self.codec, 4)
        else:
            m = int(c.get("data_length") or 4000)
        return len(str(m)) + 1 + m

    def ser_expr(self, c) -> str:
        e = self.text_expr(c)
        return f"CASE WHEN {e} IS NULL THEN '-1:' ELSE LENGTHB({e}) || ':' || {e} END"

    def _groups(self):
        groups, cur, size = [], [], 0
        for i, c in enumerate(self.values):
            m = self.max_bytes(c)
            if m > self.limit:
                self.weak_reasons.append(f"{c['name']}: 한 열의 직렬화 최대 {m}바이트가 문자열 상한 {self.limit}을 넘음")
                m = 0
            if cur and size + m > self.limit:
                groups.append(cur)
                cur, size = [], 0
            cur.append(i)
            size += m
        if cur:
            groups.append(cur)
        if len(groups) * 64 > self.limit:
            self.weak_reasons.append("묶음 해시를 이은 길이가 문자열 상한을 넘음")
        return groups

    @property
    def weak(self) -> bool:
        return bool(self.weak_reasons)

    def hash_expr(self) -> str:
        sers = [self.ser_expr(c) for c in self.values]
        if len(self.groups) == 1:
            return f"STANDARD_HASH({' || '.join(sers)}, 'SHA256')"
        parts = [f"RAWTOHEX(STANDARD_HASH({' || '.join(sers[i] for i in g)}, 'SHA256'))" for g in self.groups]
        return f"STANDARD_HASH({' || '.join(parts)}, 'SHA256')"

    def _from(self, scn) -> str:
        if scn is None:
            return f"{self.table} t"
        if not re.fullmatch(r"\d{1,30}", str(scn)):
            raise SnapshotError(f"SCN이 숫자가 아닙니다: {scn!r}")
        return f"{self.table} AS OF SCN {int(scn)} t"

    # 조회문
    def nls_sql(self) -> str:
        return ("SELECT PARAMETER, VALUE FROM NLS_DATABASE_PARAMETERS "
                "WHERE PARAMETER IN ('NLS_CHARACTERSET', 'NLS_NCHAR_CHARACTERSET')")

    @staticmethod
    def scn_sql() -> str:
        return "SELECT TO_CHAR(DBMS_FLASHBACK.GET_SYSTEM_CHANGE_NUMBER) AS SCN FROM DUAL"

    def totals_sql(self, scn=None) -> str:
        if self.weak:
            stats = []
            for i, c in enumerate(self.values, 1):
                e = self.text_expr(c)
                stats.append(f"COUNT({e}) AS N{i}")
                if c["type"].split("(")[0] in NUMBER:
                    stats.append(f"TO_CHAR(SUM(t.{c['name']}), 'TM9', 'NLS_NUMERIC_CHARACTERS=''.,''') AS S{i}")
            return f"SELECT COUNT(*) AS CNT, {', '.join(stats)} FROM {self._from(scn)} WHERE ({self.where})"
        hs = f"SUM(TO_NUMBER(SUBSTR(RAWTOHEX({self.hash_expr()}), 1, 12), 'XXXXXXXXXXXX'))"
        return f"SELECT COUNT(*) AS CNT, TO_CHAR({hs}) AS HSUM FROM {self._from(scn)} WHERE ({self.where})"

    def page_sql(self, scn=None, cursor=None) -> str:
        cols = [f"{self.text_expr(c)} AS C{i}" for i, c in enumerate(self.values, 1)]
        if not self.weak:
            cols.append(f"RAWTOHEX({self.hash_expr()}) AS RH")
        if self.iot:
            k = f"t.{self.keys[0]}"
            order = f"NLSSORT({k}, 'NLS_SORT=BINARY')"
            cols.append(f"{k} AS RID")
            cond = ""
            if cursor is not None:
                lit = str(cursor).replace("'", "''")
                cond = f" AND {order} > NLSSORT('{lit}', 'NLS_SORT=BINARY')"
        else:
            order = "t.ROWID"
            cols.append("ROWIDTOCHAR(t.ROWID) AS RID")
            cond = ""
            if cursor is not None:
                if not _ROWID.fullmatch(str(cursor)):
                    raise SnapshotError(f"ROWID 형식이 아닙니다: {cursor!r}")
                cond = f" AND t.ROWID > CHARTOROWID('{cursor}')"
        cols.append(f"ROW_NUMBER() OVER (ORDER BY {order}) AS RN")
        inner = f"SELECT {', '.join(cols)} FROM {self._from(scn)} WHERE ({self.where}){cond}"
        return f"SELECT * FROM ({inner}) WHERE RN <= {self.page_size}"

    # 받은 행
    def cells(self, row: dict) -> list:
        up = {str(k).upper(): v for k, v in row.items()}
        out = []
        for i in range(1, len(self.values) + 1):
            if f"C{i}" not in up:
                raise SnapshotError(f"행에 C{i} 칸이 없습니다")
            v = up[f"C{i}"]
            out.append(None if v is None else _text(v))
        return out

    def key_bytes(self, cells, rid) -> bytes:
        idx = [i for i, c in enumerate(self.values) if c["name"] in self.keys]
        ks = [cells[i] for i in idx]
        if not self.unique_key:
            ks.append(rid)
        return serialize(ks, self.codec or "utf-8")


def _text(v) -> str:
    if isinstance(v, bool):
        raise SnapshotError("참거짓 값은 TO_CHAR로 받은 문자열이어야 합니다")
    if isinstance(v, float):
        raise SnapshotError("숫자 칸이 실수로 왔습니다: 조회문의 TO_CHAR 결과(문자열)를 그대로 넘깁니다")
    return str(v)


# ---------------------------------------------------------------- 단계 기계

STEPS = ("nls", "scn", "start", "page", "end", "page2", "done")   # page2: 약한 검사의 두 번째 받기


class Session:
    """한 테이블의 스냅샷 받기. state는 JSON으로 저장할 수 있다(작업 폴더). next()가 다음 조회문을, put()이 그 결과를 받는다."""

    def __init__(self, spec: dict, settings: dict | None = None, state: dict | None = None):
        self.settings = {**DEFAULTS, **(settings or {})}
        self.state = state or {"spec": spec, "step": "nls", "nls": None, "attempt": 0, "attempts": [],
                               "scn": None, "scn_failed": None, "status": "open"}
        self.spec = self.state["spec"]
        self._plan = None

    @property
    def plan(self) -> Plan:
        if self._plan is None:
            self._plan = Plan(self.spec, self.state["nls"], self.settings.get("codecs"))
        return self._plan

    def _cur(self) -> dict:
        return self.state["attempts"][-1]

    def next(self) -> dict:
        st = self.state
        if st["status"] != "open":
            return {"step": "done", "status": st["status"]}
        step = st["step"]
        p = self.plan if step != "nls" else Plan(self.spec)
        if step == "nls":
            sql = p.nls_sql()
        elif step == "scn":
            sql = p.scn_sql()
        elif step in ("start", "end"):
            sql = p.totals_sql(st["scn"])
        else:
            sql = p.page_sql(st["scn"], self._cur()["cursor2" if step == "page2" else "cursor"])
        chk = RO.check_sql(sql)
        if not chk["ok"]:
            raise SnapshotError(f"도구가 만든 조회문이 읽기 전용 검사를 통과하지 못했습니다: {chk['why']}")
        return {"step": step, "sql": sql, "attempt": st["attempt"] + (1 if step in ("nls", "scn", "start") else 0)}

    def put(self, rows=None, failed: str | None = None) -> dict:
        st = self.state
        step = st["step"]
        rows = list(rows or [])
        if step == "nls":
            if failed:
                raise SnapshotError(f"문자 집합 조회가 실패했습니다: {failed}")
            st["nls"] = {str(r.get("PARAMETER") or r.get("parameter")).upper(): r.get("VALUE", r.get("value")) for r in rows}
            if "NLS_CHARACTERSET" not in st["nls"]:
                raise SnapshotError("NLS_CHARACTERSET이 결과에 없습니다")
            self._plan = None
            st["step"] = "scn"
        elif step == "scn":
            if failed or not rows:
                st["scn"], st["scn_failed"] = None, failed or "결과 없음"
            else:
                st["scn"] = str(_first(rows[0], "SCN"))
            self._new_attempt()
        elif step == "start":
            self._cur()["start"] = _totals(rows)
            st["step"] = "page"
        elif step in ("page", "page2"):
            if self._take_page(rows, second=(step == "page2")):
                if step == "page2":
                    return self._finish()
                st["step"] = "end"
        elif step == "end":
            self._cur()["end"] = _totals(rows)
            if self.plan.weak:
                st["step"] = "page2"
            else:
                return self._finish()
        return self.next()

    def _new_attempt(self):
        st = self.state
        st["attempt"] += 1
        st["attempts"].append({"start": None, "end": None, "pages": [], "cursor": None, "cursors": [], "pages2": [],
                               "cursor2": None, "cursors2": []})
        st["step"] = "start"

    def _take_page(self, rows, second=False) -> bool:
        """쪽 하나를 받는다. 마지막 쪽이면 True."""
        a = self._cur()
        p = self.plan
        pk, ck = ("pages2", "cursor2") if second else ("pages", "cursor")
        if len(rows) > p.page_size:
            raise SnapshotError(f"쪽 크기 {p.page_size}보다 많은 {len(rows)}행이 왔습니다")
        a[pk].append(rows)
        guard = math.ceil(int((a["start"] or {}).get("CNT") or 0) / p.page_size) + 2
        if len(a[pk]) > guard:
            raise SnapshotError("쪽 수가 전체 건수로 계산한 상한을 넘었습니다(무한 반복 방지)")
        if len(rows) < p.page_size:
            return True
        last = max(rows, key=lambda r: int(_first(r, "RN")))
        rid = str(_first(last, "RID"))
        if rid == a[ck]:
            raise SnapshotError("커서가 나아가지 않았습니다")
        a[ck] = rid
        a[ck + "s"].append(rid)
        return False

    def _finish(self) -> dict:
        st = self.state
        a = self._cur()
        res = verify(self.plan, a)
        a["result"] = res
        if res["status"] == "accepted":
            st["status"] = "accepted"
            st["snapshot"] = snapshot(self.plan, a, st)
        elif res["status"] == "changed" and st["attempt"] <= self.settings["retries"]:
            if st["scn"] is not None or st.get("scn_failed") is None:
                st["step"] = "scn"            # 새 시점에서 다시
            else:
                self._new_attempt()
            return self.next()
        elif res["status"] == "changed":
            st["status"] = "failed"
            st["reason"] = "스냅샷 실패(테이블 변경 중)"
        else:
            st["status"] = "rejected"
            st["reason"] = res["reason"]
        return {"step": "done", "status": st["status"], "reason": st.get("reason")}


def _first(row: dict, name: str):
    for k, v in row.items():
        if str(k).upper() == name:
            return v
    raise SnapshotError(f"결과에 {name} 칸이 없습니다")


def _totals(rows) -> dict:
    if len(rows) != 1:
        raise SnapshotError("합계 조회는 한 행이어야 합니다")
    return {str(k).upper(): (None if v is None else str(v)) for k, v in rows[0].items()}


def verify(plan: Plan, attempt: dict) -> dict:
    """한 회차의 받은 쪽과 합계를 검사한다. status: accepted | rejected(사유) | changed(다시 받기)."""
    rows = [r for pg in attempt["pages"] for r in pg]
    seen = set()
    cnt, hsum = 0, 0
    for r in rows:
        cells = plan.cells(r)
        rid = str(_first(r, "RID"))
        if not plan.weak:
            try:
                h = row_hash(cells, plan.groups, plan.codec)
            except UnicodeEncodeError as e:
                return {"status": "rejected", "reason": f"값을 DB 문자 집합으로 인코딩하지 못함({e.reason}): 약한 검사 필요"}
            got = str(_first(r, "RH")).upper()
            if h != got:
                return {"status": "rejected", "reason": "행 해시 불일치(중계 중 값이 바뀜)", "rid": rid}
            hsum += hash_part(h)
        k = plan.key_bytes(cells, rid)
        if k in seen:
            return {"status": "rejected", "reason": "키가 두 번 옴(쪽 겹침 또는 중계 중복)", "rid": rid}
        seen.add(k)
        cnt += 1
    s, e = attempt.get("start") or {}, attempt.get("end") or {}
    if s != e:
        return {"status": "changed", "reason": "시작·끝 합계가 다름"}
    if str(cnt) != str(s.get("CNT")):
        return {"status": "changed", "reason": f"받은 행 {cnt}, 전체 건수 {s.get('CNT')}"}
    if plan.weak:
        return _verify_weak(plan, attempt, s)
    if str(hsum) != str(s.get("HSUM") if s.get("HSUM") is not None else 0):
        return {"status": "changed", "reason": "행 해시 합의 누계가 전체 합과 다름"}
    return {"status": "accepted", "rows": cnt, "hash_sum": str(hsum)}


def _verify_weak(plan, attempt, totals) -> dict:
    a = sorted(json.dumps(plan.cells(r), ensure_ascii=False) for pg in attempt["pages"] for r in pg)
    b = sorted(json.dumps(plan.cells(r), ensure_ascii=False) for pg in attempt.get("pages2") or [] for r in pg)
    if a != b:
        return {"status": "changed", "reason": "약한 검사: 두 번 받은 행이 다름"}
    rows = [json.loads(x) for x in a]
    for i, c in enumerate(plan.values, 1):
        n = sum(1 for r in rows if r[i - 1] is not None)
        if str(n) != str(totals.get(f"N{i}")):
            return {"status": "changed", "reason": f"약한 검사: {c['name']} 건수가 다름"}
        if c["type"].split("(")[0] in NUMBER:
            try:
                sm = sum((Decimal(r[i - 1]) for r in rows if r[i - 1] is not None), Decimal(0))
                want = totals.get(f"S{i}")
                if (want is None and n) or (want is not None and Decimal(want) != sm):
                    return {"status": "changed", "reason": f"약한 검사: {c['name']} 합이 다름"}
            except InvalidOperation:
                return {"status": "rejected", "reason": f"약한 검사: {c['name']} 값이 숫자가 아님"}
    return {"status": "accepted", "rows": len(rows), "weak": True}


def snapshot(plan: Plan, attempt: dict, state: dict) -> dict:
    names = [c["name"] for c in plan.values]
    rows = [dict(zip(names, plan.cells(r))) for pg in attempt["pages"] for r in pg]
    rows.sort(key=lambda r: json.dumps([r.get(k) for k in plan.keys] + [r.get(n) for n in names], ensure_ascii=False))
    flags = []
    if state.get("scn") is None:
        flags.append("시점 미고정")
    if plan.weak:
        flags.append("약한 검사")
    body = {"version": SNAPSHOT_VERSION, "table": plan.table, "where": plan.where, "columns": names, "keys": plan.keys,
            "charset": state.get("nls"), "scn": state.get("scn"), "flags": flags, "weak_reasons": plan.weak_reasons,
            "groups": len(plan.groups), "rows": rows, "count": len(rows),
            "hash_sum": attempt["result"].get("hash_sum"), "attempts": state["attempt"]}
    body["id"] = "snap:" + hashlib.sha256(json.dumps(body, ensure_ascii=False, sort_keys=True).encode("utf-8")).hexdigest()[:16]
    return body


def select(snap: dict, equals: dict) -> list[dict]:
    """스냅샷에서 키 값이 같은 행(문자열 비교). 연도 행이 없으면 빈 목록: 호출한 쪽이 '행 없음'으로 다룬다."""
    want = {k.upper(): None if v is None else str(v) for k, v in equals.items()}
    return [r for r in snap["rows"] if all(r.get(k) == v for k, v in want.items())]


# ---------------------------------------------------------------- 코퍼스(db층) 실행

def run_transcript(data: dict) -> dict:
    """db-case-1: 중계 결과 기록(단계마다 받은 행)을 단계 기계에 차례로 넣는다. 결과는 코퍼스 정답 형식
    (verdict = accepted·rejected·failed·error, subtypes = 사유, warnings = 스냅샷 표시, value = 받기 기록)."""
    replies = list(data["replies"])
    s = Session(data["spec"], data.get("settings"))
    issued = []
    try:
        nxt = s.next()
        while nxt["step"] != "done":
            issued.append((nxt["step"], nxt["sql"]))
            if not replies:
                return {"verdict": "incomplete", "subtypes": [f"{nxt['step']} 단계의 결과가 기록에 없음"], "warnings": []}
            rep = replies.pop(0)
            nxt = s.put(rep.get("rows"), rep.get("failed"))
    except SnapshotError as e:
        return {"verdict": "error", "subtypes": [str(e)], "warnings": []}
    if replies:
        return {"verdict": "error", "subtypes": [f"쓰지 않은 결과 {len(replies)}개"], "warnings": []}
    st = s.state
    out = {"verdict": st["status"], "subtypes": [st["reason"]] if st.get("reason") else [], "warnings": []}
    if st["status"] != "accepted":
        out["value"] = {"attempts": st["attempt"]}
        return out
    snap, a = st["snapshot"], st["attempts"][-1]
    firsts = [sql for (step, sql), prev in zip(issued, [("", "")] + issued) if step == "page" and prev[0] != "page"]
    out["warnings"] = snap["flags"]
    out["value"] = {"rows": snap["count"], "pages": len(a["pages"]), "attempts": st["attempt"], "groups": snap["groups"],
                    "cursors": a["cursors"], "first_page_cond": any("CHARTOROWID" in q for q in firsts),
                    "distinct_hashes": None if s.plan.weak else
                    len({str(_first(r, "RH")).upper() for pg in a["pages"] for r in pg})}
    if data.get("lookups"):
        out["value"]["lookups"] = [{"equals": q, "rows": len(select(snap, q))} for q in data["lookups"]]
    return out


__all__ = ["SNAPSHOT_VERSION", "CHARSETS", "Plan", "Session", "SnapshotError", "serialize", "row_hash", "verify",
           "snapshot", "select", "run_transcript"]
