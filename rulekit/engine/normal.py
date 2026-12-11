"""정규형(설계도 4.8판 §6 정규형 1~5·7)과 증명 동치 병합(§9.8).

- 1 단위: `to_base_units`
- 2 술어 정규화: `normalize_pred`(정수 `> k` → `>= k+1`, between → 두 술어, 코드 `!=` → `not_in`, 부정 밀어 넣기)
- 3 값 표 펼치기: `expand_values`(열린 키는 상한까지, 넘는 구간은 표본 표시)
- 4 파생 용어 펼치기: `expand_derived`(참거짓 정의만. 산식 정의는 펼치지 않음, §7.3)
- 5 DNF: `dnf`(절 수 상한을 넘으면 표본 표시)
- 7 정렬·해시: `canonical`, `rule_canonical`
- 6(상자)은 `box`가 맡는다. 여기서의 해시는 글자 수준 정규형이고, 상자 동치는 `merge_equivalent`의 `equiv`로 넘긴다.

부정은 ⊥을 허용하지 않는 용어에서만 비교어를 뒤집는다. ⊥을 허용하는 용어의 `¬(t > k)`는 ⊥을 포함하므로 `t <= k`가 아니다(§10.0.6).
"""
from __future__ import annotations

import itertools
from dataclasses import dataclass, field
from decimal import Decimal
from typing import Callable

from .ir import (BOTTOM, CMP_OPS, And, Atom, Cond, Const, Count, IRError, Not, Or, Pred, Rule, TermDef, canon_json,
                 cond_to_json, short_hash)

# 기준 단위로 바꾸는 배수. 일반 단위만 둔다(사내 이름 아님). 설정으로 더하거나 바꾼다.
DEFAULT_UNITS = {
    "원": ("원", 1), "천원": ("원", 1000), "만원": ("원", 10000), "백만원": ("원", 1000000), "억원": ("원", 100000000),
    "%": ("%", 1), "퍼센트": ("%", 1),
    "일": ("일", 1), "주": ("일", 7),
    "개월": ("개월", 1), "월": ("개월", 1), "년": ("개월", 12),
    "세": ("세", 1),
}

NEGATE = {"=": "!=", "!=": "=", "<": ">=", "<=": ">", ">": "<=", ">=": "<", "in": "not_in", "not_in": "in",
          "is_null": "not_null", "not_null": "is_null"}
INT_DOMAINS = ("int", "money")  # 날짜는 표기(yyyymmdd 등)에 따라 다음 값이 +1이 아니므로 바꾸지 않는다


class NormalError(IRError):
    pass


@dataclass
class Limits:
    max_clauses: int = 4096
    open_key_cap: int = 10


@dataclass
class Notes:
    """정규화 중 생긴 표시. `sampled`가 참이면 증명이 아니라 표본 비교다(§6 정규형 7)."""
    sampled: bool = False
    reasons: list = field(default_factory=list)

    def mark(self, reason: str):
        self.sampled = True
        if reason not in self.reasons:
            self.reasons.append(reason)


# ---------------------------------------------------------------- 1 단위

def _num(v):
    if isinstance(v, bool) or v is None or v is BOTTOM:
        return v
    if isinstance(v, (int, Decimal)):
        return v
    if isinstance(v, float):
        return Decimal(repr(v))
    return v


def _scale(v, factor):
    v = _num(v)
    if isinstance(v, (int, Decimal)) and not isinstance(v, bool):
        r = v * factor
        if isinstance(r, Decimal) and r == r.to_integral_value():
            return int(r)
        return r
    return v


def to_base_units(c: Cond, terms: dict, units: dict | None = None) -> Cond:
    units = DEFAULT_UNITS if units is None else units

    def conv(p: Pred) -> Pred:
        t = terms.get(p.term)
        src = p.unit or (t.unit if t else None)
        if src is None:
            return p
        if src not in units:
            raise NormalError(f"{p.term}: 모르는 단위 {src!r}(설정 units에 더함)")
        base, factor = units[src]
        if t is not None and t.unit is not None and t.unit in units and units[t.unit][0] != base:
            raise NormalError(f"{p.term}: 단위 {src}와 용어 단위 {t.unit}의 기준이 다름")
        if factor == 1 and p.unit is None:
            return p
        v = p.value
        if isinstance(v, tuple):
            v = tuple(_scale(x, factor) for x in v)
        else:
            v = _scale(v, factor)
        return Pred(p.term, p.subject, p.op, v, p.ref, None)

    return _map_preds(c, conv)


