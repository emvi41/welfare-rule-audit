"""결정 함수의 판정(설계도 4.8판 §10.0.5~10.0.7, §10.3, §10.4).

- `Bound`: 한 쪽의 불리언 식. 하한용 식(`lo`)과 상한용 식(`hi`)을 따로 둔다. 보통은 같은 식이고, 중간 술어를
  지침 함수로 펼친 식(§10.1 치환 수준 맞춤 2)에서만 다르다(긍정 자리 lo←L, hi←U, 부정 자리는 반대).
- `Judge`: 한 판정의 공간. 식 → 영역(정규형 1~6, 쪽의 ⊥ 의미), opaque 원자 차원의 투영
  (hi = 어느 한 조합에서 참 = 원자 차원을 지움, lo = 모든 조합에서 참 = ¬hi(¬R)), 구체 가구 확인.
- 포함 판정 `subset`: 차이 상자마다 실현 확인(§10.0.6)으로 구체 가구를 만들고, 양쪽 식을 그 가구에서 다시
  평가한다(원자는 모든 조합을 돈다). 확인된 가구가 있으면 반례(포함 아님), 모든 상자가 실현 불가능하면 포함.
  계산 상한을 넘거나 실현된 가구가 모두 반례가 아니면 모름(None)이다.
- `judge_bool`: 판정표 11줄(§10.0.7). 줄마다 참·거짓·모름을 계산하고, 위에서부터 처음 참인 줄을 쓴다.
  모름이 먼저 나오면 판단 불가(계산 상한·실현 확인 실패)다.
- `judge_value`: 값 효과(§10.0.5). 합 판정(지침만 정함)과 진입점 판정(코드 내부 값 충돌, 진입점만 정함,
  값 비교: 일치·불일치·미분류 의존), 비교 영역 없음.

이 모듈은 결정 함수가 어떻게 만들어졌는지 모른다. 지침 함수(L·U·하한 없음·상한 열림·제외 영역)와 코드 함수
(진입점 C_i·대상 P_i·맥락 원자 여부)는 `decision`이 만들어 넘긴다.
"""
from __future__ import annotations

import itertools
from dataclasses import dataclass, field
from decimal import Decimal
from typing import Any

from . import box as bx
from . import formula as fm
from . import normal
from . import subject as sj
from .ir import BOTTOM, FALSE, TRUE, And, Atom, Cond, Const, Count, IRError, Not, Or, Pred, canon_json, walk

# 판정 이름(§10.0.7, §10.4)
V_NO_EFFECT = "코드 효과 없음"
V_OVERLAP = "겹침"
V_WIDE = "넓음"
V_NARROW = "좁음"
V_ENTRY_NARROW = "진입점 좁음"
V_MATCH = "일치"
V_MATCH_SAMPLED = "일치(표본)"
V_UPPER_OK = "상한 준수"
V_LOWER_OK = "하한 준수"
V_GUIDE_OPEN = "지침 조건 미정"
V_MANUAL = "수동 결정"
V_UNKNOWN = "판단 불가"
V_VALUE_MISMATCH = "값 불일치"
V_VALUE_MISMATCH_NODOM = "값 불일치(정의역 미상)"
V_GUIDE_ONLY = "지침만 정함"
V_ENTRY_ONLY = "진입점만 정함"
V_NO_AREA = "비교 영역 없음"

S_MANUAL_PATH = "수동 결정 경로(지침 상한 밖 부여 가능)"
S_MANUAL_DEP = "수동 결정 의존(하한을 사람 선택에 맡김)"
S_OPAQUE = "미분류 조건 의존"
S_KIND = {"context": "맥락 미상 경로 의존", "row": "행 선택 미상 경로 의존", "timing": "상태 쓰기 순서 의존"}

R_LIMIT = "계산 상한"
R_REALIZE = "실현 확인 실패"
R_VALUE_CONFLICT = "코드 내부 값 충돌"
R_NO_DOMAIN = "정의역 미상"
R_FORMULA = "산식 계산 불가(표본점 없음, §10.2 3-6)"
N_FORMULA = "산식이 다른 값 묶음(표본점에서 다름, §10.2 3-6)"

W_SAMPLED = "표본"
N_CTX_SUM = "합은 맥락 미상 경로 진입점을 넣어야 지침 하한을 채움(§10.0.7)"
W_JOINT = "결합 해석"


class VerdictError(IRError):
    pass


class JudgeLimit(Exception):
    """한 판정의 계산 상한(절 수·상자 수·원자 수)."""


# ---------------------------------------------------------------- 쪽의 식

@dataclass(frozen=True)
class Bound:
    side: str
    lo: Cond
    hi: Cond

    @staticmethod
    def of(side: str, c: Cond) -> "Bound":
        return Bound(side, c, c)

    def neg(self) -> "Bound":
        return Bound(self.side, _neg(self.hi), _neg(self.lo))

    def and_(self, *others) -> "Bound":
        return Bound(self.side, _and(self.lo, *(o.lo for o in others)), _and(self.hi, *(o.hi for o in others)))

    def or_(self, *others) -> "Bound":
        return Bound(self.side, _or(self.lo, *(o.lo for o in others)), _or(self.hi, *(o.hi for o in others)))

    @property
    def exact(self) -> bool:
        return self.lo == self.hi


def _and(*xs) -> Cond:
    items = []
    for x in xs:
        if x is None or x == TRUE:
            continue
        if x == FALSE:
            return FALSE
        items.extend(x.items if isinstance(x, And) else (x,))
    if not items:
        return TRUE
    return items[0] if len(items) == 1 else And(tuple(items))


def _or(*xs) -> Cond:
    items = []
    for x in xs:
        if x is None or x == FALSE:
            continue
        if x == TRUE:
            return TRUE
        items.extend(x.items if isinstance(x, Or) else (x,))
    if not items:
        return FALSE
    return items[0] if len(items) == 1 else Or(tuple(items))


def _neg(x: Cond) -> Cond:
    if isinstance(x, Const):
        return FALSE if x.value else TRUE
    return x.item if isinstance(x, Not) else Not(x)


def all_of(side, bounds) -> Bound:
    bounds = list(bounds)
    if not bounds:
        return Bound.of(side, TRUE)
    return bounds[0].and_(*bounds[1:])


