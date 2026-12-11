"""연결 link-1(설계도 §9.4, M3) 단위 시험: 이름이 아니라 형식·범위로 잇는지, 못 이은 것을 장부에 남기는지."""
import tempfile
import unittest
from pathlib import Path

from rulekit import facts as F, linker as L, platform as P


def build(roots, frameworks=None, profile=None):
    """roots {이름: {경로: 글}} → (그래프, 통계). 이름 ""은 하나뿐인 최상위."""
    td = Path(tempfile.mkdtemp(prefix="lk-"))
    paths = []
    for label, files in sorted(roots.items()):
        base = td / "src" / (label or "main")
        for rel, text in files.items():
            p = base / rel
            p.parent.mkdir(parents=True, exist_ok=True)
            p.write_text(text, encoding="utf-8")
        paths.append(f"{label}={base}" if label else str(base))
    prof = P.load()
    for k, v in (profile or {}).items():
        prof[k] = (prof.get(k) or {}) | v
    F.build(paths if len(paths) > 1 else paths[0], td / "f.sqlite", profile=prof, workers=1)
    st = L.link(td / "f.sqlite", td / "g.sqlite", prof, frameworks)
    g = L.Graph(td / "g.sqlite")
    return g, st


def gapset(g):
    return {(x["kind"], x["ref"]) for x in g.gaps()}


J = "java:main:"


class _Base(unittest.TestCase):
    def build(self, *a, **k):
        g, st = build(*a, **k)
        self.addCleanup(g.close)
        return g, st


class JavaTypes(_Base):
    def test_wildcard_nested_static_import_and_constructor(self):
        g, _ = self.build({"": {
            "a/Util.java": """package p.util;
public class Util {
    public static final String NS = "Base.";
    public static int twice(int x) { return x * 2; }
    public static class Box { public Box(int v) {} public int get() { return 1; } }
}
""",
            "b/Use.java": """package p.use;
import p.util.*;
import static p.util.Util.twice;
public class Use {
    public int run(int v) {
        Util.Box b = new Util.Box(v);
        return twice(b.get());
    }
}
"""}})
        self.assertEqual(g.edge(J + "p.use.Use.run(1)", J + "p.util.Util.twice(1)"), ["call"])
        self.assertEqual(g.edge(J + "p.use.Use.run(1)", J + "p.util.Util.Box.Box(1)"), ["call"])
        self.assertEqual(g.edge(J + "p.use.Use.run(1)", J + "p.util.Util.Box.get(0)"), ["call"])
        self.assertEqual(gapset(g), set())

    def test_lambda_anonymous_class_and_method_reference(self):
        g, _ = self.build({"": {"A.java": """package q;
import java.util.List;
public class A {
    private B b;
    public void run(List<String> xs) {
        xs.forEach(x -> b.one(x));
        xs.stream().map(this::conv).map(B::two).forEach(b::three);
        new Thread(new Runnable() { public void run() { b.four(); } }).start();
    }
    String conv(String s) { return s; }
}
""", "B.java": """package q;
public class B {
    public void one(String s) {}
    public static String two(String s) { return s; }
    public void three(String s) {}
    public void four() {}
}
"""}})
        run = J + "q.A.run(1)"
        for tgt in ("q.B.one(1)", "q.A.conv(1)", "q.B.two(1)", "q.B.three(1)", "q.B.four(0)"):
            self.assertEqual(g.edge(run, J + tgt), ["call"], tgt)

    def test_overload_by_argument_type_and_ambiguity(self):
        g, _ = self.build({"": {"A.java": """package q;
public class A {
    public int f(String s) { return 1; }
    public int f(int n) { return 2; }
    public int g(Object o) { return f("x") + f(3); }
    public int h(Object o) { return f(o); }
}
"""}})
        s, i = J + "q.A.f(String)", J + "q.A.f(int)"
        self.assertEqual(g.edge(J + "q.A.g(1)", s), ["call"])
        self.assertEqual(g.edge(J + "q.A.g(1)", i), ["call"])
        # 형식을 모르는 인자: 둘 다 잇고(놓치지 않음) 모호함을 장부에 남긴다
        self.assertEqual(g.edge(J + "q.A.h(1)", s), ["call"])
        self.assertEqual(g.edge(J + "q.A.h(1)", i), ["call"])
        self.assertIn(("ambiguous_overload", J + "q.A.f"), gapset(g))

    def test_unknown_type_and_missing_method_are_gaps(self):
        g, _ = self.build({"": {"A.java": """package q;
import ext.lib.Thing;
public class A {
    private Thing t;
    private A self;
    public void run() { t.go(); self.nope(); Missing.call(); }
}
"""}})
        gs = gapset(g)
        self.assertIn(("type_without_source", "ext.lib.Thing"), gs)
        self.assertIn(("method_not_found", J + "q.A#nope/0"), gs)
        self.assertIn(("unresolved_type", "Missing"), gs)

    def test_library_calls_are_not_gaps(self):
        g, st = self.build({"": {"A.java": """package q;
import java.util.Map;
import java.util.HashMap;
public class A extends HashMap<String, Object> {
    public Object run(Map<String, Object> m) {
        put("k", m.get("a"));
        String s = String.valueOf(m.size());
        return s.trim() + toString();
    }
}
"""}})
        self.assertEqual(gapset(g), set())
        self.assertGreater(st["library_calls"], 0)

    def test_systems_are_separate_but_frameworks_are_shared(self):
        code = {"x/S.java": "package x;\npublic class S { public int f() { return 1; } }\n",
                "x/U.java": "package x;\npublic class U { public int g() { return new S().f(); } }\n"}
        g, _ = self.build({"on": dict(code), "bt": {"y/V.java": "package y;\nimport x.S;\n"
                                                                    "public class V { public int h() { return new S().f(); } }\n"}})
        self.assertEqual(g.edge("java:on:x.U.g(0)", "java:on:x.S.f(0)"), ["call"])
        self.assertIsNone(g.edge("java:bt:y.V.h(0)", "java:on:x.S.f(0)") or None)   # 다른 배포본: 잇지 않음
        self.assertIn(("type_without_source", "x.S"), gapset(g))
        g2, _ = self.build({"on": dict(code), "bt": {"y/V.java": "package y;\nimport x.S;\n"
                                                                     "public class V { public int h() { return new S().f(); } }\n"}},
                      frameworks={"on": "core@2"})
        self.assertEqual(g2.edge("java:bt:y.V.h(0)", "fw:core@2:x.S.f(0)"), ["call"])


