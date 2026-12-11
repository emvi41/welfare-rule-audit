"""SQL 조건식 → (참 집합 T, 거짓 집합 F) 쌍(설계도 4.8판 §10.0.6 코드(SQL)).

- 비교어 `t op k`: T = `t ≠ ⊥ ∧ t op k`, F = `t ≠ ⊥ ∧ ¬(t op k)`. IN은 원소마다 `=`의 OR(NULL 원소도 원소).
- AND: (T1 ∩ T2, F1 ∪ F2), OR: (T1 ∪ T2, F1 ∩ F2), NOT: T와 F를 바꾼다.
- IS NULL: (t = ⊥, t ≠ ⊥). NVL·COALESCE는 ⊥을 기본값으로 바꾼 뒤 평가. EXISTS: T = 안 조건, F = 그 여집합(unknown 없음).
- CASE WHEN c THEN a ELSE b: b 갈래는 T(c)의 여집합. DECODE는 NULL끼리도 같다고 본다(오라클 규칙).
- 걸러 내는 자리(WHERE·ON·HAVING·EXISTS 안·CASE WHEN)는 T만 통과한다: `filter_cond`.

열·매개변수를 용어로 바꾸는 일은 부르는 쪽의 `Resolver`가 한다. 바꾸지 못한 비교는 원자 쌍(T 원자, F 원자)이 된다.
두 원자는 독립이라 실제로 없는 조합(둘 다 참)도 허용하므로 결과는 넓은 쪽 근사다(하한은 좁게, 상한은 넓게).
"""
from __future__ import annotations

import re
from dataclasses import dataclass
from decimal import Decimal
from typing import Any

from .ir import FALSE, TRUE, And, Atom, Cond, Const, IRError, Not, Or, Origin, Pred, normalize_text


class SQLError(IRError):
    pass


# ---------------------------------------------------------------- 토큰

_TOK = re.compile(r"""
    (?P<ws>\s+)
  | (?P<str>'(?:[^']|'')*')
  | (?P<bind>[#$]\{[^}]*\}|\?|:[A-Za-z_]\w*)
  | (?P<num>\d+(?:\.\d+)?)
  | (?P<op><>|!=|\^=|<=|>=|\|\||[=<>(),+\-*/])
  | (?P<id>"[^"]+"|[A-Za-z_가-힣][\w$#.가-힣]*)
""", re.X)

KEYWORDS = {"AND", "OR", "NOT", "IN", "IS", "NULL", "BETWEEN", "LIKE", "EXISTS", "CASE", "WHEN", "THEN", "ELSE",
            "END", "ESCAPE"}


@dataclass(frozen=True)
class Tok:
    kind: str
    text: str
    pos: int


def tokenize(s: str) -> list:
    out, i = [], 0
    while i < len(s):
        m = _TOK.match(s, i)
        if not m:
            raise SQLError(f"읽을 수 없는 글자 {s[i:i + 10]!r} (위치 {i})")
        k = m.lastgroup
        if k != "ws":
            t = m.group()
            if k == "id" and t.upper() in KEYWORDS:
                out.append(Tok("kw", t.upper(), i))
            else:
                out.append(Tok(k, t, i))
        i = m.end()
    return out


# ---------------------------------------------------------------- 구문 나무

@dataclass(frozen=True)
class Lit:
    value: Any            # None = NULL


@dataclass(frozen=True)
class Ref:
    text: str             # 열·매개변수·식의 원래 글자


@dataclass(frozen=True)
class Func:
    name: str
    args: tuple
    text: str


@dataclass(frozen=True)
class CaseX:
    whens: tuple          # ((조건 나무, 값 나무), ...)
    other: Any            # ELSE 값 나무 또는 Lit(None)
    text: str


@dataclass(frozen=True)
class Arith:
    text: str


@dataclass(frozen=True)
class BoolOp:
    op: str               # and | or
    items: tuple


@dataclass(frozen=True)
class NotX:
    item: Any


@dataclass(frozen=True)
class Cmp:
    left: Any
    op: str
    right: Any
    text: str


@dataclass(frozen=True)
class InX:
    left: Any
    items: tuple
    neg: bool
    text: str


@dataclass(frozen=True)
class NullX:
    item: Any
    neg: bool
    text: str


@dataclass(frozen=True)
class LikeX:
    left: Any
    pattern: Any
    neg: bool
    text: str


