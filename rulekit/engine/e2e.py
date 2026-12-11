"""M3.5 수직 조각(설계도 §18): 지침 문장과 소스 조각에서 판정까지 끝까지 잇는 최소 기능.

지침 쪽(§8.2의 최소판)
- 문장을 조각으로 나누고(`guideline.split_fragments`), 조각마다 원자(수량·비교어·양태, `guideline.find_markers`)를 찾는다.
- 채우기는 Qwen 대신 대역 답표(조각 글자 → 규칙)다. CI의 대역 통과는 Qwen의 품질이 아니다(§13.5).
- 결정적 검증: 수치가 조각 원자에 있음, 연산자가 비교어와 맞음, 역할이 역할 표지와 맞음, 코드 값의 뜻이 조각에 있음,
  용어 ID가 용어 사전에 있음. 하나라도 어기면 그 조각은 사람 확인이고 규칙을 내지 않는다.

코드 쪽(§9.4·§9.6·§9.7의 최소판)
- `codeatoms`의 사실·연결 그래프를 그대로 쓴다(화면 → 서브미션 → URL → 컨트롤러 → 서비스 → 매퍼 문장).
- 진입점은 화면 이벤트 바인딩(프로필이 정한 태그·속성)의 처리 함수다.
- 호출 지점마다 그 메서드·함수 안의 지배 조건(if·else, 조기 return·throw 뒤의 부정)을 구하고, 경로 조건 =
  화면 guard ∧ 서버 guard ∧ SQL guard다. SQL WHERE의 신청자 키 같음 조건(프로필의 결속 규칙)은 행 선택이다.
- 효과 지점은 UPDATE SET·INSERT VALUES의 리터럴 값 쓰기다. 다른 경로의 조건이 읽는 열이면 상태 열이고(§9.2 상태 컬럼
  탐지의 최소판), 그 쓰기는 상태 쓰기 경로, 그 술어는 상태 읽기다.
- 맥락(사업·단계)은 화면의 메뉴 소속(메뉴 스냅샷 자리의 입력)이다. 용어 부여는 물리명 일치(§7.2, 카멜 표기 정규화)다.
- 풀지 못한 조건은 버리지 않고 위치 원자(opaque)로 남긴다. 지원하지 않는 구문(반복문 안의 호출 등)은 경로를
  미해석으로 센다.

효과 짝(§7.2 1단계)은 M5 전까지 입력의 정렬 표(대역)다. 결과는 IR 묶음(`ir-case-1`)이고 판정은 `pipeline`이 낸다.
"""
from __future__ import annotations

import re
import tempfile
import time
import xml.etree.ElementTree as ET
from pathlib import Path

from .. import codeatoms as ca
from .. import guideline as gl
from .._vendor import _javaparse, _jsparse
from . import pipeline, sql3
from .substitute import conj
from .ir import FALSE, TRUE, And, Atom, Cond, IRError, Not, Or, Pred, canon_json, cond_from_json, cond_to_json

FORMAT = "e2e-1"


class E2EError(IRError):
    pass


def norm_name(s: str) -> str:
    """물리명 정규화: 대문자, 영숫자만(APPL_ID ↔ applId)."""
    return re.sub(r"[^0-9A-Z가-힣]", "", s.upper())


# ================================================================ 용어 사전

class Glossary:
    def __init__(self, entries):
        self.entries = {e["id"]: e for e in entries}
        self.by_name = {}
        for e in entries:
            for nm in e.get("physical") or ():
                k = norm_name(nm)
                if k in self.by_name and self.by_name[k] != e["id"]:
                    raise E2EError(f"물리명 {nm}이 용어 둘에 붙음")
                self.by_name[k] = e["id"]

    def term_of(self, name: str):
        return self.by_name.get(norm_name(name))

    def subject(self, tid: str) -> str:
        return self.entries[tid].get("default_subject", "self")

    def ir_terms(self):
        keep = ("id", "domain", "codes", "null", "default_subject", "category", "count", "unit")
        return [{k: v for k, v in e.items() if k in keep} for e in self.entries.values()]


# ================================================================ 지침 쪽

