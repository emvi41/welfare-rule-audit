"""지침층 사례(설계도 §8, 층 `guideline`, 단계 M6)의 입력과 정답을 만드는 원본.

입력은 `rulekit.engine.guidepath`의 `guide-1`: 문서 등록부와 쪽 글, 용어 사전, 프로필, 대역 판단 답(선별·채우기
1·2회차·연결), 사람 확인, 그리고 판정까지 보는 사례는 코드 쪽 IR 규칙(같은 사례 IR층의 코드 규칙)이다.
정답은 판정(같은 사례 IR층 정답과 같은 판정)과 `지침 장부` 한 줄(조각 상태·규칙 요약·사람 확인 사유·합침)이다.
지침 글의 소득 기준은 원 단위(100만원)라 IR층의 소득 값 100을 1,000,000으로 바꿔 코드 규칙에도 같게 넣는다.
IR층이 없는 사례(22·25·49·73)는 사례 문장에서 정답을 정했다. 사례마다 검증이 막아야 하는 변형을 더한다.
고친 뒤에는 `python3 -m tests.corpus.guide_cases`로 사례 JSON을 다시 쓴다.
"""
from __future__ import annotations

import copy
import json
from pathlib import Path

from tests.corpus import ir_cases as irc

HERE = Path(__file__).resolve().parent
CASES = HERE / "cases"
CASE_FNS: dict = {}
PRG = "T:PRG"
WON = 10000          # IR층 소득 값 100 → 지침 글 100만원

MEANINGS = {
    "T:PAY": {"Y": "지급", "N": "미지급", "H": "보류"},
    "T:FAC": {"Y": "시설 입소자"},
    "T:DIS": {"S": "중증장애인", "M": "경증장애인"},
    "T:BAS": {"Y": "기초생활수급자"},
    "T:SGL": {"Y": "한부모가족"},
    "T:NEAR": {"Y": "차상위"},
    "T:MED": {"Y": "의료급여 수급자"},
}
EXTRA = {"T:MED": {"id": "T:MED", "domain": "code", "codes": ["Y", "N"]}}


def glossary(*ids):
    table = dict(irc.TERMS, **EXTRA)
    out = []
    for t in sorted(set(ids) | {"T:PAY"}):
        e = dict(table[t])
        if t in MEANINGS:
            e["meanings"] = MEANINGS[t]
        out.append(e)
    return out


def case(n):
    def deco(f):
        CASE_FNS[n] = f
        return f
    return deco


def P(term, op, value, subject="self"):
    return {"term": term, "subject": subject, "op": op, "value": value}


AGE65 = P("T:AGE", ">=", 65)
INC = P("T:INC", "<=", 100 * WON)


def R(role, when, *, term="T:PAY", value="Y", stage="DECIDE", kind="ELIGIBILITY", target=None, **kw):
    d = {"kind": kind, "role": role, "when": when, "then": [{"type": "decide", "term": term, "value": value}],
         "context": {"program": PRG, "stage": stage}, "target": target or {"value": "SYSTEM"}}
    d.update(kw)
    return d


def SET(term, value, stage="PAY", when=True):
    return {"kind": "CALCULATION", "role": "SET", "when": when, "then": [{"type": "assign", "term": term, "value": value}],
            "context": {"program": PRG, "stage": stage}, "target": {"value": "SYSTEM"}}


def doc(did, text, kind="사업안내", priority=1, effective="2026-01-01", unsure=None):
    page = {"page": 1, "text": text}
    if unsure:
        page["unsure_numbers"] = unsure
    return {"id": did, "kind": kind, "priority": priority, "effective": effective, "pages": [page]}


def fill(fragment, rules, rnd=1, **kw):
    return dict({"fragment": fragment, "round": rnd, "rules": rules}, **kw)


def both(fragment, rules):
    return [fill(fragment, rules, 1), fill(fragment, copy.deepcopy(rules), 2)]


def G(documents, terms, fills, select=(), links=(), confirmations=(), code=None, profile=None):
    d = {"format": "guide-1", "documents": documents, "glossary": glossary(*terms),
         "profile": profile or {}, "answers": {"select": list(select), "fill": list(fills), "links": list(links)},
         "confirmations": list(confirmations)}
    if code is not None:
        d["code"] = code
    return d


def _scale(x):
    if isinstance(x, dict):
        if x.get("term") == "T:INC" and isinstance(x.get("value"), int):
            return dict(x, value=x["value"] * WON)
        return {k: _scale(v) for k, v in x.items()}
    if isinstance(x, list):
        return [_scale(v) for v in x]
    return x


