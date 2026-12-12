"""술어 주체와 양화(설계도 4.8판 §6 subject, §10.0.6 술어 주체와 양화·값 없음·주체 사이 제약·실현 가능성).

- 구체 가구(`Household`)와 쪽별 의미로 조건식 평가(`evaluate`), 가구의 차원 값(`dim_value`).
- 양화 술어(any·all·any:rel:c·all:rel:c)·존재·인원 → 상자 차원(`literal_region`, `region`).
  - 수 용어: ∃ ≥ → max, ∃ ≤ → min, ∀ ≥ → min(⊥ 포함), ∀ ≤ → max(⊥ 포함). 코드 용어: has 차원.
  - ⊥: 지침은 기본값 d로 평가(없으면 비교어 불만족, ∀에 ¬has_⊥), 코드(SQL)는 참 집합만(∃는 ⊥ 가구원을 세지 않고 ∀는 거르지 못함).
  - 상자로 나뉘지 않는 양화(한 가구원에 대한 묶음: ∃ =, ∃ between, 목록 모르는 코드 등)는 묶음 원자(출처 = 그 술어).
- 실현 확인(`realize`): 상자를 만족하는 구체 가구를 찾는다. 값은 끝점 ±ε·⊥ 후보로 한정하고, 가구원 수는
  역할(본인 + 최댓값·최솟값·has·존재 증인 + 인원 하한)로 한정하므로 탐색은 끝난다. 상한을 넘으면 LIMIT.
"""
from __future__ import annotations

import json
from dataclasses import dataclass, field, replace
from . import box as bx
from .ir import (BOTTOM, FALSE, TRUE, And, Atom, Cond, Const, Count, Exists, IRError, Not, Or, Origin, Pred, RowBinding, walk,
                 canon_json, cond_from_json, cond_to_json)

QUANT = ("any", "all")


class SubjectError(IRError):
    pass


def parse_subject(s: str):
    """주체 → (양화, 관계 R). self·household는 (None, None)."""
    if s in ("self", "household"):
        return None, None
    if s in QUANT:
        return s, None
    q, rest = s.split(":", 1)
    return q, rest


# ---------------------------------------------------------------- 구체 가구

@dataclass(frozen=True)
class Member:
    rel: str | None                 # 관계 코드(본인은 None)
    values: tuple = ()              # ((용어, 값), ...)

    def get(self, term, terms):
        for k, v in self.values:
            if k == term:
                return v
        t = terms.get(term)
        if t is not None and t.nullable:
            return BOTTOM
        raise SubjectError(f"가구원에 {term} 값이 없음")


@dataclass(frozen=True)
class Household:
    members: tuple                  # members[0]이 본인
    house: tuple = ()               # 가구 단위 용어 ((용어, 값), ...)
    atoms: tuple = ()               # ((원자 ID, 참거짓), ...)

    @property
    def me(self):
        return self.members[0]

    def in_rel(self, rel):
        if rel is None:
            return list(self.members)
        code = rel.split(":", 1)[1]
        return [m for m in self.members[1:] if m.rel == code]

    def house_value(self, term, terms):
        for k, v in self.house:
            if k == term:
                return v
        t = terms.get(term)
        if t is not None and t.nullable:
            return BOTTOM
        raise SubjectError(f"가구에 {term} 값이 없음")

    def atom(self, aid):
        for k, v in self.atoms:
            if k == aid:
                return v
        raise SubjectError(f"원자 {aid} 값이 없음")

    def to_json(self):
        return {"members": [{"rel": m.rel, "values": {k: (None if v is BOTTOM else v) for k, v in m.values}}
                            for m in self.members],
                "house": {k: (None if v is BOTTOM else v) for k, v in self.house},
                "atoms": dict(self.atoms)}

    @classmethod
    def from_json(cls, d) -> "Household":
        """`to_json`의 역. None은 값 없음(⊥)이다(반례 재평가용)."""
        def vals(m):
            return tuple(sorted(((k, BOTTOM if v is None else v) for k, v in (m or {}).items()), key=lambda kv: kv[0]))
        members = tuple(Member(m.get("rel"), vals(m.get("values"))) for m in d.get("members") or [])
        if not members:
            raise SubjectError("가구에 본인이 없음")
        return cls(members, vals(d.get("house")), tuple(sorted((d.get("atoms") or {}).items())))