class DaoLearning(_Base):
    MAPPER = """<mapper namespace="Inc">
  <select id="find">SELECT 1 FROM T_A</select>
  <select id="list">SELECT 1 FROM T_A</select>
  <select id="sum">SELECT 1 FROM T_A</select>
</mapper>
"""

    def test_learns_wrapper_without_names_and_resolves_constants(self):
        g, st = self.build({"": {"m/Inc.xml": self.MAPPER, "Q.java": """package d;
public class Q {
    private static final String NS = "Inc.";
    private Runner runner;
    public Object a(Object p) { return runner.fetch(NS + "find", p); }
    public Object b(Object p) { return runner.fetch("Inc.list", p); }
    public Object c(Object p, String id) { return runner.fetch(id, p); }
    public Object d(Object p) { return runner.fetch("Inc.gone", p); }
    public void e() { log("Inc.sum"); }
    void log(String s) {}
}
""", "Runner.java": "package d;\npublic class Runner { public Object fetch(String id, Object p) { return null; } }\n"}})
        self.assertIn("d.Runner#fetch@0", st["dao_learned"])
        self.assertEqual(g.edge(J + "d.Q.a(1)", "sql:main:Inc.find"), ["dao_call"])
        self.assertEqual(g.edge(J + "d.Q.b(1)", "sql:main:Inc.list"), ["dao_call"])
        # 배우지 않은 곳의 문장 ID 문자열도 잇는다(종류만 다름)
        self.assertEqual(g.edge(J + "d.Q.e(0)", "sql:main:Inc.sum"), ["statement_literal"])
        gs = gapset(g)
        self.assertIn(("statement_not_found", "Inc.gone"), gs)
        self.assertIn(("dynamic_statement_id", "d.Runner#fetch"), gs)

    def test_profile_seed_learns_single_use(self):
        src = {"m/Inc.xml": self.MAPPER, "Q.java": """package d;
public class Q {
    private Runner runner;
    public Object a(Object p) { return runner.fetch("Inc.find", p); }
}
""", "Runner.java": "package d;\npublic class Runner { public Object fetch(String id, Object p) { return null; } }\n"}
        g, _ = self.build({"": src})
        self.assertEqual(g.edge(J + "d.Q.a(1)", "sql:main:Inc.find"), ["statement_literal"])
        g, _ = self.build({"": src}, profile={"mybatis": {"dao_methods": [{"type": "d.Runner", "method": "fetch", "arg": 0}]}})
        self.assertEqual(g.edge(J + "d.Q.a(1)", "sql:main:Inc.find"), ["dao_call"])