def _map_preds(c: Cond, f: Callable[[Pred], Cond]) -> Cond:
    if isinstance(c, Pred):
        return f(c)
    if isinstance(c, And):
        return And(tuple(_map_preds(x, f) for x in c.items))
    if isinstance(c, Or):
        return Or(tuple(_map_preds(x, f) for x in c.items))
    if isinstance(c, Not):
        return Not(_map_preds(c.item, f))
    if isinstance(c, Count) and c.where is not None:
        w = f(c.where)
        if not isinstance(w, Pred):
            raise NormalError("count.where가 단일 술어가 아니게 됨")
        return Count(c.op, c.value, c.rel, w)
    return c


# ---------------------------------------------------------------- 2 술어 정규화

def _sorted_vals(vals):
    uniq = []
    for v in vals:
        if v not in uniq:
            uniq.append(v)
    return tuple(sorted(uniq, key=lambda v: (v is BOTTOM, type(v).__name__, str(v))))


def normalize_pred(p: Pred, t: TermDef | None, split_between: bool = True) -> Cond:
    """술어 하나를 정규화한다. 결과는 술어 또는 술어의 논리식이다.

    between은 두 술어로 나누되, 주체가 any(가구원 중 누구라도)이면 나누지 않는다: `∃m (a ≤ t(m) ≤ b)`는
    `∃m t(m) ≥ a ∧ ∃m t(m) ≤ b`가 아니다(한 가구원에 대한 묶음, §10.0.6). 인원 술어의 φ도 나누지 않는다.
    """
    dom = t.domain if t else None
    op, v = p.op, p.value
    if p.ref is not None:
        return p
    if op == "between" and (not split_between or p.subject.startswith("any")):
        lo, hi = v
        if dom in INT_DOMAINS and isinstance(lo, int) and isinstance(hi, int) and lo == hi:
            return normalize_pred(Pred(p.term, p.subject, "=", lo), t)
        return p
    if op == "between":
        lo, hi = v
        return And((normalize_pred(Pred(p.term, p.subject, ">=", lo), t),
                    normalize_pred(Pred(p.term, p.subject, "<=", hi), t)))
    if dom == "bool" and op in ("=", "!=") and isinstance(v, bool):
        return Pred(p.term, p.subject, "=", v if op == "=" else (not v))
    if dom == "code":
        if op == "=":
            return Pred(p.term, p.subject, "in", (v,))
        if op == "!=":
            return Pred(p.term, p.subject, "not_in", (v,))
    if op in ("in", "not_in"):
        vals = _sorted_vals(v)
        if t is not None and t.codes is not None:
            bad = [x for x in vals if x not in t.codes and not (x is BOTTOM and t.nullable)]
            if bad:
                raise NormalError(f"{p.term}: 코드 그룹에 없는 값 {bad}")
        if dom == "code" and t is not None and t.codes is not None:
            # 코드 그룹 전체를 덮으면 참·거짓으로 줄이지 않는다(⊥ 처리는 상자 단계). 값 순서만 맞춘다.
            pass
        return Pred(p.term, p.subject, op, vals)
    if dom in INT_DOMAINS and isinstance(v, int) and not isinstance(v, bool):
        if op == ">":
            return Pred(p.term, p.subject, ">=", v + 1)
        if op == "<":
            return Pred(p.term, p.subject, "<=", v - 1)
    if op in ("<", "<=", ">", ">=", "=", "!=") and isinstance(v, float):
        return Pred(p.term, p.subject, op, _num(v))
    return p