def code_of(n):
    """같은 사례 IR층 입력의 코드 쪽(규칙·짝·설정). 지침 쪽 용어는 지침층이 사전에서 낸다."""
    inp = getattr(irc, f"c{n}")()[0]
    inp = inp[0] if isinstance(inp, list) else inp
    rules = [_scale(r) for r in inp["rules"] if r["side"] == "code"]
    out = {"rules": rules, "terms": [t for t in inp["terms"] if t["id"] != PRG], "pairs": inp.get("pairs") or []}
    if inp.get("config"):
        out["config"] = {k: v for k, v in inp["config"].items() if k != "confirmed_groups"}
    return out


def ir_expect(n):
    exp = getattr(irc, f"c{n}")()[1]
    return exp[0] if exp and isinstance(exp[0], list) else exp


def L(state, rules, verdict=None, **kw):
    """지침 장부 정답 한 줄."""
    closed = sum(1 for v in state.values() if v in ("closed", "안내", "참조", "뺌"))
    value = {"닫힘": f"{closed}/{len(state)}", "상태": state, "규칙": rules}
    value.update(kw)
    return {"function": "지침 장부", "verdict": verdict or ("닫힘" if closed == len(state) else "열림"), "value": value}


# ---------------------------------------------------------------- 사례

T1 = "1. 지급 대상\n가. 65세 이상인 노인을 지급 대상으로 한다."
F1 = "가. 65세 이상인 노인을 지급 대상으로 한다."
GR65 = [R("GRANT", AGE65), R("REQUIRE", AGE65)]
GR65_RULES = ["D1#2.r1 GRANT T:PAY=Y", "D1#2.r2 REQUIRE T:PAY=Y"]


@case(1)
def c1():
    """경계: 지침 "65세 이상", 코드 `age > 65` → 좁음(IR층 1과 같은 판정). 제목 조각은 표지가 없어 선별에서 안내로 닫힌다.
    변형: 1회차가 비교어와 다른 연산자(>)를 쓰면 사람 확인, 2회차 답이 없으면 drafted로 열린 채 남는다."""
    sel = [{"fragment": "1. 지급 대상", "class": "안내"}]
    wrong = [R("GRANT", P("T:AGE", ">", 65)), R("REQUIRE", P("T:AGE", ">", 65))]
    return ([G([doc("D1", T1)], ["T:AGE"], both(F1, GR65), sel, code=code_of(1)),
             G([doc("D1", T1)], ["T:AGE"], [fill(F1, wrong), fill(F1, GR65, 2)], sel),
             G([doc("D1", T1)], ["T:AGE"], [fill(F1, GR65)], sel)],
            [ir_expect(1) + [L({"D1#1": "안내", "D1#2": "closed"}, {"D1#2": GR65_RULES})],
             [L({"D1#1": "안내", "D1#2": "사람 확인"}, {},
                사유={"D1#2": ["1회차: 규칙 1: 연산자 >가 비교어(>=)와 다름",
                              "1회차: 규칙 2: 연산자 >가 비교어(>=)와 다름"]})],
             [L({"D1#1": "안내", "D1#2": "drafted"}, {}, 사유={"D1#2": ["2회차 답 없음"]})]])


T2 = "가. 65세 이상인 노인을 지급 대상으로 한다.\n나. 지급액은 월 820,556원으로 한다."
F2A, F2B = "가. 65세 이상인 노인을 지급 대상으로 한다.", "나. 지급액은 월 820,556원으로 한다."