def any_of(side, bounds) -> Bound:
    bounds = list(bounds)
    if not bounds:
        return Bound.of(side, FALSE)
    return bounds[0].or_(*bounds[1:])


# ---------------------------------------------------------------- 판정 공간

@dataclass
class JudgeConfig:
    max_atoms: int = 12                       # 한 식의 opaque 원자 수 상한 k(§10.0.6)
    realize: sj.RealizeLimits = field(default_factory=sj.RealizeLimits)
    rel_codes: tuple = ()                     # 관계 코드 그룹
    single_rels: tuple = ()                   # 1인 관계
    normal_limits: normal.Limits | None = None
    max_boxes: int = 20000


@dataclass
class Check:
    """포함 판정 결과. ok: True(포함)·False(반례 있음)·None(모름)."""
    ok: bool | None
    household: Any = None
    reason: str | None = None


@dataclass
class Domain:
    """비교 영역: 전체에서 `include`(모두 참이어야 함)로 줄이고 `exclude`(이름, Bound)를 뺀다. 제외는 hi로 뺀다."""
    include: tuple = ()          # ((Bound, "lo"|"hi"), ...)
    exclude: tuple = ()          # ((사유, Bound), ...)

    def with_include(self, *parts) -> "Domain":
        return Domain(self.include + tuple(parts), self.exclude)


@dataclass(frozen=True)
class EAnd:
    items: tuple


@dataclass(frozen=True)
class EOr:
    items: tuple


@dataclass(frozen=True)
class ENot:
    item: Any


def _is_leaf(x) -> bool:
    return isinstance(x, tuple) and len(x) == 2 and isinstance(x[0], Bound) and x[1] in ("lo", "hi")


def domain_expr(D: Domain):
    """비교 영역의 영역 식. 제외는 hi(어느 원자 조합에서든 걸리면 뺌)."""
    parts = tuple(D.include) + tuple(ENot((b, "hi")) for _, b in D.exclude)
    return EAnd(parts)


