"""IR층 사례(설계도 §13.2, 층 `ir`, 단계 M1)의 입력과 정답을 만드는 원본.

사례 JSON의 `layers.ir.input`·`expect`는 이 파일이 만든 값과 같아야 한다(`tests/test_corpus.py`가 대조한다).
고친 뒤에는 `python3 -m tests.corpus.ir_cases`로 사례 JSON을 다시 쓴다.

입력 형식은 `rulekit.engine.pipeline`의 묶음(`ir-case-1`)이고, 정답은 함수마다
`{"function", "verdict", "subtype", "warnings", "counterexample", "value", "excluded", "notes"}`다(`tests/corpus/README.md`).
정답은 §13.2 사례 문장의 판정·하위 유형·경고에서 정했다. 사례 문장이 정하지 않은 다른 함수(예: 앞 단계 함수)의 판정도
그 의미에서 정했고, 엔진 출력을 옮겨 적지 않았다.
"""
from __future__ import annotations

import json
from pathlib import Path

HERE = Path(__file__).resolve().parent
CASES = HERE / "cases"

PRG = "T:PRG"

# ---------------------------------------------------------------- 용어
TERMS = {
    "T:AGE": {"id": "T:AGE", "domain": "int"},
    "T:INC": {"id": "T:INC", "domain": "money", "null": {"nullable": True}},
    "T:HINC": {"id": "T:HINC", "domain": "money", "default_subject": "household"},
    "T:HINC0": {"id": "T:HINC0", "domain": "money", "default_subject": "household",
                "null": {"nullable": True, "default": 0}},
    "T:HINCN": {"id": "T:HINCN", "domain": "money", "default_subject": "household", "null": {"nullable": True}},
    "T:EARN": {"id": "T:EARN", "domain": "money", "null": {"nullable": True}},
    "T:FAC": {"id": "T:FAC", "domain": "code", "codes": ["Y", "N"]},
    "T:BAS": {"id": "T:BAS", "domain": "code", "codes": ["Y", "N"]},
    "T:NEAR": {"id": "T:NEAR", "domain": "code", "codes": ["Y", "N"]},
    "T:SGL": {"id": "T:SGL", "domain": "code", "codes": ["Y", "N"]},
    "T:DIS": {"id": "T:DIS", "domain": "code", "codes": ["N", "M", "S"]},
    "T:DISB": {"id": "T:DISB", "domain": "bool"},
    "T:GRD": {"id": "T:GRD", "domain": "int", "null": {"nullable": True}},
    "T:PAY": {"id": "T:PAY", "domain": "code", "codes": ["Y", "N", "H"]},
    "T:STOP": {"id": "T:STOP", "domain": "code", "codes": ["Y", "N"]},
    "T:INV": {"id": "T:INV", "domain": "code", "codes": ["Y", "N"]},
    "T:OTHER": {"id": "T:OTHER", "domain": "code", "codes": ["Y", "N"]},
    "T:AMT": {"id": "T:AMT", "domain": "money"},
    "T:RATE": {"id": "T:RATE", "domain": "ratio"},
    "T:BASE": {"id": "T:BASE", "domain": "money"},
    "T:YEAR": {"id": "T:YEAR", "domain": "int", "category": "procedure"},
    "T:SIZE": {"id": "T:SIZE", "domain": "int", "default_subject": "household"},
    "T:STAT": {"id": "T:STAT", "domain": "code", "codes": ["01", "03", "09", "Y", "N"], "null": {"nullable": True}},
    "T:MARK": {"id": "T:MARK", "domain": "code", "codes": ["Y", "N"], "null": {"nullable": True}},
    "T:BIZ": {"id": "T:BIZ", "domain": "code", "codes": ["K", "P2"]},
    "T:KIND": {"id": "T:KIND", "domain": "code", "codes": ["1", "2"]},
    "T:SEQ": {"id": "T:SEQ", "domain": "int"},
    "T:FLAGCOL": {"id": "T:FLAGCOL", "domain": "code", "codes": ["Y", "N"]},
    "T:NKIDS": {"id": "T:NKIDS", "domain": "int", "count": {"rels": ["rel:child"]}},
    "T:PRCS": {"id": "T:PRCS", "domain": "code", "codes": ["NEW", "CHG"], "category": "procedure"},
    "T:AUTH": {"id": "T:AUTH", "domain": "bool", "category": "permission"},
    "T:TA": {"id": "T:TA", "domain": "code", "codes": ["Y", "N"]},       # 지침 임시 효과 용어(A장)
    "T:TB": {"id": "T:TB", "domain": "code", "codes": ["Y", "N"]},       # 지침 임시 효과 용어(B장)
    "T:STATX": {"id": "T:STATX", "domain": "code", "null": {"nullable": True}},   # 코드 그룹 없는 상태 열
}


# ---------------------------------------------------------------- 조건식
def P(term, op, value=None, s="self"):
    d = {"term": term, "subject": s, "op": op}
    if value is not None:
        d["value"] = value
    return d


def AND(*xs):
    return {"and": list(xs)}


def OR(*xs):
    return {"or": list(xs)}


def NOT(x):
    return {"not": x}


def OPQ(kind, text, source=None, role="self", select=(), site=None, reason=None):
    d = {"opaque": True, "kind": kind, "text": text}
    if source is not None:
        d["origin"] = {"source": source, "row": {"role": role, "select": list(select)}}
    if site is not None:
        d["site"] = site
    if reason is not None:
        d["reason"] = reason
    return d


def CNT(rel=None, op=">=", value=1, where=None):
    d = {"subject": "count" + (":" + rel if rel else ""), "op": op, "value": value}
    if where is not None:
        d["where"] = where
    return d


def EXISTS(rel):
    return {"subject": "exists:" + rel}


AGE65 = P("T:AGE", ">=", 65)
INC100 = P("T:INC", "<=", 100)


# ---------------------------------------------------------------- 규칙
def eff(term="T:PAY", value="Y", type_="decide"):
    return [{"type": type_, "term": term, "value": value}]


PAY = eff()


def ctx(stage="DECIDE", program=PRG, **kw):
    d = {"program": program, "stage": stage}
    d.update(kw)
    return d


def G(rid, role, when=True, then=None, stage="DECIDE", kind="ELIGIBILITY", **kw):
    d = {"id": rid, "side": "guide", "kind": kind, "role": role, "when": when, "then": then or PAY,
         "context": kw.pop("context", None) or ctx(stage)}
    d.update(kw)
    return d


def G2(rid, when, then=None, stage="DECIDE", **kw):
    """GRANT와 REQUIRE 한 쌍(L = U, "~인 경우에 한하여")."""
    return [G(rid, "GRANT", when, then, stage, **kw), G(rid + "_r", "REQUIRE", when, then, stage, **kw)]


def C(rid, when, entry="E1", role="GRANT", then=None, stage="DECIDE", kind="ELIGIBILITY", **kw):
    d = {"id": rid, "side": "code", "kind": kind, "role": role, "when": when, "then": then or PAY,
         "context": kw.pop("context", None) or ctx(stage), "entry": entry}
    d.update(kw)
    return d


def SET(term, value=None, expr=None):
    e = {"type": "assign", "term": term}
    if value is not None:
        e["value"] = value
    if expr is not None:
        e["type"] = "compute"
        e["expr"] = expr
    return [e]


def GS(rid, when, value=None, expr=None, term="T:AMT", stage="PAY", **kw):
    return G(rid, "SET", when, SET(term, value, expr), stage, kind="CALCULATION", **kw)


def CS(rid, when, value=None, expr=None, term="T:AMT", entry="E1", stage="PAY", **kw):
    return C(rid, when, entry, "SET", SET(term, value, expr), stage, kind="CALCULATION", **kw)


def W(pid, column, values, cond=True, stage="DECIDE", **kw):
    d = {"id": pid, "column": column, "values": values, "cond": cond, "context": ctx(stage)}
    d.update(kw)
    return d


def RD(rid, column, op, value=None, term="T:STAT", pred=None, **kw):
    d = {"id": rid, "column": column, "op": op, "term": term,
         "pred": pred or P(term, {"=": "=", "!=": "!=", "in": "in", "not_in": "not_in"}.get(op, op), value)}
    if value is not None:
        d["value"] = value
    d.update(kw)
    return d


def PAIR(gterm, gval, cterm=None, cval=None, paths=()):
    return {"guide": {"term": gterm, "value": gval},
            "code": {"term": cterm or gterm, "value": gval if cval is None and cterm is None else cval,
                     "paths": list(paths)}}


PAYPAIR = PAIR("T:PAY", "Y")


def _terms_used(x, out):
    if isinstance(x, dict):
        for k, v in x.items():
            if k == "term" and isinstance(v, str):
                out.add(v)
            elif k == "depends_on" and isinstance(v, dict) and v.get("term"):
                out.add(v["term"])
            else:
                _terms_used(v, out)
        if "expr" in x:
            _expr_terms(x["expr"], out)
    elif isinstance(x, list):
        for v in x:
            _terms_used(v, out)


def _expr_terms(e, out):
    if isinstance(e, str) and e.startswith("T:"):
        out.add(e)
    elif isinstance(e, dict):
        for a in e.get("args") or []:
            _expr_terms(a, out)


def bundle(rules, *, paths=(), reads=(), pairs=None, align=None, config=None, checks=None, extra_terms=()):
    rules = [r for x in rules for r in (x if isinstance(x, list) else [x])]
    used: set = set(extra_terms)
    _terms_used([rules, list(paths), list(reads), pairs or []], used)
    for r in reads:
        used.add(r.get("term", "T:STAT"))
    missing = sorted(t for t in used if t not in TERMS and t != PRG)
    if missing:
        raise KeyError(f"용어 정의 없음: {missing}")
    d = {"format": "ir-case-1", "terms": [TERMS[t] for t in sorted(used) if t in TERMS], "rules": rules}
    if paths:
        d["paths"] = list(paths)
    if reads:
        d["reads"] = list(reads)
    d["pairs"] = list(pairs) if pairs is not None else [PAYPAIR]
    if align:
        d["align"] = align
    if config:
        d["config"] = config
    if checks:
        d["checks"] = list(checks)
    return d


# ---------------------------------------------------------------- 정답
def E(function, verdict, sub=None, warn=None, cx=None, value=None, excluded=None, notes=None):
    d = {"function": function, "verdict": verdict}
    if sub is not None:
        d["subtype"] = sub
    if warn is not None:
        d["warnings"] = warn
    if cx is not None:
        d["counterexample"] = cx
    if value is not None:
        d["value"] = value
    if excluded is not None:
        d["excluded"] = excluded
    if notes is not None:
        d["notes"] = notes
    return d


def CX(what, entry=None, members=None, **self_values):
    d = {"what": what}
    if entry is not None:
        d["entry"] = entry
    if members is not None:
        d["members"] = members
    if self_values:
        d["self"] = {k.replace("_", ":", 1): v for k, v in self_values.items()}
    return d


F = "T:PAY=Y@DECIDE"          # 기본 지급 함수 이름
FA = "T:AMT@PAY"              # 기본 금액 함수 이름
CLOSED = "폐쇄 세계 전제"
ORDER = "상태 이탈 순서 전제"
MANUAL_W = "수동 상태 변경 경로 있음"
JOINT = "결합 해석"
HOLD = "통합 대기(효과 정렬 미완)"
OPAQUE = "미분류 조건 의존"

CASE_FNS: dict = {}


def case(n):
    def deco(f):
        CASE_FNS[n] = f
        return f
    return deco


# ================================================================ 사례

@case(1)
def c1():
    """지침 65세 이상(이상), 코드 65세 초과 → 좁음, 반례 본인 65세."""
    return (bundle([*G2("g", AGE65), C("c", P("T:AGE", ">", 65))]),
            [E(F, "좁음", warn=[], cx=CX("좁음", T_AGE=65))])