def _member_pred(p: Pred, v, side, terms) -> bool:
    """한 사람의 값 v에 대해 술어(주체 무시)를 쪽의 의미로 평가한다. 코드는 참 집합(⊥은 is_null만 참)."""
    t = terms.get(p.term)
    if p.op == "is_null":
        return v is BOTTOM
    if p.op == "not_null":
        return v is not BOTTOM
    if v is BOTTOM:
        if p.op in ("in", "not_in") and isinstance(p.value, tuple) and BOTTOM in p.value:
            return p.op == "in"           # 목록에 값 없음이 명시됨(IS NULL을 포함한 목록)
        if side == "guide" and t is not None and t.has_null_default:
            v = t.null_default
        else:
            return False
    dom = bx.term_domain(t)
    return bx.pred_set(dom, p.op, p.value).contains(v) if p.op != "like" else False


def _member_fails_code(p: Pred, v, terms) -> bool:
    """코드 ∀(NOT EXISTS … ¬φ)에서 가구원이 걸리는가: φ의 거짓 집합에 들 때만(⊥은 비교어의 거짓 집합 밖)."""
    if p.op in ("is_null", "not_null"):
        return not _member_pred(p, v, "code", terms)
    if v is BOTTOM:
        return False
    return not _member_pred(p, v, "code", terms)


def evaluate(c: Cond, hh: Household, side: str, terms: dict) -> bool:
    """조건식을 구체 가구에서 쪽(guide·code)의 의미로 평가한다(§10.0.6)."""
    if isinstance(c, Const):
        return c.value
    if isinstance(c, And):
        return all(evaluate(x, hh, side, terms) for x in c.items)
    if isinstance(c, Or):
        return any(evaluate(x, hh, side, terms) for x in c.items)
    if isinstance(c, Not):
        return not evaluate(c.item, hh, side, terms)
    if isinstance(c, Atom):
        return hh.atom(c.id)
    if isinstance(c, Exists):
        return bool(hh.in_rel(c.rel))
    if isinstance(c, Count):
        ms = hh.in_rel(c.rel)
        if c.where is not None:
            ms = [m for m in ms if _member_pred(c.where, m.get(c.where.term, terms), side, terms)]
        n = len(ms)
        return {"=": n == c.value, "!=": n != c.value, "<": n < c.value, "<=": n <= c.value, ">": n > c.value,
                ">=": n >= c.value}[c.op]
    if isinstance(c, Pred):
        if c.ref is not None:
            raise SubjectError("값 표 참조는 정규형 3에서 먼저 펼침")
        if c.subject == "self":
            return _member_pred(c, hh.me.get(c.term, terms), side, terms)
        if c.subject == "household":
            return _member_pred(c, hh.house_value(c.term, terms), side, terms)
        q, rel = parse_subject(c.subject)
        ms = hh.in_rel(rel)
        if q == "any":
            return any(_member_pred(c, m.get(c.term, terms), side, terms) for m in ms)
        if side == "code":
            return not any(_member_fails_code(c, m.get(c.term, terms), terms) for m in ms)
        return all(_member_pred(c, m.get(c.term, terms), side, terms) for m in ms)
    raise SubjectError(f"평가할 수 없음: {type(c).__name__}")


# ---------------------------------------------------------------- 차원 값

def phi_of(dim):
    return None if dim[2] is None else cond_from_json(json.loads(dim[2]))


