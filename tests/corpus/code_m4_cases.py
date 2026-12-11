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
    {"id": "T:INC", "domain": "money", "null": {"nullable": True}, "physical": ["INCOME"]},
    {"id": "T:STOP", "domain": "code", "codes": ["Y", "N"], "physical": ["STOP_YN"]},
    {"id": "T:PRCS", "domain": "code", "codes": ["NEW", "CHG"], "category": "procedure", "physical": ["PRCS_CD"]},
    {"id": "T:STAT", "domain": "code", "codes": ["01", "03", "09", "Y", "N"], "null": {"nullable": True},
     "physical": ["STAT_CD"]},
    {"id": "T:STATX", "domain": "code", "null": {"nullable": True}, "physical": ["STATX_CD"]},
    {"id": "T:INV", "domain": "code", "codes": ["Y", "N"]},
    {"id": "T:BIZ", "domain": "code", "codes": ["K", "P2"], "physical": ["BIZ_CD"]},
    {"id": "T:KIND", "domain": "code", "codes": ["1", "2"], "physical": ["KIND_CD"]},
    {"id": "T:SEQ", "domain": "int", "physical": ["SEQ"]},
    {"id": "T:EARN", "domain": "money", "null": {"nullable": True}, "physical": ["EARN_AMT"]},
    {"id": "T:SIZE", "domain": "int", "default_subject": "household", "physical": ["HH_SIZE"]},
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


# ---------------------------------------------------------------- 2단계: 상태(§9.7)

APPL_COLS = ("APPL_ID", "AGE", "INCOME", "STAT_CD", "PAY_YN")


def table(name="ELDER_APPL", cols=APPL_COLS, keys=("APPL_ID",), defaults=None):
    """테이블 명세(오라클 ALL_TAB_COLUMNS·키 스냅샷 모양, §9.9)."""
    defaults = defaults or {}
    return {"table": name, "keys": list(keys),
            "columns": [dict({"name": c}, **({"default": defaults[c]} if c in defaults else {})) for c in cols]}


def guarded(cond, stmt, kind="update", var="param", indent=8):
    """`if (cond) { commonDao.kind(stmt) }`. cond가 None이면 조건 없이."""
    if cond is None:
        return jcall(stmt, kind, var, indent)
    pad = " " * indent
    return f"{pad}if ({cond}) {{\n" + jcall(stmt, kind, var, indent + 4) + f"\n{pad}}}"


def screen_app(app, url, method, body, stage, sql_ns, stmts, columns=("applId", "age"), controls="", program=PRG):
    """화면 하나(이벤트 → 컨트롤러 → 서비스) + 매퍼. 돌려주는 것: (파일, 메뉴, 진입점)."""
    files, e = online(app, url, method, AGE_LOCAL + body, controls=controls, columns=columns)
    files[f"mappers/{sql_ns}.xml"] = mapper(sql_ns, stmts)
    return files, {f"ui/{app}.clx": ctx(stage, program)}, e


def merge(*parts):
    files, menu, names = {}, {}, []
    for f, m, e in parts:
        files.update(f)
        menu.update(m)
        names.append(e)
    return files, menu, names


INVPAIR = {"guide": {"term": "T:INV", "value": "Y"}, "code": {"term": "T:STAT", "value": "Y"}}


def inv_pair(st):
    return {"guide": {"term": "T:INV", "value": "Y"}, "code": {"term": "T:STAT", "value": st}}


def inv_screen(st="Y", age=65, app="ElderInv"):
    return screen_app(app, "/elder/inv.do", "inv", guarded(f"age >= {age}", "Inv.mark"), "INVESTIGATE", "Inv",
                      [("update", "mark", f"UPDATE ELDER_APPL SET STAT_CD = '{st}' WHERE APPL_ID = #{{applId}}")])


def pay_screen(where, stage="DECIDE", app="ElderPay"):
    return screen_app(app, "/elder/decide.do", "decide", jcall("Pay.decide"), stage, "Pay",
                      [("update", "decide", f"UPDATE ELDER_APPL SET PAY_YN = 'Y' WHERE APPL_ID = #{{applId}} AND {where}")])


def two_stage(st="Y", age=65, extra=(), db=None, terms=("T:AGE", "T:PAY", "T:STAT", "T:INV"), guide=None,
              inv=True):
    """조사 화면(나이 조건이면 상태 st) + 결정 화면(상태 = st면 지급) + 추가 조각."""
    parts = ([inv_screen(st, age)] if inv else []) + [pay_screen(f"STAT_CD = '{st}'")] + list(extra)
    files, menu, names = merge(*parts)
    d = case(list(terms), guide, files, menu, [PAYPAIR, inv_pair(st)],
             {"db": {"tables": [db or table()]}})
    return d, names


def c32():
    """다단계 상태 전이: 조사 화면은 65세(변형 70세) 이상이면 STAT_CD = 'Y', 결정 화면은 `STAT_CD = 'Y'`인 행에 지급."""
    irs, exps = irc.c32()
    out = []
    for ir, age in zip(irs, (65, 70)):
        d, names = two_stage(age=age, guide=guide_of(ir))
        out.append(d)
    return out, rename(exps, {"E0": names[0], "E1": names[1]})


