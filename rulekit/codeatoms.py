"""Stage 2 ledger: every decision point in the source, and the call graph between programs.

Deterministic. Qwen does not read files to find conditions; it reads the atoms this module collects.

Atom kinds
  compare            a comparison (<, <=, >, >=, ==, !=, ===, !==, .equals("X")) anywhere in Java/JS
  case               a switch case label
  compute            an assignment whose value is arithmetic (+ - * / %)
  sql_predicate      a predicate of WHERE/ON/HAVING in a MyBatis statement
  sql_case           CASE/DECODE/NVL in a MyBatis statement
  dynamic_condition  <if test="..."> / <when test="..."> in a MyBatis statement
Each atom says whether it is technical (null/empty checks, logging, loop counters, ...) and why.
Technical atoms are counted, kept, and not given to Qwen.

Graph nodes
  java:<Class>.<method>   js:<file>#<function>   sql:<namespace>.<id>   url:<path>
  sub:<submission id>     screen:<clx file>      batch:<Class>.<method>
Edges are calls, submissions, URL mappings and mapper statement IDs written as strings.
A call whose receiver type is unknown is linked by method name to every method of that name and
marked by_name (an over-approximation; counted in the scan summary).
"""
from __future__ import annotations

import fnmatch
import os
import re
import xml.etree.ElementTree as ET
from bisect import bisect_right
from pathlib import Path

from . import store
from ._vendor import _javaparse, _jsparse

PARSER_VERSION = "atoms-3"
DEFAULT_INCLUDE = ["*.java", "*.js", "*.clx", "*.xml"]
DEFAULT_EXCLUDE = ["*/node_modules/*", "*/.git/*", "*/target/*", "*/build/*", "*/test/*", "*/tests/*", "*.min.js",
                   # third-party script libraries copied into web folders: not the audited business code
                   "*/ckeditor/*", "*/codemirror/*", "*jquery*", "*/bootstrap/*", "*/lodash*", "*/moment*"]
REL_OPS = {"<", "<=", ">", ">=", "==", "!=", "===", "!=="}
ARITH_OPS = {"+", "-", "*", "/", "%"}
MAPPING_ANNOTATIONS = {"RequestMapping", "GetMapping", "PostMapping", "PutMapping", "DeleteMapping", "PatchMapping"}

_TECH_PATTERNS = [
    (re.compile(r"(^|\W)null(\W|$)"), "null 확인"),
    (re.compile(r"\b(isEmpty|isBlank|isNotEmpty|isNotBlank|hasText|hasLength)\s*\("), "빈 값 확인"),
    (re.compile(r"\.(size|length)\s*\(?\)?\s*(==|!=|>|<|>=|<=|===|!==)\s*0\b|\b0\s*(==|!=|<|>|<=|>=)\s*\S+\.(size|length)"), "건수 0 확인"),
    (re.compile(r"\b(isDebugEnabled|isInfoEnabled|isTraceEnabled|log\.|logger\.)"), "로그"),
    (re.compile(r"\binstanceof\b|\btypeof\b"), "형식 확인"),
    (re.compile(r"\bundefined\b"), "정의 여부 확인"),
]
_MAPPER_ID = re.compile(r"^[A-Za-z_][\w]*(\.[A-Za-z_][\w]*)+$")
_URL = re.compile(r"^/[\w\-./{}]*$|^[\w\-./]+\.(do|action|json|ajax)$")


def _lines(src: bytes):
    starts, at = [0], src.find(b"\n")
    while at != -1:
        starts.append(at + 1)
        at = src.find(b"\n", at + 1)
    return lambda off: bisect_right(starts, off)


def _text(src: bytes, n) -> str:
    return src[n.start_byte:n.end_byte].decode("utf-8", "replace")


def _walk(n):
    stack = [n]
    while stack:
        x = stack.pop()
        yield x
        stack.extend(reversed(x.children))


def technical_reason(text: str, loop_vars=()) -> str | None:
    for rx, why in _TECH_PATTERNS:
        if rx.search(text):
            return why
    for v in loop_vars:
        if re.match(rf"^\s*{re.escape(v)}\s*(<|<=|>|>=|!=)", text):
            return "반복 변수"
    return None


def _strip_quotes(s: str) -> str:
    return s[1:-1] if len(s) >= 2 and s[0] in "\"'`" and s[-1] == s[0] else s