def _preds(c: Cond):
    if isinstance(c, Pred):
        yield c
    for x in getattr(c, "items", ()) or ():
        yield from _preds(x)
    if hasattr(c, "item"):
        yield from _preds(c.item)


def _check_rule(rule: dict, text: str, markers: list, gloss: Glossary) -> list:
    """조각 하나의 규칙 하나에 대한 결정적 검증(§8.2 검증 규칙의 최소판). 어긴 사유 목록."""
    bad = []
    try:
        when = cond_from_json(rule.get("when", True), "when")
    except IRError as e:
        return [f"조건 형식: {e}"]
    nums = [m for m in markers if m["type"] == "quantity"]
    for p in _preds(when):
        if p.term not in gloss.entries:
            bad.append(f"용어 {p.term}이 사전에 없음")
            continue
        vals = p.value if isinstance(p.value, (list, tuple)) else (p.value,)
        for v in vals:
            if isinstance(v, bool) or v is None:
                continue
            if isinstance(v, (int, float)) or (hasattr(v, "as_tuple")):
                hit = [m for m in nums if m["value"] == v]
                if not hit:
                    bad.append(f"수치 {v}가 조각 원자에 없음")
                elif p.op in ("<", "<=", ">", ">=") and all(m.get("op") and m["op"] != p.op for m in hit):
                    bad.append(f"연산자 {p.op}가 비교어({', '.join(m['op'] for m in hit if m.get('op'))})와 다름")
            else:
                meaning = (gloss.entries[p.term].get("meanings") or {}).get(str(v))
                if meaning is None or meaning not in text:
                    bad.append(f"코드 값 {p.term}={v}의 뜻이 조각에 없음")
    for eff in rule.get("then") or ():
        if eff.get("term") not in gloss.entries:
            bad.append(f"효과 용어 {eff.get('term')}가 사전에 없음")
    return bad


def guide_rules(guide: dict, gloss: Glossary, markers_profile: dict) -> tuple[list, list]:
    """지침 글 → (규칙 목록, 조각 장부). 대역 답표는 조각 글자로 찾는다."""
    answers = {}
    for a in guide.get("answers") or ():
        answers.setdefault(" ".join(a["fragment"].split()), []).extend(a["rules"])
    role_words = markers_profile.get("role") or {}
    rules, ledger = [], []
    doc = guide.get("doc", "doc")
    for i, fr in enumerate(gl.split_fragments(guide["text"]), 1):
        text = " ".join(fr["text"].split())
        fid = f"{doc}#f{i}"
        markers = gl.find_markers(text)
        got = answers.pop(text, None)
        if got is None:
            # 표지가 결정적으로 0개인 조각만 안내로 닫힌다(§8.2 1-4). 표지가 있는데 답이 없으면 열린 채로 남는다.
            ledger.append({"fragment": fid, "status": "안내" if not markers else "open", "text": text})
            continue
        bad = []
        roles = {r.get("role") for r in got}
        for role, words in role_words.items():
            if any(w in text for w in words) and role not in roles:
                bad.append(f"역할 표지({'·'.join(w for w in words if w in text)})가 있는데 {role} 규칙이 없음")
        for r in got:
            bad += _check_rule(r, text, markers, gloss)
        if bad:
            ledger.append({"fragment": fid, "status": "사람 확인", "text": text, "reasons": bad})
            continue
        for k, r in enumerate(got, 1):
            rules.append(dict(r, id=f"{fid}.r{k}", side="guide", evidence={"doc": doc, "fragment": fid, "quote": text}))
        ledger.append({"fragment": fid, "status": "validated", "text": text, "rules": len(got)})
    if answers:
        raise E2EError(f"답표의 조각이 지침 글에 없음: {sorted(answers)}")
    return rules, ledger


# ================================================================ 코드 쪽: 구문 나무

class _Src:
    def __init__(self, rel: str, data: bytes, lang: str):
        self.rel, self.data, self.lang = rel, data, lang
        self.root = (_javaparse if lang == "java" else _jsparse).parse(data).root_node
        self.line = ca._lines(data)

    def text(self, n) -> str:
        return ca._text(self.data, n)

    def span(self, n):
        return self.line(n.start_byte), self.line(max(n.start_byte, n.end_byte - 1))

    def holds(self, n, line) -> bool:
        a, b = self.span(n)
        return a <= line <= b


