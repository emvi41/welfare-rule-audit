"""M9: 상태 식별(열 이름 + 테이블)과 치환의 규모(설계도 §9.7, §20.30).

- 열 이름이 같아도 테이블이 다른 쓰기는 그 상태의 쓰기·이탈이 아니다. 한쪽이라도 테이블을 모르면 겨루는 쪽으로 둔다.
- 쓰기 경로 쌍 비교를 층·이탈 묶음 목록으로 바꾼 `_writers_formula`가 쌍을 모두 비교하던 식과 같은 식을 낸다(무작위 대조).
- 판정 준비(`Pipeline.state_paths`)가 상태별 경로를 번들 순서로 낸다.
- 코드 쪽: 쓰기 경로에 쓰는 테이블, 자기 경로 읽기·문장 WHERE 읽기에 그 테이블이 붙고, 프로필 `state_tables`가 뷰·동의어를
  본 테이블로 모은다.
"""
import random
import shutil
import tempfile
import unittest
from pathlib import Path

from rulekit.engine import pipeline as pl
from rulekit.engine import substitute as su
from rulekit.engine.ir import TRUE, And, Atom, Not, Origin, RowBinding, StatePath
from tests.test_engine_substitute import AGE65, CFG, INCX, TERMS, P, same


def W(pid, vals, cond=TRUE, table=None, **kw):
    return StatePath(pid, "STAT", "write", vals, cond=cond, table=table, **kw)


def R(op, value=None, table=None, **kw):
    return su.StateRead("P", "STAT", op, value, term="T:STAT", table=table, **kw)


class TableIdentity(unittest.TestCase):

    def test_other_table_is_not_an_exit(self):
        paths = [W("W", ("Y",), AGE65, table="T_A"), W("Z", ("09",), INCX, table="T_B", source_state=("Y",))]
        s = su.substitute(R("=", "Y", table="T_A"), paths, TERMS, CFG)
        self.assertTrue(s.ok)
        self.assertTrue(same(s.cond, AGE65))
        self.assertEqual(s.exit_kinds, ())
        self.assertNotIn("Z", {r.path for r in s.roles})

    def test_unknown_table_competes(self):
        paths = [W("W", ("Y",), AGE65, table="T_A"), W("Z", ("09",), INCX, table="T_B", source_state=("Y",))]
        for read, ps in ((R("=", "Y"), paths),                                       # 읽기 테이블 모름
                         (R("=", "Y", table="T_A"), [paths[0], W("Z", ("09",), INCX, source_state=("Y",))])):
            s = su.substitute(read, ps, TERMS, CFG)
            self.assertTrue(same(s.cond, And((AGE65, Not(INCX)))))
            self.assertEqual(s.exit_kinds, ("transition",))

    def test_other_table_writer_does_not_write(self):
        s = su.substitute(R("=", "Y", table="T_A"), [W("V", ("Y",), AGE65, table="T_B")], TERMS, CFG)
        self.assertFalse(s.ok)
        self.assertEqual(s.reasons, [su.R_NO_WRITER])

    def test_deep_read_keeps_the_table(self):
        # Z(T_A)의 원래 상태 'Y'를 다시 치환할 때 T_B의 쓰기는 들지 않는다
        paths = [W("W", ("Y",), AGE65, table="T_A"), W("Z", ("03",), INCX, table="T_A", source_state=("Y",)),
                 W("V", ("Y",), P("T:DIS", "=", True), table="T_B")]
        s = su.substitute_deep(R("=", "03", table="T_A"), paths, TERMS, CFG)
        alone = su.substitute_deep(R("=", "03", table="T_A"), paths[:2], TERMS, CFG)
        mixed = su.substitute_deep(R("=", "03"), [W(x.id, x.values, x.cond, source_state=x.source_state) for x in paths],
                                   TERMS, CFG)
        self.assertTrue(s.ok)
        self.assertEqual(s.cond, alone.cond)
        self.assertNotEqual(s.cond, mixed.cond)                 # 테이블을 모르면 V가 안쪽 쓰기로 든다

    def test_pipeline_state_paths_keep_bundle_order(self):
        b = pl.Bundle(TERMS, [], [W("W1", ("Y",), table="T_A"), W("W2", ("Y",)), W("W3", ("Y",), table="T_B"),
                                  W("W4", ("N",), table="T_A")], {}, [], [], {}, {}, ("judge",), ())
        p = pl.Pipeline(b)
        self.assertEqual([x.id for x in p.state_paths(R("=", "Y", table="T_A"))], ["W1", "W2", "W4"])
        self.assertEqual([x.id for x in p.state_paths(R("=", "Y"))], ["W1", "W2", "W3", "W4"])
        self.assertEqual(p.state_paths(su.StateRead("Q", "OTHER", "=", "Y")), [])