@case(2)
def c2():
    """금액: 지침 월 820,556원, 코드는 다른 값 → 값 불일치(IR층 2). 값 규칙은 같은 맥락의 자격 효과(T:PAY)에 기댐을
    결정적으로 단다. 변형: 2회차가 조각에 없는 숫자(802,556)를 쓰면 사람 확인(조각의 820,556원도 쓰이지 않아 원자
    회계도 어긋난다)."""
    pay = [R("GRANT", AGE65, stage="PAY"), R("REQUIRE", AGE65, stage="PAY")]
    return ([G([doc("D1", T2)], ["T:AGE", "T:AMT"], both(F2A, pay) + both(F2B, [SET("T:AMT", 820556)]), code=code_of(2)),
             G([doc("D1", T2)], ["T:AGE", "T:AMT"],
               both(F2A, pay) + [fill(F2B, [SET("T:AMT", 820556)]), fill(F2B, [SET("T:AMT", 802556)], 2)])],
            [ir_expect(2) + [L({"D1#1": "closed", "D1#2": "closed"},
                               {"D1#1": ["D1#1.r1 GRANT T:PAY=Y", "D1#1.r2 REQUIRE T:PAY=Y"],
                                "D1#2": ["D1#2.r1 SET T:AMT=820556 기댐:T:PAY"]})],
             [L({"D1#1": "closed", "D1#2": "사람 확인"},
                {"D1#1": ["D1#1.r1 GRANT T:PAY=Y", "D1#1.r2 REQUIRE T:PAY=Y"]},
                사유={"D1#2": ["2회차: 규칙 1: 효과 값 802556가 조각 원자에 없음",
                              "2회차: 원자 회계: 수량 820,556원가 규칙에 쓰이지 않음"]})]])


T12 = ("65세 이상이고 소득인정액이 100만원 이하인 노인에게 지급한다.\n\n"
       "소득인정액이 100만원 이하이고 65세 이상인 노인에게 지급한다.")


@case(12)
def c12():
    """지침 내부 중복: 같은 규칙을 말 순서만 바꿔 두 번 적음 → 1-10 통합이 정규형 해시로 하나로 합친다(대표는 앞 조각).
    합친 뒤 판정: 지침은 허용(GRANT)만 있어 위 경계가 열려 있으므로 코드가 하한을 지키면 하한 준수.
    (IR층 12는 병합 점검만 보는 사례라 판정 정답이 따로 없다.)"""
    a, b = T12.split("\n\n")
    g = [R("GRANT", {"and": [AGE65, INC]})]
    g2 = [R("GRANT", {"and": [INC, AGE65]})]
    return (G([doc("D1", T12)], ["T:AGE", "T:INC"], both(a, g) + both(b, g2), code=code_of(12)),
            [{"function": "T:PAY=Y@DECIDE", "verdict": "하한 준수", "warnings": []},
             L({"D1#1": "closed", "D1#2": "closed"}, {"D1#1": ["D1#1.r1 GRANT T:PAY=Y"]},
               합침=[["D1#1.r1", "D1#2.r1"]])])


T14 = "65세 이상인 경우 담당자가 판단하여 지급한다."


@case(14)
def c14():
    """수작업 규칙: 담당자 판단 → target MANUAL(사유 필수) → 적용 제외 MANUAL(IR층 14, 규칙 ID만 지침층 ID).
    변형: 사유 없는 MANUAL은 검증에서 막힌다."""
    m = [R("GRANT", AGE65, target={"value": "MANUAL", "reason": "담당자 판단"})]
    nor = [R("GRANT", AGE65, target={"value": "MANUAL"})]
    return ([G([doc("D1", T14)], ["T:AGE"], both(T14, m), code={"rules": [], "pairs": []}),
             G([doc("D1", T14)], ["T:AGE"], both(T14, nor))],
            [[{"function": "rule:D1#1.r1", "verdict": "적용 제외", "subtype": ["MANUAL"]},
              L({"D1#1": "closed"}, {"D1#1": ["D1#1.r1 GRANT T:PAY=Y 대상:MANUAL"]})],
             [L({"D1#1": "사람 확인"}, {}, 사유={"D1#1": ["1회차: 규칙 1: target MANUAL에 사유 없음"]})]])


T15 = "65세 이상인 경우 연계 기관의 판정 결과에 따라 지급한다."


@case(15)
def c15():
    """연계 규칙: 연계 기관 판정 → target EXTERNAL → 적용 제외 EXTERNAL(IR층 15)."""
    x = [R("GRANT", AGE65, target={"value": "EXTERNAL", "reason": "연계 기관 판정"})]
    return (G([doc("D1", T15)], ["T:AGE"], both(T15, x), code={"rules": [], "pairs": []}),
            [{"function": "rule:D1#1.r1", "verdict": "적용 제외", "subtype": ["EXTERNAL"]},
             L({"D1#1": "closed"}, {"D1#1": ["D1#1.r1 GRANT T:PAY=Y 대상:EXTERNAL"]})])


T19 = "가. 65세 이상인 노인을 지급 대상으로 한다.\n나. 소득인정액이 100만원 이하인 경우에 한하여 지급한다."


