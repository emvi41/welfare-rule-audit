"""정렬 후보(설계도 §7.2 방법 1~3): 이름·동의어 일치, 표준단어 분해 일치, 물리명 정확 일치, 값 근거, 공통코드 근거.

공통코드 근거는 항목이 쓰는 값마다 그 뜻(공통코드 또는 항목에 적힌 뜻)이 용어 값의 뜻과 정확히 같은 코드 하나로
대응할 때만 선다. 그 대응이 항목 값 → 용어 값 대응표가 된다. 하나라도 대응하지 않으면 근거가 아니다.
"""
from __future__ import annotations

import json

from .base import Candidate, Item


def _meanings(item: Item, dictionary) -> dict:
    m = dictionary.meanings(item.column)
    m.update(item.values)
    return m


def value_map(item: Item, term: str, dictionary):
    """공통코드 뜻으로 항목 값 → 용어 값. 못 맞추면 (None, 못 맞춘 값)."""
    labels = dictionary.labels(term)
    if not labels:
        return None, []
    means = _meanings(item, dictionary)
    out, miss = {}, []
    for vj in sorted(item.used_values):
        v = json.loads(vj)
        m = means.get(str(v))
        code = dictionary.code_of_label(term, m) if m is not None else None
        if code is None:
            miss.append(v)
        else:
            out[str(v)] = code
    if miss or not out:
        return None, miss
    return out, []


def find(item: Item, dictionary, evidence: list) -> list:
    if not item.provisional:
        return []
    found: dict = {}

    def add(tid, kind, why):
        c = found.setdefault(tid, Candidate(tid, []))
        if (kind, why) not in c.evidence:
            c.evidence.append((kind, why))

    if item.column:
        for t in sorted(dictionary.physical(item.column)):
            add(t, "physical", item.column)
        for t in sorted(dictionary.worded(item.column)):
            add(t, "words", item.column)
    if item.text:
        names, syns = dictionary.named(item.text)
        for t in sorted(names):
            add(t, "name", item.text)
        for t in sorted(syns):
            add(t, "synonym", item.text)
    # 공통코드 근거(범주어 = 코드 뜻): 항목 값의 뜻을 값 뜻으로 가진 용어
    means = _meanings(item, dictionary)
    if means and item.used_values:
        wanted = {str(json.loads(v)) for v in item.used_values}
        hit_terms = set(found)
        for tid in sorted(dictionary.terms):
            labels = set(dictionary.labels(tid).values())
            if any(means.get(v) in labels for v in wanted):
                hit_terms.add(tid)
        for tid in sorted(hit_terms):
            vm, _ = value_map(item, tid, dictionary)
            if vm is not None:
                add(tid, "common_code", ", ".join(f"{k}={means.get(k)}" for k in sorted(vm)))
                found[tid].values = vm
    for ev in evidence:
        if ev.get("item") == item.id and ev.get("term"):
            add(ev["term"], ev.get("kind", "value"), ev.get("detail", ""))
    return [found[t] for t in sorted(found)]
