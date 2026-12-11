"""데이터 계약 검사기(설계도 §5·§18 M1-h): 표준 라이브러리만 쓰는 JSON Schema 2020-12의 부분 집합.

- 반입 PC에는 jsonschema 패키지가 없다. 계약 스키마(`contracts/*.schema.json`)는 이 검사기가 아는 낱말만 쓴다.
  모르는 낱말이 스키마에 있으면 검사하지 않고 `SchemaError`를 낸다(조용히 통과시키지 않기 위해).
- 아는 낱말: type, const, enum, required, properties, additionalProperties, patternProperties, propertyNames,
  minProperties, maxProperties, items, prefixItems, minItems, maxItems, uniqueItems, minimum, maximum,
  exclusiveMinimum, exclusiveMaximum, minLength, maxLength, pattern, $ref(같은 문서 안 `#/...`), $defs,
  allOf, anyOf, oneOf, not, if·then·else. 설명 낱말($schema, $id, $comment, title, description, default, examples)은 건너뛴다.
- 값 비교(const·enum·uniqueItems)는 JSON 의미로 한다: 참거짓과 수는 다르고, 1과 1.0은 같다.

공개 함수: `errors(값, 스키마)`(오류 문장 목록), `validate(값, 스키마)`(오류가 있으면 `ValidationError`),
`check_schema(스키마)`, `load(이름)`(`contracts/<이름>.schema.json`), `CONTRACTS`(계약 폴더).
"""
from __future__ import annotations

import json
import re
from pathlib import Path

CONTRACTS = Path(__file__).resolve().parents[2] / "contracts"

ANNOTATIONS = frozenset({"$schema", "$id", "$comment", "title", "description", "default", "examples", "$defs"})
KEYWORDS = frozenset({
    "type", "const", "enum", "required", "properties", "additionalProperties", "patternProperties", "propertyNames",
    "minProperties", "maxProperties", "items", "prefixItems", "minItems", "maxItems", "uniqueItems", "minimum",
    "maximum", "exclusiveMinimum", "exclusiveMaximum", "minLength", "maxLength", "pattern", "$ref", "allOf", "anyOf",
    "oneOf", "not", "if", "then", "else"})
TYPES = ("null", "boolean", "integer", "number", "string", "array", "object")
_SUB_ONE = ("additionalProperties", "propertyNames", "items", "not", "if", "then", "else")
_SUB_MAP = ("properties", "patternProperties", "$defs")
_SUB_LIST = ("prefixItems", "allOf", "anyOf", "oneOf")


class SchemaError(ValueError):
    """스키마가 이 검사기가 모르는 낱말이나 잘못된 형식을 씀."""


class ValidationError(ValueError):
    """값이 스키마를 따르지 않음. `errors`에 오류 문장(경로: 사유)이 모두 있다."""

    def __init__(self, errors: list):
        self.errors = list(errors)
        head = "; ".join(self.errors[:5])
        more = f" 외 {len(self.errors) - 5}건" if len(self.errors) > 5 else ""
        super().__init__(head + more)


def load(name: str) -> dict:
    """계약 스키마 `contracts/<name>.schema.json`을 읽고 낱말을 검사한다."""
    path = CONTRACTS / f"{name}.schema.json"
    schema = json.loads(path.read_text(encoding="utf-8"))
    check_schema(schema)
    return schema


def check_schema(schema, path: str = "#") -> None:
    """스키마가 아는 낱말만 쓰는지, 하위 스키마의 형식이 맞는지 검사한다."""
    if isinstance(schema, bool):
        return
    if not isinstance(schema, dict):
        raise SchemaError(f"{path}: 스키마는 객체나 참거짓이어야 함")
    for k, v in schema.items():
        if k not in KEYWORDS and k not in ANNOTATIONS:
            raise SchemaError(f"{path}: 모르는 낱말 {k!r}")
        if k == "type":
            ts = v if isinstance(v, list) else [v]
            if not ts or any(t not in TYPES for t in ts):
                raise SchemaError(f"{path}.type: {v!r}")
        elif k == "$ref" and (not isinstance(v, str) or not v.startswith("#")):
            raise SchemaError(f"{path}.$ref: 같은 문서 안 참조(#...)만 씀: {v!r}")
        elif k in ("required", "enum") and not isinstance(v, list):
            raise SchemaError(f"{path}.{k}: 목록이어야 함")
        elif k == "pattern":
            try:
                re.compile(v)
            except (re.error, TypeError) as e:
                raise SchemaError(f"{path}.pattern: {e}") from None
        elif k in _SUB_ONE:
            check_schema(v, f"{path}.{k}")
        elif k in _SUB_MAP:
            if not isinstance(v, dict):
                raise SchemaError(f"{path}.{k}: 객체여야 함")
            for kk, vv in v.items():
                if k == "patternProperties":
                    try:
                        re.compile(kk)
                    except re.error as e:
                        raise SchemaError(f"{path}.{k}[{kk!r}]: {e}") from None
                check_schema(vv, f"{path}.{k}.{kk}")
        elif k in _SUB_LIST:
            if not isinstance(v, list) or not v:
                raise SchemaError(f"{path}.{k}: 빈 목록이 아닌 목록이어야 함")
            for i, vv in enumerate(v):
                check_schema(vv, f"{path}.{k}[{i}]")