@dataclass(frozen=True)
class ExistsX:
    body: str
    neg: bool
    text: str


class Parser:
    def __init__(self, src: str):
        self.src = src
        self.toks = tokenize(src)
        self.i = 0

    def peek(self, k=0):
        j = self.i + k
        return self.toks[j] if j < len(self.toks) else Tok("eof", "", len(self.src))

    def take(self):
        t = self.peek()
        self.i += 1
        return t

    def is_kw(self, *words, k=0):
        t = self.peek(k)
        return t.kind == "kw" and t.text in words

    def is_op(self, *ops, k=0):
        t = self.peek(k)
        return t.kind == "op" and t.text in ops

    def expect_op(self, op):
        t = self.take()
        if t.kind != "op" or t.text != op:
            raise SQLError(f"{op!r}가 필요함(위치 {t.pos}, {t.text!r})")

    def expect_kw(self, kw):
        t = self.take()
        if t.kind != "kw" or t.text != kw:
            raise SQLError(f"{kw}가 필요함(위치 {t.pos}, {t.text!r})")

    def text_from(self, start_tok_index):
        a = self.toks[start_tok_index].pos
        b = self.peek().pos if self.peek().kind != "eof" else len(self.src)
        return normalize_text(self.src[a:b])

    def parse(self):
        e = self.bool_or()
        if self.peek().kind != "eof":
            raise SQLError(f"남은 글자 {self.src[self.peek().pos:][:20]!r}")
        return e

    def bool_or(self):
        items = [self.bool_and()]
        while self.is_kw("OR"):
            self.take()
            items.append(self.bool_and())
        return items[0] if len(items) == 1 else BoolOp("or", tuple(items))

    def bool_and(self):
        items = [self.bool_not()]
        while self.is_kw("AND"):
            self.take()
            items.append(self.bool_not())
        return items[0] if len(items) == 1 else BoolOp("and", tuple(items))

    def bool_not(self):
        if self.is_kw("NOT") and not self.is_kw("EXISTS", k=1):
            self.take()
            return NotX(self.bool_not())
        return self.predicate()

    def predicate(self):
        start = self.i
        if self.is_kw("EXISTS") or (self.is_kw("NOT") and self.is_kw("EXISTS", k=1)):
            neg = self.is_kw("NOT")
            if neg:
                self.take()
            self.take()
            body = self._raw_paren()
            return ExistsX(body, neg, self.text_from(start))
        if self.is_op("("):
            save = self.i
            try:
                self.take()
                e = self.bool_or()
                self.expect_op(")")
                if not self._after_value():
                    return e
            except SQLError:
                pass
            self.i = save
        left = self.operand()
        neg = False
        if self.is_kw("IS"):
            self.take()
            if self.is_kw("NOT"):
                self.take()
                neg = True
            self.expect_kw("NULL")
            return NullX(left, neg, self.text_from(start))
        if self.is_kw("NOT"):
            self.take()
            neg = True
        if self.is_kw("IN"):
            self.take()
            self.expect_op("(")
            if self.peek().kind == "id" and self.peek().text.upper() == "SELECT":
                raise SQLError("IN (서브쿼리)는 부르는 쪽이 EXISTS 형태로 바꿔 넘김")
            items = [self.operand()]
            while self.is_op(","):
                self.take()
                items.append(self.operand())
            self.expect_op(")")
            return InX(left, tuple(items), neg, self.text_from(start))
        if self.is_kw("BETWEEN"):
            self.take()
            lo = self.operand()
            self.expect_kw("AND")
            hi = self.operand()
            t = self.text_from(start)
            e = BoolOp("and", (Cmp(left, ">=", lo, t + "#lo"), Cmp(left, "<=", hi, t + "#hi")))
            return NotX(e) if neg else e
        if self.is_kw("LIKE"):
            self.take()
            pat = self.operand()
            if self.is_kw("ESCAPE"):
                self.take()
                self.operand()
            return LikeX(left, pat, neg, self.text_from(start))
        if neg:
            raise SQLError(f"NOT 뒤에 IN·BETWEEN·LIKE가 필요함(위치 {self.peek().pos})")
        t = self.peek()
        if t.kind == "op" and t.text in ("=", "<>", "!=", "^=", "<", "<=", ">", ">="):
            self.take()
            right = self.operand()
            op = {"<>": "!=", "^=": "!="}.get(t.text, t.text)
            return Cmp(left, op, right, self.text_from(start))
        raise SQLError(f"조건식이 아님(위치 {t.pos}, {t.text!r})")

    def _after_value(self):
        """괄호 뒤가 값 식의 연산(비교·산술·IS·IN·BETWEEN·LIKE)이면 그 괄호는 값 식이다."""
        t = self.peek()
        if t.kind == "op" and t.text in ("=", "<>", "!=", "^=", "<", "<=", ">", ">=", "+", "-", "*", "/", "||"):
            return True
        if t.kind == "kw" and t.text in ("IS", "IN", "BETWEEN", "LIKE"):
            return True
        return t.kind == "kw" and t.text == "NOT" and self.is_kw("IN", "BETWEEN", "LIKE", k=1)

    def _raw_paren(self):
        self.expect_op("(")
        a = self.peek().pos
        depth = 1
        while depth:
            t = self.take()
            if t.kind == "eof":
                raise SQLError("괄호가 닫히지 않음")
            if t.kind == "op" and t.text == "(":
                depth += 1
            elif t.kind == "op" and t.text == ")":
                depth -= 1
                if depth == 0:
                    return normalize_text(self.src[a:t.pos])
        return ""

    def operand(self):
        start = self.i
        x = self.atom_operand()
        if self.is_op("+", "-", "*", "/", "||"):
            while self.is_op("+", "-", "*", "/", "||"):
                self.take()
                self.atom_operand()
            return Arith(self.text_from(start))
        return x

    def atom_operand(self):
        start = self.i
        t = self.peek()
        if t.kind == "op" and t.text == "-" and self.peek(1).kind == "num":
            self.take()
            n = self.take()
            return Lit(-_number(n.text))
        if t.kind == "op" and t.text == "(":
            self.take()
            x = self.operand()
            self.expect_op(")")
            return x
        if t.kind == "str":
            self.take()
            return Lit(t.text[1:-1].replace("''", "'"))
        if t.kind == "num":
            self.take()
            return Lit(_number(t.text))
        if t.kind == "kw" and t.text == "NULL":
            self.take()
            return Lit(None)
        if t.kind == "kw" and t.text == "CASE":
            return self.case_expr()
        if t.kind == "bind":
            self.take()
            return Ref(t.text)
        if t.kind == "id":
            self.take()
            if self.is_op("("):
                self.take()
                args = []
                if not self.is_op(")"):
                    args.append(self.operand())
                    while self.is_op(","):
                        self.take()
                        args.append(self.operand())
                self.expect_op(")")
                return Func(t.text.upper(), tuple(args), self.text_from(start))
            return Ref(t.text)
        raise SQLError(f"값 식이 아님(위치 {t.pos}, {t.text!r})")

    def case_expr(self):
        start = self.i
        self.expect_kw("CASE")
        simple = None
        if not self.is_kw("WHEN"):
            simple = self.operand()
        whens = []
        while self.is_kw("WHEN"):
            self.take()
            if simple is None:
                c = self.bool_or()
            else:
                v = self.operand()
                c = Cmp(simple, "=", v, "case")
            self.expect_kw("THEN")
            whens.append((c, self.operand()))
        other = Lit(None)
        if self.is_kw("ELSE"):
            self.take()
            other = self.operand()
        self.expect_kw("END")
        if not whens:
            raise SQLError("CASE에 WHEN이 없음")
        return CaseX(tuple(whens), other, self.text_from(start))


