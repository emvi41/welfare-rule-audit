"""Re-review M5 (rule checks read atoms through the index), M6 (page confirmation is a person's act),
M7 (a rejected revision leaves an open problem, not a settled old version)."""
from __future__ import annotations

import io
import sys
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from rulekit import api, cli, mcp_server, rules, store  # noqa: E402
from test_rulekit import Base  # noqa: E402


class M5Test(Base):
    def test_check_all_does_not_load_the_atom_ledger(self):
        self.build_all()
        real = store.read_jsonl
        atoms = str(store.path(self.work, "code_atoms"))

        def guarded(p):
            if str(p) == atoms:
                raise AssertionError("check_all read the whole atom ledger")
            return real(p)
        with mock.patch.object(store, "read_jsonl", guarded):
            self.assertTrue(rules.check_all(self.work)["ok"])


class M6Test(Base):
    def ns(self, by="박"):
        return SimpleNamespace(work=self.work, page=77, kind="checked", reason="원본과 대조", by=by, doc="")

    def test_piped_input_is_refused(self):
        self.build_all()
        with mock.patch.object(sys, "stdin", io.StringIO("1234\n")):
            r = cli._confirm_page_by_person(self.ns())
        self.assertFalse(r["ok"])
        self.assertIn("사람", r["error"])

    def test_console_code_must_match(self):
        self.build_all()
        tty_in, tty_out = mock.MagicMock(), mock.MagicMock()
        tty_in.isatty.return_value = tty_out.isatty.return_value = True
        with mock.patch.object(sys, "stdin", tty_in), mock.patch.object(sys, "stdout", tty_out), mock.patch.object(sys, "stderr", io.StringIO()), \
                mock.patch("secrets.randbelow", return_value=1111), mock.patch("builtins.input", return_value="2112"):
            self.assertFalse(cli._confirm_page_by_person(self.ns())["ok"])
        with mock.patch.object(sys, "stdin", tty_in), mock.patch.object(sys, "stdout", tty_out), mock.patch.object(sys, "stderr", io.StringIO()), \
                mock.patch("secrets.randbelow", return_value=1111), mock.patch("builtins.input", return_value="2111"):
            self.assertTrue(cli._confirm_page_by_person(self.ns())["ok"])

    def test_model_names_and_mcp(self):
        self.build_all()
        for by in ("Qwen", "qwen3.8", "Claude", "모델", "AI", "자동 확인"):
            self.assertFalse(api.guideline_confirm_page(self.work, 77, "checked", "대조", by)["ok"], by)
        self.assertTrue(api.guideline_confirm_page(self.work, 77, "checked", "대조", "박지윤")["ok"])
        names = {t["name"] for t in mcp_server.TOOLS} if hasattr(mcp_server, "TOOLS") else set()
        self.assertFalse(any("confirm" in n for n in names), names)


class M7Test(Base):
    def test_rejected_revision_is_an_open_problem(self):
        self.build_all()
        rows = store.read_jsonl(store.path(self.work, "guideline_rules"))
        bad = dict(rows[0], atoms=[dict(rows[0]["atoms"][0], op="~~")])
        r = api.rules_put(self.work, [bad])
        self.assertFalse(r["ok"])
        self.assertEqual(r["stored_version_kept_but_marked"], [rows[0]["rule_id"]])
        chk = rules.check_all(self.work)
        self.assertTrue(any("revision_rejected" in p["problem"] for p in chk["problems"]))
        self.assertFalse(api.compare_run(self.work)["ok"])
        self.assertTrue(api.rules_put(self.work, [rows[0]])["ok"])  # the fixed revision clears the mark
        self.assertTrue(rules.check_all(self.work)["ok"])


class MinorTest(unittest.TestCase):
    def test_library_excludes_do_not_hide_business_code(self):
        import fnmatch
        from rulekit.codeatoms import DEFAULT_EXCLUDE
        hit = lambda r: any(fnmatch.fnmatch(r, p) for p in DEFAULT_EXCLUDE)  # noqa: E731
        for r in ("src/main/java/kr/ssis/MomentService.java", "src/main/java/kr/ssis/JqueryBridgeCtrl.java",
                  "web/js/momentum.clx"):
            self.assertFalse(hit(r), r)
        for r in ("web/js/jquery-3.6.0.js", "web/lib/moment/moment.js", "web/js/moment-with-locales.js"):
            self.assertTrue(hit(r), r)


