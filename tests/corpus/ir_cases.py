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
