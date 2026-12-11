"""상자 대수(설계도 4.8판 §6 정규형 6, §10.0.6).

- 차원(`Dim`): (종류, …). 종류는 `v`(용어·주체의 값), `max`·`min`(가구·관계 R의 최댓값·최솟값), `has`(그 값을 가진
  가구원 있음), `exists`(관계 R의 가구원 있음), `cnt`(인원), `atom`(미분류 원자).
- 차원 값 집합: 수 구간 합(`NumSet`, 끝 열림·닫힘, 정수 영역은 닫힌 정수 구간으로 맞춤), 유한 집합(`FinSet`, 코드 그룹·참거짓),
  여유한 집합(`CoSet`, 값 목록을 모르는 코드·글자). 값 없음(⊥)을 허용하는 차원에는 ⊥ 점이 있다.
- 상자(`Box`) = 차원별 집합의 곱(빠진 차원은 전체). 영역(`Region`) = 서로 겹치지 않는 상자들의 합.
- 연산: 교·합·차·여, 공집합·포함·같음, 경계 후보(끝점 ±ε·⊥).

양화 술어(any·all)를 `max`·`min`·`has` 차원으로 바꾸는 일과 주체 제약은 `subject`가 맡는다. 여기서 바꾸는 잎은
주체 self·household의 술어, 존재·인원 술어, 원자다.
"""
from __future__ import annotations

import datetime as _dt
import math
from dataclasses import dataclass
from decimal import Decimal
from typing import Any

from .ir import BOTTOM, Atom, Count, Exists, IRError, Not, Pred, TermDef, canon_json

NUM_DOMAINS = ("int", "decimal", "money", "date")
INTEGER_DOMAINS = ("int", "money")


class BoxError(IRError):
    pass


class TooLarge(Exception):
    """상자 수가 상한을 넘음. 부르는 쪽이 판단 불가(계산 상한)로 표시한다."""


class NotSimple(BoxError):
    """이 모듈이 바꾸지 않는 잎(양화 주체, like 등)."""


def _key(v):
    return (v is BOTTOM, type(v).__name__ if not isinstance(v, (int, Decimal, float)) or isinstance(v, bool) else "n",
            v if not (v is BOTTOM) else 0)


def _vkey(v):
    return "⊥" if v is BOTTOM else canon_json(v)


# ---------------------------------------------------------------- 수 구간 합

def _lo_lt(a, ac, b, bc):
    """하한 (a, a 닫힘)이 (b, b 닫힘)보다 먼저 시작하는가. None = -∞."""
    if a is None:
        return b is not None
    if b is None:
        return False
    if a != b:
        return a < b
    return ac and not bc


def _hi_lt(a, ac, b, bc):
    """상한 (a, a 닫힘)이 (b, b 닫힘)보다 먼저 끝나는가. None = +∞."""
    if a is None:
        return False
    if b is None:
        return True
    if a != b:
        return a < b
    return (not ac) and bc


def _ok(lo, lc, hi, hc):
    if lo is None or hi is None:
        return True
    return lo < hi or (lo == hi and lc and hc)