def loop_batch(job, cls, stmt):
    """목록을 돌며 문장을 부르는 배치(반복문 안 호출: 지배 조건을 구하지 못함)."""
    body = ("        java.util.List<Object> rows = new java.util.ArrayList<>();\n"
            "        for (Object row : rows) {\n" + jcall(stmt, var="p", indent=12) + "\n        }")
    return batch(job, cls, body)


def c33():
    """상태 쓰기 경로 중 하나가 미해석: 조사 배치가 목록을 돌며 STAT_CD = 'Y'를 쓴다(반복문 안 호출이라 지배 조건 미상).
    소스에서는 그 배치의 쓰기도 조사 효과(STAT = 'Y')의 코드 규칙이 되므로, IR층과 달리 조사 함수도 위치 원자에 기대
    판단 불가(미분류 조건 의존)다. 결정 함수는 IR층과 같이 단계 간 미해석."""
    ir, _ = irc.c33()
    bf, bt = loop_batch("invJob", "InvTasklet", "InvBatch.mark")
    bf["mappers/InvBatch.xml"] = mapper("InvBatch", [("update", "mark",
                                                      "UPDATE ELDER_APPL SET STAT_CD = 'Y' WHERE APPL_ID = #{applId}")])
    d, names = two_stage(guide=guide_of(ir), extra=[(bf, {"batch/invJob.xml#invJob": ctx("INVESTIGATE")}, bt)])
    return d, [irc.E(FI, "판단 불가", sub=[irc.OPAQUE]), irc.E(irc.F, "판단 불가", sub=["단계 간 미해석"])]


FI = "T:INV=Y@INVESTIGATE"


def c46():
    """상태 열 DEFAULT 'Y'와 상태 열을 생략한 INSERT(65세 이상만 등록)가 유일한 작성자 → DEFAULT 경로가 불변식에 들어 일치."""
    ir, exp = irc.c46()
    ins = screen_app("ElderReg", "/elder/reg.do", "reg", guarded("age >= 65", "Reg.ins", "insert"), "INVESTIGATE",
                     "Reg", [("insert", "ins", "INSERT INTO ELDER_APPL (APPL_ID, AGE) VALUES (#{applId}, #{age})")])
    d, names = two_stage(guide=guide_of(ir), inv=False, extra=[ins], db=table(defaults={"STAT_CD": "'Y'"}))
    return d, rename(exp, {"E0": names[1], "E1": names[0]})


def stat_combo(items):
    its = "".join(f'    <cl:item label="{v}" value="{v}"/>\n' for v in items)
    return f"""  <cl:comboBox id="cmbStat">
    <cl:datamapbind property="value" datacontrolid="dmAppl" columnname="statCd"/>
{its}  </cl:comboBox>
"""


def manual_inv(items):
    """담당자가 화면 콤보에서 고른 상태를 쓰는 조사 화면(`SET STAT_CD = #{statCd}`)."""
    return screen_app("ElderInvM", "/elder/invm.do", "invm", jcall("InvM.set"), "INVESTIGATE", "InvM",
                      [("update", "set", "UPDATE ELDER_APPL SET STAT_CD = #{statCd} WHERE APPL_ID = #{applId}")],
                      columns=("applId", "age", "statCd"), controls=stat_combo(items))


def c60():
    """60: 조사 화면(65세 이상이면 '03') + 담당자 콤보 조사 화면(01·03·09 중 고름), 결정은 '03'만 봄 → 결정 함수 수동 결정.
    소스에서는 콤보 쓰기도 조사 효과(STAT = '03' 선택)의 규칙이라 조사 함수도 수동 결정이고(사람이 '03'을 고를 수 있음),
    '01'·'09' 선택은 지침 짝 없는 코드 단독 효과다."""
    ir, exp = irc.c60()
    d, names = two_stage(st="03", guide=guide_of(ir), extra=[manual_inv(["01", "03", "09"])])
    exp = rename(exp, {"E0": names[0], "E1": names[1]})
    exp[0] = irc.E(FI, "수동 결정", sub=["수동 결정 의존(하한을 사람 선택에 맡김)"])
    return d, exp + [irc.E("code:T:STAT=01@INVESTIGATE", "코드 단독"), irc.E("code:T:STAT=09@INVESTIGATE", "코드 단독")]


def c61():
    """61: 60과 같지만 콤보 항목이 화면에 없고(서버에서 채움) 값 집합을 구할 수 없음 → 결정 함수 단계 간 미해석.
    IR층과 다른 점: 값을 풀지 못한 쓰기도 버리지 않으므로(§9.6) 그 화면은 STAT의 코드 값마다 "그 값을 씀" 원자를 단 효과를
    낸다. '03'을 쓸 수도 있으므로 조사 함수는 판단 불가(IR층은 이 화면을 상태 경로로만 두어 일치)이고, 다른 코드 값은
    짝 없는 코드 단독 효과다."""
    ir, exp = irc.c61()
    d, names = two_stage(st="03", guide=guide_of(ir), extra=[manual_inv([])])
    exp = [irc.E(FI, "판단 불가", sub=[irc.OPAQUE]) if e["function"] == FI else e for e in exp]
    return d, rename(exp, {"E0": names[0], "E1": names[1]}) + [
        irc.E(f"code:T:STAT={v}@INVESTIGATE", "코드 단독") for v in ("01", "09", "N", "Y")]