_FN_TYPES = {"method_declaration", "constructor_declaration", "function_declaration", "function_expression",
             "arrow_function", "method_definition", "function"}
_EXIT = {"return_statement", "throw_statement"}
_LOOPS = {"for_statement", "enhanced_for_statement", "while_statement", "do_statement", "for_in_statement"}
_STR = {"string_literal", "string"}
_NUM = {"decimal_integer_literal", "decimal_floating_point_literal", "number"}
_CMP = {">": ">", ">=": ">=", "<": "<", "<=": "<=", "==": "=", "===": "=", "!=": "!=", "!==": "!="}
_FLIP = {">": "<", ">=": "<=", "<": ">", "<=": ">=", "=": "=", "!=": "!="}


class Unsupported(Exception):
    pass


def _strval(src: _Src, n) -> str:
    return ca._strip_quotes(src.text(n))


def _numval(src: _Src, n):
    t = src.text(n).rstrip("lLdDfF")
    return int(t) if re.fullmatch(r"\d+", t) else float(t)


class Guards:
    """한 함수(메서드) 안에서 어떤 줄의 지배 조건(§9.6 메서드 안)을 IR 조건으로 구한다."""

    def __init__(self, src: _Src, fn, gloss: Glossary, profile: dict):
        self.src, self.fn, self.gloss = src, fn, gloss
        self.getters = set(profile.get("map_getters") or ())
        self.preserving = set(profile.get("value_preserving_calls") or ())
        self.env = self._locals()

    def _locals(self):
        env, seen = {}, {}
        for n in ca._walk(self.fn):
            if n.type == "variable_declarator":
                nm, val = n.child_by_field_name("name"), n.child_by_field_name("value")
                if nm is not None and val is not None:
                    k = self.src.text(nm)
                    seen[k] = seen.get(k, 0) + 1
                    env[k] = val
            elif n.type in ("assignment_expression",):
                left = n.child_by_field_name("left")
                if left is not None and left.type == "identifier":
                    k = self.src.text(left)
                    seen[k] = seen.get(k, 0) + 1
        return {k: v for k, v in env.items() if seen[k] == 1}      # 한 번만 정해지는 지역 변수만 식으로 바꾼다

    # ---- 값의 이름(§9.5): Map 키·데이터셋 열
    def name_of(self, n, depth=0):
        if depth > 8 or n is None:
            return None
        t = n.type
        if t in ("parenthesized_expression", "cast_expression"):
            kids = [c for c in n.named_children if c.type not in ("type_identifier", "integral_type",
                                                                   "generic_type", "floating_point_type")]
            return self.name_of(kids[-1] if kids else None, depth + 1)
        if t == "identifier":
            v = self.env.get(self.src.text(n))
            return self.name_of(v, depth + 1) if v is not None else None
        if t in ("method_invocation", "call_expression"):
            callee, args = self._callee(n)
            if callee is None:
                return None
            last = callee.split(".")[-1]
            if last in self.getters and len(args) == 1 and args[0].type in _STR:
                return _strval(self.src, args[0])
            if callee in self.preserving and len(args) == 1:
                return self.name_of(args[0], depth + 1)
        return None

    def _callee(self, n):
        if n.type == "method_invocation":
            obj, nm = n.child_by_field_name("object"), n.child_by_field_name("name")
            callee = (self.src.text(obj) + "." if obj is not None else "") + self.src.text(nm)
        else:
            f = n.child_by_field_name("function")
            if f is None:
                return None, []
            callee = self.src.text(f)
        al = n.child_by_field_name("arguments")
        return callee, [c for c in (al.named_children if al is not None else []) if c.type != "comment"]

    def _lit(self, n):
        if n is None:
            return None, False
        if n.type in _STR:
            return _strval(self.src, n), True
        if n.type in _NUM:
            return _numval(self.src, n), True
        if n.type == "unary_expression" and self.src.text(n.child_by_field_name("operator")) == "-":
            v, ok = self._lit(n.child_by_field_name("operand") or n.named_children[-1])
            return (-v, True) if ok and isinstance(v, (int, float)) else (None, False)
        return None, False

    def _pred(self, name, op, value):
        tid = self.gloss.term_of(name) if name else None
        if tid is None:
            return None
        return Pred(tid, self.gloss.subject(tid), op, value)

    def _opaque(self, n) -> Atom:
        a, _ = self.src.span(n)
        text = " ".join(self.src.text(n).split())
        return Atom("unknown", text, None, site=f"{self.src.rel}:{a}", side="code")   # 출처 미상: 위치 원자

    # ---- 조건식 → IR
    def cond(self, n, depth=0) -> Cond:
        if depth > 30:
            return self._opaque(n)
        t = n.type
        if t == "parenthesized_expression":
            return self.cond(n.named_children[0], depth + 1)
        if t == "unary_expression" and self.src.text(n.child_by_field_name("operator")) == "!":
            return Not(self.cond(n.child_by_field_name("operand") or n.named_children[-1], depth + 1))
        if t == "true":
            return TRUE
        if t == "false":
            return FALSE
        if t == "identifier" and self.src.text(n) in self.env:
            return self.cond(self.env[self.src.text(n)], depth + 1)
        if t == "binary_expression":
            op = self.src.text(n.child_by_field_name("operator"))
            left, right = n.child_by_field_name("left"), n.child_by_field_name("right")
            if op == "&&":
                return And((self.cond(left, depth + 1), self.cond(right, depth + 1)))
            if op == "||":
                return Or((self.cond(left, depth + 1), self.cond(right, depth + 1)))
            if op in _CMP:
                lv, lok = self._lit(left)
                rv, rok = self._lit(right)
                if rok and not lok:
                    p = self._pred(self.name_of(left), _CMP[op], rv)
                elif lok and not rok:
                    p = self._pred(self.name_of(right), _FLIP[_CMP[op]], lv)
                else:
                    p = None
                if p is not None:
                    return p
        if t in ("method_invocation", "call_expression"):
            callee, args = self._callee(n)
            if callee and callee.split(".")[-1] == "equals" and len(args) == 1:
                obj = n.child_by_field_name("object")
                lv, lok = self._lit(obj)
                rv, rok = self._lit(args[0])
                p = None
                if lok and not rok:
                    p = self._pred(self.name_of(args[0]), "=", lv)
                elif rok and not lok:
                    p = self._pred(self.name_of(obj), "=", rv)
                if p is not None:
                    return p
        return self._opaque(n)

    # ---- 지배 조건
    def at(self, line: int) -> Cond:
        body = self.fn.child_by_field_name("body")
        if body is None:
            raise Unsupported("함수 몸체 없음")
        conds: list = []
        self._block(body, line, conds)
        return conj(*conds)

    def _stmts(self, n):
        if n.type in ("block", "statement_block", "class_body"):
            return [c for c in n.named_children if c.type != "comment"]
        if n.type == "else_clause":
            return self._stmts(n.named_children[0]) if n.named_children else []
        return [n]

    def _exits(self, n) -> bool:
        ss = self._stmts(n)
        return bool(ss) and (ss[-1].type in _EXIT or (ss[-1].type in ("block", "statement_block", "else_clause")
                                                      and self._exits(ss[-1])))

    def _block(self, n, line, conds):
        for s in self._stmts(n):
            if not self.src.holds(s, line):
                if self.src.span(s)[1] < line and s.type == "if_statement":
                    c = s.child_by_field_name("condition")
                    cons, alt = s.child_by_field_name("consequence"), s.child_by_field_name("alternative")
                    ce, ae = self._exits(cons), alt is not None and self._exits(alt)
                    if ce and not ae:
                        conds.append(Not(self.cond(c)))
                    elif ae and not ce:
                        conds.append(self.cond(c))
                    elif ce and ae:
                        conds.append(FALSE)
                continue
            if s.type == "if_statement":
                c = s.child_by_field_name("condition")
                cons, alt = s.child_by_field_name("consequence"), s.child_by_field_name("alternative")
                if self.src.holds(c, line):
                    return
                if self.src.holds(cons, line):
                    conds.append(self.cond(c))
                    return self._block(cons, line, conds)
                if alt is not None and self.src.holds(alt, line):
                    conds.append(Not(self.cond(c)))
                    return self._block(alt, line, conds)
                return
            if s.type in _LOOPS:
                raise Unsupported(f"반복문 안의 호출({self.src.rel}:{line})")
            if s.type in ("block", "statement_block"):
                return self._block(s, line, conds)
            if s.type == "try_statement":
                b = s.child_by_field_name("body")
                if b is not None and self.src.holds(b, line):
                    return self._block(b, line, conds)
                raise Unsupported(f"catch·finally 안의 호출({self.src.rel}:{line})")
            return