class RepeatIdTest(unittest.TestCase):
    def ids(self, atoms):
        from rulekit.codeatoms import stable_ids
        r = {"atoms": [dict(a) for a in atoms]}
        stable_ids(r, "A.java")
        return [a["id"] for a in r["atoms"]]

    def test_removing_one_copy_does_not_move_another_id(self):
        then = {"owner": "m:A.java#f", "kind": "if", "op": "<", "text": "a < 1", "cond": {"then": True}, "context": "if"}
        other = dict(then, cond={"then": False})
        both = self.ids([then, other])
        self.assertEqual(len(set(both)), 2)
        self.assertNotIn(both[1], self.ids([then]))  # the else copy's ID is not handed to the remaining one
        self.assertEqual(self.ids([other])[0], both[1].split("~")[0])  # a single copy is the plain ID again

    def test_identical_copies_are_numbered(self):
        a = {"owner": "m:A.java#f", "kind": "if", "op": "<", "text": "a < 1", "cond": {"then": True}, "context": "if"}
        ids = self.ids([a, a])
        self.assertTrue(ids[0].endswith(".1") and ids[1].endswith(".2"), ids)


class LockTest(unittest.TestCase):
    def test_lock_waits_times_out_and_takes_over_stale(self):
        import os
        import tempfile
        import time
        w = Path(tempfile.mkdtemp())
        lp = w / ".rulekit.lock"
        lp.write_text("999 0")
        with self.assertRaises(store.LockTimeout):
            with store.work_lock(w, timeout=0.3):
                pass
        old = time.time() - 3600
        os.utime(lp, (old, old))
        with store.work_lock(w, timeout=0.3):
            with store.work_lock(w, timeout=0.3):  # re-entrant
                self.assertTrue(lp.exists())
        self.assertFalse(lp.exists())


class WhenTest(unittest.TestCase):
    """Re-review minor: a code rule's context.when value is read from its own cited atom like any condition."""
    ATOMS = {"A1": {"id": "A1", "op": "<=", "left": "income", "right": "limit", "cond": {"then": True, "else": False}},
             "A2": {"id": "A2", "op": "==", "left": "size", "right": "7", "cond": {"then": True, "else": False}}}

    def rule(self, when):
        return {"atoms": [{"item": "STD:I", "code_atom": "A1", "code_side": "left", "code_branch": "then",
                           "value_ref": {"kind": "item", "item": "STD:L"}, "context": {"when": [when]}}],
                "source": {"atoms": ["A1", "A2"]}}

    def test_when_value_is_checked(self):
        ok = self.rule({"item": "STD:S", "code_atom": "A2", "code_side": "left", "code_branch": "then", "value": 7})
        self.assertEqual(rules.fill_code_rule(ok, self.ATOMS.get), [])
        bad = self.rule({"item": "STD:S", "code_atom": "A2", "code_side": "left", "code_branch": "then", "value": 8})
        self.assertTrue(any("when[0] 값 8" in p for p in rules.fill_code_rule(bad, self.ATOMS.get)))
        loose = self.rule({"item": "STD:S", "op": "=", "value": 7})
        self.assertTrue(any("when[0]에 code_atom" in p for p in rules.fill_code_rule(loose, self.ATOMS.get)))


if __name__ == "__main__":
    unittest.main()


class ScopeStreamTest(unittest.TestCase):
    def test_scope_does_not_load_the_atom_ledger(self):
        """M5 (rest): scope counts atoms by streaming the ledger, never as one list."""
        import tempfile, shutil
        from unittest import mock
        from rulekit import api, store
        tmp = Path(tempfile.mkdtemp())
        try:
            (tmp / "src").mkdir()
            (tmp / "src" / "A.java").write_text("class A { int f(int x) { if (x > 7) { return 1; } return 0; } }",
                                                encoding="utf-8")
            api.code_scan(tmp / "w", str(tmp / "src"))
            real = store.read_jsonl

            def guard(p):
                if str(p).endswith("atoms.jsonl"):
                    raise AssertionError("atom ledger loaded whole")
                return real(p)
            with mock.patch.object(store, "read_jsonl", guard):
                res = api.code_scope(tmp / "w", all_code=True)
            self.assertEqual(res["atoms"]["business_in_scope"], 1)
        finally:
            shutil.rmtree(tmp, ignore_errors=True)
