"""Code atom regressions from the review of 39f41d8 (C2, M3): what the scanner reads from Java, mapper XML,
PL/SQL and batch XML, and that the facts it records let a rule cite them."""
from __future__ import annotations

import json
import shutil
import sys
import tempfile
import unittest
from pathlib import Path

KIT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(KIT))

from rulekit import api, codeatoms, rules, store  # noqa: E402

JAVA = """package a;
import java.math.BigDecimal;
import java.math.RoundingMode;
public class Calc {
    public static final long LIMIT_WON = 3044848L;
    private static final java.util.List<String> CODES = java.util.Arrays.asList("01", "02");
    private static final String[] GRADES = {"A", "B"};
    public boolean check(long income, String code, String grade, BigDecimal amt, BigDecimal rate) {
        if (income <= LIMIT_WON) { return true; }
        if (CODES.contains(code)) { return true; }
        if ("A".equalsIgnoreCase(grade)) { return true; }
        if (org.apache.commons.lang3.StringUtils.equals(code, "09")) { return true; }
        BigDecimal pay = amt.multiply(rate).setScale(0, RoundingMode.DOWN);
        return pay.compareTo(BigDecimal.ZERO) > 0;
    }
}
"""
# '한글 주석' in EUC-KR: the file must be read, not dropped as broken UTF-8
KOR = b"package a;\npublic class Kor {\n  // \xc7\xd1\xb1\xdb \xc1\xd6\xbc\xae\n  public boolean f(int age) { return age >= 65; }\n}\n"
MAPPER = """<?xml version="1.0" encoding="UTF-8"?>
<mapper namespace="a.IncomeMapper">
  <select id="find" resultType="map">
    select limit_won from income_limit
    <where>
      <if test="size != null">and household_size = #{size}</if>
      <if test="from != null">and valid_from &lt;= #{from}</if>
    </where>
  </select>
  <select id="lonely" resultType="map">
    SELECT X FROM INCOME_LIMIT WHERE LIMIT_WON &gt; 100
  </select>
</mapper>
"""
PLSQL = """CREATE OR REPLACE PACKAGE BODY PKG_INCOME AS
  PROCEDURE CALC(P_ID IN NUMBER) IS
    V NUMBER;
  BEGIN
    IF P_ID > 1 THEN NULL; END IF;
    IF P_ID >= 100 THEN
      SELECT COUNT(*) INTO V FROM INCOME_LIMIT WHERE NOTE = 'a;b' AND HOUSEHOLD_SIZE < 5;
    END IF;
    UPDATE INCOME_LIMIT SET LIMIT_WON = LIMIT_WON * 1.1
     WHERE HOUSEHOLD_SIZE IN (SELECT S FROM SIZES WHERE S > 7);
  EXCEPTION WHEN NO_DATA_FOUND THEN NULL;
  END;
END PKG_INCOME;
/
"""
BATCH = """<?xml version="1.0" encoding="UTF-8"?>
<beans xmlns="http://www.springframework.org/schema/beans" xmlns:batch="http://www.springframework.org/schema/batch">
  <batch:job id="incomeJob"><batch:step id="s1"><batch:tasklet ref="calcTasklet"/></batch:step></batch:job>
</beans>
"""


class CodeAtomTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = Path(tempfile.mkdtemp(prefix="rkc-"))
        src = cls.tmp / "src"
        for rel, data in {"server/Calc.java": JAVA, "server/Kor.java": KOR, "mappers/M.xml": MAPPER,
                          "db/PKG_INCOME.pkb": PLSQL, "batch/job.xml": BATCH}.items():
            p = src / rel
            p.parent.mkdir(parents=True, exist_ok=True)
            p.write_bytes(data if isinstance(data, bytes) else data.encode("utf-8"))
        cls.work = cls.tmp / "work"
        cls.work.mkdir()
        cls.scan = api.code_scan(cls.work, src)
        cls.atoms = store.read_jsonl(store.path(cls.work, "code_atoms"))
        cls.graph = store.read_json(store.path(cls.work, "code_graph"))

    @classmethod
    def tearDownClass(cls):
        shutil.rmtree(cls.tmp, ignore_errors=True)

    def atom(self, text_part, owner=None):
        found = [a for a in self.atoms if text_part in a["text"] and (owner is None or a["owner"] == owner)]
        self.assertEqual(len(found), 1, [a["text"] for a in self.atoms])
        return found[0]

    def test_every_file_is_read_including_euc_kr(self):
        self.assertEqual((self.scan["files"], self.scan["errors"]), (5, 0))
        self.assertEqual(self.scan["encodings"], {"cp949": 1})
        self.assertEqual(self.atom("age >= 65")["op"], ">=")

    def test_constants_reach_the_atoms_that_name_them(self):
        self.assertEqual(self.atom("income <= LIMIT_WON")["constants"], {"LIMIT_WON": "3044848"})
        self.assertEqual(self.atom("CODES.contains")["constants"], {"CODES": ["01", "02"]})

    def test_equals_forms_compare_the_two_values(self):
        a = self.atom("equalsIgnoreCase")
        self.assertEqual((a["op"], a["left"], a["right"], a.get("ignore_case")), ("==", '"A"', "grade", True))
        b = self.atom("StringUtils.equals")
        self.assertEqual((b["left"], b["right"]), ("code", '"09"'))
        c = self.atom("CODES.contains")
        self.assertEqual((c["op"], c["left"], c["right"]), ("contains", "code", "CODES"))

    def test_bigdecimal_chain_is_one_computation(self):
        self.assertEqual(self.atom("setScale")["kind"], "compute")
        self.assertEqual(self.atom("compareTo")["op"], ">")

    def test_a_rule_can_cite_a_constant_list(self):
        cited = [self.atom("CODES.contains")]
        ref = {"code_atom": cited[0]["id"], "code_side": "left", "code_branch": "then"}
        src = {"atoms": [cited[0]["id"]]}
        ok = {"atoms": [{"item": "STD:T009", "op": "in", "value": ["01", "02"], **ref}], "source": src}
        self.assertEqual(rules.code_atom_problems(ok, cited), [])
        bad = {"atoms": [{"item": "STD:T009", "op": "in", "value": ["01", "03"], **ref}], "source": src}
        self.assertTrue(rules.code_atom_problems(bad, cited))

    def test_mapper_dynamic_where_lower_case_and_namespace(self):
        self.assertIn("sql:a.IncomeMapper.find", self.graph["nodes"])
        a = self.atom("household_size = #{size}")
        self.assertEqual((a["kind"], a["op"], a["owner"]), ("sql_predicate", "=", "sql:a.IncomeMapper.find"))
        self.assertTrue(self.atom("size != null")["technical"])
        self.assertIn("LIMIT_WON", codeatoms.sql_facts("select limit_won from income_limit")["columns"])

    def test_plsql_conditions_and_statements_end_where_they_end(self):
        owner = "plsql:PKG_INCOME.CALC"
        texts = sorted(a["text"] for a in self.atoms if a["owner"] == owner)
        self.assertEqual(texts, sorted(["P_ID > 1", "P_ID >= 100", "NOTE = 'a;b'", "HOUSEHOLD_SIZE < 5",
                                        "HOUSEHOLD_SIZE IN (SELECT S FROM SIZES WHERE S > 7)", "S > 7"]))
        self.assertEqual(self.atom("HOUSEHOLD_SIZE < 5", owner)["literals"], ["5"])

    def test_sub_query_clause_is_its_own(self):
        self.assertEqual(codeatoms._clauses(
            "SELECT A FROM T WHERE T.Y IN (SELECT Y FROM U WHERE U.K > 7) AND T.Z = 1 ORDER BY A"),
            ["T.Y IN (SELECT Y FROM U WHERE U.K > 7)", "T.Z = 1", "U.K > 7"])
        self.assertEqual(codeatoms._clauses("select a from t left join u on t.id = u.id where t.x >= 3"),
                         ["t.id = u.id", "t.x >= 3"])

    def test_batch_job_is_an_entry_and_unreached_sql_stays_in_scope(self):
        self.assertEqual(self.scan["entries"]["batch_job"], 1)
        tid = api.terms_add(self.work, "생계급여 선정기준액", physical=["LIMIT_WON"])["id"]
        res = api.code_scope(self.work, terms=[tid])
        lonely = self.atom("LIMIT_WON > 100")
        self.assertIn("sql:a.IncomeMapper.lonely", res["traced_entries"])  # nothing calls it: its own entry
        scope = store.read_json(store.path(self.work, "code_scope"))
        self.assertIn(lonely["id"], scope["in_scope_atoms"])