# ================================================================ 코드 쪽: SQL

_UPDATE = re.compile(r"^\s*UPDATE\s+([\w$#.]+)(?:\s+\w+)?\s+SET\s+(.*?)(?:\s+WHERE\s+(.*))?\s*$", re.I | re.S)
_INSERT = re.compile(r"^\s*INSERT\s+INTO\s+([\w$#.]+)\s*\((.*?)\)\s*VALUES\s*\((.*)\)\s*$", re.I | re.S)
_SELECT_WHERE = re.compile(r"\bWHERE\s+(.*?)(?:\bGROUP\s+BY\b|\bORDER\s+BY\b|$)", re.I | re.S)
_BIND = re.compile(r"^[#$]\{\s*([\w.]+)[^}]*\}$")


def _split_commas(s: str) -> list:
    """맨 바깥 쉼표로 나눈다(괄호·따옴표 안은 그대로)."""
    out, cur, depth, q = [], [], 0, False
    for ch in s:
        if ch == "'":
            q = not q
        elif not q and ch == "(":
            depth += 1
        elif not q and ch == ")":
            depth -= 1
        elif not q and depth == 0 and ch == ",":
            out.append("".join(cur).strip())
            cur = []
            continue
        cur.append(ch)
    out.append("".join(cur).strip())
    return [x for x in out if x]


