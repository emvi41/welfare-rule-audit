"""상태 치환(설계도 4.8판 §9.7 상태 불변식, §10.0.6 원자, §13.2 116~133).

뒤 단계가 상태 열 S를 읽으면(`StateRead`), 앞 단계가 S를 바꾸는 경로(`StatePath`)로 그 읽기를 조건식으로 바꾼다.

1. 읽기 값 집합 Σ: `=`·`in`은 그 값, `!=`·`not_in`은 값 범위 V에서 뺀 것, `is_null`은 {⊥}, `not_null`은 V.
   ⊥은 Σ에 들지 않는다(SQL 3값 논리). V는 코드 그룹, 없으면 관측된 모든 상태 값.
2. 읽는 행: 읽는 쪽의 키 같음 조건 R과 현재 행 조건. 키 값마다(정해진 유한 집합) 행을 나눈다.
3. 경로마다 그 행에 대해: 키 양립(모르면 맥락·행 원자), 현재 행 대조(모순이면 빠짐, 모르면 행 원자),
   쓰기(Σ 안의 값) / 이탈(Σ 밖의 값·⊥·삭제·현재 행에서 뺌)로 나누고, 이탈은 수동 → 전이 → 순서 미정 순서로 분류.
4. 행마다 χ(m) = W(m) ∧ ¬O_전이(m) ∧ ¬(O_순서미정(m) ∧ τ)를 만든 뒤 한 번만 양화한다.
   본인 행은 χ(본인), ∃ 읽기는 ∨_키 ∃m∈R χ(m), NOT EXISTS는 그 부정. ∃m은 절마다 나누고,
   한 절에 가구원 m의 업무 잎이 둘 이상이면 묶음 opaque 원자(§9.6).
5. 치환 조건: 관련 경로가 모두 해석돼야 하고(아니면 단계 간 미해석), 쓰기 경로가 하나 이상(아니면 작성자 없음).
   치환을 쓰면 경고: 폐쇄 세계 전제, 전이 이탈이 있으면 상태 이탈 순서 전제, 수동 이탈이 있으면 수동 상태 변경 경로 있음.

치환 수준(상태 수준 비교 / 같은 깊이 펼침, §10.1)은 decision이 정한다. 여기서는 그 판단에 필요한 사실(쓰기 경로,
이탈 종류, 붙은 원자 종류)을 함께 돌려준다.

경로 표기(추출기와의 약속):
- `keys`에 없는 키 열은 그 경로가 거르지 않는다(UPDATE가 그 열 조건 없이 모든 행을 고름). INSERT가 키 열을 비우면
  `{키: [null]}`로 적는다.
- `row_subject = member` 경로의 `cond`에서 주체 self 술어는 그 행의 사람 m에 대한 것이고, household 술어는 m에 매이지 않는다.
- 원래 상태 조건은 `cond`에 넣지 않고 `source_state`에 둔다(쓰기 경로는 그것을 상태 술어로 다시 남겨, 한 단계씩 펼친다).
"""
from __future__ import annotations

import itertools
from dataclasses import dataclass, field
from typing import Any

from . import box as bx
from . import normal
from .ir import (BOTTOM, FALSE, TRUE, And, Atom, Cond, Count, Exists, IRError, Not, Or, Origin, Pred, RowBinding,
                 StatePath, canon_json, cond_to_json, walk)

READ_OPS = ("=", "!=", "in", "not_in", "is_null", "not_null")
READ_MODES = ("row", "exists", "not_exists")
NON_BUSINESS = ("procedure", "technical", "permission")

W_CLOSED = "폐쇄 세계 전제"
W_ORDER = "상태 이탈 순서 전제"
W_MANUAL = "수동 상태 변경 경로 있음"
W_TIME = "전이 시점 조건"

R_UNRESOLVED = "단계 간 미해석"
R_NO_WRITER = "상태 값 작성자 없음"
R_TOO_LARGE = "절 수 상한"


class SubstError(IRError):
    pass