def _number(s):
    return int(s) if re.fullmatch(r"\d+", s) else Decimal(s)


def parse(src: str):
    return Parser(src).parse()


# ---------------------------------------------------------------- 해석기

class Resolver:
    """열·매개변수 글자 → 용어. 하위 클래스나 사전으로 만든다.

    - `operand(text)`: ("term", 용어 ID, 주체) 또는 ("const", 값) 또는 None(모름)
    - `exists(body, ...)`: EXISTS 안 조건의 T 조건식 또는 None(모름 → 원자). 가구원 양화는 subject 모듈이 만든다.
    - `origin(text)`: 원자의 출처(모르면 None → 위치 원자)
    """

    def __init__(self, columns: dict | None = None, consts: dict | None = None, origins: dict | None = None,
                 site: str = "sql"):
        self.columns = {k.upper(): v for k, v in (columns or {}).items()}
        self.consts = dict(consts or {})
        self.origins = {normalize_text(k): v for k, v in (origins or {}).items()}
        self.site = site

    def operand(self, text):
        if text in self.consts:
            return ("const", self.consts[text])
        v = self.columns.get(text.upper()) or self.columns.get(text.upper().split(".")[-1])
        if v:
            return ("term",) + tuple(v)
        return None

    def exists(self, body, neg):
        return None

    def origin(self, text):
        return self.origins.get(normalize_text(text))


