"""코드 층 M4 사례(설계도 §18 M4, 층 `code`, 형식 `code-1`)의 입력과 정답을 만드는 원본.

입력은 `rulekit.engine.codeside` 형식(`code-1`): 합성 소스(화면·스크립트·자바·매퍼·배치 잡), 용어 사전, 프로필(사내 관례·
메뉴), 테이블 명세, 지침 쪽 IR 규칙(지침 층은 M6), 효과 정렬 표(정렬은 M5). 소스와 이름은 모두 합성이다.
정답은 같은 사례의 IR층 정답에서 진입점 이름만 그래프 노드 ID로 바꾼 것이다(IR층의 코드 규칙을 손으로 쓴 것을 이 층은
소스에서 만들어 같은 판정에 닿아야 한다). 소스가 IR층보다 더 드러내는 효과(콤보의 다른 항목 등)는 그 판정을 덧붙이고
이유를 적는다. 고친 뒤에는 `python3 -m tests.corpus.code_m4_cases`로 사례 JSON을 다시 쓴다.
"""
from __future__ import annotations

import json
from pathlib import Path

from tests.corpus import ir_cases as irc

HERE = Path(__file__).resolve().parent
CASES = HERE / "cases"
PRG = "T:PRG"
SYS = "main"

GLOSSARY = [
    {"id": "T:AGE", "domain": "int", "physical": ["AGE"]},
    {"id": "T:PAY", "domain": "code", "codes": ["Y", "N", "H"], "physical": ["PAY_YN"],
     "meanings": {"Y": "지급", "N": "미지급", "H": "보류"}},
    {"id": "T:AMT", "domain": "money", "physical": ["PAY_AMT"]},
    {"id": "T:BASE", "domain": "money", "physical": ["BASE_AMT"]},
    {"id": "T:INC", "domain": "money", "physical": ["INCOME"]},
    {"id": "T:STOP", "domain": "code", "codes": ["Y", "N"], "physical": ["STOP_YN"]},
    {"id": "T:PRCS", "domain": "code", "codes": ["NEW", "CHG"], "category": "procedure", "physical": ["PRCS_CD"]},
]

PROFILE = {
    "map_getters": ["get", "getString", "getInt", "getValue"],
    "value_preserving_calls": ["Integer.parseInt", "String.valueOf", "Double.parseDouble"],
    "row_binding": {"applicant_keys": ["APPL_ID"]},
    "menu": {},
    # 사람이 확인한 DAO 래퍼(작은 표본이라 학습 기준 건수에 못 미침, 설계도 §9.4)
    "mybatis": {"dao_methods": [{"type": "CommonDao", "method": m, "arg": 0}
                                for m in ("selectOne", "selectList", "insert", "update", "delete")]},
}


def _terms(ids):
    return [g for g in GLOSSARY if g["id"] in ids]


# ---------------------------------------------------------------- 합성 소스 조각

def screen(subs, btn="btnRun", handler="onRun", columns=("applId", "age"), controls=""):
    """subs: [(서브미션 ID, 주소)]. 요청 데이터는 dmAppl."""
    cols = "\n".join(f'    <cl:column name="{c}"/>' for c in columns)
    sx = "\n".join(f"""  <cl:submission id="{s}" action="{a}" mediaType="application/json">
    <cl:requestData dataid="dmAppl"/>
  </cl:submission>""" for s, a in subs)
    return f"""<cl:screen xmlns:cl="urn:welfare-audit:fixture:clx" xmlns:std="urn:welfare-audit:fixture:std">
  <cl:dataMap id="dmAppl">
{cols}
  </cl:dataMap>
{sx}
{controls}  <cl:button id="{btn}" value="처리">
    <cl:listener std:sid="listener-1" name="click" handler="{handler}"/>
  </cl:button>
</cl:screen>
"""


def combo(cid, column, items):
    its = "\n".join(f'    <cl:item label="{lab}" value="{v}"/>' for v, lab in items)
    return f"""  <cl:comboBox id="{cid}">
    <cl:datamapbind property="value" datacontrolid="dmAppl" columnname="{column}"/>
{its}
  </cl:comboBox>
"""