def dim_value(dim, hh: Household, terms: dict):
    kind = dim[0]
    if kind == "atom":
        return hh.atom(dim[1])
    if kind == "v":
        return hh.me.get(dim[1], terms) if dim[2] == "self" else hh.house_value(dim[1], terms)
    if kind == "exists":
        return bool(hh.in_rel(dim[1]))
    if kind in ("max", "min"):
        vals = [m.get(dim[1], terms) for m in hh.in_rel(dim[2])]
        vals = [v for v in vals if v is not BOTTOM]
        if not vals:
            return BOTTOM
        return max(vals) if kind == "max" else min(vals)
    if kind == "has":
        return any(m.get(dim[1], terms) == dim[2] if dim[2] is not BOTTOM else m.get(dim[1], terms) is BOTTOM
                   for m in hh.in_rel(dim[3]))
    if kind == "cnt":
        rel, phi, bin_ = dim[1], phi_of(dim), dim[3] if len(dim) > 3 else None
        ms = hh.in_rel(rel)
        if phi is None:
            return len(ms)
        n = 0
        for m in ms:
            v = m.get(phi.term, terms)
            if v is BOTTOM:
                n += 1 if bin_ else 0
            elif _member_pred(phi, v, "code", terms):
                n += 1
        return n
    raise SubjectError(f"모르는 차원 {dim}")


def household_point(hh: Household, dims, terms) -> dict:
    return {d: dim_value(d, hh, terms) for d in dims}


# ---------------------------------------------------------------- 양화 → 상자

def _lit(dim, s):
    return [bx.Box.of({dim: s})] if not s.empty() else []


def _num_gap(p: Pred, dom) -> tuple | None:
    """`!= v`·`not_in` 술어가 빼는 값이 빈틈 없는 한 구간 [a, b]이면 (a, b). 정수 용어는 연속 정수 목록, 그 밖은 한 값만."""
    if p.op == "!=" and isinstance(p.value, (int, float)) and not isinstance(p.value, bool):
        return (p.value, p.value)
    if p.op != "not_in" or not isinstance(p.value, tuple) or not p.value:
        return None
    if not all(isinstance(v, (int, float)) and not isinstance(v, bool) for v in p.value):
        return None
    vals = sorted(set(p.value))
    if len(vals) == 1:
        return (vals[0], vals[0])
    if dom.integer and all(isinstance(v, int) for v in vals) and vals == list(range(vals[0], vals[-1] + 1)):
        return (vals[0], vals[-1])
    return None


def _bool(dim, v=True):
    return _lit(dim, bx.FinSet({v}, bx.BOOL.universe))


def _side_neutral(p: Pred | Count, terms: dict | None) -> bool:
    """값 없음(⊥)을 허용하는 용어가 없으면 두 쪽의 의미가 같다(§10.0.6의 쪽 차이는 ⊥에서만 생김)."""
    if terms is None:
        return False
    ps = [p] if isinstance(p, Pred) else ([p.where] if p.where is not None else [])
    for x in ps:
        for y in walk(x):
            if isinstance(y, Pred):
                t = terms.get(y.term)
                if t is None or t.nullable:
                    return False
    return True


def bundle_atom(p: Pred | Count, side: str, terms: dict | None = None) -> Atom:
    """상자로 나뉘지 않는 양화 술어의 묶음 원자. 출처 = 그 술어(쪽 포함)이므로 같은 술어는 같은 원자다.
    두 쪽의 의미가 같은 술어(⊥ 허용 용어 없음)는 쪽 없이 한 원자로 두어 지침·코드가 같은 값을 갖게 한다."""
    key = canon_json(cond_to_json(p))
    subj = p.subject if isinstance(p, Pred) else "count"
    if _side_neutral(p, terms):
        return Atom("unknown", key, Origin(f"quant:*:{key}", RowBinding(subj)))
    return Atom("unknown", key, Origin(f"quant:{side}:{key}", RowBinding(subj)), side=side)


