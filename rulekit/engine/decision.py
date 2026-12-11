"""결정 함수 만들기(설계도 4.8판 §10.0.2~10.0.5, §10.0.7 진입점 대상, §10.0.8 전제, §10.1, §10.2 3-1).

- 열쇠(`function_key`): 불리언·열거형 효과는 (효과 용어, 효과 종류, 값, 사업, 단계, 기간), 값 효과는 값을 뺀 열쇠.
- 지침 불리언 함수(`build_guide_bool`): 예외(eff·need·guard·Den, 재귀), 특칙 가족(overrides 추이 폐포)과
  우선 관계 ≻(명시 + 구체성, 추이), 선택 영역 sel_r과 특칙 충돌 K, 대체 후 식, 사업 수준 상속, N·Ex·Den·Cl,
  하한 L·상한 U, 하한 없음·상한 열림, 결합 해석, 독립 허용 확인 후보, 지침 충돌 L ∧ ¬U.
- 지침 값 함수(`build_guide_value`): 대체·예외를 반영한 guard와 값.
- 코드 함수(`build_code_bool`, `build_code_value`): 진입점별 경로 조건의 합, 진입점 대상 P_i(경로 조건·메뉴 근거,
  모든 진입점 근거·서로소·메뉴 근거의 코드 포함 검사), 맥락 원자 진입점.
- 전제 조합(`split_premises`), 중간 술어 펼침(`expand`), 치환 수준 맞춤(`choose_level`), 통합 대기(`hold`).

판정은 `verdict`가 한다. 이 모듈은 규칙에서 식을 만들고, 증명이 필요한 곳(구체성, 서로소)만 `verdict.Judge`를 쓴다.
"""
from __future__ import annotations

from dataclasses import dataclass, field

from . import verdict as vd
from .ir import FALSE, TRUE, And, Atom, Cond, IRError, Not, Or, Pred, Rule, canon_json, walk
from .substitute import W_MANUAL, Substitution

BOOL_ROLES = ("GRANT", "REQUIRE", "EXCLUDE")
VALUE_ROLES = ("SET",)
NOT_COMPARED = ("MANUAL", "EXTERNAL", "INFO")

R_CYCLE = "예외·우선 관계 순환"
R_UNRESOLVED = "단계 간 미해석"
R_HOLD = "통합 대기(효과 정렬 미완)"
C_SPECIAL = "특칙 충돌"
C_GUIDE = "지침 충돌"
N_INDEPENDENT = "독립 허용 확인 후보"
N_UNCONFIRMED = "특칙 관계 미확인"


class DecisionError(IRError):
    pass


class Cycle(DecisionError):
    pass


def _and(*xs):
    return vd._and(*xs)


def _or(*xs):
    return vd._or(*xs)


def _neg(x):
    return vd._neg(x)


# ---------------------------------------------------------------- 열쇠와 모으기

def _ctx(r: Rule) -> dict:
    return (r.data or {}).get("context") or {}


def is_value_rule(r: Rule) -> bool:
    return r.role in VALUE_ROLES


def function_key(r: Rule, e) -> tuple:
    """결정 함수의 열쇠(§10.1). 값 효과는 값을 넣지 않는다."""
    ctx = _ctx(r)
    period = canon_json(ctx.get("period")) if ctx.get("period") is not None else None
    value = None if is_value_rule(r) else (e.value if e.value is not None else e.to)
    return (e.term, e.type, canon_json(value) if value is not None else None, ctx.get("program"), ctx.get("stage"),
            period)


def _target(r: Rule):
    t = (r.data or {}).get("target")
    return t.get("value") if isinstance(t, dict) else None


@dataclass
class Grouped:
    bool_fns: dict = field(default_factory=dict)       # 열쇠 → [규칙]
    value_fns: dict = field(default_factory=dict)
    not_compared: list = field(default_factory=list)   # (규칙 ID, target) 적용 제외
    exceptions: dict = field(default_factory=dict)     # 부모 규칙 ID → [예외 규칙]


