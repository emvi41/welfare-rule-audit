"""SQL 행 해석: WHERE·키·현재 행, 하위 질의·EXISTS·스칼라, 가구원 주체와 원자 출처(§9.6)."""
from __future__ import annotations

import re

from ... import codeatoms as ca
from .. import sql3
from ..e2e import _split_commas, norm_name
from ..ir import TRUE, Atom, Exists, Origin, Pred, RowBinding, canon_json, cond_to_json, normalize_text
from ..substitute import conj

from .base import DECIDE_DOMAINS, Val, _lit, _walk_atoms, _walk_preds


def _parse_write(kind, sql):
    if kind == "update":
        m = _UPDATE.match(sql)
        if not m:
            return None, [], ""
        sets = []
        for x in _split_commas(m.group(2)):
            if "=" not in x:
                return None, [], ""
            a, b = x.split("=", 1)
            sets.append((a.strip(), b.strip()))
        return m.group(1).upper(), sets, m.group(3) or ""
    m = _INSERT.match(sql)
    if not m:
        return None, [], ""
    cols = [c.strip() for c in m.group(2).split(",")]
    vals = _split_commas(m.group(3))
    if len(cols) != len(vals):
        return None, [], ""
    return m.group(1).upper(), list(zip(cols, [v.strip() for v in vals])), ""


def _sql_lit(v: str):
    v = v.strip()
    if v.startswith("'") and v.endswith("'"):
        return v[1:-1].replace("''", "'"), True
    if re.fullmatch(r"-?\d+(?:\.\d+)?", v):
        return (float(v) if "." in v else int(v)), True
    return None, False


def _split_and(where: str) -> list:
    if not where.strip():
        return []
    joins: list = []
    parts = ca._split_top(where, ("AND", "OR"), joins)
    if any(j.upper() == "OR" for j in joins):
        return [where]
    return [p.strip() for p in parts]


_UPDATE = re.compile(r"^\s*UPDATE\s+([\w$#.]+)(?:\s+\w+)?\s+SET\s+(.*?)(?:\s+WHERE\s+(.*))?\s*$", re.I | re.S)


_INSERT = re.compile(r"^\s*INSERT\s+INTO\s+([\w$#.]+)\s*\((.*?)\)\s*VALUES\s*\((.*)\)\s*$", re.I | re.S)


