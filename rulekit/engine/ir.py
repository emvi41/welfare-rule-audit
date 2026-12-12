"""공통 규칙 표현 IR-1(설계도 4.8판 §6, §9.7).

- 조건식: 술어(`Pred`), 존재(`Exists`), 인원(`Count`), 미분류 원자(`Atom`), 논리(`And`·`Or`·`Not`), 상수(`TRUE`·`FALSE`).
- 규칙(`Rule`), 효과(`Effect`), 용어 형식(`TermDef`), 상태 쓰기·이탈 경로(`StatePath`), 출처와 행 결속(`Origin`·`RowBinding`).
- JSON 왕복: `cond_from_json`·`cond_to_json`, `Rule.from_dict`·`Rule.to_dict`, `StatePath.from_dict`·`StatePath.to_dict`.

값 없음(⊥)은 파이썬에서 `BOTTOM`, JSON 값 목록 안에서 `null`이다.
이 모듈은 형식과 검사만 맡는다. 정규형은 `normal`, 상자 대수는 `box`, 의미 계산은 뒤 단계 모듈이다.
"""
from __future__ import annotations

import hashlib
import json
import re
import zlib
from dataclasses import dataclass, field
from decimal import Decimal
from typing import Any, Iterable

IR_VERSION = 1

KINDS = ("ELIGIBILITY", "EXCLUSION", "CALCULATION", "PARAMETER", "LIMIT", "DEADLINE", "STATE_TRANSITION",
         "PROCEDURE", "DOCUMENT", "NOTIFICATION", "VALIDATION", "DEFINITION", "REFERENCE", "INFO")
ROLES = ("GRANT", "REQUIRE", "EXCLUDE", "SET", "EXCEPTION")
SIDES = ("guide", "code")
TARGETS = ("SYSTEM", "PARTIAL", "MANUAL", "EXTERNAL", "INFO")
STAGES = ("APPLY", "INVESTIGATE", "DECIDE", "PAY", "CHANGE", "SUSPEND", "RECOVER", "MANAGE")
STATUSES = ("draft", "validated", "confirmed")
EFFECT_TYPES = ("decide", "assign", "compute", "transition", "require", "notify", "reject")
ATOM_KINDS = ("unknown", "choice", "context", "row", "timing")
# 원자가 왜 opaque인지 판정 하위 유형으로 알려야 하는 사유(§9.6·§10.4). ID에는 넣지 않는다(출처가 이미 가른다).
ATOM_REASONS = ("구성원 정의 다름", "행 미결정", "용어 미정", "공통코드 뜻 없음")
OPS = ("=", "!=", "<", "<=", ">", ">=", "in", "not_in", "between", "is_null", "not_null", "like")
CMP_OPS = ("=", "!=", "<", "<=", ">", ">=")
DOMAINS = ("int", "decimal", "money", "date", "code", "bool", "str")
CATEGORIES = ("business", "procedure", "technical", "permission")
PATH_ACTIONS = ("write", "delete", "end_current")
PATH_VIA = ("const", "expr", "default", "trigger", "choice")
CURRENT_MODES = ("new_latest", "same_current", "all_by_key", "filter", "unknown", "none")
ROW_SUBJECTS = ("self", "member", "household")

_REL = r"rel:[^\s:|]+"
SUBJECT_RE = re.compile(rf"^(self|household|any|all|(any|all):{_REL})$")
EXISTS_RE = re.compile(rf"^exists:({_REL})$")
COUNT_RE = re.compile(rf"^count(:{_REL})?$")


class IRError(ValueError):
    """IR 형식 오류. 메시지에 경로(예: `when.and[1].op`)를 넣는다."""


class _Bottom:
    """값 없음(⊥). 하나뿐이다."""
    _inst = None

    def __new__(cls):
        if cls._inst is None:
            cls._inst = super().__new__(cls)
        return cls._inst

    def __repr__(self):
        return "⊥"

    def __reduce__(self):
        return (_Bottom, ())


BOTTOM = _Bottom()


def _v_in(v):
    return BOTTOM if v is None else v


def _v_out(v):
    return None if v is BOTTOM else v


def _vals_in(vs) -> tuple:
    return tuple(_v_in(v) for v in vs)


def _vals_out(vs) -> list:
    return [_v_out(v) for v in vs]


