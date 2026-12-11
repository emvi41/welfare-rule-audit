"""§13.5 기준 구현(느림, 시험 전용).

상자 대수를 쓰지 않고 §10.0의 정의를 그대로 옮긴다.
- 입력 공간: 작은 가구 목록 전수. 가구원 수는 1부터 max(역할 수, 인원 술어 경계 + 1)까지(상한 `max_members`),
  관계는 식에 나온 관계 코드·"관계 없음"(`*`), 값은 식의 상수 ±1과 ⊥(값 없음 허용 용어, 본인 포함).
- 술어: 지침은 용어 형식의 ⊥ 규칙(기본값이 있으면 그 값, 없으면 거짓), 코드는 SQL 참 집합(⊥은 IS NULL에서만 참),
  코드 ∀는 NOT EXISTS(가구원 ∧ 거짓 집합)이므로 ⊥ 가구원은 걸리지 않는다(§10.0.6).
- opaque: 점마다 원자에 참·거짓을 모두 넣어 lo(모든 조합에서 참)·hi(어느 조합에서든 참)를 계산한다.
- 판정표 11줄(§10.0.7)과 값 효과(§10.0.5)를 점 집합으로 계산한다.
- 상태 치환: §9.7 치환 식을 쓰지 않고, 치환 전 쓰기·이탈 경로를 정상 상태 순서로 실행해 마지막 값으로 읽는 술어를
  평가한다(`state_bounds`).

엔진(`verdict`)의 함수를 부르지 않는다(판정 이름 상수와 Bound 자료형만 같이 쓴다).
"""
from __future__ import annotations

import itertools
from dataclasses import dataclass, field
from decimal import Decimal

from . import verdict as vd
from .ir import BOTTOM, And, Atom, Const, Count, Exists, Not, Or, Pred, walk
from .subject import Household, Member, parse_subject

NUM = ("int", "money", "decimal", "number", "rate", "count")


class RefLimit(Exception):
    """가구 목록이 상한을 넘음(기준 구현이 판정하지 않음)."""


@dataclass
class RefConfig:
    max_members: int = 4
    max_points: int = 60000
    single_rels: tuple = ()          # 1인 관계(관계 코드 'rel:sp' 형식)


# ---------------------------------------------------------------- 술어(가구원 한 사람)

def _num(v):
    if isinstance(v, bool):
        return None
    if isinstance(v, (int, float, Decimal)):
        return Decimal(str(v))
    return None


def _cmp(op, v, x) -> bool:
    if op == "between":
        lo, hi = x
        return _cmp(">=", v, lo) and _cmp("<=", v, hi)
    if op in ("in", "not_in"):
        hit = any(_cmp("=", v, y) for y in x if y is not BOTTOM)
        return hit if op == "in" else not hit
    a, b = _num(v), _num(x)
    if a is None or b is None:
        a, b = v, x
        if op in ("=", "!="):
            return (a == b) == (op == "=")
        raise ValueError(f"비교할 수 없음: {v!r} {op} {x!r}")
    return {"=": a == b, "!=": a != b, "<": a < b, "<=": a <= b, ">": a > b, ">=": a >= b}[op]


def member_true(p: Pred, v, side: str, terms: dict) -> bool:
    """한 사람 값 v에서 술어가 참인가(쪽의 의미)."""
    if p.op == "is_null":
        return v is BOTTOM
    if p.op == "not_null":
        return v is not BOTTOM
    if v is BOTTOM:
        if p.op == "in" and BOTTOM in tuple(p.value):
            return True                       # 목록에 IS NULL이 함께 있음
        if p.op == "not_in" and BOTTOM in tuple(p.value):
            return False
        t = terms.get(p.term)
        if side == "guide" and t is not None and t.has_null_default:
            return member_true(p, t.null_default, side, terms)
        return False                          # 지침: 기본값 없음 → 거짓, 코드: 비교어의 참 집합 밖
    return _cmp(p.op, v, p.value)