@dataclass(frozen=True)
class NumSet:
    ivs: tuple            # ((lo, lc, hi, hc), ...) 정렬·병합됨
    bot: bool = False
    integer: bool = False
    dlo: Any = None       # 영역 하한(닫힘). 인원은 0
    nullable: bool = False

    def __post_init__(self):
        object.__setattr__(self, "ivs", self._canon(self.ivs))
        if self.bot and not self.nullable:
            object.__setattr__(self, "bot", False)

    def _canon(self, ivs):
        out = []
        for lo, lc, hi, hc in ivs:
            if self.dlo is not None and (lo is None or lo < self.dlo):
                lo, lc = self.dlo, True
            if self.integer:
                if lo is not None:
                    lo = math.ceil(lo) if lc else math.floor(lo) + 1
                    lc = True
                if hi is not None:
                    hi = math.floor(hi) if hc else math.ceil(hi) - 1
                    hc = True
            if _ok(lo, lc, hi, hc):
                out.append((lo, lc, hi, hc))
        out.sort(key=lambda t: (t[0] is not None, t[0] if t[0] is not None else 0, not t[1]))
        merged = []
        for iv in out:
            if merged:
                plo, plc, phi, phc = merged[-1]
                lo, lc, hi, hc = iv
                if phi is None or lo is None:
                    touch = True
                elif lo < phi:
                    touch = True
                elif lo == phi:
                    touch = phc or lc
                else:
                    touch = self.integer and lo == phi + 1
                if touch:
                    if _hi_lt(phi, phc, hi, hc):
                        phi, phc = hi, hc
                    merged[-1] = (plo, plc, phi, phc)
                    continue
            merged.append(iv)
        return tuple(merged)

    def _new(self, ivs, bot):
        return NumSet(tuple(ivs), bot, self.integer, self.dlo, self.nullable)

    def empty(self):
        return not self.ivs and not self.bot

    def full(self):
        return self.complement().empty()

    def intersect(self, o: "NumSet"):
        out = []
        for a in self.ivs:
            for b in o.ivs:
                lo, lc = (a[0], a[1]) if _lo_lt(b[0], b[1], a[0], a[1]) else (b[0], b[1])
                hi, hc = (a[2], a[3]) if _hi_lt(a[2], a[3], b[2], b[3]) else (b[2], b[3])
                if _ok(lo, lc, hi, hc):
                    out.append((lo, lc, hi, hc))
        return self._new(out, self.bot and o.bot)

    def union(self, o: "NumSet"):
        return self._new(self.ivs + o.ivs, self.bot or o.bot)

    def complement(self):
        out = []
        cur, cc = (self.dlo, True) if self.dlo is not None else (None, False)
        ended = False
        for lo, lc, hi, hc in self.ivs:
            if lo is not None:
                gap = (cur, cc, lo, not lc)
                if _ok(*gap):
                    out.append(gap)
            if hi is None:
                ended = True
                break
            cur, cc = hi, not hc
        if not ended:
            out.append((cur, cc, None, False))
        return self._new(out, self.nullable and not self.bot)

    def contains(self, v):
        if v is BOTTOM:
            return self.bot
        for lo, lc, hi, hc in self.ivs:
            if (lo is None or lo < v or (lc and lo == v)) and (hi is None or v < hi or (hc and v == hi)):
                return True
        return False

    def candidates(self, eps=None):
        """경계 후보: 각 끝점과 그 ±ε, ⊥(허용하면). 정수 영역은 ε = 1."""
        e = 1 if self.integer else eps
        pts = []
        for lo, lc, hi, hc in self.ivs:
            for v in (lo, hi):
                if v is None:
                    continue
                pts.append(v)
                if e is not None:
                    pts.extend((_shift(v, -e), _shift(v, e)))
        if not self.ivs and self.dlo is not None:
            pts.append(self.dlo)
        if self.nullable:
            pts.append(BOTTOM)
        out = []
        for p in pts:
            if p not in out:
                out.append(p)
        return out

    def pick(self, eps=None):
        """집합 안의 대표 값 하나(끝점 우선)."""
        for lo, lc, hi, hc in self.ivs:
            if lo is not None and lc:
                return lo
            if hi is not None and hc:
                return hi
            if lo is not None and hi is not None and not isinstance(lo, str):
                return (lo + hi) / 2
            if lo is not None:
                return _shift(lo, eps or 1)
            if hi is not None:
                return _shift(hi, -(eps or 1))
            return self.dlo if self.dlo is not None else 0
        return BOTTOM if self.bot else None

    def key(self):
        return ("N", tuple((_vkey(a) if a is not None else "-", b, _vkey(c) if c is not None else "+", d)
                           for a, b, c, d in self.ivs), self.bot)


