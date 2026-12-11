"""경로 탐색: 진입점·맥락(메뉴)과 진입점에서 문장까지 그래프를 걷는 경로 합성(§9.6)."""
from __future__ import annotations


from ..e2e import Unsupported
from ..ir import TRUE, Atom

from .base import ENTRY_KINDS, FREE_VIAS, GUARDED_VIAS, Hop, Trail
from .rowcheck import _CodeGuards


class PathsMixin:
    """경로 탐색: 진입점·맥락(메뉴)과 진입점에서 문장까지 그래프를 걷는 경로 합성(§9.6). `CodeSide`가 상속한다."""

    # ---------------------------------------------------------------- 진입점과 맥락
    def entries(self):
        return self.g.of_kind(*ENTRY_KINDS)

    def owner(self, entry) -> list:
        """메뉴 표의 열쇠 후보(앞이 우선): 노드 ID, 시스템:파일[#잡], 파일[#잡]."""
        n = self.g.node(entry) or {}
        f = n.get("file") or ""
        if n.get("kind") == "batch_job":
            f = f"{f}#{entry.split('#', 1)[1]}"
        return [entry, f"{n.get('system')}:{f}", f]

    def context(self, entry):
        menu = self.profile.get("menu") or {}
        for k in self.owner(entry):
            if k in menu:
                ctx = dict(menu[k])
                return {x: ctx[x] for x in ("program", "stage") if ctx.get(x) is not None}
        return None

    # ---------------------------------------------------------------- 경로
    def trails(self, entry) -> list:
        out: list = []
        self._walk(entry, entry, [], [], [], set(), 0, out, {})
        return out

    def _walk(self, entry, node, hops, conds, approx, seen, depth, out, meta):
        if depth > self.cfg["max_depth"] or len(out) >= self.cfg["max_trails"]:
            self.stats["truncated"] += 1
            self.ledger.append({"kind": "truncated", "entry": entry, "at": node})
            return
        if node.startswith("sql:"):
            out.append(Trail(entry, list(hops), list(conds), node, list(approx), dict(meta)))
            return
        for e in self.g.out(node):
            lines = (self.g.sites(node, e["to"], e["via"]) or [e["line"]]) if e["via"] in GUARDED_VIAS else [e["line"]]
            for line in lines:
                self._step(entry, node, e, line, hops, conds, approx, seen, depth, out, meta)

    def _step(self, entry, node, e, line, hops, conds, approx, seen, depth, out, meta):
        via, nxt = e["via"], e["to"]
        m = {}
        if via in FREE_VIAS:
            c, ap = TRUE, None
        elif via in GUARDED_VIAS and line is not None:
            self._meta_sink = {}
            try:
                c, ap = _CodeGuards(self, node, (entry, hops, conds, approx, meta)).at(line), None
                m = self._meta_sink
            except Unsupported as x:
                self.stats["loop_approx"] += 1
                c = Atom("unknown", f"지배 조건 미상: {x}", None, site=f"{node}@{line}", side="code")
                ap = str(x)
            finally:
                self._meta_sink = None
        else:
            if via == "statement_literal":
                self.ledger.append({"kind": "statement_not_via_dao", "entry": entry, "at": node, "stmt": nxt})
            return
        key = (nxt, line)
        if key in seen:
            return
        self._walk(entry, nxt, hops + [Hop(node, via, line, nxt)], conds + [c],
                   approx + ([ap] if ap else []), seen | {key}, depth + 1, out, dict(meta, **m) if m else meta)