def member_false_code(p: Pred, v, terms: dict) -> bool:
    """SQL 거짓 집합: ⊥은 비교어에서 unknown(거짓 집합 밖), IS [NOT] NULL은 두 값."""
    if p.op in ("is_null", "not_null"):
        return not member_true(p, v, "code", terms)
    if v is BOTTOM:
        return False
    return not member_true(p, v, "code", terms)


def _get(m: Member, term, terms):
    for k, v in m.values:
        if k == term:
            return v
    t = terms.get(term)
    if t is not None and t.nullable:
        return BOTTOM
    raise ValueError(f"가구원 값 없음: {term}")


def _in_rel(hh: Household, rel):
    if rel is None:
        return list(hh.members)
    code = rel.split(":", 1)[1]
    return [m for m in hh.members[1:] if m.rel == code]


def holds(c, hh: Household, side: str, terms: dict, atoms: dict) -> bool:
    if isinstance(c, Const):
        return bool(c.value)
    if isinstance(c, And):
        return all(holds(x, hh, side, terms, atoms) for x in c.items)
    if isinstance(c, Or):
        return any(holds(x, hh, side, terms, atoms) for x in c.items)
    if isinstance(c, Not):
        return not holds(c.item, hh, side, terms, atoms)
    if isinstance(c, Atom):
        return atoms[c.id]
    if isinstance(c, Exists):
        return bool(_in_rel(hh, c.rel))
    if isinstance(c, Count):
        ms = _in_rel(hh, c.rel)
        if c.where is not None:
            ms = [m for m in ms if member_true(c.where, _get(m, c.where.term, terms), side, terms)]
        return _cmp(c.op, len(ms), c.value)
    if isinstance(c, Pred):
        if c.subject == "self":
            return member_true(c, _get(hh.members[0], c.term, terms), side, terms)
        if c.subject == "household":
            v = dict(hh.house).get(c.term, BOTTOM)
            return member_true(c, v, side, terms)
        q, rel = parse_subject(c.subject)
        ms = _in_rel(hh, rel)
        if q == "any":
            return any(member_true(c, _get(m, c.term, terms), side, terms) for m in ms)
        if side == "code":
            return not any(member_false_code(c, _get(m, c.term, terms), terms) for m in ms)
        return all(member_true(c, _get(m, c.term, terms), side, terms) for m in ms)
    raise ValueError(f"평가할 수 없음: {type(c).__name__}")


# ---------------------------------------------------------------- 입력 공간

@dataclass
class Space:
    terms: dict
    points: list = field(default_factory=list)


def _bump(v, d):
    if isinstance(v, bool) or not isinstance(v, (int, float, Decimal)):
        return None
    return v + d


def _consts(conds, members_only=False) -> dict:
    """용어 → 식에 나온 상수. members_only면 본인 외 가구원이 읽는 술어(양화·인원 조건)만."""
    out: dict = {}
    for c in conds:
        for x in walk(c):
            if isinstance(x, Pred) and not (members_only and x.subject in ("self", "household")):
                ps = [x]
            elif isinstance(x, Count) and x.where is not None:
                ps = [x.where]
            else:
                ps = []
            for p in ps:
                vals = p.value if isinstance(p.value, tuple) else (p.value,)
                out.setdefault(p.term, set()).update(v for v in vals if v is not None and v is not BOTTOM)
    return out


def _candidates(term, consts, terms) -> list:
    t = terms.get(term)
    vals: list = []
    if t is not None and t.domain == "code" and t.codes is not None:
        vals = list(t.codes)
    elif t is not None and t.domain == "bool":
        vals = [False, True]
    else:
        # 상수 사이 칸마다 대표 하나: c1-1, c1, (c1, c2) 안의 값, c2, …, ck+1(정수 값이면 칸이 비면 뺀다)
        cs = sorted(consts.get(term, ()), key=lambda v: (str(type(v)), v))
        for i, v in enumerate(cs):
            if i == 0 and _bump(v, -1) is not None:
                vals.append(_bump(v, -1))
            if v not in vals:
                vals.append(v)
            nxt = cs[i + 1] if i + 1 < len(cs) else None
            up = _bump(v, 1)
            if up is not None and (nxt is None or up < nxt) and up not in vals:
                vals.append(up)
        if not vals:
            vals = [0]
        if t is not None and t.has_null_default and t.null_default not in vals:
            vals.append(t.null_default)
    if t is not None and t.nullable:
        vals.append(BOTTOM)
    return vals


