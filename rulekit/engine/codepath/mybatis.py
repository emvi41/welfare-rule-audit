"""MyBatis 문장 그리기: `<include>` 풀기, 동적 SQL 갈래 펼치기, OGNL test → 조건(§9.5)."""
from __future__ import annotations

import copy
import itertools
import re
import xml.etree.ElementTree as ET

from ... import codeatoms as ca
from ..e2e import Unsupported
from ..ir import FALSE, TRUE, And, Atom, Cond, Not, Or, Pred

from .base import CodeError, _FLIP, _NoVal, _local


def _og_tokens(s: str) -> list:
    out, i = [], 0
    while i < len(s):
        m = _OG_TOK.match(s, i)
        if not m or m.end() == i:
            if s[i:].strip() == "":
                break
            raise _NoVal(f"OGNL 글자 {s[i:i + 10]!r}")
        k = m.lastgroup
        t = m.group(k)
        if k == "id" and t.lower() in _OG_WORDS:
            k, t = "op", _OG_WORDS[t.lower()]
        elif k == "id" and t in ("null", "true", "false"):
            k = "kw"
        out.append((k, t))
        i = m.end()
    return out


class _Ognl:
    """OGNL 조건식 → IR. 이름은 `name(key)`가 풀고(값·용어·None), 못 풀면 그 조건 전체를 원자로 둔다."""

    def __init__(self, text, name, opaque):
        self.toks, self.i, self.name, self.opaque, self.text = _og_tokens(text), 0, name, opaque, text

    def parse(self) -> Cond:
        c = self.or_()
        if self.i != len(self.toks):
            raise _NoVal("OGNL 끝")
        return c

    def peek(self):
        return self.toks[self.i] if self.i < len(self.toks) else (None, None)

    def or_(self):
        xs = [self.and_()]
        while self.peek() == ("op", "||"):
            self.i += 1
            xs.append(self.and_())
        return xs[0] if len(xs) == 1 else Or(tuple(xs))

    def and_(self):
        xs = [self.not_()]
        while self.peek() == ("op", "&&"):
            self.i += 1
            xs.append(self.not_())
        return xs[0] if len(xs) == 1 else And(tuple(xs))

    def not_(self):
        if self.peek() == ("op", "!"):
            self.i += 1
            return Not(self.not_())
        if self.peek() == ("op", "("):
            self.i += 1
            c = self.or_()
            if self.peek() != ("op", ")"):
                raise _NoVal("OGNL 괄호")
            self.i += 1
            return c
        return self.cmp()

    def operand(self):
        k, t = self.peek()
        self.i += 1
        if k == "str":
            return ("const", t[1:-1])
        if k == "num":
            return ("const", float(t) if "." in t else int(t))
        if k == "kw":
            return ("const", {"null": None, "true": True, "false": False}[t])
        if k == "id":
            return ("name", t)
        raise _NoVal(f"OGNL 피연산자 {t!r}")

    def cmp(self):
        start = self.i
        a = self.operand()
        k, t = self.peek()
        if k == "op" and t in _OG_CMP:
            self.i += 1
            b = self.operand()
            return self.compare(a, _OG_CMP[t], b, start)
        return self.compare(a, "=", ("const", True), start)

    def compare(self, a, op, b, start):
        text = " ".join(t for _, t in self.toks[start:self.i])
        if a[0] == "const" and b[0] == "name":
            a, b, op = b, a, _FLIP[op]
        if a[0] != "name" or b[0] != "const":
            return self.opaque(text)
        r = self.name(a[1])
        if r is None:
            return self.opaque(text)
        if r[0] == "const":
            v, k = r[1], b[1]
            if k is None or v is None:
                hit = (v is None) == (k is None) if op in ("=", "!=") else None
                if hit is None:
                    return self.opaque(text)
                return TRUE if hit == (op == "=") else FALSE
            try:
                ok = {"=": v == k, "!=": v != k, "<": v < k, "<=": v <= k, ">": v > k, ">=": v >= k}[op]
            except TypeError:
                return self.opaque(text)
            return TRUE if ok else FALSE
        _, term, subj = r
        if b[1] is None:
            return Pred(term, subj, "is_null" if op == "=" else "not_null") if op in ("=", "!=") else self.opaque(text)
        if isinstance(b[1], bool):
            return self.opaque(text)
        return Pred(term, subj, op, b[1])