def c67():
    """DEFAULT '01'인 상태 열에 다른 등록 화면이 NULL을 명시해 INSERT(ON NULL 아님) → 그 경로는 '01'의 작성자가 아니라 일치."""
    ir, exp = irc.c67()
    ins = screen_app("ElderReg", "/elder/reg.do", "reg", jcall("Reg.ins", "insert"), "INVESTIGATE", "Reg",
                     [("insert", "ins", "INSERT INTO ELDER_APPL (APPL_ID, STAT_CD) VALUES (#{applId}, NULL)")])
    d, names = two_stage(st="01", guide=guide_of(ir), extra=[ins], db=table(defaults={"STAT_CD": "'01'"}))
    return d, rename(exp, {"E0": names[0], "E1": names[1]})


def c89():
    """코드 그룹 없는 상태 열(STATX_CD): 조사 화면은 65세 이상이면 'Y', 다른 화면은 입력 칸 값(`#{statx}`)을 씀(값 집합 미상)
    → 결정 함수 단계 간 미해석."""
    ir, exp = irc.c89()
    inv = screen_app("ElderInv", "/elder/inv.do", "inv", guarded("age >= 65", "Inv.mark"), "INVESTIGATE", "Inv",
                     [("update", "mark", "UPDATE ELDER_APPL SET STATX_CD = 'Y' WHERE APPL_ID = #{applId}")])
    free = screen_app("ElderInvM", "/elder/invm.do", "invm", jcall("InvM.set"), "INVESTIGATE", "InvM",
                      [("update", "set", "UPDATE ELDER_APPL SET STATX_CD = #{statx} WHERE APPL_ID = #{applId}")],
                      columns=("applId", "age", "statx"))
    pay = pay_screen("STATX_CD = 'Y'")
    files, menu, names = merge(inv, free, pay)
    d = case(["T:AGE", "T:PAY", "T:STATX", "T:INV"], guide_of(ir), files, menu,
             [PAYPAIR, {"guide": {"term": "T:INV", "value": "Y"}, "code": {"term": "T:STATX", "value": "Y"}}],
             {"db": {"tables": [table(cols=("APPL_ID", "AGE", "STATX_CD", "PAY_YN"))]}})
    return d, rename(exp, {"E0": names[0], "E1": names[2]})


def suspend_batch(job, cls, sql, stage="SUSPEND"):
    bf, bt = batch(job, cls, jcall(f"{cls}.run", var="p"))
    bf[f"mappers/{cls}.xml"] = mapper(cls, [("update", "run", sql)])
    return bf, {f"batch/{job}.xml#{job}": ctx(stage)}, bt


def c118():
    """결정 화면은 65세 이상이면 STAT_CD = 'Y', 중지 배치는 원래 상태를 보지 않고 소득 > 100이면 '09', 지급 화면은 'Y' 행에 지급
    → 순서 미정 이탈. 결정·중지 쓰기는 지침에 짝이 없는 코드 단독 효과로 함께 드러난다."""
    ir, exp = irc.c118()
    w = screen_app("ElderDec", "/elder/dec.do", "dec", guarded("age >= 65", "Dec.mark"), "DECIDE", "Dec",
                   [("update", "mark", "UPDATE ELDER_APPL SET STAT_CD = 'Y' WHERE APPL_ID = #{applId}")])
    z = suspend_batch("stopJob", "StopTasklet", "UPDATE ELDER_APPL SET STAT_CD = '09' WHERE INCOME &gt; 100")
    p = pay_screen("STAT_CD = 'Y'", stage="PAY")
    files, menu, names = merge(w, z, p)
    d = case(["T:AGE", "T:PAY", "T:STAT", "T:INC"], guide_of(ir), files, menu, [PAYPAIR],
             {"db": {"tables": [table()]}})
    return d, rename(exp, {"E1": names[2]}) + [irc.E("code:T:STAT=09@SUSPEND", "코드 단독"),
                                                irc.E("code:T:STAT=Y@DECIDE", "코드 단독")]


def manual_stop(st="09"):
    """담당자 중지 화면: 고른 신청자 행에 상태 st(업무 조건 없음)."""
    return screen_app("ElderStop", "/elder/stop.do", "stop", jcall("Stop.set"), "SUSPEND", "Stop",
                      [("update", "set", f"UPDATE ELDER_APPL SET STAT_CD = '{st}' WHERE APPL_ID = #{{applId}}")])


def c128():
    """신청 INSERT는 STAT_CD 생략(DEFAULT 없음 → ⊥), 조사 65세 이상 '03', 담당자 중지 화면 '09', 지급은 `STAT_CD <> '09'` → 일치
    (경고: 수동 상태 변경 경로). 중지 쓰기는 코드 단독 효과."""
    ir, exp = irc.c128()
    reg = screen_app("ElderReg", "/elder/reg.do", "reg", jcall("Reg.ins", "insert"), "APPLY", "Reg",
                     [("insert", "ins", "INSERT INTO ELDER_APPL (APPL_ID, AGE) VALUES (#{applId}, #{age})")])
    d, names = two_stage(st="03", guide=guide_of(ir), extra=[reg, manual_stop()])
    files = d["code"]["files"]
    files["mappers/Pay.xml"] = mapper("Pay", [("update", "decide", "UPDATE ELDER_APPL SET PAY_YN = 'Y' WHERE "
                                               "APPL_ID = #{applId} AND STAT_CD &lt;&gt; '09'")])
    return d, rename(exp, {"E0": names[0], "E1": names[1]}) + [irc.E("code:T:STAT=09@SUSPEND", "코드 단독")]


