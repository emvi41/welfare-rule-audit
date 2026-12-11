"""끝까지 층 사례(설계도 §18 M3.5 수직 조각, 층 `e2e`)의 입력과 정답을 만드는 원본.

입력은 `rulekit.engine.e2e` 형식(`e2e-1`): 지침 글과 대역 답표, 합성 소스(화면·자바·매퍼), 용어 사전, 프로필, 효과 정렬 표.
소스와 이름은 모두 합성이다. 정답은 같은 사례의 IR층 정답과 같다(같은 사례 문장에서 정했다).
고친 뒤에는 `python3 -m tests.corpus.e2e_cases`로 사례 JSON을 다시 쓴다.
"""
from __future__ import annotations

import json
from pathlib import Path

from tests.corpus import ir_cases as irc

HERE = Path(__file__).resolve().parent
CASES = HERE / "cases"
PRG = "T:PRG"

GLOSSARY = [
    {"id": "T:AGE", "domain": "int", "physical": ["AGE"]},
    {"id": "T:PAY", "domain": "code", "codes": ["Y", "N", "H"], "physical": ["PAY_YN"],
     "meanings": {"Y": "지급", "N": "미지급", "H": "보류"}},
    {"id": "T:INV", "domain": "code", "codes": ["Y", "N"], "meanings": {"Y": "적합", "N": "부적합"}},
    {"id": "T:STAT", "domain": "code", "codes": ["01", "03", "09", "Y", "N"], "null": {"nullable": True},
     "physical": ["INV_STAT"]},
]

PROFILE = {
    "ui": {"screen_ext": ".clx", "event_tag": "listener", "event_name_attr": "name", "handler_attr": "handler"},
    "map_getters": ["get", "getString", "getInt"],
    "value_preserving_calls": ["Integer.parseInt", "String.valueOf"],
    "row_binding": {"applicant_keys": ["APPL_ID"]},
    "guide_markers": {"role": {"REQUIRE": ["에 한하여", "에 한한다"], "EXCLUDE": ["제외한다"]}},
    "menu": {},
    # 사람이 확인한 DAO 래퍼(작은 표본이라 학습 기준 건수에 못 미침, 설계도 §9.4)
    "mybatis": {"dao_methods": [{"type": "CommonDao", "method": m, "arg": 0}
                                for m in ("selectOne", "selectList", "insert", "update", "delete")]},
}


def screen(sub, action, btn, handler):
    return f"""<cl:screen xmlns:cl="urn:welfare-audit:fixture:clx" xmlns:std="urn:welfare-audit:fixture:std">
  <cl:dataMap id="dmAppl">
    <cl:column name="applId"/>
    <cl:column name="age"/>
  </cl:dataMap>
  <cl:submission id="{sub}" action="{action}" mediaType="application/json">
    <cl:requestData dataid="dmAppl"/>
  </cl:submission>
  <cl:button id="{btn}" value="처리">
    <cl:listener std:sid="listener-1" name="click" handler="{handler}"/>
  </cl:button>
</cl:screen>
"""


def script(handler, sub):
    return f"""function {handler}(e) {{
    app.lookup("{sub}").send();
}}
"""


def controller(cls, svc, url, method):
    return f"""public class {cls} {{
    private final {svc} service;

    public {cls}({svc} service) {{
        this.service = service;
    }}

    @RequestMapping("{url}")
    public void {method}(Map<String, Object> param) {{
        service.{method}(param);
    }}
}}
"""


def service(cls, method, body):
    return f"""public class {cls} {{
    private final CommonDao commonDao;

    public {cls}(CommonDao commonDao) {{
        this.commonDao = commonDao;
    }}

    public void {method}(Map<String, Object> param) {{
{body}
    }}
}}
"""


def mapper(ns, sid, sql):
    return f"""<mapper namespace="{ns}">
  <update id="{sid}">
    {sql}
  </update>
</mapper>
"""


def rule(kind_role, when, term, value, stage):
    return {"kind": "ELIGIBILITY", "role": kind_role, "when": when,
            "then": [{"type": "decide", "term": term, "value": value}], "context": {"program": PRG, "stage": stage}}


AGE65 = {"term": "T:AGE", "subject": "self", "op": ">=", "value": 65}


def e2e(text, answers, files, menu, alignment):
    prof = json.loads(json.dumps(PROFILE))
    prof["menu"] = menu
    return {"format": "e2e-1", "glossary": GLOSSARY, "profile": prof,
            "guide": {"doc": "guide", "text": text, "answers": answers},
            "code": {"files": files}, "alignment": alignment}


PAYPAIR = {"guide": {"term": "T:PAY", "value": "Y"}, "code": {"term": "T:PAY", "value": "Y"}}