def build_space(conds, terms: dict, cfg: RefConfig | None = None) -> Space:
    cfg = cfg or RefConfig()
    conds = [c for c in conds if c is not None]
    consts = _consts(conds)
    mconsts = _consts(conds, members_only=True)
    self_terms, member_terms, house_terms, rels = set(), set(), set(), set()
    roles, count_bound = 1, 0
    quant, counts = set(), set()
    for c in conds:
        for x in walk(c):
            if isinstance(x, Pred):
                if x.subject == "self":
                    self_terms.add(x.term)
                elif x.subject == "household":
                    house_terms.add(x.term)
                else:
                    q, rel = parse_subject(x.subject)
                    member_terms.add(x.term)
                    quant.add((x.subject, x.term, x.op, str(x.value)))
                    if rel:
                        rels.add(rel.split(":", 1)[1])
            elif isinstance(x, Count):
                count_bound = max(count_bound, x.value)
                counts.add(x.key())
                if x.rel:
                    rels.add(x.rel.split(":", 1)[1])
                if x.where is not None:
                    member_terms.add(x.where.term)
            elif isinstance(x, Exists):
                rels.add(x.rel.split(":", 1)[1])
    # 역할 수: 본인 + 양화 술어마다 증인 한 명 + 인원 술어마다 경계 + 1명(관계·조건이 다른 인원 술어는 서로 다른 사람)
    roles += len(quant) + sum(1 for _ in counts) * (count_bound + 1)
    n_max = min(cfg.max_members, max(roles, count_bound + 1)) if (member_terms or rels or count_bound) else 1
    mterms = sorted(member_terms)
    sterms = sorted(self_terms | member_terms)
    hterms = sorted(house_terms)
    single = {r.split(":", 1)[-1] for r in cfg.single_rels}

    def vals_of(ts, cs):
        return [tuple(zip(ts, combo)) for combo in itertools.product(*(_candidates(t, cs, terms) for t in ts))]

    self_opts = vals_of(sterms, consts)
    other_opts = [(r, v) for r in sorted(rels) + ["*"] for v in vals_of(mterms, mconsts)]
    house_opts = vals_of(hterms, consts)
    points = []
    for n in range(1, n_max + 1):
        for others in itertools.combinations_with_replacement(range(len(other_opts)), n - 1):
            rel_count: dict = {}
            for i in others:
                rel_count[other_opts[i][0]] = rel_count.get(other_opts[i][0], 0) + 1
            if any(rel_count.get(r, 0) > 1 for r in single):
                continue
            ms_other = tuple(Member(other_opts[i][0], other_opts[i][1]) for i in others)
            for sv in self_opts:
                for hv in house_opts:
                    points.append(Household((Member(None, sv),) + ms_other, hv))
                    if len(points) > cfg.max_points:
                        raise RefLimit(f"가구 수 {cfg.max_points} 초과")
    return Space(terms, points)


# ---------------------------------------------------------------- lo·hi

def _atoms(c) -> list:
    out = []
    for x in walk(c):
        if isinstance(x, Atom) and x.id not in out:
            out.append(x.id)
    return out