class Screens(_Base):
    def test_events_embeds_opens_and_context_path(self):
        g, _ = self.build({"": {
            "ui/a/Main.clx": """<cl:screen xmlns:cl="urn:x">
  <cl:submission id="subGo" action="/ctx/go/run.do"/>
  <cl:embeddedapp id="emb" app="ui/b/Part"/>
  <cl:button id="btnGo"><cl:listener name="click" handler="onGo"/></cl:button>
  <cl:button id="btnX"><cl:listener name="click" handler="onMissing"/></cl:button>
</cl:screen>
""",
            "ui/a/Main.js": "function onGo(e) { app.lookup('subGo').send(); app.openDialog('b/Pop', {}, done); }\n"
                            "function done(r) {}\n",
            "ui/b/Part.clx": '<cl:screen xmlns:cl="urn:x"/>\n',
            "ui/b/Pop.clx": '<cl:screen xmlns:cl="urn:x"/>\n',
            "W.java": """package w;
import org.springframework.web.bind.annotation.RequestMapping;
public class W { @RequestMapping("/go/run.do") public Object run() { return null; } }
"""}})
        ui = "ui:main:ui/a/Main"
        self.assertEqual(g.edge(ui, "ui:main:ui/b/Part"), ["embeds"])
        self.assertEqual(g.edge("js:main:ui/a/Main.js#onGo", "ui:main:ui/b/Pop"), ["opens_screen"])
        self.assertEqual(g.edge("js:main:ui/a/Main.js#onGo", "js:main:ui/a/Main.js#done"), ["callback"])
        self.assertEqual(g.edge("sub:main:ui/a/Main#subGo", "url:main:/go/run"), ["action"])
        self.assertIsNotNone(g.path("event:main:ui/a/Main#btnGo.click", J + "w.W.run(0)"))
        self.assertIn(("handler_not_found", "event:main:ui/a/Main#btnX.click->onMissing"), gapset(g))
        self.assertEqual(g.node(ui)["entry"], "screen")