def canon_json(obj) -> str:
    """해시·정렬용 표준 JSON(키 정렬, 공백 없음, 한글 그대로). OS와 무관하게 같다."""
    return json.dumps(obj, ensure_ascii=False, sort_keys=True, separators=(",", ":"), default=_json_default)


def _json_default(o):
    if o is BOTTOM:
        return None
    if isinstance(o, Decimal):
        n = o.normalize()
        return {"$dec": format(n, "f")}
    if isinstance(o, (set, frozenset, tuple)):
        return list(o)
    raise TypeError(f"JSON으로 바꿀 수 없음: {type(o).__name__}")


def short_hash(obj, prefix: str, n: int = 16) -> str:
    return prefix + hashlib.sha256(canon_json(obj).encode("utf-8")).hexdigest()[:n]


_QUOTED = re.compile(r"('(?:[^']|'')*'|\"(?:[^\"\\]|\\.)*\")")


def normalize_text(text: str) -> str:
    """식 글자의 정규화: 따옴표 밖의 연속 공백을 하나로, 앞뒤 공백 제거. 따옴표 안은 그대로 둔다."""
    parts = _QUOTED.split(text or "")
    out = []
    for i, p in enumerate(parts):
        out.append(p if i % 2 else re.sub(r"\s+", " ", p))
    s = "".join(out).strip()
    # 괄호·쉼표·연산자 둘레 공백은 의미가 없으므로 없앤다(따옴표 밖만).
    parts = _QUOTED.split(s)
    s = "".join(p if i % 2 else re.sub(r"\s*([(),=<>!+*/-])\s*", r"\1", p) for i, p in enumerate(parts))
    return s


# ---------------------------------------------------------------- 출처와 행 결속

@dataclass(frozen=True)
class RowBinding:
    """행 결속 = 행 역할 + 행 선택 술어(§6). 선택 술어는 정규화한 글자의 정렬 집합이다."""
    role: str
    select: tuple = ()

    def __post_init__(self):
        if not isinstance(self.role, str) or not self.role:
            raise IRError("row.role: 빈 값")
        sel = tuple(sorted({normalize_text(s) for s in self.select if normalize_text(s)}))
        object.__setattr__(self, "select", sel)

    def to_json(self):
        return {"role": self.role, "select": list(self.select)}

    @classmethod
    def from_json(cls, d, path="row"):
        if not isinstance(d, dict) or "role" not in d:
            raise IRError(f"{path}: role이 필요함")
        sel = d.get("select", [])
        if not isinstance(sel, list) or not all(isinstance(s, str) for s in sel):
            raise IRError(f"{path}.select: 글자 목록이어야 함")
        return cls(d["role"], tuple(sel))


@dataclass(frozen=True)
class Origin:
    """데이터 흐름 출처: 원천(화면 데이터셋 컬럼, 요청 매개변수 출처, 테이블 컬럼) + 행 결속."""
    source: str
    row: RowBinding | None = None

    def __post_init__(self):
        if not isinstance(self.source, str) or not self.source.strip():
            raise IRError("origin.source: 빈 값")

    def to_json(self):
        d = {"source": self.source}
        if self.row is not None:
            d["row"] = self.row.to_json()
        return d

    @classmethod
    def from_json(cls, d, path="origin"):
        if not isinstance(d, dict) or "source" not in d:
            raise IRError(f"{path}: source가 필요함")
        row = RowBinding.from_json(d["row"], path + ".row") if d.get("row") is not None else None
        return cls(d["source"], row)


# ---------------------------------------------------------------- 조건식

class Cond:
    """조건식의 공통 바탕. 모든 하위 클래스는 불변이고 해시할 수 있다."""
    __slots__ = ()

    def key(self) -> str:
        """정렬·비교용 표준 글자."""
        return canon_json(cond_to_json(self))


@dataclass(frozen=True)
class Const(Cond):
    value: bool


TRUE = Const(True)
FALSE = Const(False)