def script(handler, subs, guard=None):
    sends = "\n".join(f'    app.lookup("{s}").send();' for s in subs)
    if guard:
        sends = f"    if ({guard}) {{\n{sends}\n    }}"
    return f"function {handler}(e) {{\n{sends}\n}}\n"


def controller(cls, svc, routes):
    """routes: [(주소, 메서드)]: 주소마다 서비스의 같은 이름 메서드를 부른다."""
    ms = "\n".join(f"""    @RequestMapping("{u}")
    public void {m}(Map<String, Object> param) {{
        service.{m}(param);
    }}
""" for u, m in routes)
    return f"""public class {cls} {{
    private final {svc} service;

    public {cls}({svc} service) {{
        this.service = service;
    }}

{ms}}}
"""


def service(cls, methods):
    """methods: [(메서드, 몸체)]."""
    ms = "\n".join(f"""    public void {m}(Map<String, Object> param) {{
{body}
    }}
""" for m, body in methods)
    return f"""public class {cls} {{
    private final CommonDao commonDao;

    public {cls}(CommonDao commonDao) {{
        this.commonDao = commonDao;
    }}

{ms}}}
"""


def mapper(ns, stmts):
    """stmts: [(종류, ID, SQL 본문)]."""
    body = "\n".join(f"  <{k} id=\"{i}\">\n    {sql}\n  </{k}>" for k, i, sql in stmts)
    return f'<mapper namespace="{ns}">\n{body}\n</mapper>\n'


def batch_job(job, bean, cls):
    return f"""<beans xmlns="http://www.springframework.org/schema/beans" xmlns:batch="http://www.springframework.org/schema/batch">
  <bean id="{bean}" class="{cls}"/>
  <batch:job id="{job}"><batch:step id="s1"><batch:tasklet ref="{bean}"/></batch:step></batch:job>
</beans>
"""


def tasklet(cls, body):
    return f"""public class {cls} {{
    private CommonDao commonDao;

    public Object execute(Object contribution, Object context) {{
        Map<String, Object> p = new HashMap<>();
{body}
        return null;
    }}
}}
"""


def jcall(stmt, kind="update", var="param", indent=8):
    return " " * indent + f'commonDao.{kind}("{stmt}", {var});'


AGE_LOCAL = '        int age = Integer.parseInt(String.valueOf(param.get("age")));\n'


def online(app, url, svc_method, body, controls="", columns=("applId", "age"), handler_guard=None, sub="subRun"):
    """화면 하나 → 컨트롤러 → 서비스 메서드 하나. 돌려주는 것: (파일들, 진입점 ID)."""
    files = {
        f"ui/{app}.clx": screen([(sub, url)], columns=columns, controls=controls),
        f"ui/{app}.js": script("onRun", [sub], handler_guard),
        f"server/{app}Ctr.java": controller(f"{app}Ctr", f"{app}Service", [(url, svc_method)]),
        f"server/{app}Service.java": service(f"{app}Service", [(svc_method, body)]),
    }
    return files, event(app)


def event(app, btn="btnRun"):
    return f"event:{SYS}:ui/{app}#{btn}.click"


def batch(job, cls, body):
    files = {f"batch/{job}.xml": batch_job(job, "t" + cls, cls), f"batch/{cls}.java": tasklet(cls, body)}
    return files, f"batch:{SYS}:batch/{job}.xml#{job}"


def ctx(stage, program=PRG):
    d = {"stage": stage}
    if program:
        d["program"] = program
    return d


def case(terms, guide, files, menu, alignment, extra=None):
    prof = json.loads(json.dumps(PROFILE))
    prof["menu"] = menu
    d = {"format": "code-1", "glossary": _terms(terms), "profile": prof, "code": {"files": files},
         "guide": guide, "alignment": alignment}
    d.update(extra or {})
    return d


def guide_of(ir_bundle):
    return [r for r in ir_bundle["rules"] if r["side"] == "guide"]