# ------------------------------------------------------------------ Java
def scan_java(src: bytes, rel: str) -> dict:
    tree = _javaparse.parse(src)
    line = _lines(src)
    out = {"methods": [], "atoms": [], "calls": [], "strings": [], "classes": []}
    root = tree.root_node

    def ann_info(mods):
        names, urls = [], []
        if mods is None:
            return names, urls
        for a in mods.named_children:
            if a.type not in ("annotation", "marker_annotation"):
                continue
            nm = a.child_by_field_name("name")
            nm = _text(src, nm).split(".")[-1] if nm else ""
            names.append(nm)
            if nm in MAPPING_ANNOTATIONS:
                args = a.child_by_field_name("arguments")
                if args is not None:
                    for s in _walk(args):
                        if s.type == "string_literal":
                            p = s.parent
                            key = p.child_by_field_name("key") if p is not None and p.type == "element_value_pair" else None
                            if key is None or _text(src, key) in ("value", "path"):
                                urls.append(_strip_quotes(_text(src, s)))
        return names, urls

    for cls in _walk(root):
        if cls.type not in ("class_declaration", "interface_declaration", "enum_declaration"):
            continue
        cname = _text(src, cls.child_by_field_name("name"))
        mods = next((c for c in cls.children if c.type == "modifiers"), None)
        _, class_urls = ann_info(mods)
        supers = []
        for c in cls.children:
            if c.type in ("superclass", "super_interfaces", "extends_interfaces"):
                supers += [_text(src, t).split("<")[0] for t in _walk(c) if t.type == "type_identifier"]
        fields = {}
        body = cls.child_by_field_name("body")
        if body is None:
            continue
        for fd in body.named_children:
            if fd.type == "field_declaration":
                t = fd.child_by_field_name("type")
                for d in fd.children_by_field_name("declarator"):
                    fields[_text(src, d.child_by_field_name("name"))] = _text(src, t).split("<")[0] if t else ""
        out["classes"].append({"name": cname, "kind": cls.type.split("_")[0], "supers": supers,
                               "fields": fields, "file": rel})
        for m in body.named_children:
            if m.type not in ("method_declaration", "constructor_declaration"):
                continue
            mname = _text(src, m.child_by_field_name("name"))
            mid = f"java:{cname}.{mname}"
            mmods = next((c for c in m.children if c.type == "modifiers"), None)
            anns, murls = ann_info(mmods)
            urls = []
            for cu in class_urls or [""]:
                for mu in murls:
                    urls.append(("/" + cu.strip("/") + "/" + mu.strip("/")).replace("//", "/") if cu else mu)
            locals_ = dict(fields)
            params = m.child_by_field_name("parameters")
            if params is not None:
                for p in params.named_children:
                    if p.type == "formal_parameter":
                        locals_[_text(src, p.child_by_field_name("name"))] = _text(src, p.child_by_field_name("type")).split("<")[0]
            static = mmods is not None and "static" in _text(src, mmods).split()
            batch = (mname == "main" and static) or "Scheduled" in anns or (
                mname == "execute" and any(s.endswith(("Tasklet", "Job")) for s in supers))
            out["methods"].append({"id": mid, "class": cname, "name": mname, "file": rel,
                                   "line": line(m.start_byte), "urls": urls, "batch": bool(batch)})
            mbody = m.child_by_field_name("body")
            if mbody is None:
                continue
            loop_vars = []
            for n in _walk(mbody):
                if n.type == "local_variable_declaration":
                    t = n.child_by_field_name("type")
                    for d in n.children_by_field_name("declarator"):
                        locals_[_text(src, d.child_by_field_name("name"))] = _text(src, t).split("<")[0] if t else ""
                if n.type == "catch_formal_parameter":
                    nm = n.child_by_field_name("name")
                    ct = next((x for x in n.named_children if x.type == "catch_type"), None)
                    if nm is not None:
                        locals_[_text(src, nm)] = _text(src, ct).split("|")[0].strip() if ct is not None else "Exception"
                if n.type == "enhanced_for_statement":
                    nm, t = n.child_by_field_name("name"), n.child_by_field_name("type")
                    if nm is not None:
                        locals_[_text(src, nm)] = _text(src, t).split("<")[0] if t is not None else ""
                if n.type == "for_statement":
                    init = n.child_by_field_name("init")
                    if init is not None:
                        loop_vars += [_text(src, d.child_by_field_name("name")) for d in _walk(init) if d.type == "variable_declarator"]
            for n in _walk(mbody):
                if n.type == "method_invocation":
                    name = _text(src, n.child_by_field_name("name"))
                    obj = n.child_by_field_name("object")
                    recv = _text(src, obj) if obj is not None else ""
                    if not recv or recv == "this":
                        rtype = cname
                    elif recv == "super":
                        rtype = supers[0] if supers else ""
                    else:
                        rtype = locals_.get(recv.replace("this.", ""), "")
                    out["calls"].append({"from": mid, "name": name, "receiver": recv, "receiver_type": rtype,
                                         "line": line(n.start_byte)})
                    if name == "equals":
                        _java_equals(src, n, mid, rel, line, out, loop_vars)
                elif n.type == "string_literal":
                    out["strings"].append({"from": mid, "value": _strip_quotes(_text(src, n)), "line": line(n.start_byte)})
                elif n.type == "binary_expression":
                    op = _op(src, n)
                    if op in REL_OPS:
                        _atom(out, src, n, mid, rel, line, "compare", op, loop_vars)
                elif n.type == "switch_label":
                    for v in n.named_children:
                        _atom(out, src, v, mid, rel, line, "case", "==", loop_vars, context="switch")
                elif n.type in ("assignment_expression", "variable_declarator"):
                    val = n.child_by_field_name("right" if n.type == "assignment_expression" else "value")
                    if val is not None and val.type == "binary_expression" and _op(src, val) in ARITH_OPS:
                        _atom(out, src, n, mid, rel, line, "compute", "=", loop_vars, context="assign")
    return out