# ---------------------------------------------------------------- 쓰기 경로 식: 쌍 비교 판과 대조

def _pairwise(W_, O_tr, Q_ins, read):
    """§20.30 이전의 쌍 비교 판(대조용 사본)."""
    from rulekit.engine.substitute import conj, disj, neg
    if not W_:
        return None
    moves = [(w.src, w.vals) for w in W_ if w.src is not None]

    def reach(vs):
        R_ = set(vs)
        grew = True
        while grew:
            grew = False
            for src, vals in moves:
                if src & R_ and not vals <= R_:
                    R_ |= vals
                    grew = True
        return frozenset(R_)
    exits = {}
    for w in W_:
        R_ = reach(w.vals)
        exits[w.id] = tuple(oc if guard is None or R_ <= osrc else conj(oc, guard)
                            for oc, osrc, guard in O_tr if osrc & R_)

    def tier(w):
        return 2 if w.src is not None else (0 if w.first else 1)
    terms = []
    for w in W_:
        later = []
        for w2 in W_:
            if w2.id == w.id or set(exits[w2.id]) == set(exits[w.id]):
                continue
            t, t2 = tier(w), tier(w2)
            if t == t2 and (t != 2 or (w.src & w2.src)):
                later.append(conj(w2.cond, Atom("timing", f"τ({w2.id}>{w.id}→{read.id})",
                                                Origin(f"timing:{w2.id}>{w.id}|{read.id}", RowBinding("state")),
                                                side="code")))
            elif t == 0 and t2 == 1:
                later.append(w2.cond)
        guard_ins = tuple(neg(q) for q in Q_ins) if w.first else ()
        terms.append(conj(w.cond, *guard_ins, *(neg(e) for e in exits[w.id]), *(neg(x) for x in later)))
    return disj(*terms)


class WritersFormula(unittest.TestCase):

    def test_same_formula_as_pairwise(self):
        rnd = random.Random(20261212)
        vals = ["01", "03", "09", "Y", "N"]
        conds = [AGE65, INCX, P("T:DIS", "=", True), P("T:AGE", ">=", 18), TRUE]
        read = R("=", "Y")
        for n in range(300):
            ws = []
            for i in range(rnd.randint(1, 9)):
                src = None if rnd.random() < 0.5 else frozenset(rnd.sample(vals, rnd.randint(1, 3)))
                ws.append(su._Writer(f"W{i}", rnd.choice(conds), frozenset(rnd.sample(vals, rnd.randint(1, 2))), src,
                                     src is None and rnd.random() < 0.3))
            o_tr = [(rnd.choice(conds), frozenset(rnd.sample(vals, rnd.randint(1, 2))),
                     None if rnd.random() < 0.6 else rnd.choice(conds)) for _ in range(rnd.randint(0, 3))]
            q_ins = [rnd.choice(conds) for _ in range(rnd.randint(0, 2))]
            self.assertEqual(su._writers_formula(ws, o_tr, q_ins, read), _pairwise(ws, o_tr, q_ins, read), n)


# ---------------------------------------------------------------- 코드 쪽: 쓰기·읽기의 상태 테이블

class CodeSideTables(unittest.TestCase):

    @classmethod
    def setUpClass(cls):
        from rulekit import linker as L
        from tests.test_code_stream import _make
        cls.tmp = Path(tempfile.mkdtemp(prefix="rk-state-"))
        _make(cls.tmp)
        cls.g = L.Graph(cls.tmp / "graph.sqlite")

    @classmethod
    def tearDownClass(cls):
        cls.g.close()
        shutil.rmtree(cls.tmp, ignore_errors=True)

    def _build(self, state_tables=None):
        from tests.test_code_stream import _side
        cs = _side(self.tmp, self.g)
        if state_tables is not None:
            cs.profile = dict(cs.profile, state_tables=state_tables)
        return cs.build()

    def test_paths_and_own_reads_carry_the_table(self):
        rules, paths, reads = self._build()
        tables = {p["id"]: p.get("table") for p in paths}
        self.assertTrue(paths and all(t and t.startswith("T_") for t in tables.values()), tables)
        self.assertGreater(len({t for t in tables.values()}), 1)          # 단위마다 테이블이 다르다
        own = [r for r in reads if r.get("of_path")]
        self.assertTrue(own)
        for r in own:
            self.assertEqual(r.get("table"), tables[r["of_path"]], r)

    def test_profile_folds_views_into_a_state_table(self):
        _, paths, _ = self._build()
        some = sorted({p["table"] for p in paths})[:2]
        _, paths2, reads2 = self._build({some[0]: some[1]})
        got = {p["table"] for p in paths2}
        self.assertNotIn(some[0], got)
        self.assertIn(some[1], got)
        self.assertNotIn(some[0], {r.get("table") for r in reads2})


if __name__ == "__main__":
    unittest.main()