def _sql_lit(v: str):
    v = v.strip()
    if v.startswith("'") and v.endswith("'"):
        return v[1:-1].replace("''", "'"), True
    if re.fullmatch(r"-?\d+(?:\.\d+)?", v):
        return (float(v) if "." in v else int(v)), True
    return None, False


class SqlStmt:
    def __init__(self, kind, table, sets, where):
        self.kind, self.table, self.sets, self.where = kind, table, sets, where


def read_statement(xml_text: str, ns_id: str) -> SqlStmt:
    root = ET.fromstring(ca._blank_doctype(xml_text))
    ns = root.get("namespace", "")
    frags = {}
    for el in root:
        if isinstance(el.tag, str) and el.tag.split("}")[-1] == "sql" and el.get("id"):
            frags[f"{ns}.{el.get('id')}" if ns else el.get("id")] = el
    for el in root:
        if not isinstance(el.tag, str):
            continue
        sid = f"{ns}.{el.get('id')}" if ns else el.get("id")
        if sid != ns_id:
            continue
        kind = el.tag.split("}")[-1].lower()
        sql, tests = ca._mybatis_sql(el, frags, ns)
        if tests:
            raise Unsupported(f"동적 SQL 조건({ns_id})")
        sql = " ".join(sql.split())
        if kind == "update":
            m = _UPDATE.match(sql)
            if not m:
                raise Unsupported(f"UPDATE 모양({ns_id})")
            sets = [tuple(x.split("=", 1)) for x in _split_commas(m.group(2))]
            return SqlStmt("update", m.group(1).upper(), [(a.strip(), b.strip()) for a, b in sets], m.group(3) or "")
        if kind == "insert":
            m = _INSERT.match(sql)
            if not m:
                raise Unsupported(f"INSERT 모양({ns_id})")
            cols = [c.strip() for c in m.group(2).split(",")]
            vals = _split_commas(m.group(3))
            if len(cols) != len(vals):
                raise Unsupported(f"INSERT 열·값 수({ns_id})")
            return SqlStmt("insert", m.group(1).upper(), list(zip(cols, [v.strip() for v in vals])), "")
        m = _SELECT_WHERE.search(sql)
        return SqlStmt(kind, "", [], m.group(1) if m else "")
    raise E2EError(f"매퍼 문장 {ns_id} 없음")