@dataclass(frozen=True)
class StateRead:
    """상태 열을 읽는 술어 하나와 그 행 선택."""
    id: str
    column: str
    op: str
    value: Any = None
    term: str | None = None          # 상태 용어(코드 그룹, 원래 상태 조건을 다시 술어로 남길 때)
    mode: str = "row"                # row | exists | not_exists
    rel: str | None = None           # exists·not_exists의 가구원 관계(rel:c). None = 모든 가구원 행(본인 포함)
    keys: Any = None                 # 키 같음 조건 {용어: [값…] 또는 None(조건 없음: 관측된 모든 키 값)}
    current: Cond | None = None      # 현재 행 조건. None이면 현재 행만 고르지 않음
    row_subject: str = "self"        # row 읽기의 행: self(본인 행) | household(가구 행)
    members: bool = True             # exists·not_exists가 가구원 행을 도는지(False면 신청자의 여러 키 행만 돈다)

    def __post_init__(self):
        if self.op not in READ_OPS:
            raise SubstError(f"read {self.id}.op: {self.op!r}")
        if self.mode not in READ_MODES:
            raise SubstError(f"read {self.id}.mode: {self.mode!r}")
        if self.row_subject not in ("self", "household"):
            raise SubstError(f"read {self.id}.row_subject: {self.row_subject!r}")
        if self.op in ("in", "not_in") and not isinstance(self.value, (list, tuple)):
            raise SubstError(f"read {self.id}: {self.op}에는 값 목록")
        if self.op in ("in", "not_in"):
            object.__setattr__(self, "value", tuple(self.value))
        keys = self.keys or {}
        object.__setattr__(self, "keys", tuple(sorted((k, None if v is None else tuple(v)) for k, v in dict(keys).items())))


@dataclass
class SubstConfig:
    business_keys: tuple = ()        # 사업 맥락을 정하는 키 용어(프로필 §9.2). 모르는 값이면 맥락 원자
    observed: dict = field(default_factory=dict)   # 열 → 관측 값(DB SELECT DISTINCT 등)
    volatile_terms: tuple = ()       # 전이 사이에 바뀔 수 있는 용어(소득 등). 치환식에 있으면 "전이 시점 조건"
    limits: normal.Limits | None = None


@dataclass
class PathRole:
    path: str
    row: tuple                       # 키 값 배정((용어, 값), ...)
    role: str                        # write | exit_manual | exit_transition | exit_order | dropped_key | dropped_current | not_exit | unresolved
    atoms: tuple = ()                # 붙은 원자 종류


@dataclass
class Substitution:
    read: str
    status: str                      # ok | unresolved
    cond: Cond | None = None
    sigma: tuple = ()
    reasons: list = field(default_factory=list)
    warnings: list = field(default_factory=list)
    roles: list = field(default_factory=list)
    manual_paths: tuple = ()
    write_paths: tuple = ()
    exit_kinds: tuple = ()
    nested_reads: tuple = ()         # 쓰기 경로의 원래 상태 조건(다음 깊이에서 다시 치환)

    @property
    def ok(self):
        return self.status == "ok"


# ---------------------------------------------------------------- 작은 식 도구

def conj(*xs) -> Cond:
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


def disj(*xs) -> Cond:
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


def neg(x: Cond) -> Cond:
    if x == TRUE:
        return FALSE
    if x == FALSE:
        return TRUE
    return x.item if isinstance(x, Not) else Not(x)


def _vk(v):
    return (v is BOTTOM, str(v))


# ---------------------------------------------------------------- Σ와 값 범위

