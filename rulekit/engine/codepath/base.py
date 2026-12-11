"""코드 쪽 규칙화의 공통 자료형(값·경로·홉)과 조건 걷기·캐시 도우미(설계도 §9.5~§9.6)."""
from __future__ import annotations

import re
from dataclasses import dataclass, field

from ..ir import FALSE, TRUE, And, Atom, IRError, Not, Or, Pred


FORMAT = "code-1"
DECIDE_DOMAINS = ("code", "bool")
FREE_VIAS = ("handler", "action", "mapping", "override", "batch_job", "mapper_interface")
GUARDED_VIAS = ("call", "callback", "submission_ref", "dao_call")
ENTRY_KINDS = ("event", "batch_job")


class CodeError(IRError):
    pass


class _NoVal(Exception):
    """값 흐름을 끝까지 풀지 못함(사유)."""


class _ReadVal(_NoVal):
    """값이 DB에서 읽은 한 값(SELECT 값 흐름, §9.6): opaque 원자로 둔다."""

    def __init__(self, atom):
        super().__init__(f"DB 읽기 값 {atom.text}")
        self.atom = atom


def _local(tag) -> str:
    return tag.split("}")[-1].lower() if isinstance(tag, str) else ""


@dataclass
class Val:
    kind: str                     # lit | expr | choice | read | unknown
    value: object = None          # lit 값 / 산식 JSON / read: DB 한 값 원자
    items: tuple = ()             # 선택 항목 값
    origin: str | None = None     # 선택 원자 출처(컨트롤)
    labels: dict = field(default_factory=dict)
    reason: str = ""


def _lit(v) -> Val:
    return Val("lit", v)


@dataclass
class Hop:
    src: str
    via: str
    line: int | None
    dst: str


@dataclass
class Trail:
    entry: str
    hops: list
    conds: list
    stmt: str
    approx: list = field(default_factory=list)      # 지배 조건을 못 구한 호출 지점(사유)
    meta: dict = field(default_factory=dict)        # 지배 조건의 ∃ 읽기 키·방식(효과 기록 read_meta로 넘김, §9.7)


class _Lru(dict):
    """크기 상한이 있는 캐시. 읽거나 넣을 때 맨 뒤로 옮기고, 넘치면 가장 오래 안 쓴 것을 버린다.
    값은 다시 만들 수 있는 것(소스 글자·파싱 결과)만 넣으므로 버려도 출력은 같다."""

    def __init__(self, cap):
        super().__init__()
        self.cap = max(1, int(cap))

    def __getitem__(self, k):
        v = super().pop(k)
        super().__setitem__(k, v)
        return v

    def __setitem__(self, k, v):
        if k in self:
            super().pop(k)
        super().__setitem__(k, v)
        while len(self) > self.cap:
            super().pop(next(iter(self)))


def _lower(xs):
    return {x.lower() for x in xs}


def _fill(tpl, vals):
    if isinstance(tpl, str) and re.fullmatch(r"\$\d+", tpl):
        i = int(tpl[1:])
        if i >= len(vals):
            raise _NoVal("수 함수 인자 수")
        return vals[i]
    if isinstance(tpl, dict):
        return {k: _fill(v, vals) for k, v in tpl.items()}
    if isinstance(tpl, list):
        return [_fill(v, vals) for v in tpl]
    return tpl


def _walk_preds(c):
    if isinstance(c, Pred):
        yield c
    for x in getattr(c, "items", ()) or ():
        yield from _walk_preds(x)
    if hasattr(c, "item"):
        yield from _walk_preds(c.item)


def _walk_atoms(c):
    if isinstance(c, Atom):
        yield c
    for x in getattr(c, "items", ()) or ():
        yield from _walk_atoms(x)
    if hasattr(c, "item"):
        yield from _walk_atoms(c.item)


def _eval_code(c, term, code) -> bool:
    if c == TRUE:
        return True
    if c == FALSE:
        return False
    if isinstance(c, Pred):
        if c.term != term:
            raise CodeError("전제 평가")
        if c.op == "=":
            return code == c.value
        if c.op == "!=":
            return code != c.value
        if c.op == "in":
            return code in c.value
        if c.op == "not_in":
            return code not in c.value
        if c.op == "not_null":
            return True
        if c.op == "is_null":
            return False
        raise CodeError(f"전제 연산 {c.op}")
    if isinstance(c, Not):
        return not _eval_code(c.item, term, code)
    if isinstance(c, And):
        return all(_eval_code(x, term, code) for x in c.items)
    if isinstance(c, Or):
        return any(_eval_code(x, term, code) for x in c.items)
    raise CodeError("전제 식")


_FLIP = {"=": "=", "!=": "!=", "<": ">", "<=": ">=", ">": "<", ">=": "<="}