def _split_and(where: str) -> list:
    if not where.strip():
        return []
    joins: list = []
    parts = ca._split_top(where, ("AND", "OR"), joins)
    if any(j.upper() == "OR" for j in joins):
        return [where]
    return [p.strip() for p in parts]


def sql_guard(where: str, gloss: Glossary, keys: set, site: str):
    """WHERE → (경로 조건, 행 선택 키 목록). 신청자 키 열 = 바인드 변수는 행 선택(본인 행)이다(§9.6 술어 주체)."""
    cols = {}
    for k, tid in gloss.by_name.items():
        cols[k] = (tid, gloss.subject(tid))
    res = _NormResolver(cols, site)
    conds, rowsel = [], []
    for part in _split_and(where):
        m = re.fullmatch(r"([\w.]+)\s*=\s*([#$]\{[^}]*\}|:\w+)|([#$]\{[^}]*\}|:\w+)\s*=\s*([\w.]+)", part.strip())
        col = (m.group(1) or m.group(4)) if m else None
        if col and norm_name(col.split(".")[-1]) in keys:
            rowsel.append(col.split(".")[-1].upper())
            continue
        conds.append(sql3.filter_cond(part, res))
    return conj(*conds), rowsel


class _NormResolver(sql3.Resolver):
    def __init__(self, cols, site):
        super().__init__(site=site)
        self.cols = cols

    def operand(self, text):
        v = self.cols.get(norm_name(text.split(".")[-1]))
        return ("term",) + v if v else None


# ================================================================ 코드 쪽: 진입점과 경로

def _events(xml_text: str, ui: dict):
    """화면 파일의 이벤트 바인딩 → [(컨트롤 ID, 이벤트, 처리 함수)]. 태그·속성 이름은 프로필 값."""
    tag, nm, hd, cid = ui["event_tag"], ui["event_name_attr"], ui["handler_attr"], ui.get("control_id_attr", "id")
    out = []
    root = ET.fromstring(ca._blank_doctype(xml_text))
    parent = {c: p for p in root.iter() for c in p}
    for el in root.iter():
        if isinstance(el.tag, str) and el.tag.split("}")[-1] == tag and el.get(hd):
            owner = parent.get(el)
            ctl = owner.get(cid) if owner is not None else None
            if ctl is None and owner is not None and isinstance(owner.tag, str):
                ctl = owner.tag.split("}")[-1]
            out.append((ctl or "screen", el.get(nm, ""), el.get(hd)))
    return out


def _find_fn(src: _Src, name: str, line: int | None = None):
    for n in ca._walk(src.root):
        if n.type not in _FN_TYPES:
            continue
        nm = n.child_by_field_name("name")
        if nm is not None and src.text(nm) == name and (line is None or src.span(n)[0] <= line <= src.span(n)[1]):
            return n
    return None