_OG_TOK = re.compile(r"""\s*(?:(?P<str>'(?:[^'\\]|\\.)*'|"(?:[^"\\]|\\.)*")|(?P<num>-?\d+(?:\.\d+)?)
    |(?P<op>==|!=|<=|>=|&&|\|\||[<>!()])|(?P<id>[A-Za-z_$][\w$.]*(?:\(\))?))""", re.X)


_OG_WORDS = {"and": "&&", "or": "||", "not": "!", "eq": "==", "neq": "!=", "gt": ">", "gte": ">=", "lt": "<", "lte": "<="}


_OG_CMP = {"==": "=", "!=": "!=", "<": "<", "<=": "<=", ">": ">", ">=": ">="}


class MyBatisMixin:
    """MyBatis 문장 그리기: `<include>` 풀기, 동적 SQL 갈래 펼치기, OGNL test → 조건(§9.5). `CodeSide`가 상속한다."""

    # ---------------------------------------------------------------- 문장(동적 SQL 변형)
    def statement(self, stmt):
        """문장 노드 → (종류, [(그린 SQL, 갈래 [(test, 극성 또는 None, 위치)])]). 변형 수가 상한을 넘으면 Unsupported."""
        if stmt in self._stmts:
            return self._stmts[stmt]
        n = self.g.node(stmt)
        if n is None:
            raise Unsupported(f"문장 {stmt}의 노드 없음")
        system, rel = n["system"], n["file"]
        root = ET.fromstring(ca._blank_doctype(self.text(system, rel)))
        ns = root.get("namespace", "")
        full = stmt.split(":", 2)[2]
        el = next((x for x in root if _local(x.tag) and (f"{ns}.{x.get('id')}" if ns else x.get("id")) == full), None)
        if el is None:
            raise Unsupported(f"문장 {stmt}을 {rel}에서 찾지 못함")
        frags = self._fragments(system)
        tree = self._inline(el, frags, ns, {}, ())
        counter = itertools.count(1)
        variants = self._expand(tree, f"{rel}:{n.get('line')}", counter)
        if len(variants) > self.cfg["max_variants"]:
            raise Unsupported(f"동적 SQL 변형 {len(variants)}개(상한 {self.cfg['max_variants']}, {stmt})")
        out = []
        for t, tests in variants:
            sql, _ = ca._mybatis_sql(t, {}, ns)
            out.append((" ".join(sql.split()), tests))
        self._stmts[stmt] = (_local(el.tag), out)
        return self._stmts[stmt]

    def _fragments(self, system) -> dict:
        k = ("frags", system)
        if k not in self._stmts:
            frags = {}
            for sid in self.g.of_kind("statement"):
                nd = self.g.node(sid)
                if nd["system"] != system:
                    continue
                try:
                    root = ET.fromstring(ca._blank_doctype(self.text(system, nd["file"])))
                except (ET.ParseError, CodeError):
                    continue
                ns = root.get("namespace", "")
                for x in root:
                    if _local(x.tag) == "sql" and x.get("id"):
                        frags[f"{ns}.{x.get('id')}" if ns else x.get("id")] = ET.tostring(x, encoding="unicode")
            self._stmts[k] = frags
        return self._stmts[k]

    def _inline(self, el, frags, ns, props, trail):
        """`<include>`를 조각 내용으로 바꾼 사본(조각은 이름 없는 `frag` 요소, 렌더러가 그대로 이어 붙인다)."""
        new = ET.Element(el.tag, dict(el.attrib))
        new.text, new.tail = el.text, el.tail
        for c in el:
            if not isinstance(c.tag, str):
                continue
            if _local(c.tag) == "include":
                refid = ca._PROP.sub(lambda m: props.get(m.group(1), m.group(0)), c.get("refid") or "")
                full = refid if "." in refid or not ns else f"{ns}.{refid}"
                sub = dict(props)
                for pr in c:
                    if _local(pr.tag) == "property" and pr.get("name"):
                        sub[pr.get("name")] = ca._PROP.sub(lambda m: props.get(m.group(1), m.group(0)),
                                                           pr.get("value") or "")
                w = ET.Element("frag")
                w.tail = c.tail
                if full in frags and full not in trail:
                    fe = self._inline(ca._fragment(frags[full], sub), frags,
                                      full.rsplit(".", 1)[0] if "." in full else ns, sub, trail + (full,))
                    w.text = fe.text
                    for x in fe:
                        w.append(x)
                else:
                    raise Unsupported(f"조각 {full}을 풀지 못함")
                new.append(w)
            else:
                new.append(self._inline(c, frags, ns, props, trail))
        return new

    def _expand(self, el, site, counter):
        """요소 하나의 변형 목록 [(요소, 갈래 조건 목록)]. `<if>`는 넣음·뺌, `<choose>`는 갈래 하나."""
        options_per_child = []
        for c in el:
            tag = _local(c.tag)
            if tag == "if":
                n = next(counter)
                where = f"{site}#if{n}"
                opts = [(self._empty(c.tail), [(c.get("test"), False, where)])]
                for cc, conds in self._expand(c, site, counter):
                    cc.tag = "frag"
                    opts.append((cc, [(c.get("test"), True, where)] + conds))
                options_per_child.append(opts)
            elif tag == "choose":
                n = next(counter)
                whens = [x for x in c if _local(x.tag) == "when"]
                other = next((x for x in c if _local(x.tag) == "otherwise"), None)
                opts = []
                for i, w in enumerate(whens):
                    pre = [(x.get("test"), False, f"{site}#choose{n}.{j}") for j, x in enumerate(whens[:i])]
                    for cc, conds in self._expand(w, site, counter):
                        cc.tag, cc.tail = "frag", c.tail
                        opts.append((cc, pre + [(w.get("test"), True, f"{site}#choose{n}.{i}")] + conds))
                allno = [(x.get("test"), False, f"{site}#choose{n}.{j}") for j, x in enumerate(whens)]
                if other is not None:
                    for cc, conds in self._expand(other, site, counter):
                        cc.tag, cc.tail = "frag", c.tail
                        opts.append((cc, allno + conds))
                else:
                    opts.append((self._empty(c.tail), allno))
                options_per_child.append(opts)
            else:
                options_per_child.append(self._expand(c, site, counter))
        out = []
        cap = self.cfg["max_variants"] + 1
        for combo in itertools.product(*options_per_child) if options_per_child else [()]:
            new = ET.Element(el.tag, dict(el.attrib))
            new.text, new.tail = el.text, el.tail
            conds = []
            for cc, cs in combo:
                new.append(copy.deepcopy(cc))
                conds += cs
            out.append((new, conds))
            if len(out) >= cap:
                break
        return out

    @staticmethod
    def _empty(tail):
        e = ET.Element("frag")
        e.tail = tail
        return e

    def _test_cond(self, trail, test, polarity, where) -> Cond:
        def name(key):
            v = self.value(trail, key)
            if v.kind == "lit":
                return ("const", v.value)
            tid = self.gloss.term_of(key)
            return ("term", tid, self.gloss.subject(tid)) if tid else None

        def opaque(text):
            return Atom("unknown", text, None, site=f"{where}:{text}", side="code")
        try:
            c = _Ognl(test or "", name, opaque).parse()
        except _NoVal:
            c = Atom("unknown", test or "", None, site=where, side="code")
        return c if polarity else Not(c)