def c1():
    """경계: 지침 65세 이상, 코드는 서비스의 `age > 65` 분기 안에서 지급 쓰기."""
    text = "1. 지급 대상\n가. 65세 이상인 노인을 지급 대상으로 한다."
    answers = [{"fragment": "가. 65세 이상인 노인을 지급 대상으로 한다.",
                "rules": [rule("GRANT", AGE65, "T:PAY", "Y", "DECIDE"), rule("REQUIRE", AGE65, "T:PAY", "Y", "DECIDE")]}]
    body = ("        int age = Integer.parseInt(String.valueOf(param.get(\"age\")));\n"
            "        if (age > 65) {\n"
            "            commonDao.update(\"ElderPay.decide\", param);\n"
            "        }")
    files = {
        "ui/ElderPay.clx": screen("subDecide", "/elder/decide.do", "btnDecide", "onBtnDecideClick"),
        "ui/ElderPay.js": script("onBtnDecideClick", "subDecide"),
        "server/ElderPayCtr.java": controller("ElderPayCtr", "ElderPayService", "/elder/decide.do", "decide"),
        "server/ElderPayService.java": service("ElderPayService", "decide", body),
        "mappers/ElderPayMapper.xml": mapper("ElderPay", "decide",
                                             "UPDATE ELDER_APPL SET PAY_YN = 'Y' WHERE APPL_ID = #{applId}"),
    }
    return (e2e(text, answers, files, {"ui/ElderPay.clx": {"program": PRG, "stage": "DECIDE"}}, [PAYPAIR]),
            irc.c1()[1])


def _two_stage(inv_sql_age=">= 65"):
    text = ("1. 조사\n가. 조사 대상은 65세 이상인 자로 한다.\n\n"
            "2. 결정\n가. 조사 결과 적합으로 판정된 자를 지급 대상으로 한다.")
    inv = {"term": "T:INV", "subject": "self", "op": "=", "value": "Y"}
    answers = [
        {"fragment": "가. 조사 대상은 65세 이상인 자로 한다.",
         "rules": [rule("GRANT", AGE65, "T:INV", "Y", "INVESTIGATE"),
                   rule("REQUIRE", AGE65, "T:INV", "Y", "INVESTIGATE")]},
        {"fragment": "가. 조사 결과 적합으로 판정된 자를 지급 대상으로 한다.",
         "rules": [rule("GRANT", inv, "T:PAY", "Y", "DECIDE"), rule("REQUIRE", inv, "T:PAY", "Y", "DECIDE")]},
    ]
    call = "        commonDao.update(\"{}\", param);"
    files = {
        "ui/ElderInv.clx": screen("subJudge", "/elder/judge.do", "btnJudge", "onBtnJudgeClick"),
        "ui/ElderInv.js": script("onBtnJudgeClick", "subJudge"),
        "server/ElderInvCtr.java": controller("ElderInvCtr", "ElderInvService", "/elder/judge.do", "judge"),
        "server/ElderInvService.java": service("ElderInvService", "judge", call.format("ElderInv.judge")),
        "mappers/ElderInvMapper.xml": mapper(
            "ElderInv", "judge", f"UPDATE ELDER_APPL SET INV_STAT = 'Y' WHERE APPL_ID = #{{applId}} AND AGE {inv_sql_age}"),
        "ui/ElderPay.clx": screen("subDecide", "/elder/decide.do", "btnDecide", "onBtnDecideClick"),
        "ui/ElderPay.js": script("onBtnDecideClick", "subDecide"),
        "server/ElderPayCtr.java": controller("ElderPayCtr", "ElderPayService", "/elder/decide.do", "decide"),
        "server/ElderPayService.java": service("ElderPayService", "decide", call.format("ElderPay.decide")),
        "mappers/ElderPayMapper.xml": mapper(
            "ElderPay", "decide", "UPDATE ELDER_APPL SET PAY_YN = 'Y' WHERE APPL_ID = #{applId} AND INV_STAT = 'Y'"),
    }
    menu = {"ui/ElderInv.clx": {"program": PRG, "stage": "INVESTIGATE"},
            "ui/ElderPay.clx": {"program": PRG, "stage": "DECIDE"}}
    align = [PAYPAIR, {"guide": {"term": "T:INV", "value": "Y"}, "code": {"term": "T:STAT", "value": "Y"}}]
    return e2e(text, answers, files, menu, align)


def c32():
    """다단계 상태 전이: 조사 화면이 조건을 검사해 상태를 쓰고, 결정 화면의 SQL은 상태만 본다.
    변형: 조사 SQL을 70세 이상으로 바꿈."""
    return [_two_stage(), _two_stage(">= 70")], irc.c32()[1]


CASE_FNS = {1: c1, 32: c32}


def build(n):
    return CASE_FNS[n]()


def write():
    changed = []
    for n in sorted(CASE_FNS):
        p = CASES / f"{n:03d}.json"
        d = json.loads(p.read_text(encoding="utf-8"))
        inp, exp = build(n)
        lay = d["layers"]["e2e"]
        if lay.get("input") != inp or lay.get("expect") != exp:
            lay["input"], lay["expect"] = inp, exp
            p.write_text(json.dumps(d, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
            changed.append(n)
    return changed


if __name__ == "__main__":
    print("다시 쓴 사례:", write())