@dataclass(frozen=True)
class Pred(Cond):
    """술어: (용어 ID, 주체) op 값. `ref`는 값 표 ID(정규형 3에서 펼침). `unit`은 값의 단위(없으면 용어 단위)."""
    term: str
    subject: str
    op: str
    value: Any = None
    ref: str | None = None
    unit: str | None = None

    def __post_init__(self):
        if not isinstance(self.term, str) or not self.term:
            raise IRError("pred.term: 빈 값")
        if not SUBJECT_RE.match(self.subject or ""):
            raise IRError(f"pred.subject: 알 수 없는 주체 {self.subject!r}")
        if self.op not in OPS:
            raise IRError(f"pred.op: 알 수 없는 비교어 {self.op!r}")
        v = self.value
        if isinstance(v, list):
            v = tuple(_vals_in(v))
            object.__setattr__(self, "value", v)
        if self.op in ("is_null", "not_null"):
            if v is not None or self.ref is not None:
                raise IRError("pred: is_null·not_null에는 값이 없음")
        elif self.ref is not None:
            if v is not None:
                raise IRError("pred: value와 ref를 함께 쓸 수 없음")
            if self.op not in CMP_OPS:
                raise IRError("pred: ref는 비교어(=,!=,<,<=,>,>=)에만 씀")
        elif self.op in ("in", "not_in"):
            if not isinstance(v, tuple) or not v:
                raise IRError("pred: in·not_in 값은 빈 목록이 아니어야 함")
        elif self.op == "between":
            if not isinstance(v, tuple) or len(v) != 2:
                raise IRError("pred: between 값은 [하한, 상한]")
        elif v is None or isinstance(v, tuple):
            raise IRError(f"pred: {self.op}의 값이 없거나 목록임")


@dataclass(frozen=True)
class Exists(Cond):
    """관계 코드 c의 가구원이 있음(`exists:rel:c`)."""
    rel: str

    def __post_init__(self):
        if not re.match(rf"^{_REL}$", self.rel or ""):
            raise IRError(f"exists: 관계는 rel:c 형식 {self.rel!r}")


@dataclass(frozen=True)
class Count(Cond):
    """인원 술어: `count`, `count|φ`, `count:rel:c`, `count:rel:c|φ`. φ(`where`)는 가구원 한 사람에 대한 단일 술어(주체 self)다."""
    op: str
    value: int
    rel: str | None = None
    where: Pred | None = None

    def __post_init__(self):
        if self.op not in CMP_OPS:
            raise IRError(f"count.op: {self.op!r}")
        if isinstance(self.value, bool) or not isinstance(self.value, int):
            raise IRError("count.value: 정수여야 함")
        if self.rel is not None and not re.match(rf"^{_REL}$", self.rel):
            raise IRError(f"count.rel: {self.rel!r}")
        if self.where is not None and (not isinstance(self.where, Pred) or self.where.subject != "self"):
            raise IRError("count.where: 주체가 self인 단일 술어여야 함(그 가구원 자신)")


@dataclass(frozen=True)
class Atom(Cond):
    """미분류 원자(opaque, §6·§10.0.6). ID는 정규화한 식 + 출처(행 결속 포함)로 만들고, 출처가 없으면 위치로 만든다."""
    kind: str
    text: str = ""
    origin: Origin | None = None
    site: str | None = None
    id: str = ""
    side: str | None = None
    reason: str | None = None

    def __post_init__(self):
        if self.kind not in ATOM_KINDS:
            raise IRError(f"opaque.kind: {self.kind!r}")
        if self.reason is not None and self.reason not in ATOM_REASONS:
            raise IRError(f"opaque.reason: {self.reason!r}")
        if self.side is not None and self.side not in SIDES:
            raise IRError(f"opaque.side: {self.side!r}")
        if not self.id:
            if self.origin is None and not self.site:
                raise IRError("opaque: id·출처·위치 중 하나가 필요함")
            object.__setattr__(self, "id", atom_id(self.kind, self.text, self.origin, self.site, self.side))

    @property
    def by_site(self) -> bool:
        """출처를 몰라 위치로 ID를 정한 원자. 중복 제거에서 합치지 않는다(§9.8)."""
        return self.origin is None


def atom_id(kind: str, text: str, origin: Origin | None, site: str | None, side: str | None = None) -> str:
    """원자 ID. 같은 글자라도 출처(행 결속 포함)가 다르면 다르다. 지침 원자와 코드 원자는 다르다(§10.0.6)."""
    basis = {"k": kind, "t": normalize_text(text), "s": side}
    if origin is not None:
        basis["o"] = origin.to_json()
    else:
        basis["site"] = site
    return short_hash(basis, "U-")