@dataclass(frozen=True)
class Pair:
    T: Cond
    F: Cond


def _and(*xs):
    xs = [x for x in xs if x != TRUE]
    if any(x == FALSE for x in xs):
        return FALSE
    return xs[0] if len(xs) == 1 else (TRUE if not xs else And(tuple(xs)))


def _or(*xs):
    xs = [x for x in xs if x != FALSE]
    if any(x == TRUE for x in xs):
        return TRUE
    return xs[0] if len(xs) == 1 else (FALSE if not xs else Or(tuple(xs)))


def _not(x):
    if isinstance(x, Const):
        return Const(not x.value)
    if isinstance(x, Not):
        return x.item
    return Not(x)


UNKNOWN = Pair(FALSE, FALSE)
YES = Pair(TRUE, FALSE)
NO = Pair(FALSE, TRUE)
FLIP = {"=": "=", "!=": "!=", "<": ">", "<=": ">=", ">": "<", ">=": "<="}
NEG = {"=": "!=", "!=": "=", "<": ">=", "<=": ">", ">": "<=", ">=": "<"}


def _cmp_const(a, op, b):
    if a is None or b is None:
        return UNKNOWN
    try:
        r = {"=": a == b, "!=": a != b, "<": a < b, "<=": a <= b, ">": a > b, ">=": a >= b}[op]
    except TypeError:
        raise SQLError(f"비교할 수 없는 상수 {a!r} {op} {b!r}") from None
    return YES if r else NO