@case(2)
def c2():
    """지침 1인 기준액 820,556, 코드 820,000, 자격에 기댐(depends_on) → 값 불일치."""
    dep = {"depends_on": {"term": "T:PAY", "kind": "ELIGIBILITY"}}
    return (bundle([*G2("g", AGE65, stage="PAY"), GS("a", True, 820556, **dep),
                    C("c", AGE65, stage="PAY"), CS("ca", AGE65, 820000)]),
            [E("T:PAY=Y@PAY", "일치", warn=[]), E(FA, "값 불일치", value={"E1": "값 불일치"})])


@case(3)
def c3():
    """지침은 2025·2026년 기준액, 코드 기준 표에 2026년 행이 없음 → 2026년 영역은 지침만 정함."""
    dep = {"depends_on": {"term": "T:PAY", "kind": "ELIGIBILITY"}}
    y25, y26 = P("T:YEAR", "=", 2025), P("T:YEAR", "=", 2026)
    return (bundle([*G2("g", AGE65, stage="PAY"), GS("a25", y25, 800000, **dep), GS("a26", y26, 820556, **dep),
                    C("c", AGE65, stage="PAY"), CS("ca", AND(AGE65, y25), 800000)]),
            [E("T:PAY=Y@PAY", "일치", warn=[]), E(FA, "지침만 정함", cx=CX("지침만 정함", T_YEAR=2026))])


@case(4)
def c4():
    """산식 순서·반올림: 지침 floor(기준액 × 0.3, 10원), 코드 floor(기준액, 10원) × 0.3 → 표본점에서 다름(값 불일치)."""
    dep = {"depends_on": {"term": "T:PAY", "kind": "ELIGIBILITY"}}
    g = {"op": "floor", "args": [{"op": "*", "args": ["T:BASE", 0.3]}, -1]}
    c = {"op": "*", "args": [{"op": "floor", "args": ["T:BASE", -1]}, 0.3]}
    return (bundle([*G2("g", AGE65, stage="PAY"), GS("a", True, expr=g, **dep),
                    C("c", AGE65, stage="PAY"), CS("ca", AGE65, expr=c)]),
            [E("T:PAY=Y@PAY", "일치"), E(FA, "값 불일치", value={"E1": "값 불일치"})])


@case(5)
def c5():
    """지침 65세 이상 ∧ 소득 ≤ 100, 코드 65세 이상만(소득 조건 누락) → 넓음."""
    return (bundle([*G2("g", AND(AGE65, INC100)), C("c", AGE65)]),
            [E(F, "넓음", warn=[], cx=CX("넓음", entry="E1", T_INC=101))])


@case(6)
def c6():
    """지침 65세 이상, 코드 65세 이상 ∧ 소득 ≤ 100(조건 추가) → 좁음."""
    return (bundle([*G2("g", AGE65), C("c", AND(AGE65, INC100))]),
            [E(F, "좁음", warn=[], cx=CX("좁음", T_INC=101))])


@case(7)
def c7():
    """지침은 65세 이상에게 지급(Y), 코드는 같은 영역에 보류(H) → 효과 다름."""
    return (bundle([*G2("g", AGE65), C("c", AGE65, then=eff("T:PAY", "H"))], pairs=[PAIR("T:PAY", "Y")]),
            [E(F, "효과 다름", notes=["코드 효과: T:PAY=H@DECIDE"])])


@case(8)
def c8():
    """코드 값 의미 다름: 공통코드 정렬 뒤 코드의 장애 코드 'M'(경증)이 지침의 중증만과 다른 값 집합 → 넓음."""
    return (bundle([*G2("g", P("T:DIS", "=", "S")), C("c", P("T:DIS", "in", ["M", "S"]))]),
            [E(F, "넓음", cx=CX("넓음", T_DIS="M"))])


@case(9)
def c9():
    """지침 함수에 짝지어진 코드 효과가 없음 → 미구현 후보."""
    return (bundle([*G2("g", AGE65), C("c", AGE65, then=eff("T:OTHER", "Y"))], pairs=[PAIR("T:OTHER", "Y")]),
            [E(F, "미구현 후보", sub=[]), E("code:T:OTHER=Y@DECIDE", "코드 단독")])


@case(10)
def c10():
    """지침 (기초 ∨ 차상위)에 지급, 코드는 기초만 구현 → 좁음."""
    g = OR(P("T:BAS", "=", "Y"), P("T:NEAR", "=", "Y"))
    return (bundle([*G2("g", g), C("c", P("T:BAS", "=", "Y"))]),
            [E(F, "좁음", cx=CX("좁음", T_BAS="N", T_NEAR="Y"))])


@case(11)
def c11():
    """배치만 다름: 불리언 효과는 배치가 좁으면 진입점 좁음, 넓으면 넓음, 값 효과는 배치 값만 다르면 배치의 값 불일치."""
    narrow = bundle([*G2("g", AGE65), C("on", AGE65, "ONLINE"), C("bt", P("T:AGE", ">=", 70), "BATCH")])
    wide = bundle([*G2("g", AGE65), C("on", AGE65, "ONLINE"), C("bt", P("T:AGE", ">=", 60), "BATCH")])
    dep = {"depends_on": {"term": "T:PAY", "kind": "ELIGIBILITY"}}
    value = bundle([*G2("g", True, stage="PAY"), GS("a", True, 820556, **dep),
                    C("c", True, stage="PAY"), CS("on", True, 820556, entry="ONLINE"),
                    CS("bt", True, 820000, entry="BATCH")])
    return ([narrow, wide, value],
            [[E(F, "진입점 좁음", cx=CX("진입점 좁음", entry="BATCH", T_AGE=65))],
             [E(F, "넓음", cx=CX("넓음", entry="BATCH"))],
             [E("T:PAY=Y@PAY", "일치"),
              E(FA, "값 불일치", value={"ONLINE": "일치", "BATCH": "값 불일치"})]])


@case(12)
def c12():
    """같은 조건이 지침 두 장에 되풀이됨(소득 ≤ 100 ∧ 65세 ↔ 65세 ∧ 소득 ≤ 100) → 지침 쪽 증명 동치 병합."""
    return (bundle([G("g1", "GRANT", AND(AGE65, INC100)), G("g2", "GRANT", AND(INC100, AGE65)),
                    C("c", AND(AGE65, INC100))], checks=["merge"]),
            [E("병합:guide", "합침", notes=["g1,g2"])])


@case(13)
def c13():
    """지침 모순: 같은 대상에 대해 한 장은 지급, 다른 장은 같은 영역을 지급 제외(우선 관계 없음).
    허용과 제외가 겹치는 영역은 EXCLUDE가 이기므로(§10.0.2) 지침 하한이 비고, 코드가 그 영역에 지급하면 넓음이다."""
    return (bundle([G("g", "GRANT", AGE65), G("x", "EXCLUDE", AGE65), C("c", AGE65)]),
            [E(F, "넓음", cx=CX("넓음", entry="E1"))])


@case(14)
def c14():
    """수작업 규칙(target = MANUAL)은 미구현이 아니라 적용 제외."""
    return (bundle([G("m", "GRANT", AGE65, target={"value": "MANUAL", "reason": "담당자 판단"})], pairs=[]),
            [E("rule:m", "적용 제외", sub=["MANUAL"])])


@case(15)
def c15():
    """연계 규칙(타 시스템 몫, target = EXTERNAL)은 적용 제외."""
    return (bundle([G("x", "GRANT", AGE65, target={"value": "EXTERNAL", "reason": "연계 기관 판정"})], pairs=[]),
            [E("rule:x", "적용 제외", sub=["EXTERNAL"])])


@case(19)
def c19():
    """지침 조건이 여러 장에 흩어져 있음(GRANT 65세, 다른 장 REQUIRE 소득 ≤ 100) → 한 함수로 모여 결합 해석 일치."""
    return (bundle([G("g", "GRANT", AGE65), G("r1", "REQUIRE", AGE65), G("r2", "REQUIRE", INC100),
                    C("c", AND(AGE65, INC100))]),
            [E(F, "일치", warn=[JOINT])])


@case(20)
def c20():
    """범위 밖 전제(처리 구분)가 경로마다 다름: 신규 경로는 65세, 변경 경로는 70세 → 전제별로 따로 판정."""
    new = [{"term": "T:PRCS", "op": "=", "value": "NEW", "category": "procedure", "confirmed_by": "profile"}]
    chg = [{"term": "T:PRCS", "op": "=", "value": "CHG", "category": "procedure", "confirmed_by": "profile"}]
    return (bundle([*G2("g", AGE65), C("cn", AGE65, "NEW", premises=new),
                    C("cc", P("T:AGE", ">=", 70), "CHG", premises=chg)]),
            [E(F + "[T:PRCS = CHG]", "좁음"), E(F + "[T:PRCS = NEW]", "일치")])


@case(23)
def c23():
    """고시 값 대체: 기본 기준액 800,000을 고시 820,556이 대체(overrides), 코드 820,556 → 일치."""
    dep = {"depends_on": {"term": "T:PAY", "kind": "ELIGIBILITY"}}
    return (bundle([*G2("g", True, stage="PAY"), GS("a", True, 800000, **dep),
                    GS("n", True, 820556, **dep, overrides=["a"], specificity="special"),
                    C("c", True, stage="PAY"), CS("ca", True, 820556)]),
            [E("T:PAY=Y@PAY", "일치"), E(FA, "일치", value={"E1": "일치"})])


@case(24)
def c24():
    """사업을 정하지 못한 코드 효과(같은 쓰기 대상의 다른 맥락 없음) → 맥락 미상 목록."""
    return (bundle([*G2("g", AGE65), C("c", AGE65),
                    C("u", AGE65, "BATCH", then=eff("T:STOP", "Y"), context={"stage": "DECIDE"})]),
            [E(F, "일치"), E("code:T:STOP=Y@DECIDE", "판단 불가", sub=["맥락 미상"])])


@case(26)
def c26():
    """정렬되지 못한 업무 조건(미분류 원자)이 코드에 더해짐 → 판단 불가(미분류 조건 의존)."""
    flag = OPQ("unknown", "rs.getString(\"GBN\") == \"1\"", source="sql:x.sel#GBN")
    return (bundle([*G2("g", AGE65), C("c", AND(AGE65, flag))]),
            [E(F, "판단 불가", sub=[OPAQUE])])


@case(27)
def c27():
    """적용 대상이 좁은 특칙(중증 장애)이 일반 문턱(소득 ≤ 100)을 150으로 대체, 코드가 같음 → 일치."""
    s = dict(population=P("T:DIS", "=", "S"), overrides=["g"], specificity="special")
    sr = dict(population=P("T:DIS", "=", "S"), overrides=["gr"], specificity="special")
    code = OR(AND(P("T:DIS", "=", "S"), P("T:INC", "<=", 150)), AND(P("T:DIS", "!=", "S"), INC100))
    return (bundle([G("g", "GRANT", INC100), G("gr", "REQUIRE", INC100),
                    G("s", "GRANT", P("T:INC", "<=", 150), **s), G("sr", "REQUIRE", P("T:INC", "<=", 150), **sr),
                    C("c", code)]),
            [E(F, "일치", excluded=[])])


@case(28)
def c28():
    """예외의 예외: 65세 이상 지급, 시설 입소자는 제외, 다만 중증 장애 시설 입소자는 지급 → 코드가 같으면 하한 준수(GRANT만)."""
    code = AND(AGE65, OR(P("T:FAC", "=", "N"), P("T:DIS", "=", "S")))
    return (bundle([G("g", "GRANT", AGE65), G("x", "EXCEPTION", P("T:FAC", "=", "Y"), exception_of=["g"]),
                    G("xx", "EXCEPTION", P("T:DIS", "=", "S"), exception_of=["x"]), C("c", code)]),
            [E(F, "하한 준수")])