COMMON = """<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE mapper PUBLIC "-//mybatis.org//DTD Mapper 3.0//EN"
  "http://mybatis.org/dtd/mybatis-3-mapper.dtd">
<mapper namespace="c.Common">
  <sql id="yearCond">AND BASE_YEAR = #{year}</sql>
  <sql id="sizeCond">AND HOUSEHOLD_SIZE = #{${sizeParam}} <include refid="yearCond"/></sql>
  <sql id="loopA"><include refid="loopB"/></sql>
  <sql id="loopB"><include refid="loopA"/></sql>
</mapper>
"""
INC = """<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE mapper PUBLIC "-//mybatis.org//DTD Mapper 3.0//EN"
  "http://mybatis.org/dtd/mybatis-3-mapper.dtd">
<mapper namespace="a.Inc">
  <sql id="cols">LIMIT_WON</sql>
  <sql id="alias">${t}.LIMIT_WON &lt;= #{income}</sql>
  <select id="local" resultType="long">
    SELECT <include refid="cols"/> FROM INCOME_LIMIT L WHERE 1 = 1
    AND <include refid="alias"><property name="t" value="L"/></include>
  </select>
  <select id="cross" resultType="long">
    SELECT LIMIT_WON FROM INCOME_LIMIT WHERE LIMIT_WON &gt; 0
    <include refid="c.Common.sizeCond"><property name="sizeParam" value="hhSize"/></include>
  </select>
  <select id="missing">SELECT A FROM T WHERE A = 1 <include refid="z.Nowhere.cond"/></select>
  <select id="cycle">SELECT A FROM T WHERE A = 2 <include refid="c.Common.loopA"/></select>
</mapper>
"""


class IncludeTest(unittest.TestCase):
    """Re-review K4: <sql>+<include refid> inline, across namespaces, nested, with <property> values."""

    @classmethod
    def setUpClass(cls):
        cls.tmp = Path(tempfile.mkdtemp(prefix="rki-"))
        src = cls.tmp / "src"
        for rel, data in {"m/Inc.xml": INC, "m/Common.xml": COMMON}.items():
            p = src / rel
            p.parent.mkdir(parents=True, exist_ok=True)
            p.write_text(data, encoding="utf-8")
        cls.work = cls.tmp / "work"
        cls.work.mkdir()
        cls.scan = api.code_scan(cls.work, src)
        cls.atoms = store.read_jsonl(store.path(cls.work, "code_atoms"))
        cls.graph = store.read_json(store.path(cls.work, "code_graph"))

    @classmethod
    def tearDownClass(cls):
        shutil.rmtree(cls.tmp, ignore_errors=True)

    def texts(self, owner):
        return sorted(a["text"] for a in self.atoms if a["owner"] == owner)

    def test_local_include_with_property(self):
        self.assertIn("L.LIMIT_WON <= #{income}", self.texts("sql:a.Inc.local"))
        self.assertIn("LIMIT_WON", self.graph["nodes"]["sql:a.Inc.local"]["columns"])

    def test_other_namespace_and_nested_include(self):
        t = self.texts("sql:a.Inc.cross")
        self.assertIn("HOUSEHOLD_SIZE = #{hhSize}", t)  # ${sizeParam} from the include's <property>
        self.assertIn("BASE_YEAR = #{year}", t)  # yearCond inside sizeCond, resolved in its own namespace

    def test_include_edges_and_unresolved(self):
        inc = {(e["from"], e["to"]) for e in self.graph["edges"] if e["via"] == "include"}
        self.assertLessEqual({("sql:a.Inc.cross", "sql:c.Common.sizeCond"),
                              ("sql:a.Inc.cross", "sql:c.Common.yearCond"),
                              ("sql:a.Inc.local", "sql:a.Inc.alias")}, inc)
        self.assertIn("z.Nowhere.cond", self.scan["unresolved_includes"])
        self.assertIn("c.Common.loopA", self.scan["unresolved_includes"])  # a cycle stops, listed
        self.assertEqual(self.texts("sql:a.Inc.cycle"), ["A = 2"])
        cyc = [a for a in self.atoms if a["owner"] == "sql:a.Inc.cycle"][0]
        self.assertEqual(cyc["unresolved_includes"], ["c.Common.loopA"])

    def test_fragment_is_not_an_atom_owner_and_ids_are_stable(self):
        self.assertFalse([a for a in self.atoms if a["owner"].startswith("sql:c.Common.")])
        again = self.tmp / "work2"
        again.mkdir()
        api.code_scan(again, self.tmp / "src")
        self.assertEqual(sorted(a["id"] for a in self.atoms),
                         sorted(a["id"] for a in store.read_jsonl(store.path(again, "code_atoms"))))

    def test_doctype_keeps_line_numbers(self):
        self.assertEqual(self.graph["nodes"]["sql:a.Inc.local"]["line"], 7)