def c130():
    """조사(결정 단계 화면)는 55세 이상이면 'Y', 아니면 'N', 담당자 중지 화면 '09', 지급은 `STAT_CD NOT IN ('N', '09')`,
    지침 60세 이상 → 넓음(반례 57세, 경고: 수동 상태 변경 경로). 상태 쓰기 셋은 코드 단독 효과."""
    ir, exp = irc.c130()
    body = ("        if (age >= 55) {\n" + jcall("Dec.yes", indent=12) + "\n        } else {\n"
            + jcall("Dec.no", indent=12) + "\n        }")
    w = screen_app("ElderDec", "/elder/dec.do", "dec", body, "DECIDE", "Dec",
                   [("update", "yes", "UPDATE ELDER_APPL SET STAT_CD = 'Y' WHERE APPL_ID = #{applId}"),
                    ("update", "no", "UPDATE ELDER_APPL SET STAT_CD = 'N' WHERE APPL_ID = #{applId}")])
    p = pay_screen("STAT_CD NOT IN ('N', '09')")
    files, menu, names = merge(w, manual_stop(), p)
    d = case(["T:AGE", "T:PAY", "T:STAT"], guide_of(ir), files, menu, [PAYPAIR], {"db": {"tables": [table()]}})
    return d, rename(exp, {"E1": names[2]}) + [irc.E("code:T:STAT=09@SUSPEND", "코드 단독"),
                                                irc.E("code:T:STAT=N@DECIDE", "코드 단독"),
                                                irc.E("code:T:STAT=Y@DECIDE", "코드 단독")]


def c94():
    """여러 사업이 쓰는 지급 열: 화면 A(사업 P 메뉴)는 65세 이상 ∧ 소득 ≤ 100이면 지급, 배치 B는 사업 코드를 잡 매개변수로
    받아(`BIZ_CD = #{bizCd}`) 메뉴 표에 사업이 없고 65세 이상이면 같은 열에 지급 → B는 맥락 원자를 달고 P 함수에 들어가
    판단 불가(맥락 미상 경로 의존)."""
    ir, exp = irc.c94()
    body = ('        long income = Long.parseLong(String.valueOf(param.get("income")));\n'
            + guarded("age >= 65 && income <= 100", "PayA.decide"))
    a = screen_app("ElderPay", "/elder/decide.do", "decide", body, "DECIDE", "PayA",
                   [("update", "decide", PAY_Y)], columns=("applId", "age", "income"))
    bf, bt = batch("payJob", "PayTasklet", jcall("PayB.run", var="p"))
    bf["mappers/PayB.xml"] = mapper("PayB", [("update", "run", "UPDATE ELDER_APPL SET PAY_YN = 'Y' "
                                              "WHERE BIZ_CD = #{bizCd} AND AGE &gt;= 65")])
    files, menu, names = merge(a, (bf, {"batch/payJob.xml#payJob": {"stage": "DECIDE"}}, bt))
    prof = {"business_keys": ["T:BIZ"]}
    d = case(["T:AGE", "T:PAY", "T:INC", "T:BIZ"], guide_of(ir), files, menu, [PAYPAIR],
             {"db": {"tables": [table(cols=APPL_COLS + ("BIZ_CD",))]}})
    d["profile"].update(prof)
    return d, rename(exp, {"A": names[0], "B": names[1]})


STAT_TBL = ("APPL_ID", "BIZ_CD", "AGE", "STAT_CD", "PAY_YN")


def c105():
    """공유 상태 테이블(사업 코드, 신청자, STAT_CD): 사업 K 조사 화면은 65세 이상이면 (K, '03'), 사업 P2 조사 배치는 18세 이상이면
    사업 코드를 잡 매개변수로 받아 '03', K 결정 화면은 `BIZ_CD = 'K' AND STAT_CD = '03'` 행에 지급 → P2 경로가 맥락 원자로
    상한 쪽에만 들어가 판단 불가(맥락 미상 경로 의존). 두 조사 쓰기는 지침 짝이 없는 코드 단독 효과이고,
    이름이 같아 사업을 붙여 구별한다."""
    ir, exp = irc.c105()
    k = screen_app("ElderInv", "/elder/inv.do", "inv", guarded("age >= 65", "InvK.mark"), "INVESTIGATE", "InvK",
                   [("update", "mark", "UPDATE ELDER_STAT SET STAT_CD = '03' WHERE APPL_ID = #{applId} AND BIZ_CD = 'K'")])
    bf, bt = batch("p2Job", "P2Tasklet", jcall("InvP2.run", var="p"))
    bf["mappers/InvP2.xml"] = mapper("InvP2", [("update", "run", "UPDATE ELDER_STAT SET STAT_CD = '03' "
                                                "WHERE BIZ_CD = #{bizCd} AND AGE &gt;= 18")])
    pay = screen_app("ElderPay", "/elder/decide.do", "decide", jcall("Pay.decide"), "DECIDE", "Pay",
                     [("update", "decide", "UPDATE ELDER_STAT SET PAY_YN = 'Y' WHERE APPL_ID = #{applId} "
                                           "AND BIZ_CD = 'K' AND STAT_CD = '03'")])
    files, menu, names = merge(k, (bf, {"batch/p2Job.xml#p2Job": ctx("INVESTIGATE", "T:PRG2")}, bt), pay)
    d = case(["T:AGE", "T:PAY", "T:STAT", "T:INV", "T:BIZ"], guide_of(ir), files, menu, [PAYPAIR],
             {"db": {"tables": [table("ELDER_STAT", STAT_TBL, keys=("APPL_ID", "BIZ_CD"))]},
              "align": ir["align"], "config": ir["config"]})
    d["profile"]["business_keys"] = ["T:BIZ"]
    stat = [irc.E(f"code:T:STAT=03@INVESTIGATE#{p}", "코드 단독") for p in ("T:PRG", "T:PRG2")]
    return d, rename(exp, {"E1": names[2]}) + stat


