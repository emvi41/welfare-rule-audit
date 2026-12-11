"""쓰기 효과: UPDATE SET·INSERT VALUES의 열 값과 전제 분리(§9.7)."""
from __future__ import annotations


from ..e2e import Unsupported, norm_name
from ..ir import And
from ..substitute import conj

from .base import Trail, Val, _eval_code, _lit, _walk_atoms, _walk_preds
from .sqlrows import _parse_write, _sql_lit


class EffectsMixin:
    """쓰기 효과: UPDATE SET·INSERT VALUES의 열 값과 전제 분리(§9.7). `CodeSide`가 상속한다."""

    def effects(self, trail: Trail):
        """경로 하나 → 쓰기 목록(변형마다 하나). 쓰기: 조건 조각·행 선택(키·현재 행)·열 값·생략 열."""
        kind, variants = self.statement(trail.stmt)
        if kind not in ("update", "insert"):
            self.stats["reads_unmodeled"] += 1
            return []
        out = []
        site = f"{trail.stmt}"
        for sql, tests in variants:
            self.stats["variants"] += 1
            tc = [self._test_cond(trail, t, p, w) for t, p, w in tests]
            table, sets, where = _parse_write(kind, sql)
            if table is None:
                raise Unsupported(f"{kind.upper()} 모양({trail.stmt})")
            spec = self.tables.get(table) or {}
            self._meta_sink = {}
            try:
                parts, keys, korig, cur, cfilter = self._where(trail, where, site, table)
                meta, self._meta_sink = self._meta_sink, None
            finally:
                self._meta_sink = None
            vals = []
            for col, val in sets:
                c = col.split(".")[-1].upper()
                tid = self.gloss.term_of(c)
                if tid is None:
                    # 용어집에 없는 열 쓰기: 규칙은 만들지 않고 정렬(M5) 효과 지점으로만 넘긴다(§7.2 1단계).
                    # 행을 고르는 키 열(테이블 명세의 키, 신청자 결속 열)은 효과가 아니다.
                    if norm_name(c) not in self.keys and \
                            norm_name(c) not in {norm_name(k) for k in spec.get("keys") or ()}:
                        self._unglossed.append((table, c))
                    continue
                if tid in self.cur_terms:
                    cur = self._cur_value(trail, val, kind)
                    continue
                if kind == "insert" and tid in self._key_terms(table):
                    v = self._sql_value(trail, val, spec.get("columns", {}).get(c))
                    keys[tid], o = self._key_vals(v, trail, val)
                    if o:
                        korig[tid] = o
                    continue
                v = self._sql_value(trail, val, spec.get("columns", {}).get(c))
                bk = self._bind_key(val)
                # 같은 용어의 입력 값을 그대로 옮겨 적는 것(나이 → AGE)은 결정·계산 효과가 아니다(상태 열이면 경로로만 본다)
                copy = v.kind == "unknown" and bk is not None and self.gloss.term_of(bk.split(".")[-1]) == tid
                vals.append((c, tid, v, "copy" if copy else "set"))
            if kind == "insert":
                named = {c.split(".")[-1].upper() for c, _ in sets}
                for c, cs in sorted((spec.get("columns") or {}).items()):
                    tid = self.gloss.term_of(c)
                    if c in named or tid is None or tid in self.cur_terms or tid in self._key_terms(table):
                        continue
                    d = cs.get("default")
                    if d is None:
                        vals.append((c, tid, _lit(None), "omitted"))
                    else:
                        v, ok = _sql_lit(d)
                        vals.append((c, tid, _lit(v) if ok else Val("unknown", reason=f"DEFAULT 식 {d}"), "default"))
                if cur is None:
                    cur = "unknown" if self._cur_col(table) else "none"
            elif cur is None:
                cur = "all_by_key" if self._cur_col(table) else "none"
            out.append({"conds": list(trail.conds) + tc, "parts": parts, "keys": keys, "key_origins": korig,
                        "current": cur, "current_filter": cfilter, "vals": vals, "kind": kind, "table": table,
                        "read_meta": dict(trail.meta, **meta)})
        return out

    # ---------------------------------------------------------------- 규칙
    def _domain(self, tid):
        return (self.gloss.entries.get(tid) or {}).get("domain")

    def _split_premises(self, cond):
        """맨 바깥 연언에서 전제 범주 용어만 쓰는 항을 뺀다 → (남은 조건, 전제 목록)."""
        items = list(cond.items) if isinstance(cond, And) else [cond]
        keep, prem = [], {}
        for x in items:
            terms = {p.term for p in _walk_preds(x)}
            atoms = list(_walk_atoms(x))
            if terms and not atoms and all(self._category(t) in self.premise_cats for t in terms) and len(terms) == 1:
                t = next(iter(terms))
                prem.setdefault(t, []).append(x)
            else:
                keep.append(x)
        out = []
        for t, cs in sorted(prem.items()):
            e = self.gloss.entries[t]
            codes = e.get("codes")
            if not codes:
                keep.extend(cs)
                continue
            allowed = [c for c in codes if all(_eval_code(x, t, c) for x in cs)]
            base = {"term": t, "category": self._category(t), "confirmed_by": "profile"}
            if len(allowed) == 1:
                out.append(base | {"op": "=", "value": allowed[0]})
            else:
                out.append(base | {"op": "in", "value": allowed})
        return conj(*keep), out

    def _category(self, tid):
        return (self.gloss.entries.get(tid) or {}).get("category")