class Converter:
    """쪽(guide·code)의 의미로 잎을 영역으로 바꾼다."""

    def __init__(self, space: bx.Space, side: str):
        if side not in ("guide", "code"):
            raise SubjectError(f"쪽 {side!r}")
        self.sp = space
        self.side = side
        self.terms = space.terms
        self.bundles: dict = {}          # 묶음 원자 ID → 원래 술어(보고·시험용)

    def bottom_sat(self, p: Pred) -> bool:
        """값 없는 가구원이 이 술어를 만족하는가(쪽의 의미)."""
        t = self.terms.get(p.term)
        if t is None or not t.nullable:
            return False
        return _member_pred(p, BOTTOM, self.side, self.terms)

    def literal(self, lit) -> list:
        sp = self.sp
        if isinstance(lit, Not):
            return sp.complement(self.literal(lit.item))
        if isinstance(lit, Count):
            return self.count(lit)
        if isinstance(lit, Pred) and lit.subject not in ("self", "household"):
            return self.quant(lit)
        return sp.literal(lit, null_default=(self.side == "guide"))

    def region(self, clauses) -> list:
        out = []
        for cl in clauses:
            acc = [bx.Box()]
            for lt in cl:
                acc = self.sp.intersect(acc, self.literal(lt))
                if not acc:
                    break
            out = self.sp.union(out, acc)
        return out

    def _atom(self, p):
        a = bundle_atom(p, self.side, self.terms)
        self.bundles[a.id] = p
        return self.sp.literal(a)

    def count(self, c: Count) -> list:
        sp = self.sp
        rel = c.rel
        op, k = c.op, c.value
        cnt_set = bx._num_cmp(bx.COUNT, op, k)
        if c.where is None:
            if rel is None:
                return _lit(("cnt", None, None, None), cnt_set.intersect(bx._num_cmp(bx.COUNT, ">=", 1)))
            if (op, k) in ((">=", 1), (">", 0)):
                return _bool(("exists", rel))
            if (op, k) in (("<=", 0), ("<", 1), ("=", 0)):
                return _bool(("exists", rel), False)
            return self._with_exists(rel, _lit(("cnt", rel, None, None), cnt_set), cnt_set)
        phi = c.where
        any_subj = "any" if rel is None else "any:" + rel
        exists_phi = Pred(phi.term, any_subj, phi.op, phi.value)
        if (op, k) in ((">=", 1), (">", 0)):
            return self.quant(exists_phi)
        if (op, k) in (("<=", 0), ("<", 1), ("=", 0)):
            return sp.complement(self.quant(exists_phi))
        dim = ("cnt", rel, canon_json(cond_to_json(phi)), self.bottom_sat(phi))
        return self._with_exists(rel, _lit(dim, cnt_set), cnt_set)

    def _with_exists(self, rel, reg, cnt_set):
        """인원 하한이 1 이상이면 관계 가구원이 있다(존재 차원과 묶어 상자 단계에서 모순을 줄인다)."""
        if rel and not cnt_set.contains(0):
            return self.sp.intersect(reg, _bool(("exists", rel)))
        return reg

    def quant(self, p: Pred) -> list:
        sp = self.sp
        q, rel = parse_subject(p.subject)
        t = self.terms.get(p.term)
        dom = bx.term_domain(t)
        nullable = t is not None and t.nullable
        ex = _bool(("exists", rel)) if rel else [bx.Box()]
        nex = _bool(("exists", rel), False) if rel else []
        # 값 없음 술어
        if p.op in ("is_null", "not_null"):
            if not nullable:
                if (q, p.op) == ("any", "is_null"):
                    return []
                if (q, p.op) == ("all", "is_null"):
                    return nex
                if (q, p.op) == ("any", "not_null"):
                    return ex
                return [bx.Box()]
            hb = ("has", p.term, BOTTOM, rel)
            if (q, p.op) == ("any", "is_null"):
                return sp.intersect(ex, _bool(hb))
            if (q, p.op) == ("all", "not_null"):
                return _bool(hb, False)
            if dom.kind == "num":
                mx = ("max", p.term, rel)
                bot = bx._bottom_only(sp.domain(mx))
                if q == "all":     # 모두 ⊥(관계 가구원이 없으면 참)
                    return _lit(mx, bot)
                return sp.intersect(ex, _lit(mx, bot.complement()))
            if dom.kind == "fin":
                vals = [v for v in dom.universe if v is not BOTTOM]
                if q == "all":
                    acc = [bx.Box()]
                    for v in vals:
                        acc = sp.intersect(acc, _bool(("has", p.term, v, rel), False))
                    return acc
                out = []
                for v in vals:
                    out = sp.union(out, _bool(("has", p.term, v, rel)))
                return sp.intersect(ex, out)
            return self._atom(p)
        if dom.kind == "num":
            return self._num(p, q, rel, t, ex, nex)
        if dom.kind == "fin":
            return self._fin(p, q, rel, t, dom, ex, nex)
        return self._atom(p)

    def _bottom_terms(self, p, q, rel, base):
        """지침 쪽 ⊥ 가구원 항(§10.0.6). 코드(SQL)는 더하지 않는다."""
        sp = self.sp
        t = self.terms.get(p.term)
        if self.side != "guide" or t is None or not t.nullable:
            return base
        hb = _bool(("has", p.term, BOTTOM, rel))
        sat = self.bottom_sat(p)
        if q == "any":
            if sat:
                ex = _bool(("exists", rel)) if rel else [bx.Box()]
                return sp.union(base, sp.intersect(ex, hb))
            return base
        if sat:
            return base
        return sp.intersect(base, sp.complement(hb))

    def _num(self, p, q, rel, t, ex, nex):
        sp = self.sp
        mx, mn = ("max", p.term, rel), ("min", p.term, rel)
        dmx = sp.domain(mx)
        if p.op == "in" and q == "all" and dmx.integer and isinstance(p.value, tuple):
            vals = sorted(p.value) if all(isinstance(v, int) and not isinstance(v, bool) for v in p.value) else None
            if vals and vals == list(range(vals[0], vals[-1] + 1)):
                p = replace(p, op="between", value=(vals[0], vals[-1]))   # 연속 정수 목록 = 구간
        op = p.op
        bot = bx._bottom_only(dmx)

        def S(o, v):
            return bx._num_cmp(dmx, o, v)
        if q == "any":
            if op in (">=", ">"):
                base = sp.intersect(ex, _lit(mx, S(op, p.value)))
            elif op in ("<=", "<"):
                base = sp.intersect(ex, _lit(mn, S(op, p.value)))
            elif (gap := _num_gap(p, dmx)) is not None:
                # 어느 가구원이 값 구간 [a, b] 밖(⊥ 아님) = 최솟값 < a 또는 최댓값 > b(구간에 빈틈이 없을 때만)
                a, b = gap
                base = sp.intersect(ex, sp.union(_lit(mn, S("<", a)), _lit(mx, S(">", b))))
            else:
                return self._atom(p)
        else:
            if op in (">=", ">"):
                base = _lit(mn, S(op, p.value).union(bot))
            elif op in ("<=", "<"):
                base = _lit(mx, S(op, p.value).union(bot))
            elif op == "=":
                base = sp.intersect(_lit(mn, S("=", p.value).union(bot)), _lit(mx, S("=", p.value).union(bot)))
            elif op == "between":
                lo, hi = p.value
                base = sp.intersect(_lit(mn, S(">=", lo).union(bot)), _lit(mx, S("<=", hi).union(bot)))
            else:
                return self._atom(p)
            if rel:
                base = sp.union(nex, base)
        return self._bottom_terms(p, q, rel, base)

    def _fin(self, p, q, rel, t, dom, ex, nex):
        sp = self.sp
        op, v = p.op, p.value
        if op == "=":
            op, v = "in", (v,)
        elif op == "!=":
            op, v = "not_in", (v,)
        if op not in ("in", "not_in"):
            return self._atom(p)
        vals = set(v)
        has_bot_val = BOTTOM in vals
        vals.discard(BOTTOM)
        U = {x for x in dom.universe if x is not BOTTOM}
        sat = (vals & U) if op == "in" else (U - vals)
        if q == "any":
            out = []
            for c in sorted(sat, key=bx._key):
                out = sp.union(out, _bool(("has", p.term, c, rel)))
            if op == "in" and has_bot_val:
                out = sp.union(out, _bool(("has", p.term, BOTTOM, rel)))
            base = sp.intersect(ex, out)
        else:
            base = [bx.Box()]
            for c in sorted(U - sat, key=bx._key):
                base = sp.intersect(base, _bool(("has", p.term, c, rel), False))
            if rel:
                base = sp.union(nex, base)
        if op == "in" and has_bot_val:
            return base
        return self._bottom_terms(p, q, rel, base)