class Evaluator:
    def __init__(self, space: Space):
        self.space = space
        self._cache: dict = {}
        self.kinds: dict = {}

    def vec(self, b: vd.Bound, mode: str) -> tuple:
        """점마다 lo/hi 참거짓."""
        c = b.lo if mode == "lo" else b.hi
        k = (c.key(), b.side, mode)
        if k in self._cache:
            return self._cache[k]
        ids = _atoms(c)
        for x in walk(c):
            if isinstance(x, Atom):
                self.kinds[x.id] = x.kind
        combos = [dict(zip(ids, v)) for v in itertools.product((False, True), repeat=len(ids))]
        agg = any if mode == "hi" else all
        out = tuple(agg(holds(c, hh, b.side, self.space.terms, a) for a in combos) for hh in self.space.points)
        self._cache[k] = out
        return out

    def leaf(self, x):
        if isinstance(x, tuple):
            return self.vec(x[0], x[1])
        n = len(self.space.points)
        if isinstance(x, vd.EAnd):
            acc = (True,) * n
            for y in x.items:
                acc = tuple(a and b for a, b in zip(acc, self.leaf(y)))
            return acc
        if isinstance(x, vd.EOr):
            acc = (False,) * n
            for y in x.items:
                acc = tuple(a or b for a, b in zip(acc, self.leaf(y)))
            return acc
        if isinstance(x, vd.ENot):
            return tuple(not a for a in self.leaf(x.item))
        raise ValueError(x)

    def domain(self, D: vd.Domain) -> tuple:
        return self.leaf(vd.domain_expr(D))

    def atoms_of(self, *bounds) -> dict:
        """식이 실제로 기대는 원자(ID → 종류): 어느 점에서 그 원자 하나만 바꾸면 결과가 바뀐다."""
        out = {}
        for b in bounds:
            for c in {b.lo.key(): b.lo, b.hi.key(): b.hi}.values():
                kinds = {x.id: x.kind for x in walk(c) if isinstance(x, Atom)}
                ids = sorted(kinds)
                for aid in ids:
                    if aid in out:
                        continue
                    rest = [a for a in ids if a != aid]
                    for hh in self.space.points:
                        if any(holds(c, hh, b.side, self.space.terms, {**dict(zip(rest, v)), aid: False})
                               != holds(c, hh, b.side, self.space.terms, {**dict(zip(rest, v)), aid: True})
                               for v in itertools.product((False, True), repeat=len(rest))):
                            out[aid] = kinds[aid]
                            break
        return out


def _bound_conds(*bounds):
    out = []
    for b in bounds:
        out += [b.lo, b.hi]
    return out


# ---------------------------------------------------------------- 판정표(§10.0.7)

@dataclass
class RefVerdict:
    kind: str
    subtypes: list = field(default_factory=list)
    witness: dict = field(default_factory=dict)       # 줄 이름 → 반례 가구

    @property
    def label(self):
        return self.kind + (f"({', '.join(self.subtypes)})" if self.subtypes else "")


