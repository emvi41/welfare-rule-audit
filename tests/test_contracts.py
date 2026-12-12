"""데이터 계약 시험(설계도 §5·§18 M1-h): 표준 라이브러리 검사기, `ir-1`·`pages-2` 스키마와 고정 예제.

- 검사기(`rulekit.engine.schema`): 낱말마다 통과·실패 사례, 모르는 낱말은 `SchemaError`.
- `ir-1`: 코퍼스의 모든 IR 묶음이 스키마를 따르고, 엔진의 왕복(`from_dict` → `to_dict`) 결과도 따른다. 스키마의 열거 값은
  `rulekit.engine.ir`·`substitute`의 상수와 같다. 형식을 어긴 묶음은 스키마와 엔진 읽기가 함께 거절한다.
- `pages-2`: local-ocr-mcp가 낸 고정 예제가 이 저장소의 검사기로 통과하고, 어긋난 예제는 실패한다. 옆에 local-ocr-mcp
  작업본이 있으면(`LOCAL_OCR_MCP` 또는 `../local-ocr-mcp`) 스키마·예제가 그쪽과 바이트까지 같은지 본다(두 저장소 왕복).
"""
import copy
import json
import os
import unittest
from pathlib import Path

from rulekit.engine import ir
from rulekit.engine import schema as S
from rulekit.engine import substitute as su
from rulekit.engine.pipeline import PipelineError, load

ROOT = Path(__file__).resolve().parent.parent
CASES = ROOT / "tests" / "corpus" / "cases"
EXAMPLES = S.CONTRACTS / "examples"


def ir_bundles():
    out = []
    for p in sorted(CASES.glob("*.json")):
        lay = json.loads(p.read_text(encoding="utf-8"))["layers"].get("ir")
        if not lay or lay.get("input") is None:
            continue
        inp = lay["input"]
        for i, b in enumerate(inp if isinstance(inp, list) else [inp]):
            out.append((f"{p.stem}.{i}", b))
    return out


class ValidatorTest(unittest.TestCase):
    def ok(self, x, s):
        self.assertEqual(S.errors(x, s), [], (x, s))

    def bad(self, x, s):
        self.assertNotEqual(S.errors(x, s), [], (x, s))

    def test_types(self):
        self.ok(1, {"type": "integer"})
        self.ok(1.0, {"type": "integer"})
        self.bad(1.5, {"type": "integer"})
        self.bad(True, {"type": "integer"})
        self.bad(True, {"type": "number"})
        self.ok(None, {"type": ["string", "null"]})
        self.bad([], {"type": "object"})

    def test_const_enum_json_equality(self):
        self.ok(1, {"const": 1.0})
        self.bad(True, {"const": 1})
        self.bad(1, {"enum": [True, "1"]})
        self.ok(None, {"enum": ["A", None]})
        self.ok({"a": [1, 2]}, {"const": {"a": [1, 2]}})

    def test_object(self):
        s = {"type": "object", "required": ["a"], "properties": {"a": {"type": "string"}},
             "patternProperties": {"^x-": {"type": "integer"}}, "additionalProperties": False}
        self.ok({"a": "v", "x-n": 3}, s)
        self.bad({"a": "v", "x-n": "3"}, s)
        self.bad({"a": "v", "b": 1}, s)
        self.bad({}, s)
        self.bad({"a": 1, "b": 2}, {"type": "object", "maxProperties": 1})

    def test_array(self):
        s = {"type": "array", "prefixItems": [{"type": "string"}], "items": {"type": "integer"},
             "minItems": 1, "maxItems": 3, "uniqueItems": True}
        self.ok(["a", 1, 2], s)
        self.bad(["a", 1, 1], s)
        self.bad([], s)
        self.bad([1], s)
        self.bad(["a", 1, 2, 3], s)

    def test_number_string(self):
        self.ok(0, {"minimum": 0, "maximum": 1})
        self.bad(0, {"exclusiveMinimum": 0})
        self.bad(2, {"maximum": 1})
        self.ok("ab", {"pattern": "^a", "minLength": 2})
        self.bad("ba", {"pattern": "^a"})
        self.bad("a", {"minLength": 2})

    def test_combinators_and_ref(self):
        root = {"$defs": {"n": {"type": "integer"}}, "anyOf": [{"$ref": "#/$defs/n"}, {"type": "string"}]}
        self.ok(3, root)
        self.ok("x", root)
        self.bad([], root)
        one = {"oneOf": [{"type": "integer"}, {"type": "number"}]}
        self.ok(1.5, one)
        self.bad(1, one)                     # 둘 다 맞음
        self.bad(1, {"not": {"type": "integer"}})
        cond = {"if": {"properties": {"k": {"const": "a"}}}, "then": {"required": ["v"]}, "else": {"required": ["w"]}}
        self.ok({"k": "a", "v": 1}, cond)
        self.bad({"k": "a"}, cond)
        self.ok({"k": "b", "w": 1}, cond)
        self.bad({"k": "b"}, cond)

    def test_unknown_keyword_refused(self):
        with self.assertRaises(S.SchemaError):
            S.errors(1, {"format": "date"})
        with self.assertRaises(S.SchemaError):
            S.errors(1, {"$ref": "other.json#/x"})
        with self.assertRaises(S.SchemaError):
            S.errors(1, {"$ref": "#/$defs/none"})

    def test_validate_raises(self):
        with self.assertRaises(S.ValidationError) as cm:
            S.validate({"a": 1}, {"type": "object", "required": ["b"]})
        self.assertIn("'b'", str(cm.exception))


class IRContractTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.schema = S.load("ir-1")
        cls.bundles = ir_bundles()

    def sub(self, name):
        return {"$ref": f"#/$defs/{name}", "$defs": self.schema["$defs"]}

    def test_enums_match_engine(self):
        d = self.schema["$defs"]
        self.assertEqual(d["rule"]["properties"]["kind"]["enum"], list(ir.KINDS))
        self.assertEqual(d["rule"]["properties"]["role"]["enum"], list(ir.ROLES))
        self.assertEqual(d["rule"]["properties"]["side"]["enum"], list(ir.SIDES))
        self.assertEqual(d["rule"]["properties"]["status"]["enum"], list(ir.STATUSES))
        self.assertEqual(d["rule"]["properties"]["ir"]["const"], ir.IR_VERSION)
        self.assertEqual(d["rule"]["properties"]["target"]["properties"]["value"]["enum"], list(ir.TARGETS))
        self.assertEqual(d["context"]["properties"]["stage"]["enum"], list(ir.STAGES) + [None])
        self.assertEqual(d["effect"]["properties"]["type"]["enum"], list(ir.EFFECT_TYPES))
        self.assertEqual(d["atom"]["properties"]["kind"]["enum"], list(ir.ATOM_KINDS))
        self.assertEqual(d["atom"]["properties"]["reason"]["enum"], list(ir.ATOM_REASONS))
        self.assertEqual(d["pred"]["properties"]["op"]["enum"], list(ir.OPS))
        self.assertEqual(d["count"]["properties"]["op"]["enum"], list(ir.CMP_OPS))
        self.assertEqual(d["term"]["properties"]["domain"]["enum"], list(ir.DOMAINS))
        self.assertEqual(d["term"]["properties"]["category"]["enum"], list(ir.CATEGORIES))
        self.assertEqual(d["path"]["properties"]["action"]["enum"], list(ir.PATH_ACTIONS))
        self.assertEqual(d["path"]["properties"]["via"]["enum"], list(ir.PATH_VIA))
        self.assertEqual(d["path"]["properties"]["current"]["enum"], list(ir.CURRENT_MODES))
        self.assertEqual(d["path"]["properties"]["row_subject"]["enum"], list(ir.ROW_SUBJECTS))
        self.assertEqual(d["read"]["properties"]["op"]["enum"], list(su.READ_OPS))
        self.assertEqual(d["read"]["properties"]["mode"]["enum"], list(su.READ_MODES))

    def test_corpus_bundles_conform(self):
        self.assertGreater(len(self.bundles), 100)
        for name, b in self.bundles:
            with self.subTest(name):
                self.assertEqual(S.errors(b, self.schema), [])

    def test_engine_round_trip_conforms(self):
        """엔진이 읽고 다시 쓴 규칙·용어·경로도 스키마를 따르고, 다시 읽으면 같은 것이 된다."""
        for name, b in self.bundles:
            with self.subTest(name):
                for r in b["rules"]:
                    rd = ir.Rule.from_dict(r).to_dict()
                    self.assertEqual(S.errors(rd, self.sub("rule")), [])
                    self.assertEqual(ir.Rule.from_dict(rd).to_dict(), rd)
                for t in b["terms"]:
                    td = ir.TermDef.from_dict(t).to_dict()
                    self.assertEqual(S.errors(td, self.sub("term")), [])
                    self.assertEqual(ir.TermDef.from_dict(td), ir.TermDef.from_dict(t))
                for p in b.get("paths") or []:
                    p = {k: v for k, v in p.items() if k != "context"}
                    pd = ir.StatePath.from_dict(p).to_dict()
                    self.assertEqual(S.errors(pd, self.sub("path")), [])
                    self.assertEqual(ir.StatePath.from_dict(pd), ir.StatePath.from_dict(p))

    def test_broken_bundles_refused_by_schema_and_engine(self):
        """형식을 어긴 묶음은 스키마도 엔진 읽기도 거절한다(한쪽만 받는 틈이 없게)."""
        base = next(b for n, b in self.bundles if b.get("paths") and b.get("reads"))
        rid = 0

        def broken(fn):
            b = copy.deepcopy(base)
            fn(b)
            return b

        def first_pred(c):
            if isinstance(c, dict) and "term" in c:
                return c
            for k in ("and", "or"):
                for x in (c.get(k, ()) if isinstance(c, dict) else ()):
                    p = first_pred(x)
                    if p:
                        return p
            return first_pred(c["not"]) if isinstance(c, dict) and "not" in c else None

        cases = {
            "규칙 역할": lambda b: b["rules"][rid].update(role="ALLOW"),
            "예외 부모 없음": lambda b: b["rules"][rid].update(role="EXCEPTION"),
            "IR 판": lambda b: b["rules"][rid].update(ir=2),
            "술어 비교어": lambda b: first_pred(b["rules"][rid]["when"]).update(op="~"),
            "in에 낱값": lambda b: first_pred(b["rules"][rid]["when"]).update(op="in", value=3),
            "주체": lambda b: first_pred(b["rules"][rid]["when"]).update(subject="spouse"),
            "용어 영역": lambda b: b["terms"][0].update(domain="float"),
            "기본값만 있는 값 없음": lambda b: b["terms"][0].update(null={"default": 0}),
            "경로 동작": lambda b: b["paths"][0].update(action="upsert"),
            "빈 쓰기 값": lambda b: b["paths"][0].update(action="write", values=[]),
            "읽기 방식": lambda b: b["reads"][0].update(mode="first"),
            "맥락 단계": lambda b: b["rules"][rid]["context"].update(stage="CLOSE"),
            "효과 종류": lambda b: b["rules"][rid]["then"].append({"type": "delete"}),
        }
        for why, fn in cases.items():
            with self.subTest(why):
                b = broken(fn)
                self.assertNotEqual(S.errors(b, self.schema), [], why)
                with self.assertRaises((ir.IRError, PipelineError, su.SubstError, ValueError), msg=why):
                    load(b)

    def test_unknown_field_refused(self):
        b = copy.deepcopy(self.bundles[0][1])
        b["rules"][0]["whne"] = True                 # 칸 이름 오타는 조용히 버려지지 않는다
        self.assertTrue(any("whne" in e for e in S.errors(b, self.schema)))