def _shift(v, e):
    if isinstance(v, str):
        try:
            d = _dt.date.fromisoformat(v)
            return (d + _dt.timedelta(days=int(e))).isoformat()
        except ValueError:
            return v
    if isinstance(v, int) and not isinstance(v, bool) and 10000101 <= v <= 99991231 and isinstance(e, int) and abs(e) < 400:
        try:
            d = _dt.date(v // 10000, v // 100 % 100, v % 100)
            return int((d + _dt.timedelta(days=e)).strftime("%Y%m%d"))
        except ValueError:
            pass
    if isinstance(v, float):
        v = Decimal(repr(v))
    if isinstance(e, float):
        e = Decimal(repr(e))
    return v + e


# ---------------------------------------------------------------- 유한·여유한 집합

@dataclass(frozen=True)
class FinSet:
    vals: frozenset
    universe: frozenset

    def __post_init__(self):
        object.__setattr__(self, "vals", frozenset(self.vals) & frozenset(self.universe))

    def _new(self, vals):
        return FinSet(frozenset(vals), self.universe)

    def empty(self):
        return not self.vals

    def full(self):
        return self.vals == self.universe

    def intersect(self, o):
        return self._new(self.vals & o.vals)

    def union(self, o):
        return self._new(self.vals | o.vals)

    def complement(self):
        return self._new(self.universe - self.vals)

    def contains(self, v):
        return v in self.vals

    def candidates(self, eps=None):
        return sorted(self.universe, key=_key)

    def pick(self, eps=None):
        return sorted(self.vals, key=_key)[0] if self.vals else None

    def key(self):
        return ("F", tuple(sorted(_vkey(v) for v in self.vals)))


@dataclass(frozen=True)
class CoSet:
    """값 목록을 모르는 영역의 집합: neg가 거짓이면 vals 그 자체, 참이면 vals 밖의 모든 값. ⊥은 따로 둔다."""
    vals: frozenset
    neg: bool = False
    bot: bool = False
    nullable: bool = False

    def __post_init__(self):
        object.__setattr__(self, "vals", frozenset(self.vals))
        if self.bot and not self.nullable:
            object.__setattr__(self, "bot", False)

    def _new(self, vals, neg, bot):
        return CoSet(frozenset(vals), neg, bot, self.nullable)

    def empty(self):
        return not self.neg and not self.vals and not self.bot

    def full(self):
        return self.neg and not self.vals and (self.bot or not self.nullable)

    def intersect(self, o):
        bot = self.bot and o.bot
        if not self.neg and not o.neg:
            return self._new(self.vals & o.vals, False, bot)
        if self.neg and o.neg:
            return self._new(self.vals | o.vals, True, bot)
        pos, ng = (self, o) if not self.neg else (o, self)
        return self._new(pos.vals - ng.vals, False, bot)

    def union(self, o):
        return self.complement().intersect(o.complement()).complement()

    def complement(self):
        return self._new(self.vals, not self.neg, self.nullable and not self.bot)

    def contains(self, v):
        if v is BOTTOM:
            return self.bot
        return (v in self.vals) != self.neg

    def candidates(self, eps=None):
        out = sorted(self.vals, key=_key) + [_FRESH]
        if self.nullable:
            out.append(BOTTOM)
        return out

    def pick(self, eps=None):
        if not self.neg:
            return sorted(self.vals, key=_key)[0] if self.vals else (BOTTOM if self.bot else None)
        return _FRESH

    def key(self):
        return ("C", tuple(sorted(_vkey(v) for v in self.vals)), self.neg, self.bot)


class _Fresh:
    """여유한 집합에서 목록 밖의 아무 값."""

    def __repr__(self):
        return "<다른 값>"


_FRESH = _Fresh()


# ---------------------------------------------------------------- 차원과 영역

@dataclass(frozen=True)
class Domain:
    kind: str                     # num | fin | co
    integer: bool = False
    dlo: Any = None
    universe: frozenset = frozenset()
    nullable: bool = False
    eps: Any = None

    def full(self):
        if self.kind == "num":
            return NumSet(((None, False, None, False),), self.nullable, self.integer, self.dlo, self.nullable)
        if self.kind == "fin":
            return FinSet(self.universe, self.universe)
        return CoSet(frozenset(), True, self.nullable, self.nullable)

    def none(self):
        return self.full().complement()


BOOL = Domain("fin", universe=frozenset((False, True)))
COUNT = Domain("num", integer=True, dlo=0)


def term_domain(t: TermDef | None, value_dim: bool = True) -> Domain:
    """용어 형식에서 값 차원의 정의역을 만든다. 모르는 용어는 여유한(값 목록 모름)으로 둔다."""
    if t is None:
        return Domain("co", nullable=True)
    nb = t.nullable
    if t.domain in NUM_DOMAINS:
        return Domain("num", integer=t.domain in INTEGER_DOMAINS, nullable=nb, eps=t.eps)
    if t.domain == "bool":
        u = {False, True} | ({BOTTOM} if nb else set())
        return Domain("fin", universe=frozenset(u), nullable=nb)
    if t.domain == "code" and t.codes is not None:
        u = set(t.codes) | ({BOTTOM} if nb else set())
        return Domain("fin", universe=frozenset(u), nullable=nb)
    return Domain("co", nullable=nb)


@dataclass(frozen=True)
class Box:
    """차원 → 집합. 전체인 차원은 두지 않는다. `dims`는 (차원, 집합) 정렬 튜플."""
    dims: tuple = ()

    @staticmethod
    def of(m: dict) -> "Box":
        return Box(tuple(sorted(((d, s) for d, s in m.items() if not s.full()), key=lambda x: _dkey(x[0]))))

    def get(self, dim, space: "Space"):
        for d, s in self.dims:
            if d == dim:
                return s
        return space.domain(dim).full()

    def as_dict(self):
        return dict(self.dims)

    def empty(self):
        return any(s.empty() for _, s in self.dims)

    def key(self):
        return tuple((_dkey(d), s.key()) for d, s in self.dims)


def _dkey(d):
    return canon_json([("⊥" if x is BOTTOM else x) for x in d])


class Space:
    """차원별 정의역을 아는 공간. 용어 형식 사전과 상자 수 상한을 받는다."""

    def __init__(self, terms: dict | None = None, max_boxes: int = 20000):
        self.terms = terms or {}
        self.max_boxes = max_boxes
        self._extra: dict = {}

    def declare(self, dim, domain: Domain):
        self._extra[dim] = domain

    def domain(self, dim) -> Domain:
        if dim in self._extra:
            return self._extra[dim]
        kind = dim[0]
        if kind in ("atom", "has", "exists"):
            return BOOL
        if kind == "cnt":
            return COUNT
        if kind == "v":
            return term_domain(self.terms.get(dim[1]))
        if kind in ("max", "min"):
            t = self.terms.get(dim[1])
            d = term_domain(t)
            if d.kind != "num":
                raise BoxError(f"{dim}: 최댓값·최솟값 차원은 수 용어에만 있음")
            # 관계 R의 가구원이 없을 수 있으므로 R 차원은 ⊥(값 없음)도 갖는다(exists_R가 거짓이면 의미 없음).
            return Domain("num", d.integer, d.dlo, nullable=d.nullable or dim[2] is not None, eps=d.eps)
        raise BoxError(f"모르는 차원 {dim}")

    # -------- 영역 연산
    def _check(self, boxes):
        if len(boxes) > self.max_boxes:
            raise TooLarge(len(boxes))
        return boxes

    def intersect_box(self, a: Box, b: Box) -> Box | None:
        m = a.as_dict()
        for d, s in b.dims:
            m[d] = m[d].intersect(s) if d in m else s
            if m[d].empty():
                return None
        return Box.of(m)

    def intersect(self, A: list, B: list) -> list:
        out = []
        for a in A:
            for b in B:
                x = self.intersect_box(a, b)
                if x is not None:
                    out.append(x)
        return self._check(out)

    def minus_box(self, a: Box, b: Box) -> list:
        """a − b를 서로 겹치지 않는 상자로."""
        if self.intersect_box(a, b) is None:
            return [a]
        out = []
        cur = a.as_dict()
        for d, s in b.dims:
            base = cur.get(d, self.domain(d).full())
            outside = base.intersect(s.complement())
            if not outside.empty():
                m = dict(cur)
                m[d] = outside
                out.append(Box.of(m))
            cur[d] = base.intersect(s)
            if cur[d].empty():
                break
        return out

    def minus(self, A: list, B: list) -> list:
        cur = list(A)
        for b in B:
            nxt = []
            for a in cur:
                nxt.extend(self.minus_box(a, b))
            cur = self._check(nxt)
            if not cur:
                break
        return cur

    def union(self, A: list, B: list) -> list:
        return self._check(list(A) + self.minus(B, A))

    def complement(self, A: list) -> list:
        return self.minus([Box()], A)

    def is_empty(self, A: list) -> bool:
        return all(b.empty() for b in A)

    def subset(self, A: list, B: list) -> bool:
        return self.is_empty(self.minus(A, B))

    def equal(self, A: list, B: list) -> bool:
        return self.subset(A, B) and self.subset(B, A)

    def contains(self, A: list, point: dict) -> bool:
        """point: 차원 → 값. 빠진 차원은 아무 값이어도 되는 것으로 본다(상자가 그 차원을 제한하지 않아야 참)."""
        for b in A:
            if all(d in point and s.contains(point[d]) for d, s in b.dims):
                return True
        return False

    def dims_of(self, *regions) -> list:
        ds = {d for R in regions for b in R for d, _ in b.dims}
        return sorted(ds, key=_dkey)

    def witness(self, box: Box) -> dict:
        """상자 안의 점 하나(차원 → 값)."""
        out = {}
        for d, s in box.dims:
            out[d] = s.pick(self.domain(d).eps)
        return out

    def candidates(self, dim, *regions) -> list:
        """차원 하나의 경계 후보: 영역들에 나온 모든 끝점 ±ε와 ⊥."""
        dom = self.domain(dim)
        vals = []
        for R in regions:
            for b in R:
                for d, s in b.dims:
                    if d == dim:
                        for v in s.candidates(dom.eps):
                            if v not in vals:
                                vals.append(v)
        if not vals:
            v = dom.full().pick(dom.eps)
            vals.append(v)
        return vals

    # -------- 잎 → 상자
    def literal(self, lit, null_default: bool = False) -> list:
        """잎(술어·존재·인원·원자와 그 부정)을 영역으로. null_default: 지침 쪽에서 기본값 d를 ⊥에 적용."""
        if isinstance(lit, Not):
            return self.complement(self.literal(lit.item, null_default))
        if isinstance(lit, Atom):
            return [Box.of({("atom", lit.id): FinSet({True}, BOOL.universe)})]
        if isinstance(lit, Exists):
            return [Box.of({("exists", lit.rel): FinSet({True}, BOOL.universe)})]
        if isinstance(lit, Count):
            where = None if lit.where is None else lit.where.key()
            dim = ("cnt", lit.rel, where)
            dom = self.domain(dim)
            s = _num_cmp(dom, lit.op, lit.value)
            if lit.rel is None and lit.where is None:
                s = s.intersect(_num_cmp(dom, ">=", 1))   # 가구원 수는 1 이상(본인)
            return [Box.of({dim: s})] if not s.empty() else []
        if isinstance(lit, Pred):
            if lit.subject not in ("self", "household"):
                raise NotSimple(f"{lit.term}: 주체 {lit.subject}는 subject 모듈이 차원으로 바꿈")
            if lit.ref is not None:
                raise NotSimple(f"{lit.term}: 값 표 참조는 정규형 3에서 먼저 펼침")
            dim = ("v", lit.term, lit.subject)
            dom = self.domain(dim)
            s = pred_set(dom, lit.op, lit.value)
            t = self.terms.get(lit.term)
            if null_default and t is not None and t.has_null_default and lit.op not in ("is_null", "not_null") \
                    and s.contains(t.null_default):
                s = s.union(_bottom_only(dom))   # 지침: 값 없는 사람을 기본값 d로 평가(§10.0.6)
            return [Box.of({dim: s})] if not s.empty() else []
        raise BoxError(f"잎이 아님: {type(lit).__name__}")

    def clause(self, lits, null_default: bool = False) -> list:
        acc = [Box()]
        for lt in lits:
            acc = self.intersect(acc, self.literal(lt, null_default))
            if not acc:
                break
        return acc

    def region(self, clauses: list, null_default: bool = False) -> list:
        out: list = []
        for cl in clauses:
            out = self.union(out, self.clause(cl, null_default))
        return out


def _bottom_only(dom: Domain):
    if dom.kind == "num":
        return NumSet((), True, dom.integer, dom.dlo, dom.nullable)
    if dom.kind == "fin":
        return FinSet({BOTTOM}, dom.universe)
    return CoSet(frozenset(), False, True, dom.nullable)


def _num_cmp(dom: Domain, op, v):
    mk = lambda ivs: NumSet(tuple(ivs), False, dom.integer, dom.dlo, dom.nullable)  # noqa: E731
    if op == "=":
        return mk([(v, True, v, True)])
    if op == "!=":
        return mk([(None, False, v, False), (v, False, None, False)])
    if op == "<":
        return mk([(None, False, v, False)])
    if op == "<=":
        return mk([(None, False, v, True)])
    if op == ">":
        return mk([(v, False, None, False)])
    if op == ">=":
        return mk([(v, True, None, False)])
    raise BoxError(f"비교어 {op}")


def pred_set(dom: Domain, op, v):
    """술어의 참 집합(⊥은 is_null만 포함, 비교어의 참 집합에는 ⊥이 들지 않음)."""
    if op == "is_null":
        return _bottom_only(dom)
    if op == "not_null":
        return _bottom_only(dom).complement()
    if dom.kind == "num":
        if op in ("in", "not_in"):
            s = NumSet((), False, dom.integer, dom.dlo, dom.nullable)
            for x in v:
                if x is not BOTTOM:
                    s = s.union(_num_cmp(dom, "=", x))
            if op == "in":
                return s.union(_bottom_only(dom)) if BOTTOM in v else s
            return s.complement().intersect(_bottom_only(dom).complement())
        if op == "between":
            return _num_cmp(dom, ">=", v[0]).intersect(_num_cmp(dom, "<=", v[1]))
        if op == "like":
            raise NotSimple("like는 수 차원으로 바꾸지 않음")
        return _num_cmp(dom, op, v)
    vals = set(v) if op in ("in", "not_in") else {v}
    if op not in ("=", "!=", "in", "not_in"):
        raise NotSimple(f"{op}는 코드·글자 차원으로 바꾸지 않음")
    pos = op in ("=", "in")
    has_bot = BOTTOM in vals
    plain = vals - {BOTTOM}
    if dom.kind == "fin":
        s = FinSet(plain, dom.universe)
        if pos:
            return s.union(_bottom_only(dom)) if has_bot else s
        return s.complement().intersect(_bottom_only(dom).complement())
    s = CoSet(frozenset(plain), not pos, False, dom.nullable)
    if pos and has_bot:
        s = s.union(_bottom_only(dom))
    return s