def count_of_term(p: Pred, t: TermDef) -> Cond:
    """인원 용어(예: "자녀 수")의 비교를 용어 형식의 인원 정의로 인원 술어로 바꾼다(§6 인원 술어, §13.2 110).
    관계가 여럿인 인원 정의는 관계별 인원의 합이라 인원 차원 하나로 나타낼 수 없어 오류로 둔다(묶음 opaque로 둘 것)."""
    rels = t.count_rels
    if rels is not None and len(rels) != 1:
        raise NormalError(f"{t.id}: 인원 정의의 관계가 {len(rels)}개(합 인원 차원 없음)")
    rel = rels[0] if rels else None
    v = p.value
    if p.op == "between":
        lo, hi = v
        return And((count_of_term(Pred(p.term, p.subject, ">=", lo), t),
                    count_of_term(Pred(p.term, p.subject, "<=", hi), t)))
    if p.op not in CMP_OPS or isinstance(v, bool) or not isinstance(v, int):
        raise NormalError(f"{t.id}: 인원 용어 비교는 정수 비교만({p.op} {v!r})")
    return Count(p.op, v, rel, t.count_where)


def _negatable(p: Pred, t: TermDef | None) -> bool:
    """⊥을 허용하지 않는다고 확인된 용어만 비교어를 뒤집을 수 있다. 용어 형식을 모르면 뒤집지 않는다."""
    return t is not None and not t.nullable and p.op in NEGATE and p.ref is None


def _flip_quant(subject: str) -> str:
    if subject.startswith("any"):
        return "all" + subject[3:]
    if subject.startswith("all"):
        return "any" + subject[3:]
    return subject


def nnf(c: Cond, terms: dict, neg: bool = False) -> Cond:
    """부정을 잎으로 밀어 넣는다. 뒤집을 수 없는 술어·원자·존재는 `Not(잎)`으로 남긴다."""
    if isinstance(c, Const):
        return Const(c.value != neg)
    if isinstance(c, Not):
        return nnf(c.item, terms, not neg)
    if isinstance(c, And):
        items = tuple(nnf(x, terms, neg) for x in c.items)
        return Or(items) if neg else And(items)
    if isinstance(c, Or):
        items = tuple(nnf(x, terms, neg) for x in c.items)
        return And(items) if neg else Or(items)
    if isinstance(c, Pred):
        t = terms.get(c.term)
        if t is not None and (t.count_rels is not None or t.count_where is not None):
            return nnf(count_of_term(c, t), terms, neg)
        q = normalize_pred(c, t)
        if not isinstance(q, Pred):
            return nnf(q, terms, neg)
        if not neg:
            return q
        if _negatable(q, t):
            # ¬∃φ = ∀¬φ, ¬∀φ = ∃¬φ(값 없음을 허용하지 않는 용어만 여기 온다)
            return nnf(Pred(q.term, _flip_quant(q.subject), NEGATE[q.op], q.value, unit=q.unit), terms, False)
        return Not(q)
    if isinstance(c, Count):
        w = c.where
        if w is not None:
            wn = normalize_pred(w, terms.get(w.term), split_between=False)
            if not isinstance(wn, Pred):
                raise NormalError(f"count.where {w.term}: 정규화 뒤 단일 술어가 아님(묶음 opaque로 둘 것)")
            w = wn
        op, v = c.op, c.value
        if neg:
            op = NEGATE[op]
        if op == ">":
            op, v = ">=", v + 1
        elif op == "<":
            op, v = "<=", v - 1
        return Count(op, v, c.rel, w)
    return Not(c) if neg else c


# ---------------------------------------------------------------- 3 값 표 펼치기

def expand_values(c: Cond, values: dict, terms: dict, notes: Notes, limits: Limits | None = None,
                  snapshot_max: dict | None = None) -> Cond:
    """`ref` 술어를 키 행마다 (키 같음 ∧ 값 비교)의 OR로 펼친다.

    값 표: {"keys": [용어...], "value": 용어, "rows": [[키..., 값]], "open_key": {"term", "from", "step"},
    "key_subjects": {용어: 주체}}. 열린 키는 `from`부터 상한(설정, 기본은 DB 스냅샷 최대값과 10 중 큰 값)까지
    마지막 행 값에 `step`씩 더해 펼친다. step이 수가 아니거나 상한 너머 구간은 표본 표시를 한다.
    """
    limits = limits or Limits()
    snapshot_max = snapshot_max or {}

    def exp(p: Pred) -> Cond:
        if p.ref is None:
            return p
        tbl = values.get(p.ref)
        if tbl is None:
            raise NormalError(f"값 표 {p.ref} 없음")
        keys = list(tbl.get("keys") or [])
        rows = [list(r) for r in tbl.get("rows") or [] if isinstance(r, list)]
        if any(len(r) != len(keys) + 1 for r in rows):
            raise NormalError(f"값 표 {p.ref}: 행의 열 수가 키 수 + 1이 아님")
        ok = tbl.get("open_key")
        if ok:
            rows = _open_rows(p.ref, keys, rows, ok, limits, snapshot_max, notes)
        subj = tbl.get("key_subjects") or {}
        alts = []
        for r in rows:
            parts = []
            for k, kv in zip(keys, r[:-1]):
                t = terms.get(k)
                parts.append(Pred(k, subj.get(k) or (t.default_subject if t else "self"), "=", kv))
            parts.append(Pred(p.term, p.subject, p.op, r[-1]))
            alts.append(And(tuple(parts)))
        if not alts:
            raise NormalError(f"값 표 {p.ref}: 행이 없음")
        return Or(tuple(alts))

    return _map_preds(c, exp)


