"""규칙 조립: 맥락 원자, 상태 열, 쓰기 경로·읽기, 효과 → IR 규칙(§9.7~§9.8)."""
from __future__ import annotations

import re

from ..e2e import Unsupported
from ..ir import Atom, Origin, RowBinding, canon_json, cond_from_json, cond_to_json
from ..substitute import conj

from . import stream
from .base import DECIDE_DOMAINS, Val, _lit, _walk_preds
from .stream import MemStore


class AssembleMixin:
    """규칙 조립: 맥락 원자, 상태 열, 쓰기 경로·읽기, 효과 → IR 규칙(§9.7~§9.8). `CodeSide`가 상속한다."""

    def build(self) -> tuple[list, list, list]:
        """메모리에서 한 번에(사례·시험). 전체 규모는 `export`에 작업 폴더 저장소(`SqlStore`)를 준다."""
        st = MemStore()
        self.export(st)
        self.ledger, self.evidence = st.ledger(), st.evidence
        return st.rules, st.paths, st.reads

    def export(self, st, *, fingerprint: str = "", progress=None) -> None:
        """진입점 묶음 내보내기(§11.2·§15). 가 단계: 진입점 묶음(설정 `entry_batch`, 0 = 한 묶음)마다 효과 행과
        장부·요약을 저장소에 넣는다(끝난 묶음은 건너뜀). 나 단계: 저장한 행을 순서대로 읽어 규칙·경로·읽기를 만든다.
        progress(단계, 끝난 수, 전체 수)는 작업 상태·심장 박동용이다."""
        ents = list(self.entries())
        size = int(self.cfg.get("entry_batch") or 0) or max(1, len(ents))
        chunks = [ents[i:i + size] for i in range(0, len(ents), size)] or [[]]
        st.begin(len(chunks), size, fingerprint, stream.fingerprint(ents))
        if st.finished():
            return
        for i, chunk in enumerate(chunks):
            if st.done(i):
                continue
            self._collect_batch(st, i, chunk)
            if progress:
                progress("walk", i + 1, len(chunks))
        self._finish(st, progress)

    # ---------------------------------------------------------------- 가 단계(걷기)
    def _collect_batch(self, st, i, chunk) -> None:
        keep = (self.ledger, self.points, self.pending_unresolved, self.stats)
        self.ledger, self.points, self.pending_unresolved = [], set(), []
        self.stats = dict.fromkeys(keep[3], 0)
        summ = {"progs": {}, "written": set(), "pterms": set()}
        rows = []
        for entry in chunk:
            for r in self._collect(entry):
                self._summarize(r, summ)
                rows.append(r)
        st.put_batch(i, rows, self.ledger, self.points, self.pending_unresolved, self.stats, summ)
        self.ledger, self.points, self.pending_unresolved, self.stats = keep

    def _collect(self, entry) -> list:
        out = []
        self.stats["entries"] += 1
        self._rx_cache = {}                              # 열쇠에 진입점이 들어 있어 다른 진입점엔 안 맞음
        ctx = self.context(entry)
        if ctx is None or "program" not in ctx:
            self.stats["context_unknown"] += 1
            self.ledger.append({"kind": "context_unknown", "entry": entry})
        ctx = ctx or {}
        for tr in self.trails(entry):
            self.stats["trails"] += 1
            self._unglossed = []
            try:
                effs = self.effects(tr)
            except Unsupported as x:
                self.stats["unresolved_writes"] += 1
                self.ledger.append({"kind": "unresolved_statement", "entry": entry, "stmt": tr.stmt,
                                    "reason": str(x)})
                self._unresolved_paths(entry, ctx, tr)
                continue
            for table, col in self._unglossed:
                self.points.add((ctx.get("program"), ctx.get("stage"), table, col))
            for w in effs:
                for col, tid, v, how in w["vals"]:
                    out.append(self._biz_program(dict(w, entry=entry, ctx=ctx, col=col, term=tid, val=v, how=how,
                                                      stmt=tr.stmt, approx=tr.approx, hops=tr.hops)))
        return out

    def _summarize(self, r, summ) -> None:
        """나 단계가 미리 알아야 하는 값: 사업별 쓰기 용어(맥락 원자), 결정 열·조건에 나온 용어(상태 열)."""
        if r["ctx"].get("program"):
            summ["progs"].setdefault(r["term"], set()).add(r["ctx"]["program"])
        if self._domain(r["term"]) in DECIDE_DOMAINS:
            summ["written"].add(r["term"])
        for _, c in r["parts"]:
            summ["pterms"].update(p.term for p in _walk_preds(c))
        for c in r["conds"]:
            summ["pterms"].update(p.term for p in _walk_preds(c) if p.term != r["term"])

    # ---------------------------------------------------------------- 나 단계(정리)
    def _finish(self, st, progress=None) -> None:
        stats, points, pending, summ = st.load_a()
        base = dict(self.stats)
        self.stats = {k: stats.get(k, 0) for k in base}
        self.points = points
        self.pending_unresolved = list(pending)
        state = summ.state()
        st.begin_b()
        keep = self.ledger
        led = {k: st.sink(k) for k in ("ctx", "rules", "paths")}
        cap = self.cfg.get("evidence_trails", 3)
        n = 0
        for r0 in st.iter_rows():
            self.ledger = led["ctx"]
            rows = self._ctx_expand(r0, summ.progs)
            for r in rows:
                self.ledger = led["rules"]
                ids, fresh = [], []
                if r["how"] == "set" or r["term"] in state:  # 생략·DEFAULT 열은 상태 열일 때만 효과
                    for rule in self._rules(r):
                        k = canon_json({x: y for x, y in rule.items() if x != "id"})
                        rid, _ = st.rule_id(k, rule)
                        ids.append(rid)
                        fresh.append(rule)
                    for rid in ids:
                        st.add_evidence(rid, lambda: self._evidence(r), cap)
                self.ledger = led["paths"]
                if r["term"] in state:
                    st.add_path(self._path(r, f"W{st.npaths() + 1}"))
                self._read_groups(st, r, ids, fresh, state)
            n += 1
            if progress and n % 20000 == 0:
                progress("assemble", n, None)
        for d in self._pending_paths(state, st.npaths()) + self.extra_paths:
            st.add_path(d)
        self.ledger = keep
        st.end_b(self.stats)

    def _evidence(self, r) -> dict:
        """규칙 근거(§10.5): 진입점 → 효과 경로의 걸음마다 (노드, 파일:줄, 호출 방식)과 끝 문장. 규칙마다 상한까지만
        (설정 `evidence_trails`), 같은 경로는 한 번. 규칙 자체에는 넣지 않는다(규칙 바이트·중복 제거가 그대로)."""
        steps = []
        for h in r.get("hops") or ():
            n = self.g.node(h.src) or {}
            where = f"{n.get('system') or ''}:{n.get('file') or ''}".strip(":")
            steps.append({"node": h.src, "via": h.via, "at": f"{where}:{h.line}" if h.line is not None else where})
        n = self.g.node(r["stmt"]) or {}
        where = f"{n.get('system') or ''}:{n.get('file') or ''}".strip(":")
        return {"entry": r["entry"], "statement": r["stmt"],
                "statement_at": f"{where}:{n['line']}" if n.get("line") else where, "steps": steps}

    # ---------------------------------------------------------------- 맥락(§9.7)
    def _biz_program(self, r) -> dict:
        """사업 맥락이 없는 쓰기: 사업 키 값이 프로필의 사업 코드 표에 있으면 그 사업(행 하나만 보고 정함)."""
        if "program" in r["ctx"]:
            return r
        biz_prog = self.profile.get("business_programs") or {}
        for t in self.biz_terms:
            v = r["keys"].get(t)
            if v and len(v) == 1 and str(v[0]) in biz_prog:
                r["ctx"] = dict(r["ctx"], program=biz_prog[str(v[0])])
        return r

    def _ctx_expand(self, r, progs) -> list:
        """그래도 사업이 없으면 같은 쓰기 대상(용어)을 쓰는 다른 사업마다 맥락 원자를 붙여 그 사업의 판정에 넣는다.
        같은 대상이 없으면 맥락 미상으로 둔다(progs: 전체 행의 용어 → 사업, 가 단계 요약)."""
        ps = progs.get(r["term"]) if "program" not in r["ctx"] else None
        if not ps:
            return [r]
        atom = self._ctx_atom(r)
        self.ledger.append({"kind": "context_atom", "entry": r["entry"], "stmt": r["stmt"], "text": atom.text,
                            "programs": sorted(ps)})
        return [dict(r, ctx=dict(r["ctx"], program=prog), conds=list(r["conds"]) + [atom]) for prog in sorted(ps)]

    def _ctx_atom(self, r) -> Atom:
        for t in sorted(self.biz_terms):
            o = r["key_origins"].get(t)
            if o:
                return Atom("context", f"사업 = {o.get('text') or '?'}", Origin(o["source"], RowBinding("self")),
                            side="code")
        return Atom("context", f"맥락 미상: {r['entry']}", Origin(f"entry:{r['entry']}", RowBinding("self")),
                    side="code")

    # ---------------------------------------------------------------- 쓰기 경로·읽기(§9.7)
    def _unresolved_paths(self, entry, ctx, tr):
        """해석하지 못한 쓰기 문장: 문장에 나오는 상태 후보 열마다 미해석 쓰기 경로(값 미상)로 남긴다."""
        try:
            kind, variants = self.statement(tr.stmt)
            text = " ".join(v[0] for v in variants)
        except Unsupported:
            n = self.g.node(tr.stmt) or {}
            kind, text = (n.get("data") or {}).get("kind"), ""
        if kind not in ("update", "insert", "merge", "delete"):
            return
        for w in re.findall(r"[A-Za-z_][\w$#]*", text):
            tid = self.gloss.term_of(w)
            if tid:
                self.pending_unresolved.append((tid, w.upper(), entry, ctx, tr.stmt))

    def _src_state(self, tid, cond):
        """자기 열에 대한 WHERE 술어 → 원래 상태 값 목록(None = 못 구함)."""
        codes = (self.gloss.entries.get(tid) or {}).get("codes")
        vals = None
        for p in _walk_preds(cond):
            if p.op == "=":
                v = [p.value]
            elif p.op == "in":
                v = list(p.value)
            elif p.op == "is_null":
                v = [None]
            elif p.op in ("!=", "not_in") and codes:
                bad = [p.value] if p.op == "!=" else list(p.value)
                v = [c for c in codes if c not in bad]
            else:
                return None
            vals = v if vals is None else [x for x in vals if x in v]
        return vals

    def _path(self, r, pid) -> dict:
        """상태 열 쓰기 행 → 쓰기 경로."""
        tid = r["term"]
        v = r["val"]
        own = [c for t, c in r["parts"] if t == tid]
        rest = [c for t, c in r["parts"] if t != tid]
        cond, _ = self._split_premises(conj(*r["conds"], *rest))
        d = {"id": pid, "column": r["col"], "cond": cond_to_json(cond), "context": dict(r["ctx"]),
             "resolved": not r["approx"]}
        if v.kind == "lit":
            d["values"], d["via"] = [v.value], ("default" if r["how"] == "default" else "const")
        elif v.kind == "choice":
            d["values"], d["via"] = list(v.items), "choice"
            d["value_origin"] = {"source": v.origin, "row": {"role": "self", "select": []}}
        else:
            d["values"], d["via"] = None, "expr"
        if own:
            ss = self._src_state(tid, conj(*own))
            if ss is None:
                d["resolved"] = False
                self.ledger.append({"kind": "unresolved_source_state", "path": pid, "stmt": r["stmt"]})
            else:
                d["source_state"] = ss
        if r["keys"]:
            d["keys"] = r["keys"]
        if r["key_origins"]:
            d["key_origins"] = {k: {x: y for x, y in o.items() if x != "text"} for k, o in r["key_origins"].items()}
        d["current"] = r["current"]
        if r["current_filter"] is not None:
            d["current_filter"] = cond_to_json(r["current_filter"])
        if r["kind"] == "insert":
            d["inserts"] = True
        d["effect"] = {"term": tid, "values": d["values"]}
        d["sites"] = [r["stmt"]]
        if r.get("table"):
            d["table"] = self._state_table(r["table"])
        r["path"] = pid
        return d

    def _pending_paths(self, state, n) -> list:
        """해석하지 못한 쓰기 문장의 상태 열 → 값 미상 쓰기 경로(쓰기 경로 번호 n 다음부터)."""
        out = []
        for tid, col, entry, ctx, stmt in self.pending_unresolved:
            if tid in state:
                out.append({"id": f"W{n + len(out) + 1}", "column": col, "values": None, "via": "expr", "cond": True,
                            "context": dict(ctx), "resolved": False, "current": "none", "sites": [stmt],
                            "effect": {"term": tid, "values": None}})
        return out

    def _state_table(self, table):
        """상태 식별 테이블: 프로필 `state_tables`(뷰·동의어 → 본 테이블), 없으면 그 테이블(대문자)."""
        t = str(table).upper()
        alias = {str(k).upper(): str(v).upper() for k, v in (self.profile.get("state_tables") or {}).items()}
        return alias.get(t, t)

    @staticmethod
    def _part_preds(r) -> set:
        """쓰기 문장 자신의 WHERE 조각에 나온 술어(정규 JSON)."""
        return {canon_json(cond_to_json(q)) for _, c in r.get("parts") or () for q in _walk_preds(c)}

    def _read_groups(self, st, r, ids, rules, state) -> None:
        """상태 술어를 조건에 둔 규칙 → 읽기 묶음(같은 술어·키·현재 행·자기 경로·상태 테이블끼리, 저장소의 묶음 표)."""
        own = None
        for rid, rule in zip(ids, rules):
            for p in _walk_preds(cond_from_json(rule["when"])):
                if p.term not in state:
                    continue
                pj = canon_json(cond_to_json(p))
                meta = (r.get("read_meta") or {}).get(pj)
                if meta is not None:                     # 다른 테이블의 EXISTS 읽기(§9.6)
                    of_path, keys, cur, mode, table = None, meta["keys"] or None, None, meta["mode"], meta["table"]
                    known = table
                else:
                    of_path = r.get("path") if p.term == r["term"] else None
                    keys = r["keys"] or None
                    cur = cond_to_json(r["current_filter"]) if r["current_filter"] is not None else None
                    mode, table = "row", r["table"]
                    # 테이블을 아는 읽기: 문장 자신의 WHERE에서 읽은 술어, 쓰는 상태 자신을 읽는 술어(자기 경로 읽기, 그 경로가 쓰는
                    # 행의 상태로 본다). 그 밖의 앞선 조건의 술어는 어느 테이블 값인지 모른다(None, 같은 열 이름의 모든 경로와 겨룸).
                    if own is None:
                        own = self._part_preds(r)
                    known = table if (of_path is not None or pj in own) else None
                st_table = self._state_table(known) if known else None
                k = canon_json([cond_to_json(p), keys, cur, of_path, mode] + ([st_table] if st_table else []))

                def make(p=p, keys=keys, cur=cur, of_path=of_path, mode=mode, table=table, st_table=st_table):
                    g = {"column": self._col_of(p.term, table), "op": p.op, "term": p.term, "pred": cond_to_json(p),
                         "keys": keys, "current": cur, "of_path": of_path, "mode": mode}
                    if p.value is not None:
                        g["value"] = list(p.value) if isinstance(p.value, tuple) else p.value
                    if st_table:
                        g["table"] = st_table
                    return g
                st.group(k, make, rid)

    def _col_of(self, tid, table):
        spec = self.tables.get(table) or {}
        for c in spec.get("columns") or ():
            if self.gloss.term_of(c) == tid:
                return c
        phys = (self.gloss.entries.get(tid) or {}).get("physical") or [tid]
        return phys[0].upper()

    def _rules(self, r) -> list:
        v, tid = r["val"], r["term"]
        dom = self._domain(tid)
        base_cond = conj(*r["conds"], *(c for _, c in r["parts"]))
        if v.kind == "lit" and v.value is None:
            return []                                        # NULL 쓰기는 결정 값이 아니다(상태 경로로만)
        if dom in DECIDE_DOMAINS and v.kind == "expr":
            v = Val("unknown", reason="코드 열에 식 값")
        outs = []
        if v.kind in ("unknown", "read"):
            # 값을 풀지 못한 쓰기도 버리지 않는다(§9.6): 코드 값마다 "그 값을 씀" 원자를 단 결정, 그 밖은 opaque 값 효과
            self.stats["unresolved_writes"] += 1
            self.ledger.append({"kind": "unresolved_value", "entry": r["entry"], "stmt": r["stmt"],
                                "column": r["col"], "reason": v.reason or "DB 읽기 값"})
            site = f"{r['stmt']}#{r['col']}"
            codes = (self.gloss.entries.get(tid) or {}).get("codes") or ()
            if dom in DECIDE_DOMAINS and codes:
                for code in codes:
                    atom = Atom("unknown", f"{r['col']} 값 = {code}", None, site=site, side="code")
                    outs.append((conj(base_cond, atom), _lit(code)))
            elif dom not in DECIDE_DOMAINS:
                atom = v.value if v.kind == "read" else Atom("unknown", f"{r['col']} 값", None, site=site, side="code")
                eff = {"type": "assign", "term": tid, "value": cond_to_json(atom)}
                when, prem = self._split_premises(base_cond)
                rule = {"side": "code", "kind": "CALCULATION", "role": "SET", "when": cond_to_json(when), "then": [eff],
                        "context": dict(r["ctx"]), "entry": r["entry"]}
                if prem:
                    rule["premises"] = prem
                self.stats["effects"] += 1
                return [rule]
            else:
                return []
        elif v.kind == "choice":
            for item in v.items:
                lab = v.labels.get(item) or item
                atom = Atom("choice", f"{lab} 선택", Origin(v.origin, RowBinding("self")), side="code")
                outs.append((conj(base_cond, atom), _lit(item)))
        else:
            outs.append((base_cond, v))
        rules = []
        for cond, val in outs:
            when, prem = self._split_premises(cond)
            if dom in DECIDE_DOMAINS:
                if val.kind != "lit":
                    self.ledger.append({"kind": "unresolved_value", "entry": r["entry"], "stmt": r["stmt"],
                                        "column": r["col"], "reason": "코드 열에 식 값"})
                    continue
                kind, role, eff = "ELIGIBILITY", "GRANT", {"type": "decide", "term": tid, "value": val.value}
            elif val.kind == "lit":
                kind, role, eff = "CALCULATION", "SET", {"type": "assign", "term": tid, "value": val.value}
            else:
                kind, role, eff = "CALCULATION", "SET", {"type": "compute", "term": tid, "expr": val.value}
            rule = {"side": "code", "kind": kind, "role": role, "when": cond_to_json(when), "then": [eff],
                    "context": dict(r["ctx"]), "entry": r["entry"]}
            if prem:
                rule["premises"] = prem
            self.stats["effects"] += 1
            rules.append(rule)
        return rules