def validate(instance, schema) -> None:
    errs = errors(instance, schema)
    if errs:
        raise ValidationError(errs)


def errors(instance, schema) -> list:
    """값을 스키마로 검사해 오류 문장(`$.경로: 사유`) 목록을 낸다. 빈 목록이면 통과다."""
    check_schema(schema)
    out: list = []
    _Validator(schema).check(instance, schema, "$", out)
    return out


# ---------------------------------------------------------------- 값 비교

def _is_num(x) -> bool:
    return isinstance(x, (int, float)) and not isinstance(x, bool)


def _type_of(x) -> str:
    if x is None:
        return "null"
    if isinstance(x, bool):
        return "boolean"
    if isinstance(x, int):
        return "integer"
    if isinstance(x, float):
        return "integer" if x.is_integer() else "number"
    if isinstance(x, str):
        return "string"
    if isinstance(x, list):
        return "array"
    if isinstance(x, dict):
        return "object"
    return type(x).__name__


def _has_type(x, t: str) -> bool:
    k = _type_of(x)
    return k == t or (t == "number" and k == "integer")


def json_equal(a, b) -> bool:
    """JSON 의미의 같음: 참거짓과 수를 가르고, 수는 값으로 비교한다."""
    if isinstance(a, bool) or isinstance(b, bool):
        return isinstance(a, bool) and isinstance(b, bool) and a == b
    if _is_num(a) and _is_num(b):
        return a == b
    if isinstance(a, list) and isinstance(b, list):
        return len(a) == len(b) and all(json_equal(x, y) for x, y in zip(a, b))
    if isinstance(a, dict) and isinstance(b, dict):
        return a.keys() == b.keys() and all(json_equal(a[k], b[k]) for k in a)
    return type(a) is type(b) and a == b


# ---------------------------------------------------------------- 검사

