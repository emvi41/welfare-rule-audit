"""합성 소스 생성기(설계도 §18 M2 규모 실측용). 이름·구조는 모두 합성이고 사내 소스를 본뜨지 않는다.

업무 단위 하나 = 화면(.clx)·화면 스크립트(.js)·컨트롤러·서비스·VO(.java)·매퍼(.xml) 6개 파일.
크기는 실제 업무 소스에 흔한 수준(서비스 수백 줄, VO 수십 필드)으로 둔다. 일부는 CP949·CRLF로 저장하고,
깨진 파일 하나를 둬 오류 장부를 거치게 한다.

    python -X utf8 -m tests.scale.synth <폴더> <업무 단위 수> [씨앗]
"""
from __future__ import annotations

import random
import sys
from pathlib import Path

FIELDS = ["applId", "age", "incomeAmt", "propertyAmt", "hhldCnt", "payYn", "invStat", "bizCd", "yearCd", "rgnCd",
          "dsblYn", "sngPrntYn", "applDt", "decideDt", "stopRsnCd", "bankCd", "acntNo", "addrCd", "telNo", "remark"]


def _col(f):
    return "".join("_" + c if c.isupper() else c.upper() for c in f)


def clx(u, n_btn):
    btns = "\n".join(f"""  <cl:button id="btn{u}{i}" value="처리{i}">
    <cl:listener name="click" handler="on{u}Btn{i}Click"/>
  </cl:button>""" for i in range(n_btn))
    subs = "\n".join(f"""  <cl:submission id="sub{u}{i}" action="/{u.lower()}/op{i}.do" mediaType="application/json">
    <cl:requestData dataid="dm{u}"/>
  </cl:submission>""" for i in range(n_btn))
    cols = "\n".join(f'    <cl:column name="{f}"/>' for f in FIELDS)
    grid = "\n".join(f'    <cl:gridColumn colIndex="{i}" width="100" text="{f}"/>' for i, f in enumerate(FIELDS))
    return f"""<cl:screen xmlns:cl="urn:welfare-audit:fixture:clx">
  <cl:dataMap id="dm{u}">
{cols}
  </cl:dataMap>
  <cl:dataSet id="ds{u}List">
{cols}
  </cl:dataSet>
{subs}
  <cl:grid id="grd{u}">
{grid}
  </cl:grid>
{btns}
</cl:screen>
"""


def js(u, n_btn, rnd):
    out = []
    for i in range(n_btn):
        lim = rnd.choice([18, 19, 60, 65, 70])
        out.append(f"""function on{u}Btn{i}Click(e) {{
    var dm = app.lookup("dm{u}");
    if (dm.getValue("age") < {lim}) {{
        app.alert("대상 아님");
        return;
    }}
    if (dm.getValue("payYn") == "Y" && dm.getValue("invStat") != "09") {{
        app.lookup("sub{u}{i}").send();
    }} else {{
        app.lookup("sub{u}{i}").send();
    }}
}}
""")
    return "\n".join(out)


def controller(u, pkg, n_btn):
    ms = "\n".join(f"""    @RequestMapping("/{u.lower()}/op{i}.do")
    public Map<String, Object> op{i}(@RequestBody Map<String, Object> param) {{
        Map<String, Object> result = new HashMap<>();
        result.put("rows", service.op{i}(param));
        return result;
    }}
""" for i in range(n_btn))
    return f"""package {pkg}.web;

import java.util.HashMap;
import java.util.Map;
import {pkg}.service.{u}Service;

@Controller
public class {u}Controller {{
    @Autowired
    private {u}Service service;

{ms}}}
"""


def service(u, pkg, n_btn, rnd):
    ms = []
    for i in range(n_btn):
        a, b = rnd.choice([(65, 70), (60, 65), (18, 30)])
        kind = rnd.choice(["update", "insert", "update", "delete"])
        ms.append(f"""    public Object op{i}(Map<String, Object> param) {{
        int age = Integer.parseInt(String.valueOf(param.get("age")));
        long income = Long.parseLong(String.valueOf(param.get("incomeAmt")));
        String pay = (String) param.get("payYn");
        if (age < {a}) {{
            throw new IllegalArgumentException("연령 미달");
        }}
        if ("Y".equals(pay) && income <= {rnd.randint(1, 9) * 100000}L) {{
            param.put("stopRsnCd", "01");
        }} else if (age >= {b}) {{
            param.put("stopRsnCd", "02");
        }}
        for (int k = 0; k < 3; k++) {{
            if (k == 2 && "N".equals(param.get("dsblYn"))) {{
                break;
            }}
        }}
        Object row = commonDao.selectOne("{u}Mapper.find{i}", param);
        if (row == null) {{
            return commonDao.{kind}("{u}Mapper.{kind}{i}", param);
        }}
        return commonDao.selectList("{u}Mapper.list{i}", param);
    }}
""")
    helpers = "\n".join(f"""    private boolean check{j}(Map<String, Object> p) {{
        Object v = p.get("{rnd.choice(FIELDS)}");
        return v != null && !"".equals(v) && String.valueOf(v).length() > {j};
    }}
""" for j in range(4))
    return f"""package {pkg}.service;

import java.util.Map;

/**
 * {u} 업무 서비스(합성).
 */
@Service
public class {u}Service {{
    @Autowired
    private CommonDao commonDao;

{chr(10).join(ms)}
{helpers}}}
"""