def group_rules(rules) -> Grouped:
    """한 쪽 규칙을 열쇠로 모은다. EXCEPTION은 부모 색인으로, 사업 수준 EXCLUDE·REQUIRE는 같은 사업의 불리언 함수에 더한다."""
    out = Grouped()
    program_level = []
    for r in rules:
        if r.role == "EXCEPTION":
            for p in (r.data or {}).get("exception_of") or ():
                out.exceptions.setdefault(p, []).append(r)
            continue
        if _target(r) in NOT_COMPARED:
            out.not_compared.append((r.id, _target(r)))
            continue
        for e in r.then:
            k = function_key(r, e)
            dst = out.value_fns if is_value_rule(r) else out.bool_fns
            lst = dst.setdefault(k, [])
            if r not in lst:
                lst.append(r)
        if _ctx(r).get("program_level") and r.role in ("EXCLUDE", "REQUIRE"):
            program_level.append(r)
    for k, lst in out.bool_fns.items():
        for r in program_level:
            if _ctx(r).get("program") == k[3] and r not in lst:
                lst.append(r)
    return out


# ---------------------------------------------------------------- 규칙 하나: 유효 조건과 예외(§10.0.2)

def pop(r: Rule) -> Cond:
    return r.population if r.population is not None else TRUE


class _Exc:
    """예외 색인과 재귀 eff(e). 순환이면 Cycle."""

    def __init__(self, exceptions: dict):
        self.ix = exceptions
        self._memo: dict = {}

    def of(self, r: Rule) -> list:
        return list(self.ix.get(r.id, ()))

    def any_eff(self, r: Rule, stack=()) -> Cond:
        return _or(*(self.eff(e, stack + (r.id,)) for e in self.of(r)))

    def eff(self, e: Rule, stack=()) -> Cond:
        if e.id in stack:
            raise Cycle(f"예외 순환: {' → '.join(stack + (e.id,))}")
        if e.id not in self._memo:
            self._memo[e.id] = _and(pop(e), e.when, _neg(self.any_eff(e, stack)))
        return self._memo[e.id]


def eff_rule(r: Rule, x: _Exc) -> Cond:
    """GRANT·EXCLUDE의 유효 조건, SET의 guard."""
    return _and(pop(r), r.when, _neg(x.any_eff(r)))


def den_rule(r: Rule, x: _Exc) -> Cond:
    """GRANT 예외 거부 영역 Den(g) = pop ∧ c ∧ (∨ eff(e))."""
    ex = x.any_eff(r)
    return FALSE if ex == FALSE else _and(pop(r), r.when, ex)


def need_rule(r: Rule, x: _Exc) -> Cond:
    """REQUIRE: pop → (c ∨ (∨ eff(e)))."""
    return _or(_neg(pop(r)), r.when, x.any_eff(r))


# ---------------------------------------------------------------- 특칙 가족과 우선 관계(§10.0.3)

@dataclass
class Family:
    general: Rule
    members: list                     # general 포함
    sel: dict                         # 규칙 ID → 선택 영역 식
    conflict: Cond = FALSE            # 특칙 충돌 K
    order: tuple = ()                 # (상위, 하위) 쌍(추이 폐포)


def _overrides(r: Rule) -> tuple:
    return tuple((r.data or {}).get("overrides") or ())


def _closure(pairs: set) -> set:
    rel = set(pairs)
    changed = True
    while changed:
        changed = False
        for a, b in list(rel):
            for c, d in list(rel):
                if b == c and (a, d) not in rel:
                    rel.add((a, d))
                    changed = True
    return rel