@case(29)
def c29():
    """사업 수준 제외(시설 입소자는 사업 전체에서 제외)가 지급 함수에 상속, 코드는 시설 입소자도 지급 → 넓음."""
    lvl = ctx("DECIDE", program_level=True)
    return (bundle([*G2("g", AGE65), G("x", "EXCLUDE", P("T:FAC", "=", "Y"), then=eff("T:OTHER", "Y"), context=lvl),
                    C("c", AGE65)]),
            [E(F, "넓음", cx=CX("넓음", T_FAC="Y")), E("T:OTHER=Y@DECIDE", "미구현 후보")])


@case(30)
def c30():
    """지침 값 구간 충돌(65세 이상 100, 70세 이상 200, 우선 관계 없음) → 충돌 영역은 제외하고 비교."""
    dep = {"depends_on": {"term": "T:PAY", "kind": "ELIGIBILITY"}}
    return (bundle([*G2("g", True, stage="PAY"), GS("a", AGE65, 100, **dep),
                    GS("b", P("T:AGE", ">=", 70), 200, **dep), C("c", True, stage="PAY"), CS("ca", AGE65, 100)]),
            [E("T:PAY=Y@PAY", "일치"), E(FA, "일치", excluded=["지침 값 구간 충돌"])])


@case(31)
def c31():
    """REQUIRE만 있는 지침(소득 ≤ 100이어야 함), 코드 65세 ∧ 소득 ≤ 100 → 상한 준수."""
    return (bundle([G("r", "REQUIRE", INC100), C("c", AND(AGE65, INC100))]),
            [E(F, "상한 준수")])


def _two_stage(code_inv=AGE65, extra_paths=(), extra_rules=(), extra_pairs=(), st="Y", path=None):
    """조사 장(65세 이상 → 조사 적합)과 결정 장(조사 적합자 → 지급), 코드는 조사 단계에서 상태 st를 쓰고 결정 단계는 상태만 봄.
    path: 조사 단계의 상태 쓰기 경로(기본: 조사 조건에서 st를 쓰는 UPDATE)."""
    rules = [*G2("gi", AGE65, then=eff("T:INV", "Y"), stage="INVESTIGATE"),
             *G2("gd", P("T:INV", "=", "Y")),
             C("ci", code_inv, "E0", then=eff("T:STAT", st), stage="INVESTIGATE"),
             C("cd", P("T:STAT", "=", st)), *extra_rules]
    path = path or W("W", "STAT", [st], code_inv, stage="INVESTIGATE")
    return bundle(rules, paths=[path, *extra_paths], reads=[RD("P", "STAT", "=", st)],
                  pairs=[PAYPAIR, PAIR("T:INV", "Y", "T:STAT", st, paths=[path["id"]]), *extra_pairs])


FI = "T:INV=Y@INVESTIGATE"


@case(32)
def c32():
    """다단계 상태 전이: 지침은 조사 장과 결정 장, 코드는 앞 단계 검사·뒤 단계 상태만 → 상태 수준 비교로 일치.
    조사 조건을 70세로 바꾼 변형은 조사 단계만 좁음이고 결정 단계는 상태 수준에서 일치다."""
    return ([_two_stage(), _two_stage(P("T:AGE", ">=", 70))],
            [[E(FI, "일치"), E(F, "일치")],
             [E(FI, "좁음", cx=CX("좁음", T_AGE=65)), E(F, "일치")]])


@case(33)
def c33():
    """상태 쓰기 경로 중 하나가 미해석 → 결정 단계는 단계 간 미해석(판단 불가)."""
    lost = W("W2", "STAT", ["Y"], True, stage="INVESTIGATE", resolved=False)
    return (_two_stage(extra_paths=[lost]),
            [E(FI, "일치"), E(F, "판단 불가", sub=["단계 간 미해석"])])


@case(35)
def c35():
    """필요 조건(소득 ≤ 100)과 함께 적용되는 허용 조건(65세 이상) → 결합 해석(L = 둘 다, U = 필요 조건), 모순 아님.
    둘 다 검사하는 코드는 일치(결합 해석 경고)."""
    return (bundle([G("g", "GRANT", AGE65), G("r", "REQUIRE", INC100), C("c", AND(AGE65, INC100))]),
            [E(F, "일치", warn=[JOINT])])


@case(36)
def c36():
    """"다른 요건과 관계없이" 중증 장애인에게 지급(독립 허용): 그 영역을 허용하는 코드는 일치, 독립 허용 확인 후보 메모."""
    gen = AND(AGE65, INC100)
    sev = P("T:DIS", "=", "S")
    return (bundle([*G2("g", gen), G("s", "GRANT", sev, independent=True), C("c", OR(gen, sev))]),
            [E(F, "일치", notes=["독립 허용 확인 후보"])])


@case(37)
def c37():
    """미정렬 flag가 실제로 입력의 함수(flag면 70세 이상, 아니면 65~69세) → flag를 독립 원자로 보면 판단 불가(좁음 확정이 아님)."""
    flag = OPQ("unknown", "flag == \"Y\"", source="sql:x.sel#FLAG")
    code = OR(AND(flag, P("T:AGE", ">=", 70)), AND(NOT(flag), AGE65, P("T:AGE", "<", 70)))
    return (bundle([*G2("g", AGE65), C("c", code)]),
            [E(F, "판단 불가", sub=[OPAQUE])])


BAS = P("T:BAS", "=", "Y")
NEAR = P("T:NEAR", "=", "Y")


@case(38)
def c38():
    """GRANT만 있는 지침("기초수급자에게 지급"), 코드는 차상위도 지급 → 하한 준수(상한 미정), 일치 아님."""
    return (bundle([G("g", "GRANT", BAS), C("c", OR(BAS, NEAR))]),
            [E(F, "하한 준수")])


@case(39)
def c39():
    """38과 같지만 "다음 각 호의 어느 하나에 해당하는 자" 열거(확인된 closed_group) → 상한이 닫혀 넓음."""
    grp = dict(closed_group="K39")
    return (bundle([G("g1", "GRANT", BAS, **grp), G("g2", "GRANT", P("T:SGL", "=", "Y"), **grp),
                    C("c", OR(BAS, NEAR, P("T:SGL", "=", "Y")))], config={"confirmed_groups": ["K39"]}),
            [E(F, "넓음", cx=CX("넓음", entry="E1", T_BAS="N", T_NEAR="Y", T_SGL="N"))])


def _specials(order: bool):
    """일반 소득 ≤ 100, 특칙 s1(중증 장애) ≤ 150, 특칙 s2(65세 이상) ≤ 200. order면 s2가 s1보다 우선."""
    sev = P("T:DIS", "=", "S")
    s1 = dict(population=sev, specificity="special")
    s2 = dict(population=AGE65, specificity="special")
    o2, o2r = (["g", "s1"], ["gr", "s1r"]) if order else (["g"], ["gr"])
    return [G("g", "GRANT", INC100), G("gr", "REQUIRE", INC100),
            G("s1", "GRANT", P("T:INC", "<=", 150), overrides=["g"], **s1),
            G("s1r", "REQUIRE", P("T:INC", "<=", 150), overrides=["gr"], **s1),
            G("s2", "GRANT", P("T:INC", "<=", 200), overrides=o2, **s2),
            G("s2r", "REQUIRE", P("T:INC", "<=", 200), overrides=o2r, **s2)]


def _special_code(both_limit):
    sev, nsev, old, young = P("T:DIS", "=", "S"), P("T:DIS", "!=", "S"), AGE65, P("T:AGE", "<", 65)
    return OR(AND(nsev, young, INC100), AND(sev, young, P("T:INC", "<=", 150)),
              AND(nsev, old, P("T:INC", "<=", 200)), AND(sev, old, P("T:INC", "<=", both_limit)))


@case(40)
def c40():
    """특칙 두 개(중증 장애 150, 65세 이상 200)가 겹치고 우선 관계 없음 → 겹침 영역은 특칙 충돌로 빼고 비교(일치)."""
    return (bundle([*_specials(False), C("c", _special_code(150))]),
            [E(F, "일치", excluded=["특칙 충돌"])])


@case(41)
def c41():
    """40에 명시 우선 관계(65세 특칙 우선) 추가 → 겹침 영역도 우선 특칙 값(200)으로 판정.
    겹침 영역을 200으로 구현하면 일치, 150으로 구현하면 좁음(반례: 65세 이상 중증 장애, 소득 151~200)."""
    return ([bundle([*_specials(True), C("c", _special_code(200))]),
             bundle([*_specials(True), C("c", _special_code(150))])],
            [[E(F, "일치", excluded=[])],
             [E(F, "좁음", excluded=[], cx=CX("좁음", T_DIS="S"))]])


@case(42)
def c42():
    """"65세 이상 지급. 다만 시설 입소자는 그러하지 아니하다"(예외)와 시설 입소자도 지급하는 코드 → 넓음."""
    return (bundle([*G2("g", AGE65), G("x", "EXCEPTION", P("T:FAC", "=", "Y"), exception_of=["g"]), C("c", AGE65)]),
            [E(F, "넓음", cx=CX("넓음", entry="E1", T_FAC="Y"))])


@case(43)
def c43():
    """1인 가구 기준액 820,556 ↔ 코드 820,000 → 값 불일치(같은 금액 용어끼리 짝, 미구현 + 코드 단독이 아님)."""
    dep = {"depends_on": {"term": "T:PAY", "kind": "ELIGIBILITY"}}
    one = P("T:SIZE", "=", 1, s="household")
    return (bundle([*G2("g", AGE65, stage="PAY"), GS("a", one, 820556, **dep),
                    C("c", AGE65, stage="PAY"), CS("ca", AND(AGE65, one), 820000)]),
            [E("T:PAY=Y@PAY", "일치"), E(FA, "값 불일치", value={"E1": "값 불일치"})])


@case(44)
def c44():
    """무조건 산식 문장(금액 = 기준액 × 0.3)과 자격자만 계산하는 코드 → depends_on으로 정의역을 자격자로 줄여 일치."""
    dep = {"depends_on": {"term": "T:PAY", "kind": "ELIGIBILITY"}}
    x = {"op": "*", "args": ["T:BASE", 0.3]}
    return (bundle([*G2("g", AGE65, stage="PAY"), GS("a", True, expr=x, **dep),
                    C("c", AGE65, stage="PAY"), CS("ca", AGE65, expr=x)]),
            [E("T:PAY=Y@PAY", "일치"), E(FA, "일치", value={"E1": "일치"})])


@case(45)
def c45():
    """대상별로 나뉜 두 화면(시설 아동·재가 아동, 각 화면이 시설 여부를 검사), 시설 여부가 지침 population의 대상 구분 용어
    → 진입점 대상이 나뉘어 각 화면은 자기 대상만 보고, 합하면 지침과 같아 일치."""
    fac, home = P("T:FAC", "=", "Y"), P("T:FAC", "=", "N")
    pop = dict(population=OR(fac, home))
    return (bundle([*G2("g", INC100, **pop), C("cf", AND(fac, INC100), "FAC"), C("ch", AND(home, INC100), "HOME")]),
            [E(F, "일치")])


@case(46)
def c46():
    """상태 열 DEFAULT 'Y' + 상태 열을 생략한 INSERT(65세 이상만 등록)가 유일한 작성자 → 불변식에 DEFAULT 경로가 들어 일치."""
    ins = W("D", "STAT", ["Y"], AGE65, stage="INVESTIGATE", via="default", inserts=True)
    return (_two_stage(path=ins), [E(FI, "일치"), E(F, "일치")])


@case(47)
def c47():
    """두 화면의 같은 글자 opaque 조건, 출처가 다름 → 같은 원자가 아니므로 합치지 않음."""
    a = OPQ("unknown", "gbn == \"1\"", source="sql:a.sel#GBN")
    b = OPQ("unknown", "gbn == \"1\"", source="sql:b.sel#GBN")
    return (bundle([G("g", "GRANT", AGE65), C("c1", AND(AGE65, a), "S1"), C("c2", AND(AGE65, b), "S2")],
                   checks=["merge"]),
            [E("병합:code", "합치지 않음")])