DAO = """package a;
public class IncomeService {
    private static final String NS = "a.Inc.";
    private static final String NS2 = BASE + "Inc.";
    private static final String BASE = "a.";
    private CommonDao commonDao;
    public Object one(java.util.Map p) { return commonDao.selectOne("a.Inc.local", p); }
    public Object two(java.util.Map p) { return commonDao.selectList(NS + "cross", p); }
    public Object three(java.util.Map p) { String id = NS2 + "missing"; return commonDao.selectList(id, p); }
    public int four(java.util.Map p, String q) { return commonDao.update(q, p); }
    public int five(java.util.Map p) { return commonDao.delete("a.Inc.gone", p); }
    public void six(StringBuilder b) { b.insert(0, "a.Inc.local"); }
}
"""


class DaoCallTest(unittest.TestCase):
    """commonDao.select*/insert/update/delete("ns.id", param): resolved IDs are edges, the rest are listed.
    DAO 여부는 이름이 아니라 학습(같은 받는 형식·메서드·인자 위치의 문장 ID 적중)과 작업 폴더 프로필의 확인된
    래퍼로 정한다. selectList는 두 번 맞아 배우고, 한 번씩만 쓰인 selectOne·update·delete는 사람이 확인한 래퍼다."""

    @classmethod
    def setUpClass(cls):
        cls.tmp = Path(tempfile.mkdtemp(prefix="rkd-"))
        src = cls.tmp / "src"
        for rel, data in {"m/Inc.xml": INC, "m/Common.xml": COMMON, "j/IncomeService.java": DAO}.items():
            p = src / rel
            p.parent.mkdir(parents=True, exist_ok=True)
            p.write_text(data, encoding="utf-8")
        cls.work = cls.tmp / "work"
        (cls.work / "profiles").mkdir(parents=True)
        seeds = [{"type": "CommonDao", "method": m, "arg": 0} for m in ("selectOne", "update", "delete")]
        (cls.work / "profiles" / "mybatis.json").write_text(json.dumps({"dao_methods": seeds}), encoding="utf-8")
        cls.scan = api.code_scan(cls.work, src)
        cls.graph = store.read_json(store.path(cls.work, "code_graph"))
        cls.bare = cls.tmp / "bare"
        cls.bare.mkdir()
        cls.bare_scan = api.code_scan(cls.bare, src)

    @classmethod
    def tearDownClass(cls):
        shutil.rmtree(cls.tmp, ignore_errors=True)

    def test_learned_and_seeded(self):
        self.assertEqual(self.scan["dao_learned"]["CommonDao#selectList@0"], {"hits": 2, "misses": 0})
        self.assertEqual(set(self.scan["dao_learned"]), {"CommonDao#selectList@0", "CommonDao#selectOne@0",
                                                         "CommonDao#update@0", "CommonDao#delete@0"})
        # 프로필 없이: 두 번 맞은 selectList만 배우고, 나머지는 DAO로 세지 않는다(문자열 문장 ID 간선은 남음)
        self.assertEqual(set(self.bare_scan["dao_learned"]), {"CommonDao#selectList@0"})
        self.assertEqual(self.bare_scan["dao_calls_linked"], 2)
        self.assertEqual(self.bare_scan["dao_calls_statement_not_found"], [])

    def test_literal_constant_and_local_ids_link(self):
        dao = {(e["from"], e["to"], e["method"]) for e in self.graph["edges"] if e["via"] == "dao_call"}
        self.assertEqual(dao, {("java:IncomeService.one", "sql:a.Inc.local", "selectOne"),
                               ("java:IncomeService.two", "sql:a.Inc.cross", "selectList"),
                               ("java:IncomeService.three", "sql:a.Inc.missing", "selectList")})
        self.assertEqual(self.scan["dao_calls_linked"], 3)

    def test_unresolved_and_missing_are_listed(self):
        self.assertEqual([d["expr"] for d in self.scan["dao_calls_unresolved"]], ["q"])
        self.assertEqual([d["id"] for d in self.scan["dao_calls_statement_not_found"]], ["a.Inc.gone"])

    def test_other_receivers_are_not_dao_calls(self):
        self.assertFalse([e for e in self.graph["edges"]
                          if e["via"] == "dao_call" and e["from"] == "java:IncomeService.six"])


