"""db층 사례(설계도 §18 M2, 층 `db`)의 입력과 정답을 만드는 원본.

입력 `db-case-1`은 도구가 낸 조회문에 오라클 MCP가 돌려줄 결과를 차례로 적은 기록이다. 그 결과는 이 파일의 작은 오라클
흉내(`FakeOracle`)가 만든다. 흉내는 `rulekit.dbsnap`을 쓰지 않고 직렬화·해시·쪽 나누기를 따로 계산한다(차등 시험).
중계 오류(값 뒤바뀜, 중복·누락, 쪽 사이 변경)는 흉내가 낸 결과를 고쳐 넣는다. `gitlab-relay-1`은 GitLab 트리·파일 중계다.

이름·값은 모두 합성이다. 고친 뒤에는 `python3 -m tests.corpus.db_cases`로 사례 JSON을 다시 쓴다.
"""
from __future__ import annotations

import hashlib
import json
import random
from pathlib import Path

HERE = Path(__file__).resolve().parent
CASES = HERE / "cases"
B64 = "ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789+/"
NLS_949 = [{"PARAMETER": "NLS_CHARACTERSET", "VALUE": "KO16MSWIN949"},
           {"PARAMETER": "NLS_NCHAR_CHARACTERSET", "VALUE": "AL16UTF16"}]
NLS_UTF8 = [{"PARAMETER": "NLS_CHARACTERSET", "VALUE": "AL32UTF8"},
            {"PARAMETER": "NLS_NCHAR_CHARACTERSET", "VALUE": "AL16UTF16"}]
CODEC = {"KO16MSWIN949": "cp949", "AL32UTF8": "utf-8"}


def _b64(n, width):
    s = ""
    for _ in range(width):
        s = B64[n % 64] + s
        n //= 64
    return s