def families(rules: list, judge: vd.Judge | None, notes: list) -> list:
    """같은 역할 규칙의 특칙 가족. 대체 순환·우선 순환이면 Cycle."""
    ids = {r.id: r for r in rules}
    edges = {(r.id, t) for r in rules for t in _overrides(r) if t in ids}
    for r in rules:
        for t in _overrides(r):
            if t not in ids:
                notes.append(f"{r.id}: 대체 대상 {t}가 같은 효과·역할에 없음")
    clo = _closure(edges)
    if any(a == b for a, b in clo):
        raise Cycle("대체(overrides) 순환")
    generals = [r for r in rules if not any(t in ids for t in _overrides(r))]
    out = []
    for g in generals:
        specials = [ids[a] for a, b in clo if b == g.id]
        specials = sorted({s.id: s for s in specials}.values(), key=lambda s: s.id)
        members = [g] + specials
        mids = {m.id for m in members}
        order = {(a, b) for a, b in clo if a in mids and b in mids}
        explicit = _closure(order)
        if judge is not None:
            for i, s1 in enumerate(specials):
                for s2 in specials[i + 1:]:
                    if (s1.id, s2.id) in explicit or (s2.id, s1.id) in explicit:
                        continue
                    if _strict_subset(judge, pop(s1), pop(s2)):
                        order.add((s1.id, s2.id))
                    elif _strict_subset(judge, pop(s2), pop(s1)):
                        order.add((s2.id, s1.id))
        order = _closure(order)
        if any(a == b for a, b in order) or any((b, a) in order for a, b in order):
            raise Cycle("우선 관계(≻) 순환")
        in_a = {m.id: (TRUE if m is g else pop(m)) for m in members}
        sel = {}
        for m in members:
            others = [_neg(in_a[o.id]) for o in members if o is not m and (m.id, o.id) not in order]
            sel[m.id] = _and(in_a[m.id], *others)
        conflict = FALSE if len(members) == 1 else _neg(_or(*sel.values()))
        out.append(Family(g, members, sel, conflict, tuple(sorted(order))))
    return out


def _strict_subset(judge: vd.Judge, a: Cond, b: Cond) -> bool:
    A, B = vd.Bound.of("guide", a), vd.Bound.of("guide", b)
    if judge.subset(((A, "hi"),), ((B, "lo"),)).ok is not True:
        return False
    return judge.subset(((B, "hi"),), ((A, "lo"),)).ok is False


def unconfirmed_specials(fams: list, judge: vd.Judge | None) -> list:
    """대체 관계 없이 대상 포함 관계로 겹치는 같은 역할 규칙(특칙 관계 미확인 후보)."""
    out = []
    if judge is None:
        return out
    gens = [f.general for f in fams]
    for i, a in enumerate(gens):
        for b in gens[i + 1:]:
            if a.population is None and b.population is None:
                continue
            A, B = vd.Bound.of("guide", pop(a)), vd.Bound.of("guide", pop(b))
            if judge.subset(((A, "hi"),), ((B, "lo"),)).ok is True:
                out.append(f"{N_UNCONFIRMED}: {a.id}의 대상이 {b.id}의 대상에 듦")
            elif judge.subset(((B, "hi"),), ((A, "lo"),)).ok is True:
                out.append(f"{N_UNCONFIRMED}: {b.id}의 대상이 {a.id}의 대상에 듦")
    return out


# ---------------------------------------------------------------- 지침 불리언 함수(§10.0.4)

@dataclass
class GuideConfig:
    confirmed_groups: frozenset = frozenset()      # 사람이 확인한 closed_group 묶음 ID
    confirmed_extends: frozenset = frozenset()     # 확인된 extends 규칙 ID
    expand: dict | None = None                     # 중간 술어 → Bound(§10.1 2, 펼침)
    max_depth: int = 4