@case(53)
def c53():
    """짝은 있으나 코드가 지급 효과를 한 번도 내지 않고(조건이 늘 거짓), 지침에 GRANT 없음 → 코드 효과 없음."""
    never = AND(AGE65, P("T:AGE", "<", 60))
    return (bundle([G("r", "REQUIRE", INC100), C("c", never)]),
            [E(F, "코드 효과 없음")])


FACY = P("T:FAC", "=", "Y")


@case(54)
def c54():
    """GRANT "기초수급자에게 지급" + EXCLUDE "시설 입소자 제외", 코드 (기초 ∨ 차상위) ∧ ¬시설 → 하한 준수(상한 미정)."""
    return (bundle([G("g", "GRANT", BAS), G("x", "EXCLUDE", FACY), C("c", AND(OR(BAS, NEAR), NOT(FACY)))]),
            [E(F, "하한 준수")])


@case(55)
def c55():
    """54와 같은 지침, 코드가 시설 입소 기초수급자에게도 지급 → 상한이 열려도 EXCLUDE 영역은 상한 밖이라 넓음."""
    return (bundle([G("g", "GRANT", BAS), G("x", "EXCLUDE", FACY), C("c", OR(BAS, NEAR))]),
            [E(F, "넓음", cx=CX("넓음", entry="E1", T_FAC="Y"))])


@case(56)
def c56():
    """지침 1인 820,556, 코드 `if (flag == "Y") amt = 820556`이고 flag 미정렬 → 금액 함수는 판단 불가(좁음·지침만 정함 확정 아님)."""
    dep = {"depends_on": {"term": "T:PAY", "kind": "ELIGIBILITY"}}
    flag = OPQ("unknown", "flag == \"Y\"", source="sql:x.sel#FLAG")
    one = P("T:SIZE", "=", 1, s="household")
    return (bundle([*G2("g", AGE65, stage="PAY"), GS("a", one, 820556, **dep),
                    C("c", AGE65, stage="PAY"), CS("ca", AND(AGE65, one, flag), 820556)]),
            [E("T:PAY=Y@PAY", "일치"), E(FA, "판단 불가", sub=[OPAQUE])])


@case(57)
def c57():
    """특칙 사슬: 일반 소득 ≤ 100, s1 장애인 ≤ 150(일반 대체), s2 중증 장애인 ≤ 200(s1 대체), 코드가 대상별로 같음 → 일치."""
    dis, sev = P("T:DIS", "in", ["M", "S"]), P("T:DIS", "=", "S")
    rules = [G("g", "GRANT", INC100), G("gr", "REQUIRE", INC100),
             G("s1", "GRANT", P("T:INC", "<=", 150), population=dis, overrides=["g"], specificity="special"),
             G("s1r", "REQUIRE", P("T:INC", "<=", 150), population=dis, overrides=["gr"], specificity="special"),
             G("s2", "GRANT", P("T:INC", "<=", 200), population=sev, overrides=["s1"], specificity="special"),
             G("s2r", "REQUIRE", P("T:INC", "<=", 200), population=sev, overrides=["s1r"], specificity="special")]
    code = OR(AND(P("T:DIS", "=", "N"), INC100), AND(P("T:DIS", "=", "M"), P("T:INC", "<=", 150)),
              AND(sev, P("T:INC", "<=", 200)))
    return (bundle([*rules, C("c", code)]), [E(F, "일치", excluded=[])])


@case(58)
def c58():
    """같은 대상을 읍면동 개별 처리(65세 이상)와 시군구 일괄 처리(70세 이상)가 지급 → 진입점 좁음(합으로는 충족)."""
    return (bundle([*G2("g", AGE65), C("e", AGE65, "EMD"), C("s", P("T:AGE", ">=", 70), "SGG")]),
            [E(F, "진입점 좁음", cx=CX("진입점 좁음", entry="SGG", T_AGE=65))])


@case(59)
def c59():
    """온라인 판정 65세 이상, 배치 재판정 70세 이상(재판정이 같은 지급 효과를 다시 냄) → 진입점 좁음."""
    return (bundle([*G2("g", AGE65), C("on", AGE65, "ONLINE"), C("re", P("T:AGE", ">=", 70), "REJUDGE")]),
            [E(F, "진입점 좁음", cx=CX("진입점 좁음", entry="REJUDGE", T_AGE=65))])


def _combo_path(values):
    """담당자가 화면 콤보(공통코드)에서 고른 값을 쓰는 UPDATE … SET STAT = #{statCd}."""
    return W("M", "STAT", values, True, stage="INVESTIGATE", via="choice",
             value_origin={"source": "ui:inv#cmb_stat", "row": {"role": "self", "select": []}})


@case(60)
def c60():
    """상태를 콤보에서 고른 값으로 쓰는 수동 경로가 있고 결정 단계는 상태만 봄 → 수동 '03' 경로가 선택 원자로 불변식에 들어
    수동 결정(수동 결정 경로, 지침 상한 밖 부여 가능). 짝 경로 밖의 쓰기가 있어 같은 깊이로 펼치므로 불변식의 폐쇄 세계
    전제와 수동 경로 경고가 붙는다."""
    return (_two_stage(st="03", extra_paths=[_combo_path(["01", "03", "09"])]),
            [E(FI, "일치"), E(F, "수동 결정", sub=["수동 결정 경로(지침 상한 밖 부여 가능)"], warn=[MANUAL_W, CLOSED])])


@case(61)
def c61():
    """60과 같지만 콤보 값 집합을 구할 수 없음(values = null) → 단계 간 미해석."""
    return (_two_stage(st="03", extra_paths=[_combo_path(None)]),
            [E(FI, "일치"), E(F, "판단 불가", sub=["단계 간 미해석"])])


EARN = P("T:EARN", ">", 0)


@case(64)
def c64():
    """A장 "근로소득이 있으면 지급"(임시 효과 t_A), B장 "소득인정액이 기준 이하여야 지급"(임시 효과 t_B), 둘 다 같은 코드 효과로
    정렬 → 정렬된 효과로 한 함수로 다시 묶여(§10.2 3-0) 결합 해석 일치(좁음 아님)."""
    return (bundle([G("a", "GRANT", EARN, then=eff("T:TA", "Y")), G("b", "REQUIRE", INC100, then=eff("T:TB", "Y")),
                    C("c", AND(EARN, INC100))],
                   pairs=[PAIR("T:TA", "Y", "T:PAY", "Y"), PAIR("T:TB", "Y", "T:PAY", "Y")]),
            [E("T:TA=Y@DECIDE", "일치", warn=[JOINT], notes=["효과 통합(§10.2 3-0): T:TB=Y → T:TA=Y"])])


@case(65)
def c65():
    """64와 같지만 두 장의 임시 효과 용어 글자가 같고 아직 통합 확인 전(B장 효과는 정렬 대기) → 같은 맥락의 확정 판정은
    통합 대기, B장 함수는 효과 미정렬 미구현 후보."""
    return (bundle([G("a", "GRANT", EARN, then=eff("T:TA", "Y")), G("b", "REQUIRE", INC100, then=eff("T:TB", "Y")),
                    C("c", AND(EARN, INC100))],
                   pairs=[PAIR("T:TA", "Y", "T:PAY", "Y")], align={"T:PRG|DECIDE": {"T:TB": "pending"}}),
            [E("T:TA=Y@DECIDE", "판단 불가", sub=[HOLD]), E("T:TB=Y@DECIDE", "미구현 후보", sub=["효과 미정렬"])])


@case(66)
def c66():
    """depends_on 없음, 지침 "기준액 − 소득인정액", 코드 max(0, 기준액 − 소득인정액) → 값 불일치(정의역 미상)(확정 값 불일치 아님)."""
    diff = {"op": "-", "args": ["T:BASE", "T:INC"]}
    return (bundle([GS("a", True, expr=diff), CS("ca", AGE65, expr={"op": "max", "args": [0, diff]})], pairs=[]),
            [E(FA, "값 불일치(정의역 미상)", value={"E1": "값 불일치(정의역 미상)"})])


@case(67)
def c67():
    """DEFAULT가 '01'인 상태 열에 INSERT가 NULL을 명시(ON NULL 아님) → 그 경로는 ⊥을 써 Inv(S = '01')에 들지 않는다.
    '01'의 작성자는 65세 이상 UPDATE뿐이라 결정 단계 일치(NULL 경로를 '01'로 세면 넓음)."""
    null_ins = W("N", "STAT", [None], True, stage="INVESTIGATE", inserts=True)
    return (_two_stage(st="01", extra_paths=[null_ins]), [E(FI, "일치"), E(F, "일치")])


@case(68)
def c68():
    """확인된 closed_group {기초, 차상위} + 다른 장 "한부모도 포함한다"(확인된 extends) → 지침 충돌 아님, 한부모 포함 상한이라
    세 대상에 지급하는 코드는 일치."""
    grp = dict(closed_group="K68")
    sgl = P("T:SGL", "=", "Y")
    return (bundle([G("g1", "GRANT", BAS, **grp), G("g2", "GRANT", NEAR, **grp), G("g3", "GRANT", sgl, extends="K68"),
                    C("c", OR(BAS, NEAR, sgl))],
                   config={"confirmed_groups": ["K68"], "confirmed_extends": ["g3"]}),
            [E(F, "일치")])


@case(69)
def c69():
    """일반 GRANT g(65세 이상)에 예외 e(시설 입소자 제외), 그 예외 영역 일부(시설 입소 중증 장애인)에서 특칙 s(60세 이상)가
    g를 대체 → g의 Den은 g가 선택된 영역에서만이라 거짓 지침 충돌 없이 일치."""
    sev = P("T:DIS", "=", "S")
    sp = dict(population=AND(FACY, sev), specificity="special")
    a60 = P("T:AGE", ">=", 60)
    code = OR(AND(FACY, sev, a60), AND(P("T:FAC", "=", "N"), AGE65))
    return (bundle([*G2("g", AGE65), G("e", "EXCEPTION", FACY, exception_of=["g"]),
                    G("s", "GRANT", a60, overrides=["g"], **sp), G("sr", "REQUIRE", a60, overrides=["g_r"], **sp),
                    C("c", code)]),
            [E(F, "일치")])


@case(70)
def c70():
    """두 진입점이 같은 출처 컬럼의 미정렬 flag로 같은 조건을 검사 → 같은 원자 ID라 병합.
    원자 ID는 정규화한 식과 출처로 정하므로(§6), 두 진입점의 식은 정규화 뒤 같은 글자다(정규화는 코드층 몫)."""
    a = OPQ("unknown", "flag == \"Y\"", source="sql:x.sel#FLAG")
    b = OPQ("unknown", "flag == \"Y\"", source="sql:x.sel#FLAG")
    return (bundle([G("g", "GRANT", AGE65), C("c1", AND(AGE65, a), "S1"), C("c2", AND(b, AGE65), "S2")],
                   checks=["merge"]),
            [E("병합:code", "합침", notes=["c1,c2"])])


@case(74)
def c74():
    """A장 "근로소득이 있는 가구에 지급"(임시 효과 t_A, 코드 효과로 확정), B장 "소득인정액이 기준 이하인 경우 급여를 지원"
    (t_B, 효과 정렬 대기) → 같은 맥락에 정렬 미완 항목이 있어 A장 함수의 확정 판정(거짓 좁음)을 통합 대기로 보류."""
    return (bundle([G("a", "GRANT", EARN, then=eff("T:TA", "Y")), G("b", "GRANT", INC100, then=eff("T:TB", "Y")),
                    C("c", AND(EARN, INC100))],
                   pairs=[PAIR("T:TA", "Y", "T:PAY", "Y")], align={"T:PRG|DECIDE": {"T:TB": "pending"}}),
            [E("T:TA=Y@DECIDE", "판단 불가", sub=[HOLD]), E("T:TB=Y@DECIDE", "미구현 후보", sub=["효과 미정렬"])])


