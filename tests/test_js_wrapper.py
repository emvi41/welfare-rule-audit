"""A screen that sends its submission through a common JS wrapper object (ComUtil.send(app, "subSearch",
onSearchDone)): the trace must reach the wrapper's method, the callback and the controller."""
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

CLX = """<?xml version="1.0" encoding="UTF-8"?>
<html xmlns="http://www.w3.org/1999/xhtml" xmlns:cl="http://tomatosystem.co.kr/cleopatra"
 xmlns:std="http://tomatosystem.co.kr/cleopatra/studio/std">
<head><screen id="default" name="default"/>
<cl:model><cl:submission id="subSearch" action="/income/search.do"/></cl:model></head>
<body><cl:button id="btnSearch"><cl:listener std:sid="l1" name="click" handler="onBtnSearchClick"/></cl:button></body>
</html>
"""
SCREEN_JS = """function onBtnSearchClick(e) {
  ComUtil.send(app, "subSearch", onSearchDone);
}
function onSearchDone(e) {
  var cnt = app.lookup("dsResult").getRowCount();
  if (cnt > 100) { alert("too many"); }
}
function unusedHelper(x) { return x; }
"""
COMMON_JS = """var ComUtil = {
  send: function(app, subId, callback) {
    var sub = app.lookup(subId);
    if (sub == null) { return; }
    if (app.rowLimit > 500) { return; }
    sub.addEventListener("submit-done", callback);
    sub.send();
  }
};
"""
JAVA = """package kr.ssis.income;
@Controller
public class IncomeController {
  @RequestMapping("/income/search.do")
  public String search(long income, long limit) {
    if (income <= limit) { return "ok"; }
    return "no";
  }
}
"""


class JsWrapperTest(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        src = self.tmp / "src"
        for rel, text in {"ui/income/Income.clx": CLX, "ui/income/Income.js": SCREEN_JS,
                          "ui/common/ComUtil.js": COMMON_JS, "server/IncomeController.java": JAVA}.items():
            p = src / rel
            p.parent.mkdir(parents=True, exist_ok=True)
            p.write_text(text, encoding="utf-8")
        self.work = self.tmp / "work"
        res = api.code_scan(self.work, str(src))
        self.assertEqual(res["errors"], 0)
        g = json.loads(store.path(self.work, "code_graph").read_text(encoding="utf-8"))
        self.edges = {(e["from"], e["to"], e["via"]) for e in g["edges"]}

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def test_wrapper_method_and_callback_are_linked(self):
        caller = "js:ui/income/Income.js#onBtnSearchClick"
        self.assertIn((caller, "js:ui/common/ComUtil.js#send", "call"), self.edges)
        self.assertIn((caller, "js:ui/income/Income.js#onSearchDone", "callback"), self.edges)
        self.assertIn((caller, "sub:subSearch", "submission_id"), self.edges)
        # an identifier that is not a function in the file (app) makes no callback edge
        self.assertFalse([e for e in self.edges if e[2] == "callback" and e[1].endswith("#app")])

    def test_screen_reaches_wrapper_callback_and_controller(self):
        res = api.code_scope(self.work, entries=["ui/income/Income.clx"])
        paths = json.dumps(res, ensure_ascii=False)
        # business atoms: rowLimit > 500 in the wrapper (reached only through ComUtil.send), cnt > 100 in the
        # callback, income <= limit in the controller; sub == null is a technical null check
        self.assertEqual(res["atoms"]["business"], 3, paths)
        self.assertEqual(res["atoms"]["business_in_scope"], 3, paths)


if __name__ == "__main__":
    unittest.main()