class Evaluator:
    def __init__(self, resolver: Resolver | None = None):
        self.r = resolver or Resolver()

    # 값 식 → (종류, ...) : ("term", 용어, 주체, 기본값 또는 _NONE), ("const", v), ("opaque", 글자), ("case", 갈래들, 그 밖)
    def value(self, x):
        if isinstance(x, Lit):
            return ("const", x.value)
        if isinstance(x, Ref):
            v = self.r.operand(x.text)
            if v is None:
                return ("opaque", x.text)
            if v[0] == "const":
                return v
            return ("term", v[1], v[2], _NONE)
        if isinstance(x, Func) and x.name in ("NVL", "COALESCE", "IFNULL") and len(x.args) >= 2:
            inner = self.value(x.args[0])
            rest = [self.value(a) for a in x.args[1:]]
            if inner[0] == "term" and inner[3] is _NONE and all(a[0] == "const" for a in rest):
                d = next((a[1] for a in rest if a[1] is not None), None)
                return ("term", inner[1], inner[2], d)
            return ("opaque", x.text)
        if isinstance(x, Func) and x.name == "DECODE" and len(x.args) >= 3:
            subj = x.args[0]
            whens, i = [], 1
            while i + 1 < len(x.args):
                key = x.args[i]
                cond = NullX(subj, False, x.text + "#n") if isinstance(key, Lit) and key.value is None \
                    else Cmp(subj, "=", key, x.text + f"#{i}")
                whens.append((cond, x.args[i + 1]))
                i += 2
            other = x.args[i] if i < len(x.args) else Lit(None)
            return self.value(CaseX(tuple(whens), other, x.text))
        if isinstance(x, CaseX):
            gs = [(self.cond(c), self.value(v)) for c, v in x.whens]
            return ("case", tuple(gs), self.value(x.other))
        return ("opaque", getattr(x, "text", repr(x)))

    def _opaque_pair(self, text):
        o = self.r.origin(text)
        site = None if o is not None else f"{self.r.site}:{normalize_text(text)}"
        t = Atom("unknown", text, o if isinstance(o, Origin) else None, site, side="code")
        f = Atom("unknown", "NOT(" + text + ")", o if isinstance(o, Origin) else None,
                 None if o is not None else site + "#F", side="code")
        return Pair(t, f)

    def compare(self, a, op, b, text):
        if a[0] == "case":
            return self._case_cmp(a, lambda v: self.compare(v, op, b, text))
        if b[0] == "case":
            return self._case_cmp(b, lambda v: self.compare(a, op, v, text))
        if a[0] == "const" and b[0] == "term":
            return self.compare(b, FLIP[op], a, text)
        if a[0] == "const" and b[0] == "const":
            return _cmp_const(a[1], op, b[1])
        if a[0] == "term" and b[0] == "const":
            k = b[1]
            if k is None:
                return UNKNOWN
            _, term, subj, d = a
            T = Pred(term, subj, op, k)
            F = Pred(term, subj, NEG[op], k)
            if d is _NONE:
                return Pair(T, F)
            dc = _cmp_const(d, op, k)
            isnull = Pred(term, subj, "is_null")
            return Pair(_or(T, _and(isnull, dc.T)), _or(F, _and(isnull, dc.F)))
        return self._opaque_pair(text)

    def _case_cmp(self, case, f):
        _, gs, other = case
        T, F, taken = FALSE, FALSE, FALSE
        for cp, v in gs:
            here = _and(_not(taken), cp.T)
            p = f(v)
            T, F = _or(T, _and(here, p.T)), _or(F, _and(here, p.F))
            taken = _or(taken, cp.T)
        p = f(other)
        rest = _not(taken)
        return Pair(_or(T, _and(rest, p.T)), _or(F, _and(rest, p.F)))

    def cond(self, x) -> Pair:
        if isinstance(x, BoolOp):
            ps = [self.cond(i) for i in x.items]
            if x.op == "and":
                return Pair(_and(*[p.T for p in ps]), _or(*[p.F for p in ps]))
            return Pair(_or(*[p.T for p in ps]), _and(*[p.F for p in ps]))
        if isinstance(x, NotX):
            p = self.cond(x.item)
            return Pair(p.F, p.T)
        if isinstance(x, Cmp):
            return self.compare(self.value(x.left), x.op, self.value(x.right), x.text)
        if isinstance(x, InX):
            left = self.value(x.left)
            ps = [self.compare(left, "=", self.value(i), x.text + f"#in{k}") for k, i in enumerate(x.items)]
            p = Pair(_or(*[q.T for q in ps]), _and(*[q.F for q in ps]))
            return Pair(p.F, p.T) if x.neg else p
        if isinstance(x, NullX):
            v = self.value(x.item)
            if v[0] == "const":
                p = YES if v[1] is None else NO
            elif v[0] == "term" and v[3] is _NONE:
                p = Pair(Pred(v[1], v[2], "is_null"), Pred(v[1], v[2], "not_null"))
            elif v[0] == "term":
                p = YES if v[3] is None else NO
            else:
                u = self._opaque_pair("ISNULL(" + _otext(x.item) + ")")
                p = Pair(u.T, _not(u.T))
            return Pair(p.F, p.T) if x.neg else p
        if isinstance(x, LikeX):
            pat = self.value(x.pattern)
            if pat[0] == "const" and isinstance(pat[1], str) and not re.search(r"[%_]", pat[1]):
                p = self.compare(self.value(x.left), "=", pat, x.text)
            else:
                p = self._opaque_pair(_otext(x.left) + " LIKE " + _otext(x.pattern))
            return Pair(p.F, p.T) if x.neg else p
        if isinstance(x, ExistsX):
            t = self.r.exists(x.body, x.neg)
            if t is None:
                o = self.r.origin("EXISTS(" + x.body + ")")
                site = None if o is not None else f"{self.r.site}:EXISTS({x.body})"
                t = Atom("unknown", "EXISTS(" + x.body + ")", o, site, side="code")
            p = Pair(t, _not(t))
            return Pair(p.F, p.T) if x.neg else p
        raise SQLError(f"조건식이 아님: {type(x).__name__}")


def _otext(x) -> str:
    if isinstance(x, Lit):
        return "NULL" if x.value is None else (repr(x.value) if isinstance(x.value, str) else str(x.value))
    if isinstance(x, Ref):
        return x.text
    return getattr(x, "text", repr(x))


class _NoneDefault:
    def __repr__(self):
        return "<기본값 없음>"


_NONE = _NoneDefault()


def pair(src: str, resolver: Resolver | None = None) -> Pair:
    """SQL 조건 글자 → (T, F)."""
    return Evaluator(resolver).cond(parse(src))


def filter_cond(src: str, resolver: Resolver | None = None) -> Cond:
    """걸러 내는 자리(WHERE·ON·HAVING·EXISTS 안·CASE WHEN)의 경로 조건: 마지막 식의 T."""
    return pair(src, resolver).T