SCREEN = """<?xml version="1.0" encoding="UTF-8"?>
<html xmlns="http://www.w3.org/1999/xhtml" xmlns:cl="http://tomatosystem.co.kr/cleopatra">
<head><cl:model>
  <cl:submission id="subFind" action="/ssis/income/find.do"/>
  <cl:submission id="subSave" action="income/save"/>
  <cl:submission id="subNone" action="/income/none.do"/>
</cl:model></head><body/></html>
"""
CTRL = """package a;
@Controller
@RequestMapping("/income")
public class IncomeCtr {
    @PostMapping("/find") public Object find() { return null; }
    @RequestMapping(value = "/save") public Object save() { return null; }
}
"""


class ActionMappingTest(unittest.TestCase):
    """A screen's submission action reaches the controller's @RequestMapping directly (user, 12-11)."""

    def test_action_reaches_mapping_after_normalizing(self):
        tmp = Path(tempfile.mkdtemp(prefix="rka-"))
        try:
            for rel, data in {"ui/Inc.clx": SCREEN, "j/IncomeCtr.java": CTRL}.items():
                (tmp / "src" / rel).parent.mkdir(parents=True, exist_ok=True)
                (tmp / "src" / rel).write_text(data, encoding="utf-8")
            (tmp / "w").mkdir()
            res = api.code_scan(tmp / "w", tmp / "src")
            g = store.read_json(store.path(tmp / "w", "code_graph"))
            m = {(e["from"], e["to"]) for e in g["edges"] if e["via"] == "action_mapping"}
            self.assertEqual(m, {("url:/ssis/income/find.do", "url:/income/find"),
                                 ("url:income/save", "url:/income/save")})
            self.assertEqual(res["actions_to_mappings"]["unmatched"], 1)
            self.assertEqual(res["entries"]["url_unreferenced"], 0)
        finally:
            shutil.rmtree(tmp, ignore_errors=True)


PLSQL_CALLER = """CREATE OR REPLACE PROCEDURE P_CHECK(P_INC NUMBER, P_SIZE NUMBER) IS
  V_LIM NUMBER;
BEGIN
  V_LIM := F_LIMIT(P_SIZE) * 0.32;
  IF P_INC <= V_LIM THEN NULL; END IF;
END;
/
"""
ALL_SOURCE = [
    {"OWNER": "SSIS", "NAME": "F_LIMIT", "TYPE": "FUNCTION", "LINE": 2, "TEXT": "RETURN NUMBER IS V NUMBER;\n"},
    {"OWNER": "SSIS", "NAME": "F_LIMIT", "TYPE": "FUNCTION", "LINE": 1, "TEXT": "FUNCTION F_LIMIT(P_SIZE NUMBER)\n"},
    {"OWNER": "SSIS", "NAME": "F_LIMIT", "TYPE": "FUNCTION", "LINE": 3, "TEXT": "BEGIN\n"},
    {"OWNER": "SSIS", "NAME": "F_LIMIT", "TYPE": "FUNCTION", "LINE": 4,
     "TEXT": "  WHILE V < P_SIZE LOOP V := V + 1; EXIT WHEN V >= 10; END LOOP;\n"},
    {"OWNER": "SSIS", "NAME": "F_LIMIT", "TYPE": "FUNCTION", "LINE": 5,
     "TEXT": "  RETURN DECODE(P_SIZE, 1, 820556, 1343773);\n"},
    {"OWNER": "SSIS", "NAME": "F_LIMIT", "TYPE": "FUNCTION", "LINE": 6, "TEXT": "END;\n"},
]


