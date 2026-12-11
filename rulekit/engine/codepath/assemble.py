"""규칙 조립: 맥락 원자, 상태 열, 쓰기 경로·읽기, 효과 → IR 규칙(§9.7~§9.8)."""
from __future__ import annotations

import re

from ..e2e import Unsupported
from ..ir import Atom, Origin, RowBinding, canon_json, cond_from_json, cond_to_json
from ..substitute import conj

from .base import DECIDE_DOMAINS, Val, _lit, _walk_preds


class AssembleMixin:
    """규칙 조립: 맥락 원자, 상태 열, 쓰기 경로·읽기, 효과 → IR 규칙(§9.7~§9.8). `CodeSide`가 상속한다."""

    def build(self) -> tuple[list, list, list]:
        raw = []
        for entry in self.entries():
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
                        raw.append(dict(w, entry=entry, ctx=ctx, col=col, term=tid, val=v, how=how, stmt=tr.stmt,
                                        approx=tr.approx, hops=tr.hops))
        raw = self._contexts(raw)
        self.raw = raw
        state = self._state_terms(raw)
        rules, seen, rule_of = [], {}, []
        for r in raw:
            if r["how"] != "set" and r["term"] not in state:
                continue                                     # 생략·DEFAULT 열은 상태 열일 때만 효과
            ids = []
            for rule in self._rules(r):
                k = canon_json({x: y for x, y in rule.items() if x != "id"})
                if k not in seen:
                    rule["id"] = f"code.{len(rules) + 1}"
                    seen[k] = rule["id"]
                    rules.append(rule)
                ids.append(seen[k])
            for rid in ids:
                self._evidence(rid, r)
            rule_of.append((r, ids))
        paths = self._paths(raw, state) + self.extra_paths
        reads = self._reads(rule_of, rules, state, paths)
        return rules, paths, reads

    def _evidence(self, rid, r) -> None:
        """규칙 근거(§10.5): 진입점 → 효과 경로의 걸음마다 (노드, 파일:줄, 호출 방식)과 끝 문장. 규칙마다 상한까지만
        (설정 `evidence_trails`), 같은 경로는 한 번. 규칙 자체에는 넣지 않는다(규칙 바이트·중복 제거가 그대로)."""
        lst = self.evidence.setdefault(rid, [])
        cap = self.cfg.get("evidence_trails", 3)
        if len(lst) >= cap:
            return
        steps = []
        for h in r.get("hops") or ():
            n = self.g.node(h.src) or {}
            where = f"{n.get('system') or ''}:{n.get('file') or ''}".strip(":")
            steps.append({"node": h.src, "via": h.via, "at": f"{where}:{h.line}" if h.line is not None else where})
        n = self.g.node(r["stmt"]) or {}
        where = f"{n.get('system') or ''}:{n.get('file') or ''}".strip(":")
        ev = {"entry": r["entry"], "statement": r["stmt"], "statement_at": f"{where}:{n['line']}" if n.get("line") else where,
              "steps": steps}
        if ev not in lst:
            lst.append(ev)

    # ---------------------------------------------------------------- 맥락(§9.7)
    def _contexts(self, raw) -> list:
        """사업 맥락이 없는 쓰기: 사업 키 값이 프로필의 사업 코드 표에 있으면 그 사업, 아니면 같은 쓰기 대상(용어)을 쓰는
        다른 사업마다 맥락 원자를 붙여 그 사업의 판정에 넣는다. 같은 대상이 없으면 맥락 미상으로 둔다."""
        biz_prog = self.profile.get("business_programs") or {}
        for r in raw:
            if "program" in r["ctx"]:
                continue
            for t in self.biz_terms:
                v = r["keys"].get(t)
                if v and len(v) == 1 and str(v[0]) in biz_prog:
                    r["ctx"] = dict(r["ctx"], program=biz_prog[str(v[0])])
        progs: dict = {}
        for r in raw:
            if r["ctx"].get("program"):
                progs.setdefault(r["term"], set()).add(r["ctx"]["program"])
        out = []
        for r in raw:
            ps = progs.get(r["term"]) if "program" not in r["ctx"] else None
            if not ps:
                out.append(r)
                continue
            atom = self._ctx_atom(r)
            self.ledger.append({"kind": "context_atom", "entry": r["entry"], "stmt": r["stmt"], "text": atom.text,
                                "programs": sorted(ps)})
            for prog in sorted(ps):
                out.append(dict(r, ctx=dict(r["ctx"], program=prog), conds=list(r["conds"]) + [atom]))
        return out

    def _ctx_atom(self, r) -> Atom:
        for t in sorted(self.biz_terms):
            o = r["key_origins"].get(t)
            if o:
                return Atom("context", f"사업 = {o.get('text') or '?'}", Origin(o["source"], RowBinding("self")),
                            side="code")
        return Atom("context", f"맥락 미상: {r['entry']}", Origin(f"entry:{r['entry']}", RowBinding("self")),
                    side="code")

    # ---------------------------------------------------------------- 상태 열·쓰기 경로·읽기(§9.7)
    def _state_terms(self, raw) -> set:
        """상태 열: 어떤 경로가 쓰고, 다른 효과의 조건(또는 자기 쓰기의 원래 상태 조건)이 읽는 용어."""
        written = {r["term"] for r in raw if self._domain(r["term"]) in DECIDE_DOMAINS}   # 상태 열은 코드·참거짓 열
        out = set()
        for r in raw:
            for tid, c in r["parts"]:
                for p in _walk_preds(c):
                    if p.term in written:
                        out.add(p.term)
            for c in r["conds"]:
                for p in _walk_preds(c):
                    if p.term in written and p.term != r["term"]:
                        out.add(p.term)
        return out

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

    def _paths(self, raw, state) -> list:
        out = []
        for r in raw:
            tid = r["term"]
            if tid not in state:
                continue
            v = r["val"]
            pid = f"W{len(out) + 1}"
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
            r["path"] = pid
            out.append(d)
        for tid, col, entry, ctx, stmt in self.pending_unresolved:
            if tid in state:
                out.append({"id": f"W{len(out) + 1}", "column": col, "values": None, "via": "expr", "cond": True,
                            "context": dict(ctx), "resolved": False, "current": "none", "sites": [stmt],
                            "effect": {"term": tid, "values": None}})
        return out

    def _reads(self, rule_of, rules, state, paths) -> list:
        """상태 술어를 조건에 둔 규칙 → 읽기(같은 술어·키·현재 행·자기 경로끼리 묶음)."""
        by_id = {r["id"]: r for r in rules}
        groups = {}
        for r, ids in rule_of:
            for rid in ids:
                rule = by_id[rid]
                for p in _walk_preds(cond_from_json(rule["when"])):
                    if p.term not in state:
                        continue
                    meta = (r.get("read_meta") or {}).get(canon_json(cond_to_json(p)))
                    if meta is not None:                     # 다른 테이블의 EXISTS 읽기(§9.6)
                        of_path, keys, cur, mode, table = None, meta["keys"] or None, None, meta["mode"], meta["table"]
                    else:
                        of_path = r.get("path") if p.term == r["term"] else None
                        keys = r["keys"] or None
                        cur = cond_to_json(r["current_filter"]) if r["current_filter"] is not None else None
                        mode, table = "row", r["table"]
                    k = canon_json([cond_to_json(p), keys, cur, of_path, mode])
                    g = groups.setdefault(k, {"pred": p, "keys": keys, "current": cur, "of_path": of_path, "mode": mode,
                                              "column": self._col_of(p.term, table), "rules": set()})
                    g["rules"].add(rid)                      # 집합: 큰 묶음에서 목록 검사가 제곱 시간이 됨
        out = []
        for i, (_, g) in enumerate(sorted(groups.items()), 1):
            p = g["pred"]
            d = {"id": f"R{i}", "column": g["column"], "op": p.op, "term": p.term, "pred": cond_to_json(p),
                 "rules": sorted(g["rules"])}
            if p.value is not None:
                d["value"] = list(p.value) if isinstance(p.value, tuple) else p.value
            if g["keys"]:
                d["keys"] = g["keys"]
            if g["current"] is not None:
                d["current"] = g["current"]
            if g["of_path"]:
                d["of_path"] = g["of_path"]
            if g["mode"] != "row":
                d["mode"], d["members"] = g["mode"], False
            out.append(d)
        return out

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
