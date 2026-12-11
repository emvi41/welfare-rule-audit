"""결정적 검증(설계도 §8.2 1-8 검증 규칙)과 두 회차 비교.

연결(EXCEPTION·overrides·extends)에 관한 규칙은 1-9b 뒤 `link.validate`가 본다. 여기서는 조각 하나의 답만 본다.
"""
from __future__ import annotations

import copy
import json
from collections import Counter

from .. import decision as dc
from .. import normal
from .. import verdict as vd
from ..ir import IRError, Pred, Rule, TermDef, cond_from_json, walk
from .base import norm
from .markers import MarkerSet

_TOOL_KEYS = ("id", "side", "evidence", "exception_of", "overrides", "extends")
_NEED = ("kind", "role", "then", "context")


class Terms:
    """용어 사전(글로서리)과 조각 임시 용어. 지침 쪽은 표준 용어 ID 또는 조각 글 구간의 임시 용어만 쓴다."""

    def __init__(self, glossary: list):
        self.entries = {}
        for e in glossary:
            if not isinstance(e, dict) or not e.get("id"):
                raise IRError("용어 사전 항목에 id가 필요함")
            self.entries[e["id"]] = e
        self.defs = {k: TermDef.from_dict(_ir_term(e)) for k, e in self.entries.items()}

    def known(self, tid: str, temp: dict) -> bool:
        return tid in self.entries or tid in temp

    def default_subject(self, tid: str, temp: dict) -> str:
        e = self.entries.get(tid) or temp.get(tid) or {}
        return e.get("default_subject", "self")

    def meaning(self, tid: str, v) -> str | None:
        e = self.entries.get(tid) or {}
        return (e.get("meanings") or {}).get(str(v))

    def ir_terms(self, temp_terms=()) -> list:
        out = [_ir_term(e) for e in self.entries.values()]
        out += [_ir_term(t) for t in temp_terms]
        return out


_IR_KEEP = ("id", "domain", "codes", "null", "default_subject", "category", "count", "unit", "eps")


def _ir_term(e: dict) -> dict:
    return {k: v for k, v in e.items() if k in _IR_KEEP}


def _num(v):
    if isinstance(v, bool) or v is None:
        return None
    if isinstance(v, (int, float)):
        return v
    return None


def _effect_numbers(rule: dict):
    for e in rule.get("then") or ():
        for k in ("value", "to"):
            n = _num(e.get(k))
            if n is not None:
                yield n


def stand(rule: dict, rid: str) -> dict:
    """답 규칙에 도구 칸(id·side)을 붙인 사본. EXCEPTION은 연결 전이므로 형식 검사용 자리표를 단다."""
    d = copy.deepcopy(rule)
    d["id"], d["side"] = rid, "guide"
    if d.get("role") == "EXCEPTION" and not d.get("exception_of"):
        d["exception_of"] = ["?"]
    return d


def validate(text: str, markers: list, rules: list, temp_terms: list, closed: list, terms: Terms,
             ms: MarkerSet, confirmed_numbers: bool = False, unsure: list = ()) -> list:
    """조각 하나의 답(규칙 목록)을 검증한다. 어긴 사유 목록(비면 통과)."""
    bad = []
    text = norm(text)
    if not rules:
        return ["규칙이 없음"]
    temp = {}
    for t in temp_terms or ():
        tid, span = t.get("id", ""), norm(t.get("span", ""))
        if not tid.startswith("tmp:") or not span or span not in text:
            bad.append(f"임시 용어 {tid or '?'}: 조각 글 구간이 아님")
            continue
        try:
            TermDef.from_dict(_ir_term(t))
        except IRError as e:
            bad.append(f"임시 용어 {tid}: {e}")
            continue
        temp[tid] = t
    quantities = [m for m in markers if m["type"] == "quantity"]
    comparisons = [m for m in markers if m["type"] == "comparison"]
    used_q, used_ops = set(), set()
    closed_txt = {norm(c.get("marker", "")) for c in closed or () if c.get("reason")}
    for k, r in enumerate(rules, 1):
        tag = f"규칙 {k}"
        if not isinstance(r, dict):
            bad.append(f"{tag}: 객체가 아님")
            continue
        for key in _TOOL_KEYS:
            if key in r:
                bad.append(f"{tag}: {key}는 도구가 다는 칸")
        miss = [key for key in _NEED if key not in r]
        if miss:
            bad.append(f"{tag}: {'·'.join(miss)} 없음")
            continue
        tgt = r.get("target")
        if not isinstance(tgt, dict) or not tgt.get("value"):
            bad.append(f"{tag}: target 없음")
        elif tgt["value"] != "SYSTEM" and not tgt.get("reason"):
            bad.append(f"{tag}: target {tgt['value']}에 사유 없음")
        try:
            Rule.from_dict(stand(r, f"r{k}"))
        except IRError as e:
            bad.append(f"{tag}: 형식 {e}")
            continue
        for part in ("when", "population"):
            if r.get(part) is None:
                continue
            bad += _check_preds(tag, r[part], cond_from_json(r[part], part), text, quantities, temp, terms, ms,
                                used_q, used_ops)
        for e in r.get("then") or ():
            if not terms.known(e.get("term", ""), temp):
                bad.append(f"{tag}: 효과 용어 {e.get('term')}가 사전에 없음")
        for v in _effect_numbers(r):
            hit = [m for m in quantities if m["value"] == v]
            if not hit:
                bad.append(f"{tag}: 효과 값 {v}가 조각 원자에 없음")
            used_q.update(m["id"] for m in hit)
    bad += role_check(text, markers, rules, ms)
    for m in quantities:
        if m["id"] not in used_q and norm(m["text"]) not in closed_txt:
            bad.append(f"원자 회계: 수량 {m['text']}가 규칙에 쓰이지 않음")
    for m in comparisons:
        if m["op"] not in used_ops and norm(m["text"]) not in closed_txt:
            bad.append(f"원자 회계: 비교어 {m['text']}가 규칙에 쓰이지 않음")
    if unsure and not confirmed_numbers:
        bad.append("숫자 신뢰도 낮음: " + ", ".join(u["raw"] for u in unsure))
    return bad