def _op(src, n) -> str:
    o = n.child_by_field_name("operator")
    if o is not None:
        return _text(src, o)
    for c in n.children:
        if not c.is_named:
            return _text(src, c)
    return ""


def _context(n) -> str:
    p = n.parent
    while p is not None:
        t = p.type
        if t in ("if_statement", "while_statement", "do_statement"):
            return t.split("_")[0]
        if t in ("ternary_expression",):
            return "ternary"
        if t in ("return_statement",):
            return "return"
        if t in ("local_variable_declaration", "variable_declarator", "assignment_expression", "lexical_declaration",
                 "variable_declaration"):
            return "assign"
        if t in ("argument_list", "arguments"):
            return "argument"
        if t in ("binary_expression", "parenthesized_expression", "unary_expression"):
            p = p.parent
            continue
        return "other"
    return "other"


def _identifiers(src, n) -> list[str]:
    ids = []
    for x in _walk(n):
        if x.type in ("identifier", "property_identifier", "field_identifier"):
            ids.append(_text(src, x))
    seen, out = set(), []
    for i in ids:
        if i not in seen:
            seen.add(i)
            out.append(i)
    return out


def _literals(src, n) -> list[str]:
    lits = []
    for x in _walk(n):
        if x.type in ("decimal_integer_literal", "decimal_floating_point_literal", "hex_integer_literal", "number"):
            lits.append(_text(src, x))
        elif x.type in ("string_literal", "string"):
            lits.append(_strip_quotes(_text(src, x)))
        elif x.type in ("true", "false"):
            lits.append(x.type)
    return lits


def _atom(out, src, n, mid, rel, line, kind, op, loop_vars, context=None):
    text = re.sub(r"\s+", " ", _text(src, n)).strip()
    ln = line(n.start_byte)
    atom = {"id": f"{rel}:{ln}:{n.start_byte}", "file": rel, "line": ln, "owner": mid, "kind": kind,
            "op": op, "text": text, "context": context or _context(n),
            "identifiers": _identifiers(src, n), "literals": _literals(src, n)}
    if kind == "compare":
        left, right = n.child_by_field_name("left"), n.child_by_field_name("right")
        if left is not None and right is not None:
            atom["left"] = re.sub(r"\s+", " ", _text(src, left))
            atom["right"] = re.sub(r"\s+", " ", _text(src, right))
    why = technical_reason(text, loop_vars)
    atom["technical"] = bool(why)
    if why:
        atom["technical_reason"] = why
    out["atoms"].append(atom)


def _java_equals(src, n, mid, rel, line, out, loop_vars):
    obj, args = n.child_by_field_name("object"), n.child_by_field_name("arguments")
    if obj is None or args is None or not args.named_children:
        return
    a, b = obj, args.named_children[0]
    _atom(out, src, n, mid, rel, line, "compare", "==", loop_vars)
    out["atoms"][-1]["left"] = re.sub(r"\s+", " ", _text(src, a))
    out["atoms"][-1]["right"] = re.sub(r"\s+", " ", _text(src, b))