class DbAndBatch(_Base):
    def test_trigger_job_and_batch(self):
        g, _ = self.build({"": {
            "m/W.xml": """<mapper namespace="W">
  <insert id="add">INSERT INTO T_ELIG (A) VALUES (#{a})</insert>
  <delete id="del">DELETE FROM T_ELIG WHERE A = #{a}</delete>
  <select id="f">SELECT FN_AGE(A) FROM T_ELIG</select>
</mapper>
""",
            "db/trg.sql": """CREATE OR REPLACE TRIGGER TRG_ELIG AFTER INSERT ON T_ELIG
FOR EACH ROW
BEGIN
  INSERT INTO T_LOG (A) VALUES (:NEW.A);
END;
/
CREATE OR REPLACE FUNCTION FN_AGE(P NUMBER) RETURN NUMBER IS
BEGIN
  RETURN P;
END;
/
BEGIN
  DBMS_SCHEDULER.CREATE_JOB(job_name => 'J1', job_type => 'PLSQL_BLOCK', job_action => 'BEGIN FN_AGE(1); END;');
END;
/
""",
            "batch/job.xml": """<beans xmlns="http://www.springframework.org/schema/beans" xmlns:batch="http://www.springframework.org/schema/batch">
  <bean id="t1" class="b.T1"/>
  <batch:job id="jobA"><batch:step id="s1"><batch:tasklet ref="t1"/></batch:step></batch:job>
</beans>
""",
            "T1.java": """package b;
public class T1 { public Object execute(Object c, Object x) { return null; } }
"""}})
        self.assertEqual(g.edge("sql:main:W.add", "db:TRG_ELIG"), ["trigger"])
        self.assertIsNone(g.edge("sql:main:W.del", "db:TRG_ELIG") or None)      # 삭제는 INSERT 트리거를 부르지 않음
        self.assertEqual(g.edge("sql:main:W.f", "db:FN_AGE"), ["db_call"])
        self.assertEqual(g.edge("dbjob:db/trg.sql#FN_AGE", "db:FN_AGE"), ["db_job"])
        self.assertEqual(g.edge("batch:main:batch/job.xml#jobA", J + "b.T1.execute(2)"), ["batch_job"])
        self.assertEqual(g.node("db:TRG_ELIG")["entry"], "trigger")
        self.assertNotIn("db_object_without_source", {k for k, _ in gapset(g)})


class SynthTruth(_Base):
    """합성 소스(함정 포함)의 생성 규칙에서 정한 정답 간선이 하나도 빠지지 않고, 없어야 할 간선이 없어야 한다."""

    def test_no_missing_or_wrong_edges(self):
        from tests.scale import synth
        td = Path(tempfile.mkdtemp(prefix="lk-synth-"))
        truth = []
        synth.generate(td / "s", 25, seed=3, traps=True, truth=truth)
        prof = P.load()
        F.build(str(td / "s"), td / "f.sqlite", profile=prof, workers=1)
        L.link(td / "f.sqlite", td / "g.sqlite", prof)
        g = L.Graph(td / "g.sqlite")
        self.addCleanup(g.close)
        missing = [t for t in truth if t[2] and t[2] not in g.edge(t[0], t[1])]
        wrong = [t for t in truth if t[2] is None and g.edge(t[0], t[1])]
        self.assertGreater(len(truth), 300)
        self.assertEqual(missing, [])
        self.assertEqual(wrong, [])
        self.assertEqual(g.gaps(), [])


class Api(unittest.TestCase):
    def test_index_then_link_with_framework_from_plan(self):
        import json
        from rulekit import api, store
        from tests.corpus import code_cases
        inp, _ = code_cases.build(17)
        td = Path(tempfile.mkdtemp(prefix="lk-api-"))
        roots = []
        for label, files in inp[0]["roots"].items():
            for rel, text in files.items():
                p = td / "src" / label / rel
                p.parent.mkdir(parents=True, exist_ok=True)
                p.write_text(text, encoding="utf-8")
        roots = [f"app={td / 'src' / 'app'}", f"ssis-framework={td / 'src' / 'fw'}"]
        work = td / "work"
        self.assertTrue(api.code_index(work, roots, workers=1)["ok"])
        self.assertFalse(api.code_link(work, ["ssis-framework"])["ok"])        # 계획이 없으면 판을 모른다
        store.path(work, "code_deps").write_text(json.dumps({"internal": [
            {"artifactId": "ssis-framework", "version": "1.0.0"}]}), encoding="utf-8")
        r = api.code_link(work)
        self.assertTrue(r["ok"], r)
        self.assertEqual(r["frameworks"], {"ssis-framework": "ssis-framework@1.0.0"})
        g = L.Graph(r["db"])
        self.addCleanup(g.close)
        self.assertIsNotNone(g.path("url:app:/age/check", "sql:ssis-framework:com.x.fw.rule.AgeMapper.findLimit"))


class Corpus(unittest.TestCase):
    def test_runner_dispatch(self):
        from rulekit.engine import corpus_runner
        from tests.corpus import code_cases
        inp, exp = code_cases.build(16)
        self.assertEqual(corpus_runner.run("code", inp), exp)


if __name__ == "__main__":
    unittest.main()