def _open_rows(ref, keys, rows, ok, limits, snapshot_max, notes):
    kt = ok.get("term")
    if kt not in keys:
        raise NormalError(f"값 표 {ref}: 열린 키 {kt}가 keys에 없음")
    ki = keys.index(kt)
    start = ok.get("from")
    step = ok.get("step")
    cap = max(limits.open_key_cap, int(snapshot_max.get(kt, 0) or 0))
    if not isinstance(step, (int, float, Decimal)) or isinstance(step, bool) or not isinstance(start, int):
        notes.mark(f"값 표 {ref}: 열린 키 산식은 표본 비교")
        return rows
    others = sorted({tuple(r[:ki] + r[ki + 1:-1]) for r in rows})
    out = list(rows)
    for other in others:
        same = [r for r in rows if tuple(r[:ki] + r[ki + 1:-1]) == other]
        base = [r for r in same if r[ki] == start - 1] or [r for r in same if r[ki] == start]
        if not base:
            notes.mark(f"값 표 {ref}: 열린 키 기준 행 없음")
            continue
        b = base[0]
        have = {r[ki] for r in same}
        for n in range(start, cap + 1):
            if n in have:
                continue
            val = _num(b[-1]) + _num(step) * (n - b[ki])
            row = list(b)
            row[ki] = n
            row[-1] = int(val) if isinstance(val, Decimal) and val == val.to_integral_value() else val
            out.append(row)
    notes.mark(f"값 표 {ref}: 열린 키 {cap} 초과 구간은 표본 비교")
    return out


# ---------------------------------------------------------------- 4 파생 용어

def expand_derived(c: Cond, defs: dict, depth: int = 8) -> Cond:
    """참거짓 파생 용어(`T:수급자 = true` → 정의식)를 펼친다. defs: 용어 ID → 정의 조건식(주체 self 기준).

    정의식의 주체 self 술어는 펼치는 술어의 주체로 옮긴다. any·all 주체의 술어는 펼치지 않는다
    (한 가구원에 대한 여러 술어의 양화는 묶음 opaque여야 하므로, §10.0.6).
    """
    if depth < 0:
        raise NormalError("파생 용어 정의가 순환함")

    def exp(p: Pred) -> Cond:
        d = defs.get(p.term)
        if d is None or p.op not in ("=", "!=") or not isinstance(p.value, bool):
            return p
        if p.subject.startswith(("any", "all")):
            return p
        body = _resubject(d, p.subject)
        body = expand_derived(body, defs, depth - 1)
        positive = (p.op == "=") == p.value
        return body if positive else Not(body)

    return _map_preds(c, exp)


def _resubject(c: Cond, subject: str) -> Cond:
    def f(p: Pred) -> Cond:
        if p.subject == "self":
            return Pred(p.term, subject, p.op, p.value, p.ref, p.unit)
        return p
    return _map_preds(c, f)


# ---------------------------------------------------------------- 5 DNF

class TooLarge(Exception):
    pass


def _lit_key(x: Cond) -> str:
    return x.key()


def _contradicts(a: Cond, b: Cond) -> bool:
    return (isinstance(a, Not) and a.item == b) or (isinstance(b, Not) and b.item == a)


