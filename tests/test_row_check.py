"""DAO 조회 결과의 행 존재 검사(설계도 §9.6 "행이 있는지만 쓰면 ∃", M4.5에서 찾음).

`Object row = commonDao.selectOne(…); if (row == null) return;`, `list.isEmpty()`, `list.size() > 0`, COUNT 조회의 `cnt > 0`이
그 SELECT의 WHERE(동적 SQL 갈래마다)를 ∃로 읽는지 본다. 한 행·목록은 DAO 메서드의 선언 반환 형식(소스가 없으면 프로필
`mybatis.dao_methods[].returns`)으로 가리고, 맞지 않으면(목록의 null 검사 등) 원자로 남아 판단 불가가 된다.
"""
from __future__ import annotations

import copy
import unittest

from rulekit.engine import codeside as C
from rulekit.engine.ir import cond_from_json
from tests.corpus import code_m4_cases as M, ir_cases as irc
from tests.test_corpus import compare

DAO_SRC = """public class CommonDao {
    public Object selectOne(String id, Object p) { return null; }
    public java.util.List<Object> selectList(String id, Object p) { return null; }
    public int update(String id, Object p) { return 0; }
}
"""
FIND = "SELECT APPL_ID FROM ELDER_APPL WHERE APPL_ID = #{applId} AND AGE &gt; 65"


def _case(body, stmts, dao_src=True, returns=None):
    """c1의 지침(65세 이상 지급)과 같은 화면, 서비스 몸체·매퍼 문장만 바꾼다."""
    ir, exp = irc.c1()
    files, e1 = M.online("ElderPay", "/elder/decide.do", "decide", body)
    files["mappers/Pay.xml"] = M.mapper("Pay", [("update", "decide", M.PAY_Y)] + stmts)
    if dao_src:
        files["server/CommonDao.java"] = DAO_SRC
    d = M.case(["T:AGE", "T:PAY"], M.guide_of(ir), files, {"ui/ElderPay.clx": M.ctx("DECIDE")}, [M.PAYPAIR],
               {"db": {"tables": [M.table()]}})
    if returns is not None:
        d["profile"]["mybatis"] = {"dao_methods": [dict(x, **({"returns": returns[x["method"]]}
                                                               if x["method"] in returns else {}))
                                                   for x in M.PROFILE["mybatis"]["dao_methods"]]}
    return d, M.rename(exp, {"E1": e1})


def _when(d):
    bundle, meta = C.build(copy.deepcopy(d))
    code = [r for r in bundle["rules"] if r["side"] == "code"]
    return code, meta


def _atoms(rules):
    return [a for r in rules for a in C._walk_atoms(cond_from_json(r["when"]))]


EARLY = ('        Object row = commonDao.selectOne("Pay.find", param);\n'
         "        if (row == null) {\n            return;\n        }\n" + M.jcall("Pay.decide"))


