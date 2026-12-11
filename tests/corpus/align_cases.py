"""정렬층 사례(설계도 §13.2, 층 `align`, 단계 M5)의 입력과 정답을 만드는 원본.

입력은 `rulekit.engine.align`의 `align-1`: 정렬 전 IR 묶음(지침 임시 용어·코드 미정 식별자를 그대로 쓰고 `pairs`·`align`
없음), 정렬 항목의 출처, 사전(표준용어·공통코드 뜻), 프로필, 사람 확인·Qwen 제안·표본 검사 결과. 이 층은 정렬 층이
짝과 맥락별 정렬 상태를 스스로 만들어, 같은 사례의 IR층(정렬 결과를 손으로 적은 묶음)과 같은 판정에 닿는지 본다.
IR층이 없는 사례(21·48)는 사례 문장에서 정답을 정했다. 사례마다 확인이 빠진 변형을 더해, 확인 없이 확정하지 않는지도
본다(변형별 정답). 고친 뒤에는 `python3 -m tests.corpus.align_cases`로 사례 JSON을 다시 쓴다.
"""
from __future__ import annotations

import json
from pathlib import Path

from tests.corpus import ir_cases as irc
from tests.corpus.ir_cases import AGE65, AND, C, CX, E, EARN, F, FI, G, G2, HOLD, INC100, JOINT, P, ctx, eff

HERE = Path(__file__).resolve().parent
CASES = HERE / "cases"
CASE_FNS: dict = {}

EXTRA_TERMS = {
    "C:DIS_GRD_CD": {"id": "C:DIS_GRD_CD", "domain": "code", "codes": ["N", "M", "S"]},   # 코드 미정 식별자(장애 등급 열)
    "C:GBN_CD": {"id": "C:GBN_CD", "domain": "code", "codes": ["01", "02"]},           # 코드 미정 식별자(결정 구분 열)
    "T:BIRTH": {"id": "T:BIRTH", "domain": "date"},
    "T:APPDT": {"id": "T:APPDT", "domain": "date", "category": "procedure"},
    "T:YRSTART": {"id": "T:YRSTART", "domain": "date", "category": "procedure"},
}

DICT = {
    "terms": [
        {"id": "T:PAY", "name": "지급 여부", "synonyms": ["지급"], "physical": ["PAY_YN"], "words": ["PAY", "YN"],
         "values": {"Y": "지급", "N": "미지급", "H": "보류"}, "def": {k: v for k, v in irc.TERMS["T:PAY"].items() if k != "id"}},
        {"id": "T:DIS", "name": "장애 정도", "physical": ["DIS_GRD_CD"], "words": ["DIS", "GRD", "CD"],
         "values": {"N": "비장애", "M": "경증", "S": "중증"}, "def": {k: v for k, v in irc.TERMS["T:DIS"].items() if k != "id"}},
        {"id": "T:AGE", "name": "나이", "physical": ["AGE"], "def": {"domain": "int"}},
    ],
    "codes": {"DIS_GRD_CD": {"N": "비장애", "M": "경증", "S": "중증"}, "GBN_CD": {"01": "지급", "02": "지급 중지"}},
}


def case(n):
    def deco(f):
        CASE_FNS[n] = f
        return f
    return deco


def B(rules, **kw):
    """정렬 전 묶음: `ir_cases.bundle`과 같되 짝·정렬 상태가 없고, 이 층의 미정 식별자 용어를 더 받는다."""
    rules = [r for x in rules for r in (x if isinstance(x, list) else [x])]
    used: set = set()
    irc._terms_used([rules, list(kw.get("paths", ())), list(kw.get("reads", ()))], used)
    for r in rules:
        for e in r.get("then") or ():
            irc._expr_terms(e.get("expr"), used)
    table = dict(irc.TERMS, **EXTRA_TERMS)
    missing = sorted(t for t in used if t not in table and t != irc.PRG)
    if missing:
        raise KeyError(f"용어 정의 없음: {missing}")
    d = {"format": "ir-case-1", "terms": [table[t] for t in sorted(used) if t in table], "rules": rules, "pairs": []}
    for k in ("paths", "reads"):
        if kw.get(k):
            d[k] = list(kw[k])
    return d