class DbSourceTest(unittest.TestCase):
    """PL/SQL and functions with no source file: listed by the scan, read from ALL_SOURCE, then scanned (M2)."""

    def test_called_function_listed_then_read_from_the_database(self):
        tmp = Path(tempfile.mkdtemp(prefix="rkp-"))
        try:
            (tmp / "src").mkdir()
            (tmp / "src" / "P_CHECK.prc").write_text(PLSQL_CALLER, encoding="utf-8")
            (tmp / "w").mkdir()
            res = api.code_scan(tmp / "w", tmp / "src")
            self.assertEqual(res["db_objects_without_source"], {"F_LIMIT": ["plsql:P_CHECK"]})
            self.assertFalse(api.code_db_source_put(tmp / "w", ALL_SOURCE, "")["ok"])  # when it was read: required
            put = api.code_db_source_put(tmp / "w", ALL_SOURCE, "2026-12-11T15:00:00+09:00",
                                         "SELECT OWNER, NAME, TYPE, LINE, TEXT FROM ALL_SOURCE WHERE NAME = 'F_LIMIT'")
            self.assertEqual(put["written"][0]["file"], "SSIS.F_LIMIT.fnc.sql")
            res = api.code_scan(tmp / "w", tmp / "src")
            self.assertEqual(res["db_objects_without_source"], {})
            g = store.read_json(store.path(tmp / "w", "code_graph"))
            self.assertIn({"from": "plsql:P_CHECK", "to": "plsql:F_LIMIT", "via": "plsql_call"}, g["edges"])
            kinds = {a["kind"]: a for a in store.read_jsonl(store.path(tmp / "w", "code_atoms"))
                     if a["owner"] == "plsql:F_LIMIT"}
            self.assertEqual(set(kinds), {"plsql_loop", "plsql_exit", "plsql_compute", "sql_case"})
            self.assertEqual(kinds["plsql_loop"]["file"], "@db/SSIS.F_LIMIT.fnc.sql")
            caller = [a for a in store.read_jsonl(store.path(tmp / "w", "code_atoms")) if a["owner"] == "plsql:P_CHECK"]
            self.assertEqual(sorted(a["kind"] for a in caller), ["plsql_compute", "plsql_condition"])
            man = store.read_json(store.path(tmp / "w", "code_db_source") / "manifest.json")
            self.assertEqual(man["objects"]["SSIS.F_LIMIT|FUNCTION"]["queried_at"], "2026-12-11T15:00:00+09:00")
        finally:
            shutil.rmtree(tmp, ignore_errors=True)


class SourceCacheTest(unittest.TestCase):
    """Files read through the GitLab MCP are kept by commit; bad paths are refused."""

    def test_cache_by_commit(self):
        from rulekit import acquire as A
        tmp = Path(tempfile.mkdtemp(prefix="rks-"))
        try:
            files = [{"path": "src/main/resources/m/Inc.xml", "content": INC},
                     {"path": "../escape.xml", "content": "x"}]
            # 트리 조회 결과(GitLab 표기): 디렉터리마다 항목, 루트까지 해시가 이어진다
            blob = A.blob_sha(INC.encode("utf-8"))
            parts = ["src", "main", "resources", "m"]
            items = [{"path": "/".join(parts + ["Inc.xml"]), "name": "Inc.xml", "type": "blob", "mode": "100644",
                      "id": blob}]
            child = A.tree_sha([items[0] | {"name": "Inc.xml"}])
            for i in range(len(parts) - 1, -1, -1):
                items.append({"path": "/".join(parts[:i + 1]), "name": parts[i], "type": "tree", "mode": "040000",
                              "id": child})
                child = A.tree_sha([{"name": parts[i], "mode": "040000", "id": child}])
            root = child
            self.assertFalse(api.code_source_put(tmp, files, "git.ssis.or.kr/sys/ssis", "main", fetched_at="t")["ok"])
            res = api.code_source_put(tmp, files, "git.ssis.or.kr/sys/ssis", "a1b2c3d4e5f6a7b8", "main",
                                      "2026-12-11T15:00:00+09:00", items, root, root)
            self.assertEqual((res["written"], [r["path"] for r in res["refused"]]), (1, ["../escape.xml"]))
            self.assertTrue(Path(res["root"], "src/main/resources/m/Inc.xml").is_file())
            self.assertEqual(api.source_config()["repo"], "git.ssis.or.kr/sys/ssis")
            self.assertTrue(api.source_config()["gitlab_mcp"]["read_only"])
        finally:
            shutil.rmtree(tmp, ignore_errors=True)


if __name__ == "__main__":
    unittest.main()