def build_guide_bool(rules: list, exceptions: dict, judge: vd.Judge | None = None,
                     cfg: GuideConfig | None = None) -> vd.GuideBool:
    cfg = cfg or GuideConfig()
    notes: list = []
    side = "guide"
    try:
        x = _Exc(exceptions)
        by_role = {k: [r for r in rules if r.role == k] for k in BOOL_ROLES}
        fams = {k: families(v, judge, notes) for k, v in by_role.items()}
    except Cycle as e:
        return vd.GuideBool(vd.Bound.of(side, FALSE), vd.Bound.of(side, TRUE), True, True, undecidable=R_CYCLE,
                            notes=(str(e),))
    for k in BOOL_ROLES:
        notes.extend(unconfirmed_specials(fams[k], judge))
    try:
        grant = [(f, _or(*(_and(f.sel[m.id], eff_rule(m, x)) for m in f.members)),
                  _or(*(_and(f.sel[m.id], den_rule(m, x)) for m in f.members))) for f in fams["GRANT"]]
        excl = [_or(*(_and(f.sel[m.id], eff_rule(m, x)) for m in f.members)) for f in fams["EXCLUDE"]]
        need = [_and(*(_or(_neg(f.sel[m.id]), need_rule(m, x)) for m in f.members)) for f in fams["REQUIRE"]]
    except Cycle as e:
        return vd.GuideBool(vd.Bound.of(side, FALSE), vd.Bound.of(side, TRUE), True, True, undecidable=R_CYCLE,
                            notes=(str(e),))
    indep = lambda f: bool((f.general.data or {}).get("independent"))  # noqa: E731
    G = [e for f, e, _ in grant if not indep(f)]
    Gs = [e for f, e, _ in grant if indep(f)]
    N = _and(*need)
    Ex = _or(*excl)
    Den = _or(*(d for _, _, d in grant))
    groups: dict = {}
    for f, e, _ in grant:
        d = f.general.data or {}
        b = d.get("closed_group")
        if b in cfg.confirmed_groups:
            groups.setdefault(b, []).append(e)
        ext = d.get("extends")
        if ext in cfg.confirmed_groups and f.general.id in cfg.confirmed_extends:
            groups.setdefault(ext, []).append(e)
    Cl = _and(*(_or(*es) for es in groups.values()))
    L = _and(_or(_and(_or(*G), N), *Gs), _neg(Ex))
    U = _and(_or(_and(N, Cl), *Gs), _neg(Ex), _neg(Den))
    no_lower = not grant
    open_upper = not fams["REQUIRE"] and not groups
    warnings = []
    if G and fams["REQUIRE"]:
        # 결합 해석은 일반 허용 영역이 필요 조건 밖으로 나갈 때만 결과를 바꾼다(그때만 근사 경고).
        joint = None if judge is None else judge.nonempty(((vd.Bound.of(side, _and(_or(*G), _neg(N))), "hi"),)).ok
        if joint is not False:
            warnings.append(vd.W_JOINT)
    Lb, Ub = vd.Bound.of(side, L), vd.Bound.of(side, U)
    if cfg.expand:
        Lb, Ub = expand(Lb, cfg.expand, cfg.max_depth), expand(Ub, cfg.expand, cfg.max_depth)
    if Gs and judge is not None and N != TRUE:
        chk = judge.nonempty(((vd.Bound.of(side, _and(_or(*Gs), _neg(N))), "hi"),))
        if chk.ok:
            notes.append(N_INDEPENDENT)
    exclude = [(C_SPECIAL, vd.Bound.of(side, f.conflict)) for k in BOOL_ROLES for f in fams[k] if f.conflict != FALSE]
    exclude.append((C_GUIDE, Lb.and_(Ub.neg())))
    return vd.GuideBool(Lb, Ub, no_lower, open_upper, tuple(exclude), tuple(warnings), tuple(notes))


# ---------------------------------------------------------------- 지침 값 함수(§10.0.5)

def effect_value(r: Rule):
    for e in r.then:
        if e.expr is not None:
            return e.expr
        if e.value is not None:
            return e.value
        if e.to is not None:
            return e.to
    return None


def build_guide_value(rules: list, exceptions: dict, judge: vd.Judge | None = None,
                      cfg: GuideConfig | None = None) -> vd.GuideValue:
    cfg = cfg or GuideConfig()
    notes: list = []
    side = "guide"
    try:
        x = _Exc(exceptions)
        fams = families([r for r in rules if r.role == "SET"], judge, notes)
        items = []
        for f in fams:
            for m in f.members:
                b = vd.Bound.of(side, _and(f.sel[m.id], eff_rule(m, x)))
                if cfg.expand:
                    b = expand(b, cfg.expand, cfg.max_depth)
                items.append((b, effect_value(m), m.id))
    except Cycle as e:
        return vd.GuideValue((), undecidable=R_CYCLE, notes=(str(e),))
    exclude = tuple((C_SPECIAL, vd.Bound.of(side, f.conflict)) for f in fams if f.conflict != FALSE)
    return vd.GuideValue(tuple(items), exclude, (), tuple(notes))