# ------------------------------------------------------------------ JavaScript (eXBuilder6 scripts)
def scan_js(src: bytes, rel: str) -> dict:
    tree = _jsparse.parse(src)
    line = _lines(src)
    out = {"methods": [], "atoms": [], "calls": [], "strings": [], "submissions": []}
    file_owner = f"js:{rel}"
    out["methods"].append({"id": file_owner, "class": rel, "name": "(file)", "file": rel, "line": 1, "urls": [],
                           "batch": False})

    def owner_of(n):
        p = n.parent
        while p is not None:
            if p.type in ("function_declaration", "method_definition"):
                return f"js:{rel}#{_text(src, p.child_by_field_name('name'))}"
            if p.type in ("function_expression", "arrow_function", "function"):
                q = p.parent
                if q is not None and q.type == "pair":
                    return f"js:{rel}#{_strip_quotes(_text(src, q.child_by_field_name('key')))}"
                if q is not None and q.type == "variable_declarator":
                    return f"js:{rel}#{_text(src, q.child_by_field_name('name'))}"
                if q is not None and q.type == "assignment_expression":
                    return f"js:{rel}#{_text(src, q.child_by_field_name('left')).split('.')[-1]}"
            p = p.parent
        return file_owner

    seen_owner = {file_owner}
    root = tree.root_node
    for n in _walk(root):
        own = None
        if n.type in ("function_declaration", "method_definition") or (
                n.type in ("function_expression", "arrow_function", "function") and n.parent is not None
                and n.parent.type in ("pair", "variable_declarator", "assignment_expression")):
            own = owner_of(n.children[0]) if n.children else None
            if n.type in ("function_declaration", "method_definition"):
                own = f"js:{rel}#{_text(src, n.child_by_field_name('name'))}"
            if own and own not in seen_owner:
                seen_owner.add(own)
                out["methods"].append({"id": own, "class": rel, "name": own.split("#", 1)[1], "file": rel,
                                       "line": line(n.start_byte), "urls": [], "batch": False})
        if n.type == "call_expression":
            fn = n.child_by_field_name("function")
            name = _text(src, fn).split(".")[-1] if fn is not None else ""
            recv = _text(src, fn.child_by_field_name("object")) if fn is not None and fn.type == "member_expression" else ""
            out["calls"].append({"from": owner_of(n), "name": name, "receiver": recv, "receiver_type": "",
                                 "line": line(n.start_byte)})
        elif n.type == "new_expression":
            ctor = n.child_by_field_name("constructor")
            args = n.child_by_field_name("arguments")
            if ctor is not None and _text(src, ctor).endswith("Submission") and args is not None and args.named_children:
                out["submissions"].append({"id": _strip_quotes(_text(src, args.named_children[0])), "action": None})
        elif n.type == "string":
            out["strings"].append({"from": owner_of(n), "value": _strip_quotes(_text(src, n)), "line": line(n.start_byte)})
        elif n.type == "binary_expression":
            op = _op(src, n)
            if op in REL_OPS:
                _atom(out, src, n, owner_of(n), rel, line, "compare", op, ())
        elif n.type == "switch_case":
            v = n.child_by_field_name("value")
            if v is not None:
                _atom(out, src, v, owner_of(n), rel, line, "case", "==", (), context="switch")
        elif n.type in ("assignment_expression", "variable_declarator"):
            val = n.child_by_field_name("right" if n.type == "assignment_expression" else "value")
            if val is not None and val.type == "binary_expression" and _op(src, val) in ARITH_OPS:
                _atom(out, src, n, owner_of(n), rel, line, "compute", "=", (), context="assign")
            if n.type == "assignment_expression":
                left = _text(src, n.child_by_field_name("left"))
                if left.endswith(".action") and val is not None and val.type == "string":
                    out["submissions"].append({"id": None, "action": _strip_quotes(_text(src, val)),
                                               "var": left.rsplit(".", 1)[0]})
    return out


# ------------------------------------------------------------------ XML: MyBatis mappers, eXBuilder6 .clx
_SQL_TABLE = re.compile(r"\b(?:FROM|JOIN|UPDATE|INTO|MERGE\s+INTO|USING)\s+([A-Za-z_][\w$#]*(?:\.[A-Za-z_][\w$#]*)?)", re.I)
_SQL_KEYWORDS = set("""SELECT FROM WHERE AND OR NOT IN IS NULL JOIN LEFT RIGHT INNER OUTER FULL ON AS BY GROUP ORDER
HAVING UNION ALL DISTINCT CASE WHEN THEN ELSE END INSERT INTO VALUES UPDATE SET DELETE MERGE USING MATCHED EXISTS
BETWEEN LIKE ASC DESC NVL NVL2 DECODE TO_CHAR TO_DATE TO_NUMBER SUBSTR TRIM SYSDATE COUNT SUM MAX MIN AVG ROWNUM
WITH OVER PARTITION ROW_NUMBER COALESCE LPAD RPAD ROUND TRUNC FLOOR CEIL ABS MOD LENGTH UPPER LOWER INSTR REPLACE
ADD_MONTHS MONTHS_BETWEEN LAST_DAY DUAL TRUE FALSE""".split())