@case(75)
def c75():
    """지침 효과는 모두 정렬됐으나 같은 맥락에 정렬되지 않은 코드 효과 지점(같은 지급 효과를 다른 열에 씀)이 남음 → 통합 대기."""
    return (bundle([*G2("g", AGE65), C("c", AGE65), C("c2", P("T:AGE", ">=", 60), "E2", then=eff("T:FLAGCOL", "Y"))],
                   align={"T:PRG|DECIDE": {"code:T:FLAGCOL": "pending"}}),
            [E(F, "판단 불가", sub=[HOLD]), E("code:T:FLAGCOL=Y@DECIDE", "코드 단독")])


CHILD = P("T:AGE", "<", 18)


def _child_guide():
    """지침: 아동(18세 미만) 지급 + 시설 아동 특칙(대상 구분 용어가 시설 여부)."""
    sp = dict(population=FACY, specificity="special")
    return [*G2("g", CHILD), G("s", "GRANT", CHILD, overrides=["g"], **sp),
            G("sr", "REQUIRE", CHILD, overrides=["g_r"], **sp)]


@case(76)
def c76():
    """시설 화면 A는 시설 ∧ 12세 미만, 통합 화면 B는 대상 술어 없이 18세 미만 전체 → B에 대상 근거가 없어 모든 진입점 대상이
    정의역 전체, A의 진입점 좁음(일치 아님)."""
    return (bundle([*_child_guide(), C("a", AND(FACY, P("T:AGE", "<", 12)), "A"), C("b", CHILD, "B")]),
            [E(F, "진입점 좁음", cx=CX("진입점 좁음", entry="A"))])


@case(77)
def c77():
    """76의 지침, 시설 화면 A는 시설 ∧ 12세 미만, 재가 화면 B는 ¬시설 ∧ 18세 미만(둘 다 경로 조건이 대상 근거) → 합이 좁음
    (반례: 시설 12~17세)."""
    return (bundle([*_child_guide(), C("a", AND(FACY, P("T:AGE", "<", 12)), "A"),
                    C("b", AND(P("T:FAC", "=", "N"), CHILD), "B")]),
            [E(F, "좁음", cx=CX("좁음", T_FAC="Y"))])


ONE = P("T:SIZE", "=", 1, s="household")
DEP = {"depends_on": {"term": "T:PAY", "kind": "ELIGIBILITY"}}


@case(78)
def c78():
    """1인 기준액 지침 820,556, 온라인 계산 820,556, 배치 재계산 820,000 → 온라인 일치·배치 값 불일치(11번의 값 효과판)."""
    return (bundle([*G2("g", AGE65, stage="PAY"), GS("a", ONE, 820556, **DEP), C("c", AGE65, stage="PAY"),
                    CS("on", AND(AGE65, ONE), 820556, entry="ONLINE"), CS("bt", AND(AGE65, ONE), 820000, entry="BATCH")]),
            [E("T:PAY=Y@PAY", "일치"), E(FA, "값 불일치", value={"ONLINE": "일치", "BATCH": "값 불일치"})])


@case(79)
def c79():
    """한 진입점에서 호출 순서가 동적인 두 매퍼 쿼리가 겹치는 행(70세 이상)에 다른 금액을 씀 → 코드 내부 값 충돌."""
    return (bundle([*G2("g", AGE65, stage="PAY"), GS("a", AGE65, 100, **DEP), C("c", AGE65, stage="PAY"),
                    CS("q1", AGE65, 100), CS("q2", P("T:AGE", ">=", 70), 200)]),
            [E("T:PAY=Y@PAY", "일치"), E(FA, "판단 불가", sub=["코드 내부 값 충돌"])])


PICK = OPQ("choice", "지급 선택", source="ui:dec#cmb_pay")


@case(80)
def c80():
    """지침 "65세 이상 지급", 코드는 담당자가 화면에서 "지급"을 골라야만 지급하고 다른 조건 없음 → 수동 결정 의존."""
    return (bundle([*G2("g", AGE65), C("c", PICK)]),
            [E(F, "수동 결정", sub=["수동 결정 의존(하한을 사람 선택에 맡김)"])])


ANY65 = P("T:AGE", ">=", 65, s="any")


@case(81)
def c81():
    """지침 "신청자 본인이 만 65세 이상인 경우에 한하여 지급"(L = U), 코드는 가구원 아무나 65세 이상 → 넓음(반례: 2인 가구)."""
    return (bundle([*G2("g", AGE65), C("c", ANY65)]),
            [E(F, "넓음", cx=CX("넓음", entry="E1", members=2))])


@case(82)
def c82():
    """81의 지침, 코드 본인 ≥ 65 ∧ EXISTS(가구원 ≥ 65) → 본인이 65세 이상이면 존재도 참이라 좁음 반례 가구가 없어 일치."""
    return (bundle([*G2("g", AGE65), C("c", AND(AGE65, ANY65))]), [E(F, "일치")])


@case(83)
def c83():
    """지침 "가구원 중 만 65세 이상인 사람이 있는 가구에 한하여 지급", 코드 EXISTS(가구원 나이 ≥ 65) → 일치."""
    return (bundle([*G2("g", ANY65), C("c", ANY65)]), [E(F, "일치")])


FLAG_SELF = OPQ("unknown", "FLAG = 'Y'", source="sql:x.sel#FLAG", role="self")
FLAG_SPOUSE = OPQ("unknown", "FLAG = 'Y'", source="sql:x.sel#FLAG", role="rel:spouse")


@case(84)
def c84():
    """81의 지침, 코드 `if (A.FLAG = 'Y') 나이 ≥ 65 → 지급; else if (B.FLAG <> 'Y') 나이 ≥ 65 → 지급`(A 본인 행, B 배우자 행)
    → 행 결속이 달라 서로 다른 원자라 조건이 65세 ∧ (a ∨ ¬b)로 남아 판단 불가(같은 원자로 보아 일치 증명이면 실패)."""
    code = OR(AND(FLAG_SELF, AGE65), AND(NOT(FLAG_SELF), NOT(FLAG_SPOUSE), AGE65))
    return (bundle([*G2("g", AGE65), C("c", code)]), [E(F, "판단 불가", sub=[OPAQUE])])


@case(85)
def c85():
    """두 진입점이 같은 테이블 열을 읽되 한쪽은 본인 행, 다른 쪽은 배우자 행 → 다른 원자라 합치지 않음(70과 대비)."""
    return (bundle([G("g", "GRANT", AGE65), C("c1", AND(AGE65, FLAG_SELF), "S1"), C("c2", AND(AGE65, FLAG_SPOUSE), "S2")],
                   checks=["merge"]),
            [E("병합:code", "합치지 않음")])


@case(88)
def c88():
    """45와 같지만 시설 여부가 지침 population에 없고 메뉴 근거도 없음 → 진입점 대상이 정의역 전체라 진입점 좁음."""
    fac, home = FACY, P("T:FAC", "=", "N")
    return (bundle([*G2("g", INC100), C("cf", AND(fac, INC100), "FAC"), C("ch", AND(home, INC100), "HOME")]),
            [E(F, "진입점 좁음")])


@case(89)
def c89():
    """코드 그룹이 없는 상태 열, 한 경로의 쓰기 값 집합을 구하지 못함 → 관측된 상태 값마다 미해석으로 계상, 단계 간 미해석."""
    rules = [*G2("gi", AGE65, then=eff("T:INV", "Y"), stage="INVESTIGATE"), *G2("gd", P("T:INV", "=", "Y")),
             C("ci", AGE65, "E0", then=eff("T:STATX", "Y"), stage="INVESTIGATE"), C("cd", P("T:STATX", "=", "Y"))]
    paths = [W("A", "STATX", ["Y"], AGE65, stage="INVESTIGATE"), W("B", "STATX", None, True, stage="INVESTIGATE")]
    return (bundle(rules, paths=paths, reads=[RD("P", "STATX", "=", "Y", term="T:STATX")],
                   pairs=[PAYPAIR, PAIR("T:INV", "Y", "T:STATX", "Y", paths=["A"])]),
            [E(FI, "일치"), E(F, "판단 불가", sub=["단계 간 미해석"])])


@case(90)
def c90():
    """지침 "소득인정액이 기준 이하인 경우에 한하여 지급"(주체 표지 없음, 용어 기본 주체 가구, 값 없음 불허), 코드 가구 소득인정액
    열 비교 → 일치(⊥ 허용 변형은 111)."""
    h = P("T:HINC", "<=", 100, s="household")
    return (bundle([*G2("g", h), C("c", h)]), [E(F, "일치")])


@case(91)
def c91():
    """같은 사업·결정 단계에서 화면 A가 65세 이상에게 자격을 결정해 상태를 쓰고, 산정 배치 B는 자격 상태인 사람에게 1인 820,000,
    지침 1인 820,556(depends_on = 자격) → 정의역은 자격 전체(코드 전체 합)라 B의 값 불일치(산정만 하는 진입점이 사라지지 않음)."""
    st = P("T:STAT", "=", "Y")
    rules = [*G2("g", AGE65), GS("a", ONE, 820556, stage="DECIDE", **DEP),
             C("ca", AGE65, "A", then=eff("T:STAT", "Y")), CS("cb", AND(st, ONE), 820000, entry="B", stage="DECIDE")]
    return (bundle(rules, paths=[W("W", "STAT", ["Y"], AGE65)], reads=[RD("P", "STAT", "=", "Y")],
                   pairs=[PAIR("T:PAY", "Y", "T:STAT", "Y", paths=["W"])]),
            [E(F, "일치"), E("T:AMT@DECIDE", "값 불일치", value={"B": "값 불일치"})])


@case(92)
def c92():
    """값 효과의 짝이 있으나 코드의 자격(60세 미만)과 값 진입점 guard가 지침 자격(65세 이상)과 전혀 겹치지 않음 → 값 정의역이
    비어 비교 영역 없음(판단 불가의 하위 유형, 일치로 세지 않음). 자격 함수 자체는 겹침."""
    young = P("T:AGE", "<", 60)
    return (bundle([*G2("g", AGE65, stage="PAY"), GS("a", True, 820556, **DEP), C("c", young, stage="PAY"),
                    CS("ca", young, 820556)]),
            [E("T:PAY=Y@PAY", "겹침"), E(FA, "판단 불가", sub=["비교 영역 없음"])])


@case(93)
def c93():
    """조사 A장 "근로소득이 있으면 조사 적합"(코드 짝 없음, "없음"으로 닫힘), B장 "소득인정액이 기준을 넘으면 부적합"(임시 효과,
    정렬 대기), 결정 장 "조사 적합자에게 지급"(정렬 완료), 코드 결정 근로소득 ∧ 소득 ≤ 기준 → 결정 함수가 펼쳐 넣은 조사 맥락에
    정렬 미완 항목이 있어 결정 맥락의 확정 판정(거짓 좁음)도 통합 대기."""
    rules = [*G2("ga", EARN, then=eff("T:INV", "Y"), stage="INVESTIGATE"),
             G("gb", "GRANT", P("T:INC", ">", 100), then=eff("T:TB", "Y"), stage="INVESTIGATE"),
             *G2("gd", P("T:INV", "=", "Y")), C("c", AND(EARN, INC100))]
    return (bundle(rules, align={"T:PRG|INVESTIGATE": {"T:INV": "none", "T:TB": "pending"},
                                 "T:PRG|DECIDE": {"T:PAY": "done"}}),
            [E(F, "판단 불가", sub=[HOLD]), E(FI, "적용 제외", sub=["대응 코드 효과 없음(펼침으로 비교)"]),
             E("T:TB=Y@INVESTIGATE", "미구현 후보", sub=["효과 미정렬"])])


