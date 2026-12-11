"""Code atom regressions from the review of 39f41d8 (C2, M3): what the scanner reads from Java, mapper XML,
PL/SQL and batch XML, and that the facts it records let a rule cite them."""
from __future__ import annotations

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


if __name__ == "__main__":
    unittest.main()