def judge_bool(terms: dict, g: vd.GuideBool, c: vd.CodeBool, D: vd.Domain | None = None,
               cfg: RefConfig | None = None, extra_points=()) -> RefVerdict:
    D = D or vd.Domain()
    D = vd.Domain(D.include, D.exclude + tuple(g.exclude))
    side = "code"
    C = vd.any_of(side, (e.C for e in c.entries))
    full = vd.Bound.of(side, Const(True))
    P = {e.id: (e.P or full) for e in c.entries}
    lower_entries = [e for e in c.entries if not e.context]
    bounds = [g.L, g.U, C] + [e.C for e in c.entries] + list(P.values())
    bounds += [b for b, _ in D.include] + [b for _, b in D.exclude]
    space = build_space(_bound_conds(*bounds), terms, cfg)
    space.points += list(extra_points)
    ev = Evaluator(space)
    pts = space.points
    inD = ev.domain(D)
    L, U = g.L, g.U
    wit: dict = {}

    def exists(name, *conds):
        """D 안에서 conds(점별 참거짓)가 모두 참인 점이 있는가."""
        for i, hh in enumerate(pts):
            if inD[i] and all(v[i] for v in conds):
                wit.setdefault(name, hh)
                return True
        return False

    def neg(v):
        return tuple(not a for a in v)

    def wide():
        return any(exists(("wide", e.id), ev.vec(e.C, "lo"), neg(ev.vec(U, "hi"))) for e in c.entries)

    def narrow():
        return not g.no_lower and exists("narrow", ev.vec(L, "lo"), neg(ev.vec(C, "hi")))

    def entry_narrow():
        return not g.no_lower and any(
            exists(("enarrow", e.id), ev.vec(L, "lo"), ev.vec(P[e.id], "hi"), neg(ev.vec(e.C, "hi")))
            for e in lower_entries)

    def lower_match():
        if exists("lmatch", ev.vec(L, "hi"), neg(ev.vec(C, "lo"))):
            return False
        return not any(exists(("elmatch", e.id), ev.vec(L, "hi"), ev.vec(P[e.id], "hi"), neg(ev.vec(e.C, "lo")))
                       for e in lower_entries)

    def upper_ok():
        return not any(exists(("upper", e.id), ev.vec(e.C, "hi"), neg(ev.vec(U, "lo"))) for e in c.entries)

    def no_code():
        return g.no_lower and not exists("noeffect", ev.vec(C, "hi"))

    nl, ou = g.no_lower, g.open_upper
    rows = [
        (vd.V_NO_EFFECT, no_code),
        (vd.V_OVERLAP, lambda: wide() and narrow()),
        (vd.V_WIDE, wide),
        (vd.V_NARROW, narrow),
        (vd.V_ENTRY_NARROW, entry_narrow),
        (vd.V_MATCH, lambda: (not nl and not ou) and lower_match() and upper_ok()),
        (vd.V_UPPER_OK, lambda: (nl and not ou) and upper_ok()),
        (vd.V_LOWER_OK, lambda: (ou and not nl) and lower_match() and upper_ok()),
        (vd.V_GUIDE_OPEN, lambda: (nl and ou) and upper_ok()),
    ]
    for name, f in rows:
        if f():
            return RefVerdict(name, witness=wit)
    kinds = set(ev.atoms_of(L, U, C, *(e.C for e in c.entries), *P.values()).values())
    if not kinds:
        raise AssertionError("opaque 없이 판정표 1~9가 맞지 않음")
    if kinds == {"choice"}:
        subs = []
        if not upper_ok():
            subs.append(vd.S_MANUAL_PATH)
        if not lower_match():
            subs.append(vd.S_MANUAL_DEP)
        return RefVerdict(vd.V_MANUAL, subs, wit)
    subs = [vd.S_OPAQUE] + [vd.S_KIND[k] for k in ("context", "row", "timing") if k in kinds]
    return RefVerdict(vd.V_UNKNOWN, subs, wit)


# ---------------------------------------------------------------- 값 효과(§10.0.5)