class Pages2ContractTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.schema = S.load("pages-2")
        cls.examples = {p.name: json.loads(p.read_text(encoding="utf-8")) for p in sorted(EXAMPLES.glob("pages-2-*.json"))}

    def test_examples_conform(self):
        self.assertEqual(sorted(self.examples), ["pages-2-ocr.json", "pages-2-text-layer.json"])
        for name, ex in self.examples.items():
            with self.subTest(name):
                self.assertEqual(S.errors(ex, self.schema), [])
                self.assertEqual(ex["schema"], "local-ocr/pages-2")

    def test_broken_examples_refused(self):
        ex = self.examples["pages-2-ocr.json"]
        page = next(p for p in ex["pages"] if p.get("lines"))
        idx = ex["pages"].index(page)

        def broken(fn):
            e = copy.deepcopy(ex)
            fn(e)
            return e
        cases = {
            "판 표시": lambda e: e.update(schema="local-ocr/pages-1"),
            "쪽 목록 없음": lambda e: e.pop("pages"),
            "줄 출처": lambda e: e["pages"][idx]["lines"][0].update(source="scan"),
            "신뢰도 범위": lambda e: e["pages"][idx]["lines"][0].update(conf=1.5),
            "상자 칸 수": lambda e: e["pages"][idx]["lines"][0].update(bbox=[0, 0, 1]),
        }
        for why, fn in cases.items():
            with self.subTest(why):
                self.assertNotEqual(S.errors(broken(fn), self.schema), [], why)

    def test_same_as_local_ocr_mcp(self):
        """두 저장소 왕복: local-ocr-mcp 작업본이 옆에 있으면 스키마와 고정 예제가 바이트까지 같아야 한다."""
        other = Path(os.environ.get("LOCAL_OCR_MCP") or ROOT.parent / "local-ocr-mcp") / "schema"
        if not (other / "pages-2.schema.json").is_file():
            self.skipTest("local-ocr-mcp 작업본 없음(LOCAL_OCR_MCP로 지정)")
        def raw(p):   # Windows 작업본(autocrlf)은 줄 끝만 CRLF로 바뀔 수 있다: 줄 끝 말고는 바이트까지 같아야 한다
            return p.read_bytes().replace(b"\r\n", b"\n")
        self.assertEqual(raw(S.CONTRACTS / "pages-2.schema.json"), raw(other / "pages-2.schema.json"))
        for name in self.examples:
            with self.subTest(name):
                self.assertEqual(raw(EXAMPLES / name), raw(other / "examples" / name))


if __name__ == "__main__":
    unittest.main()