HIST = ("APPL_ID", "BIZ_CD", "KIND_CD", "SEQ", "AGE", "STAT_CD", "PAY_YN")
LATEST = "SEQ = (SELECT MAX(SEQ) FROM ELDER_HIST H2 WHERE H2.APPL_ID = #{applId})"
NEXT = "(SELECT NVL(MAX(SEQ), 0) + 1 FROM ELDER_HIST H2 WHERE H2.APPL_ID = #{applId})"


def hist_case(terms, guide, parts, extra=None, keys=("APPL_ID", "SEQ"), cols=HIST):
    files, menu, names = merge(*parts)
    d = case(terms, guide, files, menu, [PAYPAIR], dict({"db": {"tables": [table("ELDER_HIST", cols, keys=keys)]}},
                                                         **(extra or {})))
    d["profile"]["current_row"] = [{"term": "T:SEQ", "kind": "max"}]
    return d, names


def c124():
    """이력·급여 종류 키: K 조사는 65세 이상이면 새 차수(`MAX(SEQ) + 1`) 행을 넣고 급여 종류는 입력 칸 값(`#{kindCd}`),
    P2 조사(사업 P2)는 18세 이상이면 (P2, 종류 1) 행에 '03', K 결정은 (K, 종류 1)의 최종 차수 행의 STAT_CD = '03'에 지급
    → 급여 종류 키 값 미상 때문에 행 원자가 붙어 판단 불가(행 선택 미상 경로 의존). 두 조사 쓰기는 사업을 붙인 코드 단독."""
    ir, exp = irc.c124()
    k = screen_app("ElderInv", "/elder/inv.do", "inv", guarded("age >= 65", "InvK.ins", "insert"), "INVESTIGATE", "InvK",
                   [("insert", "ins", "INSERT INTO ELDER_HIST (APPL_ID, BIZ_CD, KIND_CD, SEQ, STAT_CD) VALUES "
                                      f"(#{{applId}}, 'K', #{{kindCd}}, {NEXT}, '03')")],
                   columns=("applId", "age", "kindCd"))
    p2 = screen_app("ElderInvP2", "/elder/invp2.do", "invp2", guarded("age >= 18", "InvP2.mark"), "INVESTIGATE",
                    "InvP2", [("update", "mark", "UPDATE ELDER_HIST SET STAT_CD = '03' WHERE APPL_ID = #{applId} "
                                                 "AND BIZ_CD = 'P2' AND KIND_CD = '1'")], program="T:PRG2")
    pay = screen_app("ElderPay", "/elder/decide.do", "decide", jcall("Pay.decide"), "DECIDE", "Pay",
                     [("update", "decide", "UPDATE ELDER_HIST SET PAY_YN = 'Y' WHERE APPL_ID = #{applId} AND "
                                           f"BIZ_CD = 'K' AND KIND_CD = '1' AND {LATEST} AND STAT_CD = '03'")])
    d, names = hist_case(["T:AGE", "T:PAY", "T:STAT", "T:INV", "T:BIZ", "T:KIND", "T:SEQ"], guide_of(ir),
                         [k, p2, pay], {"align": ir["align"], "config": ir["config"]},
                         keys=("APPL_ID", "BIZ_CD", "KIND_CD", "SEQ"))
    d["profile"]["business_keys"] = ["T:BIZ"]
    stat = [irc.E(f"code:T:STAT=03@INVESTIGATE#{p}", "코드 단독") for p in ("T:PRG", "T:PRG2")]
    return d, rename(exp, {"E1": names[2]}) + stat


