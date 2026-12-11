"""DAO 조회 결과의 행 존재 검사 → ∃·¬∃(§9.6 "행이 있는지만 쓰면 ∃", M4.5)."""
from __future__ import annotations

import copy
import re

from ..e2e import Guards, Unsupported
from ..ir import Atom, Not, Or
from ..substitute import conj

from .base import CodeError, GUARDED_VIAS, Hop, Trail, _FLIP


def _nonzero(op, v):
    """`건수 op v`가 '건수 > 0'과 같으면 True, '건수 = 0'과 같으면 False, 그 밖은 None(건수는 0 이상 정수)."""
    if v == 0:
        return {">": True, "!=": True, "=": False, "<=": False}.get(op)
    if v == 1:
        return {">=": True, "<": False}.get(op)
    return None


def _exists_body(sql, count=False):
    """SELECT 문장 → ∃ 하위 질의 본문(정렬은 버림). 묶음·합집합 등 행 존재가 WHERE만으로 정해지지 않으면 None.
    count면 선택 목록이 COUNT 하나여야 한다."""
    s = " ".join(sql.split())
    if re.search(r"\b(GROUP\s+BY|HAVING|UNION|INTERSECT|MINUS|CONNECT\s+BY|FETCH|OFFSET)\b", s, re.I):
        return None
    s = re.sub(r"\s+ORDER\s+BY\s+.*$", "", s, flags=re.I)
    m = re.match(r"\s*SELECT\s+(.+?)\s+FROM\s", s, re.I | re.S)
    if m is None:
        return None
    if count and not re.fullmatch(r"COUNT\s*\(\s*(\*|1|[\w.$#]+)\s*\)", m.group(1).strip(), re.I):
        return None
    return s


class _CodeGuards(Guards):
    """호출 지점의 지배 조건(§9.6 메서드 안)에 DAO 조회 결과의 행 존재 검사(∃)를 더한다. ctx는 그 지점까지의 경로."""

    def __init__(self, cs, node, ctx):
        src, fn = cs.fn_of(node)
        super().__init__(src, fn, cs.gloss, cs.profile)
        self.cs, self.node, self.ctx = cs, node, ctx

    def cond(self, n, depth=0):
        if depth <= 30 and n is not None:
            c = self.cs._row_check(self, n)
            if c is not None:
                return c
        return super().cond(n, depth)


_SIZE_OPS = {">": ">", ">=": ">=", "<": "<", "<=": "<=", "==": "=", "!=": "!="}