def _mybatis_sql(el) -> tuple[str, list[str]]:
    """SQL text of a statement with dynamic tags flattened; the test expressions separately."""
    tests = []
    parts = [el.text or ""]
    for c in el:
        tag = c.tag.split("}")[-1] if isinstance(c.tag, str) else ""
        if tag in ("if", "when") and c.get("test"):
            tests.append(c.get("test"))
        inner, t2 = _mybatis_sql(c)
        tests += t2
        if tag == "include":
            inner = f" /*include {c.get('refid')}*/ "
        parts.append(inner)
        parts.append(c.tail or "")
    return "".join(parts), tests


def _split_top(expr: str, words=("AND", "OR")) -> list[str]:
    out, depth, cur, i = [], 0, [], 0
    toks = re.split(r"(\(|\)|'(?:[^']|'')*'|\s+)", expr)
    for t in toks:
        if t is None or t == "":
            continue
        if t == "(":
            depth += 1
        elif t == ")":
            depth -= 1
        if depth == 0 and t.strip().upper() in words:
            out.append("".join(cur).strip())
            cur = []
            continue
        cur.append(t)
    out.append("".join(cur).strip())
    return [x for x in out if x]


def _clauses(sql: str) -> list[str]:
    """Predicate texts of WHERE / ON / HAVING clauses (top level of each clause)."""
    preds = []
    rx = re.compile(r"\b(WHERE|ON|HAVING)\b(.*?)(?=\bGROUP\s+BY\b|\bORDER\s+BY\b|\bHAVING\b|\bUNION\b|\b(?:LEFT|RIGHT|INNER|FULL|CROSS)?\s*JOIN\b|\bWHERE\b|\)\s*$|$)", re.I | re.S)
    for m in rx.finditer(sql):
        body = m.group(2)
        for p in _split_top(body):
            p = re.sub(r"\s+", " ", p).strip()
            if p and p.upper() not in ("1=1",) and re.search(r"[<>=!]|\bIN\b|\bLIKE\b|\bBETWEEN\b|\bIS\b|\bEXISTS\b", p, re.I):
                preds.append(p)
    return preds


def sql_facts(sql: str) -> dict:
    tables = sorted({t.upper() for t in _SQL_TABLE.findall(sql)} - {"DUAL"})
    cols = set()
    for m in re.finditer(r"\b([A-Za-z_][\w$#]*)\.([A-Za-z_][\w$#]*)\b", sql):
        cols.add(m.group(2).upper())
    for m in re.finditer(r"\b([A-Z][A-Z0-9_$#]{2,})\b", sql):
        w = m.group(1)
        if w not in _SQL_KEYWORDS and w not in tables and "_" in w:
            cols.add(w)
    binds = sorted(set(re.findall(r"[#$]\{\s*([\w.]+)", sql)))
    return {"tables": tables, "columns": sorted(cols), "binds": binds}