@dataclass(frozen=True)
class And(Cond):
    items: tuple

    def __post_init__(self):
        object.__setattr__(self, "items", tuple(self.items))
        for it in self.items:
            if not isinstance(it, Cond):
                raise IRError("and: 조건식이 아닌 항목")


@dataclass(frozen=True)
class Or(Cond):
    items: tuple

    def __post_init__(self):
        object.__setattr__(self, "items", tuple(self.items))
        for it in self.items:
            if not isinstance(it, Cond):
                raise IRError("or: 조건식이 아닌 항목")


@dataclass(frozen=True)
class Not(Cond):
    item: Cond

    def __post_init__(self):
        if not isinstance(self.item, Cond):
            raise IRError("not: 조건식이 아님")


def cond_from_json(d, path: str = "cond") -> Cond:
    if d is True or d is None:
        return TRUE
    if d is False:
        return FALSE
    if not isinstance(d, dict):
        raise IRError(f"{path}: 조건식은 객체여야 함")
    try:
        if "and" in d:
            return And(tuple(cond_from_json(x, f"{path}.and[{i}]") for i, x in enumerate(_list(d["and"], path))))
        if "or" in d:
            return Or(tuple(cond_from_json(x, f"{path}.or[{i}]") for i, x in enumerate(_list(d["or"], path))))
        if "not" in d:
            return Not(cond_from_json(d["not"], f"{path}.not"))
        if "opaque" in d:
            origin = Origin.from_json(d["origin"], path + ".origin") if d.get("origin") is not None else None
            given = d["opaque"] if isinstance(d["opaque"], str) else ""
            if origin is None and not d.get("site"):
                return Atom(d.get("kind", "unknown"), d.get("text", ""), None, None, given, d.get("side"), d.get("reason"))
            a = Atom(d.get("kind", "unknown"), d.get("text", ""), origin, d.get("site"), "", d.get("side"), d.get("reason"))
            if given and given != a.id:
                raise IRError(f"{path}.opaque: 주어진 ID {given}가 출처·위치로 만든 ID {a.id}와 다름")
            return a
        subj = d.get("subject", "")
        m = EXISTS_RE.match(subj)
        if m:
            return Exists(m.group(1))
        m = COUNT_RE.match(subj)
        if m:
            where = cond_from_json(d["where"], path + ".where") if d.get("where") is not None else None
            if where is not None and not isinstance(where, Pred):
                raise IRError(f"{path}.where: 단일 술어여야 함")
            rel = m.group(1)[1:] if m.group(1) else None
            return Count(d.get("op"), d.get("value"), rel, where)
        if "term" in d:
            return Pred(d["term"], subj, d.get("op"), d.get("value"), d.get("ref"), d.get("unit"))
    except IRError as e:
        if str(e).startswith(path):
            raise
        raise IRError(f"{path}: {e}") from None
    raise IRError(f"{path}: 알 수 없는 조건식 {sorted(d)}")


def _list(x, path):
    if not isinstance(x, list):
        raise IRError(f"{path}: 목록이어야 함")
    return x


def cond_to_json(c: Cond):
    if isinstance(c, Const):
        return c.value
    if isinstance(c, And):
        return {"and": [cond_to_json(x) for x in c.items]}
    if isinstance(c, Or):
        return {"or": [cond_to_json(x) for x in c.items]}
    if isinstance(c, Not):
        return {"not": cond_to_json(c.item)}
    if isinstance(c, Atom):
        d = {"opaque": c.id, "kind": c.kind}
        if c.text:
            d["text"] = c.text
        if c.origin is not None:
            d["origin"] = c.origin.to_json()
        if c.site:
            d["site"] = c.site
        if c.side:
            d["side"] = c.side
        if c.reason:
            d["reason"] = c.reason
        return d
    if isinstance(c, Exists):
        return {"subject": "exists:" + c.rel}
    if isinstance(c, Count):
        d = {"subject": "count" + (":" + c.rel if c.rel else ""), "op": c.op, "value": c.value}
        if c.where is not None:
            d["where"] = cond_to_json(c.where)
        return d
    if isinstance(c, Pred):
        d = {"term": c.term, "subject": c.subject, "op": c.op}
        if c.value is not None:
            d["value"] = _vals_out(c.value) if isinstance(c.value, tuple) else c.value
        if c.ref is not None:
            d["ref"] = c.ref
        if c.unit is not None:
            d["unit"] = c.unit
        return d
    raise IRError(f"알 수 없는 조건식 {type(c).__name__}")