def c132():
    """이력 테이블: 조사는 70세 이상이면 새 차수 행에 '03', 정정 배치는 `SEQ < 최종 차수`인 과거 행에 65세 이상이면 '03',
    결정은 최종 차수 행의 STAT_CD = '03'에 지급, 지침 65세 이상 → 정정 배치는 현재 행 조건과 모순이라 빠지고 좁음(반례 67세).
    변형: 정정 배치의 차수가 잡 매개변수(`SEQ = #{seq}`)면 행 원자가 붙어 판단 불가(행 선택 미상 경로 의존)."""
    irs, exps = irc.c132()
    out, names = [], []
    for ir, where in zip(irs, ("SEQ &lt; (SELECT MAX(SEQ) FROM ELDER_HIST H2 WHERE H2.APPL_ID = ELDER_HIST.APPL_ID)",
                              "SEQ = #{seq}")):
        i = screen_app("ElderInv", "/elder/inv.do", "inv", guarded("age >= 70", "Inv.ins", "insert"), "INVESTIGATE",
                       "Inv", [("insert", "ins", f"INSERT INTO ELDER_HIST (APPL_ID, SEQ, AGE, STAT_CD) VALUES "
                                                 f"(#{{applId}}, {NEXT}, #{{age}}, '03')")])
        b = suspend_batch("fixJob", "FixTasklet", f"UPDATE ELDER_HIST SET STAT_CD = '03' WHERE AGE &gt;= 65 AND {where}",
                          stage="INVESTIGATE")
        pay = screen_app("ElderPay", "/elder/decide.do", "decide", jcall("Pay.decide"), "DECIDE", "Pay",
                         [("update", "decide", "UPDATE ELDER_HIST SET PAY_YN = 'Y' WHERE APPL_ID = #{applId} AND "
                                               f"{LATEST} AND STAT_CD = '03'")])
        d, names = hist_case(["T:AGE", "T:PAY", "T:STAT", "T:SEQ"], guide_of(ir), [i, b, pay],
                             cols=("APPL_ID", "SEQ", "AGE", "STAT_CD", "PAY_YN"))
        out.append(d)
    exps = rename(exps, {"E1": names[2]})
    return out, [e + [irc.E("code:T:STAT=03@INVESTIGATE", "코드 단독")] for e in exps]


# ---------------------------------------------------------------- 3단계: SQL 주체(가구원 양화·행 미결정·3치)

# 가구원 테이블 결속 규칙(프로필 값, 탐지 후 사람이 확인, 설계도 §9.6): 관계 코드 열, 본인 관계 코드, 구성원 정의 술어,
# 관계 코드의 이름(지침 용어 사전의 관계 이름과 같게), 1인 관계
MEMBERS = {"table": "HH_MEMBER", "relation": "REL_CD", "self_codes": ["0"], "membership": ["DEL_YN = 'N'"],
           "relations": {"1": "spouse", "3": "child"}, "single": ["spouse"]}
OUTER = "ELDER_APPL.APPL_ID"


def mem(conds, alias="M", neg=False, live=True):
    """`[NOT] EXISTS (SELECT 1 FROM HH_MEMBER 별칭 WHERE 신청자 결속 [∧ 구성원 정의] ∧ conds)`."""
    ws = [f"{alias}.APPL_ID = {OUTER}"] + ([f"{alias}.DEL_YN = 'N'"] if live else []) + [f"{alias}.{c}" for c in conds]
    return ("NOT " if neg else "") + f"EXISTS (SELECT 1 FROM HH_MEMBER {alias} WHERE {' AND '.join(ws)})"


def member_case(ir, exp, where, terms=("T:AGE", "T:PAY")):
    """결정 화면 하나: `UPDATE … SET PAY_YN = 'Y' WHERE APPL_ID = #{applId} AND where`."""
    a = screen_app("ElderPay", "/elder/decide.do", "decide", jcall("Pay.decide"), "DECIDE", "Pay",
                   [("update", "decide", f"{PAY_Y} AND {where}")])
    files, menu, names = merge(a)
    d = case(list(terms), guide_of(ir), files, menu, [PAYPAIR], {k: ir[k] for k in ("config",) if k in ir})
    d["profile"]["row_binding"]["member_tables"] = [MEMBERS]
    return d, rename(exp, {"E1": names[0]})


def c81():
    """지침 본인 65세 이상, 코드 `EXISTS(가구원 ∧ 구성원 정의 ∧ 나이 ≥ 65)` → 가구원 아무나(any)라 넓음(반례 2인 가구)."""
    ir, exp = irc.c81()
    return member_case(ir, exp, mem(["AGE &gt;= 65"]))


def c84():
    """코드 `나이 ≥ 65 ∧ (EXISTS(본인 행 FLAG = 'Y') ∨ NOT EXISTS(배우자 행 FLAG = 'Y'))`: FLAG는 용어가 아니라 행 결속이 다른
    두 원자(본인 행·배우자 행) → 판단 불가(같은 원자로 보아 일치 증명이면 실패)."""
    ir, exp = irc.c84()
    me = mem(["REL_CD = '0'", "FLAG = 'Y'"], "A")
    sp = mem(["REL_CD = '1'", "FLAG = 'Y'"], "B", neg=True)
    where = f"AGE &gt;= 65 AND ({me} OR {sp})"
    return member_case(ir, exp, where)


def c100():
    """지침 18세 미만 자녀가 있는 가구, 코드 `EXISTS(관계 = 자녀 ∧ 나이 < 18)`(관계 코드 '3' = 자녀) → 일치."""
    ir, exp = irc.c100()
    return member_case(ir, exp, mem(["REL_CD = '3'", "AGE &lt; 18"]))


def c101():
    """100의 지침, 코드는 자녀 행 중 첫 행(ROWNUM = 1)의 나이 < 18 → 여러 행 중 한 값 읽기라 행 미결정 원자, 판단 불가."""
    ir, exp = irc.c101()
    sub = ("(SELECT M.AGE FROM HH_MEMBER M WHERE M.APPL_ID = ELDER_APPL.APPL_ID AND M.DEL_YN = 'N' "
           "AND M.REL_CD = '3' AND ROWNUM = 1) &lt; 18")
    return member_case(ir, exp, sub)