def judge_value(terms: dict, g: vd.GuideValue, c: vd.CodeValue, *, term_eps=None, dep: vd.Domain | None = None,
                cfg: RefConfig | None = None) -> RefVerdict:
    """값 효과의 기준 판정. 점마다 정의 여부(lo·hi)와 값 묶음을 직접 계산한다."""
    D = vd.Domain()
    if dep is not None:
        D = vd.Domain(dep.include, dep.exclude)
    D = vd.Domain(D.include, D.exclude + tuple(g.exclude))
    vals = [v for _, v, _ in g.items] + [v for e in c.entries for _, v in e.items]
    classes: list = []
    for v in vals:
        for r in classes:
            if vd.same_value(r[0], v, term_eps) is True:
                r.append(v)
                break
        else:
            classes.append([v])

    def cls(v):
        return next(i for i, r in enumerate(classes) if any(x is v or x == v for x in r))

    gconf = [("지침 값 구간 충돌", b1.and_(b2)) for (b1, v1, _), (b2, v2, _) in itertools.combinations(g.items, 2)
             if cls(v1) != cls(v2)]
    D = vd.Domain(D.include, D.exclude + tuple(gconf))
    bounds = [b for b, _, _ in g.items] + [b for e in c.entries for b, _ in e.items]
    bounds += [b for b, _ in D.include] + [b for _, b in D.exclude]
    space = build_space(_bound_conds(*bounds), terms, cfg)
    ev = Evaluator(space)
    n = len(space.points)
    inD = ev.domain(D)
    if not any(inD):
        return RefVerdict(vd.V_NO_AREA)

    def V(bs, mode):                          # 점마다 bs 중 하나라도 mode로 참
        acc = (False,) * n
        for b in bs:
            acc = tuple(a or x for a, x in zip(acc, ev.vec(b, mode)))
        return acc

    def some(*vs, dom=inD):
        return any(all(v[i] for v in vs) and dom[i] for i in range(n))

    def neg(v):
        return tuple(not a for a in v)

    gb = [b for b, _, _ in g.items]
    Gs = vd.any_of("guide", gb)
    Glo, Ghi = ev.vec(Gs, "lo"), ev.vec(Gs, "hi")
    Gv: dict = {}
    for b, v, _ in g.items:
        Gv.setdefault(cls(v), []).append(b)
    Gvh = {k: ev.vec(vd.any_of("guide", bs), "hi") for k, bs in Gv.items()}
    Call = vd.any_of("code", (b for e in c.entries for b, _ in e.items))
    findings, entries = [], {}
    any_area = False
    if some(Glo, neg(ev.vec(Call, "hi"))):
        any_area = True
        findings.append(vd.V_GUIDE_ONLY if dep is not None else vd.R_NO_DOMAIN)
    for e in c.entries:
        Ci = vd.any_of("code", (b for b, _ in e.items))
        Clo, Chi = ev.vec(Ci, "lo"), ev.vec(Ci, "hi")
        Cv: dict = {}
        for b, v in e.items:
            Cv.setdefault(cls(v), []).append(b)
        Cvh = {k: ev.vec(vd.any_of("code", bs), "hi") for k, bs in Cv.items()}
        f = []
        conflict = (False,) * n
        for (k1, b1), (k2, b2) in itertools.combinations(sorted(Cv.items()), 2):
            both = tuple(a and b for a, b in zip(ev.vec(vd.any_of("code", b1), "hi"), ev.vec(vd.any_of("code", b2), "hi")))
            if some(both):
                f.append(vd.R_VALUE_CONFLICT)
            conflict = tuple(a or b for a, b in zip(conflict, both))
        rest = tuple(d and not x for d, x in zip(inD, conflict))
        if some(Clo, neg(Ghi), dom=rest):
            f.append(vd.V_ENTRY_ONLY if dep is not None else vd.R_NO_DOMAIN)
        area = tuple(a and b for a, b in zip(Glo, Clo))
        keys = sorted(set(Gvh) & set(Cvh))
        same = {k: tuple(a and b for a, b in zip(Gvh[k], Cvh[k])) for k in keys}
        anysame = tuple(any(same[k][i] for k in keys) for i in range(n))
        if some(area, neg(anysame), dom=rest):
            f.append(vd.V_VALUE_MISMATCH if dep is not None else vd.V_VALUE_MISMATCH_NODOM)
        single = (False,) * n
        for k in keys:
            others = [Gvh[j] for j in Gvh if j != k] + [Cvh[j] for j in Cvh if j != k]
            sk = tuple(same[k][i] and not any(o[i] for o in others) for i in range(n))
            single = tuple(a or b for a, b in zip(single, sk))
        if some(area, single, dom=rest):
            f.append(vd.V_MATCH)
        if keys and some(area, anysame, neg(single), dom=rest):
            f.append(vd.S_OPAQUE)
        defined = tuple(a or b for a, b in zip(Ghi, Chi))
        settled = tuple(area[i] or (Clo[i] and not Ghi[i]) or (Glo[i] and not Chi[i]) for i in range(n))
        if some(defined, neg(settled), dom=rest) and vd.S_OPAQUE not in f:
            f.append(vd.S_OPAQUE)
        order = [vd.V_VALUE_MISMATCH, vd.V_ENTRY_ONLY, vd.V_VALUE_MISMATCH_NODOM, vd.R_VALUE_CONFLICT, vd.S_OPAQUE,
                 vd.R_NO_DOMAIN, vd.V_MATCH]
        top = next((k for k in order if k in f), None)
        kind = vd.V_NO_AREA if top is None else (vd.V_UNKNOWN if top in (vd.R_VALUE_CONFLICT, vd.S_OPAQUE,
                                                                             vd.R_NO_DOMAIN) else top)
        entries[e.id] = RefVerdict(kind, [top] if kind == vd.V_UNKNOWN else [])
        if kind != vd.V_NO_AREA:
            any_area = True
    if not any_area:
        return RefVerdict(vd.V_NO_AREA)
    kinds = findings + [x.kind for x in entries.values()]
    order = [vd.V_VALUE_MISMATCH, vd.V_ENTRY_ONLY, vd.V_GUIDE_ONLY, vd.V_VALUE_MISMATCH_NODOM, vd.V_UNKNOWN,
             vd.R_NO_DOMAIN, vd.V_MATCH, vd.V_NO_AREA]
    top = next(k for k in order if k in kinds)
    out = RefVerdict(vd.V_UNKNOWN if top == vd.R_NO_DOMAIN else top)
    out.witness = {"entries": entries}
    return out