def scan_xml(src: bytes, rel: str) -> dict | None:
    out = {"methods": [], "atoms": [], "calls": [], "strings": [], "submissions": [], "statements": [], "screen": None}
    text = src.decode("utf-8", "replace")
    text = re.sub(r"<!DOCTYPE[^>]*>", "", text, count=1)
    try:
        root = ET.fromstring(text)
    except ET.ParseError as e:
        return {"error": f"XML 해석 실패: {e}"} | out
    tag = root.tag.split("}")[-1]
    line_of = _lines(src)
    if tag == "mapper":
        ns = root.get("namespace", "")
        for el in root:
            st = el.tag.split("}")[-1] if isinstance(el.tag, str) else ""
            if st not in ("select", "insert", "update", "delete", "sql"):
                continue
            sid = el.get("id", "")
            node = f"sql:{ns}.{sid}" if ns else f"sql:{sid}"
            sql, tests = _mybatis_sql(el)
            facts = sql_facts(sql)
            pos = text.find(f'id="{sid}"')
            ln = line_of(len(text[:pos].encode("utf-8"))) if pos >= 0 else 1
            writes = sorted({t.upper() for t in re.findall(r"\b(?:UPDATE|INTO|MERGE\s+INTO)\s+([A-Za-z_][\w$#]*)", sql, re.I)})
            out["statements"].append({"id": node, "kind": st, "file": rel, "line": ln, "tables": facts["tables"],
                                      "writes": writes, "columns": facts["columns"], "binds": facts["binds"],
                                      "includes": re.findall(r"/\*include ([\w.]+)\*/", sql)})
            for i, p in enumerate(_clauses(sql)):
                _sql_atom(out, rel, ln, node, "sql_predicate", p, i)
            for i, m in enumerate(re.finditer(r"\bCASE\b.*?\bEND\b|\b(?:DECODE|NVL2?|COALESCE)\s*\([^()]*(?:\([^()]*\)[^()]*)*\)", sql, re.I | re.S)):
                _sql_atom(out, rel, ln, node, "sql_case", m.group(0), 100 + i)
            for i, t in enumerate(tests):
                _sql_atom(out, rel, ln, node, "dynamic_condition", t, 200 + i)
        return out
    if tag == "screen" or rel.lower().endswith(".clx"):
        out["screen"] = f"screen:{rel}"
        for el in root.iter():
            et = el.tag.split("}")[-1] if isinstance(el.tag, str) else ""
            if et.lower() == "submission" and el.get("id"):
                out["submissions"].append({"id": el.get("id"), "action": el.get("action")})
        return out
    return None


def _sql_atom(out, rel, ln, node, kind, text, n):
    t = re.sub(r"\s+", " ", text).strip()
    m = re.search(r"(<=|>=|<>|!=|=|<|>|\bIN\b|\bLIKE\b|\bBETWEEN\b|\bIS\s+NOT\b|\bIS\b)", t, re.I)
    facts = sql_facts(t)
    atom = {"id": f"{rel}:{ln}:{node.split(':', 1)[1]}#{n}", "file": rel, "line": ln, "owner": node, "kind": kind,
            "op": m.group(1).upper() if m else "", "text": t, "context": kind,
            "identifiers": facts["columns"] + facts["binds"],
            "literals": [a or b for a, b in re.findall(r"'([^']*)'|(?<![\w.])(\d+(?:\.\d+)?)\b", t)],
            "binds": facts["binds"]}
    why = technical_reason(t) if kind == "dynamic_condition" else _sql_key_reason(t)
    if why:
        atom["technical"], atom["technical_reason"] = True, why
    else:
        atom["technical"] = False
    out["atoms"].append(atom)


_SQL_JOIN = re.compile(r"^(?:\w+\.)?(\w+)\s*=\s*(?:\w+\.)?(\w+)$")
_SQL_KEY = re.compile(r"^(?:\w+\.)?(\w+_(?:ID|NO|SN|SEQ|KEY))\s*=\s*[#$]\{\s*\w+\s*\}$", re.I)


def _sql_key_reason(t: str) -> str | None:
    """Join on the same column and lookup by an identifier column carry no business condition."""
    m = _SQL_JOIN.match(t)
    if m and m.group(1).upper() == m.group(2).upper():
        return "같은 컬럼 조인"
    if _SQL_KEY.match(t):
        return "식별자 조회 조건"
    return None


# ------------------------------------------------------------------ scan with cache
def _included(rel: str, include, exclude) -> bool:
    r = "/" + rel.replace(os.sep, "/")
    return any(fnmatch.fnmatch(r, "*" + p if not p.startswith("*") else p) for p in include) and not any(
        fnmatch.fnmatch(r, p) for p in exclude)


def scan_file(path: Path, rel: str) -> dict:
    src = path.read_bytes()
    low = rel.lower()
    try:
        if low.endswith(".java"):
            r = scan_java(src, rel)
        elif low.endswith(".js"):
            r = scan_js(src, rel)
        elif low.endswith((".xml", ".clx")):
            r = scan_xml(src, rel)
            if r is None:
                return {"skipped": "매퍼·화면이 아닌 XML"}
        else:
            return {"skipped": "대상 확장자 아님"}
    except Exception as e:  # a file the parser cannot read is a recorded gap, not a crash
        return {"error": f"{type(e).__name__}: {e}"}
    return r


