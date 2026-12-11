"""코드 연결 층 사례(설계도 §18 M3, 층 `code`, 형식 `code-link-1`)의 입력과 정답을 만드는 원본.

입력: 합성 소스 최상위들(`roots` {이름: {경로: 글}}; 이름 ""은 하나뿐인 최상위), framework로 다룰 최상위
(`frameworks` {이름: "artifactId@버전"}), 탐침(`probes`: 간선 [출발, 도착], 도달 [출발, 도착]).
정답: 탐침마다 있어야 할 간선의 종류(없어야 하면 None)와 도달 여부, 남아야 할 장부 전체. 정답은 소스를 읽고 손으로 정했다
(연결기를 돌려 얻은 값을 베끼지 않는다). 고친 뒤에는 `python3 -m tests.corpus.code_cases`로 사례 JSON을 다시 쓴다.
"""
from __future__ import annotations

import json
from pathlib import Path

HERE = Path(__file__).resolve().parent
CASES = HERE / "cases"


def _screen(sub, action, btn, handler):
    return f"""<cl:screen xmlns:cl="urn:welfare-audit:fixture:clx">
  <cl:submission id="{sub}" action="{action}" mediaType="application/json"/>
  <cl:button id="{btn}" value="저장">
    <cl:listener name="click" handler="{handler}"/>
  </cl:button>
</cl:screen>
"""


def _script(handler, sub):
    return f"""function {handler}(e) {{
    app.lookup("{sub}").send();
}}
"""


def _ctrl(pkg, cls, url, call):
    return f"""package {pkg};

import java.util.Map;
import org.springframework.beans.factory.annotation.Autowired;
import org.springframework.stereotype.Controller;
import org.springframework.web.bind.annotation.RequestMapping;
import com.x.common.svc.EligibilityService;

@Controller
public class {cls} {{
    @Autowired
    private EligibilityService eligibilityService;

    @RequestMapping("{url}")
    public Object save(Map<String, Object> p) {{
        return {call};
    }}
}}
"""


SVC = """package com.x.common.svc;

import java.util.Map;

public interface EligibilityService {
    Object check(Map<String, Object> p);

    Object check(Map<String, Object> p, String kind);
}
"""

IMPL = """package com.x.common.svc.impl;

import java.util.Map;
import org.springframework.stereotype.Service;
import com.x.common.svc.EligibilityService;
import com.x.common.dao.CommonDao;

@Service
public class EligibilityServiceImpl implements EligibilityService {
    private CommonDao commonDao;

    public Object check(Map<String, Object> p) {
        Object row = commonDao.selectOne("Elig.find", p);
        return row;
    }

    public Object check(Map<String, Object> p, String kind) {
        commonDao.selectOne("Elig.findKind", p);
        commonDao.selectList("Elig.list", p);
        return check(p);
    }
}
"""

DAO = """package com.x.common.dao;

public class CommonDao {
    public Object selectOne(String id, Object p) {
        return null;
    }

    public java.util.List<Object> selectList(String id, Object p) {
        return null;
    }
}
"""

NAMESAKE = """package com.x.other;

import java.util.Map;
import com.x.common.dao.CommonDao;

public class EligibilityService {
    private CommonDao commonDao;

    public Object check(Map<String, Object> p) {
        return commonDao.selectOne("Other.find", p);
    }
}
"""

ELIG_XML = """<?xml version="1.0" encoding="UTF-8"?>
<mapper namespace="Elig">
  <select id="find" resultType="map">SELECT AGE FROM T_ELIG WHERE APPL_ID = #{applId}</select>
  <select id="findKind" resultType="map">SELECT AGE FROM T_ELIG WHERE KIND = #{kind}</select>
  <select id="list" resultType="map">SELECT AGE FROM T_ELIG</select>
</mapper>
"""

OTHER_XML = """<?xml version="1.0" encoding="UTF-8"?>
<mapper namespace="Other">
  <select id="find" resultType="map">SELECT 1 FROM T_OTHER</select>
</mapper>
"""

J = "java:main:"


