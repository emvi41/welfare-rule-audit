"""산식 비교(설계도 §10.2 3-6): AST 정규화가 같으면 증명 동치, 아니면 표본점에서 계산해 본다.

산식은 IR `then[].expr`의 모양이다: `{"op": 연산, "args": [인자...]}`. 인자는 수, 용어 ID 글자, 또는 산식이다.
연산: `+`·`*`·`max`·`min`(교환·결합), `-`(인자 2개: a − b, 1개: −a), `/`, `abs`, `round`·`floor`·`ceil`·`trunc`
(둘째 인자 = 자릿수, 0이면 정수, −1이면 10원 단위, 없으면 0. round는 사사오입).
값 표 참조(`V-…`)처럼 계산할 수 없는 인자가 있으면 산식은 계산 불가(None)다.
"""
from __future__ import annotations

from decimal import ROUND_CEILING, ROUND_DOWN, ROUND_FLOOR, ROUND_HALF_UP, Decimal, InvalidOperation

from .ir import canon_json

COMMUTATIVE = ("+", "*", "max", "min")
ROUNDING = {"round": ROUND_HALF_UP, "floor": ROUND_FLOOR, "ceil": ROUND_CEILING, "trunc": ROUND_DOWN}
OPS = COMMUTATIVE + ("-", "/", "abs") + tuple(ROUNDING)


class FormulaError(ValueError):
    pass


def is_formula(v) -> bool:
    return isinstance(v, dict) and "op" in v


def _num(x):
    if isinstance(x, bool):
        return None
    if isinstance(x, (int, float, Decimal)):
        return Decimal(str(x))
    return None


def _check(e):
    if is_formula(e):
        if e["op"] not in OPS:
            raise FormulaError(f"산식 연산 {e['op']!r}")
        for a in e.get("args") or []:
            _check(a)


def normalize(e):
    """정규화한 산식(수는 Decimal 글자, 교환 연산은 인자 정렬, 상수 접기, 뺄셈은 덧셈과 −1 곱)."""
    _check(e)
    return _norm(e)


def _norm(e):
    n = _num(e)
    if n is not None:
        return {"num": str(n.normalize())}
    if isinstance(e, str):
        return {"term": e}
    if not is_formula(e):
        raise FormulaError(f"산식 인자 {e!r}")
    op, args = e["op"], [_norm(a) for a in e.get("args") or []]
    if op == "-":
        if len(args) == 1:
            return _norm_mul([{"num": "-1"}, args[0]])
        if len(args) != 2:
            raise FormulaError("뺄셈 인자는 1~2개")
        return _norm_add([args[0], _norm_mul([{"num": "-1"}, args[1]])])
    if op == "+":
        return _norm_add(args)
    if op == "*":
        return _norm_mul(args)
    if op in ("max", "min"):
        flat = []
        for a in args:
            flat.extend(a["args"] if a.get("op") == op else [a])
        flat = sorted({canon_json(a): a for a in flat}.values(), key=canon_json)
        return flat[0] if len(flat) == 1 else {"op": op, "args": flat}
    if op in ROUNDING and len(args) == 1:
        args = args + [{"num": "0"}]
    return {"op": op, "args": args}


def _norm_add(args):
    flat, const = [], Decimal(0)
    for a in args:
        for x in (a["args"] if a.get("op") == "+" else [a]):
            if "num" in x:
                const += Decimal(x["num"])
            else:
                flat.append(x)
    if const != 0 or not flat:
        flat.append({"num": str(const.normalize())})
    flat.sort(key=canon_json)
    return flat[0] if len(flat) == 1 else {"op": "+", "args": flat}


def _norm_mul(args):
    flat, const = [], Decimal(1)
    for a in args:
        for x in (a["args"] if a.get("op") == "*" else [a]):
            if "num" in x:
                const *= Decimal(x["num"])
            else:
                flat.append(x)
    if const == 0:
        return {"num": "0"}
    if const != 1 or not flat:
        flat.append({"num": str(const.normalize())})
    flat.sort(key=canon_json)
    return flat[0] if len(flat) == 1 else {"op": "*", "args": flat}


def terms_of(e) -> set:
    if isinstance(e, str):
        return {e}
    if is_formula(e):
        out = set()
        for a in e.get("args") or []:
            out |= terms_of(a)
        return out
    return set()


def evaluate(e, env: dict):
    """산식 값(Decimal). env: 용어 ID → 값. 계산할 수 없으면(값 없음·0으로 나눔·모르는 인자) None."""
    n = _num(e)
    if n is not None:
        return n
    if isinstance(e, str):
        v = env.get(e)
        return _num(v)
    if not is_formula(e):
        return None
    op, raw = e["op"], e.get("args") or []
    args = [evaluate(a, env) for a in raw]
    if any(a is None for a in args):
        return None
    try:
        if op == "+":
            return sum(args, Decimal(0))
        if op == "*":
            out = Decimal(1)
            for a in args:
                out *= a
            return out
        if op == "-":
            return -args[0] if len(args) == 1 else args[0] - args[1]
        if op == "/":
            return None if args[1] == 0 else args[0] / args[1]
        if op == "max":
            return max(args)
        if op == "min":
            return min(args)
        if op == "abs":
            return abs(args[0])
        if op in ROUNDING:
            digits = int(args[1]) if len(args) > 1 else 0
            q = Decimal(1).scaleb(-digits)
            return (args[0] / q).quantize(Decimal(1), rounding=ROUNDING[op]) * q
    except (InvalidOperation, ArithmeticError):
        return None
    raise FormulaError(f"산식 연산 {op!r}")


def same_exact(a, b) -> bool:
    """정규화한 AST가 같은가(증명 동치)."""
    try:
        return canon_json(normalize(a)) == canon_json(normalize(b))
    except FormulaError:
        return False


def sample_values(consts=()) -> list:
    """표본 값: 산식 안팎의 상수와 그 이웃, 일반 점(0·작은 수·홀수·큰 수·반올림 경계를 넘나드는 값)."""
    base = [0, 1, 2, 3, 5, 7, 9, 10, 15, 99, 100, 101, 999, 1000, 12345, 99995, 820556, 1000000, 1234567]
    out = set(Decimal(x) for x in base)
    for c in consts:
        n = _num(c)
        if n is not None:
            out |= {n - 1, n, n + 1, n * 2, (n / 2).quantize(Decimal(1))}
    return sorted(out)


def consts_of(e) -> list:
    n = _num(e)
    if n is not None:
        return [n]
    if is_formula(e):
        out = []
        for a in e.get("args") or []:
            out += consts_of(a)
        return out
    return []


__all__ = ["normalize", "evaluate", "same_exact", "terms_of", "sample_values", "consts_of", "is_formula",
           "FormulaError"]