def scan(root: str | Path, work: str | Path, include=None, exclude=None, progress=None) -> dict:
    root = Path(root).resolve()
    include = include or DEFAULT_INCLUDE
    exclude = DEFAULT_EXCLUDE + list(exclude or [])
    cache_dir = store.path(work, "code_cache")
    cache_dir.mkdir(parents=True, exist_ok=True)
    files, results = [], {}
    for dp, dn, fn in os.walk(root):
        dn[:] = sorted(d for d in dn if d not in (".git", "node_modules"))
        for f in sorted(fn):
            p = Path(dp) / f
            rel = p.relative_to(root).as_posix()
            if _included(rel, include, exclude):
                files.append((p, rel))
    hits = 0
    for i, (p, rel) in enumerate(files, 1):
        digest = store.file_digest(p)
        cp = cache_dir / (digest[:2]) / f"{digest}-{PARSER_VERSION}.json"
        cached = store.read_json(cp)
        if cached is not None and cached.get("rel") == rel:
            results[rel] = cached["result"]
            hits += 1
        else:
            results[rel] = scan_file(p, rel)
            store.write_json(cp, {"rel": rel, "result": results[rel]})
        if progress and i % 500 == 0:
            progress(i, len(files))
    graph, atoms = link(results)
    errors = {rel: r["error"] for rel, r in results.items() if "error" in r}
    summary = {
        "root": str(root), "files": len(files), "cache_hits": hits,
        "parsed": sum(1 for r in results.values() if "skipped" not in r and "error" not in r),
        "errors": len(errors), "error_files": dict(list(errors.items())[:100]),
        "atoms": len(atoms), "technical_atoms": sum(1 for a in atoms if a.get("technical")),
        "nodes": len(graph["nodes"]), "edges": len(graph["edges"]),
        "edges_by_name": sum(1 for e in graph["edges"] if e.get("by_name")),
        "calls_to_library_types": graph["link_stats"]["library_calls"],
        "calls_ambiguous_unlinked": graph["link_stats"]["ambiguous_calls"],
        "entries": {k: sum(1 for n in graph["nodes"].values() if n.get("entry") == k)
                    for k in ("screen", "batch", "url_unreferenced")},
    }
    store.write_jsonl(store.path(work, "code_atoms"), atoms)
    store.write_json(store.path(work, "code_graph"), graph | {"summary": summary})
    return summary