def _raw_preds(j):
    if isinstance(j, dict):
        if "term" in j:
            yield j
        for v in j.values():
            yield from _raw_preds(v)
    elif isinstance(j, list):
        for v in j:
            yield from _raw_preds(v)


def _check_preds(tag, raw, cond, text, quantities, temp, terms, ms, used_q, used_ops) -> list:
    bad = []
    for j in _raw_preds(raw):
        if "subject" not in j:
            bad.append(f"{tag}: 술어 {j.get('term')}에 subject 없음")
    for p in walk(cond):
        if not isinstance(p, Pred):
            continue
        if not terms.known(p.term, temp):
            bad.append(f"{tag}: 용어 {p.term}가 사전·임시 용어에 없음")
            continue
        base = terms.default_subject(p.term, temp)
        if p.subject != base:
            words = ms.subject_words.get(p.subject) or ms.subject_words.get(p.subject.split(":")[-1]) or []
            if not any(w in text for w in words):
                bad.append(f"{tag}: {p.term}의 주체 {p.subject}가 주체 표지와 맞지 않음(기본 {base})")
        vals = p.value if isinstance(p.value, (list, tuple)) else (p.value,)
        for v in vals:
            n = _num(v) if not hasattr(v, "as_tuple") else float(v)
            if n is not None:
                hit = [m for m in quantities if m["value"] == n]
                if not hit:
                    bad.append(f"{tag}: 수치 {v}가 조각 원자에 없음")
                    continue
                used_q.update(m["id"] for m in hit)
                if p.op in ("<", "<=", ">", ">="):
                    ops = {m.get("op") for m in hit if m.get("op")}
                    if ops and p.op not in ops:
                        bad.append(f"{tag}: 연산자 {p.op}가 비교어({', '.join(sorted(ops))})와 다름")
                    used_ops.add(p.op)
            elif v is not None and not isinstance(v, bool):
                meaning = terms.meaning(p.term, v)
                if p.term in temp:
                    continue
                if meaning is None or norm(meaning) not in text:
                    bad.append(f"{tag}: 코드 값 {p.term}={v}의 뜻이 조각에 없음")
        if p.op in ("<", "<=", ">", ">="):
            used_ops.add(p.op)
    return bad


def role_check(text: str, markers: list, rules: list, ms: MarkerSet) -> list:
    """역할이 표지와 모순되지 않는다(§8.2): 표지가 있으면 맞는 역할(또는 효과) 규칙이 있어야 한다."""
    roles = {r.get("role") for r in rules if isinstance(r, dict)}
    effects = {e.get("type") for r in rules if isinstance(r, dict) for e in r.get("then") or ()}
    bad = []
    for c in ms.role_checks:
        if c.get("rx") is not None:
            hit = c["rx"].search(text) is not None
        else:
            hit = bool(ms.has(markers, c["marker"]))
        if not hit:
            continue
        if roles & set(c.get("roles") or ()) or effects & set(c.get("effects") or ()):
            continue
        want = "·".join(list(c.get("roles") or ()) + [f"효과 {x}" for x in c.get("effects") or ()])
        bad.append(f"역할: {c.get('why', '표지')}가 있는데 {want} 규칙이 없음")
    return bad


# ---------------------------------------------------------------- 두 회차 비교(1-8)

def _for_compare(rule: dict, k: int) -> dict:
    d = stand(rule, f"x{k}")
    if d.get("closed_group"):
        d["closed_group"] = "후보"
    d.pop("exception_of", None)
    if d.get("role") == "EXCEPTION":
        d["role"] = "EXCLUDE"         # 비교용: 부모 연결 전이므로 예외 영역만 맞춘다(예외 역할 수는 따로 본다)
    return d