def c108():
    """지침 65세 이상 배우자가 없는 가구, 코드 A `EXISTS(배우자 ∧ 나이 < 65)`(조인과 같음, 배우자가 있어야 함)는 좁음(반례
    1인 가구), 코드 B `NOT EXISTS(배우자 ∧ 나이 ≥ 65)`는 일치. 배우자는 프로필의 1인 관계(병합 변형은 4단계)."""
    irs, exps = irc.c108()
    out = [member_case(irs[0], exps[0], mem(["REL_CD = '1'", "AGE &lt; 65"])),
           member_case(irs[1], exps[1], mem(["REL_CD = '1'", "AGE &gt;= 65"], neg=True))]
    return [d for d, _ in out], [e for _, e in out]


def c112():
    """코드 `EXISTS(가구원 ∧ 나이 ≥ 65)`에 프로필의 구성원 정의(탈퇴 여부 = 'N')가 없음 → 구성원 정의 다름 원자, 판단 불가
    (병합 변형은 4단계)."""
    irs, exps = irc.c112()
    return member_case(irs[0], exps[0], mem(["AGE &gt;= 65"], live=False))


def c114():
    """기준 테이블(키: 연도·가구원수)을 연도 조건 없이 selectOne으로 읽어 금액 열에 넣음 → 값이 행 미결정 원자, 판단 불가."""
    ir, exp = irc.c114()
    body = ('        int hhSize = Integer.parseInt(String.valueOf(param.get("hhSize")));\n'
            '        if (age >= 65) {\n' + jcall("Pay.decide", indent=12) + "\n"
            '            if (hhSize == 1) {\n'
            '                Object amt = commonDao.selectOne("Base.amt", param);\n'
            '                param.put("amt", amt);\n' + jcall("Pay.amt", indent=16) + "\n"
            '            }\n        }')
    files, e = online("ElderPay", "/elder/pay.do", "pay", AGE_LOCAL + body, columns=("applId", "age", "hhSize"))
    files["mappers/Pay.xml"] = mapper("Pay", [("update", "decide", PAY_Y),
                                              ("update", "amt", "UPDATE ELDER_APPL SET PAY_AMT = #{amt} "
                                                                "WHERE APPL_ID = #{applId}")])
    files["mappers/Base.xml"] = mapper("Base", [("select", "amt", "SELECT BASE_AMT FROM BASE_TBL WHERE HH_SIZE = #{hhSize}")])
    d = case(["T:AGE", "T:PAY", "T:AMT", "T:SIZE", "T:BASE"], guide_of(ir), files, {"ui/ElderPay.clx": ctx("PAY")},
             [PAYPAIR], {"db": {"tables": [table("BASE_TBL", ("BASE_YEAR", "HH_SIZE", "BASE_AMT"),
                                                 keys=("BASE_YEAR", "HH_SIZE"))]}})
    return d, rename(exp, {"E1": e})


def c127():
    """근로소득은 값 없음 허용·기본값 없음. 코드 `나이 >= 65 AND NOT (근로소득 > 100)`는 SQL 3치에서 ⊥ 행을 거르므로 좁음
    (반례 근로소득 ⊥), 변형 `NVL(근로소득, 0) <= 100`은 일치."""
    irs, exps = irc.c127()
    out = [member_case(ir, exp, w, ("T:AGE", "T:PAY", "T:EARN"))
           for ir, exp, w in zip(irs, exps, ("AGE &gt;= 65 AND NOT (EARN_AMT &gt; 100)",
                                            "AGE &gt;= 65 AND NVL(EARN_AMT, 0) &lt;= 100"))]
    return [d for d, _ in out], [e for _, e in out]


def c116():
    """공유 상태 테이블(키: 신청자·사업): K 조사 65세 이상 → (K, '03'), P2 조사 18세 이상 → (P2, '03'), 지급 화면 A는
    `EXISTS(신청자 행 ∧ 사업 = 'K' ∧ STAT = '03')`(행 하나), 지급 화면 B는 `EXISTS(신청자 행 ∧ STAT = '03')`(사업 조건 없음,
    신청자의 여러 사업 행을 도는 ∃ 읽기) → B가 P2 쓰기 경로를 받아 넓음(반례: 30세 P2 적합자). P2 조사 쓰기는 짝이 없는
    코드 단독 효과다."""
    ir, exp = irc.c116()
    def inv(app, biz, age, prg):
        return screen_app(app, f"/elder/{app.lower()}.do", "inv", guarded(f"age >= {age}", f"{app}.mark"), "INVESTIGATE",
                          app, [("update", "mark", "UPDATE ELDER_STAT SET STAT_CD = '03' WHERE APPL_ID = #{applId} "
                                                   f"AND BIZ_CD = '{biz}'")], program=prg)
    def pay(app, cond):
        sub = ("EXISTS (SELECT 1 FROM ELDER_STAT S WHERE S.APPL_ID = ELDER_APPL.APPL_ID AND "
               + " AND ".join(f"S.{c}" for c in cond) + ")")
        return screen_app(app, f"/elder/{app.lower()}.do", "decide", jcall(f"{app}.decide"), "DECIDE", app,
                          [("update", "decide", f"{PAY_Y} AND {sub}")])
    files, menu, names = merge(inv("InvK", "K", 65, PRG), inv("InvP", "P2", 18, "T:PRG2"),
                               pay("PayA", ["BIZ_CD = 'K'", "STAT_CD = '03'"]), pay("PayB", ["STAT_CD = '03'"]))
    d = case(["T:AGE", "T:PAY", "T:STAT", "T:INV", "T:BIZ"], guide_of(ir), files, menu, [PAYPAIR, inv_pair("03")],
             {"db": {"tables": [table("ELDER_STAT", ("APPL_ID", "BIZ_CD", "AGE", "STAT_CD"), keys=("APPL_ID", "BIZ_CD")),
                                table()]}})
    d["profile"]["business_keys"] = ["T:BIZ"]
    return d, rename(exp, {"B": names[3]}) + [irc.E("code:T:STAT=03@INVESTIGATE", "코드 단독")]