def universe(read: StateRead, paths, terms: dict, cfg: SubstConfig) -> tuple:
    """상태 값 범위 V: 코드 그룹, 없으면 관측된 모든 값(경로의 쓰기 값, DEFAULT, DB 관측 값, 읽는 값)."""
    t = terms.get(read.term) if read.term else None
    if t is not None and t.codes is not None:
        return tuple(t.codes)
    vals = set()
    for p in paths:
        for v in (p.values or ()):
            if v is not BOTTOM:
                vals.add(v)
        for v in (p.source_state or ()):
            if v is not BOTTOM:
                vals.add(v)
    for v in cfg.observed.get(read.column, ()):
        if v is not None and v is not BOTTOM:
            vals.add(v)
    if read.op in ("=", "!="):
        vals.add(read.value)
    elif read.op in ("in", "not_in"):
        vals |= {v for v in read.value if v is not BOTTOM}
    return tuple(sorted(vals, key=_vk))


def read_sigma(read: StateRead, V: tuple) -> frozenset:
    """읽기 값 집합 Σ(§9.7). ⊥은 is_null에만."""
    op, v = read.op, read.value
    if op == "=":
        return frozenset() if v is BOTTOM else frozenset({v})
    if op == "in":
        return frozenset(v)                    # 목록에 ⊥을 명시했으면 IS NULL을 포함한 목록
    if op == "!=":
        return frozenset(x for x in V if x != v)
    if op == "not_in":
        return frozenset(x for x in V if x not in v)
    if op == "is_null":
        return frozenset({BOTTOM})
    return frozenset(V)                        # not_null


# ---------------------------------------------------------------- 행·키·현재 행

def _row_assignments(read: StateRead, paths) -> list:
    """읽는 쪽이 받을 수 있는 키 값 배정. 키 조건이 없으면(None) 경로들이 쓴 알려진 값 모두."""
    terms_vals = []
    rk = dict(read.keys)
    for p in paths:                            # 경로가 정하는 키 열은 표의 키다: 읽는 쪽이 걸지 않았으면 모든 값
        for k in p.key_map:
            rk.setdefault(k, None)
    for k, vals in sorted(rk.items()):
        if vals is None:
            seen = set()
            for p in paths:
                pv = p.key_map.get(k, "absent")
                if pv not in ("absent", None):
                    seen |= set(pv)
            vals = tuple(sorted(seen, key=_vk))
            if not vals:
                vals = ("*",)                  # 어떤 경로도 이 키를 정하지 않음: 한 행으로 본다
        terms_vals.append([(k, v) for v in vals])
    return [tuple(x) for x in itertools.product(*terms_vals)] if terms_vals else [()]


def _key_atom(path: StatePath, term: str, value, cfg: SubstConfig) -> Atom:
    origin = dict(path.key_origins).get(term) or Origin(f"key:{path.id}:{term}")
    kind = "context" if term in cfg.business_keys else "row"
    return Atom(kind, f"{term}={value}", origin, side="code")


def key_compat(path: StatePath, row: tuple, cfg: SubstConfig):
    """(양립 여부, 붙일 원자 목록). 키 값을 모르면 원자를 붙여 상한 쪽에만 든다."""
    atoms = []
    km = path.key_map
    for term, value in row:
        if term not in km:
            continue                           # 그 키를 거르지 않는 경로(모든 행)
        pv = km[term]
        if pv is None:
            atoms.append(_key_atom(path, term, value, cfg))
        elif value == "*":
            continue
        elif value not in pv:
            return False, []
    return True, atoms


def _row_atom(path: StatePath, read: StateRead, why: str) -> Atom:
    return Atom("row", f"현재 행:{why}", Origin(f"current:{path.id}|{read.id}", RowBinding("current")), side="code")


def current_compat(path: StatePath, read: StateRead, terms: dict):
    """현재 행 대조(§9.7). (양립 여부, 원자 목록)."""
    if read.current is None or path.current in ("none", "new_latest", "same_current", "all_by_key"):
        return True, []
    if path.current == "unknown":
        return True, [_row_atom(path, read, "미상")]
    # filter: 쓰는 행 선택의 현재 행 열 술어와 읽는 쪽 현재 행 조건을 상자로 대조
    sp = bx.Space(terms)
    try:
        a = sp.region(_clauses(path.current_filter, terms))
        b = sp.region(_clauses(read.current, terms))
    except (bx.NotSimple, bx.BoxError, normal.NormalError, normal.TooLarge, TypeError):
        return True, [_row_atom(path, read, "대조 불가")]
    if sp.is_empty(sp.intersect(a, b)):
        return False, []
    if sp.subset(b, a):
        return True, []
    return True, [_row_atom(path, read, "일부 겹침")]