def region_of(c: Cond, side: str, space: bx.Space, **normal_kw) -> list:
    """조건식 → 영역(정규형 1~5 뒤 6). 절 수 상한을 넘으면 normal.TooLarge 대신 None."""
    from . import normal
    clauses, notes = normal.normalize(c, space.terms, **normal_kw)
    if clauses is None:
        return None
    return Converter(space, side).region(clauses)


# ---------------------------------------------------------------- 실현 확인

INFEASIBLE = "infeasible"
LIMIT = "limit"


@dataclass
class RealizeLimits:
    max_members: int = 8
    max_nodes: int = 200000


@dataclass
class Realization:
    status: str                       # found | infeasible | limit
    household: Household | None = None
    nodes: int = 0
    notes: list = field(default_factory=list)


def _term_of(dim):
    if dim[0] in ("v", "max", "min", "has"):
        return dim[1]
    if dim[0] == "cnt" and dim[2] is not None:
        return phi_of(dim).term
    return None


def _rel_of(dim):
    if dim[0] in ("max", "min"):
        return dim[2]
    if dim[0] == "has":
        return dim[3]
    if dim[0] in ("exists",):
        return dim[1]
    if dim[0] == "cnt":
        return dim[1]
    return None


def candidates_for(term, box: bx.Box, space: bx.Space, extra=()) -> list:
    t = space.terms.get(term)
    dom = bx.term_domain(t)
    vals = []

    def add(v):
        if v is not None and v not in vals and not isinstance(v, bx._Fresh):
            vals.append(v)
    for d, s in box.dims:
        if _term_of(d) != term:
            continue
        if d[0] == "has":
            add(d[2])
        elif d[0] == "cnt":
            ph = phi_of(d)
            if ph.value is not None:
                for v in (ph.value if isinstance(ph.value, tuple) else (ph.value,)):
                    add(v)
                    if dom.kind == "num":
                        e = 1 if dom.integer else (dom.eps or 1)
                        add(bx._shift(v, -e))
                        add(bx._shift(v, e))
        else:
            for v in s.candidates(dom.eps):
                add(v)
            pk = s.pick(dom.eps)
            if pk is not BOTTOM:
                add(pk)                    # 끝점이 없는 구간(전체 등)의 대표 값
    for v in extra:
        add(v)
    if dom.kind == "fin":
        for v in sorted(dom.universe, key=bx._key):
            add(v)
    elif dom.kind == "co":
        add("<다른 값>")
    if dom.kind == "num" and all(v is BOTTOM for v in vals):
        add(0)
    if t is not None and t.nullable:
        add(BOTTOM)
    elif BOTTOM in vals:
        vals.remove(BOTTOM)               # 값 없음을 허용하지 않는 용어의 가구원 값은 ⊥이 될 수 없다
    if not vals:
        vals.append(0 if dom.kind == "num" else "<다른 값>")
    return vals