def vo(u, pkg):
    fs = "\n".join(f"    private String {f};" for f in FIELDS)
    gs = "\n".join(f"""    public String get{f[0].upper() + f[1:]}() {{
        return {f};
    }}

    public void set{f[0].upper() + f[1:]}(String {f}) {{
        this.{f} = {f};
    }}
""" for f in FIELDS)
    return f"""package {pkg}.vo;

public class {u}VO {{
{fs}

{gs}}}
"""


def mapper(u, n_btn, rnd):
    cols = ", ".join(_col(f) for f in FIELDS)
    tbl = f"T_{u.upper()}"
    st = []
    for i in range(n_btn):
        st.append(f"""  <select id="find{i}" resultType="map">
    SELECT <include refid="cols"/> FROM {tbl}
    WHERE APPL_ID = #{{applId}}
      AND AGE >= {rnd.choice([60, 65, 70])}
    <if test="yearCd != null">
      AND YEAR_CD = #{{yearCd}}
    </if>
  </select>
  <select id="list{i}" resultType="map">
    SELECT <include refid="cols"/> FROM {tbl} A
    WHERE A.BIZ_CD = #{{bizCd}} AND NVL(A.PAY_YN, 'N') = 'Y' AND A.INCOME_AMT &lt;= #{{incomeAmt}}
    ORDER BY A.APPL_ID
  </select>
  <update id="update{i}">
    UPDATE {tbl} SET PAY_YN = 'Y', DECIDE_DT = SYSDATE WHERE APPL_ID = #{{applId}} AND INV_STAT = 'Y'
  </update>
  <insert id="insert{i}">
    INSERT INTO {tbl} (APPL_ID, PAY_YN, INV_STAT) VALUES (#{{applId}}, 'N', '01')
  </insert>
  <delete id="delete{i}">
    DELETE FROM {tbl} WHERE APPL_ID = #{{applId}} AND PAY_YN = 'N'
  </delete>""")
    body = "\n".join(st)
    return f"""<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE mapper PUBLIC "-//mybatis.org//DTD Mapper 3.0//EN" "http://mybatis.org/dtd/mybatis-3-mapper.dtd">
<mapper namespace="{u}Mapper">
  <sql id="cols">{cols}</sql>
{body}
</mapper>
"""


def generate(root, units: int, seed: int = 0) -> int:
    """업무 단위 units개(파일 6×units, 깨진 파일 1개 더). 만든 파일 수를 돌려준다."""
    root = Path(root)
    rnd = random.Random(seed)
    n = 0
    for k in range(units):
        u = f"Biz{k:05d}"
        mod = f"m{k // 500:03d}"
        pkg = f"org.example.app.{mod}"
        nb = rnd.randint(1, 3)
        jroot = root / "src/main/java/org/example/app" / mod
        files = {
            root / "ui" / mod / f"{u}.clx": clx(u, nb),
            root / "ui" / mod / f"{u}.js": js(u, nb, rnd),
            jroot / "web" / f"{u}Controller.java": controller(u, pkg, nb),
            jroot / "service" / f"{u}Service.java": service(u, pkg, nb, rnd),
            jroot / "vo" / f"{u}VO.java": vo(u, pkg),
            root / "src/main/resources/mapper" / mod / f"{u}Mapper.xml": mapper(u, nb, rnd),
        }
        cp949 = k % 20 == 3
        crlf = k % 7 == 0
        for p, text in files.items():
            p.parent.mkdir(parents=True, exist_ok=True)
            if crlf:
                text = text.replace("\n", "\r\n")
            enc = "cp949" if cp949 and p.suffix in (".java", ".js") else "utf-8"
            p.write_bytes(text.encode(enc))
            n += 1
    if units >= 3:
        p = root / "src/main/java/org/example/app/Broken.java"
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_bytes(b"class Broken { // \x80\xff\xfe\x81 }\n")
        n += 1
    return n


if __name__ == "__main__":
    print(generate(sys.argv[1], int(sys.argv[2]), int(sys.argv[3]) if len(sys.argv) > 3 else 0))