def _clauses(c, terms):
    cl, _ = normal.normalize(c, terms)
    if cl is None:
        raise normal.TooLarge("current")
    return cl


# ---------------------------------------------------------------- 쓰기·이탈 분류

def is_business(c: Cond, terms: dict) -> bool:
    """업무 조건이 있는가. 선택 원자·절차·권한·기술 술어만 있으면 업무 조건이 없다(§9.7 수동 이탈)."""
    for x in walk(c):
        if isinstance(x, Atom):
            if x.kind != "choice":
                return True
        elif isinstance(x, Pred):
            t = terms.get(x.term)
            if t is None or t.category not in NON_BUSINESS:
                return True
        elif isinstance(x, (Exists, Count)):
            return True
    return False


def _value_atom(path: StatePath, read: StateRead, sigma, inside: bool) -> Atom:
    """값이 여럿인 경로에서 '쓰는 값 ∈ Σ'를 나타내는 원자(선택이면 choice). 이탈 쪽은 같은 원자의 부정."""
    kind = "choice" if path.via == "choice" else "unknown"
    origin = path.value_origin or Origin(f"value:{path.id}")
    text = f"{path.column}∈{canon_json(sorted(('⊥' if v is BOTTOM else v) for v in sigma))}"
    return Atom(kind, text, origin, side="code")


def _timing_atom(path: StatePath, read: StateRead) -> Atom:
    return Atom("timing", f"τ({path.id}→{read.id})", Origin(f"timing:{path.id}|{read.id}", RowBinding("state")),
                side="code")


def _state_pred(read: StateRead, path: StatePath, vals) -> Cond | None:
    if not read.term:
        return None
    vals = tuple(vals)
    if vals == (BOTTOM,):
        return Pred(read.term, "self", "is_null")
    return Pred(read.term, "self", "in", vals)


# ---------------------------------------------------------------- 주체: 행마다 χ 후 한 번 양화

def _m_dependent(lit) -> bool:
    x = lit.item if isinstance(lit, Not) else lit
    if isinstance(x, Pred):
        return x.subject == "self"
    if isinstance(x, Atom):
        return x.origin is not None and x.origin.row is not None and x.origin.row.role == "member"
    return False


def _quant_subject(rel):
    return "any" if rel is None else "any:" + rel


def exists_member(chi: Cond, rel, read: StateRead, paths_key: str, terms: dict, limits=None):
    """∃m∈R χ(m). 절마다 m에 매인 잎과 아닌 잎으로 나눈다. m 잎이 하나면 양화 술어, 둘 이상이면 묶음 원자."""
    clauses, notes = normal.normalize(chi, terms, limits=limits)
    if clauses is None:
        return None
    out = []
    subj = _quant_subject(rel)
    for cl in clauses:
        dep = [x for x in cl if _m_dependent(x)]
        ind = [x for x in cl if not _m_dependent(x)]
        if not dep:
            q = Exists(rel) if rel else TRUE
        elif len(dep) == 1 and isinstance(dep[0], Pred):
            p = dep[0]
            q = Pred(p.term, subj, p.op, p.value, unit=p.unit)
        elif len(dep) == 1 and isinstance(dep[0], Not) and isinstance(dep[0].item, Pred) \
                and normal._negatable(dep[0].item, terms.get(dep[0].item.term)):
            p = dep[0].item
            q = Pred(p.term, subj, normal.NEGATE[p.op], p.value, unit=p.unit)
        else:
            body = sorted(canon_json(cond_to_json(x)) for x in dep)
            text = "∃" + (rel or "member") + ":" + "∧".join(body)
            q = Atom("unknown", text, Origin(f"chi:{read.id}|{paths_key}", RowBinding(rel or "member")), side="code")
        out.append(conj(*ind, q))
    return disj(*out)