def rename(expect, names: dict):
    """정답 안의 진입점 이름(IR층의 E1·ONLINE 등)을 그래프 노드 ID로."""
    if isinstance(expect, list):
        return [rename(e, names) for e in expect]
    if not isinstance(expect, dict):
        return expect
    out = {}
    for k, v in expect.items():
        if k == "value" and isinstance(v, dict):
            out[k] = {names.get(a, a): b for a, b in v.items()}
        elif k == "counterexample" and isinstance(v, dict) and "entry" in v:
            out[k] = dict(v, entry=names.get(v["entry"], v["entry"]))
        else:
            out[k] = v
    return out


PAYPAIR = {"guide": {"term": "T:PAY", "value": "Y"}, "code": {"term": "T:PAY", "value": "Y"}}
PAY_Y = "UPDATE ELDER_APPL SET PAY_YN = 'Y' WHERE APPL_ID = #{applId}"


# ---------------------------------------------------------------- 사례

def c1():
    """경계: 지침 65세 이상, 코드는 서비스의 `age > 65` 분기 안에서 지급 쓰기."""
    ir, exp = irc.c1()
    body = AGE_LOCAL + "        if (age > 65) {\n" + jcall("Pay.decide", indent=12) + "\n        }"
    files, e1 = online("ElderPay", "/elder/decide.do", "decide", body)
    files["mappers/Pay.xml"] = mapper("Pay", [("update", "decide", PAY_Y)])
    return case(["T:AGE", "T:PAY"], guide_of(ir), files, {"ui/ElderPay.clx": ctx("DECIDE")}, [PAYPAIR]), \
        rename(exp, {"E1": e1})


def c4():
    """산식: 지침 floor(기준 × 0.3, 10원), 코드는 자바에서 기준을 먼저 10원 내림하고 0.3을 곱해 Map에 넣고 SET에 바인드."""
    ir, exp = irc.c4()
    body = (AGE_LOCAL
            + '        double base = Double.parseDouble(String.valueOf(param.get("baseAmt")));\n'
            + "        if (age >= 65) {\n"
            + "            double amt = Math.floor(base / 10) * 10 * 0.3;\n"
            + '            param.put("amt", amt);\n'
            + jcall("Pay.pay", indent=12) + "\n        }")
    files, e1 = online("ElderPay", "/elder/pay.do", "pay", body)
    files["mappers/Pay.xml"] = mapper("Pay", [(
        "update", "pay", "UPDATE ELDER_APPL SET PAY_YN = 'Y', PAY_AMT = #{amt} WHERE APPL_ID = #{applId}")])
    return case(["T:AGE", "T:PAY", "T:AMT", "T:BASE"], guide_of(ir), files, {"ui/ElderPay.clx": ctx("PAY")},
                [PAYPAIR]), rename(exp, {"E1": e1})


def _c11(online_body, online_sql, batch_sql, stage, terms):
    files, on = online("ElderPay", "/elder/run.do", "run", online_body)
    bf, bt = batch("elderJob", "ElderTasklet", jcall("ElderBatch.run", var="p"))
    files.update(bf)
    files["mappers/Pay.xml"] = mapper("Pay", [("update", "run", online_sql)])
    files["mappers/ElderBatch.xml"] = mapper("ElderBatch", [("update", "run", batch_sql)])
    menu = {"ui/ElderPay.clx": ctx(stage), "batch/elderJob.xml#elderJob": ctx(stage)}
    return files, menu, {"ONLINE": on, "BATCH": bt, "E1": on}, terms