class Judge:
    """판정 하나의 공간. 지침·코드 식이 같은 입력 공간 X를 공유한다(원자는 쪽마다 다른 ID)."""

    def __init__(self, terms: dict, cfg: JudgeConfig | None = None, values: dict | None = None):
        self.terms = terms
        self.cfg = cfg or JudgeConfig()
        self.values = values or {}
        self.space = bx.Space(terms, self.cfg.max_boxes)
        self.sampled: list = []
        self.atom_kinds: dict = {}            # 원자 ID → 종류
        self.atom_reasons: dict = {}          # 원자 ID → 사유(§9.6: 구성원 정의 다름·행 미결정)
        self._full: dict = {}
        self._proj: dict = {}
        self._clauses: dict = {}
        self._lits: dict = {}
        self._consts: dict = {}
        self._house: set = set()
        self._bundles: dict = {}         # 묶음 원자 ID → (술어, 쪽): 구체 가구에서 그 술어로 값을 정한다

    # -------- 식 → 영역
    def _normalize(self, c: Cond, side: str):
        k = (c.key(), side)
        if k in self._clauses:
            return self._clauses[k]
        clauses, notes = normal.normalize(c, self.terms, values=self.values or None, limits=self.cfg.normal_limits)
        if clauses is None:
            raise JudgeLimit("절 수 상한")
        for r in notes.reasons:
            if r not in self.sampled:
                self.sampled.append(r)
        self._register(clauses)
        self._clauses[k] = clauses
        return clauses

    def _register(self, clauses):
        for cl in clauses:
            for lt in cl:
                for x in walk(lt):
                    if isinstance(x, Atom):
                        self.atom_kinds.setdefault(x.id, x.kind)
                        if x.reason:
                            self.atom_reasons.setdefault(x.id, x.reason)
                    elif isinstance(x, Pred):
                        self._const(x)
                    elif isinstance(x, Count) and x.where is not None:
                        self._const(x.where)

    def _const(self, p: Pred):
        lst = self._consts.setdefault(p.term, [])
        if p.subject == "household":
            self._house.add(p.term)
        if p.value is None:
            return
        for v in (p.value if isinstance(p.value, tuple) else (p.value,)):
            if v is not BOTTOM and v not in lst:
                lst.append(v)

    def full(self, c: Cond, side: str) -> list:
        """식의 영역(원자 차원 포함)."""
        k = (c.key(), side)
        if k in self._full:
            return self._full[k]
        clauses = self._normalize(c, side)
        conv = sj.Converter(self.space, side)
        try:
            R = conv.region(clauses)
        except bx.TooLarge:
            raise JudgeLimit("상자 수 상한") from None
        for aid, p in conv.bundles.items():
            self._bundles[aid] = (p, side)
        if len({d for b in R for d, _ in b.dims if d[0] == "atom" and d[1] not in self._bundles}) > self.cfg.max_atoms:
            raise JudgeLimit("원자 수 상한")
        self._full[k] = R
        return R

    def _drop(self, R: list, which) -> list:
        """∃: 원자 차원 중 which(원자 ID → 참)를 지운다."""
        out: list = []
        for b in R:
            nb = bx.Box(tuple((d, s) for d, s in b.dims if not (d[0] == "atom" and which(d[1]))))
            if not nb.empty():
                out = self.space.union(out, [nb])
        return out

    def _quant(self, R: list, which, exists: bool) -> list:
        if exists:
            return self._drop(R, which)
        sp = self.space
        return sp.complement(self._drop(sp.complement(R), which))

    def is_bundle(self, aid) -> bool:
        return aid in self._bundles

    def region(self, b: Bound, mode: str) -> list:
        """mode = hi: 어느 opaque 원자 조합에서든 참, lo: 모든 조합에서 참(§10.0.6).
        묶음 원자(가구에서 정해지는 양화 술어) 차원은 남긴다: 두 쪽이 같은 묶음 원자를 공유하면 차이 계산에서
        서로 맞물리고, 남은 차이 상자는 구체 가구로 실현해 정확히 다시 평가한다(`witness`)."""
        c = b.hi if mode == "hi" else b.lo
        k = (c.key(), b.side, mode)
        if k in self._proj:
            return self._proj[k]
        R = self.full(c, b.side)
        try:
            out = self._quant(R, lambda a: a not in self._bundles, mode == "hi")
        except bx.TooLarge:
            raise JudgeLimit("상자 수 상한") from None
        self._proj[k] = out
        return out

    def domain_region(self, D: Domain) -> list:
        return self.rgn(domain_expr(D))

    def rgn(self, x) -> list:
        """영역 식(잎 (Bound, mode), `EAnd`·`EOr`·`ENot`) → 영역. 쪽이 다른 식은 영역 단계에서만 합친다."""
        sp = self.space
        if isinstance(x, tuple):
            return self.region(x[0], x[1])
        if isinstance(x, EAnd):
            acc = [bx.Box()]
            for y in x.items:
                acc = sp.intersect(acc, self.rgn(y))
                if not acc:
                    break
            return acc
        if isinstance(x, EOr):
            acc: list = []
            for y in x.items:
                acc = sp.union(acc, self.rgn(y))
            return acc
        if isinstance(x, ENot):
            return sp.complement(self.rgn(x.item))
        raise VerdictError(f"영역 식이 아님: {x!r}")

    def ev(self, x, hh) -> bool:
        if isinstance(x, tuple):
            return self.eval(x[0], x[1], hh)
        if isinstance(x, EAnd):
            return all(self.ev(y, hh) for y in x.items)
        if isinstance(x, EOr):
            return any(self.ev(y, hh) for y in x.items)
        if isinstance(x, ENot):
            return not self.ev(x.item, hh)
        raise VerdictError(f"영역 식이 아님: {x!r}")

    # -------- 구체 가구에서 평가
    def _lit(self, lt, side):
        k = (lt.key(), side)
        if k in self._lits:
            return self._lits[k]
        conv = sj.Converter(self.space, side)
        R = conv.literal(lt)
        for aid, p in conv.bundles.items():
            self._bundles[aid] = (p, side)
        info = (bool(conv.bundles), R, tuple(conv.bundles))
        self._lits[k] = info
        return info

    def _atoms_of(self, clauses, side) -> list:
        ids = []
        for cl in clauses:
            for lt in cl:
                if isinstance(lt, Atom) or (isinstance(lt, Not) and isinstance(lt.item, Atom)):
                    a = lt if isinstance(lt, Atom) else lt.item
                    if a.id not in ids:
                        ids.append(a.id)
                    continue
                bundled, _, bids = self._lit(lt, side)
                if bundled:
                    for x in bids:
                        if x not in ids:
                            ids.append(x)
        return ids

    def _eval_clauses(self, clauses, hh, side, assign) -> bool:
        for cl in clauses:
            ok = True
            for lt in cl:
                if isinstance(lt, Atom):
                    v = assign[lt.id]
                elif isinstance(lt, Not) and isinstance(lt.item, Atom):
                    v = not assign[lt.item.id]
                else:
                    bundled, R, _ = self._lit(lt, side)
                    if bundled:
                        dims = [d for b in R for d, _ in b.dims if d[0] != "atom"]
                        pt = sj.household_point(hh, dims, self.terms)
                        pt.update({("atom", a): assign[a] for a in assign})
                        v = self.space.contains(R, pt)
                    else:
                        v = sj.evaluate(lt, hh, side, self.terms)
                if not v:
                    ok = False
                    break
            if ok:
                return True
        return False

    def eval(self, b: Bound, mode: str, hh) -> bool:
        """구체 가구에서 평가. 묶음 원자는 그 술어로 정확히, opaque 원자는 조합을 모두 본다(hi: 어느, lo: 모든)."""
        c = b.hi if mode == "hi" else b.lo
        clauses = self._normalize(c, b.side)
        all_ids = self._atoms_of(clauses, b.side)
        fixed = {}
        for a in all_ids:
            if a in self._bundles:
                p, side = self._bundles[a]
                fixed[a] = sj.evaluate(p, hh, side, self.terms)
        ids = [a for a in all_ids if a not in fixed]
        if len(ids) > self.cfg.max_atoms:
            raise JudgeLimit("원자 수 상한")
        results = (self._eval_clauses(clauses, hh, b.side, {**fixed, **dict(zip(ids, combo))})
                   for combo in itertools.product((False, True), repeat=len(ids)))
        return any(results) if mode == "hi" else all(results)

    def in_domain(self, D: Domain, hh) -> bool:
        return self.ev(domain_expr(D), hh)

    # -------- 반례 찾기
    def witness(self, R: list, check) -> Check:
        """영역 R 안에서 check(가구)가 참인 구체 가구를 찾는다. ok=False는 찾음(반례), True는 없음."""
        extra = {t: tuple(v) for t, v in self._consts.items()}
        wide = None                        # 묶음 원자용: 상수 양옆 칸의 대표 값까지 넣은 후보
        limit = unverified = False
        for b0 in R:
            if b0.empty():
                continue
            # 묶음 원자 차원은 지우고, 그 술어는 구체 가구 검사(accept)로 맞춘다. 증인 가구원을 한 명씩 더 허용한다.
            nb = sum(1 for d, _ in b0.dims if d[0] == "atom" and d[1] in self._bundles)
            b = bx.Box(tuple((d, s) for d, s in b0.dims if not (d[0] == "atom" and d[1] in self._bundles)))
            if b.empty():
                continue
            if nb and wide is None:
                wide = self._neighbours(extra)
            r = sj.realize(b, self.space, rel_codes=self.cfg.rel_codes, single_rels=self.cfg.single_rels,
                           extra=wide if nb else extra, limits=self.cfg.realize, house_terms=sorted(self._house),
                           accept=check if nb else None, more_members=nb)
            if r.status == sj.INFEASIBLE and nb:
                # 구체 검사를 걸친 탐색이 못 찾은 것은 증명이 아니다. 상자 자체가 실현 불가일 때만 빈 것으로 본다.
                r0 = sj.realize(b, self.space, rel_codes=self.cfg.rel_codes, single_rels=self.cfg.single_rels,
                                extra=extra, limits=self.cfg.realize, house_terms=sorted(self._house))
                if r0.status != sj.INFEASIBLE:
                    unverified = True
                continue
            if r.status == sj.INFEASIBLE:
                continue
            if r.status == sj.LIMIT:
                limit = True
                continue
            try:
                hit = check(r.household)
            except sj.SubjectError:
                hit = False
            if hit:
                return Check(False, r.household)
            unverified = True
        if limit:
            return Check(None, reason=R_LIMIT)
        if unverified:
            return Check(None, reason=R_REALIZE)
        return Check(True)

    def _neighbours(self, extra: dict) -> dict:
        """묶음 술어는 상자 차원이 없어 후보에 그 경계 밖 값이 빠진다. 수 상수마다 양옆 칸의 대표 값을 더한다."""
        out = {}
        for t, vals in extra.items():
            dom = bx.term_domain(self.space.terms.get(t))
            got = list(vals)
            if dom.kind == "num":
                e = 1 if dom.integer else (dom.eps or 1)
                for v in vals:
                    if isinstance(v, (int, float)) and not isinstance(v, bool):
                        for w in (bx._shift(v, -e), bx._shift(v, e)):
                            if w not in got:
                                got.append(w)
            out[t] = tuple(got)
        return out

    def subset(self, lhs, rhs, D: Domain | None = None) -> Check:
        """lhs ∧ D ⊆ rhs. lhs·rhs: 영역 식, 또는 잎 목록(lhs는 모두, rhs는 어느 하나)."""
        lhs = EAnd(tuple(lhs)) if isinstance(lhs, (list, tuple)) and not _is_leaf(lhs) else lhs
        rhs = EOr(tuple(rhs)) if isinstance(rhs, (list, tuple)) and not _is_leaf(rhs) else rhs
        A = EAnd((lhs, domain_expr(D or Domain())))
        try:
            diff = self.space.minus(self.rgn(A), self.rgn(rhs))
        except (JudgeLimit, bx.TooLarge):
            return Check(None, reason=R_LIMIT)
        if self.space.is_empty(diff):
            return Check(True)
        try:
            return self.witness(diff, lambda hh: self.ev(A, hh) and not self.ev(rhs, hh))
        except JudgeLimit:
            return Check(None, reason=R_LIMIT)

    def nonempty(self, parts, D: Domain | None = None) -> Check:
        """parts ∧ D가 비지 않는가. ok=True면 비지 않음(가구가 있음), False면 빔, None은 모름."""
        c = self.subset(parts, EOr(()), D)
        if c.ok is None:
            return c
        return Check(not c.ok, c.household, c.reason)

    def _relevant(self, R: list, aid) -> bool:
        """영역이 원자에 실제로 기대는가: 원자를 참·거짓으로 고정한 두 영역이 다르면 기댄다(상자 수준, 넘치면 기댐)."""
        sp = self.space
        t = sj._bool(("atom", aid), True)
        f = sj._bool(("atom", aid), False)
        only = (lambda a: a == aid)
        RT = self._drop(sp.intersect(R, t), only)
        RF = self._drop(sp.intersect(R, f), only)
        return not (sp.is_empty(sp.minus(RT, RF)) and sp.is_empty(sp.minus(RF, RT)))

    def bound_atoms(self, *bounds) -> dict:
        """식들이 실제로 기대는 opaque 원자(ID → 종류). 묶음 원자와 흡수되어 결과를 바꾸지 않는 원자는 뺀다."""
        out = {}
        for b in bounds:
            for c in {b.lo.key(): b.lo, b.hi.key(): b.hi}.values():
                clauses = self._normalize(c, b.side)
                ids = [a for a in self._atoms_of(clauses, b.side) if a not in self._bundles and a not in out]
                if not ids:
                    continue
                try:
                    R = self.full(c, b.side)
                    rel = [a for a in ids if self._relevant(R, a)]
                except (JudgeLimit, bx.TooLarge):
                    rel = ids
                for aid in rel:
                    out[aid] = self.atom_kinds.get(aid, "unknown")
        return out