# ---------------------------------------------------------------- 치환

def substitute(read: StateRead, paths, terms: dict, cfg: SubstConfig | None = None) -> Substitution:
    cfg = cfg or SubstConfig()
    paths = [p for p in paths if p.column == read.column]
    V = universe(read, paths, terms, cfg)
    sigma = read_sigma(read, V)
    res = Substitution(read.id, "ok", sigma=tuple(sorted(sigma, key=_vk)))
    rows = _row_assignments(read, paths)
    if read.mode == "row" and len(rows) > 1:
        res.status = "unresolved"
        res.reasons.append("행 미결정: 읽는 행이 키로 하나로 정해지지 않음(∃ 읽기로만 치환)")
        return res

    manual, writes, exit_kinds, nested = set(), set(), set(), []
    per_row = []
    unresolved = []
    for row in rows:
        W, O_tr, O_ou = [], [], []
        for p in paths:
            ok, katoms = key_compat(p, row, cfg)
            if not ok:
                res.roles.append(PathRole(p.id, row, "dropped_key"))
                continue
            ok, catoms = current_compat(p, read, terms)
            if not ok:
                res.roles.append(PathRole(p.id, row, "dropped_current"))
                continue
            if not _subject_ok(p, read):
                unresolved.append(f"{p.id}: 쓰는 행의 사람과 읽는 행의 주체 관계 미정")
                res.roles.append(PathRole(p.id, row, "unresolved"))
                continue
            if not p.resolved or (p.action == "write" and p.values is None):
                unresolved.append(f"{p.id}: 경로 미해석" if not p.resolved else f"{p.id}: 쓰는 값 집합 미상")
                res.roles.append(PathRole(p.id, row, "unresolved"))
                continue
            extra = tuple(katoms) + tuple(catoms)
            kinds = tuple(sorted({a.kind for a in extra}))
            src_overlap = p.source_state is not None and bool(set(p.source_state) & sigma)
            src_outside = p.source_state is not None and not src_overlap
            if p.action == "write":
                vin = [v for v in p.values if v in sigma]
                vout = [v for v in p.values if v not in sigma]
                mixed = bool(vin) and bool(vout)
                vatom = _value_atom(p, read, sigma, True) if mixed else None
                if vin:
                    sp_ = _state_pred(read, p, p.source_state) if p.source_state is not None else None
                    if p.source_state is not None and sp_ is None:
                        unresolved.append(f"{p.id}: 원래 상태 조건을 남길 상태 용어 없음")
                        res.roles.append(PathRole(p.id, row, "unresolved"))
                        continue
                    if sp_ is not None:
                        nested.append((p.id, tuple(p.source_state)))
                    W.append(conj(p.cond, sp_, vatom, *extra))
                    writes.add(p.id)
                    res.roles.append(PathRole(p.id, row, "write", kinds + (("value",) if vatom else ())))
                if vout:
                    if p.inserts and p.current != "new_latest":
                        res.roles.append(PathRole(p.id, row, "not_exit"))   # 행을 새로 만드는 INSERT(첫 값)
                        continue
                    if read.current is None and p.current == "new_latest":
                        res.roles.append(PathRole(p.id, row, "not_exit"))   # 옛 행이 남는다(현재 행을 읽지 않음)
                        continue
                    if src_outside:
                        res.roles.append(PathRole(p.id, row, "not_exit"))
                        continue
                    ocond = conj(p.cond, neg(vatom) if vatom else None, *extra)
                    kind = _exit_kind(p, ocond, src_overlap, terms, chosen=(p.via == "choice"))
                    _add_exit(kind, p, read, ocond, O_tr, O_ou, manual, exit_kinds)
                    res.roles.append(PathRole(p.id, row, "exit_" + kind, kinds))
            else:
                if src_outside:
                    res.roles.append(PathRole(p.id, row, "not_exit"))
                    continue
                if p.action == "end_current" and read.current is None:
                    res.roles.append(PathRole(p.id, row, "not_exit"))
                    continue
                ocond = conj(p.cond, *extra)
                kind = _exit_kind(p, ocond, src_overlap, terms, chosen=False)
                _add_exit(kind, p, read, ocond, O_tr, O_ou, manual, exit_kinds)
                res.roles.append(PathRole(p.id, row, "exit_" + kind, kinds))
        per_row.append((row, W, O_tr, O_ou))

    # 같은 경로가 다른 값을 쓰는 것은 자기 이탈로 세지 않는다: 쓰기 경로가 자기 하나뿐인 선택 경로는 수동 이탈 아님
    if manual and manual <= writes and len(writes) == len(manual) == 1:
        manual = set()
    if unresolved:
        res.status = "unresolved"
        res.reasons.append(R_UNRESOLVED)
        res.reasons.extend(sorted(set(unresolved)))
        return res
    if not writes:
        res.status = "unresolved"
        res.reasons.append(R_NO_WRITER)
        return res

    paths_key = ",".join(sorted(p.id for p in paths))
    parts = []
    for row, W, O_tr, O_ou in per_row:
        if not W:
            continue
        chi = conj(disj(*W), *(neg(o) for o in O_tr), *(neg(o) for o in O_ou))
        if read.mode == "row" or not read.members:
            parts.append(chi)
        else:
            q = exists_member(chi, read.rel, read, paths_key + "|" + canon_json([list(r) for r in row]), terms,
                              cfg.limits)
            if q is None:
                res.status = "unresolved"
                res.reasons.append(R_TOO_LARGE)
                return res
            parts.append(q)
    cond = disj(*parts)
    if read.mode == "not_exists":
        cond = neg(cond)
    res.cond = cond
    res.write_paths = tuple(sorted(writes))
    res.manual_paths = tuple(sorted(manual))
    res.exit_kinds = tuple(sorted(exit_kinds))
    res.nested_reads = tuple(sorted(set(nested)))
    res.warnings.append(W_CLOSED)
    if "transition" in exit_kinds:
        res.warnings.append(W_ORDER)
    if res.manual_paths:
        res.warnings.append(W_MANUAL)
    if cfg.volatile_terms and any(isinstance(x, Pred) and x.term in cfg.volatile_terms for x in walk(cond)):
        res.warnings.append(W_TIME)
    return res