def walk(c: Cond) -> Iterable[Cond]:
    """조건식의 모든 마디(자기 포함, 앞 순서)."""
    stack = [c]
    while stack:
        x = stack.pop()
        yield x
        if isinstance(x, (And, Or)):
            stack.extend(reversed(x.items))
        elif isinstance(x, Not):
            stack.append(x.item)
        elif isinstance(x, Count) and x.where is not None:
            stack.append(x.where)


def atoms(c: Cond) -> list:
    seen, out = set(), []
    for x in walk(c):
        if isinstance(x, Atom) and x.id not in seen:
            seen.add(x.id)
            out.append(x)
    return out


def terms(c: Cond) -> set:
    return {x.term for x in walk(c) if isinstance(x, Pred)}


# ---------------------------------------------------------------- 용어 형식

@dataclass(frozen=True)
class TermDef:
    """용어 형식(§6 끝): 영역, 단위, 비교 정밀도 ε, 코드 그룹(값 목록), 범주, 기본 주체, 값 없음 규칙, 인원 정의."""
    id: str
    domain: str
    unit: str | None = None
    eps: Any = None
    codes: tuple | None = None
    category: str = "business"
    default_subject: str = "self"
    nullable: bool = False
    null_default: Any = None
    has_null_default: bool = False
    count_rels: tuple | None = None
    count_where: Pred | None = None

    def __post_init__(self):
        if self.domain not in DOMAINS:
            raise IRError(f"term {self.id}: 영역 {self.domain!r}")
        if self.category not in CATEGORIES:
            raise IRError(f"term {self.id}: 범주 {self.category!r}")
        if not SUBJECT_RE.match(self.default_subject):
            raise IRError(f"term {self.id}: 기본 주체 {self.default_subject!r}")
        if self.codes is not None:
            object.__setattr__(self, "codes", tuple(self.codes))
        if self.has_null_default and not self.nullable:
            raise IRError(f"term {self.id}: 값 없음 기본값은 값 없음을 허용하는 용어에만 있음")

    @classmethod
    def from_dict(cls, d):
        if not isinstance(d, dict) or "id" not in d or "domain" not in d:
            raise IRError("term: id·domain이 필요함")
        null = d.get("null") or {}
        where = cond_from_json(d["count"]["where"], f"term {d['id']}.count.where") \
            if d.get("count", {}).get("where") is not None else None
        return cls(d["id"], d["domain"], d.get("unit"), d.get("eps"), d.get("codes"), d.get("category", "business"),
                   d.get("default_subject", "self"), bool(null.get("nullable", False)), null.get("default"),
                   "default" in null, tuple(d["count"]["rels"]) if d.get("count", {}).get("rels") else None, where)

    def to_dict(self):
        d = {"id": self.id, "domain": self.domain}
        if self.unit is not None:
            d["unit"] = self.unit
        if self.eps is not None:
            d["eps"] = self.eps
        if self.codes is not None:
            d["codes"] = list(self.codes)
        if self.category != "business":
            d["category"] = self.category
        if self.default_subject != "self":
            d["default_subject"] = self.default_subject
        if self.nullable:
            d["null"] = {"nullable": True}
            if self.has_null_default:
                d["null"]["default"] = self.null_default
        if self.count_rels is not None or self.count_where is not None:
            d["count"] = {}
            if self.count_rels is not None:
                d["count"]["rels"] = list(self.count_rels)
            if self.count_where is not None:
                d["count"]["where"] = cond_to_json(self.count_where)
        return d


# ---------------------------------------------------------------- 효과와 규칙