def c11():
    """배치만 다름. 온라인은 화면 → 서비스(65세 이상), 배치는 잡 → 태스크릿 → 일괄 UPDATE(나이 조건은 WHERE).
    변형: 배치 70세(좁음) · 60세(넓음) · 값만 다름(배치 금액 820000)."""
    irs, exps = irc.c11()
    out, names = [], {}
    on_body = AGE_LOCAL + "        if (age >= 65) {\n" + jcall("Pay.run", indent=12) + "\n        }"
    for ir, batch_age in zip(irs[:2], (70, 60)):
        files, menu, names, terms = _c11(on_body, PAY_Y, f"UPDATE ELDER_APPL SET PAY_YN = 'Y' WHERE AGE >= {batch_age}",
                                         "DECIDE", ["T:AGE", "T:PAY"])
        out.append(case(terms, guide_of(ir), files, menu, [PAYPAIR]))
    files, menu, names, terms = _c11(jcall("Pay.run"), "UPDATE ELDER_APPL SET PAY_YN = 'Y', PAY_AMT = 820556 "
                                     "WHERE APPL_ID = #{applId}", "UPDATE ELDER_APPL SET PAY_AMT = 820000",
                                     "PAY", ["T:PAY", "T:AMT"])
    out.append(case(terms, guide_of(irs[2]), files, menu, [PAYPAIR]))
    return out, rename(exps, names)


def c18():
    """동적 SQL: 소득 조건이 `<if test="chkIncome == 'Y'">` 안에 있고 chkIncome은 요청 데이터에 없는 매개변수(출처 미상)다.
    지침은 65세 이상 ∧ 소득 ≤ 100만 원. 갈래 조건이 원자라 소득 조건이 붙는지 모른다 → 판단 불가."""
    guide = irc.G2("g", irc.AND(irc.AGE65, irc.P("T:INC", "<=", 1000000)))
    files, e1 = online("ElderPay", "/elder/decide.do", "decide", jcall("Pay.decide"))
    files["mappers/Pay.xml"] = mapper("Pay", [(
        "update", "decide", "UPDATE ELDER_APPL SET PAY_YN = 'Y' WHERE APPL_ID = #{applId} AND AGE &gt;= 65\n"
        "    <if test=\"chkIncome == 'Y'\">AND INCOME &lt;= 1000000</if>")])
    exp = [irc.E(irc.F, "판단 불가", sub=[irc.OPAQUE])]
    return case(["T:AGE", "T:PAY", "T:INC"], guide, files, {"ui/ElderPay.clx": ctx("DECIDE")}, [PAYPAIR]), exp


def c20():
    """범위 밖 전제(절차 구분)가 경로마다 다름: 한 서비스가 절차 코드로 갈라 신규는 65세, 변경은 70세 이상에 지급.
    절차 범주 용어의 술어는 조건이 아니라 전제로 옮겨지고, 전제 조합마다 따로 판정한다."""
    ir, exp = irc.c20()
    body = (AGE_LOCAL
            + '        String prcs = String.valueOf(param.get("prcsCd"));\n'
            + '        if ("NEW".equals(prcs)) {\n'
            + "            if (age >= 65) {\n" + jcall("Pay.decide", indent=16) + "\n            }\n"
            + '        } else if ("CHG".equals(prcs)) {\n'
            + "            if (age >= 70) {\n" + jcall("Pay.decide", indent=16) + "\n            }\n"
            + "        }")
    files, e1 = online("ElderPay", "/elder/decide.do", "decide", body, columns=("applId", "age", "prcsCd"))
    files["mappers/Pay.xml"] = mapper("Pay", [("update", "decide", PAY_Y)])
    return case(["T:AGE", "T:PAY", "T:PRCS"], guide_of(ir), files, {"ui/ElderPay.clx": ctx("DECIDE")}, [PAYPAIR]), \
        rename(exp, {"NEW": e1, "CHG": e1})


def c24():
    """맥락 미상 코드: 배치 잡은 메뉴 표에 단계만 있고 사업이 없다(잡 매개변수로 정해짐). 그 배치의 중지 표시 쓰기는
    같은 쓰기 대상의 다른 맥락 효과가 없어 맥락 미상 목록으로 간다."""
    ir, exp = irc.c24()
    on_body = AGE_LOCAL + "        if (age >= 65) {\n" + jcall("Pay.decide", indent=12) + "\n        }"
    files, e1 = online("ElderPay", "/elder/decide.do", "decide", on_body)
    bf, bt = batch("stopJob", "StopTasklet", jcall("Stop.run", var="p"))
    files.update(bf)
    files["mappers/Pay.xml"] = mapper("Pay", [("update", "decide", PAY_Y)])
    files["mappers/Stop.xml"] = mapper("Stop", [("update", "run", "UPDATE ELDER_APPL SET STOP_YN = 'Y' WHERE AGE >= 65")])
    menu = {"ui/ElderPay.clx": ctx("DECIDE"), "batch/stopJob.xml#stopJob": ctx("DECIDE", program=None)}
    return case(["T:AGE", "T:PAY", "T:STOP"], guide_of(ir), files, menu, [PAYPAIR]), rename(exp, {"E1": e1, "BATCH": bt})