# ---------------------------------------------------------------- 3값 논리

def t_not(a):
    return None if a is None else not a


def t_and(*xs):
    if any(x is False for x in xs):
        return False
    if any(x is None for x in xs):
        return None
    return True


def t_or(*xs):
    if any(x is True for x in xs):
        return True
    if any(x is None for x in xs):
        return None
    return False


# ---------------------------------------------------------------- 판정 기록

@dataclass
class Verdict:
    kind: str
    subtypes: list = field(default_factory=list)
    warnings: list = field(default_factory=list)
    proof: str = "exact"
    excluded: list = field(default_factory=list)       # 비지 않은 제외 영역의 사유
    reasons: list = field(default_factory=list)        # 판단 불가 사유
    counterexamples: list = field(default_factory=list)
    notes: list = field(default_factory=list)
    entries: dict = field(default_factory=dict)        # 값 효과: 진입점 → 진입점 판정
    findings: list = field(default_factory=list)       # 값 효과: 비지 않은 판정 영역

    @property
    def label(self) -> str:
        k = self.kind
        if k == V_MATCH and self.proof == "sampled":
            k = V_MATCH_SAMPLED
        if self.subtypes:
            k = f"{k}({', '.join(self.subtypes)})"
        return f"제외 영역 밖에서 {k}" if self.excluded and self.kind != V_UNKNOWN else k

    @property
    def counted_as_match(self) -> bool:
        """경고 없는 증명 일치만 일치로 센다(§10.4)."""
        return self.kind == V_MATCH and self.proof == "exact" and not self.warnings and not self.excluded

    def to_json(self) -> dict:
        d = {"kind": self.kind, "label": self.label, "proof": self.proof}
        for k in ("subtypes", "warnings", "excluded", "reasons", "notes", "findings"):
            v = getattr(self, k)
            if v:
                d[k] = list(v)
        if self.counterexamples:
            d["counterexamples"] = self.counterexamples
        if self.entries:
            d["entries"] = {k: v.to_json() for k, v in self.entries.items()}
        return d


def _cx(what, chk: Check, entry=None) -> dict:
    d = {"what": what, "household": chk.household.to_json()}
    if entry is not None:
        d["entry"] = entry
    return d


def _excluded(judge: Judge, D: Domain) -> list:
    out = []
    for why, b in D.exclude:
        try:
            nonempty = not judge.space.is_empty(judge.region(b, "hi"))
        except JudgeLimit:
            nonempty = True
        if nonempty and why not in out:
            out.append(why)
    return out


def _unknown(reasons, **kw) -> Verdict:
    rs = []
    for r in reasons:
        if r and r not in rs:
            rs.append(r)
    return Verdict(V_UNKNOWN, reasons=rs or [R_LIMIT], **kw)


# ---------------------------------------------------------------- 불리언 효과(§10.0.7)

