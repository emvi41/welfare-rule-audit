"""Read-only locks for the company MCP servers (user 12-11): oracle19c-mcp may run DML but must never be made to;
gitlab can do anything in GitLab but must only read. The skill says so; these tests hold the tool-layer lock."""
import shutil
import tempfile
import unittest
from pathlib import Path

from rulekit import api, readonly, store

ALL_SOURCE = [{"OWNER": "SSIS", "NAME": "F_LIMIT", "TYPE": "FUNCTION", "LINE": 1, "TEXT": "FUNCTION F_LIMIT RETURN NUMBER IS BEGIN RETURN 1; END;"}]
ROW = {"table": "TB_SLCT_CRTR", "column": "SLCT_CRTR_AMT", "key": {"HSHLD_CNT": 1}, "value": 820556,
       "queried_at": "2026-12-11T15:00:00+09:00"}


class SqlCheckTest(unittest.TestCase):
    def test_select_and_with_pass(self):
        for q in ("SELECT SLCT_CRTR_AMT FROM TB_SLCT_CRTR WHERE HSHLD_CNT = 1",
                  "with y as (select max(APLY_YR) yr from TB_SLCT_CRTR) select * from TB_SLCT_CRTR t, y where t.APLY_YR = y.yr;",
                  "SELECT TEXT FROM ALL_SOURCE WHERE NAME = :n ORDER BY LINE",
                  "SELECT 'delete from x' AS note FROM dual -- update later",
                  "SELECT q'[drop table t]' FROM dual",
                  "SELECT COLUMN_NAME, COMMENTS FROM ALL_COL_COMMENTS WHERE TABLE_NAME = 'TB_SLCT_CRTR'"):
            self.assertTrue(readonly.check_sql(q)["ok"], q)

    def test_writes_and_tricks_refused(self):
        for q in ("UPDATE TB_SLCT_CRTR SET SLCT_CRTR_AMT = 0",
                  "insert into t values (1)", "DELETE FROM t", "MERGE INTO t USING s ON (1=1) WHEN MATCHED THEN UPDATE SET a=1",
                  "SELECT 1 FROM dual; DELETE FROM t",
                  "SELECT * FROM t FOR UPDATE",
                  "SELECT a INTO v FROM t",
                  "BEGIN P_RECALC; END;",
                  "CALL P_RECALC()", "TRUNCATE TABLE t", "COMMIT",
                  "SELECT DBMS_JOB.SUBMIT(:j, 'x') FROM dual",
                  "", None):
            self.assertFalse(readonly.check_sql(q)["ok"], q)

    def test_snapshot_refuses_row_without_or_with_bad_sql_and_saves_nothing(self):
        tmp = Path(tempfile.mkdtemp())
        try:
            r = api.db_snapshot_put(tmp, [ROW])
            self.assertFalse(r["ok"])  # sql is required: the value keeps the query that produced it
            good = ROW | {"sql": "SELECT SLCT_CRTR_AMT FROM TB_SLCT_CRTR WHERE HSHLD_CNT = 1"}
            bad = ROW | {"key": {"HSHLD_CNT": 2}, "sql": "UPDATE TB_SLCT_CRTR SET SLCT_CRTR_AMT = 1"}
            r = api.db_snapshot_put(tmp, [good, bad])
            self.assertFalse(r["ok"])
            self.assertFalse((tmp / "compare" / "db_snapshot.json").exists())  # all or nothing
            self.assertTrue(api.db_snapshot_put(tmp, [good])["ok"])
        finally:
            shutil.rmtree(tmp)

    def test_db_source_requires_select_query(self):
        tmp = Path(tempfile.mkdtemp())
        try:
            q = "2026-12-11T15:00:00+09:00"
            self.assertFalse(api.code_db_source_put(tmp, ALL_SOURCE, q, "")["ok"])
            self.assertFalse(api.code_db_source_put(tmp, ALL_SOURCE, q, "BEGIN DBMS_OUTPUT.PUT_LINE(1); END;")["ok"])
            self.assertTrue(api.code_db_source_put(tmp, ALL_SOURCE, q,
                                                   "SELECT OWNER, NAME, TYPE, LINE, TEXT FROM ALL_SOURCE WHERE NAME = 'F_LIMIT'")["ok"])
        finally:
            shutil.rmtree(tmp)


class ToolChoiceTest(unittest.TestCase):
    GITLAB = ["get_file_contents", "get_repository_tree", "search_code", "list_commits", "get_merge_request",
              "create_merge_request", "merge_merge_request", "push_files", "create_or_update_file", "fork_repository",
              "get_or_create_label", "gitlab_health"]

    def test_classify(self):
        c = readonly.classify_tool
        self.assertEqual([c(n) for n in self.GITLAB],
                         ["read", "read", "read", "read", "read", "write", "write", "write", "write", "write", "write",
                          "unknown"])
        self.assertEqual(c("getFileContents"), "read")
        self.assertEqual(c("execute_query"), "write")  # an Oracle tool named 'execute' is not taken as read

    def test_record_refuses_write_and_unconfirmed_unknown(self):
        tmp = Path(tempfile.mkdtemp())
        try:
            at = "2026-12-11T16:00:00+09:00"
            r = api.mcp_tools_put(tmp, "gitlab", self.GITLAB, {"file_read": "push_files"}, at)
            self.assertFalse(r["ok"])
            r = api.mcp_tools_put(tmp, "gitlab", self.GITLAB, {"file_read": "gitlab_health"}, at)
            self.assertFalse(r["ok"])  # neither read nor write by name: a person confirms
            r = api.mcp_tools_put(tmp, "gitlab", self.GITLAB, {"file_read": "not_listed"}, at)
            self.assertFalse(r["ok"])
            r = api.mcp_tools_put(tmp, "gitlab", self.GITLAB, {"file_read": "get_file_contents"}, "")
            self.assertFalse(r["ok"])  # when the list was read: required
            r = api.mcp_tools_put(tmp, "gitlab", self.GITLAB, {"file_read": "get_file_contents",
                                                              "search": {"tool": "gitlab_health", "confirmed_by": "박OO"}}, at)
            self.assertTrue(r["ok"], r)
            rec = api.mcp_tools_get(tmp)["recorded"]["gitlab"]
            self.assertIn("push_files", rec["never_call"])
            self.assertEqual(rec["chosen"]["search"]["confirmed_by"], "박OO")
            self.assertFalse(api.mcp_tools_put(tmp, "oracle", ["q"], {"query": "q"}, at)["ok"])  # names are fixed
        finally:
            shutil.rmtree(tmp)


if __name__ == "__main__":
    unittest.main()