def A(bundle, items=None, points=None, confirm=None, qwen=None, profile=None, dictionary=DICT, evidence=None,
      sample_checks=None, config=None):
    d = {"format": "align-1", "bundle": bundle, "dictionary": dictionary}
    for k, v in (("items", items), ("points", points), ("confirm", confirm), ("qwen", qwen), ("profile", profile),
                 ("evidence", evidence), ("sample_checks", sample_checks), ("config", config)):
        if v:
            d[k] = v
    return d


def GI(text, chunk):
    return {"side": "guide", "text": text, "chunk": chunk}


def CI(column, **kw):
    return dict({"side": "code", "column": column}, **kw)


def DEF(rid, side, term, expr, **kw):
    d = {"id": rid, "side": side, "kind": "DEFINITION", "role": "SET", "when": True,
         "then": [{"type": "compute", "term": term, "expr": expr}], "context": ctx()}
    if side == "code":
        d["entry"] = "E1"
    d.update(kw)
    return d


def AGEF(ref):
    return {"op": "age_full", "args": ["T:BIRTH", ref]}


# ================================================================ 사례

@case(8)
def c8():
    """코드 값 의미 다름: 코드의 장애 등급 열(미정 식별자)은 물리명이 표준용어와 정확히 같고 공통코드 뜻이 용어 값 뜻과
    맞아 자동 확정된다. 지침 "중증"은 뜻 글자로 코드 S가 되고, 코드의 'M'(경증)이 더 들어가 넓음(IR층 8과 같은 판정).
    변형: 공통코드 뜻이 없으면 물리명 근거 하나뿐이라 확정하지 않고, 코드 술어는 opaque(용어 미정)로 남아 판단 불가."""
    rules = [*G2("g", P("T:DIS", "=", "중증")), C("c", P("C:DIS_GRD_CD", "in", ["M", "S"]))]
    items = {"C:DIS_GRD_CD": CI("DIS_GRD_CD")}
    no_codes = dict(DICT, codes={})
    return ([A(B(rules), items=items), A(B(rules), items=items, dictionary=no_codes)],
            [[E(F, "넓음", cx=CX("넓음", T_DIS="M"))],
             [E(F, "판단 불가", sub=["용어 미정"])]])


@case(21)
def c21():
    """파생 개념 정의 차이(나이 기준일): 지침 나이 = 만 나이(생년월일, 신청일), 코드 나이 = 만 나이(생년월일, 연초).
    같은 ID(나이 ≥ 65)로 비교한 결정 함수는 일치지만 "정의 다름(T:AGE)" 경고로 경고 없는 일치에서 빠지고, 정의끼리 비교한
    "정의 다름"이 다른 인자(기준일)를 근거로 따로 나온다(§7.3, §10.2 3-8).
    변형: 코드 정의가 없으면 펼치지 않고 같은 ID로 비교해 "정의 미대조(T:AGE)" 경고, 두 정의가 같으면 정의 일치."""
    base = [*G2("g", AGE65), C("c", AGE65)]
    gdef = DEF("gd", "guide", "T:AGE", AGEF("T:APPDT"))
    return ([A(B(base + [gdef, DEF("cd", "code", "T:AGE", AGEF("T:YRSTART"))])),
             A(B(base + [gdef])),
             A(B(base + [gdef, DEF("cd", "code", "T:AGE", AGEF("T:APPDT"))]))],
            [[E(F, "일치", warn=["정의 다름(T:AGE)"]),
              E("def:T:AGE", "정의 다름", notes=["T:APPDT", "T:YRSTART"])],
             [E(F, "일치", warn=["정의 미대조(T:AGE)"])],
             [E(F, "일치"), E("def:T:AGE", "일치")]])