class _Validator:
    def __init__(self, root):
        self.root = root

    def resolve(self, ref: str):
        node = self.root
        for part in ref[1:].split("/")[1:] if ref != "#" else []:
            part = part.replace("~1", "/").replace("~0", "~")
            if isinstance(node, dict) and part in node:
                node = node[part]
            elif isinstance(node, list) and part.isdigit() and int(part) < len(node):
                node = node[int(part)]
            else:
                raise SchemaError(f"$ref {ref!r}: 대상이 없음")
        return node

    def ok(self, x, s) -> bool:
        return not self._errs(x, s, "$")

    def _errs(self, x, s, path) -> list:
        out: list = []
        self.check(x, s, path, out)
        return out

    def check(self, x, s, path: str, out: list) -> None:
        if s is True:
            return
        if s is False:
            out.append(f"{path}: 허용되지 않는 값")
            return
        if "$ref" in s:
            self.check(x, self.resolve(s["$ref"]), path, out)
        if "type" in s:
            ts = s["type"] if isinstance(s["type"], list) else [s["type"]]
            if not any(_has_type(x, t) for t in ts):
                out.append(f"{path}: 형식 {_type_of(x)}, 기대 {'|'.join(ts)}")
                return
        if "const" in s and not json_equal(x, s["const"]):
            out.append(f"{path}: {x!r}는 고정값 {s['const']!r}가 아님")
        if "enum" in s and not any(json_equal(x, e) for e in s["enum"]):
            out.append(f"{path}: {x!r}는 {s['enum']} 중 하나가 아님")
        if _is_num(x):
            self._num(x, s, path, out)
        elif isinstance(x, str):
            self._str(x, s, path, out)
        elif isinstance(x, list):
            self._arr(x, s, path, out)
        elif isinstance(x, dict):
            self._obj(x, s, path, out)
        for sub in s.get("allOf", ()):
            self.check(x, sub, path, out)
        if "anyOf" in s and not any(self.ok(x, sub) for sub in s["anyOf"]):
            out.append(f"{path}: anyOf 어느 것에도 맞지 않음" + self._closest(x, s["anyOf"], path))
        if "oneOf" in s:
            n = sum(1 for sub in s["oneOf"] if self.ok(x, sub))
            if n != 1:
                why = self._closest(x, s["oneOf"], path) if n == 0 else ""
                out.append(f"{path}: oneOf에 {n}개가 맞음(1개여야 함)" + why)
        if "not" in s and self.ok(x, s["not"]):
            out.append(f"{path}: not 스키마에 맞음")
        if "if" in s:
            branch = s.get("then") if self.ok(x, s["if"]) else s.get("else")
            if branch is not None:
                self.check(x, branch, path, out)

    def _closest(self, x, subs, path) -> str:
        """가장 적게 틀린 갈래의 첫 오류(오류 문장을 읽을 수 있게)."""
        def score(errs):            # 이 자리에서 바로 틀린 갈래(형식·필수 칸)보다 안쪽에서 틀린 갈래가 가깝다
            return sum(1000 if e.startswith(path + ": ") else 1 for e in errs)
        best = min((self._errs(x, sub, path) for sub in subs), key=score)
        return f" (가까운 갈래: {best[0]})" if best else ""

    @staticmethod
    def _num(x, s, path, out):
        if "minimum" in s and x < s["minimum"]:
            out.append(f"{path}: {x} < 최소 {s['minimum']}")
        if "maximum" in s and x > s["maximum"]:
            out.append(f"{path}: {x} > 최대 {s['maximum']}")
        if "exclusiveMinimum" in s and x <= s["exclusiveMinimum"]:
            out.append(f"{path}: {x} <= 하한 {s['exclusiveMinimum']}")
        if "exclusiveMaximum" in s and x >= s["exclusiveMaximum"]:
            out.append(f"{path}: {x} >= 상한 {s['exclusiveMaximum']}")

    @staticmethod
    def _str(x, s, path, out):
        if "minLength" in s and len(x) < s["minLength"]:
            out.append(f"{path}: 길이 {len(x)} < {s['minLength']}")
        if "maxLength" in s and len(x) > s["maxLength"]:
            out.append(f"{path}: 길이 {len(x)} > {s['maxLength']}")
        if "pattern" in s and not re.search(s["pattern"], x):
            out.append(f"{path}: {x!r}가 형식 {s['pattern']!r}에 맞지 않음")

    def _arr(self, x, s, path, out):
        if "minItems" in s and len(x) < s["minItems"]:
            out.append(f"{path}: 항목 {len(x)}개 < {s['minItems']}")
        if "maxItems" in s and len(x) > s["maxItems"]:
            out.append(f"{path}: 항목 {len(x)}개 > {s['maxItems']}")
        if s.get("uniqueItems"):
            for i in range(len(x)):
                if any(json_equal(x[i], x[j]) for j in range(i)):
                    out.append(f"{path}[{i}]: 앞 항목과 같음")
                    break
        pre = s.get("prefixItems", ())
        for i, sub in enumerate(pre[:len(x)]):
            self.check(x[i], sub, f"{path}[{i}]", out)
        if "items" in s:
            for i in range(len(pre), len(x)):
                self.check(x[i], s["items"], f"{path}[{i}]", out)

    def _obj(self, x, s, path, out):
        for k in s.get("required", ()):
            if k not in x:
                out.append(f"{path}: 필수 칸 {k!r} 없음")
        if "minProperties" in s and len(x) < s["minProperties"]:
            out.append(f"{path}: 칸 {len(x)}개 < {s['minProperties']}")
        if "maxProperties" in s and len(x) > s["maxProperties"]:
            out.append(f"{path}: 칸 {len(x)}개 > {s['maxProperties']}")
        props = s.get("properties", {})
        pats = s.get("patternProperties", {})
        for k, v in x.items():
            sub = f"{path}.{k}"
            if "propertyNames" in s:
                self.check(k, s["propertyNames"], f"{sub}(이름)", out)
            matched = False
            if k in props:
                matched = True
                self.check(v, props[k], sub, out)
            for pat, ps in pats.items():
                if re.search(pat, k):
                    matched = True
                    self.check(v, ps, sub, out)
            if not matched and "additionalProperties" in s:
                ap = s["additionalProperties"]
                if ap is False:
                    out.append(f"{path}: 정의되지 않은 칸 {k!r}")
                else:
                    self.check(v, ap, sub, out)


__all__ = ["CONTRACTS", "SchemaError", "ValidationError", "check_schema", "errors", "json_equal", "load", "validate"]