CTX_B = OPQ("context", "사업 = #{bizCd}", source="job:B#bizCd")
GEN = AND(AGE65, INC100)


@case(94)
def c94():
    """여러 사업이 쓰는 지급 결정 열, 화면 A(사업 P 메뉴)는 65세 이상 ∧ 소득 ≤ 기준, 사업 코드를 잡 매개변수로 받는 배치 B는
    소득 검사 없이 같은 열에 지급 → B가 맥락 원자 진입점으로 P 함수의 상한 쪽에만 들어가 판단 불가(맥락 미상 경로 의존)."""
    return (bundle([*G2("g", GEN), C("a", GEN, "A"), C("b", AND(CTX_B, AGE65), "B")]),
            [E(F, "판단 불가", sub=[OPAQUE, "맥락 미상 경로 의존"])])


@case(95)
def c95():
    """94와 같지만 배치 B도 65세 이상 ∧ 소득 ≤ 기준을 검사 → B의 상한이 지침 상한 안이라 일치."""
    return (bundle([*G2("g", GEN), C("a", GEN, "A"), C("b", AND(CTX_B, GEN), "B")]),
            [E(F, "일치")])


@case(96)
def c96():
    """94와 같지만 화면 A는 65~69세, 배치 B(맥락 미상)는 70세 이상 → B는 상한에만 들어가 거짓 좁음이 없고, A의 진입점 좁음.
    합은 맥락 미상 경로 진입점을 넣어야 지침 하한을 채우므로 근거에 적는다(§10.0.7)."""
    a = AND(AGE65, P("T:AGE", "<", 70), INC100)
    b = AND(CTX_B, P("T:AGE", ">=", 70), INC100)
    return (bundle([*G2("g", GEN), C("a", a, "A"), C("b", b, "B")]),
            [E(F, "진입점 좁음", cx=CX("진입점 좁음", entry="A"), notes=["맥락 미상 경로 진입점을 넣어야"])])


@case(97)
def c97():
    """같은 맥락에서 정렬되지 않은 것이 MANUAL 안내 규칙 하나뿐 → 결정 함수에 들어가지 않는 항목이라 보류 없이 일치."""
    m = G("m", "GRANT", P("T:DIS", "=", "S"), then=eff("T:OTHER", "Y"), target={"value": "MANUAL", "reason": "안내"})
    return (bundle([*G2("g", AGE65), m, C("c", AGE65)],
                   align={"T:PRG|DECIDE": {"T:PAY": "done", "T:OTHER": {"status": "pending", "rule": "m"}}}),
            [E(F, "일치"), E("rule:m", "적용 제외", sub=["MANUAL"])])


@case(98)
def c98():
    """같은 맥락에서 정렬되지 않은 코드 효과 지점이 프로필이 확인한 감사 열(최종 수정 일시)뿐 → 자동 "기술"로 닫혀 보류 없이 일치.
    기술 쓰기 열은 코드층이 업무 효과 규칙으로 내지 않으므로 묶음에는 정렬 항목만 있다."""
    return (bundle([*G2("g", AGE65), C("c", AGE65)],
                   align={"T:PRG|DECIDE": {"T:PAY": "done", "code:T:UPDDT": "technical"}}),
            [E(F, "일치")])


@case(99)
def c99():
    """넓음 반례가 본인(30~40세)·배우자(50~60세)·최솟값 가구원(10세 미만)·최댓값 가구원(80세 이상)을 모두 다른 사람으로 요구
    → 가구원 4명 가구를 만들어 넓음 확정(실현 불가로 보아 일치면 실패)."""
    box = AND(P("T:AGE", ">=", 30), P("T:AGE", "<=", 40),
              P("T:AGE", ">=", 50, s="any:rel:spouse"), P("T:AGE", "<=", 60, s="any:rel:spouse"),
              P("T:AGE", "<", 10, s="any"), P("T:AGE", ">=", 80, s="any"))
    return (bundle([*G2("g", AGE65), C("c", OR(AGE65, box))], config={"single_rels": ["rel:spouse"]}),
            [E(F, "넓음", cx=CX("넓음", entry="E1", members=4))])


KID18 = P("T:AGE", "<", 18, s="any:rel:child")


@case(100)
def c100():
    """지침 "18세 미만 자녀가 있는 가구에 한하여 지급", 코드 EXISTS(관계 = 자녀 ∧ 나이 < 18)(관계 부분집합 양화) → 일치."""
    return (bundle([*G2("g", KID18), C("c", KID18)]), [E(F, "일치")])


@case(101)
def c101():
    """100의 지침, 코드는 자녀 관계 행 중 첫 행만 읽어 나이 < 18 검사 → 여러 행 중 한 값 읽기라 opaque(행 미결정), 판단 불가."""
    first = OPQ("unknown", "나이 < 18", source="sql:x.sel#AGE", role="rel:child", select=["ROWNUM = 1"],
                reason="행 미결정")
    return (bundle([*G2("g", KID18), C("c", first)]), [E(F, "판단 불가", sub=[OPAQUE, "행 미결정"])])


@case(102)
def c102():
    """같은 사업·단계에서 화면 W가 65세 이상이면 상태 S = 'Y'를 쓰고, 지급 화면 A는 S = 'Y'를 읽어 지급, 지급 화면 B는
    나이 ≥ 65로 지급, 지침 "65세 이상인 경우에 한하여 지급"(지침 쪽에 대응 효과 없음) → S를 펼쳐 일치."""
    return (bundle([*G2("g", AGE65), C("a", P("T:STAT", "=", "Y"), "A"), C("b", AGE65, "B")],
                   paths=[W("W", "STAT", ["Y"], AGE65)], reads=[RD("R", "STAT", "=", "Y")]),
            [E(F, "일치", warn=[CLOSED])])


@case(103)
def c103():
    """지침 결정 장 "조사 결과 적합자에게 지급"(조사 적합 ↔ STAT = '03' 정렬), 코드 결정 화면은 STAT를 읽지 않고 65세 이상
    ∧ 소득 ≤ 기준을 다시 검사, 지침 조사 장의 조건도 같음 → 지침 쪽을 펼쳐 일치."""
    path = W("W", "STAT", ["03"], GEN, stage="INVESTIGATE")
    rules = [*G2("gi", GEN, then=eff("T:INV", "Y"), stage="INVESTIGATE"), *G2("gd", P("T:INV", "=", "Y")),
             C("ci", GEN, "E0", then=eff("T:STAT", "03"), stage="INVESTIGATE"), C("cd", GEN)]
    return (bundle(rules, paths=[path], pairs=[PAYPAIR, PAIR("T:INV", "Y", "T:STAT", "03", paths=["W"])]),
            [E(FI, "일치"), E(F, "일치")])


def _shared_stat(p2_keys=None, p2_origin=None):
    """공유 상태 테이블(사업 코드, 신청자, STAT): 사업 K 조사는 65세 이상이면 (K, '03'), 사업 P2 조사는 18세 이상이면
    (P2, '03'), K 결정은 사업 = 'K' 행의 STAT = '03'이면 지급, 지침 K "조사 적합자에게 지급"은 STAT와 정렬 안 됨
    (조사 적합 효과는 코드 짝 없음으로 닫힘)."""
    k = W("I_K", "STAT", ["03"], AGE65, stage="INVESTIGATE", keys={"T:BIZ": ["K"]})
    p2 = W("I_P2", "STAT", ["03"], P("T:AGE", ">=", 18), keys=p2_keys or {"T:BIZ": ["P2"]},
           context=ctx("INVESTIGATE", program="T:PRG2"))
    if p2_origin:
        p2["key_origins"] = p2_origin
    rules = [*G2("gi", AGE65, then=eff("T:INV", "Y"), stage="INVESTIGATE"), *G2("gd", P("T:INV", "=", "Y")),
             C("cd", P("T:STAT", "=", "03"))]
    return bundle(rules, paths=[k, p2], reads=[RD("R", "STAT", "=", "03", keys={"T:BIZ": ["K"]})],
                  align={"T:PRG|INVESTIGATE": {"T:INV": "none"}}, config={"business_keys": ["T:BIZ"]})


NOFI = E(FI, "적용 제외", sub=["대응 코드 효과 없음(펼침으로 비교)"])


@case(104)
def c104():
    """공유 상태 테이블에서 K 결정은 `Inv(STAT = '03' | 사업 = 'K')` = 65세 이상 → 일치(P2의 18세 이상이 섞이면 넓음, 실패)."""
    return (_shared_stat(), [NOFI, E(F, "일치", warn=[CLOSED])])


@case(105)
def c105():
    """104와 같지만 P2 쓰기 경로의 사업 코드 값이 잡 매개변수에서 옴 → 그 경로가 맥락 원자로 상한 쪽에만 들어가
    판단 불가(맥락 미상 경로 의존)."""
    return (_shared_stat({"T:BIZ": None}, {"T:BIZ": {"source": "job:P2#bizCd", "row": {"role": "self", "select": []}}}),
            [NOFI, E(F, "판단 불가", sub=[OPAQUE, "맥락 미상 경로 의존"], warn=[CLOSED])])


@case(106)
def c106():
    """배치가 가구원 행마다 그 행의 나이 ≥ 65이면 노인 표시를 쓰고, 결정은 신청자 행의 노인 표시를 읽어 지급, 지침 "신청자
    본인 65세 이상" → 치환 조건이 t(본인) ≥ 65라 일치(max_t ≥ 65로 바뀌면 넓음, 실패)."""
    return (bundle([*G2("g", AGE65), C("c", P("T:MARK", "=", "Y"))],
                   paths=[W("B", "MARK", ["Y"], AGE65, row_subject="member")],
                   reads=[RD("R", "MARK", "=", "Y", term="T:MARK")]),
            [E(F, "일치", warn=[CLOSED])])


@case(107)
def c107():
    """지침 "가구원 3인 이상 가구에 한하여 지급", 코드 가구원 수 ≥ 3 ∧ EXISTS(가구원 나이 ≥ 65) → 채움 가구원으로 65세 미만
    3인 가구를 만들어 좁음 확정."""
    n3 = CNT(None, ">=", 3)
    return (bundle([*G2("g", n3), C("c", AND(n3, ANY65))]), [E(F, "좁음", cx=CX("좁음", members=3))])


SP65 = P("T:AGE", ">=", 65, s="any:rel:spouse")


@case(108)
def c108():
    """지침 "65세 이상 배우자가 없는 가구에 한하여 지급", 코드 A `JOIN 가구원 S ON 배우자 WHERE 나이(S) < 65`(배우자 있어야 함),
    코드 B `NOT EXISTS(배우자 ∧ 나이 ≥ 65)` → A는 배우자 없는 가구를 빠뜨려 좁음, B는 일치, 둘은 합치지 않음."""
    g = G2("g", NOT(SP65))
    a = C("a", P("T:AGE", "<", 65, s="any:rel:spouse"), "A")
    b = C("b", NOT(SP65), "B")
    one = {"single_rels": ["rel:spouse"]}
    return ([bundle([*g, a], config=one), bundle([*g, b], config=one),
             bundle([G("g", "GRANT", NOT(SP65)), a, b], config=one, checks=["merge"])],
            [[E(F, "좁음", cx=CX("좁음", members=1))], [E(F, "일치")], [E("병합:code", "합치지 않음")]])


@case(109)
def c109():
    """지침 "18세 미만 자녀가 2명 이상인 가구", 코드 C1 `COUNT(자녀 ∧ 나이 < 18) >= 2`는 일치, C2 `COUNT(자녀) >= 2`는
    18세 이상 자녀를 넣은 가구로 넓음."""
    kids = CNT("rel:child", ">=", 2, where=P("T:AGE", "<", 18))
    g = G2("g", kids)
    return ([bundle([*g, C("c1", kids)]), bundle([*g, C("c2", CNT("rel:child", ">=", 2))])],
            [[E(F, "일치")], [E(F, "넓음", cx=CX("넓음", entry="E1", members=3))]])