def counterexample_holds(terms, kind: str, g: vd.GuideBool, entry: vd.Entry | None, C: vd.Bound, hh) -> bool:
    """엔진 반례 가구를 기준 의미로 다시 평가(§14 확정 판정 재평가).
    엔진은 판정에 쓰지 않은 용어를 가구에 넣지 않으므로, 빠진 값은 아무 값으로 채운다(결과에 영향 없음)."""
    hh = _complete(hh, terms)
    ev = Evaluator(Space(terms, [hh]))
    if kind == vd.V_WIDE:
        return ev.vec(entry.C, "lo")[0] and not ev.vec(g.U, "hi")[0]
    if kind == vd.V_NARROW:
        return ev.vec(g.L, "lo")[0] and not ev.vec(C, "hi")[0]
    if kind == vd.V_ENTRY_NARROW:
        P = entry.P or vd.Bound.of("code", Const(True))
        return ev.vec(g.L, "lo")[0] and ev.vec(P, "hi")[0] and not ev.vec(entry.C, "hi")[0]
    raise ValueError(kind)


def _complete(hh: Household, terms: dict) -> Household:
    def fill(values):
        have = {k for k, _ in values}
        add = []
        for t, td in sorted(terms.items()):
            if t in have or td.nullable:
                continue
            add.append((t, td.codes[0] if td.codes else (False if td.domain == "bool" else 0)))
        return tuple(values) + tuple(add)
    return Household(tuple(Member(m.rel, fill(m.values)) for m in hh.members), hh.house, hh.atoms)


# ---------------------------------------------------------------- 상태 치환 기준(§13.5): 경로를 정상 상태 순서로 실행

NOROW = "<행 없음>"
NON_BUSINESS_CATEGORIES = ("procedure", "technical", "permission")


class RefCycle(Exception):
    """전이 경로가 되풀이되어 고정점이 없음(기준 구현이 판정하지 않음)."""


def state_sigma(op: str, value, V) -> frozenset:
    """읽기 값 집합. SQL 3값 논리: ⊥은 IS NULL에만 든다."""
    if op == "=":
        return frozenset({value})
    if op == "in":
        return frozenset(v for v in value if v is not BOTTOM)
    if op == "!=":
        return frozenset(v for v in V if v != value)
    if op == "not_in":
        return frozenset(v for v in V if v not in value)
    if op == "is_null":
        return frozenset({BOTTOM})
    if op == "not_null":
        return frozenset(V)
    raise ValueError(op)


def _has_business(c, terms: dict) -> bool:
    for x in walk(c):
        if isinstance(x, Atom) and x.kind != "choice":
            return True
        if isinstance(x, Pred):
            t = terms.get(x.term)
            if t is None or t.category not in NON_BUSINESS_CATEGORIES:
                return True
        if isinstance(x, (Exists, Count)):
            return True
    return False