@dataclass
class GuideBool:
    """지침 불리언 함수(§10.0.4). L·U는 대체·예외를 반영한 식."""
    L: Bound
    U: Bound
    no_lower: bool
    open_upper: bool
    exclude: tuple = ()          # ((사유, Bound), ...) 특칙 충돌·지침 충돌
    warnings: tuple = ()
    notes: tuple = ()
    undecidable: str | None = None


@dataclass
class Entry:
    id: str
    C: Bound                     # 진입점 경로 조건의 합
    P: Bound | None = None       # 진입점 대상(근거 없으면 None = D)
    context: bool = False        # 맥락 원자 진입점(§10.0.8)


@dataclass
class CodeBool:
    entries: tuple
    p_basis: tuple = ()          # 진입점 분리 근거(판정 근거에 남김)
    warnings: tuple = ()
    undecidable: str | None = None


def judge_bool(judge: Judge, g: GuideBool, c: CodeBool, D: Domain | None = None, warnings=()) -> Verdict:
    """판정표 11줄(§10.0.7)."""
    D = D or Domain()
    D = Domain(D.include, D.exclude + tuple(g.exclude))
    warn = _uniq(list(g.warnings) + list(c.warnings) + list(warnings))
    notes = list(g.notes) + list(c.p_basis)
    if g.undecidable or c.undecidable:
        return _unknown([g.undecidable, c.undecidable], warnings=warn, notes=notes)
    try:
        excluded = _excluded(judge, D)
    except JudgeLimit:
        return _unknown([R_LIMIT], warnings=warn, notes=notes)
    side = "code"
    C = any_of(side, (e.C for e in c.entries))
    full = Bound.of(side, TRUE)
    P = {e.id: (e.P or full) for e in c.entries}
    lower_entries = [e for e in c.entries if not e.context]
    memo: dict = {}

    def chk(name, lhs, rhs):
        if name not in memo:
            memo[name] = judge.subset(lhs, rhs, D)
        return memo[name]

    def ok(name, lhs, rhs):
        return chk(name, lhs, rhs).ok

    no_lower, open_upper = g.no_lower, g.open_upper
    L, U = g.L, g.U

    def wide():
        return t_or(*(t_not(ok(("wide", e.id), ((e.C, "lo"),), ((U, "hi"),))) for e in c.entries))

    def narrow():
        if no_lower:
            return False
        return t_not(ok("narrow", ((L, "lo"),), ((C, "hi"),)))

    def entry_narrow():
        if no_lower:
            return False
        return t_or(*(t_not(ok(("enarrow", e.id), ((L, "lo"), (P[e.id], "hi")), ((e.C, "hi"),)))
                      for e in lower_entries))

    def lower_match():
        return t_and(ok("lmatch", ((L, "hi"),), ((C, "lo"),)),
                     *(ok(("elmatch", e.id), ((L, "hi"), (P[e.id], "hi")), ((e.C, "lo"),)) for e in lower_entries))

    def upper_ok():
        return t_and(*(ok(("upper", e.id), ((e.C, "hi"),), ((U, "lo"),)) for e in c.entries))

    def no_code():
        if not no_lower:
            return False
        return ok("noeffect", ((C, "hi"),), ())

    rows = [
        (V_NO_EFFECT, no_code),
        (V_OVERLAP, lambda: t_and(wide(), narrow())),
        (V_WIDE, wide),
        (V_NARROW, narrow),
        (V_ENTRY_NARROW, entry_narrow),
        (V_MATCH, lambda: t_and(not no_lower and not open_upper, lower_match(), upper_ok())),
        (V_UPPER_OK, lambda: t_and(no_lower and not open_upper, upper_ok())),
        (V_LOWER_OK, lambda: t_and(open_upper and not no_lower, lower_match(), upper_ok())),
        (V_GUIDE_OPEN, lambda: t_and(no_lower and open_upper, upper_ok())),
    ]
    base = dict(warnings=warn, notes=notes, excluded=excluded)
    try:
        for name, f in rows:
            v = f()
            if v is None:
                return _unknown([m.reason for m in memo.values() if m.ok is None], **base)
            if v:
                vd = Verdict(name, **base)
                _attach_cx(vd, memo, c)
                if not no_lower and len(lower_entries) < len(c.entries) and name not in (V_NARROW, V_OVERLAP):
                    # 합이 맥락 원자 진입점을 넣어야 지침 하한을 채우면 근거에 적는다(§10.0.7)
                    Cl = any_of(side, (e.C for e in lower_entries))
                    if chk("narrow_lower", ((L, "lo"),), ((Cl, "hi"),)).ok is False:
                        vd.notes.append(N_CTX_SUM)
                if name == V_WIDE and entry_narrow() is True:
                    vd.notes.append("진입점 좁음도 있음")
                return _finish(judge, vd)
        atoms = judge.bound_atoms(L, U, C, *(e.C for e in c.entries), *(P.values()))
    except JudgeLimit:
        return _unknown([R_LIMIT], **base)
    if not atoms:
        # opaque가 없으면 lo = hi이므로 1~9 중 하나가 반드시 맞는다(§10.0.7). 여기 오면 함수 구성이 잘못됨.
        raise VerdictError("opaque가 없는데 판정표 1~9가 맞지 않음")
    kinds = set(atoms.values())
    if kinds == {"choice"}:
        subs = []
        if upper_ok() is False:
            subs.append(S_MANUAL_PATH)
        if lower_match() is False:
            subs.append(S_MANUAL_DEP)
        return _finish(judge, Verdict(V_MANUAL, subs, **base))
    subs = [S_OPAQUE] + [S_KIND[k] for k in ("context", "row", "timing") if k in kinds]
    subs += _uniq([judge.atom_reasons[a] for a in atoms if a in judge.atom_reasons])
    return _finish(judge, Verdict(V_UNKNOWN, subs, **base))


def _attach_cx(vd: Verdict, memo: dict, c: CodeBool):
    if vd.kind in (V_WIDE, V_OVERLAP):
        for e in c.entries:
            m = memo.get(("wide", e.id))
            if m is not None and m.ok is False:
                vd.counterexamples.append(_cx(V_WIDE, m, e.id))
    if vd.kind in (V_NARROW, V_OVERLAP):
        m = memo.get("narrow")
        if m is not None and m.ok is False:
            vd.counterexamples.append(_cx(V_NARROW, m))
    if vd.kind == V_ENTRY_NARROW:
        for e in c.entries:
            m = memo.get(("enarrow", e.id))
            if m is not None and m.ok is False:
                vd.counterexamples.append(_cx(V_ENTRY_NARROW, m, e.id))