@dataclass(frozen=True)
class Effect:
    type: str
    term: str | None = None
    value: Any = None
    expr: Any = None
    from_: Any = None
    to: Any = None

    def __post_init__(self):
        if self.type not in EFFECT_TYPES:
            raise IRError(f"then.type: {self.type!r}")

    @classmethod
    def from_dict(cls, d, path="then"):
        if not isinstance(d, dict) or "type" not in d:
            raise IRError(f"{path}: type이 필요함")
        try:
            return cls(d["type"], d.get("term"), d.get("value"), d.get("expr"), d.get("from"), d.get("to"))
        except IRError as e:
            raise IRError(f"{path}: {e}") from None

    def to_dict(self):
        d = {"type": self.type}
        for k, v in (("term", self.term), ("value", self.value), ("expr", self.expr), ("from", self.from_),
                     ("to", self.to)):
            if v is not None:
                d[k] = v
        return d


_RULE_ENUMS = {"side": SIDES, "kind": KINDS, "role": ROLES, "status": STATUSES}


@dataclass(frozen=True)
class Rule:
    """IR-1 규칙. 조건(`when`, `population`)과 효과(`then`)는 해석한 형태로, 나머지 칸은 검사한 원래 값으로 둔다.

    `data`는 원래 사전이다. `lean`으로 읽으면(판정 파이프라인, 전체 규모 메모리 §20.30) `data`에서 원래 조건 사전
    (`when`·`population`)을 빼고, 판정 지문(3-10)이 쓰는 원래 내용(ID 뺀 표준 JSON)은 `content`에 압축해 둔다."""
    id: str
    side: str
    kind: str
    role: str
    when: Cond = TRUE
    population: Cond | None = None
    then: tuple = ()
    data: Any = field(default=None, compare=False, hash=False)
    content: bytes | None = field(default=None, compare=False, hash=False, repr=False)

    @property
    def content_json(self) -> str:
        """원래 규칙 내용(ID 뺀 사전)의 표준 JSON. 판정 지문(`stage3.review`)이 쓴다."""
        if self.content is not None:
            return zlib.decompress(self.content).decode("utf-8")
        data = self.data if isinstance(self.data, dict) else {}
        return canon_json({k: v for k, v in data.items() if k != "id"})

    @classmethod
    def from_dict(cls, d, lean: bool = False) -> "Rule":
        if not isinstance(d, dict):
            raise IRError("rule: 객체여야 함")
        for k in ("id", "side", "kind", "role"):
            if k not in d:
                raise IRError(f"rule: {k}가 필요함")
        rid = d["id"]
        if d.get("ir", IR_VERSION) != IR_VERSION:
            raise IRError(f"{rid}.ir: 판 {d.get('ir')!r}은 이 엔진의 {IR_VERSION}판이 아님")
        for k, allowed in _RULE_ENUMS.items():
            if k in d and d[k] not in allowed:
                raise IRError(f"{rid}.{k}: {d[k]!r}")
        if d["role"] == "EXCEPTION" and not d.get("exception_of"):
            raise IRError(f"{rid}: EXCEPTION에는 exception_of(부모 규칙)가 필요함")
        if d.get("specificity", "general") not in ("general", "special"):
            raise IRError(f"{rid}.specificity: {d.get('specificity')!r}")
        tgt = d.get("target")
        if tgt is not None and (not isinstance(tgt, dict) or tgt.get("value") not in TARGETS):
            raise IRError(f"{rid}.target.value: {tgt!r}")
        ctx = d.get("context") or {}
        if ctx.get("stage") is not None and ctx["stage"] not in STAGES:
            raise IRError(f"{rid}.context.stage: {ctx['stage']!r}")
        for vid, v in (d.get("values") or {}).items():
            if not isinstance(v, dict) or not v.get("source"):
                raise IRError(f"{rid}.values.{vid}: source가 필요함(§6)")
        for i, p in enumerate(d.get("premises") or []):
            if not isinstance(p, dict) or not p.get("confirmed_by"):
                raise IRError(f"{rid}.premises[{i}]: confirmed_by가 필요함(§6)")
        when = cond_from_json(d.get("when"), f"{rid}.when")
        pop = cond_from_json(d["population"], f"{rid}.population") if d.get("population") is not None else None
        then = tuple(Effect.from_dict(e, f"{rid}.then[{i}]") for i, e in enumerate(d.get("then") or []))
        side = d["side"]
        when = _stamp_side(when, side)
        if pop is not None:
            pop = _stamp_side(pop, side)
        refs = {x.ref for x in walk(when) if isinstance(x, Pred) and x.ref}
        missing = refs - set((d.get("values") or {}))
        if missing:
            raise IRError(f"{rid}: 값 표 {sorted(missing)}가 values에 없음")
        if lean:
            content = zlib.compress(canon_json({k: v for k, v in d.items() if k != "id"}).encode("utf-8"))
            return cls(rid, side, d["kind"], d["role"], when, pop, then,
                       {k: v for k, v in d.items() if k not in ("when", "population")}, content)
        return cls(rid, side, d["kind"], d["role"], when, pop, then, d)

    def to_dict(self) -> dict:
        d = dict(self.data) if isinstance(self.data, dict) else {}
        d.update({"id": self.id, "side": self.side, "ir": IR_VERSION, "kind": self.kind, "role": self.role,
                  "when": cond_to_json(self.when)})
        if self.population is not None:
            d["population"] = cond_to_json(self.population)
        else:
            d.pop("population", None)
        d["then"] = [e.to_dict() for e in self.then]
        return d

    @property
    def values(self) -> dict:
        return (self.data or {}).get("values") or {}

    @property
    def premises(self) -> list:
        return (self.data or {}).get("premises") or []

    @property
    def evidence(self) -> dict:
        return (self.data or {}).get("evidence") or {}