@case(19)
def c19():
    """흩어진 조건: 나이(가)와 소득(나)이 다른 조각 → 결합 해석으로 코드의 한 조건과 일치(IR층 19).
    "한하여"가 있는 조각은 REQUIRE가 있어야 한다. 변형: GRANT로만 채우면 역할 검증에서 막힌다."""
    a, b = T19.split("\n")
    return ([G([doc("D1", T19)], ["T:AGE", "T:INC"], both(a, GR65) + both(b, [R("REQUIRE", INC)]), code=code_of(19)),
             G([doc("D1", T19)], ["T:AGE", "T:INC"], both(a, GR65) + both(b, [R("GRANT", INC)]))],
            [ir_expect(19) + [L({"D1#1": "closed", "D1#2": "closed"},
                                {"D1#1": ["D1#1.r1 GRANT T:PAY=Y", "D1#1.r2 REQUIRE T:PAY=Y"],
                                 "D1#2": ["D1#2.r1 REQUIRE T:PAY=Y"]})],
             [L({"D1#1": "closed", "D1#2": "사람 확인"},
                {"D1#1": ["D1#1.r1 GRANT T:PAY=Y", "D1#1.r2 REQUIRE T:PAY=Y"]},
                사유={"D1#2": ["1회차: 역할: 한정 표지가 있는데 REQUIRE 규칙이 없음"]})]])


T22 = "65세 미만인 자는 지급하지 아니한다."


@case(22)
def c22():
    """극성 반대 표현: "65세 미만 … 지급하지 아니한다"는 EXCLUDE(나이 < 65)다. 극성을 뒤집어 GRANT(나이 >= 65)로 채우면
    비교어(미만)와 연산자가 다르고 금지 양태에 EXCLUDE가 없어 사람 확인이다."""
    ok = [R("EXCLUDE", P("T:AGE", "<", 65))]
    flip = [R("GRANT", AGE65)]
    return ([G([doc("D1", T22)], ["T:AGE"], both(T22, ok)),
             G([doc("D1", T22)], ["T:AGE"], both(T22, flip))],
            [[L({"D1#1": "closed"}, {"D1#1": ["D1#1.r1 EXCLUDE T:PAY=Y"]})],
             [L({"D1#1": "사람 확인"}, {}, 사유={"D1#1": ["1회차: 규칙 1: 연산자 >=가 비교어(<)와 다름",
                                                       "1회차: 역할: 금지 양태가 있는데 EXCLUDE·효과 reject 규칙이 없음"]})]])


T23A = "가. 지급 대상은 신청자 전원이다.\n나. 지급 대상자에게는 월 800,000원을 지급한다."
T23B = "기준액은 월 820,556원으로 한다."


@case(23)
def c23():
    """고시 값 대체: 사업안내(우선순위 1) 800,000원, 고시(우선순위 2) 820,556원 → 같은 효과·역할·맥락·조건이라 고시 규칙이
    사업안내 규칙을 대체(overrides, special)하고 코드 820,556원과 일치(IR층 23). 표지 없는 조각(가)은 선별에서
    "규칙 있음"으로 1회차만 채운다."""
    a, b = T23A.split("\n")
    sel = [{"fragment": a, "class": "규칙 있음"}]
    g = [R("GRANT", True, stage="PAY"), R("REQUIRE", True, stage="PAY")]
    return (G([doc("D1", T23A), doc("D2", T23B, kind="고시", priority=2)], ["T:AMT"],
              [fill(a, g)] + both(b, [SET("T:AMT", 800000)]) + both(T23B, [SET("T:AMT", 820556)]), sel,
              code=code_of(23)),
            ir_expect(23) + [L({"D1#1": "closed", "D1#2": "closed", "D2#1": "closed"},
                               {"D1#1": ["D1#1.r1 GRANT T:PAY=Y", "D1#1.r2 REQUIRE T:PAY=Y"],
                                "D1#2": ["D1#2.r1 SET T:AMT=800000 기댐:T:PAY"],
                                "D2#1": ["D2#1.r1 SET T:AMT=820556 대체:D1#2.r1 기댐:T:PAY"]})])


T25 = "지급액은 월 820,556원으로 한다."
UNSURE = [{"raw": "820,556", "value": 820556, "why": ["신뢰도 0.62 < 0.9"]}]