def link(results: dict) -> tuple[dict, list]:
    nodes, edges, atoms = {}, [], []
    methods_by_name, methods_by_class = {}, {}
    implementors, supers_of = {}, {}
    stmts_full, stmts_short = {}, {}
    url_to_methods = {}
    sub_actions = {}
    for rel, r in results.items():
        if "skipped" in r or "error" in r:
            continue
        for c in r.get("classes", []):
            supers_of.setdefault(c["name"], set()).update(c["supers"])
            for s in c["supers"]:
                implementors.setdefault(s, set()).add(c["name"])
        for m in r.get("methods", []):
            nodes[m["id"]] = {"type": "java" if m["id"].startswith("java:") else "js", "file": m["file"],
                              "line": m["line"]}
            if m.get("batch"):
                nodes[m["id"]]["entry"] = "batch"
            methods_by_name.setdefault(m["name"], set()).add(m["id"])
            methods_by_class.setdefault(m["class"], {}).setdefault(m["name"], set()).add(m["id"])
            for u in m.get("urls", []):
                url_to_methods.setdefault(u, set()).add(m["id"])
        for s in r.get("statements", []):
            nodes[s["id"]] = {"type": "sql", "file": s["file"], "line": s["line"], "tables": s["tables"],
                              "writes": s["writes"], "columns": s["columns"], "binds": s["binds"]}
            full = s["id"][4:]
            stmts_full[full] = s["id"]
            stmts_short.setdefault(full.split(".")[-1], set()).add(s["id"])
        for sub in r.get("submissions", []):
            if sub.get("id") and sub.get("action"):
                sub_actions.setdefault(sub["id"], set()).add(sub["action"])
        if r.get("screen"):
            nodes[r["screen"]] = {"type": "screen", "file": rel, "line": 1, "entry": "screen"}
        atoms.extend(r.get("atoms", []))
    for u, ms in url_to_methods.items():
        nodes[f"url:{u}"] = {"type": "url"}
        for m in ms:
            edges.append({"from": f"url:{u}", "to": m, "via": "mapping"})
    for sid, acts in sub_actions.items():
        nodes[f"sub:{sid}"] = {"type": "submission"}
        for a in acts:
            nodes.setdefault(f"url:{a}", {"type": "url"})
            edges.append({"from": f"sub:{sid}", "to": f"url:{a}", "via": "action"})
    # screens -> their scripts (same stem) and submissions
    for rel, r in results.items():
        if r.get("screen"):
            stem = rel[:-4]
            for other in results:
                if other != rel and other.startswith(stem) and other.endswith(".js"):
                    edges.append({"from": r["screen"], "to": f"js:{other}", "via": "screen_script"})
            for sub in r.get("submissions", []):
                if sub.get("id"):
                    edges.append({"from": r["screen"], "to": f"sub:{sub['id']}", "via": "declares"})
    # calls
    known_types = set(methods_by_class) | set(supers_of)
    stats = {"library_calls": 0, "ambiguous_calls": 0}
    for rel, r in results.items():
        if "skipped" in r or "error" in r:
            continue
        js_file_fns = {m["id"] for m in r.get("methods", []) if m["id"].startswith("js:")}
        for m in js_file_fns:
            if "#" in m:
                edges.append({"from": f"js:{rel}", "to": m, "via": "defines"})
        for c in r.get("calls", []):
            targets, by_name = set(), False
            rtype = c.get("receiver_type") or ""
            recv = c.get("receiver") or ""
            if not rtype and recv in known_types:  # static call Foo.bar()
                rtype = recv
            elif not rtype and (_LIBRARY_RECV.match(recv) or recv[:1] in "\"'"):
                rtype = recv or "?"  # Integer.parseInt, StringUtils.isEmpty, "x".equals: not in the source
            if rtype in known_types:
                # the declared type, its ancestors (inherited methods) and its implementations/subclasses
                for cls in _family(rtype, supers_of, implementors):
                    targets |= methods_by_class.get(cls, {}).get(c["name"], set())
            elif rtype:
                stats["library_calls"] += 1  # a type not in the source (String, List, a framework class)
            elif c["name"] in methods_by_name and c["name"] not in _COMMON_NAMES:
                cand = {t for t in methods_by_name[c["name"]] if t != c["from"]}
                if len(cand) <= MAX_BY_NAME:
                    targets, by_name = cand, bool(cand)
                else:
                    stats["ambiguous_calls"] += 1
            for t in sorted(targets):
                e = {"from": c["from"], "to": t, "via": "call", "line": c["line"]}
                if by_name:
                    e["by_name"] = True
                edges.append(e)
        for s in r.get("strings", []):
            v = s["value"]
            if v in stmts_full:
                edges.append({"from": s["from"], "to": stmts_full[v], "via": "statement_id", "line": s["line"]})
            elif _MAPPER_ID.match(v) is None and v in stmts_short and len(stmts_short[v]) == 1:
                edges.append({"from": s["from"], "to": next(iter(stmts_short[v])), "via": "statement_id_short",
                              "line": s["line"]})
            elif v in sub_actions:
                edges.append({"from": s["from"], "to": f"sub:{v}", "via": "submission_id", "line": s["line"]})
            elif _URL.match(v) and f"url:{v}" in nodes:
                edges.append({"from": s["from"], "to": f"url:{v}", "via": "url", "line": s["line"]})
    # unique edges
    seen, uniq = set(), []
    for e in edges:
        k = (e["from"], e["to"], e["via"])
        if k not in seen:
            seen.add(k)
            uniq.append(e)
    incoming = {e["to"] for e in uniq}
    for nid, n in nodes.items():
        if n["type"] == "url" and nid not in incoming and "entry" not in n:
            n["entry"] = "url_unreferenced"
    return {"nodes": nodes, "edges": uniq, "link_stats": stats}, atoms


MAX_BY_NAME = 5
_LIBRARY_RECV = re.compile(r"^(?:[a-z_][\w]*\.)*[A-Z][\w]*$")
_COMMON_NAMES = {"equals", "get", "set", "toString", "hashCode", "add", "put", "size", "isEmpty", "init", "execute",
                 "run", "close", "valueOf", "length", "append", "contains", "remove", "clear", "iterator", "next"}


def _family(t, supers_of, implementors) -> set:
    """t, every ancestor of t and every class below t (transitively)."""
    out, stack = set(), [t]
    while stack:  # up
        x = stack.pop()
        if x in out:
            continue
        out.add(x)
        stack.extend(supers_of.get(x, ()))
    down, stack = set(), [t]
    while stack:
        x = stack.pop()
        if x in down:
            continue
        down.add(x)
        stack.extend(implementors.get(x, ()))
    return out | down