def c79():
    """호출 순서가 동적인 두 쓰기: 한 클릭이 서브미션 둘을 보낸다(비동기라 서버 도착 순서가 정해지지 않음). 하나는 65세 이상에
    지급·100원, 다른 하나는 70세 이상에 200원을 같은 행에 쓴다 → 코드 내부 값 충돌."""
    ir, exp = irc.c79()
    files = {
        "ui/ElderPay.clx": screen([("subBase", "/elder/base.do"), ("subExtra", "/elder/extra.do")]),
        "ui/ElderPay.js": script("onRun", ["subBase", "subExtra"]),
        "server/ElderPayCtr.java": controller("ElderPayCtr", "ElderPayService",
                                              [("/elder/base.do", "base"), ("/elder/extra.do", "extra")]),
        "server/ElderPayService.java": service("ElderPayService", [
            ("base", AGE_LOCAL + "        if (age >= 65) {\n" + jcall("Pay.base", indent=12) + "\n        }"),
            ("extra", AGE_LOCAL + "        if (age >= 70) {\n" + jcall("Pay.extra", indent=12) + "\n        }")]),
        "mappers/Pay.xml": mapper("Pay", [
            ("update", "base", "UPDATE ELDER_APPL SET PAY_YN = 'Y', PAY_AMT = 100 WHERE APPL_ID = #{applId}"),
            ("update", "extra", "UPDATE ELDER_APPL SET PAY_AMT = 200 WHERE APPL_ID = #{applId}")]),
    }
    return case(["T:AGE", "T:PAY", "T:AMT"], guide_of(ir), files, {"ui/ElderPay.clx": ctx("PAY")}, [PAYPAIR]), \
        rename(exp, {"E1": event("ElderPay")})


def c80():
    """수동 결정: 지급 여부를 화면 콤보(지급·미지급)에서 고르고 SET PAY_YN = #{payYn}으로 쓴다. 다른 조건 없음.
    콤보의 '미지급' 항목은 IR층에 없던 코드 단독 효과로 함께 드러난다(정렬 표에 없음)."""
    ir, exp = irc.c80()
    files, e1 = online("ElderPay", "/elder/decide.do", "decide", jcall("Pay.decide"),
                       columns=("applId", "payYn"), controls=combo("cmbPay", "payYn", [("Y", "지급"), ("N", "미지급")]))
    files["mappers/Pay.xml"] = mapper("Pay", [(
        "update", "decide", "UPDATE ELDER_APPL SET PAY_YN = #{payYn} WHERE APPL_ID = #{applId}")])
    extra = [{"function": "code:T:PAY=N@DECIDE", "verdict": "코드 단독"}]
    return case(["T:AGE", "T:PAY"], guide_of(ir), files, {"ui/ElderPay.clx": ctx("DECIDE")}, [PAYPAIR]), \
        rename(exp, {"E1": e1}) + extra


CASE_FNS = {1: c1, 4: c4, 11: c11, 18: c18, 20: c20, 24: c24, 79: c79, 80: c80}


def build(n):
    return CASE_FNS[n]()


def write():
    changed = []
    for n in sorted(CASE_FNS):
        p = CASES / f"{n:03d}.json"
        d = json.loads(p.read_text(encoding="utf-8"))
        inp, exp = build(n)
        lay = d["layers"]["code"]
        if lay.get("input") != inp or lay.get("expect") != exp:
            lay["input"], lay["expect"] = inp, exp
            p.write_text(json.dumps(d, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
            changed.append(n)
    return changed


if __name__ == "__main__":
    print("다시 쓴 사례:", write())