@case(110)
def c110():
    """지침 "자녀가 있는 가구", 코드는 인원 용어 "자녀 수" 열 ≥ 1 → 인원 정의(관계 자녀)로 존재형이 되어 일치."""
    return (bundle([*G2("g", EXISTS("rel:child")), C("c", P("T:NKIDS", ">=", 1, s="household"))]),
            [E(F, "일치")])


@case(111)
def c111():
    """용어 형식 "소득 없음 = 0", 지침 "소득인정액이 기준 이하인 경우에 한하여 지급", 코드 D1 `소득인정액 <= 기준`(값 없음 행
    제외)은 값 없음 가구로 좁음, D2 `NVL(소득인정액, 0) <= 기준`은 일치(지침은 ⊥을 0으로 평가)."""
    h = P("T:HINC0", "<=", 100, s="household")
    g = G2("g", h)
    return ([bundle([*g, C("d1", h)]), bundle([*g, C("d2", OR(h, P("T:HINC0", "is_null", s="household")))])],
            [[E(F, "좁음", cx=CX("좁음"))], [E(F, "일치")]])


@case(112)
def c112():
    """코드 EXISTS(가구원 ∧ 나이 ≥ 65)에 프로필의 구성원 정의(탈퇴 여부 = 'N')가 없음 → 그 가구원 집합은 지침의 가구원이 아니라
    opaque(구성원 정의 다름), 판단 불가. 구성원 조건이 있는 코드와는 합치지 않음."""
    loose = OPQ("unknown", "EXISTS(나이 >= 65)", source="sql:x.sel#AGE", role="member", select=["가구원 조인(탈퇴 조건 없음)"],
                reason="구성원 정의 다름")
    g = G2("g", ANY65)
    return ([bundle([*g, C("a", loose, "A")]),
             bundle([G("g", "GRANT", ANY65), C("a", loose, "A"), C("b", ANY65, "B")], checks=["merge"])],
            [[E(F, "판단 불가", sub=[OPAQUE, "구성원 정의 다름"])], [E("병합:code", "합치지 않음")]])


@case(113)
def c113():
    """두 경로가 같은 신청자의 상태 열을 읽되 한쪽은 사업 K 행, 다른 쪽은 사업 P2 행 → 행 선택 술어가 달라 다른 원자, 합치지 않음."""
    k = OPQ("unknown", "STAT = '03'", source="sql:x.sel#STAT", select=["BIZ = 'K'"])
    p2 = OPQ("unknown", "STAT = '03'", source="sql:x.sel#STAT", select=["BIZ = 'P2'"])
    return (bundle([G("g", "GRANT", AGE65), C("c1", AND(AGE65, k), "S1"), C("c2", AND(AGE65, p2), "S2")],
                   checks=["merge"]),
            [E("병합:code", "합치지 않음")])


@case(114)
def c114():
    """기준 테이블을 연도 조건 없이 selectOne으로 읽어 금액 산정 → 값이 opaque(행 미결정)라 판단 불가(올해 값으로 펼쳐 일치면 실패)."""
    amt = OPQ("unknown", "기준 금액", source="sql:base.selectOne#AMT", select=["가구원수 = #{n}"], reason="행 미결정")
    return (bundle([*G2("g", AGE65, stage="PAY"), GS("a", ONE, 820556, **DEP), C("c", AGE65, stage="PAY"),
                    CS("ca", AND(AGE65, ONE), amt)]),
            [E("T:PAY=Y@PAY", "일치"), E(FA, "판단 불가", sub=[OPAQUE, "행 미결정"])])


@case(116)
def c116():
    """공유 상태 테이블: K 조사 65세 이상 → (K, '03'), P2 조사 18세 이상 → (P2, '03'), 지침 K "조사 적합자에게 지급"은 K의 '03'과
    정렬, 지급 화면 A는 `사업 = 'K' AND STAT = '03'`, 지급 화면 B는 `EXISTS(신청자 행 ∧ STAT = '03')`(사업 조건 없음) → B가 P2
    쓰기 경로를 받아 상태 수준이 안 되고 모두 펼쳐 A는 맞고 B는 넓음(반례: 30세 P2 적합자)."""
    k = W("I_K", "STAT", ["03"], AGE65, stage="INVESTIGATE", keys={"T:BIZ": ["K"]})
    p2 = W("I_P2", "STAT", ["03"], P("T:AGE", ">=", 18), keys={"T:BIZ": ["P2"]},
           context=ctx("INVESTIGATE", program="T:PRG2"))
    st = P("T:STAT", "=", "03")
    rules = [*G2("gi", AGE65, then=eff("T:INV", "Y"), stage="INVESTIGATE"), *G2("gd", P("T:INV", "=", "Y")),
             C("ci", AGE65, "E0", then=eff("T:STAT", "03"), stage="INVESTIGATE"), C("a", st, "A"), C("b", st, "B")]
    reads = [RD("RA", "STAT", "=", "03", keys={"T:BIZ": ["K"]}, rules=["a"]),
             RD("RB", "STAT", "=", "03", mode="exists", members=False, keys={"T:BIZ": None}, rules=["b"])]
    return (bundle(rules, paths=[k, p2], reads=reads, config={"business_keys": ["T:BIZ"]},
                   pairs=[PAYPAIR, PAIR("T:INV", "Y", "T:STAT", "03", paths=["I_K"])]),
            [E(FI, "일치"), E(F, "넓음", warn=[CLOSED], cx=CX("넓음", entry="B"))])


INCX = P("T:INC", ">", 100)
FP = "T:PAY=Y@PAY"


def _stop_case(z, extra_paths=(), guide_exclude=True, extra_rules=()):
    """결정 W(65세 이상이면 STAT = 'Y'), 이탈 경로 z, 지급 P(STAT = 'Y'면 지급), 상태 정렬 없음.
    지침은 지급 장 "65세 이상에게 지급"(guide_exclude면 "소득이 X를 넘으면 제외"도)."""
    rules = [*G2("g", AGE65, stage="PAY"), C("p", P("T:STAT", "=", "Y"), stage="PAY"), *extra_rules]
    if guide_exclude:
        rules.append(G("x", "EXCLUDE", INCX, stage="PAY"))
    return bundle(rules, paths=[W("W", "STAT", ["Y"], AGE65), *([z] if z else []), *extra_paths],
                  reads=[RD("R", "STAT", "=", "Y")])


@case(117)
def c117():
    """중지 배치 Z가 STAT = 'Y'인 행 중 소득 > X이면 '09'(전이 이탈) → P의 조건이 65세 이상 ∧ 소득 ≤ X가 되어 일치
    (경고: 상태 이탈 순서 전제)."""
    z = W("Z", "STAT", ["09"], INCX, stage="SUSPEND", source_state=["Y"])
    return (_stop_case(z), [E(FP, "일치", warn=[ORDER, CLOSED])])


@case(118)
def c118():
    """117과 같지만 Z가 원래 상태를 보지 않고 소득 > X이면 '09'(순서 미정 이탈) → 겹치는 영역이 판단 불가(상태 쓰기 순서 의존)."""
    z = W("Z", "STAT", ["09"], INCX, stage="SUSPEND")
    return (_stop_case(z), [E(FP, "판단 불가", sub=[OPAQUE, "상태 쓰기 순서 의존"], warn=[CLOSED])])


@case(119)
def c119():
    """117의 W·P에 담당자 중지 화면(대상을 골라 '09', 업무 조건 없음)만 있음 → 수동 이탈이라 P는 일치(경고: 수동 상태 변경 경로
    있음), 중지 화면은 자기 효과로 따로 본다(지침에 짝이 없어 코드 단독). 변형: W가 60세 이상에 'Y'면 넓음 확정."""
    stop = PICK
    m = W("M", "STAT", ["09"], stop, stage="SUSPEND")
    cm = C("m", stop, "M", then=eff("T:STAT", "09"), stage="SUSPEND")
    a60 = P("T:AGE", ">=", 60)
    v1 = _stop_case(None, [m], guide_exclude=False, extra_rules=[cm])
    v2 = _stop_case(None, [m], guide_exclude=False, extra_rules=[cm])
    v2["paths"][0] = W("W", "STAT", ["Y"], a60)
    own = E("code:T:STAT=09@SUSPEND", "코드 단독")
    return ([v1, v2],
            [[E(FP, "일치", warn=[MANUAL_W, CLOSED]), own],
             [E(FP, "넓음", warn=[MANUAL_W, CLOSED], cx=CX("넓음", entry="E1")), own]])


@case(120)
def c120():
    """장애 등급(값 없음 허용, 기본값 없음), 지침 "모든 가구원이 장애 1~3급인 가구", 코드 `NOT EXISTS(가구원 ∧ 등급 NOT IN (1,2,3))`
    → 등급 없는 가구원은 `NOT IN`을 참으로 만들지 않아 NOT EXISTS가 참이므로 가구 {본인 등급 없음}에서 코드만 참이라 넓음
    (설계 §10.0.6의 예 {본인 2급, 배우자 등급 없음}도 반례이고, 엔진은 가장 작은 가구를 낸다)."""
    g = P("T:GRD", "in", [1, 2, 3], s="all")
    return (bundle([*G2("g", g), C("c", NOT(P("T:GRD", "not_in", [1, 2, 3], s="any")))]),
            [E(F, "넓음", cx=CX("넓음", entry="E1", members=1, T_GRD=None))])


@case(121)
def c121():
    """근로소득(값 없음 허용, 기본값 없음), 지침 "본인에게 근로소득이 있는 경우에 한하여 지급", 코드 `EXISTS(가구원 ∧ 근로소득 IS
    NOT NULL)` → 가구 {본인 근로소득 없음, 배우자 300만}으로 넓음."""
    return (bundle([*G2("g", P("T:EARN", "not_null")), C("c", P("T:EARN", "not_null", s="any"))]),
            [E(F, "넓음", cx=CX("넓음", entry="E1", members=2))])


@case(122)
def c122():
    """배치가 가구원 행마다 65세 이상이면서 장애이면 표시 'Y', 결정은 `EXISTS(가구원 행 ∧ 표시 = 'Y')`, 지침 "가구원 중 65세 이상인
    사람이 있고 장애인이 있는 가구" → 치환 조건이 한 가구원에 대한 묶음 ∃라 opaque, 판단 불가."""
    mark = P("T:MARK", "=", "Y", s="any")
    g = AND(ANY65, P("T:DISB", "=", True, s="any"))
    return (bundle([*G2("g", g), C("c", mark)],
                   paths=[W("B", "MARK", ["Y"], AND(AGE65, P("T:DISB", "=", True)), row_subject="member")],
                   reads=[RD("R", "MARK", "=", "Y", term="T:MARK", pred=mark, mode="exists")]),
            [E(F, "판단 불가", sub=[OPAQUE], warn=[CLOSED])])


@case(123)
def c123():
    """지침 "65세 이상 가구원이 2인 이상인 가구", 코드 `COUNT(가구원 ∧ 나이 ≥ 65) >= 2` → 인원 차원 cnt_φ로 일치."""
    n = CNT(None, ">=", 2, where=AGE65)
    return (bundle([*G2("g", n), C("c", n)]), [E(F, "일치")])