# ---------------------------------------------------------------- 코드 함수(§10.0.7, §10.0.8)

def entry_of(r: Rule) -> str:
    d = r.data or {}
    if d.get("entry"):
        return d["entry"]
    for ev in (d.get("evidence") or {}).get("code") or ():
        path = ev.get("path") or ()
        if path:
            return path[0]
    return r.id


def _conjuncts(c: Cond) -> list:
    if isinstance(c, And):
        out = []
        for x in c.items:
            out.extend(_conjuncts(x))
        return out
    return [c]


def _pop_lit(c: Cond, pop_terms) -> bool:
    p = c.item if isinstance(c, Not) else c
    return isinstance(p, Pred) and p.term in pop_terms


def population_terms(guide_rules, terms: dict) -> set:
    """대상 구분 용어: 같은 효과의 지침 population에 쓰인 업무 범주 용어(§10.0.7)."""
    out = set()
    for r in guide_rules:
        if r.population is None:
            continue
        for x in walk(r.population):
            if isinstance(x, Pred):
                t = terms.get(x.term)
                if t is None or t.category == "business":
                    out.add(x.term)
    return out


def _has_context(c: Cond) -> bool:
    return any(isinstance(x, Atom) and x.kind == "context" for x in walk(c))


def build_code_bool(rules: list, *, pop_terms=(), menu: dict | None = None, judge: vd.Judge | None = None,
                    exceptions: dict | None = None) -> vd.CodeBool:
    """진입점별 C_i = (∨ GRANT ∧ ∧ REQUIRE) ∧ ¬∨ EXCLUDE와 진입점 대상 P_i."""
    side = "code"
    x = _Exc(exceptions or {})
    by_entry: dict = {}
    for r in rules:
        by_entry.setdefault(entry_of(r), []).append(r)
    entries = []
    paths: dict = {}
    for eid in sorted(by_entry):
        rs = by_entry[eid]
        g = [eff_rule(r, x) for r in rs if r.role == "GRANT"]
        if not g:
            continue
        need = [need_rule(r, x) for r in rs if r.role == "REQUIRE"]
        ex = [eff_rule(r, x) for r in rs if r.role == "EXCLUDE"]
        C = _and(_or(*g), *need, _neg(_or(*ex)))
        entries.append(vd.Entry(eid, vd.Bound.of(side, C), None, _has_context(C)))
        paths[eid] = g
    P, basis = entry_populations(entries, paths, set(pop_terms), menu or {}, judge)
    entries = [vd.Entry(e.id, e.C, P.get(e.id), e.context) for e in entries]
    return vd.CodeBool(tuple(entries), tuple(basis))


def entry_populations(entries, paths: dict, pop_terms: set, menu: dict, judge) -> tuple:
    """진입점 대상 P_i(§10.0.7). 모든 진입점에 근거가 있고 서로소이고, 메뉴 근거가 코드를 덮을 때만 쓴다."""
    if len(entries) < 2 or judge is None:
        return {}, []
    if any(e.context for e in entries):
        return {}, ["진입점 분리 안 함: 맥락 원자 진입점 있음"]
    P, basis = {}, []
    for e in entries:
        path_p = None
        if pop_terms:
            per = []
            for pc in paths[e.id]:
                lits = [c for c in _conjuncts(pc) if _pop_lit(c, pop_terms)]
                if not lits:
                    per = None
                    break
                per.append(_and(*lits))
            path_p = _or(*per) if per else None
        if e.id in menu:
            P[e.id] = vd.Bound.of("code", menu[e.id])
            basis.append(f"{e.id}: 메뉴 근거" + (" (경로 조건 근거와 다름)" if path_p is not None
                                                   and path_p.key() != menu[e.id].key() else ""))
        elif path_p is not None:
            P[e.id] = vd.Bound.of("code", path_p)
            basis.append(f"{e.id}: 경로 조건 근거")
        else:
            return {}, [f"진입점 분리 안 함: {e.id}에 대상 근거 없음"]
    ids = [e.id for e in entries]
    for i, a in enumerate(ids):
        for b in ids[i + 1:]:
            if judge.nonempty(((P[a], "hi"), (P[b], "hi"))).ok is not False:
                return {}, [f"진입점 분리 안 함: {a}·{b} 대상이 겹치거나 모름"]
    for e in entries:
        if e.id in menu and judge.subset(((e.C, "hi"),), ((P[e.id], "lo"),)).ok is not True:
            return {}, [f"진입점 분리 안 함: {e.id} 코드가 메뉴 대상 밖까지 부여"]
    return P, basis