class SqlRowsMixin:
    """SQL 행 해석: WHERE·키·현재 행, 하위 질의·EXISTS·스칼라, 가구원 주체와 원자 출처(§9.6). `CodeSide`가 상속한다."""

    # ---------------------------------------------------------------- 하위 질의·가구원 주체(§9.6)
    _SUBQ = re.compile(r"\s*SELECT\s+(?P<sel>.+?)\s+FROM\s+(?P<tab>[\w.$#]+)(?:\s+(?:AS\s+)?(?P<al>(?!WHERE\b)[\w$#]+))?"
                       r"(?:\s+WHERE\s+(?P<where>.+))?\s*", re.I | re.S)

    # ---------------------------------------------------------------- 문장 → 조건·효과
    def _bind_key(self, text):
        m = re.fullmatch(r"\s*[#$]\{\s*([\w.]+)[^}]*\}\s*", text)
        return m.group(1) if m else None

    def _resolver(self, trail, site, rowsel_keys, table=None, select=()):
        """table을 주면 용어가 아닌 열의 원자는 그 테이블의 신청자 행(행 선택 select) 출처로 만든다(§6)."""
        cs = self

        class R(sql3.Resolver):
            def operand(self, text):
                k = cs._bind_key(text)
                if k is not None:
                    v = cs.value(trail, k)
                    return ("const", v.value) if v.kind == "lit" else None
                tid = cs.gloss.term_of(text.split(".")[-1])
                return ("term", tid, cs.gloss.subject(tid)) if tid else None

            def exists(self, body, neg):
                return cs._exists(trail, site, body)

            def origin(self, text):
                cols = cs._cols(text)
                if table is None or not cols:
                    return None
                return cs._row_origin(table, cols, "self", select)
        return R(site=site)

    def _subquery(self, body):
        """조인 없는 하위 질의 → 테이블·별칭·신청자 결속·관계 코드·ROWNUM·구성원 정의 조각·나머지 조각. 모양이 다르면 None."""
        m = self._SUBQ.fullmatch(body.strip())
        if not m:
            return None
        tab = m["tab"].split(".")[-1].upper()
        names = [x for x in (m["al"], m["tab"].split(".")[-1]) if x]
        mt = self.members.get(tab)
        info = {"table": tab, "bound": False, "rels": None, "rownum": [], "member": [], "rest": [],
                "sel": self._unqual(m["sel"].strip(), names), "keys": {}}
        member_def = {normalize_text(x).upper() for x in (mt or {}).get("membership") or ()}
        for part in _split_and(m["where"] or ""):
            q = self._unqual(part.strip(), names)
            mm = re.fullmatch(r"([\w$#]+)\s*=\s*(.+)", q, re.S)
            if mm:
                col, rhs = mm.group(1), mm.group(2).strip()
                if norm_name(col) in self.keys and (self._bind_key(rhs) is not None
                                                     or norm_name(rhs.split(".")[-1]) in self.keys):
                    info["bound"] = True                      # 신청자 결속(바깥 행 또는 매개변수)
                    continue
                info["keys"][col.upper()] = rhs
            if re.fullmatch(r"ROWNUM\s*(=|<=|<)\s*\d+", q, re.I):
                info["rownum"].append(q)
                continue
            if mt and mt.get("relation"):
                mr = re.fullmatch(rf"{re.escape(mt['relation'])}\s*(=|IN)\s*(.+)", q, re.I | re.S)
                if mr:
                    lits = [x.strip() for x in _split_commas(mr.group(2).strip().strip("()"))]
                    vals = [_sql_lit(x) for x in lits]
                    if all(ok for _, ok in vals):
                        info["rels"] = [str(v) for v, _ in vals]
                        continue
            if normalize_text(q).upper() in member_def:
                info["member"].append(q)
                continue
            info["rest"].append(q)
        return info

    @staticmethod
    def _unqual(text, names):
        for n in names:
            text = re.sub(rf"(?<![\w$#.]){re.escape(n)}\.", "", text)
        return text

    def _member_role(self, info):
        """가구원 행의 주체·행 역할: 관계 코드 없음 → (any, member), 본인 코드 → (self, self), 관계 c → (any:rel:c, rel:c)."""
        mt = self.members[info["table"]]
        codes = info["rels"]
        if codes is None:
            return "any", "member"
        if len(codes) == 1 and codes[0] in {str(x) for x in mt.get("self_codes") or ()}:
            return "self", "self"
        names = {(mt.get("relations") or {}).get(c, c) for c in codes}
        if len(names) != 1:
            return None
        rel = f"rel:{names.pop()}"
        return f"any:{rel}", rel

    def _member_def_ok(self, info):
        mt = self.members[info["table"]]
        want = {normalize_text(x).upper() for x in mt.get("membership") or ()}
        return {normalize_text(x).upper() for x in info["member"]} == want

    def _member_resolver(self, trail, site, subject, origin):
        cs = self

        class R(sql3.Resolver):
            def operand(self, text):
                k = cs._bind_key(text)
                if k is not None:
                    v = cs.value(trail, k)
                    return ("const", v.value) if v.kind == "lit" else None
                tid = cs.gloss.term_of(text.split(".")[-1])
                return ("term", tid, subject) if tid else None

            def origin(self, text):
                return origin(text)

            def exists(self, body, neg):
                return None
        return R(site=site)

    def _row_origin(self, table, cols, role, select=()):
        """출처 = 테이블 열 + 행 결속(행 역할·행 선택 술어, §6). 같은 열·같은 행이면 문장이 달라도 같은 원자다."""
        return Origin(f"table:{table}.{','.join(sorted(set(cols))) or '*'}", RowBinding(role, tuple(select)))

    @staticmethod
    def _cols(text):
        return [w.upper() for w in re.findall(r"[A-Za-z_][\w$#]*", re.sub(r"'[^']*'", "", text))
                if w.upper() not in sql3.KEYWORDS]

    def _exists(self, trail, site, body):
        """EXISTS(가구원 행 ∧ φ)의 T 조건(§9.6): 관계·구성원 정의는 주체로 흡수, 남은 업무 술어가 하나면 양화 술어,
        관계만 있으면 존재 술어, 그 밖은 묶음 opaque. 신청자 결속·결속 규칙을 정하지 못하면 None(위치 원자)."""
        info = self._subquery(body)
        if info is None or not info["bound"]:
            return None
        if info["table"] not in self.members:
            return self._exists_own(trail, site, info)
        role = self._member_role(info)
        if role is None:
            return None
        subj, rrole = role
        rest = " AND ".join(info["rest"])
        text = "EXISTS(" + (rest or "*") + ")"
        if not self._member_def_ok(info):
            return Atom("unknown", text, self._row_origin(info["table"], self._cols(rest), rrole, info["member"]),
                        side="code", reason="구성원 정의 다름")
        if not info["rest"]:
            return TRUE if subj in ("self", "any") else Exists(rrole)
        res = self._member_resolver(trail, site, subj,
                                    lambda t: self._row_origin(info["table"], self._cols(t), rrole))
        c = sql3.filter_cond(rest, res)
        if subj == "self" or (isinstance(c, Pred) and c.subject == subj):
            return c
        return Atom("unknown", text, self._row_origin(info["table"], self._cols(rest), rrole), side="code")

    def _exists_own(self, trail, site, info):
        """EXISTS(신청자 행 ∧ φ)(가구원 테이블 아님, §9.6): 키가 모두 정해지면 그 행의 술어(row), 키가 빠지면 신청자의 여러
        키 행을 도는 ∃ 읽기(exists). 읽기의 키·방식은 효과 기록(read_meta)으로 넘겨 상태 읽기가 쓴다(§9.7). 코드·참거짓이
        아닌 용어를 키가 빠진 행에서 읽으면 한 값이 아니므로 행 미결정 원자다."""
        table = info["table"]
        if not info["rest"]:
            return None
        keys = {}
        for tid in sorted(self._key_terms(table)):
            col = next((c for c in info["keys"] if self.gloss.term_of(c) == tid), None)
            if col is None:
                keys[tid] = None
                continue
            v = self._sql_value(trail, info["keys"][col])
            keys[tid], _ = self._key_vals(v, trail, info["keys"][col])
        info["rest"] = [q for q in info["rest"] if not any(re.fullmatch(rf"{re.escape(c)}\s*=.*", q, re.I | re.S)
                                                           for c in info["keys"]
                                                           if self.gloss.term_of(c) in keys)]
        rest = " AND ".join(info["rest"])
        mode = "row" if all(v is not None for v in keys.values()) else "exists"
        sel = [f"{c} = {info['keys'][c]}" for c in sorted(info["keys"]) if self.gloss.term_of(c) in keys]
        c = sql3.filter_cond(rest, self._resolver(trail, site, self.keys, table, sel)) if rest else TRUE
        preds = list(_walk_preds(c))
        if mode == "exists" and (list(_walk_atoms(c)) or any(self._domain(p.term) not in DECIDE_DOMAINS for p in preds)):
            return Atom("unknown", f"EXISTS({rest})", self._row_origin(info["table"], self._cols(rest), "self",
                                                                     [f"{k} 조건 없음" for k, v in keys.items() if v is None]),
                        side="code", reason="행 미결정")
        if self._meta_sink is not None:
            for p in preds:
                self._meta_sink[canon_json(cond_to_json(p))] = {"keys": {k: v for k, v in keys.items()}, "mode": mode,
                                                               "table": table}
        self.ledger.append({"kind": "exists_read", "at": site, "table": table, "mode": mode,
                            "missing_keys": sorted(k for k, v in keys.items() if v is None)})
        return c

    def _scalar(self, trail, site, body, op, rhs):
        """`(SELECT 열 FROM …) op 값`: 행 하나가 정해지면(본인 행·1인 관계·모든 키 같음) 그 행의 술어, 아니면 행 미결정 원자."""
        info = self._subquery(body)
        if info is None or not re.fullmatch(r"[\w$#]+", info["sel"]):
            return None
        col = info["sel"]
        text = f"({col}) {op} {rhs}"
        sel = info["rownum"] + info["rest"]
        if info["table"] in self.members and info["bound"]:
            role = self._member_role(info)
            if role is None:
                return None
            subj, rrole = role
            if not self._member_def_ok(info):
                return Atom("unknown", text, self._row_origin(info["table"], [col], rrole, info["member"]), side="code",
                            reason="구성원 정의 다름")
            mt = self.members[info["table"]]
            single = subj == "self" or rrole.split(":", 1)[1] in {str(x) for x in mt.get("single") or ()}
            if single and not info["rest"]:
                res = self._member_resolver(trail, site, subj,
                                            lambda t: self._row_origin(info["table"], self._cols(t), rrole))
                return sql3.filter_cond(f"{col} {op} {rhs}", res)
            return Atom("unknown", text, self._row_origin(info["table"], [col], rrole, sel), side="code", reason="행 미결정")
        return self._lookup_atom(info, site, text, [col], sel)

    def _lookup_atom(self, info, site, text, cols, sel):
        """한 값 읽기(기준 테이블 등): 테이블 키가 모두 같음 조건으로 정해지지 않으면 행 미결정 원자."""
        spec = self.tables.get(info["table"]) or {}
        keys = [k for k in spec.get("keys") or () if norm_name(k) not in self.keys or not info["bound"]]
        pinned = bool(spec.get("keys")) and not info["rownum"] and all(k in info["keys"] for k in keys)
        select = sel + [f"{k} = {v}" for k, v in sorted(info["keys"].items())]
        return Atom("unknown", text, self._row_origin(info["table"], cols, "self" if info["bound"] else "lookup", select),
                    side="code", reason=None if pinned else "행 미결정")

    # ---------------------------------------------------------------- 행 선택(키·현재 행, §9.7)
    def _key_terms(self, table):
        """쓰는 행을 고르는 키 열의 용어: 테이블 명세의 키(신청자 결속 열 제외)와 프로필의 사업 키 용어."""
        spec = self.tables.get(table) or {}
        out = {self.gloss.term_of(k) for k in spec.get("keys") or () if norm_name(k) not in self.keys}
        cols = set(spec.get("columns") or ())
        for t in self.biz_terms:
            if not cols or any(self.gloss.term_of(c) == t for c in cols):
                out.add(t)
        out.discard(None)
        return out - self.cur_terms

    def _cur_col(self, table):
        spec = self.tables.get(table) or {}
        return next((c for c in spec.get("columns") or () if self.gloss.term_of(c) in self.cur_terms), None)

    def _key_vals(self, v: Val, trail=None, text=""):
        if v.kind == "lit":
            return [v.value], None
        if v.kind == "choice":
            return list(v.items), None
        k = self._bind_key(text.strip()) if text else None
        src = v.origin or (f"param:{trail.entry}#{k}" if trail is not None and k else f"param:{v.reason}")
        return None, {"source": src, "row": {"role": "self", "select": []}, "text": text.strip()}

    def _cur_rel(self, text):
        """`(SELECT MAX(차수) …)`·`MAX(차수) + 1` 꼴 → ("max", 더하는 수) 또는 None."""
        t = re.sub(r"\s+", " ", text.strip())
        while t.startswith("(") and t.endswith(")"):
            t = t[1:-1].strip()
        m = re.fullmatch(r"(?:SELECT\s+)?(?:NVL\s*\(\s*)?MAX\s*\(\s*([\w.]+)\s*\)(?:\s*,\s*0\s*\))?\s*(?:\+\s*(\d+))?"
                         r"(?:\s+FROM\s+.*)?", t, re.I | re.S)
        if not m or self.gloss.term_of(m.group(1).split(".")[-1]) not in self.cur_terms:
            return None
        sub = re.search(r"\bWHERE\b(.*)$", t, re.I | re.S)
        if re.search(r"\bFROM\b", t, re.I) and not (
                sub and any(norm_name(x.split(".")[-1]) in self.keys for x in re.findall(r"[\w$#.]+", sub.group(1)))):
            return None                       # 신청자 키로 묶지 않은 MAX는 그 사람의 최종 차수가 아니다
        return int(m.group(2) or 0)

    def _cur_value(self, trail, text, kind):
        """INSERT·UPDATE가 현재 행 열에 넣는 값 → current 방식."""
        r = self._cur_rel(text)
        if r is not None and r > 0:
            return "new_latest"
        return "unknown"

    def _where(self, trail, where, site, table=None):
        """WHERE → (조각 [(열 용어 또는 None, 조건)], 키 {용어: 값 목록|None}, 키 출처, 현재 행 방식, 현재 행 조건)."""
        parts, keys, korig, cur, cfilter = [], {}, {}, None, None
        kterms = self._key_terms(table) if table else set()
        sel = []
        for part in _split_and(where):
            m = re.fullmatch(r"([\w.]+)\s*=\s*(.+)", part.strip(), re.S)
            if m and self.gloss.term_of(m.group(1).split(".")[-1]) in kterms:
                sel.append(f"{m.group(1).split('.')[-1].upper()} = {m.group(2).strip()}")
        res = self._resolver(trail, site, self.keys, table, sel)
        for part in _split_and(where):
            sq = re.fullmatch(r"\(\s*(SELECT\b.+)\)\s*(=|<>|!=|<=|>=|<|>)\s*(.+)", part.strip(), re.S | re.I)
            if sq:
                c = self._scalar(trail, site, sq.group(1), sq.group(2), sq.group(3).strip())
                if c is not None:
                    ts = {x.term for x in _walk_preds(c)}
                    parts.append((next(iter(ts)) if len(ts) == 1 else None, c))
                    continue
            m = re.fullmatch(r"([\w.]+)\s*(=|<>|!=|<=|>=|<|>)\s*(.+)", part.strip(), re.S)
            col = m.group(1).split(".")[-1] if m else None
            tid = self.gloss.term_of(col) if col else None
            if m and m.group(2) == "=" and norm_name(col) in self.keys and self._bind_key(m.group(3).strip()) is not None:
                continue                                            # 신청자 결속(같은 행)
            if tid in self.cur_terms:
                rel = self._cur_rel(m.group(3))
                op = {"!=": "!=", "<>": "!="}.get(m.group(2), m.group(2))
                if rel is None:
                    cur = "unknown"
                else:
                    cfilter = conj(cfilter or TRUE, Pred(tid, "self", op, -rel))
                    cur = "filter"
                continue
            if tid in kterms and m.group(2) == "=":
                v = self._sql_value(trail, m.group(3))
                keys[tid], o = self._key_vals(v, trail, m.group(3))
                if o:
                    korig[tid] = o
                continue
            c = sql3.filter_cond(part, res)
            ts = {x.term for x in _walk_preds(c)}
            parts.append((next(iter(ts)) if len(ts) == 1 else None, c))
        return parts, keys, korig, cur, cfilter

    def _sql_value(self, trail, text, colspec=None) -> Val:
        t = text.strip()
        k = self._bind_key(t)
        if k is not None:
            return self.value(trail, k)
        if t.upper() == "NULL":
            cs = colspec or {}
            if cs.get("default_on_null") and cs.get("default") is not None:     # DEFAULT ON NULL(§9.7)
                v, ok = _sql_lit(cs["default"])
                return _lit(v) if ok else Val("unknown", reason=f"DEFAULT 식 {cs['default']}")
            return _lit(None)
        if t.upper() == "DEFAULT":
            d = (colspec or {}).get("default")
            if d is None:
                return _lit(None)
            v, ok = _sql_lit(d)
            return _lit(v) if ok else Val("unknown", reason=f"DEFAULT 식 {d}")
        v, ok = _sql_lit(t)
        if ok:
            return _lit(v)
        return Val("unknown", reason=f"SQL 식 값 {t}")