@case(124)
def c124():
    """104와 같지만 K 조사 경로가 쓰는 행의 급여 종류 키 값이 요청 매개변수이고 결정은 `급여 종류 = '1'` 행을 읽음, 차수는
    `MAX(차수) + 1`로 쓰고 결정은 최종 차수 행을 읽음 → 차수는 현재 행 조건이라 양립 검사에서 빠지고, 급여 종류 때문에 행 원자가
    붙어 판단 불가(행 선택 미상 경로 의존)."""
    k = W("I_K", "STAT", ["03"], AGE65, stage="INVESTIGATE", keys={"T:BIZ": ["K"], "T:KIND": None},
          key_origins={"T:KIND": {"source": "req:kindCd", "row": {"role": "self", "select": []}}},
          current="new_latest", inserts=True)
    p2 = W("I_P2", "STAT", ["03"], P("T:AGE", ">=", 18), keys={"T:BIZ": ["P2"], "T:KIND": ["1"]},
           context=ctx("INVESTIGATE", program="T:PRG2"))
    rules = [*G2("gi", AGE65, then=eff("T:INV", "Y"), stage="INVESTIGATE"), *G2("gd", P("T:INV", "=", "Y")),
             C("cd", P("T:STAT", "=", "03"))]
    rd = RD("R", "STAT", "=", "03", keys={"T:BIZ": ["K"], "T:KIND": ["1"]}, current=P("T:SEQ", "=", 0))
    return (bundle(rules, paths=[k, p2], reads=[rd], align={"T:PRG|INVESTIGATE": {"T:INV": "none"}},
                   config={"business_keys": ["T:BIZ"]}),
            [NOFI, E(F, "판단 불가", sub=[OPAQUE, "행 선택 미상 경로 의존"], warn=[CLOSED])])


def _inv_stop(guide_exclude=True, stop_guide=None, stop_pair=False, align=None):
    """조사 I(65세 이상이면 STAT = '03'), 중지 배치 Z(`WHERE STAT = '03' AND 소득 > X`이면 '09', 전이 이탈), 지급 P(STAT = '03'),
    지침 조사 장 "65세 이상 조사 적합"(STAT '03'과 정렬)과 지급 장 "조사 적합자에게 지급"."""
    i = W("I", "STAT", ["03"], AGE65, stage="INVESTIGATE")
    z = W("Z", "STAT", ["09"], INCX, stage="SUSPEND", source_state=["03"])
    st = P("T:STAT", "=", "03")
    rules = [*G2("gi", AGE65, then=eff("T:INV", "Y"), stage="INVESTIGATE"),
             *G2("gd", P("T:INV", "=", "Y"), stage="PAY"),
             C("ci", AGE65, "E0", then=eff("T:STAT", "03"), stage="INVESTIGATE"),
             C("p", st, stage="PAY")]
    reads = [RD("R", "STAT", "=", "03", rules=["p"])]
    pairs = [PAYPAIR, PAIR("T:INV", "Y", "T:STAT", "03", paths=["I"])]
    if guide_exclude:
        rules.append(G("x", "EXCLUDE", INCX, stage="PAY"))
    if stop_guide is not None:
        rules += G2("gs", stop_guide, then=eff("T:STOP", "Y"), stage="SUSPEND")
    if stop_pair:
        rules.append(C("cz", AND(st, INCX), "Z", then=eff("T:STAT", "09"), stage="SUSPEND"))
        reads.append(RD("RZ", "STAT", "=", "03", rules=["cz"], of_path="Z"))
        pairs.append(PAIR("T:STOP", "Y", "T:STAT", "09", paths=["Z"]))
    return bundle(rules, paths=[i, z], reads=reads, pairs=pairs, align=align)


@case(125)
def c125():
    """지침 지급 장에 "조사 적합자에게 지급"과 "소득 X 초과는 제외" → 전이 이탈이 있어 상태 수준이 안 되고 펼쳐 일치
    (경고: 상태 이탈 순서 전제)."""
    return (_inv_stop(), [E(FI, "일치"), E(FP, "일치", warn=[ORDER, CLOSED])])


@case(126)
def c126():
    """125와 같지만 지침에 소득 제외 문장과 중지 장이 없음 → 펼쳐 좁음(반례: 70세 소득 X+1, 경고: 상태 이탈 순서 전제)."""
    return (_inv_stop(guide_exclude=False),
            [E(FI, "일치"), E(FP, "좁음", warn=[ORDER, CLOSED], cx=CX("좁음", T_INC=101))])


@case(127)
def c127():
    """근로소득은 값 없음 허용·기본값 없음, 지침 "본인 65세 이상 지급, 본인 근로소득 X 초과는 제외", 코드 `나이 >= 65 AND NOT
    (근로소득 > X)` → SQL 3치에서 NOT(⊥ > X)는 참이 아니므로 걸러 내는 자리의 T 집합은 `근로소득 <= X`(⊥ 제외)이고 좁음
    (반례: 근로소득 ⊥). IR 코드 조건은 코드 층(M4)이 SQL을 번역한 T 집합이라 여기서는 그 결과를 직접 쓴다(§10.0.6).
    변형: `NVL(근로소득, 0) <= X`는 일치."""
    ex = P("T:EARN", ">", 100)
    g = [*G2("g", AGE65), G("x", "EXCLUDE", ex)]
    nvl = OR(P("T:EARN", "<=", 100), P("T:EARN", "is_null"))
    return ([bundle([*g, C("c", AND(AGE65, P("T:EARN", "<=", 100)))]), bundle([*g, C("c", AND(AGE65, nvl))])],
            [[E(F, "좁음", cx=CX("좁음", T_EARN=None))], [E(F, "일치")]])


@case(128)
def c128():
    """신청 INSERT는 STAT를 생략(상태 ⊥), 조사는 65세 이상이면 '03', 담당자 중지 화면은 고른 대상에 '09'(수동), 지급은
    `STAT <> '09'`, 지침 "조사 적합자에게 지급" → 읽기 값 집합에 ⊥이 없어 지급은 65세 이상이고 일치(경고: 수동 상태 변경 경로 있음)."""
    paths = [W("INS", "STAT", [None], True, stage="APPLY", inserts=True), W("I", "STAT", ["03"], AGE65, stage="INVESTIGATE"),
             W("M", "STAT", ["09"], PICK, stage="SUSPEND")]
    rules = [*G2("gi", AGE65, then=eff("T:INV", "Y"), stage="INVESTIGATE"), *G2("gd", P("T:INV", "=", "Y")),
             C("ci", AGE65, "E0", then=eff("T:STAT", "03"), stage="INVESTIGATE"), C("p", P("T:STAT", "!=", "09"))]
    return (bundle(rules, paths=paths, reads=[RD("R", "STAT", "!=", "09")],
                   pairs=[PAYPAIR, PAIR("T:INV", "Y", "T:STAT", "03", paths=["I"])]),
            [E(FI, "일치"), E(F, "일치", warn=[MANUAL_W, CLOSED])])


@case(129)
def c129():
    """W는 가구원 행마다 65세 이상이면 표시 'Y', Z는 `WHERE 표시 = 'Y' AND 그 가구원 소득 > X`이면 'N', 결정은 `EXISTS(가구원 ∧
    표시 = 'Y')`, 지침 "65세 이상 가구원이 있고 소득 X 초과 가구원이 없는 가구" → 행마다 χ를 만들면 묶음 opaque라 판단 불가."""
    mark = P("T:MARK", "=", "Y", s="any")
    g = AND(ANY65, NOT(P("T:INC", ">", 100, s="any")))
    paths = [W("W", "MARK", ["Y"], AGE65, row_subject="member"),
             W("Z", "MARK", ["N"], INCX, source_state=["Y"], row_subject="member")]
    return (bundle([*G2("g", g), C("c", mark)], paths=paths,
                   reads=[RD("R", "MARK", "=", "Y", term="T:MARK", pred=mark, mode="exists")]),
            [E(F, "판단 불가", sub=[OPAQUE], warn=[ORDER, CLOSED])])


@case(130)
def c130():
    """조사 W는 55세 이상이면 'Y', 아니면 'N'(지침은 60세 이상), 담당자 M은 고른 대상에 '09'(수동), 지급 P는
    `STAT NOT IN ('N', '09')` → M은 읽기 값 집합 기준 수동 이탈이라 넓음(반례: 57세, 경고: 수동 상태 변경 경로 있음)."""
    paths = [W("W1", "STAT", ["Y"], P("T:AGE", ">=", 55)), W("W2", "STAT", ["N"], P("T:AGE", "<", 55)),
             W("M", "STAT", ["09"], PICK, stage="SUSPEND")]
    return (bundle([*G2("g", P("T:AGE", ">=", 60)), C("p", P("T:STAT", "not_in", ["N", "09"]))], paths=paths,
                   reads=[RD("R", "STAT", "not_in", ["N", "09"])]),
            [E(F, "넓음", warn=[MANUAL_W, CLOSED], cx=CX("넓음", entry="E1"))])


STOP_G = AND(P("T:INV", "=", "Y"), INCX)
FS = "T:STOP=Y@SUSPEND"


@case(131)
def c131():
    """125와 같지만 소득 조건이 지급 장이 아니라 "지급 중지" 장에 있고 그 중지 효과 용어가 정렬 대기 → 지급 함수의 의존 맥락에
    이탈 경로(중지 단계)가 들어가 판단 불가(통합 대기). 중지 함수는 효과 미정렬 미구현 후보."""
    return (_inv_stop(guide_exclude=False, stop_guide=STOP_G, align={"T:PRG|SUSPEND": {"T:STOP": "pending"}}),
            [E(FI, "일치"), E(FP, "판단 불가", sub=[HOLD], warn=[ORDER, CLOSED]), E(FS, "미구현 후보", sub=["효과 미정렬"])])


@case(133)
def c133():
    """131과 같지만 지침 "지급 중지" 효과가 Z의 '09'와 정렬됨 → 지침 쪽도 중지 함수를 빼고 펼쳐 일치(경고: 상태 이탈 순서 전제),
    중지 함수 자체도 일치."""
    return (_inv_stop(guide_exclude=False, stop_guide=STOP_G, stop_pair=True,
                      align={"T:PRG|SUSPEND": {"T:STOP": "done"}}),
            [E(FI, "일치"), E(FP, "일치", warn=[ORDER, CLOSED]), E(FS, "일치")])


@case(132)
def c132():
    """이력 테이블: 조사 I는 70세 이상이면 새 차수 행에 '03', 정정 배치 B는 과거 차수 행에 65세 이상이면 '03', 결정은 최종 차수
    행의 STAT = '03', 지침 65세 이상 → B는 현재 행 조건과 모순이라 빠지고 좁음(반례: 67세). 변형: B의 차수가 요청 매개변수면
    행 원자가 붙어 판단 불가(행 선택 미상 경로 의존)."""
    def v(b):
        i = W("I", "STAT", ["03"], P("T:AGE", ">=", 70), current="new_latest", inserts=True)
        return bundle([*G2("g", AGE65), C("c", P("T:STAT", "=", "03"))], paths=[i, b],
                      reads=[RD("R", "STAT", "=", "03", current=P("T:SEQ", "=", 0))])
    past = W("B", "STAT", ["03"], AGE65, current="filter", current_filter=P("T:SEQ", "<", 0))
    unk = W("B", "STAT", ["03"], AGE65, current="unknown")
    return ([v(past), v(unk)],
            [[E(F, "좁음", warn=[CLOSED], cx=CX("좁음"))],
             [E(F, "판단 불가", sub=[OPAQUE, "행 선택 미상 경로 의존"], warn=[CLOSED])]])


# ---------------------------------------------------------------- 쓰기

def build(n):
    inp, exp = CASE_FNS[n]()
    return inp, exp


def write():
    changed = []
    for n in sorted(CASE_FNS):
        p = CASES / f"{n:03d}.json"
        d = json.loads(p.read_text(encoding="utf-8"))
        inp, exp = build(n)
        lay = d["layers"]["ir"]
        if lay.get("input") != inp or lay.get("expect") != exp:
            lay["input"], lay["expect"] = inp, exp
            p.write_text(json.dumps(d, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
            changed.append(n)
    return changed


if __name__ == "__main__":
    print("다시 쓴 사례:", write())