def compare_rounds(r1: list, r2: list, terms: Terms, temp1=(), temp2=()) -> list:
    """두 회차 결과가 같은가. 다른 점 목록(비면 같음).

    역할·target·population·independent·closed_group 후보·술어 subject가 같고, 조각 지역 결정 함수가 의미상 같아야
    한다. 규칙 정규형 해시 다중집합이 같으면 같다. 다르면 결정 함수(§10.0)를 두 쪽에서 만들어 영역이 같은지 본다.
    """
    diffs = []
    if sorted(json.dumps(r.get("target"), sort_keys=True) for r in r1) != \
            sorted(json.dumps(r.get("target"), sort_keys=True) for r in r2):
        diffs.append("target 다름")
    for name, f in (("역할", lambda r: r.get("role")), ("independent", lambda r: bool(r.get("independent"))),
                    ("closed_group 후보", lambda r: r.get("closed_group") not in (None, False)),
                    ("population", lambda r: json.dumps(r.get("population"), sort_keys=True)),
                    ("subject", lambda r: json.dumps(sorted({(p.get("term"), p.get("subject"))
                                                             for p in _raw_preds([r.get("when"), r.get("population")])}))),
                    ):
        if Counter(map(f, r1)) != Counter(map(f, r2)):
            diffs.append(f"{name} 다름")
    if diffs:
        return diffs
    tdefs = dict(terms.defs)
    for t in list(temp1) + list(temp2):
        tdefs[t["id"]] = TermDef.from_dict(_ir_term(t))
    a = [Rule.from_dict(_for_compare(r, k)) for k, r in enumerate(r1, 1)]
    b = [Rule.from_dict(_for_compare(r, k)) for k, r in enumerate(r2, 1)]
    ha = Counter(normal.rule_canonical(r, tdefs).hash for r in a)
    hb = Counter(normal.rule_canonical(r, tdefs).hash for r in b)
    if ha == hb:
        return diffs
    if any(r.get("role") == "EXCEPTION" for r in r1 + r2):
        return diffs + ["예외 규칙 조건 다름"]
    same = same_function(a, b, tdefs)
    if same is not True:
        diffs.append("지역 결정 함수 다름" if same is False else "지역 결정 함수 비교 불가")
    return diffs


def _key_sets(rules):
    g = dc.group_rules(rules)
    return g, set(g.bool_fns), set(g.value_fns)


def same_function(a: list, b: list, tdefs: dict):
    """조각 지역 결정 함수가 같은가(True·False·None=모름)."""
    ga, ba, va = _key_sets(a)
    gb, bb, vb = _key_sets(b)
    if ba != bb or va != vb or sorted(t for _, t in ga.not_compared) != sorted(t for _, t in gb.not_compared):
        return False
    judge = vd.Judge(tdefs)
    for k in ba:
        fa = dc.build_guide_bool(ga.bool_fns[k], ga.exceptions, judge)
        fb = dc.build_guide_bool(gb.bool_fns[k], gb.exceptions, judge)
        if (fa.no_lower, fa.open_upper) != (fb.no_lower, fb.open_upper):
            return False
        for x, y in ((fa.L, fb.L), (fa.U, fb.U)):
            for p, q in ((x, y), (y, x)):
                chk = judge.subset(((p, "hi"),), ((q, "lo"),))
                if chk.ok is None:
                    return None
                if not chk.ok:
                    return False
    ka, kb = _keyer(a, tdefs), _keyer(b, tdefs)
    for k in va:
        if Counter(map(ka, ga.value_fns[k])) != Counter(map(kb, gb.value_fns[k])):
            return False
    return True


def _keyer(rules: list, tdefs: dict):
    """값 규칙 비교 열쇠: 규칙 정규형에서 연결 대상 ID를 대상 규칙의 정규형으로 바꾼 것(ID 이름에 매이지 않음)."""
    by_id = {r.id: r for r in rules}
    memo: dict = {}

    def key(r, depth=0):
        if r.id in memo:
            return memo[r.id]
        d = dict(r.data) if isinstance(r.data, dict) else r.to_dict()
        links = {}
        for k in ("exception_of", "overrides"):
            ids = d.pop(k, None) or []
            links[k] = sorted(key(by_id[x], depth + 1) if x in by_id and depth < 8 else f"?{x}" for x in ids)
        d.pop("evidence", None)
        if d.get("role") == "EXCEPTION":
            d["exception_of"] = ["?"]
        d["id"] = "k"
        memo[r.id] = json.dumps([normal.rule_canonical(Rule.from_dict(d), tdefs).hash, links], sort_keys=True)
        return memo[r.id]
    return key


__all__ = ["Terms", "validate", "role_check", "compare_rounds", "same_function", "stand"]
