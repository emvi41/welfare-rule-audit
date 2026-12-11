"""Two deployments scanned together (online web and batch, user 12-11): each is linked on its own, so a class name
both use (IncomeService) is two nodes, and an online screen does not reach batch code."""
from __future__ import annotations

import json
import shutil
import sys
import tempfile
import unittest
from pathlib import Path

KIT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(KIT))

from rulekit import api, store  # noqa: E402

ONLINE = {
    "src/main/webapp/ui/income/Income.clx.js": """(function(){
  var app = new cpr.core.App("ui/income/Income", { onCreate: function(app, exports){
    function onSearch(e) { util.submit.send(app, "subSearch", null, function(e) {}); }
    var submission_1 = new cpr.protocols.Submission("subSearch");
    submission_1.action = "/income/search.do";
    app.register(submission_1);
  }});
  cpr.core.Platform.INSTANCE.register(app);
})();""",
    "src/main/java/a/IncomeController.java": """package a;
@Controller
public class IncomeController {
  private IncomeService incomeService;
  @RequestMapping("/income/search.do")
  public String search(long income) { return incomeService.calc(income); }
}""",
    "src/main/java/a/IncomeService.java": """package a;
public class IncomeService {
  public String calc(long income) { if (income <= 3044848) { return "ok"; } return "no"; }
}""",
}
BATCH = {
    "src/main/java/b/IncomeService.java": """package b;
public class IncomeService {
  public String calc(long income) { if (income > 9999999) { return "stop"; } return "go"; }
}""",
    "src/main/java/b/IncomeTasklet.java": """package b;
public class IncomeTasklet implements Tasklet {
  private IncomeService incomeService;
  public RepeatStatus execute(StepContribution c, ChunkContext x) { incomeService.calc(1L); return null; }
}""",
}


class TwoSystemsTest(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        for name, files in (("ssis-ubu-online", ONLINE), ("ssis-ubu-batch", BATCH)):
            for rel, text in files.items():
                p = self.tmp / name / rel
                p.parent.mkdir(parents=True, exist_ok=True)
                p.write_text(text, encoding="utf-8")
        self.work = self.tmp / "work"

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def scan(self):
        res = api.code_scan(self.work, [f"online={self.tmp / 'ssis-ubu-online'}",
                                        f"batch={self.tmp / 'ssis-ubu-batch'}"])
        self.assertEqual(res["errors"], 0, res)
        return res, json.loads(store.path(self.work, "code_graph").read_text(encoding="utf-8"))

    def test_same_class_name_is_two_nodes(self):
        res, g = self.scan()
        self.assertEqual(sorted(res["root"]), ["batch", "online"])
        self.assertIn("java:IncomeService.calc@online", g["nodes"])
        self.assertIn("java:IncomeService.calc@batch", g["nodes"])
        self.assertNotIn("java:IncomeService.calc", g["nodes"])
        self.assertEqual(g["link_stats"]["systems"], ["batch", "online"])
        edges = {(e["from"], e["to"]) for e in g["edges"]}
        self.assertIn(("java:IncomeController.search", "java:IncomeService.calc@online"), edges)
        self.assertNotIn(("java:IncomeController.search", "java:IncomeService.calc@batch"), edges)
        atoms = store.read_jsonl(store.path(self.work, "code_atoms"))
        owners = {a["file"]: a["owner"] for a in atoms}
        self.assertEqual(owners["batch/src/main/java/b/IncomeService.java"], "java:IncomeService.calc@batch")

    def test_online_screen_does_not_reach_batch(self):
        self.scan()
        res = api.code_scope(self.work, entries=["screen:online/src/main/webapp/ui/income/Income.clx.js"])
        self.assertEqual(res["atoms"]["business_in_scope"], 1, res)  # income <= 3044848 (online only)
        self.assertEqual(res["atoms"]["business_out_of_scope"], 1, res)  # income > 9999999 (batch)

    def test_roots_need_distinct_names(self):
        res = api.code_scan(self.work, [str(self.tmp / "ssis-ubu-online"), str(self.tmp / "ssis-ubu-batch")])
        self.assertFalse(res["ok"])
        self.assertIn("이름=경로", res["error"])

    def test_cli_repeats_root(self):
        import subprocess
        r = subprocess.run([sys.executable, "-X", "utf8", str(KIT / "rk.py"), "--work", str(self.work), "code", "scan",
                            "--root", f"online={self.tmp / 'ssis-ubu-online'}",
                            "--root", f"batch={self.tmp / 'ssis-ubu-batch'}"], capture_output=True, text=True,
                           encoding="utf-8")
        self.assertEqual(r.returncode, 0, r.stderr)
        g = json.loads(store.path(self.work, "code_graph").read_text(encoding="utf-8"))
        self.assertIn("java:IncomeService.calc@batch", g["nodes"])

if __name__ == "__main__":
    unittest.main()