class RowCheckMixin:
    """DAO 조회 결과의 행 존재 검사 → ∃·¬∃(§9.6 "행이 있는지만 쓰면 ∃", M4.5). `CodeSide`가 상속한다."""

    def _dao_read(self, g: Guards, n):
        """이 호출이 DAO로 SELECT 문장 하나를 읽으면 그 한 값의 opaque 원자(행이 정해지지 않으면 행 미결정), 아니면 None."""
        node = getattr(g, "node", None)
        if node is None:
            return None
        line = g.src.span(n)[0]
        hits = [e["to"] for e in self.g.out(node) if e["to"].startswith("sql:") and e["via"] in GUARDED_VIAS
                and line in (self.g.sites(node, e["to"], e["via"]) or [e["line"]])]
        if len(hits) != 1:
            return None
        stmt = hits[0]
        try:
            kind, variants = self.statement(stmt)
        except Unsupported:
            kind, variants = None, []
        info = self._subquery(variants[0][0]) if kind == "select" and len(variants) == 1 and not variants[0][1] else None
        if info is None or not re.fullmatch(r"[\w$#]+", info["sel"]):
            return Atom("unknown", f"DB 읽기 {stmt}", None, site=stmt, side="code")
        col, sel = info["sel"], info["rownum"] + info["rest"]
        if info["table"] in self.members and info["bound"]:
            role = self._member_role(info)
            mt = self.members[info["table"]]
            single = role is not None and (role[0] == "self" or (role[1].split(":", 1)[-1] in
                                                                {str(x) for x in mt.get("single") or ()}))
            org = self._row_origin(info["table"], [col], role[1] if role else "member", sel)
            return Atom("unknown", col, org, side="code",
                        reason=None if single and not info["rownum"] and self._member_def_ok(info) else "행 미결정")
        return self._lookup_atom(info, stmt, col, [col], sel)

    # ---- DAO 조회 결과의 행 존재 검사(§9.6 "행이 있는지만 쓰면 ∃")
    def _row_check(self, g, n):
        """`행 == null`·`목록.isEmpty()`·`목록.size() op N`·`건수 op N`(COUNT 조회)이 이 메서드의 DAO 조회 결과를 보면
        그 SELECT의 ∃ 조건(동적 SQL 갈래마다)으로 바꾼다. 해당하지 않으면 None(보통 처리)."""
        t = n.type
        if t == "binary_expression":
            op = g.src.text(n.child_by_field_name("operator"))
            left, right = n.child_by_field_name("left"), n.child_by_field_name("right")
            if op in ("==", "!="):
                for a, b in ((left, right), (right, left)):
                    if b is not None and b.type == "null_literal":
                        hit = self._dao_result(g, a)
                        if hit is None:
                            return None
                        ex = self._row_exists(g, hit, "one")
                        return None if ex is None else (Not(ex) if op == "==" else ex)
            for a, b, flip in ((left, right, False), (right, left, True)):
                v, ok = g._lit(b)
                if not ok or not isinstance(v, (int, float)) or op not in _SIZE_OPS:
                    continue
                o = _FLIP[_SIZE_OPS[op]] if flip else _SIZE_OPS[op]
                pos = _nonzero(o, v)
                if pos is None:
                    continue
                hit, how = self._size_of(g, a)
                if hit is None:
                    continue
                ex = self._row_exists(g, hit, how)
                return None if ex is None else (ex if pos else Not(ex))
            return None
        if t == "method_invocation":
            nm = n.child_by_field_name("name")
            al = n.child_by_field_name("arguments")
            if nm is not None and g.src.text(nm) == "isEmpty" and (al is None or not al.named_children):
                hit = self._dao_result(g, n.child_by_field_name("object"))
                ex = self._row_exists(g, hit, "list") if hit is not None else None
                return None if ex is None else Not(ex)
        return None

    def _size_of(self, g, n):
        """`목록.size()` → (조회, "list"), COUNT 조회 결과 → (조회, "count")."""
        n = self._unwrap(g, n)
        if n is not None and n.type == "method_invocation":
            nm = n.child_by_field_name("name")
            if nm is not None and g.src.text(nm) == "size":
                hit = self._dao_result(g, n.child_by_field_name("object"))
                return (hit, "list") if hit is not None else (None, None)
        hit = self._dao_result(g, n)
        return (hit, "count") if hit is not None else (None, None)

    def _unwrap(self, g, n, depth=0):
        """괄호·형 변환·값 보존 호출·한 번만 정해지는 지역 변수를 벗긴다."""
        while n is not None and depth < 12:
            depth += 1
            if n.type in ("parenthesized_expression", "cast_expression"):
                kids = [c for c in n.named_children if c.type not in ("type_identifier", "integral_type", "generic_type",
                                                                      "floating_point_type", "scoped_type_identifier")]
                n = kids[-1] if kids else None
            elif n.type == "identifier" and g.src.text(n) in g.env:
                n = g.env[g.src.text(n)]
            elif n.type == "method_invocation":
                callee, args = g._callee(n)
                if callee in g.preserving and len(args) == 1:
                    n = args[0]
                else:
                    return n
            else:
                return n
        return n

    def _dao_result(self, g, n):
        """식이 이 메서드에서 DAO로 SELECT 문장 하나를 부른 결과면 (호출 줄, 문장, DAO 메서드 노드 후보), 아니면 None."""
        n = self._unwrap(g, n)
        if n is None or n.type != "method_invocation":
            return None
        name = g.src.text(n.child_by_field_name("name"))
        line = g.src.span(n)[0]
        hits = [e for e in self.g.out(g.node) if e["to"].startswith("sql:") and e["via"] == "dao_call"
                and line in (self.g.sites(g.node, e["to"], e["via"]) or [e["line"]])
                and str((e.get("data") or {}).get("dao", "")).endswith("#" + name)]
        if len(hits) != 1:
            return None
        dao = str(hits[0]["data"]["dao"])
        return line, hits[0]["to"], dao

    def _dao_returns(self, g, hit):
        """DAO 메서드의 반환 형식: 소스가 있으면 선언(목록 형식이면 "list", 아니면 "one"), 없으면 프로필
        `mybatis.dao_methods[].returns`, 그래도 없으면 None."""
        line, _, dao = hit
        fqn, meth = dao.rsplit("#", 1)
        mb = self.plat.get("mybatis") or {}
        lists = set(mb.get("result_list_types") or ())
        for e in self.g.out(g.node):
            if e["via"] != "call" or not e["to"].startswith(f"java:{(self.g.node(g.node) or {}).get('system')}:{fqn}.{meth}("):
                continue
            if line not in (self.g.sites(g.node, e["to"], e["via"]) or [e["line"]]):
                continue
            try:
                dsrc, fn = self.fn_of(e["to"])
            except (Unsupported, CodeError):
                break
            ty = fn.child_by_field_name("type")
            if ty is None:
                break
            text = dsrc.text(ty)
            base = re.sub(r"<.*$", "", text).strip().split(".")[-1]
            return "list" if text.rstrip().endswith("]") or base in lists else "one"
        for d in mb.get("dao_methods") or ():
            if d.get("method") == meth and d.get("type") in (fqn, fqn.split(".")[-1]) and d.get("returns") in ("one", "list"):
                return d["returns"]
        return None

    def _row_exists(self, g, hit, how):
        """`_row_exists_calc`의 결과를 같은 입력(메서드, 조회, 검사 방식, 경로 맥락 전체)마다 한 번만 계산한다.
        같은 지배 조건이 갈래마다 되풀이 평가되므로(합성 측정: 호출 632회 중 서로 다른 입력 158) 다시 계산하지 않는다.
        계산 중 생긴 부수 효과(장부 항목, 통계 증가, ∃ 읽기 메타)를 기록해 두었다가 다시 쓸 때 그대로 되풀이하므로
        결과·장부·통계는 캐시가 없을 때와 같다."""
        entry, hops, conds, approx, meta = g.ctx
        key = (g.node, hit, how, entry, repr(hops), repr(conds), repr(approx), repr(sorted(meta.items(), key=repr)))
        cache = self.__dict__.setdefault("_rx_cache", {})
        hitc = cache.get(key)
        if hitc is None:
            n0, st0 = len(self.ledger), dict(self.stats)
            sink = self._meta_sink
            sk0 = dict(sink) if sink is not None else None
            res = self._row_exists_calc(g, hit, how)
            led = self.ledger[n0:]
            dst = {k: v - st0.get(k, 0) for k, v in self.stats.items() if v != st0.get(k, 0)}
            dsk = ({k: v for k, v in sink.items() if k not in sk0 or sk0[k] is not v}
                   if sink is not None and self._meta_sink is sink else None)
            cache[key] = (res, led, dst, dsk)
            return res
        res, led, dst, dsk = hitc
        self.ledger.extend(copy.deepcopy(led))
        for k, v in dst.items():
            self.stats[k] = self.stats.get(k, 0) + v
        if dsk and self._meta_sink is not None:
            self._meta_sink.update(copy.deepcopy(dsk))
        return res

    def _row_exists_calc(self, g, hit, how):
        """조회 hit의 행이 있음(∃) 조건. how: one(한 행 결과의 null 검사)·list(목록 비어 있음·크기)·count(COUNT 결과).
        반환 형식이 맞지 않거나(목록의 null 검사 등) 모르면 None(원자로 남음)."""
        line, stmt, _ = hit
        if how in ("one", "list"):
            ret = self._dao_returns(g, hit)
            if ret != how:
                self.ledger.append({"kind": "row_check_unmodeled", "at": f"{g.node}@{line}", "stmt": stmt,
                                    "reason": f"DAO 반환 형식 {ret or '미상'}에 {how} 검사"})
                return None
        try:
            kind, variants = self.statement(stmt)
        except Unsupported as x:
            self.ledger.append({"kind": "row_check_unmodeled", "at": f"{g.node}@{line}", "stmt": stmt, "reason": str(x)})
            return None
        if kind != "select":
            return None
        entry, hops, conds, approx, meta = g.ctx
        tr = Trail(entry, list(hops) + [Hop(g.node, "dao_call", line, stmt)], list(conds), stmt, list(approx), dict(meta))
        alts = []
        for sql, tests in variants:
            tc = [self._test_cond(tr, t, p, w) for t, p, w in tests]
            body = _exists_body(sql, how == "count")
            info = self._subquery(body) if body else None
            c = self._exists(tr, stmt, body) if info is not None else None
            if c is None:
                # 풀지 못한 ∃(키만 건 행·기준 테이블·조인 등): 같은 테이블·같은 WHERE면 문장이 달라도 같은 원자
                m = self._SUBQ.fullmatch(body) if body else None
                if info is not None and m is not None:
                    where = " ".join((m["where"] or "").split())
                    c = Atom("unknown", f"EXISTS({info['table']}: {where or '*'})",
                             self._row_origin(info["table"], self._cols(where), "self" if info["bound"] else "lookup"),
                             side="code")
                else:
                    c = Atom("unknown", f"행 존재: {stmt}", None, site=f"{stmt}@{line}", side="code")
            alts.append(conj(*tc, c))
        self.ledger.append({"kind": "row_check", "at": f"{g.node}@{line}", "stmt": stmt, "how": how})
        return alts[0] if len(alts) == 1 else Or(tuple(alts))