def _least_count(s, base: int) -> int:
    """정수 구간 집합 s에서 base 이상인 가장 작은 값(없으면 0)."""
    for lo, li, hi, hi_in in s.ivs:
        x = base if lo is None else max(base, lo if li else lo + 1)
        if hi is None or x < hi or (x == hi and hi_in):
            return x
    return 0


def realize(box: bx.Box, space: bx.Space, *, rel_codes=None, single_rels=(), extra: dict | None = None,
            limits: RealizeLimits | None = None, house_terms=(), accept=None, more_members: int = 0) -> Realization:
    """상자를 만족하는 구체 가구를 찾는다(§10.0.6 실현 가능성).

    rel_codes: 관계 코드 그룹(없으면 상자에 나온 관계만), 그 밖에 어느 R에도 들지 않는 관계 "*"를 늘 더한다.
    single_rels: 1인 관계 코드(인원 ≤ 1). extra: 용어 → 더 넣을 후보 값(양쪽 식의 상수 등).
    accept: 상자 밖 조건(지운 묶음 원자 등)을 구체 가구로 확인하는 함수. 거짓이면 다음 가구를 찾는다.
    more_members: 상자에 드러나지 않은 증인 가구원 수(지운 묶음 원자마다 한 명).
    """
    limits = limits or RealizeLimits()
    extra = extra or {}
    dims = [d for d, _ in box.dims]
    if box.empty():
        return Realization(INFEASIBLE)
    sets = dict(box.dims)
    house = sorted({d[1] for d in dims if d[0] == "v" and d[2] == "household"} | set(house_terms))
    terms_m = sorted(({_term_of(d) for d in dims if _term_of(d) and not (d[0] == "v" and d[2] == "household")}
                      | set(extra)) - set(house))
    rels = set(rel_codes or ())
    rels |= {r.split(":", 1)[1] for r in (_rel_of(d) for d in dims) if r}
    rel_opts = sorted(rels) + ["*"]
    single = {r.split(":", 1)[-1] for r in single_rels}
    cands = {t: candidates_for(t, box, space, extra.get(t, ())) for t in terms_m}

    # 가구 단위 값과 원자는 따로 고른다
    house_vals = []
    for t in house:
        d = ("v", t, "household")
        s = sets.get(d)
        pool = candidates_for(t, box, space, extra.get(t, ()))
        v = next((x for x in pool if s is None or s.contains(x)), None)
        if v is None:
            return Realization(INFEASIBLE, notes=[f"가구 값 {t}"])
        house_vals.append((t, v))
    atom_vals = []
    for d in dims:
        if d[0] == "atom":
            atom_vals.append((d[1], sets[d].pick()))

    # 본인 값 후보(본인 차원으로 거름)
    def member_options(rel):
        opts = [()]
        for t in terms_m:
            pool = cands[t]
            if rel is None:
                s = sets.get(("v", t, "self"))
                pool = [x for x in pool if s is None or s.contains(x)]
            opts = [o + ((t, x),) for o in opts for x in pool]
        return [Member(rel, o) for o in opts]

    # 가구원 수 상한: 본인 + 증인(최댓값·최솟값·has 참·존재 참) + 인원 하한
    need = 1
    # 관계 인원(조건 없음) 차원이 있는 관계는 그 관계 가구원을 인원 쪽에서 한 번에 센다. 그 관계의 존재 증인과 조건 인원
    # (조건을 만족하는 그 관계 가구원은 그 관계 가구원의 일부)은 따로 더하지 않고, 인원의 아래 끝으로 올린다:
    # 존재가 참이면 1, 조건 인원이 k 이상이어야 하면 k. 인원 집합의 틈({0} ∪ [2, ∞) 등)을 0으로 세면 가구원을 덜 넣어
    # 실현 불가로 잘못 낸다(§13.5 변이 시험 110이 찾음).
    def _cnt_ok(d, s):
        return d[0] == "cnt" and isinstance(s, bx.NumSet) and bool(s.ivs)
    floor: dict = {}
    for d, s in box.dims:
        if d[0] == "exists" and not s.contains(False):
            floor[d[1]] = max(floor.get(d[1], 0), 1)
        elif _cnt_ok(d, s) and d[1] is not None and d[2] is not None:
            floor[d[1]] = max(floor.get(d[1], 0), _least_count(s, 0))
    counted = {d[1] for d, s in box.dims if _cnt_ok(d, s) and d[1] is not None and d[2] is None}
    for d, s in box.dims:
        if d[0] in ("max", "min"):
            need += 1
        elif d[0] in ("has", "exists") and not s.contains(False):
            if not (d[0] == "exists" and d[1] in counted):
                need += 1
        elif _cnt_ok(d, s):
            if d[1] in counted and d[2] is not None:
                continue                  # 그 관계 인원 쪽에서 셈
            # 가능한 가장 작은 인원: 전체 인원(관계·조건 없음)은 본인 때문에 1 이상
            base = 1 if d[1] is None and d[3] is None else (floor.get(d[1], 0) if d[2] is None else 0)
            need += _least_count(s, base)
    need += more_members
    n_hi = min(need, limits.max_members)
    if need > limits.max_members:
        notes = [f"가구원 수 상한 {limits.max_members} < 필요 {need}"]
    else:
        notes = []

    nodes = 0
    selves = member_options(None)
    others = [m for r in rel_opts for m in member_options(r)]
    order = {m: i for i, m in enumerate(others)}

    def check(members):
        hh = Household(tuple(members), tuple(house_vals), tuple(atom_vals))
        ok = all(s.contains(dim_value(d, hh, space.terms)) for d, s in box.dims)
        if ok and accept is not None:
            try:
                ok = bool(accept(hh))
            except SubjectError:
                ok = False
        return ok, hh

    def prune(members):
        hh = Household(tuple(members), tuple(house_vals), tuple(atom_vals))
        for d, s in box.dims:
            k = d[0]
            if k in ("has", "exists"):
                if dim_value(d, hh, space.terms) and not s.contains(True):
                    return True
            elif k == "cnt":
                v = dim_value(d, hh, space.terms)
                if isinstance(s, bx.NumSet) and s.ivs and s.ivs[-1][2] is not None and v > s.ivs[-1][2]:
                    return True
            elif k in ("max", "min"):
                v = dim_value(d, hh, space.terms)
                if v is BOTTOM or not isinstance(s, bx.NumSet):
                    continue
                if k == "max":
                    rest = bx.NumSet(((v, True, None, False),), False, s.integer, s.dlo, s.nullable)
                else:
                    rest = bx.NumSet(((None, False, v, True),), False, s.integer, s.dlo, s.nullable)
                if rest.intersect(s).empty():
                    return True
        for r in single:
            if sum(1 for m in members[1:] if m.rel == r) > 1:
                return True
        return False

    found = None

    def dfs(members, start, cap):
        nonlocal nodes, found
        nodes += 1
        if nodes > limits.max_nodes:
            raise _Stop
        if prune(members):
            return
        if len(members) == cap:
            ok, hh = check(members)
            if ok:
                found = hh
                raise _Stop
            return
        for m in others[start:]:
            dfs(members + [m], order[m], cap)

    try:
        # 가구원 수를 1부터 늘려 가장 작은 가구를 먼저 찾는다(보고용 반례가 짧아진다)
        for cap in range(1, n_hi + 1):
            for me in selves:
                dfs([me], 0, cap)
    except _Stop:
        pass
    if found is not None:
        return Realization("found", found, nodes, notes)
    if nodes > limits.max_nodes or notes:
        return Realization(LIMIT, None, nodes, notes or [f"탐색 상한 {limits.max_nodes}"])
    return Realization(INFEASIBLE, None, nodes, notes)


class _Stop(Exception):
    pass


def constant_candidates(*conds) -> dict:
    """양쪽 식에 나온 상수(용어별)를 모은다. 실현 확인의 후보 값에 더한다."""
    out: dict = {}
    from .ir import walk
    for c in conds:
        for x in walk(c):
            if isinstance(x, Pred) and x.value is not None:
                vs = x.value if isinstance(x.value, tuple) else (x.value,)
                out.setdefault(x.term, [])
                for v in vs:
                    if v not in out[x.term]:
                        out[x.term].append(v)
    return out


__all__ = ["Household", "Member", "evaluate", "dim_value", "household_point", "Converter", "region_of",
           "realize", "Realization", "RealizeLimits", "INFEASIBLE", "LIMIT", "bundle_atom", "constant_candidates",
           "TRUE", "FALSE"]