def build_code_value(rules: list, exceptions: dict | None = None) -> vd.CodeValue:
    side = "code"
    x = _Exc(exceptions or {})
    by_entry: dict = {}
    for r in rules:
        if r.role != "SET":
            continue
        by_entry.setdefault(entry_of(r), []).append((vd.Bound.of(side, eff_rule(r, x)), effect_value(r)))
    entries = tuple(vd.ValueEntry(eid, tuple(items), any(_has_context(b.hi) for b, _ in items))
                    for eid, items in sorted(by_entry.items()))
    return vd.CodeValue(entries)


# ---------------------------------------------------------------- 전제(§10.0.8)

def _premise_key(r: Rule) -> str:
    ps = sorted(canon_json({k: v for k, v in p.items() if k != "confirmed_by"}) for p in r.premises)
    return canon_json(ps)


def split_premises(rules: list) -> tuple:
    """코드 규칙을 전제 값 조합별로 나눈다. 전제가 없는 경로는 모든 조합에 든다.
    전제 용어가 when 안(OR 안 등)에도 나오면 조합으로 나뉘지 않으므로 표본 사유를 돌려준다."""
    combos = sorted({_premise_key(r) for r in rules if r.premises})
    terms = {p.get("term") for r in rules for p in r.premises}
    reasons = []
    for r in rules:
        if any(isinstance(x, Pred) and x.term in terms for x in walk(r.when)):
            reasons.append(f"{r.id}: 전제 용어가 조건식 안에 있음(조합으로 나뉘지 않음)")
    if not combos:
        return {"": list(rules)}, reasons
    out = {k: [r for r in rules if not r.premises or _premise_key(r) == k] for k in combos}
    return out, reasons


# ---------------------------------------------------------------- 중간 술어 펼침(§10.1 2)

def match_key(p: Pred) -> str:
    return canon_json([p.term, p.subject, p.op, None if p.value is None else canon_json(p.value)])


def expand(b: vd.Bound, mapping: dict, depth: int = 4) -> vd.Bound:
    """중간 술어(match_key → Bound)를 펼친다. 긍정 자리: lo에 대상 lo, hi에 대상 hi. 부정 자리(¬ 안): 반대.
    펼친 식에 다시 중간 술어가 있으면 depth까지 되풀이하고, 넘으면 DecisionError(단계 간 미해석)."""
    return vd.Bound(b.side, _expand(b.lo, "lo", mapping, depth), _expand(b.hi, "hi", mapping, depth))


def _expand(c: Cond, mode: str, mapping: dict, depth: int) -> Cond:
    if isinstance(c, Pred):
        t = mapping.get(match_key(c))
        if t is None:
            return c
        if depth <= 0:
            raise DecisionError(f"{R_UNRESOLVED}: 펼침 깊이 상한")
        return _expand(t.lo if mode == "lo" else t.hi, mode, mapping, depth - 1)
    if isinstance(c, Not):
        return _neg(_expand(c.item, "hi" if mode == "lo" else "lo", mapping, depth))
    if isinstance(c, And):
        return _and(*(_expand(x, mode, mapping, depth) for x in c.items))
    if isinstance(c, Or):
        return _or(*(_expand(x, mode, mapping, depth) for x in c.items))
    return c