class CodeSide:
    def __init__(self, code: dict, gloss: Glossary, profile: dict, cfg: dict | None = None):
        self.code, self.gloss, self.profile = code, gloss, profile
        self.cfg = dict({"max_depth": 12, "max_paths": 200}, **(cfg or {}))
        self.keys = {norm_name(k) for k in (profile.get("row_binding") or {}).get("applicant_keys", ())}
        self.stats = {"entries": 0, "paths": 0, "effects": 0, "unresolved_paths": 0, "truncated": 0,
                      "reads_unmodeled": 0, "opaque": 0, "unresolved": []}
        self.files = {k: (v.encode("utf-8") if isinstance(v, str) else v) for k, v in code["files"].items()}
        self._srcs: dict = {}

    def src(self, rel):
        if rel not in self._srcs:
            lang = "java" if rel.endswith(".java") else "js"
            self._srcs[rel] = _Src(rel, self.files[rel], lang)
        return self._srcs[rel]

    def graph(self):
        with tempfile.TemporaryDirectory() as d:
            res = {}
            for rel, data in self.files.items():
                p = Path(d) / rel
                p.parent.mkdir(parents=True, exist_ok=True)
                p.write_bytes(data)
                res[rel] = ca.scan_file(p, rel)
            ca.expand_includes(res)
            # DAO 호출은 이름이 아니라 학습·사람이 확인한 래퍼(사례 프로필 mybatis)로 정한다(§9.4)
            from .. import platform
            prof = platform.load()
            prof["mybatis"] = dict(prof.get("mybatis") or {}) | dict(self.profile.get("mybatis") or {})
            g, _ = ca.link(res, prof)
        return g

    def guard(self, node_id: str, line: int, g) -> Cond:
        n = g["nodes"][node_id]
        src = self.src(n["file"])
        name = node_id.split("#")[-1] if node_id.startswith("js:") else node_id.split(".")[-1]
        fn = _find_fn(src, name, n.get("line"))
        if fn is None:
            raise Unsupported(f"함수 {node_id}를 찾지 못함")
        return Guards(src, fn, self.gloss, self.profile).at(line)

    def paths(self):
        """진입점마다 효과 지점까지의 경로: [(진입점 ID, 화면 파일, 경로 조건, SQL 문장 노드)]."""
        g = self.graph()
        out_edges: dict = {}
        for e in g["edges"]:
            out_edges.setdefault(e["from"], []).append(e)
        ui = self.profile["ui"]
        found = []
        for rel, data in self.files.items():
            if not rel.endswith(ui.get("screen_ext", ".clx")):
                continue
            app = rel.rsplit(".", 1)[0]
            scripts = [e["to"] for e in out_edges.get(f"screen:{rel}", []) if e["via"] == "screen_script"]
            for ctl, ev, handler in _events(data.decode("utf-8"), ui):
                fn = next((f"{s}#{handler}" for s in scripts if f"{s}#{handler}" in g["nodes"]), None)
                if fn is None:
                    self.stats["unresolved"].append(f"처리 함수 {handler} 없음({rel})")
                    continue
                self.stats["entries"] += 1
                entry = f"event:{app}#{ctl}.{ev}"
                self._walk(g, out_edges, entry, rel, fn, [], 0, found, set())
        return found

    def _walk(self, g, out_edges, entry, screen, node, conds, depth, found, seen):
        if depth > self.cfg["max_depth"] or len(found) >= self.cfg["max_paths"]:
            self.stats["truncated"] += 1
            return
        if node.startswith("sql:"):
            found.append((entry, screen, list(conds), node))
            return
        for e in out_edges.get(node, []):
            via = e["via"]
            if via in ("submission_id", "call", "dao_call") and "line" in e:
                if via == "submission_id" and not node.startswith("js:"):
                    continue
                try:
                    c = self.guard(node, e["line"], g)
                except Unsupported as x:
                    self.stats["unresolved_paths"] += 1
                    self.stats["unresolved"].append(str(x))
                    continue
                nxt = e["to"]
            elif via in ("action", "mapping"):
                c, nxt = TRUE, e["to"]
            else:
                continue
            key = (nxt, e.get("line"))
            if key in seen:
                continue
            self._walk(g, out_edges, entry, screen, nxt, conds + [c], depth + 1, found, seen | {key})

    def build(self):
        """경로 → 코드 규칙·상태 쓰기 경로·상태 읽기."""
        t0 = time.perf_counter()
        menu = self.profile.get("menu") or {}
        raw = []
        for entry, screen, conds, node in self.paths():
            ns_id = node[4:]
            stmt = None
            for rel, data in self.files.items():
                if rel.endswith(".xml") and (f'namespace="{ns_id.rsplit(".", 1)[0]}"'.encode() in data):
                    stmt = read_statement(data.decode("utf-8"), ns_id)
                    break
            if stmt is None:
                self.stats["unresolved"].append(f"매퍼 {ns_id} 파일 없음")
                continue
            if stmt.kind not in ("update", "insert"):
                self.stats["reads_unmodeled"] += 1       # 읽은 값이 자바 변수로 가는 흐름은 M4
                continue
            where, rowsel = sql_guard(stmt.where, self.gloss, self.keys, f"sql:{ns_id}")
            guard = conj(*conds, where)
            ctx = menu.get(screen)
            if ctx is None:
                self.stats["unresolved"].append(f"화면 {screen}의 메뉴 맥락 없음")
                continue
            for col, val in stmt.sets:
                tid = self.gloss.term_of(col)
                v, ok = _sql_lit(val)
                if tid is None or not ok:
                    continue
                raw.append({"entry": entry, "ctx": ctx, "col": col.upper(), "term": tid, "value": v,
                            "guard": guard, "rowsel": rowsel})
                self.stats["effects"] += 1
            self.stats["paths"] += 1
        # 상태 열: 쓰기가 있고 다른 경로의 조건이 읽는 용어(§9.2 상태 컬럼 탐지의 최소판)
        written = {(r["term"]): r["col"] for r in raw}
        reads, read_keys = [], set()
        for r in raw:
            for p in _preds(r["guard"]):
                if p.term in written and p.term != r["term"]:
                    k = canon_json(cond_to_json(p))
                    if k not in read_keys:
                        read_keys.add(k)
                        reads.append({"id": f"R{len(reads) + 1}", "column": written[p.term], "op": p.op,
                                      "term": p.term, "pred": cond_to_json(p),
                                      "value": list(p.value) if isinstance(p.value, tuple) else p.value})
        state_terms = {r["term"] for r in reads}
        rules, paths = [], []
        for i, r in enumerate(raw, 1):
            when = cond_to_json(r["guard"])
            ctxj = dict(r["ctx"])
            rules.append({"id": f"code.{i}", "side": "code", "kind": "ELIGIBILITY", "role": "GRANT", "when": when,
                          "then": [{"type": "decide", "term": r["term"], "value": r["value"]}], "context": ctxj,
                          "entry": r["entry"]})
            if r["term"] in state_terms:
                paths.append({"id": f"W{i}", "column": r["col"], "values": [r["value"]], "cond": when,
                              "context": ctxj, "effect": {"term": r["term"], "value": r["value"]}})
        self.stats["opaque"] = sum(1 for r in rules for _ in _atoms(cond_from_json(r["when"])))
        self.stats["synthesis_ms"] = round((time.perf_counter() - t0) * 1000, 1)
        return rules, paths, reads