# ---------------------------------------------------------------- 4단계: 증명 동치 병합(§9.8)

def merge_case(ir, exp, wheres, terms=("T:AGE", "T:PAY"), tables=()):
    """결정 화면 여러 개(PayA, PayB, …), 각자 `UPDATE … SET PAY_YN = 'Y' WHERE APPL_ID = #{applId} AND where`, 병합 검사만."""
    parts = [screen_app(f"Pay{chr(65 + i)}", f"/elder/pay{i}.do", "decide", jcall(f"Pay{chr(65 + i)}.decide"), "DECIDE",
                        f"Pay{chr(65 + i)}", [("update", "decide", f"{PAY_Y} AND {w}")]) for i, w in enumerate(wheres)]
    files, menu, names = merge(*parts)
    extra = {k: ir[k] for k in ("config", "checks") if k in ir}
    if tables:
        extra["db"] = {"tables": list(tables)}
    d = case(list(terms), guide_of(ir), files, menu, [PAYPAIR], extra)
    d["profile"]["row_binding"]["member_tables"] = [MEMBERS]
    # 규칙 ID: 코드 규칙은 진입점 이름 순서로 code.1, code.2, …
    ids = {f"c{i + 1}": f"code.{i + 1}" for i in range(len(wheres))}
    return d, [dict(e, notes=[",".join(ids.get(x, x) for x in n.split(",")) for n in e["notes"]]) if e.get("notes")
               else e for e in exp]


def c47():
    """두 화면이 같은 글자 조건 `GBN = '1'`을 서로 다른 테이블(GBN_A·GBN_B)의 신청자 행에서 읽음 → 출처(테이블 열)가 달라
    다른 원자, 합치지 않음."""
    ir, exp = irc.c47()
    return merge_case(ir, exp, [f"AGE &gt;= 65 AND EXISTS (SELECT 1 FROM {t} G WHERE G.APPL_ID = {OUTER} AND G.GBN = '1')"
                                for t in ("GBN_A", "GBN_B")],
                      tables=[table("GBN_A", ("APPL_ID", "GBN")), table("GBN_B", ("APPL_ID", "GBN"))])


def c70():
    """두 화면이 같은 테이블 신청자 행의 용어 아닌 열 `FLAG = 'Y'`를 다른 문장·다른 순서로 검사 → 출처와 행 결속이 같아
    같은 원자, 합침."""
    ir, exp = irc.c70()
    return merge_case(ir, exp, ["AGE &gt;= 65 AND FLAG = 'Y'", "FLAG = 'Y' AND AGE &gt;= 65"],
                      tables=[table(cols=APPL_COLS + ("FLAG",))])


def c85():
    """두 화면이 가구원 테이블의 같은 열 FLAG를 읽되 한쪽은 본인 행, 다른 쪽은 배우자 행 → 행 결속이 달라 합치지 않음."""
    ir, exp = irc.c85()
    return merge_case(ir, exp, [f"AGE &gt;= 65 AND {mem([c, 'FLAG = ' + chr(39) + 'Y' + chr(39)])}"
                                for c in ("REL_CD = '0'", "REL_CD = '1'")])


def c108m():
    """108의 병합 변형: `EXISTS(배우자 ∧ 나이 < 65)`와 `NOT EXISTS(배우자 ∧ 나이 ≥ 65)`는 다른 식(배우자 없는 가구) → 합치지 않음."""
    irs, exps = irc.c108()
    return merge_case(irs[2], exps[2], [mem(["REL_CD = '1'", "AGE &lt; 65"]), mem(["REL_CD = '1'", "AGE &gt;= 65"], neg=True)])


def c112m():
    """112의 병합 변형: 구성원 정의 없는 EXISTS(구성원 정의 다름 원자)와 구성원 정의 있는 EXISTS(any 술어) → 합치지 않음."""
    irs, exps = irc.c112()
    return merge_case(irs[1], exps[1], [mem(["AGE &gt;= 65"], live=False), mem(["AGE &gt;= 65"])])


def c108_all():
    ds, es = c108()
    d, e = c108m()
    return ds + [d], es + [e]


def c112_all():
    d0, e0 = c112()
    d1, e1 = c112m()
    return [d0, d1], [e0, e1]


CASE_FNS = {1: c1, 4: c4, 11: c11, 18: c18, 20: c20, 24: c24, 79: c79, 80: c80,
            32: c32, 33: c33, 46: c46, 60: c60, 61: c61, 67: c67, 89: c89, 118: c118, 128: c128, 130: c130,
            94: c94, 105: c105, 124: c124, 132: c132,
            81: c81, 84: c84, 100: c100, 101: c101, 108: c108_all, 112: c112_all, 114: c114, 127: c127, 116: c116,
            47: c47, 70: c70, 85: c85}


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