@case(25)
def c25():
    """저신뢰 숫자: OCR 신뢰도가 문턱보다 낮은 숫자가 든 조각은 사람이 숫자를 확인하기 전에는 validated가 되지 못한다.
    변형: 숫자 확인이 있으면 닫힌다."""
    s = [SET("T:AMT", 820556)]
    return ([G([doc("D1", T25, unsure=UNSURE)], ["T:AMT"], both(T25, s)),
             G([doc("D1", T25, unsure=UNSURE)], ["T:AMT"], both(T25, s),
               confirmations=[{"fragment": T25, "kind": "number", "by": "검토자"}])],
            [[L({"D1#1": "사람 확인"}, {}, 사유={"D1#1": ["1회차: 숫자 신뢰도 낮음: 820,556"]})],
             [L({"D1#1": "closed"}, {"D1#1": ["D1#1.r1 SET T:AMT=820556"]})]])


T35 = "가. 65세 이상인 노인에게 지급한다.\n나. 소득인정액이 100만원 이하인 경우에 한하여 지급한다."


@case(35)
def c35():
    """허용(GRANT)과 필요(REQUIRE)가 다른 조각 → 결합 해석, 모순 아님(IR층 35)."""
    a, b = T35.split("\n")
    return (G([doc("D1", T35)], ["T:AGE", "T:INC"], both(a, [R("GRANT", AGE65)]) + both(b, [R("REQUIRE", INC)]),
              code=code_of(35)),
            ir_expect(35) + [L({"D1#1": "closed", "D1#2": "closed"},
                               {"D1#1": ["D1#1.r1 GRANT T:PAY=Y"], "D1#2": ["D1#2.r1 REQUIRE T:PAY=Y"]})])


T36 = ("가. 65세 이상이고 소득인정액이 100만원 이하인 노인을 지급 대상으로 한다.\n"
       "나. 다른 요건과 관계없이 중증장애인에게는 지급할 수 있다.")


@case(36)
def c36():
    """"다른 요건과 관계없이" 허용 → independent GRANT, 코드가 그 영역을 허용하면 일치·독립 허용 확인 후보(IR층 36).
    "관계없이"는 역할 모호 표지라 2회차 대상이다. 변형: 2회차가 independent를 빠뜨리면 지역 결정 함수가 같아도
    두 회차가 다르다(사람 확인)."""
    a, b = T36.split("\n")
    g = [R("GRANT", {"and": [AGE65, INC]}), R("REQUIRE", {"and": [AGE65, INC]})]
    s = [R("GRANT", P("T:DIS", "=", "S"), independent=True)]
    s2 = [R("GRANT", P("T:DIS", "=", "S"))]
    return ([G([doc("D1", T36)], ["T:AGE", "T:INC", "T:DIS"], both(a, g) + both(b, s), code=code_of(36)),
             G([doc("D1", T36)], ["T:AGE", "T:INC", "T:DIS"], both(a, g) + [fill(b, s), fill(b, s2, 2)])],
            [ir_expect(36) + [L({"D1#1": "closed", "D1#2": "closed"},
                                {"D1#1": ["D1#1.r1 GRANT T:PAY=Y", "D1#1.r2 REQUIRE T:PAY=Y"],
                                 "D1#2": ["D1#2.r1 GRANT T:PAY=Y 독립"]})],
             [L({"D1#1": "closed", "D1#2": "사람 확인"},
                {"D1#1": ["D1#1.r1 GRANT T:PAY=Y", "D1#1.r2 REQUIRE T:PAY=Y"]},
                사유={"D1#2": ["두 회차 다름: independent 다름"]})]])


T39 = "다음 각 호의 어느 하나에 해당하는 자에게 지급한다: 기초생활수급자, 한부모가족"


@case(39)
def c39():
    """열거 "다음 각 호의 어느 하나에 해당하는 자" → closed_group 후보, 사람이 확인한 묶음이면 넓음(IR층 39).
    열거 표지는 채우기 대상이지만 위험 표지가 아니라 1회차만 채운다."""
    g = [R("GRANT", P("T:BAS", "=", "Y"), closed_group="A"), R("GRANT", P("T:SGL", "=", "Y"), closed_group="A")]
    return (G([doc("D1", T39)], ["T:BAS", "T:SGL", "T:NEAR"], [fill(T39, g)],
              confirmations=[{"fragment": T39, "kind": "closed_group", "label": "A", "by": "검토자"}],
              code=code_of(39)),
            ir_expect(39) + [L({"D1#1": "closed"}, {"D1#1": ["D1#1.r1 GRANT T:PAY=Y 닫힌묶음:D1#1:A",
                                                            "D1#1.r2 GRANT T:PAY=Y 닫힌묶음:D1#1:A"]})])