def guide_target(fn: vd.GuideBool, stop: vd.GuideBool | None = None) -> vd.Bound:
    """지침 중간 술어를 펼칠 대상: 긍정 lo=L, hi=U. 짝지어진 중지 함수가 있으면 대칭으로 뺀다(∧ ¬stop)."""
    b = vd.Bound("guide", fn.L.lo, fn.U.hi)
    if stop is not None:
        b = b.and_(vd.Bound("guide", stop.L.lo, stop.U.hi).neg())
    return b


@dataclass
class Level:
    level: str                        # state | expand | unresolved
    warnings: list = field(default_factory=list)
    reasons: list = field(default_factory=list)


def choose_level(subs: list, *, aligned: bool, all_read: bool, paired_paths=frozenset(),
                 guide_expandable: bool = True) -> Level:
    """치환 수준 맞춤(§10.1). subs: 코드 쪽 읽는 곳마다의 `Substitution`.

    상태 수준: 정렬됨, 참여하는 모든 쪽이 읽음, 모든 읽는 곳의 쓰기 경로가 짝 효과 지점 안이고 맥락·행 원자 없음,
    이탈은 수동뿐. 그렇지 않으면 같은 깊이 펼침(모든 치환이 풀리고 지침 쪽도 펼칠 수 있어야 함). 둘 다 안 되면 미해석.
    """
    reasons = [r for s in subs for r in s.reasons if not s.ok]
    state_ok = aligned and all_read and all(s.ok for s in subs)
    if state_ok:
        for s in subs:
            if set(s.write_paths) - set(paired_paths):
                state_ok = False
                break
            if any(role.role == "write" and set(role.atoms) & {"context", "row"} for role in s.roles):
                state_ok = False
                break
            if set(s.exit_kinds) - {"manual"}:
                state_ok = False
                break
    if state_ok:
        w = [W_MANUAL] if any("manual" in s.exit_kinds for s in subs) else []
        return Level("state", w)
    if subs and all(s.ok for s in subs) and guide_expandable:
        w = []
        for s in subs:
            for x in s.warnings:
                if x not in w:
                    w.append(x)
        return Level("expand", w)
    return Level("unresolved", [], reasons or [R_UNRESOLVED])


def code_mapping(subs: dict, reads: dict) -> dict:
    """읽기 술어(match_key) → 치환식 Bound. reads: 읽기 ID → 코드 식 안의 술어."""
    out = {}
    for rid, s in subs.items():
        if s.ok and rid in reads:
            out[match_key(reads[rid])] = vd.Bound.of("code", s.cond)
    return out


# ---------------------------------------------------------------- 통합 대기(§10.2 3-1)

CLOSED_STATES = ("done", "none", "technical", "outside")


def hold(dep_contexts, status: dict) -> list:
    """의존 맥락 중 효과 정렬이 끝나지 않은 항목. 비어 있지 않으면 확정 판정을 통합 대기로 보류한다."""
    out = []
    for c in dep_contexts:
        st = status.get(c, "pending")
        if st not in CLOSED_STATES and c not in out:
            out.append(c)
    return out


def held(v: vd.Verdict, blocking: list) -> vd.Verdict:
    """확정 판정을 통합 대기로 바꾼다(막은 맥락을 근거에 적음)."""
    if not blocking or v.kind == vd.V_UNKNOWN:
        return v
    return vd.Verdict(vd.V_UNKNOWN, reasons=[R_HOLD], warnings=v.warnings, proof=v.proof, excluded=v.excluded,
                      notes=list(v.notes) + [f"보류 전 판정: {v.label}"] + [f"막은 맥락: {c}" for c in blocking])


__all__ = ["function_key", "group_rules", "Grouped", "build_guide_bool", "build_guide_value", "build_code_bool",
           "build_code_value", "GuideConfig", "families", "Family", "split_premises", "expand", "guide_target",
           "choose_level", "Level", "code_mapping", "hold", "held", "match_key", "population_terms", "entry_of",
           "Substitution"]