def _finish(judge: Judge, vd: Verdict) -> Verdict:
    if judge.sampled:
        vd.proof = "sampled"
        if W_SAMPLED not in vd.warnings:
            vd.warnings.append(W_SAMPLED)
        for r in judge.sampled:
            if r not in vd.notes:
                vd.notes.append(f"표본 사유: {r}")
    return vd


def _uniq(xs):
    out = []
    for x in xs:
        if x and x not in out:
            out.append(x)
    return out


# ---------------------------------------------------------------- 값 효과(§10.0.5)

@dataclass
class GuideValue:
    items: tuple                 # ((Bound guard, 값, 규칙 ID), ...) 대체·예외 반영 뒤
    exclude: tuple = ()
    warnings: tuple = ()
    notes: tuple = ()
    undecidable: str | None = None


@dataclass
class ValueEntry:
    id: str
    items: tuple                 # ((Bound guard, 값), ...)
    context: bool = False


@dataclass
class CodeValue:
    entries: tuple
    warnings: tuple = ()
    undecidable: str | None = None


def _num(v):
    if isinstance(v, bool):
        return None
    if isinstance(v, (int, float, Decimal)):
        return Decimal(str(v))
    return None


def same_value(a, b, eps=None) -> bool | None:
    """값 같음(용어 ε). 산식끼리 글자가 다르면 None(§10.2 3-6에서 비교)."""
    na, nb = _num(a), _num(b)
    if na is not None and nb is not None:
        e = Decimal(str(eps)) if eps is not None else Decimal(0)
        return abs(na - nb) <= e
    if isinstance(a, (dict, list)) or isinstance(b, (dict, list)):
        if canon_json(a) == canon_json(b) or (fm.is_formula(a) and fm.is_formula(b) and fm.same_exact(a, b)):
            return True
        return None
    return a == b


def _classes(values, eps) -> list:
    """값 → 같은 값 묶음. 산식처럼 같음을 모르는 쌍이 있으면 그 둘은 다른 묶음이고 모름 표시를 남긴다."""
    reps: list = []
    for v in values:
        for r in reps:
            if same_value(r[0], v, eps) is True:
                r.append(v)
                break
        else:
            reps.append([v])
    return reps


def judge_value(judge: Judge, g: GuideValue, c: CodeValue, *, term_eps=None, dep: Domain | None = None,
                D: Domain | None = None) -> Verdict:
    """값 효과 판정. dep: depends_on으로 줄인 정의역(U_hi(dep) ∧ C_hi(dep)), 없으면 정의역 미상 규칙."""
    D = D or Domain()
    if dep is not None:
        D = Domain(D.include + dep.include, D.exclude + dep.exclude)
    D = Domain(D.include, D.exclude + tuple(g.exclude))
    warn = _uniq(list(g.warnings) + list(c.warnings))
    notes = list(g.notes)
    if g.undecidable or c.undecidable:
        return _unknown([g.undecidable, c.undecidable], warnings=warn, notes=notes)
    gside, cside = "guide", "code"
    all_vals = [v for _, v, _ in g.items] + [v for e in c.entries for _, v in e.items]
    classes = _classes(all_vals, term_eps)

    def cls(v):
        for i, r in enumerate(classes):
            if any(x is v or x == v for x in r):
                return i
        raise VerdictError(f"값 {v!r}")

    formula_cx: dict = {}
    sampled = _formula_classes(judge, g, c, classes, term_eps, D, formula_cx)
    if sampled and W_SAMPLED not in warn:
        warn.append(W_SAMPLED)
    formula_pairs = any(same_value(a[0], b[0], term_eps) is None for a, b in itertools.combinations(classes, 2))
    # 지침 guard끼리 겹치고 값이 다른 영역(대체로 풀리지 않음)은 모순 후보로 D_val에서 뺀다
    gconf = []
    for (b1, v1, r1), (b2, v2, r2) in itertools.combinations(g.items, 2):
        if cls(v1) != cls(v2):
            gconf.append(("지침 값 구간 충돌", b1.and_(b2)))
    D = Domain(D.include, D.exclude + tuple(gconf))
    G = any_of(gside, (b for b, _, _ in g.items))
    Gv = {}
    for b, v, _ in g.items:
        Gv.setdefault(cls(v), []).append(b)
    Gv = {k: any_of(gside, bs) for k, bs in Gv.items()}
    Call = any_of(cside, (b for e in c.entries for b, _ in e.items))
    base = dict(warnings=warn, notes=notes)
    try:
        excluded = _excluded(judge, D)
        if judge.space.is_empty(judge.domain_region(D)):
            return _finish(judge, Verdict(V_NO_AREA, excluded=excluded, **base))
    except JudgeLimit:
        return _unknown([R_LIMIT], **base)
    vd = Verdict(V_NO_AREA, excluded=excluded, **base)
    if formula_pairs:
        vd.notes.append(N_FORMULA)
    unknowns = []
    any_area = False
    # 합 판정: 지침만 정함
    m = judge.nonempty(EAnd(((G, "lo"), ENot((Call, "hi")))), D)
    guide_only_open = m.ok is None and dep is not None
    if m.ok is None:
        unknowns.append(m.reason)
    elif m.ok:
        any_area = True
        if dep is not None:
            vd.findings.append(V_GUIDE_ONLY)
            vd.counterexamples.append(_cx(V_GUIDE_ONLY, Check(False, m.household)))
        else:
            vd.findings.append(R_NO_DOMAIN)
    for e in c.entries:
        ev = _judge_value_entry(judge, e, G, Gv, cls, D, dep is not None, formula_cx)
        vd.entries[e.id] = ev
        if ev.kind != V_NO_AREA:
            any_area = True
        if ev.kind == V_UNKNOWN and set(ev.reasons) & {R_LIMIT, R_REALIZE}:
            unknowns.extend(ev.reasons)
    if not any_area:
        if unknowns:
            return _unknown(unknowns, **base)
        return _finish(judge, vd)
    kinds = [x for x in vd.findings] + [ev.kind for ev in vd.entries.values()]
    order = [V_VALUE_MISMATCH, V_ENTRY_ONLY, V_GUIDE_ONLY, V_VALUE_MISMATCH_NODOM, V_UNKNOWN, R_NO_DOMAIN, V_MATCH,
             V_NO_AREA]
    top = next((k for k in order if k in kinds), V_NO_AREA)
    vd.kind = V_UNKNOWN if top == R_NO_DOMAIN else top
    if top == R_NO_DOMAIN:
        vd.reasons.append(R_NO_DOMAIN)
    if top == V_UNKNOWN:
        # 진입점 판정이 판단 불가라 함수도 판단 불가면 그 사유를 남긴다(어느 미분류 조건에 기대는지)
        vd.reasons = _uniq(vd.reasons + [r for ev in vd.entries.values() if ev.kind == V_UNKNOWN for r in ev.reasons])
    if unknowns and vd.kind == V_MATCH:
        return _unknown(unknowns, **base)
    if guide_only_open and order.index(top) > order.index(V_GUIDE_ONLY):
        vd.kind, vd.reasons = V_UNKNOWN, _uniq(vd.reasons + unknowns)
    opq = [v for v in all_vals if isinstance(v, dict) and "opaque" in v]
    if (formula_cx.get("unknown") or opq) and vd.kind in (V_VALUE_MISMATCH, V_VALUE_MISMATCH_NODOM, V_MATCH):
        # 산식을 계산할 수 없거나 값 자체가 opaque(값 표 행 미결정 등)면 값 판정을 확정하지 않는다
        why = ([R_FORMULA] if formula_cx.get("unknown") else []) + \
              ([S_OPAQUE] + [v["reason"] for v in opq if v.get("reason")] if opq else [])
        vd.kind, vd.reasons = V_UNKNOWN, _uniq(vd.reasons + why)
    return _finish(judge, vd)