def state_outcomes(op: str, value, paths, hh: Household, terms: dict, V, choice: dict) -> set:
    """한 가구·한 선택 배정에서 읽는 술어가 낼 수 있는 값들(실행 순서마다).

    - 조건(SQL 3값 논리로 참)이 맞는 경로만 실행한다. 쓰기는 행이 없으면 만든다(MERGE), 삭제는 행을 없앤다.
      행을 새로 만드는 INSERT(`inserts`)는 그 행의 첫 값이므로 다른 경로보다 먼저, 행이 없을 때만 실행된다.
    - 원래 상태를 보지 않는 경로는 서로 모든 순서로 실행한다(순서 미정). 그 다음 원래 상태를 보는 경로를
      조건이 맞는 동안 고정점까지 실행한다(갈래가 여럿이면 모두).
    - 수동 이탈은 이탈로 실행하지 않는다: Σ 밖의 값(또는 삭제)을 쓰고 값이 사람의 선택이거나 업무 조건이 없는 경로는
      그 행이 Σ 안에 있을 때 건너뛴다. Σ 밖의 행에서는 실행한다(그때는 다른 상태로 가는 쓰기일 뿐이다).
    """
    sigma = state_sigma(op, value, V)
    acts = []
    for p in paths:
        if not holds(p.cond, hh, "code", terms, {}):
            continue
        if p.action == "delete":
            v = NOROW
        elif p.via == "choice":
            v = choice[p.id]
        else:
            v = p.values[0]
        leaves = v is NOROW or v not in sigma
        manual = leaves and (p.via == "choice" or not _has_business(p.cond, terms))
        acts.append((p, v, manual))
    plain = [a for a in acts if a[0].source_state is None]
    trans = [a for a in acts if a[0].source_state is not None]

    def inside(st):
        return st is not NOROW and st in sigma

    def run(st, seen):
        nxt = [(p, v) for p, v, man in trans
               if st is not NOROW and st in p.source_state and v != st and not (man and inside(st))]
        if not nxt:
            return {st}
        out = set()
        for p, v in nxt:
            if v in seen:
                raise RefCycle(p.id)
            out |= run(v, seen | {v})
        return out

    firsts = [a for a in plain if a[0].inserts]
    others = [a for a in plain if not a[0].inserts]
    orders = [f + o for f in itertools.permutations(firsts) for o in itertools.permutations(others)]
    finals = set()
    for perm in orders:
        st = NOROW
        for p, v, man in perm:
            if p.inserts and st is not NOROW:
                continue
            if not (man and inside(st)):
                st = v
        finals |= run(st, frozenset({st}))
    res = set()
    for f in finals:
        if f is NOROW:
            res.add(False)
        elif op == "is_null":
            res.add(f is BOTTOM)
        else:
            res.add(f in sigma)
    return res


def state_bounds(op: str, value, paths, hh: Household, terms: dict, V) -> tuple:
    """(lo, hi, 순서 의존). lo·hi는 선택 배정과 실행 순서를 모두 본 결과다."""
    chs = [p for p in paths if p.via == "choice" and p.action == "write"]
    outs, order_dep = set(), False
    for combo in itertools.product(*(tuple(p.values) for p in chs)):
        o = state_outcomes(op, value, paths, hh, terms, V, {p.id: v for p, v in zip(chs, combo)})
        order_dep = order_dep or len(o) > 1
        outs |= o
    return (False not in outs, True in outs, order_dep)


def household_from_json(d: dict) -> Household:
    def val(v):
        return BOTTOM if v is None else v
    ms = tuple(Member(m["rel"], tuple((k, val(v)) for k, v in m["values"].items())) for m in d["members"])
    return Household(ms, tuple((k, val(v)) for k, v in d.get("house", {}).items()), tuple(d.get("atoms", {}).items()))


__all__ = ["RefConfig", "RefLimit", "RefVerdict", "build_space", "judge_bool", "judge_value", "holds", "member_true",
           "counterexample_holds", "household_from_json", "Evaluator", "Space"]