def rowid(i):
    """확장 ROWID 모양(객체 6·파일 3·블록 6·행 3). i가 클수록 DB 안 순서가 뒤다."""
    return "AAAR3s" + "AAE" + _b64(100 + i // 50, 6) + _b64(i % 50, 3)


class FakeOracle:
    """columns: [(이름, 형식, 길이)], rows: [{열: 파이썬 값}]. 숫자는 정수만(TO_CHAR 'TM9'의 소수 표기는 흉내 내지 않음)."""

    def __init__(self, columns, rows, charset="KO16MSWIN949", groups=None):
        self.columns = columns
        self.rows = [dict(r) for r in rows]
        self.rids = [rowid(i) for i in range(len(rows))]
        self.codec = CODEC[charset]
        self.nls = NLS_949 if charset == "KO16MSWIN949" else NLS_UTF8
        self.groups = groups or [list(range(len(columns)))]

    def text(self, i, v):
        if v is None:
            return None
        return str(v) if self.columns[i][1] == "NUMBER" else v

    def lengthb_concat(self, cells):
        b = b""
        for v in cells:
            if v is None:
                b += b"-1:"
            else:
                raw = v.encode(self.codec)
                b += (f"{len(raw)}:").encode() + raw
        return b

    def standard_hash(self, row):
        cells = [self.text(i, row[c[0]]) for i, c in enumerate(self.columns)]
        if len(self.groups) == 1:
            return hashlib.sha256(self.lengthb_concat(cells)).hexdigest().upper()
        hx = "".join(hashlib.sha256(self.lengthb_concat([cells[i] for i in g])).hexdigest().upper() for g in self.groups)
        return hashlib.sha256(hx.encode()).hexdigest().upper()

    def totals(self):
        hs = sum(int(self.standard_hash(r)[:12], 16) for r in self.rows)
        return [{"CNT": len(self.rows), "HSUM": str(hs) if self.rows else None}]

    def page_rows(self, idx):
        out = []
        for rn, i in enumerate(idx, 1):
            r = self.rows[i]
            d = {f"C{k + 1}": self.text(k, r[c[0]]) for k, c in enumerate(self.columns)}
            d |= {"RH": self.standard_hash(r), "RID": self.rids[i], "RN": rn}
            out.append(d)
        random.Random(len(idx)).shuffle(out)          # 중계가 쪽 안 순서를 바꾼다
        return out

    def pages(self, size):
        idx = list(range(len(self.rows)))
        out = [idx[k:k + size] for k in range(0, len(idx), size)] or [[]]
        if len(out[-1]) == size:
            out.append([])
        return out

    def attempt(self, size, mutate_after_page=None):
        """시작 합계, 쪽들, 끝 합계. mutate_after_page=(쪽 번호, 함수): 그 쪽을 보낸 뒤 테이블을 바꾼다."""
        reps = [{"rows": self.totals()}]
        cursors = []
        for n, idx in enumerate(self.pages(size)):
            reps.append({"rows": self.page_rows(idx)})
            if len(idx) == size:
                cursors.append(self.rids[idx[-1]])
            if mutate_after_page and mutate_after_page[0] == n:
                mutate_after_page[1](self)
        reps.append({"rows": self.totals()})
        return reps, cursors

    def spec(self, keys, size=500, unique=True, extra=None):
        cols = [{"name": n, "type": t, "data_length": ln} for n, t, ln in self.columns]
        return {"table": "RK_TEST.CRIT_AMT", "columns": cols, "keys": keys, "unique_key": unique,
                "where": "", "page_size": size} | (extra or {})


SCN = [{"SCN": "48151623"}]
NO_SCN = {"failed": "ORA-01031: insufficient privileges"}
COLS = [("BIZ_CD", "VARCHAR2", 10), ("YEAR_CD", "VARCHAR2", 4), ("HHLD_CNT", "NUMBER", 22), ("AMT", "NUMBER", 22)]


def _rows(n, years=("2025",)):
    out = []
    for y in years:
        for i in range(n):
            out.append({"BIZ_CD": f"B{i // 7:03d}", "YEAR_CD": y, "HHLD_CNT": i % 7 + 1, "AMT": 1000000 + i * 1370})
    return out


def _case(db, keys, *, size=500, unique=True, scn=True, lookups=None, faults=None, mutate=None, attempts=1,
          extra_spec=None):
    """정상 받기의 입력과 그 정답 값. faults(reps)로 중계 결과를 고친다."""
    reps = [{"rows": db.nls}, {"rows": SCN} if scn else NO_SCN]
    att, cursors = db.attempt(size, mutate)
    reps += att
    for _ in range(attempts - 1):
        if scn:
            reps.append({"rows": SCN})
        a2, cursors = db.attempt(size, mutate)
        reps += a2
    if faults:
        faults(reps)
    inp = {"format": "db-case-1", "spec": db.spec(keys, size, unique, extra_spec), "replies": reps}
    if lookups:
        inp["lookups"] = lookups
    pages = len(db.pages(size))
    value = {"rows": len(db.rows), "pages": pages, "attempts": attempts, "groups": len(db.groups),
             "cursors": cursors, "first_page_cond": False, "distinct_hashes": len({db.standard_hash(r) for r in db.rows})}
    if lookups:
        value["lookups"] = [{"equals": q, "rows": sum(1 for r in db.rows if all(str(r[k]) == v for k, v in q.items()))}
                            for q in lookups]
    return inp, value


def accepted(value, scn=True):
    return {"verdict": "accepted", "warnings": [] if scn else ["시점 미고정"], "value": value}


# ---------------------------------------------------------------- 사례

def c3():
    """연도 행 누락: 스냅샷은 통과하고, 지침 연도(2026) 행 조회가 0행이다(행 없음은 대조 단계가 다룬다)."""
    db = FakeOracle(COLS, _rows(14, years=("2024", "2025")))
    inp, v = _case(db, ["BIZ_CD", "YEAR_CD", "HHLD_CNT"], lookups=[{"YEAR_CD": "2026"}, {"YEAR_CD": "2025", "BIZ_CD": "B001"}])
    return inp, accepted(v)


def c34():
    """중계 중 두 행의 금액이 뒤바뀜(행 해시는 그대로): 행 해시 검사로 거부."""
    db = FakeOracle(COLS, _rows(20))

    def swap(reps):
        page = reps[3]["rows"]
        a, b = page[0], page[1]
        a["C4"], b["C4"] = b["C4"], a["C4"]
    inp, _ = _case(db, ["BIZ_CD", "YEAR_CD", "HHLD_CNT"], faults=swap)
    return inp, {"verdict": "rejected", "subtype": "행 해시 불일치(중계 중 값이 바뀜)", "warnings": [],
                 "value": {"attempts": 1}}


def c50():
    """한 행이 두 번 오고 다른 행이 빠짐(건수는 같음): 키 중복으로 거부."""
    db = FakeOracle(COLS, _rows(20))

    def dup(reps):
        page = reps[3]["rows"]
        page[5] = dict(page[2])
    inp, _ = _case(db, ["BIZ_CD", "YEAR_CD", "HHLD_CNT"], faults=dup)
    return inp, {"verdict": "rejected", "subtype": "키가 두 번 옴(쪽 겹침 또는 중계 중복)", "warnings": [],
                 "value": {"attempts": 1}}


def c51():
    """값에 구분자 글자: 'a|b','c'와 'a','b|c'는 길이 접두 직렬화로 해시가 다르다(키 없는 테이블, ROWID 키)."""
    cols = [("NOTE1", "VARCHAR2", 20), ("NOTE2", "VARCHAR2", 20)]
    db = FakeOracle(cols, [{"NOTE1": "a|b", "NOTE2": "c"}, {"NOTE1": "a", "NOTE2": "b|c"}])
    inp, v = _case(db, [], unique=False)
    assert v["distinct_hashes"] == 2
    return inp, accepted(v)


def c62():
    """1,200행을 500행씩 3쪽으로: 통과, 커서 2개(각 쪽에서 RN이 가장 큰 행의 ROWID)."""
    db = FakeOracle(COLS, _rows(400, years=("2024", "2025", "2026")))
    inp, v = _case(db, ["BIZ_CD", "YEAR_CD", "HHLD_CNT"])
    assert v["pages"] == 3 and len(v["cursors"]) == 2
    return inp, accepted(v)


def c63():
    """시점 고정 권한이 없고 쪽 사이에 한 행이 바뀜. 변형 1: 한 번 바뀜 → 다시 받아 통과(2회차, 시점 미고정).
    변형 2: 받을 때마다 바뀜 → 다시 받기 상한(3회) 뒤 스냅샷 실패."""
    def bump(db):
        db.rows[-1]["AMT"] += 10

    db1 = FakeOracle(COLS, _rows(400, years=("2025", "2026")))
    reps = [{"rows": db1.nls}, NO_SCN]
    a1, _ = db1.attempt(500, (0, bump))
    a2, cur = db1.attempt(500)
    reps += a1 + a2
    v1 = {"rows": 800, "pages": 2, "attempts": 2, "groups": 1, "cursors": cur, "first_page_cond": False,
          "distinct_hashes": len({db1.standard_hash(r) for r in db1.rows})}
    db2 = FakeOracle(COLS, _rows(400, years=("2025", "2026")))
    reps2 = [{"rows": db2.nls}, NO_SCN]
    for _ in range(4):
        a, _c = db2.attempt(500, (0, bump))
        reps2 += a
    spec = db1.spec(["BIZ_CD", "YEAR_CD", "HHLD_CNT"])
    return ([{"format": "db-case-1", "spec": spec, "replies": reps},
             {"format": "db-case-1", "spec": spec, "replies": reps2}],
            [[accepted(v1, scn=False)],
             [{"verdict": "failed", "subtype": "스냅샷 실패(테이블 변경 중)", "warnings": [], "value": {"attempts": 4}}]])


def c71():
    """DB 문자 집합 KO16MSWIN949, 한글 값: cp949 바이트로 다시 계산해 통과."""
    cols = COLS + [("BIZ_NM", "VARCHAR2", 100)]
    rows = [r | {"BIZ_NM": f"기초연금 {i}차 지급 기준(가구원 {r['HHLD_CNT']}인)"} for i, r in enumerate(_rows(30))]
    db = FakeOracle(cols, rows)
    inp, v = _case(db, ["BIZ_CD", "YEAR_CD", "HHLD_CNT"])
    return inp, accepted(v)


def c72():
    """직렬화 최대 길이가 4,000바이트를 넘는 테이블: 열을 묶음으로 나눠 묶음 해시를 이어 해시한다(묶음 2개)."""
    cols = [("ID", "NUMBER", 22), ("D1", "VARCHAR2", 1800), ("D2", "VARCHAR2", 1800), ("D3", "VARCHAR2", 1800)]
    rows = [{"ID": i, "D1": "가" * (i % 50), "D2": None if i % 3 == 0 else f"내용{i}", "D3": "x" * i} for i in range(40)]
    db = FakeOracle(cols, rows, groups=[[0, 1, 2], [3]])
    inp, v = _case(db, ["ID"])
    return inp, accepted(v)


def c86():
    """한글 키 1,200행을 쪽으로 받음(KO16MSWIN949): 쪽 순서를 검사하지 않으므로 통과."""
    cols = [("SIDO_NM", "VARCHAR2", 40), ("YEAR_CD", "VARCHAR2", 4), ("AMT", "NUMBER", 22)]
    names = ["서울", "부산", "대구", "인천", "광주", "대전", "울산", "세종", "경기", "강원", "충북", "충남"]
    rows = [{"SIDO_NM": f"{names[i % 12]}{i // 12:03d}동", "YEAR_CD": "2026", "AMT": 500000 + i} for i in range(1200)]
    random.Random(86).shuffle(rows)                     # 키의 글자 순서와 ROWID 순서가 다르다
    db = FakeOracle(cols, rows)
    inp, v = _case(db, ["SIDO_NM", "YEAR_CD"])
    return inp, accepted(v)


def c87():
    """키 열에 NULL(유일 키): NULL은 '-1:'로 직렬화되어 다른 키와 구별된다."""
    rows = _rows(10)
    rows[3]["BIZ_CD"] = None
    rows[4]["BIZ_CD"] = None
    rows[4]["HHLD_CNT"] = 99
    db = FakeOracle(COLS, rows)
    inp, v = _case(db, ["BIZ_CD", "YEAR_CD", "HHLD_CNT"])
    return inp, accepted(v)


def c115():
    """첫 쪽: ROWID 조건 없이 받는다(CHARTOROWID(NULL) 비교는 0행이 된다). 3행 한 쪽으로 통과."""
    db = FakeOracle(COLS, _rows(3))
    inp, v = _case(db, ["BIZ_CD", "YEAR_CD", "HHLD_CNT"])
    return inp, accepted(v)


# ---------------------------------------------------------------- GitLab 중계(사례 52)

def _blob(data: bytes) -> str:
    return hashlib.sha1(b"blob %d\x00" % len(data) + data).hexdigest()


def _tree(entries) -> str:
    """entries: [(mode, name, sha)]. git 정렬(디렉터리 이름 뒤에 '/'를 붙여 비교)."""
    key = lambda e: e[1] + ("/" if e[0] == "40000" else "")      # noqa: E731
    body = b"".join(m.encode() + b" " + n.encode() + b"\x00" + bytes.fromhex(s) for m, n, s in sorted(entries, key=key))
    return hashlib.sha1(b"tree %d\x00" % len(body) + body).hexdigest()


def _gitlab(swap: bool):
    files = {"src/A.java": b"class A { int amt = 1000000; }\n", "src/B.java": b"class B { int amt = 2000000; }\n",
             "README.md": "안내\n".encode("utf-8")}
    sub = [("100644", "A.java", _blob(files["src/A.java"])), ("100644", "B.java", _blob(files["src/B.java"]))]
    src_sha = _tree(sub)
    root_entries = [("40000", "src", src_sha), ("100644", "README.md", _blob(files["README.md"]))]
    root = _tree(root_entries)
    listing = [{"path": "src", "name": "src", "type": "tree", "mode": "040000", "id": src_sha},
               {"path": "README.md", "name": "README.md", "type": "blob", "mode": "100644", "id": _blob(files["README.md"])},
               {"path": "src/A.java", "name": "A.java", "type": "blob", "mode": "100644", "id": sub[0][2]},
               {"path": "src/B.java", "name": "B.java", "type": "blob", "mode": "100644", "id": sub[1][2]}]
    if swap:
        listing[2]["id"], listing[3]["id"] = listing[3]["id"], listing[2]["id"]
    inp = {"format": "gitlab-relay-1", "root_tree_sha": root, "root_tree_sha_check": root, "tree": listing,
           "files": [{"path": p, "content": d.decode("utf-8")} for p, d in sorted(files.items())]}
    if swap:
        exp = {"verdict": "rejected", "warnings": [], "value": {"accepted": ["README.md"], "refused": ["src/A.java", "src/B.java"],
                                                                "dirs_rejected": ["src"]}}
    else:
        exp = {"verdict": "accepted", "warnings": [], "value": {"accepted": sorted(files), "refused": [], "dirs_rejected": []}}
    return inp, exp


def c52():
    """GitLab 중계에서 두 파일의 경로·SHA가 뒤바뀜: 디렉터리 트리 해시가 맞지 않아 그 디렉터리 파일을 받지 않는다.
    변형 2(뒤바뀜 없음)는 모두 받는다."""
    i1, e1 = _gitlab(True)
    i2, e2 = _gitlab(False)
    return [i1, i2], [[e1], [e2]]


CASE_FNS = {3: c3, 34: c34, 50: c50, 51: c51, 52: c52, 62: c62, 63: c63, 71: c71, 72: c72, 86: c86, 87: c87, 115: c115}


def build(n):
    return CASE_FNS[n]()


def write():
    changed = []
    for n in sorted(CASE_FNS):
        p = CASES / f"{n:03d}.json"
        d = json.loads(p.read_text(encoding="utf-8"))
        inp, exp = build(n)
        lay = d["layers"]["db"]
        if lay.get("input") != inp or lay.get("expect") != exp:
            lay["input"], lay["expect"] = inp, exp
            p.write_text(json.dumps(d, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
            changed.append(n)
    return changed


if __name__ == "__main__":
    print("다시 쓴 사례:", write())