def dnf(c: Cond, max_clauses: int = 4096) -> list:
    """NNF 조건식을 절(리터럴 frozenset)의 목록으로 펼친다. 빈 목록 = 거짓, [frozenset()] = 참."""
    def go(x):
        if isinstance(x, Const):
            return [frozenset()] if x.value else []
        if isinstance(x, Or):
            out = []
            for it in x.items:
                out.extend(go(it))
                if len(out) > max_clauses:
                    raise TooLarge
            return out
        if isinstance(x, And):
            acc = [frozenset()]
            for it in x.items:
                sub = go(it)
                if len(acc) * len(sub) > max_clauses * 4:
                    raise TooLarge
                acc = [a | s for a, s in itertools.product(acc, sub)]
                acc = simplify(acc)
                if len(acc) > max_clauses:
                    raise TooLarge
            return acc
        return [frozenset((x,))]
    return simplify(go(c))


def simplify(clauses: list) -> list:
    """같은 절·모순 절(x ∧ ¬x)을 지우고 흡수(작은 절이 큰 절을 덮음)한다. 글자 수준이고 의미 수준 간소화는 상자가 한다."""
    uniq = []
    seen = set()
    for cl in clauses:
        lits = list(cl)
        if any(_contradicts(a, b) for a, b in itertools.combinations(lits, 2)):
            continue
        if any(isinstance(lt, Const) for lt in lits):
            if any(isinstance(lt, Const) and not lt.value for lt in lits):
                continue
            cl = frozenset(lt for lt in lits if not isinstance(lt, Const))
        if cl in seen:
            continue
        seen.add(cl)
        uniq.append(cl)
    uniq.sort(key=len)
    kept = []
    for cl in uniq:
        if any(k <= cl for k in kept):
            continue
        kept.append(cl)
    return kept


# ---------------------------------------------------------------- 7 정렬·해시

@dataclass
class Canon:
    clauses: list          # 정렬한 절 목록(각 절은 정렬한 리터럴 JSON 목록)
    hash: str
    proof: str             # exact | sampled
    has_opaque: bool
    site_atoms: bool       # 위치로 정한 원자가 있음(합치지 않음, §9.8)
    notes: Notes


def normalize(c: Cond, terms: dict, *, values: dict | None = None, defs: dict | None = None,
              units: dict | None = None, limits: Limits | None = None, snapshot_max: dict | None = None,
              notes: Notes | None = None) -> tuple:
    """정규형 1~5를 차례로 적용한다. (절 목록 또는 None, Notes)를 돌려준다. None은 절 수 상한 초과."""
    limits = limits or Limits()
    notes = notes or Notes()
    x = to_base_units(c, terms, units)
    if values:
        x = expand_values(x, values, terms, notes, limits, snapshot_max)
        x = to_base_units(x, terms, units)
    if defs:
        x = expand_derived(x, defs)
    x = nnf(x, terms)
    try:
        return dnf(x, limits.max_clauses), notes
    except TooLarge:
        notes.mark(f"DNF 절 수 상한 {limits.max_clauses} 초과")
        return None, notes


def canonical(c: Cond, terms: dict, **kw) -> Canon:
    clauses, notes = normalize(c, terms, **kw)
    lits = [] if clauses is None else [lt for cl in clauses for lt in cl]
    has_op = any(isinstance(lt, Atom) or (isinstance(lt, Not) and isinstance(lt.item, Atom)) for lt in lits)
    site = any((lt if isinstance(lt, Atom) else lt.item).by_site for lt in lits
               if isinstance(lt, Atom) or (isinstance(lt, Not) and isinstance(lt.item, Atom)))
    if clauses is None:
        body = {"raw": cond_to_json(c)}
    else:
        body = sorted(sorted(_lit_key(lt) for lt in cl) for cl in clauses)
    proof = "sampled" if notes.sampled else "exact"
    return Canon(body if clauses is not None else [], short_hash(body, "H-"), proof, has_op, site, notes)