def case16():
    roots = {"": {
        "ui/a/ScrA.clx": _screen("subSave", "/a/save.do", "btnSave", "onSave"),
        "ui/a/ScrA.js": _script("onSave", "subSave"),
        "ui/b/ScrB.clx": _screen("subSave", "/b/save.do", "btnSave", "onSave"),
        "ui/b/ScrB.js": _script("onSave", "subSave"),
        "src/com/x/a/web/ACtrl.java": _ctrl("com.x.a.web", "ACtrl", "/a/save.do", "eligibilityService.check(p)"),
        "src/com/x/b/web/BCtrl.java": _ctrl("com.x.b.web", "BCtrl", "/b/save.do", 'eligibilityService.check(p, "B")'),
        "src/com/x/common/svc/EligibilityService.java": SVC,
        "src/com/x/common/svc/impl/EligibilityServiceImpl.java": IMPL,
        "src/com/x/common/dao/CommonDao.java": DAO,
        "src/com/x/other/EligibilityService.java": NAMESAKE,
        "res/mapper/Elig.xml": ELIG_XML,
        "res/mapper/Other.xml": OTHER_XML,
    }}
    svc = J + "com.x.common.svc.EligibilityService"
    impl = J + "com.x.common.svc.impl.EligibilityServiceImpl"
    a_save, b_save = J + "com.x.a.web.ACtrl.save(1)", J + "com.x.b.web.BCtrl.save(1)"
    ev_a, ev_b = "event:main:ui/a/ScrA#btnSave.click", "event:main:ui/b/ScrB#btnSave.click"
    sub_a, sub_b = "sub:main:ui/a/ScrA#subSave", "sub:main:ui/b/ScrB#subSave"
    fn_a, fn_b = "js:main:ui/a/ScrA.js#onSave", "js:main:ui/b/ScrB.js#onSave"
    edges = [
        ([ev_a, fn_a], ["handler"]),
        ([fn_a, sub_a], ["submission_ref"]),
        ([fn_a, sub_b], None),                       # 같은 서브미션 ID라도 다른 화면 것은 잇지 않는다
        ([fn_b, sub_b], ["submission_ref"]),
        ([sub_a, "url:main:/a/save"], ["action"]),
        ([sub_b, "url:main:/b/save"], ["action"]),
        (["url:main:/a/save", a_save], ["mapping"]),
        ([a_save, svc + ".check(1)"], ["call"]),     # 오버로드: 인자 수로
        ([a_save, svc + ".check(2)"], None),
        ([b_save, svc + ".check(2)"], ["call"]),
        ([a_save, J + "com.x.other.EligibilityService.check(1)"], None),   # 같은 이름 다른 패키지
        ([svc + ".check(1)", impl + ".check(1)"], ["override"]),
        ([svc + ".check(2)", impl + ".check(2)"], ["override"]),
        ([impl + ".check(2)", impl + ".check(1)"], ["call"]),
        ([impl + ".check(1)", "sql:main:Elig.find"], ["dao_call"]),          # selectOne 위치 0: 3번 맞아 배움
        ([impl + ".check(2)", "sql:main:Elig.list"], ["statement_literal"]),  # selectList는 한 번뿐: 배우지 않음
        ([impl + ".check(1)", J + "com.x.common.dao.CommonDao.selectOne(2)"], ["call"]),
    ]
    reach = [
        ([ev_a, "sql:main:Elig.find"], True),
        ([ev_a, "sql:main:Elig.list"], False),
        ([ev_b, "sql:main:Elig.list"], True),
        ([ev_b, "sql:main:Elig.find"], True),
        ([ev_a, "sql:main:Other.find"], False),
        ([ev_b, "sql:main:Other.find"], False),
        ([ev_a, "url:main:/b/save"], False),
    ]
    inp = {"format": "code-link-1", "roots": roots, "frameworks": {},
           "probes": {"edges": [e for e, _ in edges], "reach": [r for r, _ in reach]}}
    exp = {"verdict": "linked", "warnings": [], "value": {
        "edges": {f"{a} -> {b}": v for (a, b), v in edges},
        "reach": {f"{a} -> {b}": v for (a, b), v in reach},
        "gaps": []}}
    return inp, exp


APP_CTRL = """package com.x.app.web;

import java.util.Map;
import org.springframework.stereotype.Controller;
import org.springframework.web.bind.annotation.RequestMapping;
import com.x.fw.base.BaseController;

@Controller
public class AgeCtrl extends BaseController {
    @RequestMapping("/age/check.do")
    public Object check(Map<String, Object> p) {
        int age = calcAge(p);
        return ageRule.judge(p, age);
    }
}
"""

FW_BASE = """package com.x.fw.base;

import java.util.Map;
import org.springframework.beans.factory.annotation.Autowired;
import com.x.fw.rule.AgeRule;

public abstract class BaseController {
    @Autowired
    protected AgeRule ageRule;

    protected int calcAge(Map<String, Object> p) {
        return Integer.parseInt(String.valueOf(p.get("age")));
    }
}
"""