T42 = "65세 이상인 노인에게 지급한다. 다만, 시설 입소자는 그러하지 아니하다."


@case(42)
def c42():
    """"다만 … 그러하지 아니하다" → EXCEPTION, 부모는 같은 조각의 같은 효과 GRANT로 결정적으로 이어진다. 시설 입소자도
    지급하는 코드는 넓음(IR층 42). 변형: EXCEPTION을 빠뜨리면 예외 표지 검증에서 막힌다."""
    g = [R("GRANT", AGE65), R("REQUIRE", AGE65), R("EXCEPTION", P("T:FAC", "=", "Y"))]
    return ([G([doc("D1", T42)], ["T:AGE", "T:FAC"], both(T42, g), code=code_of(42)),
             G([doc("D1", T42)], ["T:AGE", "T:FAC"], both(T42, g[:2]))],
            [ir_expect(42) + [L({"D1#1": "closed"}, {"D1#1": ["D1#1.r1 GRANT T:PAY=Y", "D1#1.r2 REQUIRE T:PAY=Y",
                                                              "D1#1.r3 EXCEPTION T:PAY=Y 예외:D1#1.r1"]})],
             [L({"D1#1": "사람 확인"}, {}, 사유={"D1#1": ["1회차: 역할: 예외 표지가 있는데 EXCEPTION 규칙이 없음"]})]])


T49 = "의료급여 수급자는 지원하지 아니한다."


@case(49)
def c49():
    """수량 없는 금지 문장: 금지 양태 표지가 있어 선별로 빠지지 않고 채우기 대상이다 → EXCLUDE 규칙.
    변형: 극성을 뒤집어 GRANT(비수급자)로 채우면 금지 양태 검증에서 막힌다(뜻 "의료급여 수급자"와 N도 맞지 않음)."""
    x = [R("EXCLUDE", P("T:MED", "=", "Y"))]
    flip = [R("GRANT", P("T:MED", "=", "N"))]
    return ([G([doc("D1", T49)], ["T:MED"], both(T49, x)),
             G([doc("D1", T49)], ["T:MED"], both(T49, flip))],
            [[L({"D1#1": "closed"}, {"D1#1": ["D1#1.r1 EXCLUDE T:PAY=Y"]})],
             [L({"D1#1": "사람 확인"}, {}, 사유={"D1#1": ["1회차: 규칙 1: 코드 값 T:MED=N의 뜻이 조각에 없음",
                                                       "1회차: 역할: 금지 양태가 있는데 EXCLUDE·효과 reject 규칙이 없음"]})]])


@case(73)
def c73():
    """금지 양태 문장은 2회차 대상: 두 회차가 모두 EXCLUDE로 같으면 닫힌다. 변형: 2회차 답이 없으면 drafted,
    2회차가 다른 단계(PAY)로 채우면 지역 결정 함수가 달라 사람 확인."""
    x = [R("EXCLUDE", P("T:MED", "=", "Y"))]
    y = [R("EXCLUDE", P("T:MED", "=", "Y"), stage="PAY")]
    return ([G([doc("D1", T49)], ["T:MED"], both(T49, x)),
             G([doc("D1", T49)], ["T:MED"], [fill(T49, x)]),
             G([doc("D1", T49)], ["T:MED"], [fill(T49, x), fill(T49, y, 2)])],
            [[L({"D1#1": "closed"}, {"D1#1": ["D1#1.r1 EXCLUDE T:PAY=Y"]})],
             [L({"D1#1": "drafted"}, {}, 사유={"D1#1": ["2회차 답 없음"]})],
             [L({"D1#1": "사람 확인"}, {}, 사유={"D1#1": ["두 회차 다름: 지역 결정 함수 다름"]})]])


# ---------------------------------------------------------------- 쓰기

def build(n):
    return CASE_FNS[n]()


def write():
    changed = []
    for n in sorted(CASE_FNS):
        p = CASES / f"{n:03d}.json"
        d = json.loads(p.read_text(encoding="utf-8"))
        inp, exp = build(n)
        lay = d["layers"]["guideline"]
        if lay.get("input") != inp or lay.get("expect") != exp:
            lay["input"], lay["expect"] = inp, exp
            p.write_text(json.dumps(d, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
            changed.append(n)
    return changed


if __name__ == "__main__":
    print("다시 쓴 사례:", write())