def rule_canonical(r: Rule, terms: dict, **kw) -> Canon:
    """규칙 전체의 정규형: 조건(when ∧ population)·효과·전제·쪽·종류·역할을 함께 해시한다."""
    cond = r.when if r.population is None else And((r.population, r.when))
    kw.setdefault("values", r.values)
    cn = canonical(cond, terms, **kw)
    effects = sorted(canon_json(e.to_dict()) for e in r.then)
    premises = sorted(canon_json({k: v for k, v in p.items() if k != "confirmed_by"}) for p in r.premises)
    extra = {k: (r.data or {}).get(k) for k in ("exception_of", "overrides", "specificity", "independent",
                                                 "closed_group", "extends", "depends_on")}
    ctx = (r.data or {}).get("context") or {}
    extra["context"] = {k: ctx.get(k) for k in ("program", "program_level", "stage", "period")}
    body = {"side": r.side, "kind": r.kind, "role": r.role, "cond": cn.hash, "then": effects, "premises": premises,
            "extra": extra}
    return Canon(cn.clauses, short_hash(body, "R-"), cn.proof, cn.has_opaque, cn.site_atoms, cn.notes)


def effect_key(r: Rule) -> str:
    """같은 효과·역할 묶음의 열쇠(동치 후보를 찾는 범위)."""
    return canon_json({"side": r.side, "kind": r.kind, "role": r.role,
                       "then": sorted(canon_json(e.to_dict()) for e in r.then)})


# ---------------------------------------------------------------- 증명 동치 병합(§9.8)

@dataclass
class Merged:
    rule: Rule                 # 대표 규칙(가장 작은 ID)
    members: list              # 합친 규칙 ID 전부(대표 포함)
    uses: list                 # 사용처(근거 경로·위치) 합집합
    hash: str


@dataclass
class MergeResult:
    merged: list               # Merged 목록
    candidates: list           # 합치지 않은 "동치 후보" 군집(규칙 ID 목록)
    canon: dict                # 규칙 ID → Canon


def _uses(r: Rule) -> list:
    ev = r.evidence
    out = []
    for k in ("guide", "code"):
        for e in ev.get(k) or []:
            out.append(canon_json(e))
    return out or [canon_json({"rule": r.id})]


def merge_equivalent(rules: list, terms: dict, equiv: Callable | None = None, **kw) -> MergeResult:
    """논리적으로 같다고 증명되는 규칙만 합친다(§9.8).

    합치는 조건: 둘 다 `proof: exact`, 위치로 정한 원자가 없음, 그리고 정규형 해시가 같거나 `equiv(a, b)`가
    동치를 증명함(상자 대수, M1-b 이후). 나머지 같은 해시·같은 효과 묶음은 "동치 후보"로만 남긴다.
    """
    canon = {r.id: rule_canonical(r, terms, **kw) for r in rules}
    by_id = {r.id: r for r in rules}
    parent = {r.id: r.id for r in rules}

    def find(a):
        while parent[a] != a:
            parent[a] = parent[parent[a]]
            a = parent[a]
        return a

    def union(a, b):
        ra, rb = find(a), find(b)
        if ra != rb:
            if rb < ra:
                ra, rb = rb, ra
            parent[rb] = ra

    def mergeable(rid):
        cn = canon[rid]
        return cn.proof == "exact" and not cn.site_atoms

    by_hash: dict = {}
    for r in rules:
        by_hash.setdefault(canon[r.id].hash, []).append(r.id)
    for ids in by_hash.values():
        ok = [i for i in ids if mergeable(i)]
        for a, b in zip(ok, ok[1:]):
            union(a, b)
    if equiv is not None:
        groups: dict = {}
        for r in rules:
            if mergeable(r.id):
                groups.setdefault(effect_key(r), []).append(r.id)
        for ids in groups.values():
            for a, b in itertools.combinations(ids, 2):
                if find(a) != find(b) and equiv(by_id[a], by_id[b]):
                    union(a, b)
    comps: dict = {}
    for r in rules:
        comps.setdefault(find(r.id), []).append(r.id)
    merged = []
    for root, ids in sorted(comps.items()):
        ids = sorted(ids)
        uses = sorted({u for i in ids for u in _uses(by_id[i])})
        merged.append(Merged(by_id[ids[0]], ids, uses, canon[ids[0]].hash))
    candidates = []
    for h, ids in sorted(by_hash.items()):
        roots = {find(i) for i in ids}
        if len(roots) > 1:
            candidates.append(sorted(ids))
    return MergeResult(merged, candidates, canon)