def _formula_classes(judge, g, c, classes: list, eps, D, formula_cx: dict) -> bool:
    """산식이 낀 값 묶음 쌍을 표본점에서 비교한다(§10.2 3-6). 두 값이 함께 쓰이는 영역(지침 guard ∧ 코드 guard ∧ D)의
    표본점에서 값이 다르면 그 가구를 반례 후보로 남기고, 모든 표본점에서 같으면 두 묶음을 합친다(일치(표본)).
    묶음 목록 `classes`를 고친다. 합친 것이 있으면 True."""
    def bounds_of(k, items):
        return [b for b, v in items if any(x is v or x == v for x in classes[k])]
    gitems = [(b, v) for b, v, _ in g.items]
    citems = [(b, v) for e in c.entries for b, v in e.items]
    merged = False
    changed = True
    while changed:
        changed = False
        for i, j in itertools.permutations(range(len(classes)), 2):
            a, b = classes[i][0], classes[j][0]
            if not (fm.is_formula(a) or fm.is_formula(b)) or same_value(a, b, eps) is not None:
                continue
            gb, cb = bounds_of(i, gitems), bounds_of(j, citems)
            if not gb or not cb:
                continue
            region = EAnd(((any_of("guide", gb), "lo"), (any_of("code", cb), "lo")))
            r = _sample_formulas(judge, region, D, a, b, eps)
            if r is None:                          # 함께 쓰이는 영역이 없음
                continue
            if r == "unknown":                     # 영역은 있으나 계산할 수 있는 표본점이 없음(값 표 참조 등)
                formula_cx.setdefault("unknown", True)
                continue
            if r is True:
                classes[i] = classes[i] + classes[j]
                del classes[j]
                merged = changed = True
                break
            formula_cx[(canon_json(a), canon_json(b))] = r
    return merged


def _sample_formulas(judge, region, D, a, b, eps):
    """영역 안 표본점에서 두 값(산식 또는 수)을 계산한다. 다르면 그 가구, 모두 같으면 True, 점이 없으면 None."""
    base = judge.nonempty(region, D)
    if not base.ok or base.household is None:
        return None
    hh0 = base.household
    terms = sorted(fm.terms_of(a) | fm.terms_of(b))
    consts = fm.consts_of(a) + fm.consts_of(b)
    cands = {}
    for t in terms:
        vals = list(fm.sample_values(consts + list(judge._consts.get(t, ()))))
        try:
            v0 = _hh_value(hh0, t, judge.terms)
            if v0 is not None and fm._num(v0) is not None:
                vals.append(fm._num(v0))
        except sj.SubjectError:
            pass
        cands[t] = sorted(set(vals), key=lambda x: (x <= 0, abs(x)))   # 양수 작은 값부터(읽기 쉬운 반례)
    e = Decimal(str(eps)) if eps is not None else Decimal(0)
    seen = 0
    for combo in _combos([cands[t] for t in terms], 4000):
        env = dict(zip(terms, combo))
        hh = _hh_with(hh0, env, judge.terms)
        try:
            if not judge.ev(region, hh) or not judge.in_domain(D, hh):
                continue
        except (sj.SubjectError, JudgeLimit):
            continue
        va, vb = fm.evaluate(a, env), fm.evaluate(b, env)
        if va is None or vb is None:
            continue
        seen += 1
        if abs(va - vb) > e:
            return hh
    return True if seen else "unknown"