def _subject_ok(p: StatePath, read: StateRead) -> bool:
    if read.mode == "row" or not read.members:
        if read.row_subject == "household":
            return p.row_subject == "household"
        return p.row_subject in ("self", "member")
    return p.row_subject == "member"


def _exit_kind(p: StatePath, ocond: Cond, src_overlap: bool, terms: dict, chosen: bool) -> str:
    """수동 → 전이 → 순서 미정(앞의 것에 들면 뒤의 것으로 보지 않는다)."""
    if chosen or not is_business(ocond, terms):
        return "manual"
    if src_overlap:
        return "transition"
    return "order"


def _add_exit(kind, p, read, ocond, O_tr, O_ou, manual, exit_kinds):
    exit_kinds.add(kind)
    if kind == "manual":
        manual.add(p.id)
    elif kind == "transition":
        O_tr.append(ocond)
    else:
        O_ou.append(conj(ocond, _timing_atom(p, read)))


def substitute_all(reads, paths, terms: dict, cfg: SubstConfig | None = None) -> dict:
    return {r.id: substitute(r, paths, terms, cfg) for r in reads}


__all__ = ["StateRead", "SubstConfig", "Substitution", "PathRole", "substitute", "substitute_all", "read_sigma",
           "universe", "key_compat", "current_compat", "is_business", "exists_member", "conj", "disj", "neg",
           "W_CLOSED", "W_ORDER", "W_MANUAL", "W_TIME", "R_UNRESOLVED", "R_NO_WRITER", "R_TOO_LARGE"]