@case(48)
def c48():
    """효과가 결정 구분 코드 값(GBN_CD = '01')으로만 표현됨: 코드 효과 지점(미정 식별자)은 물리명이 표준용어와 다르지만
    공통코드 뜻('01' = 지급)이 지급 여부 값 뜻과 맞아 후보가 된다. 사람이 그 용어로 확정하면 값 대응은 공통코드 근거에서
    오고(01 → Y) 효과 정렬 뒤 짝이 맞아 일치.
    변형: 확정이 없으면(Qwen이 같은 후보를 골라도 제안일 뿐) 코드 효과 지점이 정렬 미완이고 짝이 없다."""
    rules = [*G2("g", AGE65), C("c", AGE65, then=eff("C:GBN_CD", "01"))]
    items = {"C:GBN_CD": CI("GBN_CD")}
    return ([A(B(rules), items=items, confirm=[{"item": "code:C:GBN_CD", "term": "T:PAY"}]),
             A(B(rules), items=items, qwen={"code:C:GBN_CD": {"pick": "T:PAY", "reason": "공통코드 01 = 지급"}})],
            [[E(F, "일치")],
             [E(F, "미구현 후보"), E("code:C:GBN_CD=01@DECIDE", "코드 단독")]])


def _two_chapters(kind_b="REQUIRE"):
    return [G("a", "GRANT", EARN, then=eff("T:TA", "Y")), G("b", kind_b, INC100, then=eff("T:TB", "Y")),
            C("c", AND(EARN, INC100))]


@case(64)
def c64():
    """A장 임시 효과 t_A("지급"), B장 t_B("급여 지원")를 사람이 둘 다 지급 여부로 확정 → 짝 둘이 같은 코드 효과라
    한 함수로 다시 묶여(§10.2 3-0) 결합 해석 일치(IR층 64와 같은 판정)."""
    items = {"T:TA": GI("지급", "A-1"), "T:TB": GI("급여 지원", "B-1")}
    return (A(B(_two_chapters()), items=items,
              confirm=[{"item": "T:TA", "term": "T:PAY"}, {"item": "T:TB", "term": "T:PAY"}]),
            [E("T:TA=Y@DECIDE", "일치", warn=[JOINT], notes=["효과 통합(§10.2 3-0): T:TB=Y → T:TA=Y"])])


@case(65)
def c65():
    """64와 같지만 두 장의 임시 효과 글자가 같고("지급") B장은 통합 확인 전 → 다른 조각의 같은 글자는 사람이 확인해야
    합치므로 B장 효과는 정렬 미완, 같은 맥락의 확정 판정은 통합 대기(IR층 65와 같은 판정).
    변형: 사람이 B장 효과를 A장 효과와 같다고 확인하면(same_as) 64와 같은 일치."""
    items = {"T:TA": GI("지급", "A-1"), "T:TB": GI("지급", "B-1")}
    one = [{"item": "T:TA", "term": "T:PAY"}]
    return ([A(B(_two_chapters()), items=items, confirm=one),
             A(B(_two_chapters()), items=items, confirm=one + [{"item": "T:TB", "same_as": "T:TA"}])],
            [[E("T:TA=Y@DECIDE", "판단 불가", sub=[HOLD]), E("T:TB=Y@DECIDE", "미구현 후보", sub=["효과 미정렬"])],
             [E("T:TA=Y@DECIDE", "일치", warn=[JOINT], notes=["효과 통합(§10.2 3-0): T:TB=Y → T:TA=Y"])]])


@case(74)
def c74():
    """A장 t_A("지급")는 확정, B장 t_B("급여를 지원")는 Qwen이 지급 여부를 골랐지만 사람 확인 전 → 정렬 미완이라 A장 함수의
    확정 판정(거짓 좁음)을 통합 대기로 보류(IR층 74와 같은 판정)."""
    items = {"T:TA": GI("지급", "A-1"), "T:TB": GI("급여를 지원", "B-1")}
    return (A(B(_two_chapters("GRANT")), items=items, confirm=[{"item": "T:TA", "term": "T:PAY"}],
              qwen={"T:TB": {"pick": "T:PAY", "reason": "급여 지원 = 지급"}}),
            [E("T:TA=Y@DECIDE", "판단 불가", sub=[HOLD]), E("T:TB=Y@DECIDE", "미구현 후보", sub=["효과 미정렬"])])