class RowCheck(unittest.TestCase):
    def test_null_check_is_exists_and_reaches_verdict(self):
        """`row == null`이면 끝냄 → 쓰기 경로에 ∃(나이 > 65)(본인 행). c1과 같은 판정(좁음, 반례 65세)에 닿는다."""
        d, exp = _case(EARLY, [("select", "find", FIND)])
        rules, meta = _when(d)
        self.assertEqual(_atoms(rules), [])
        self.assertTrue(any(x["kind"] == "row_check" for x in meta["ledger"]))
        compare(self, exp, C.run(d))

    def test_not_null_branch(self):
        body = ('        Object row = commonDao.selectOne("Pay.find", param);\n'
                "        if (row != null) {\n" + M.jcall("Pay.decide", indent=12) + "\n        }")
        d, exp = _case(body, [("select", "find", FIND)])
        compare(self, exp, C.run(d))

    def test_inline_and_cast(self):
        body = ('        if ((Map) commonDao.selectOne("Pay.find", param) != null) {\n'
                + M.jcall("Pay.decide", indent=12) + "\n        }")
        d, exp = _case(body, [("select", "find", FIND)])
        compare(self, exp, C.run(d))

    def test_list_is_empty_and_size(self):
        for cond in ("!rows.isEmpty()", "rows.size() > 0", "rows.size() >= 1", "0 < rows.size()"):
            with self.subTest(cond=cond):
                body = ('        List<Object> rows = commonDao.selectList("Pay.find", param);\n'
                        f"        if ({cond}) {{\n" + M.jcall("Pay.decide", indent=12) + "\n        }")
                d, exp = _case(body, [("select", "find", FIND)])
                compare(self, exp, C.run(d))

    def test_count_query(self):
        count = "SELECT COUNT(*) FROM ELDER_APPL WHERE APPL_ID = #{applId} AND AGE &gt; 65"
        for cond, pos in (("cnt > 0", True), ("cnt != 0", True), ("cnt >= 1", True), ("cnt == 0", False)):
            with self.subTest(cond=cond):
                body = ('        int cnt = Integer.parseInt(String.valueOf(commonDao.selectOne("Pay.cnt", param)));\n'
                        f"        if ({cond}) {{\n" + M.jcall("Pay.decide", indent=12) + "\n        }")
                d, exp = _case(body, [("select", "cnt", count)])
                rules, _ = _when(d)
                self.assertEqual(_atoms(rules), [])
                if pos:
                    compare(self, exp, C.run(d))
                else:
                    self.assertTrue(all(any(p.get("op") == ">" for p in _preds_under_not(r["when"])) for r in rules))

    def test_count_other_threshold_stays_atom(self):
        count = "SELECT COUNT(*) FROM ELDER_APPL WHERE APPL_ID = #{applId} AND AGE &gt; 65"
        body = ('        int cnt = Integer.parseInt(String.valueOf(commonDao.selectOne("Pay.cnt", param)));\n'
                "        if (cnt > 1) {\n" + M.jcall("Pay.decide", indent=12) + "\n        }")
        rules, _ = _when(_case(body, [("select", "cnt", count)])[0])
        self.assertTrue(_atoms(rules))

    def test_null_check_on_list_result_stays_atom(self):
        """목록을 돌려주는 DAO 결과의 null 검사는 행 존재가 아니다(MyBatis 목록은 null이 아님) → 원자, 장부에 사유."""
        body = ('        List<Object> rows = commonDao.selectList("Pay.find", param);\n'
                "        if (rows != null) {\n" + M.jcall("Pay.decide", indent=12) + "\n        }")
        rules, meta = _when(_case(body, [("select", "find", FIND)])[0])
        self.assertTrue(_atoms(rules))
        self.assertTrue(any(x["kind"] == "row_check_unmodeled" for x in meta["ledger"]))

    def test_dao_without_source_uses_profile_returns(self):
        d, exp = _case(EARLY, [("select", "find", FIND)], dao_src=False, returns={"selectOne": "one"})
        compare(self, exp, C.run(d))
        rules, meta = _when(_case(EARLY, [("select", "find", FIND)], dao_src=False)[0])
        self.assertTrue(_atoms(rules))
        self.assertTrue(any(x["kind"] == "row_check_unmodeled" and "미상" in x["reason"] for x in meta["ledger"]))

    def test_dynamic_sql_branches_are_disjoined(self):
        """`<if test="…">` 갈래마다 (갈래 조건 ∧ ∃)의 합. 갈래 조건은 OGNL로 매개변수 값에서 읽는다."""
        find = ('SELECT APPL_ID FROM ELDER_APPL WHERE APPL_ID = #{applId}'
                '<if test="age != null"> AND AGE &gt; 65</if>')
        rules, _ = _when(_case(EARLY, [("select", "find", find)])[0])
        w = rules[0]["when"]
        self.assertIn("or", str(w))
        self.assertIn("not_null", str(w))

    def test_unresolved_exists_merges_by_table_and_where(self):
        """키만 건 행 존재(다른 테이블의 행이 있음)는 풀지 않는다. 같은 테이블·같은 WHERE면 두 문장도 같은 원자다."""
        q = "SELECT 1 FROM ELDER_HIST WHERE APPL_ID = #{applId}"
        body = ('        Object a = commonDao.selectOne("Pay.h1", param);\n'
                '        Object b = commonDao.selectOne("Pay.h2", param);\n'
                "        if (a != null &amp;&amp; b != null) {\n".replace("&amp;", "&")
                + M.jcall("Pay.decide", indent=12) + "\n        }")
        rules, _ = _when(_case(body, [("select", "h1", q), ("select", "h2", q)])[0])
        ids = {a.id for a in _atoms(rules)}
        self.assertEqual(len(ids), 1)

    def test_member_exists_via_select(self):
        """가구원 테이블 조회의 null 검사도 EXISTS 하위 질의와 같은 주체 규칙(배우자 = 1인 관계 → any:rel)."""
        q = ("SELECT 1 FROM HH_MEMBER WHERE APPL_ID = #{applId} AND DEL_YN = 'N' AND REL_CD = '1' "
             "AND AGE &gt;= 65")
        d, _ = _case(EARLY, [("select", "find", q)])
        d["profile"]["row_binding"]["member_tables"] = [M.MEMBERS]
        rules, _ = _when(d)
        self.assertEqual(_atoms(rules), [])
        self.assertIn("rel:spouse", str(rules[0]["when"]))


def _preds_under_not(w, neg=False):
    out = []
    if isinstance(w, dict):
        if "not" in w:
            out += _preds_under_not(w["not"], not neg)
        elif "and" in w or "or" in w:
            for x in w.get("and") or w.get("or"):
                out += _preds_under_not(x, neg)
        elif "term" in w and neg:
            out.append(w)
    return out


if __name__ == "__main__":
    unittest.main()
