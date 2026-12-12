"""변이 연산자(설계도 §13.5 변이 시험: 연산자·상수·조건 변경).

코드 쪽 규칙의 조건식(IR-1 JSON)을 한 곳만 바꾼 변이를 차례로 낸다. 같은 입력이면 같은 순서다(시드 없음).

- ROR: 비교 연산자를 다른 비교 연산자로(`>=`→`>`·`<=`·`<`·`=`·`!=`, 코드 값은 `=`↔`!=`만), `is_null`↔`not_null`, `in`↔`not_in`
- CON: 숫자 상수 ±1(구간은 한쪽 끝씩), 코드 값은 그 용어의 다른 코드로
- NEG: 술어·묶음 하나를 `not`으로 감쌈, 이미 `not`이면 벗김
- LCR: `and`↔`or`
- DEL: `and`·`or`의 항 하나를 뺌(항이 둘 이상일 때)
- TRUE: 조건식 전체를 참으로(조건 검사를 지운 구현)

변이는 "다르게 구현된 코드"의 대역이다. 변이가 원래와 의미가 같은지(동등 변이)는 변이 연산자가 정하지 않는다:
시험이 기준 구현(`rulekit.engine.reference`) 또는 사례의 의미로 따로 정한다.
"""
from __future__ import annotations

import copy

CMP = ("=", "!=", "<", "<=", ">", ">=")
FLIP = {"is_null": "not_null", "not_null": "is_null", "in": "not_in", "not_in": "in"}


def _paths(c, path=()):
    """조건식 안의 모든 자리(경로)와 그 노드."""
    yield path, c
    if isinstance(c, dict):
        for k in ("and", "or"):
            if k in c:
                for i, x in enumerate(c[k]):
                    yield from _paths(x, path + (k, i))
        if "not" in c:
            yield from _paths(c["not"], path + ("not",))


def _put(root, path, node):
    if not path:
        return node
    root = copy.deepcopy(root)
    cur = root
    for p in path[:-1]:
        cur = cur[p]
    cur[path[-1]] = node
    return root


def _is_pred(n) -> bool:
    return isinstance(n, dict) and "op" in n and ("term" in n or str(n.get("subject", "")).startswith("count"))


def _num(v) -> bool:
    return isinstance(v, (int, float)) and not isinstance(v, bool)


def _pred_mutants(n: dict, codes: dict):
    op, v = n.get("op"), n.get("value")
    if op in CMP:
        for o in (CMP if _num(v) else ("=", "!=")):   # 코드 값에는 크기 비교가 없다
            if o != op:
                yield "ROR", dict(n, op=o)
    if op in FLIP:
        yield "ROR", dict(n, op=FLIP[op])
    if _num(v):
        yield "CON", dict(n, value=v + 1)
        yield "CON", dict(n, value=v - 1)
    elif op == "between" and isinstance(v, list) and len(v) == 2 and all(_num(x) for x in v):
        for i in (0, 1):
            for d in (1, -1):
                w = list(v)
                w[i] += d
                if w[0] <= w[1]:
                    yield "CON", dict(n, value=w)
    elif isinstance(v, str):
        for other in codes.get(n.get("term"), ()):
            if other != v:
                yield "CON", dict(n, value=other)


def mutants(cond, codes: dict | None = None) -> list:
    """조건식 `cond`의 한 곳 변이 목록 [(연산자, 변이 조건식, 자리)]. 같은 결과의 변이는 한 번만."""
    codes = codes or {}
    out, seen = [], set()

    def add(kind, new, path):
        key = repr(new)
        if key not in seen and new != cond:
            seen.add(key)
            out.append((kind, new, path))

    if cond is not True and cond is not None:
        add("TRUE", True, ())
    for path, n in _paths(cond):
        if not isinstance(n, dict):
            continue
        if _is_pred(n):
            for kind, m in _pred_mutants(n, codes):
                add(kind, _put(cond, path, m), path)
        if "not" in n:
            add("NEG", _put(cond, path, copy.deepcopy(n["not"])), path)
        else:
            add("NEG", _put(cond, path, {"not": copy.deepcopy(n)}), path)
        for k, o in (("and", "or"), ("or", "and")):
            if k in n:
                add("LCR", _put(cond, path, {o: copy.deepcopy(n[k])}), path)
                if len(n[k]) > 1:
                    for i in range(len(n[k])):
                        rest = [copy.deepcopy(x) for j, x in enumerate(n[k]) if j != i]
                        add("DEL", _put(cond, path, rest[0] if len(rest) == 1 else {k: rest}), path)
    return out