@case(75)
def c75():
    """지침 효과(표준 용어 지급 여부)는 같은 ID로 정렬됐으나 같은 맥락에 지침 효과와 맞지 않는 코드 효과 지점(다른 열)이
    남음 → 통합 대기(IR층 75와 같은 판정). 변형: 사람이 그 지점을 "없음"으로 닫으면 보류가 풀려 일치."""
    rules = [*G2("g", AGE65), C("c", AGE65), C("c2", P("T:AGE", ">=", 60), "E2", then=eff("T:FLAGCOL", "Y"))]
    return ([A(B(rules)), A(B(rules), confirm=[{"item": "code:T:FLAGCOL", "status": "none"}])],
            [[E(F, "판단 불가", sub=[HOLD]), E("code:T:FLAGCOL=Y@DECIDE", "코드 단독")],
             [E(F, "일치"), E("code:T:FLAGCOL=Y@DECIDE", "코드 단독")]])


@case(93)
def c93():
    """조사 A장 "근로소득이 있으면 조사 적합"(표준 용어, 코드에 짝 없음 → 사람이 "없음"으로 닫음), B장 "부적합"(임시 효과,
    정렬 대기), 결정 장 지급(같은 ID로 정렬) → 펼침으로 의존한 조사 맥락이 미완이라 결정 맥락도 통합 대기(IR층 93과 같은 판정)."""
    rules = [*G2("ga", EARN, then=eff("T:INV", "Y"), stage="INVESTIGATE"),
             G("gb", "GRANT", P("T:INC", ">", 100), then=eff("T:TB", "Y"), stage="INVESTIGATE"),
             *G2("gd", P("T:INV", "=", "Y")), C("c", AND(EARN, INC100))]
    return (A(B(rules), items={"T:TB": GI("부적합", "B-2")}, confirm=[{"item": "T:INV", "status": "none"}]),
            [E(F, "판단 불가", sub=[HOLD]), E(FI, "적용 제외", sub=["대응 코드 효과 없음(펼침으로 비교)"]),
             E("T:TB=Y@INVESTIGATE", "미구현 후보", sub=["효과 미정렬"])])


@case(98)
def c98():
    """같은 맥락의 정렬되지 않은 코드 효과 지점이 프로필이 확인한 감사 열(최종 수정 일시)뿐 → 자동 "기술"로 닫혀 보류 없이
    일치(IR층 98과 같은 판정). 코드층은 기술 쓰기 열을 업무 효과 규칙으로 내지 않고 효과 지점으로만 넘긴다.
    변형: 프로필에 그 열이 없으면 정렬 미완으로 남아 통합 대기."""
    rules = [*G2("g", AGE65), C("c", AGE65)]
    pts = [{"term": "T:UPDDT", "column": "UPD_DT", "context": ctx()}]
    return ([A(B(rules), points=pts, profile={"technical": ["UPD_DT"]}), A(B(rules), points=pts)],
            [[E(F, "일치")], [E(F, "판단 불가", sub=[HOLD])]])


# ---------------------------------------------------------------- 쓰기

def build(n):
    return CASE_FNS[n]()


def write():
    changed = []
    for n in sorted(CASE_FNS):
        p = CASES / f"{n:03d}.json"
        d = json.loads(p.read_text(encoding="utf-8"))
        inp, exp = build(n)
        lay = d["layers"]["align"]
        if lay.get("input") != inp or lay.get("expect") != exp:
            lay["input"], lay["expect"] = inp, exp
            p.write_text(json.dumps(d, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
            changed.append(n)
    return changed


if __name__ == "__main__":
    print("다시 쓴 사례:", write())