def _combos(lists, limit):
    """곱집합을 앞에서부터 limit개까지(용어가 많으면 각 용어의 값을 고르게 돌린다)."""
    n = 1
    for x in lists:
        n *= max(1, len(x))
    if n <= limit:
        yield from itertools.product(*lists)
        return
    for k in range(limit):
        yield tuple(x[(k * (i + 1) * 7 + k // (i + 1)) % len(x)] for i, x in enumerate(lists))


def _hh_value(hh, term, terms):
    t = terms.get(term)
    if t is not None and t.default_subject == "household":
        return dict(hh.house).get(term)
    return hh.me.get(term, terms)


def _hh_with(hh, env: dict, terms):
    house = dict(hh.house)
    me = dict(hh.me.values)
    for k, v in env.items():
        t = terms.get(k)
        if t is not None and t.default_subject == "household":
            house[k] = v
        else:
            me[k] = int(v) if v == v.to_integral_value() else v
    for k in list(house):
        v = house[k]
        if isinstance(v, Decimal):
            house[k] = int(v) if v == v.to_integral_value() else v
    members = (sj.Member(hh.me.rel, tuple(sorted(me.items()))),) + tuple(hh.members[1:])
    return sj.Household(members, tuple(sorted(house.items())), hh.atoms)


def _atom_subtypes(judge, *bounds) -> list:
    """판정이 기대는 opaque 원자의 하위 유형(맥락·행·시점)과 원자 사유(구성원 정의 다름 등)."""
    try:
        atoms = judge.bound_atoms(*bounds)
    except JudgeLimit:
        return []
    kinds = set(atoms.values())
    return [S_KIND[k] for k in ("context", "row", "timing") if k in kinds] + \
        _uniq([judge.atom_reasons[a] for a in atoms if a in judge.atom_reasons])


def _judge_value_entry(judge, e: ValueEntry, G, Gv, cls, D, has_dep, formula_cx=None) -> Verdict:
    """진입점 판정(§10.0.5). 점마다 위에서부터 처음 맞는 것을 영역으로 나눠 본다."""
    cside = "code"
    Ci = any_of(cside, (b for b, _ in e.items))
    Cv: dict = {}
    for b, v in e.items:
        Cv.setdefault(cls(v), []).append(b)
    Cv = {k: any_of(cside, bs) for k, bs in Cv.items()}
    vd = Verdict(V_NO_AREA)
    reasons: list = []
    order = [V_VALUE_MISMATCH, V_ENTRY_ONLY, V_VALUE_MISMATCH_NODOM, R_VALUE_CONFLICT, S_OPAQUE, R_NO_DOMAIN, V_MATCH]
    pending: list = []                     # 확인하지 못한 검사가 찾으려던 결과(우선순위 비교용)

    def found(x, dom, key):
        chk = judge.nonempty(x, dom)
        if chk.ok is None:
            reasons.append(chk.reason)
            pending.append(order.index(key))
        return chk

    # 1 코드 내부 값 충돌: 진입점 안에서 guard가 겹치고 값이 다른 영역
    pairs = [b1.and_(b2) for (_, b1), (_, b2) in itertools.combinations(sorted(Cv.items()), 2)]
    for b in pairs:
        if found((b, "hi"), D, R_VALUE_CONFLICT).ok and R_VALUE_CONFLICT not in vd.findings:
            vd.findings.append(R_VALUE_CONFLICT)
    rest = Domain(D.include, D.exclude + tuple((R_VALUE_CONFLICT, b) for b in pairs))
    # 2 진입점만 정함: C_i,lo ∧ ¬G_hi
    only = found(EAnd(((Ci, "lo"), ENot((G, "hi")))), rest, V_ENTRY_ONLY if has_dep else R_NO_DOMAIN)
    if only.ok:
        vd.findings.append(V_ENTRY_ONLY if has_dep else R_NO_DOMAIN)
        if has_dep:
            vd.counterexamples.append(_cx(V_ENTRY_ONLY, Check(False, only.household), e.id))
    # 3 값 비교 영역 G_lo ∧ C_i,lo
    area = EAnd(((G, "lo"), (Ci, "lo")))
    keys = sorted(set(Gv) & set(Cv))
    same = [EAnd(((Gv[k], "hi"), (Cv[k], "hi"))) for k in keys]
    mism = found(EAnd((area, ENot(EOr(tuple(same))))), rest,      # V_G ∩ V_C = ∅
                 V_VALUE_MISMATCH if has_dep else V_VALUE_MISMATCH_NODOM)
    if mism.ok:
        vd.findings.append(V_VALUE_MISMATCH if has_dep else V_VALUE_MISMATCH_NODOM)
        hh = mism.household
        for k2, hh2 in (formula_cx or {}).items():
            if k2 == "unknown":
                continue     # 산식이 실제로 다른 표본점이 이 진입점 영역 안이면 그것을 반례로
            try:
                if judge.ev(area, hh2) and judge.in_domain(rest, hh2):
                    hh = hh2
                    break
            except (sj.SubjectError, JudgeLimit):
                pass
        vd.counterexamples.append(_cx(V_VALUE_MISMATCH, Check(False, hh), e.id))
    singles = []
    for k in keys:
        others = tuple(ENot((Gv[j], "hi")) for j in Gv if j != k) + tuple(ENot((Cv[j], "hi")) for j in Cv if j != k)
        singles.append(EAnd((same[keys.index(k)],) + others))   # V_G = V_C = {k}
    if singles and found(EAnd((area, EOr(tuple(singles)))), rest, V_MATCH).ok:
        vd.findings.append(V_MATCH)
    # 그 밖의 값 비교 영역(값이 opaque에 따라 갈림)
    if same and found(EAnd((area, EOr(tuple(same)), ENot(EOr(tuple(singles))))), rest, S_OPAQUE).ok:
        vd.findings.append(S_OPAQUE)
    # 4 정의 여부가 opaque에 달린 영역
    defined = EOr(((G, "hi"), (Ci, "hi")))
    settled = EOr((area, EAnd(((Ci, "lo"), ENot((G, "hi")))), EAnd(((G, "lo"), ENot((Ci, "hi"))))))
    if found(EAnd((defined, ENot(settled))), rest, S_OPAQUE).ok and S_OPAQUE not in vd.findings:
        vd.findings.append(S_OPAQUE)
    top = next((k for k in order if k in vd.findings), None)
    if top is None:
        return _unknown(reasons) if reasons else vd
    if pending and min(pending) < order.index(top):
        # 더 앞선 결과를 찾으려던 검사를 확인하지 못했다: 찾은 것은 남기되 진입점 판정은 판단 불가
        vd.kind, vd.reasons = V_UNKNOWN, _uniq(reasons)
        return vd
    if top in (R_VALUE_CONFLICT, S_OPAQUE, R_NO_DOMAIN):
        vd.kind, vd.reasons = V_UNKNOWN, [top]
        if top == S_OPAQUE:
            vd.reasons += _atom_subtypes(judge, G, Ci)
    else:
        vd.kind = top
    if reasons and vd.kind == V_MATCH:
        return _unknown(reasons)
    return vd


__all__ = ["Bound", "Judge", "EAnd", "EOr", "ENot", "domain_expr", "JudgeConfig", "JudgeLimit", "Check", "Domain", "Verdict", "GuideBool", "Entry",
           "CodeBool", "GuideValue", "ValueEntry", "CodeValue", "judge_bool", "judge_value", "all_of", "any_of",
           "same_value", "t_and", "t_or", "t_not"]