def _stamp_side(c: Cond, side: str) -> Cond:
    """원자에 규칙의 쪽을 붙인다. 지침 원자와 코드 원자는 같은 글자라도 다른 원자다(§10.0.6)."""
    if isinstance(c, Atom):
        if c.side == side:
            return c
        if c.side is not None:
            raise IRError(f"opaque {c.id}: 원자의 쪽 {c.side}가 규칙의 쪽 {side}와 다름")
        if c.origin is None and not c.site:
            return Atom(c.kind, c.text, None, None, c.id, side, c.reason)
        return Atom(c.kind, c.text, c.origin, c.site, "", side, c.reason)
    if isinstance(c, And):
        return And(tuple(_stamp_side(x, side) for x in c.items))
    if isinstance(c, Or):
        return Or(tuple(_stamp_side(x, side) for x in c.items))
    if isinstance(c, Not):
        return Not(_stamp_side(c.item, side))
    return c


# ---------------------------------------------------------------- 상태 쓰기·이탈 경로(§9.7)

@dataclass(frozen=True)
class StatePath:
    """상태 열 S를 바꾸는 코드 경로 하나. 쓰기·이탈 분류는 읽기 값 집합 Σ마다 `substitute`가 한다.

    - `action`: write(S에 값을 씀, 새 차수 행 삽입 포함), delete(행 삭제), end_current(현재 행에서 뺌: 유효 기간 종료·탈퇴).
    - `values`: 쓰는 값 집합(⊥ 포함 가능). None이면 값 집합을 모름(미해석 쓰기, 관측 값 모두에 계상).
    - `value_origin`: 값이 사람의 선택이면 그 출처(선택 원자를 만듦).
    - `cond`: 경로 조건(원래 상태 조건 제외). `source_state`: 원래 상태 조건의 값 집합(None = 원래 상태를 보지 않음).
    - `keys`: 쓰는 행의 키 열 값 집합(용어 ID → 값 목록, None = 모름). `key_origins`: 모르는 키 값의 출처.
    - `current`: 현재 행 대조(§9.7). mode = new_latest·same_current·all_by_key·filter(현재 행 열 술어 `current_filter`)·unknown·none(현재 행 개념 없음).
    - `row_subject`: 쓰는 행의 사람(self 본인 행, member 가구원 행마다, household 가구 행). member이면 `cond`의 주체 self 술어는 그 행의 사람 m에 대한 것이다.
    - `resolved`: 경로를 해석했는지. False면 치환하지 않는다(단계 간 미해석).
    - `table`: 쓰는 상태 열의 테이블(상태 식별, 프로필 `state_tables`로 뷰·동의어를 본 테이블에 모음). None = 모름(같은 열 이름의
      모든 읽기와 겨룸). 이름이 같은 열이라도 다른 테이블의 쓰기는 그 상태의 쓰기·이탈이 아니다(§9.7, §20.30).
    - `inserts`: 행을 새로 만드는 INSERT인지. 이력 없는 행을 만들며 Σ 밖의 값(⊥ 포함)을 넣는 것은 이탈이 아니다(그 행에
      나중에 쓰는 쓰기 경로보다 앞선다). 새 차수 행 삽입(`current = new_latest`)은 이탈이 될 수 있다. MERGE는 False.
    """
    id: str
    column: str
    action: str = "write"
    values: tuple | None = ()
    value_origin: Origin | None = None
    via: str = "const"
    cond: Cond = TRUE
    source_state: tuple | None = None
    keys: Any = None
    key_origins: Any = None
    current: str = "none"
    current_filter: Cond | None = None
    row_subject: str = "self"
    resolved: bool = True
    sites: tuple = ()
    inserts: bool = False
    table: str | None = None

    def __post_init__(self):
        if self.action not in PATH_ACTIONS:
            raise IRError(f"path {self.id}.action: {self.action!r}")
        if self.via not in PATH_VIA:
            raise IRError(f"path {self.id}.via: {self.via!r}")
        if self.current not in CURRENT_MODES:
            raise IRError(f"path {self.id}.current: {self.current!r}")
        if self.row_subject not in ROW_SUBJECTS:
            raise IRError(f"path {self.id}.row_subject: {self.row_subject!r}")
        if self.values is not None:
            object.__setattr__(self, "values", tuple(_vals_in(self.values)))
        if self.source_state is not None:
            object.__setattr__(self, "source_state", tuple(_vals_in(self.source_state)))
        if self.action == "write" and self.values is not None and not self.values:
            raise IRError(f"path {self.id}: write의 values가 비었음(모르면 null)")
        if self.current == "filter" and self.current_filter is None:
            raise IRError(f"path {self.id}: current=filter에는 current_filter가 필요함")
        keys = self.keys or {}
        frozen = tuple(sorted((k, None if v is None else tuple(_vals_in(v))) for k, v in dict(keys).items()))
        object.__setattr__(self, "keys", frozen)
        ko = self.key_origins or {}
        object.__setattr__(self, "key_origins", tuple(sorted(dict(ko).items(), key=lambda kv: kv[0])))
        object.__setattr__(self, "sites", tuple(self.sites))

    @property
    def key_map(self) -> dict:
        return dict(self.keys)

    @classmethod
    def from_dict(cls, d) -> "StatePath":
        if not isinstance(d, dict) or "id" not in d or "column" not in d:
            raise IRError("path: id·column이 필요함")
        pid = d["id"]
        vo = Origin.from_json(d["value_origin"], f"{pid}.value_origin") if d.get("value_origin") else None
        ko = {k: Origin.from_json(v, f"{pid}.key_origins.{k}") for k, v in (d.get("key_origins") or {}).items()}
        cf = cond_from_json(d["current_filter"], f"{pid}.current_filter") if d.get("current_filter") else None
        return cls(pid, d["column"], d.get("action", "write"), d.get("values", []) if "values" in d else (),
                   vo, d.get("via", "const"), _stamp_side(cond_from_json(d.get("cond"), f"{pid}.cond"), "code"),
                   d.get("source_state"), d.get("keys"), ko, d.get("current", "none"), cf,
                   d.get("row_subject", "self"), bool(d.get("resolved", True)), tuple(d.get("sites", [])),
                   bool(d.get("inserts", False)), d.get("table"))

    def to_dict(self) -> dict:
        d = {"id": self.id, "column": self.column, "action": self.action,
             "values": None if self.values is None else _vals_out(self.values), "via": self.via,
             "cond": cond_to_json(self.cond), "current": self.current, "row_subject": self.row_subject,
             "resolved": self.resolved}
        if self.value_origin is not None:
            d["value_origin"] = self.value_origin.to_json()
        if self.source_state is not None:
            d["source_state"] = _vals_out(self.source_state)
        if self.keys:
            d["keys"] = {k: (None if v is None else _vals_out(v)) for k, v in self.keys}
        if self.key_origins:
            d["key_origins"] = {k: v.to_json() for k, v in self.key_origins}
        if self.current_filter is not None:
            d["current_filter"] = cond_to_json(self.current_filter)
        if self.sites:
            d["sites"] = list(self.sites)
        if self.inserts:
            d["inserts"] = True
        if self.table is not None:
            d["table"] = self.table
        return d