FW_RULE = """package com.x.fw.rule;

import java.util.Map;

public interface AgeRule {
    Object judge(Map<String, Object> p, int age);
}
"""

FW_IMPL = """package com.x.fw.rule;

import java.util.Map;
import org.springframework.stereotype.Component;

@Component
public class DefaultAgeRule implements AgeRule {
    private AgeMapper ageMapper;

    public Object judge(Map<String, Object> p, int age) {
        return ageMapper.findLimit(p);
    }
}
"""

FW_MAPPER = """package com.x.fw.rule;

import java.util.Map;

public interface AgeMapper {
    Object findLimit(Map<String, Object> p);
}
"""

FW_XML = """<?xml version="1.0" encoding="UTF-8"?>
<mapper namespace="com.x.fw.rule.AgeMapper">
  <select id="findLimit" resultType="map">SELECT LIMIT_AGE FROM T_AGE_RULE WHERE YEAR = #{year}</select>
</mapper>
"""


def case17():
    app = {"src/com/x/app/web/AgeCtrl.java": APP_CTRL}
    fw = {"src/com/x/fw/base/BaseController.java": FW_BASE, "src/com/x/fw/rule/AgeRule.java": FW_RULE,
          "src/com/x/fw/rule/DefaultAgeRule.java": FW_IMPL, "src/com/x/fw/rule/AgeMapper.java": FW_MAPPER,
          "res/mapper/AgeMapper.xml": FW_XML}
    F = "fw:ssis-framework@1.0.0:"
    ctrl = "java:app:com.x.app.web.AgeCtrl.check(1)"
    stmt = "sql:fw:com.x.fw.rule.AgeMapper.findLimit"
    edges = [
        (["url:app:/age/check", ctrl], ["mapping"]),
        ([ctrl, F + "com.x.fw.base.BaseController.calcAge(1)"], ["call"]),     # 물려받은 메서드
        ([ctrl, F + "com.x.fw.rule.AgeRule.judge(2)"], ["call"]),              # 물려받은 필드의 형식
        ([F + "com.x.fw.rule.AgeRule.judge(2)", F + "com.x.fw.rule.DefaultAgeRule.judge(2)"], ["override"]),
        ([F + "com.x.fw.rule.DefaultAgeRule.judge(2)", F + "com.x.fw.rule.AgeMapper.findLimit(1)"], ["call"]),
        ([F + "com.x.fw.rule.AgeMapper.findLimit(1)", stmt], ["mapper_interface"]),
    ]
    reach = [(["url:app:/age/check", stmt], True)]
    v1 = {"format": "code-link-1", "roots": {"app": app, "fw": fw}, "frameworks": {"fw": "ssis-framework@1.0.0"},
          "probes": {"edges": [e for e, _ in edges], "reach": [r for r, _ in reach]}}
    e1 = {"verdict": "linked", "warnings": [], "value": {
        "edges": {f"{a} -> {b}": v for (a, b), v in edges},
        "reach": {f"{a} -> {b}": v for (a, b), v in reach}, "gaps": []}}
    # 변형 2: framework 소스가 없다 → 없는 소스로 들어가는 호출을 장부에 남기고, 잇지 않는다(이름으로 추측하지 않음)
    edges2 = [(["url:app:/age/check", ctrl], ["mapping"]),
              ([ctrl, F + "com.x.fw.base.BaseController.calcAge(1)"], None)]
    reach2 = [(["url:app:/age/check", stmt], False)]
    v2 = {"format": "code-link-1", "roots": {"app": app}, "frameworks": {},
          "probes": {"edges": [e for e, _ in edges2], "reach": [r for r, _ in reach2]}}
    e2 = {"verdict": "linked", "warnings": [], "value": {
        "edges": {f"{a} -> {b}": v for (a, b), v in edges2},
        "reach": {f"{a} -> {b}": v for (a, b), v in reach2},
        "gaps": ["call_into_missing_source com.x.fw.base.BaseController#ageRule.judge/2",
                 "call_into_missing_source com.x.fw.base.BaseController#calcAge/1",
                 "type_without_source com.x.fw.base.BaseController"]}}
    return [v1, v2], [[e1], [e2]]


CASE_FNS = {16: case16, 17: case17}


def build(n):
    return CASE_FNS[n]()


def write():
    for n in sorted(CASE_FNS):
        p = CASES / f"{n:03d}.json"
        c = json.loads(p.read_text(encoding="utf-8"))
        inp, exp = build(n)
        c["layers"]["code"] = {"stage": "M3", "input": inp, "expect": exp}
        p.write_text(json.dumps(c, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")


if __name__ == "__main__":
    write()