def _atoms(c):
    if isinstance(c, Atom):
        yield c
    for x in getattr(c, "items", ()) or ():
        yield from _atoms(x)
    if hasattr(c, "item"):
        yield from _atoms(c.item)


# ================================================================ 묶기

def build(data: dict) -> tuple[dict, dict]:
    """e2e 입력 → (IR 묶음, 측정·장부)."""
    if data.get("format") != FORMAT:
        raise E2EError(f"형식이 {FORMAT}이 아님")
    gloss = Glossary(data["glossary"])
    profile = data["profile"]
    grules, ledger = guide_rules(data["guide"], gloss, profile.get("guide_markers") or {})
    cs = CodeSide(data["code"], gloss, profile, data.get("limits"))
    crules, paths, reads = cs.build()
    pairs = []
    for a in data.get("alignment") or ():
        ps = [p["id"] for p in paths if p["effect"] == a["code"]]
        pairs.append({"guide": a["guide"], "code": dict(a["code"], paths=ps)})
    for p in paths:
        p.pop("effect")
    bundle = {"format": "ir-case-1", "terms": gloss.ir_terms(), "rules": grules + crules, "paths": paths,
              "reads": reads, "pairs": pairs}
    return bundle, {"guide_ledger": ledger, "code": cs.stats}


def run(data):
    if isinstance(data, list):
        return [run(x) for x in data]
    bundle, _ = build(data)
    return pipeline.run(bundle)


__all__ = ["FORMAT", "E2EError", "Glossary", "guide_rules", "Guards", "CodeSide", "read_statement", "sql_guard",
           "build", "run", "norm_name"]
