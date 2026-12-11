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

PARSER_VERSION = "atoms-13"
PLSQL_EXT = (".sql", ".pks", ".pkb", ".pck", ".prc", ".fnc", ".trg", ".pls", ".plb")
DEFAULT_INCLUDE = ["*.java", "*.js", "*.clx", "*.xml"] + ["*" + e for e in PLSQL_EXT]
DEFAULT_EXCLUDE = ["*/node_modules/*", "*/.git/*", "*/target/*", "*/build/*", "*/test/*", "*/tests/*", "*.min.js",
                   # third-party script libraries copied into web folders: not the audited business code
                   # (only .js names or library folders: '*/moment*' also hid MomentService.java on Windows, where
                   # fnmatch ignores case)
                   "*/ckeditor/*", "*/codemirror/*", "*/jquery/*", "*/jquery*.js", "*/jquery-ui/*", "*/bootstrap/*",
                   "*/lodash/*", "*/lodash*.js", "*/moment/*", "*/moment*.js"]
REL_OPS = {"<", "<=", ">", ">=", "==", "!=", "===", "!=="}
ARITH_OPS = {"+", "-", "*", "/", "%"}
BIG_ARITH = {"multiply", "divide", "setScale", "subtract", "add", "remainder", "pow", "negate", "abs", "movePointLeft",
             "movePointRight", "divideToIntegralValue"}
_STATIC_UTIL = re.compile(r"^(?:[a-z_]\w*\.)*[A-Z]\w*$")
MAPPING_ANNOTATIONS = {"RequestMapping", "GetMapping", "PostMapping", "PutMapping", "DeleteMapping", "PatchMapping"}

# Each pattern is matched against ONE comparison (a sub-condition), never a whole joined expression: a test like
# "age != null and age >= 65" is a null check and a business condition, and stays business (review M3).
_NULLISH = r"(?:null|undefined|''|\"\")"
_TECH_PATTERNS = [
    (re.compile(rf"^!?\s*\(?\s*[\w$.\[\]()]+\s*(?:==|!=|===|!==|<>)\s*{_NULLISH}\s*\)?$|^{_NULLISH}\s*(?:==|!=|===|!==)\s*\S+$"
                r"|^\S+\s+IS\s+(?:NOT\s+)?NULL$", re.I), "null 확인"),
    (re.compile(r"^!?\s*(?:[\w$.]+\.)?(isEmpty|isBlank|isNotEmpty|isNotBlank|hasText|hasLength)\s*\([^()]*\)$"), "빈 값 확인"),
    (re.compile(r"^\S+\.(size|length)\s*\(?\)?\s*(==|!=|>|<|>=|<=|===|!==)\s*0$|^0\s*(==|!=|<|>|<=|>=)\s*\S+\.(size|length)\s*\(?\)?$"), "건수 0 확인"),
    (re.compile(r"\b(isDebugEnabled|isInfoEnabled|isTraceEnabled)\b|^\s*(log|logger)\."), "로그"),
    (re.compile(r"^\S+\s+instanceof\s+\S+$|^typeof\s+\S+\s*(?:==|!=|===|!==)\s*\S+$"), "형식 확인"),
]
# a loop counter compared with a bound that is the collection's own size or a tiny literal is technical; a loop
# counter compared with anything else (i < maxMonths) may be the business limit and stays business
_LOOP_BOUND = re.compile(r"^(?:[\w$.]+\.(?:size\(\)|length\(?\)?)|[01]|[\w$]+\.length)$")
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


def _logic_parts(text: str) -> list[str]:
    """The text split at top-level &&, ||, and/or (MyBatis OGNL), outside parentheses and quotes."""
    out, cur, depth, q, i = [], [], 0, None, 0
    while i < len(text):
        ch = text[i]
        if q:
            cur.append(ch)
            if ch == q:
                q = None
            i += 1
            continue
        if ch in "'\"":
            q = ch
        elif ch == "(":
            depth += 1
        elif ch == ")":
            depth -= 1
        if depth == 0:
            m = re.match(r"&&|\|\||\s(?:and|or|AND|OR)\s", text[i:])
            if m:
                out.append("".join(cur))
                cur = []
                i += m.end()
                continue
        cur.append(ch)
        i += 1
    out.append("".join(cur))
    return [x.strip() for x in out if x.strip()]


def _unwrap(t: str) -> str:
    t = t.strip()
    while t.startswith("(") and t.endswith(")") and _depth_ok(t[1:-1]):
        t = t[1:-1].strip()
    return t


def _depth_ok(t: str) -> bool:
    d = 0
    for ch in t:
        d += (ch == "(") - (ch == ")")
        if d < 0:
            return False
    return d == 0


def technical_reason(text: str, loop_vars=(), left=None, right=None) -> str | None:
    """Why a condition carries no business rule, or None. A joined condition is technical only when every
    part is (review M3); one part is judged by its own operands."""
    text = _unwrap(text)
    parts = _logic_parts(text)
    if len(parts) > 1:
        whys = [technical_reason(x, loop_vars) for x in parts]
        return whys[0] if all(whys) else None
    one = re.sub(r"\s+", " ", text)
    for rx, why in _TECH_PATTERNS:
        if rx.search(one):
            return why
    if left is not None and right is not None and (left.strip() in ("null", "undefined") or right.strip() in ("null", "undefined")):
        return "null 확인"
    m = re.match(r"^\s*([\w$]+)\s*(<|<=|>|>=|!=)\s*(.+?)\s*$", one)
    if m and m.group(1) in loop_vars and _LOOP_BOUND.match(m.group(3).strip()):
        return "반복 변수"
    return None


def _strip_quotes(s: str) -> str:
    return s[1:-1] if len(s) >= 2 and s[0] in "\"'`" and s[-1] == s[0] else s


# ------------------------------------------------------------------ Java
def _no_generics(t: str) -> str:
    """Foo<Bar<Baz>>[] -> Foo[]; 'final Foo' -> Foo (link-1 needs the raw type name, qualified or not)."""
    prev = None
    while prev != t:
        prev, t = t, re.sub(r"<[^<>]*>", "", t)
    return " ".join(w for w in t.split() if w not in ("final",) and not w.startswith("@")).strip()


def _super_types(src, cls) -> list[str]:
    """Direct supertypes as written (qualified names kept, type arguments dropped): extends X implements Y, Z."""
    out = []
    for c in cls.children:
        if c.type == "superclass":
            out += [_no_generics(_text(src, t)) for t in c.named_children]
        elif c.type in ("super_interfaces", "extends_interfaces"):
            for tl in c.named_children:
                out += [_no_generics(_text(src, t)) for t in (tl.named_children if tl.type == "type_list" else [tl])]
    return [t for t in out if t]


def _ann_map(src, mods) -> dict:
    """{annotation simple name: its first string value or ''} (Qualifier("x"), Resource(name = "x"), Service("y"))."""
    out = {}
    if mods is None:
        return out
    for a in mods.named_children:
        if a.type not in ("annotation", "marker_annotation"):
            continue
        nm = a.child_by_field_name("name")
        nm = _text(src, nm).split(".")[-1] if nm else ""
        val = ""
        args = a.child_by_field_name("arguments")
        if args is not None:
            for s in _walk(args):
                if s.type == "string_literal":
                    p = s.parent
                    key = p.child_by_field_name("key") if p is not None and p.type == "element_value_pair" else None
                    val = _strip_quotes(_text(src, s)) if not val else val
                    if key is not None:
                        out[f"{nm}.{_text(src, key)}"] = _strip_quotes(_text(src, s))
        out[nm] = val
    return out


def _arg_type(src, a, locals_):
    """Best-effort static type of an argument for overload choice: literal kinds, a local or field, new X(), (X) e."""
    t = a.type
    if t == "string_literal":
        return "String"
    if t in ("decimal_integer_literal", "hex_integer_literal", "octal_integer_literal", "binary_integer_literal"):
        return "long" if _text(src, a).rstrip().endswith(("l", "L")) else "int"
    if t == "decimal_floating_point_literal":
        return "float" if _text(src, a).rstrip().endswith(("f", "F")) else "double"
    if t in ("true", "false"):
        return "boolean"
    if t == "character_literal":
        return "char"
    if t == "identifier":
        return locals_.get(_text(src, a)) or None
    if t == "object_creation_expression":
        ty = a.child_by_field_name("type")
        return _no_generics(_text(src, ty)) if ty is not None else None
    if t == "cast_expression":
        ty = a.child_by_field_name("type")
        return _no_generics(_text(src, ty)) if ty is not None else None
    return None


def scan_java(src: bytes, rel: str) -> dict:
    tree = _javaparse.parse(src)
    line = _lines(src)
    out = {"methods": [], "atoms": [], "calls": [], "strings": [], "classes": []}
    root = tree.root_node
    # link-1 (M3): the package and imports name every type the file uses; a simple name alone is not enough at
    # 100k files, where the same class name sits in many packages
    pkg, imports, static_imports = "", [], []
    for n in root.named_children:
        if n.type == "package_declaration":
            pkg = next((_text(src, c) for c in n.named_children if c.type in ("scoped_identifier", "identifier")), "")
        elif n.type == "import_declaration":
            t = _text(src, n)
            body = re.sub(r"^import\s+|;\s*$", "", t.strip()).strip()
            if body.startswith("static "):
                static_imports.append(body[7:].strip().replace(" ", ""))
            else:
                imports.append(body.replace(" ", ""))
    out["java_file"] = [{"package": pkg, "imports": imports, "static_imports": static_imports}]

    def outer_names(cls):
        names, p = [], cls.parent
        while p is not None:
            if p.type in ("class_declaration", "interface_declaration", "enum_declaration", "record_declaration",
                          "annotation_type_declaration"):
                nm = p.child_by_field_name("name")
                names.append(_text(src, nm) if nm is not None else "?")
            elif p.type in ("object_creation_expression", "method_declaration", "constructor_declaration",
                            "lambda_expression", "block"):
                if p.type != "block" or p.parent is None or p.parent.type not in (
                        "class_body", "interface_body", "enum_body_declarations"):
                    return None  # a local or anonymous class: no stable name outside its method
            p = p.parent
        return list(reversed(names))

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
        fields, fquals = {}, {}
        body = cls.child_by_field_name("body")
        if body is None:
            continue
        for fd in body.named_children:
            if fd.type in ("field_declaration", "constant_declaration"):
                t = fd.child_by_field_name("type")
                fmods = next((c for c in fd.children if c.type == "modifiers"), None)
                words = _text(src, fmods).split() if fmods is not None else []
                const = fd.type == "constant_declaration" or ("static" in words and "final" in words)
                fann = _ann_map(src, fmods)
                for d in fd.children_by_field_name("declarator"):
                    fname = _text(src, d.child_by_field_name("name"))
                    fields[fname] = _text(src, t).split("<")[0] if t else ""
                    q = fann.get("Qualifier") or fann.get("Resource.name") or ""
                    if q:
                        fquals[fname] = q
                    val = d.child_by_field_name("value")
                    if const and val is not None:
                        lit = _literal_value(src, val)
                        if lit is None:
                            lit = _collection_value(src, val)
                        if lit is not None:
                            out.setdefault("constants", {})[f"{cname}.{fname}"] = lit
                        elif val.type == "binary_expression" and _op(src, val) == "+":  # NS = BASE + "Income."
                            out.setdefault("const_concat", {})[f"{cname}.{fname}"] = _concat_parts(src, val)
        outer = outer_names(cls)
        fqn = ".".join(([pkg] if pkg else []) + (outer or []) + [cname]) if outer is not None else None
        cann = _ann_map(src, mods)
        out["classes"].append({"name": cname, "kind": cls.type.split("_")[0], "supers": supers,
                               "fields": fields, "file": rel, "fqn": fqn,
                               "outer": ".".join(([pkg] if pkg else []) + outer) if outer else None,
                               "super_types": _super_types(src, cls), "annotations": cann,
                               "field_qualifiers": fquals})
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
            ptypes, varargs = [], False
            if params is not None:
                for p in params.named_children:
                    if p.type == "formal_parameter":
                        locals_[_text(src, p.child_by_field_name("name"))] = _text(src, p.child_by_field_name("type")).split("<")[0]
                        ptypes.append(_no_generics(_text(src, p.child_by_field_name("type"))))
                    elif p.type == "spread_parameter":
                        varargs = True
                        ty = next((c for c in p.named_children if c.type not in ("modifiers", "variable_declarator")), None)
                        ptypes.append(_no_generics(_text(src, ty)) + "..." if ty is not None else "?...")
            static = mmods is not None and "static" in _text(src, mmods).split()
            batch = (mname == "main" and static) or "Scheduled" in anns or (
                mname == "execute" and any(s.endswith(("Tasklet", "Job")) for s in supers))
            out["methods"].append({"id": mid, "class": cname, "name": mname, "file": rel,
                                   "line": line(m.start_byte), "urls": urls, "batch": bool(batch),
                                   "cls_fqn": fqn, "params": ptypes, "varargs": varargs,
                                   "ctor": m.type == "constructor_declaration", "annotations": sorted(anns)})
            mi = len(out["methods"]) - 1
            mbody = m.child_by_field_name("body")
            if mbody is None:
                continue
            loop_vars, local_str, assigned = [], {}, {}
            for n in _walk(mbody):
                if n.type == "local_variable_declaration":
                    t = n.child_by_field_name("type")
                    for d in n.children_by_field_name("declarator"):
                        locals_[_text(src, d.child_by_field_name("name"))] = _text(src, t).split("<")[0] if t else ""
                        if t is not None and _text(src, t) == "String" and d.child_by_field_name("value") is not None:
                            local_str[_text(src, d.child_by_field_name("name"))] = _concat_parts(src, d.child_by_field_name("value"))
                if n.type == "assignment_expression":
                    left = n.child_by_field_name("left")
                    if left is not None and left.type == "identifier":
                        assigned[_text(src, left)] = assigned.get(_text(src, left), 0) + 1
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
                    args = n.child_by_field_name("arguments")
                    alist = list(args.named_children) if args is not None else []
                    call = {"from": mid, "name": name, "receiver": recv, "receiver_type": rtype,
                            "line": line(n.start_byte), "mi": mi, "argc": len(alist),
                            "arg_types": [_arg_type(src, a, locals_) for a in alist]}
                    sargs = _string_args(src, alist, locals_, local_str, assigned)
                    if sargs:
                        call["str_args"] = sargs
                    out["calls"].append(call)
                    if name in ("equals", "equalsIgnoreCase"):
                        _java_equals(src, n, mid, rel, line, out, loop_vars, ignore_case=name == "equalsIgnoreCase")
                    elif name == "contains":
                        _java_contains(src, n, mid, rel, line, out, loop_vars)
                    elif name in BIG_ARITH and _is_big_arith(src, n, name, rtype):
                        _atom(out, src, n, mid, rel, line, "compute", name, loop_vars, context="bigdecimal")
                elif n.type == "method_reference":
                    # this::conv, Svc::check, svc::check, Foo::new: 인자 수를 모르는 참조(link-1이 이름으로 모든 오버로드에)
                    left, _, right = _text(src, n).rpartition("::")
                    left = left.strip()
                    if right.strip() == "new":
                        out["calls"].append({"from": mid, "name": "<init>", "receiver": "", "line": line(n.start_byte),
                                             "receiver_type": _no_generics(left), "mi": mi, "new": True, "ref": True})
                    else:
                        rt = cname if left in ("this", "") else ("" if left == "super" else locals_.get(left, ""))
                        out["calls"].append({"from": mid, "name": right.strip(), "receiver": left,
                                             "receiver_type": rt, "line": line(n.start_byte), "mi": mi, "ref": True})
                elif n.type == "object_creation_expression":
                    ty = n.child_by_field_name("type")
                    args = n.child_by_field_name("arguments")
                    alist = list(args.named_children) if args is not None else []
                    if ty is not None:
                        out["calls"].append({"from": mid, "name": "<init>", "receiver": "", "line": line(n.start_byte),
                                             "receiver_type": _no_generics(_text(src, ty)), "mi": mi,
                                             "argc": len(alist), "arg_types": [_arg_type(src, a, locals_) for a in alist],
                                             "new": True})
                elif n.type == "string_literal":
                    out["strings"].append({"from": mid, "value": _strip_quotes(_text(src, n)), "line": line(n.start_byte),
                                           "mi": mi})
                elif n.type == "binary_expression":
                    op = _op(src, n)
                    if op in REL_OPS:
                        _atom(out, src, n, mid, rel, line, "compare", op, loop_vars)
                        _compare_to(src, n, out["atoms"][-1])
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


def _same(a, b) -> bool:
    return a is not None and b is not None and (a.type, a.start_byte, a.end_byte) == (b.type, b.start_byte, b.end_byte)


def _polarity(ops: list[str], target: bool):
    """Whether the atom holds (True), fails (False) or is not decided (None) when the whole condition is target.
    ops: the logical operators from the atom outwards ('!', '&&', '||'). Going inwards: '!' flips; '&&' true
    makes each part true, '&&' false decides nothing about one part; '||' the other way round."""
    for o in reversed(ops):
        if o == "!":
            target = not target
        elif o == "&&" and not target:
            return None
        elif o == "||" and target:
            return None
    return target


def _line_span(n, line) -> list[int] | None:
    return [line(n.start_byte), line(max(n.start_byte, n.end_byte - 1))] if n is not None else None


def _cond_info(src, n, line) -> dict:
    """Where a comparison sits in the syntax tree (review K3: negation read from the tree, not claimed):
    the statement whose condition it is in, the lines of its then/else branches, and whether the atom holds
    (True), fails (False) or is undecided (None, joined by && or || to other conditions) in each branch."""
    ops, child, p = [], n, n.parent
    while p is not None:
        t = p.type
        if t == "parenthesized_expression":
            child, p = p, p.parent
            continue
        if t == "unary_expression" and _op(src, p) == "!":
            ops.append("!")
            child, p = p, p.parent
            continue
        if t == "binary_expression" and _op(src, p) in ("&&", "||"):
            ops.append(_op(src, p))
            child, p = p, p.parent
            continue
        if t in ("if_statement", "while_statement", "do_statement", "ternary_expression", "for_statement") \
                and _same(p.child_by_field_name("condition"), child):
            kind = {"if_statement": "if", "ternary_expression": "ternary"}.get(t, "loop")
            then = p.child_by_field_name("consequence") or p.child_by_field_name("body")
            alt = p.child_by_field_name("alternative")
            return {"kind": kind, "then": _polarity(ops, True), "else": _polarity(ops, False) if alt is not None else None,
                    "then_lines": _line_span(then, line), "else_lines": _line_span(alt, line), "logic": ops}
        break
    return {"kind": "expression", "then": _polarity(ops, True), "else": _polarity(ops, False), "logic": ops}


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
    if kind == "compare":
        atom["cond"] = _cond_info(src, n, line)
    why = technical_reason(text, loop_vars, atom.get("left"), atom.get("right"))
    atom["technical"] = bool(why)
    if why:
        atom["technical_reason"] = why
    out["atoms"].append(atom)


def _java_equals(src, n, mid, rel, line, out, loop_vars, ignore_case=False):
    """a.equals(b), StringUtils.equals(a, b), Objects.equals(a, b), a.equalsIgnoreCase(b): left and right are the
    two values compared, never the utility class."""
    obj, args = n.child_by_field_name("object"), n.child_by_field_name("arguments")
    if obj is None or args is None or not args.named_children:
        return
    a, b = obj, args.named_children[0]
    if len(args.named_children) >= 2 and _STATIC_UTIL.match(_text(src, obj)):
        a, b = args.named_children[0], args.named_children[1]
    _atom(out, src, n, mid, rel, line, "compare", "==", loop_vars)
    out["atoms"][-1]["left"] = re.sub(r"\s+", " ", _text(src, a))
    out["atoms"][-1]["right"] = re.sub(r"\s+", " ", _text(src, b))
    _retag(out["atoms"][-1], loop_vars)
    if ignore_case:
        out["atoms"][-1]["ignore_case"] = True


def _java_contains(src, n, mid, rel, line, out, loop_vars):
    """CODES.contains(x) / list.contains(code) / "ABC".contains(x): membership, op 'contains' (rules use in)."""
    obj, args = n.child_by_field_name("object"), n.child_by_field_name("arguments")
    if obj is None or args is None or not args.named_children:
        return
    _atom(out, src, n, mid, rel, line, "compare", "contains", loop_vars)
    out["atoms"][-1]["left"] = re.sub(r"\s+", " ", _text(src, args.named_children[0]))
    out["atoms"][-1]["right"] = re.sub(r"\s+", " ", _text(src, obj))
    _retag(out["atoms"][-1], loop_vars)


def _retag(atom, loop_vars):
    why = technical_reason(atom["text"], loop_vars, atom.get("left"), atom.get("right"))
    atom["technical"] = bool(why)
    atom.pop("technical_reason", None)
    if why:
        atom["technical_reason"] = why


def _is_big_arith(src, n, name, rtype) -> bool:
    """BigDecimal/BigInteger arithmetic (amt.multiply(rate).setScale(0, RoundingMode.DOWN)): one atom for the
    outermost call of a chain."""
    p = n.parent
    if p is not None and p.type == "method_invocation" and p.child_by_field_name("object") == n:
        pn = p.child_by_field_name("name")
        if pn is not None and _text(src, pn) in BIG_ARITH:
            return False
    if rtype in ("BigDecimal", "BigInteger") or name == "setScale":
        return True
    text = _text(src, n)
    obj = n.child_by_field_name("object")
    inner = obj is not None and obj.type == "method_invocation" and _text(src, obj.child_by_field_name("name")) in BIG_ARITH
    return name in ("multiply", "divide", "remainder", "pow", "divideToIntegralValue") and (
        inner or "BigDecimal" in text or "RoundingMode" in text) or (inner and name in BIG_ARITH)


def _compare_to(src, n, atom):
    """a.compareTo(b) <op> 0 is a <op> b."""
    left, right = n.child_by_field_name("left"), n.child_by_field_name("right")
    if left is None or right is None or left.type != "method_invocation" or _text(src, right).strip() != "0":
        return
    if _text(src, left.child_by_field_name("name")) != "compareTo":
        return
    obj, args = left.child_by_field_name("object"), left.child_by_field_name("arguments")
    if obj is None or args is None or not args.named_children:
        return
    atom["left"] = re.sub(r"\s+", " ", _text(src, obj))
    atom["right"] = re.sub(r"\s+", " ", _text(src, args.named_children[0]))
    atom["via"] = "compareTo"
    atom["literals"] = [x for x in atom["literals"] if x != "0"] or atom["literals"]
    if atom.get("technical_reason") == "건수 0 확인":
        atom["technical"] = False
        atom.pop("technical_reason")


# commonDao.selectList("ns.id", param): the query is named by a string, not an annotation (user, 12-11)
def _string_args(src, alist, locals_, local_str, assigned):
    """[[인자 위치, 문자열 조각]]: 문자열 상수·이어 붙임·상수 이름 인자(link-1이 DAO 호출을 배우고 문장 ID를 푼다).
    한 번만 정해진 지역 문자열은 그 값으로 바꾼다. 다른 식(메서드 호출 등)만 있는 인자는 적지 않는다."""
    out = []
    for i, a in enumerate(alist):
        if a.type == "identifier":
            nm = _text(src, a)
            if nm not in local_str and locals_.get(nm) not in (None, "", "String"):
                continue  # a local or field of another type (param, map, int)
        elif a.type not in ("string_literal", "binary_expression", "field_access", "parenthesized_expression"):
            continue
        parts = []
        for kind, v in _concat_parts(src, a):
            if kind == "name" and v in local_str and not assigned.get(v):
                parts += local_str[v]
            elif kind == "name" and v in local_str:
                parts.append(("expr", v))
            else:
                parts.append((kind, v))
        if any(k in ("lit", "name") for k, _ in parts):
            out.append([i, [list(x) for x in parts]])
    return out


def _concat_parts(src, n, depth=0):
    """A string expression as parts: ("lit", text) / ("name", identifier) joined by +, or ("expr", text) for
    anything else (a method call, a ternary), which the linker cannot resolve."""
    if n is None or depth > 20:
        return [("expr", "")]
    if n.type == "parenthesized_expression" and n.named_children:
        return _concat_parts(src, n.named_children[0], depth + 1)
    if n.type == "string_literal":
        return [("lit", _strip_quotes(_text(src, n)))]
    if n.type in ("identifier", "field_access"):
        return [("name", _text(src, n).replace("this.", ""))]
    if n.type == "binary_expression" and _op(src, n) == "+":
        return _concat_parts(src, n.child_by_field_name("left"), depth + 1) + \
            _concat_parts(src, n.child_by_field_name("right"), depth + 1)
    return [("expr", _text(src, n))]


def _literal_value(src, n):
    t = n.type
    if t in ("decimal_integer_literal", "decimal_floating_point_literal", "hex_integer_literal"):
        return re.sub(r"[lLdDfF_]", "", _text(src, n)) if t != "hex_integer_literal" else str(int(_text(src, n).rstrip("lL"), 16))
    if t == "string_literal":
        return _strip_quotes(_text(src, n))
    if t == "unary_expression" and n.named_children and n.named_children[0].type.endswith("literal"):
        v = _literal_value(src, n.named_children[0])
        return ("-" + v) if v is not None and _text(src, n).strip().startswith("-") else v
    if t == "object_creation_expression":  # new BigDecimal("0.4")
        args = n.child_by_field_name("arguments")
        if args is not None and len(args.named_children) == 1:
            return _literal_value(src, args.named_children[0])
    return None


_COLLECTION_FACTORY = {"asList", "of", "copyOf", "unmodifiableList", "unmodifiableSet", "newHashSet", "newArrayList"}


def _collection_value(src, n):
    """A constant list of literals (Arrays.asList("01", "02"), List.of(..), Set.of(..), {"01", "02"},
    new String[]{"01", "02"}): its literal values, so a rule citing CODES.contains(x) can name them."""
    t = n.type
    if t == "array_creation_expression":
        n = next((c for c in n.named_children if c.type == "array_initializer"), None)
        if n is None:
            return None
        t = n.type
    if t == "array_initializer":
        items = n.named_children
    elif t == "method_invocation" and _text(src, n.child_by_field_name("name")) in _COLLECTION_FACTORY:
        args = n.child_by_field_name("arguments")
        items = args.named_children if args is not None else []
        if len(items) == 1 and items[0].type in ("method_invocation", "array_creation_expression", "array_initializer"):
            return _collection_value(src, items[0])  # unmodifiableList(Arrays.asList(..))
    else:
        return None
    vals = [_literal_value(src, i) for i in items]
    return vals if vals and all(v is not None for v in vals) else None


# ------------------------------------------------------------------ JavaScript (eXBuilder6 scripts)
def scan_js(src: bytes, rel: str) -> dict:
    tree = _jsparse.parse(src)
    line = _lines(src)
    out = {"methods": [], "atoms": [], "calls": [], "strings": [], "submissions": [], "js_objects": {}}
    file_owner = f"js:{rel}"
    sub_vars = {}  # submission_1 -> "subSearch" (var submission_1 = new cpr.protocols.Submission("subSearch"))
    if rel.lower().endswith(".clx.js") or b"new cpr.core.App(" in src:
        out["screen"] = f"screen:{rel}"  # a compiled eXBuilder6 screen: the file is the screen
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
            args = n.child_by_field_name("arguments")
            alist = list(args.named_children) if args is not None else []
            jcall = {"from": owner_of(n), "name": name, "receiver": recv, "receiver_type": "",
                     "line": line(n.start_byte), "argc": len(alist)}
            sargs = [[i, [["lit", _strip_quotes(_text(src, a))]]] for i, a in enumerate(alist) if a.type == "string"]
            if sargs:
                jcall["str_args"] = sargs
            out["calls"].append(jcall)
            # a function handed to a wrapper by name (ComUtil.send(app, "subSearch", onSearchDone)): the wrapper
            # calls it back, so the caller reaches it. Linked only to a function defined in the same file.
            args = n.child_by_field_name("arguments")
            if name == "setAction" and recv and args is not None and args.named_children \
                    and args.named_children[0].type == "string":
                out["submissions"].append({"id": None, "action": _strip_quotes(_text(src, args.named_children[0])),
                                           "var": recv})
            for a in (args.named_children if args is not None else []):
                if a.type == "identifier":
                    out["calls"].append({"from": owner_of(n), "name": _text(src, a), "receiver": "",
                                         "receiver_type": "", "line": line(a.start_byte), "callback": True})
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
            lhs = n.child_by_field_name("left" if n.type == "assignment_expression" else "name")
            if val is not None and val.type == "object" and lhs is not None and (
                    owner_of(n) == file_owner or _text(src, lhs).startswith(("globals.", "window."))):
                # var util = { submit: { send: function () {..} } } at the top of a common script: other files call
                # util.submit.send(..); its method is named js:<this file>#send
                nm = _text(src, n.child_by_field_name("left" if n.type == "assignment_expression" else "name"))
                if re.fullmatch(r"[A-Za-z_$][\w$]*(?:\.[A-Za-z_$][\w$]*)*", nm):
                    # globals.util = {..} in a user module (cpr.core.Module.define) is called as util.x()
                    _object_paths(src, val, nm.removeprefix("window.").removeprefix("globals."), rel,
                                  out["js_objects"])
            if val is not None and n.type == "variable_declarator" and val.type == "new_expression":
                ctor = val.child_by_field_name("constructor")
                vargs = val.child_by_field_name("arguments")
                if ctor is not None and _text(src, ctor).endswith("Submission") and vargs is not None \
                        and vargs.named_children and vargs.named_children[0].type == "string":
                    sub_vars[_text(src, n.child_by_field_name("name"))] = _strip_quotes(
                        _text(src, vargs.named_children[0]))
            if val is not None and val.type == "binary_expression" and _op(src, val) in ARITH_OPS:
                _atom(out, src, n, owner_of(n), rel, line, "compute", "=", (), context="assign")
            if n.type == "assignment_expression":
                left = _text(src, n.child_by_field_name("left"))
                if left.endswith(".action") and val is not None and val.type == "string":
                    out["submissions"].append({"id": None, "action": _strip_quotes(_text(src, val)),
                                               "var": left.rsplit(".", 1)[0]})
    # submission_1.action = "/x.do" belongs to the submission that var was made with
    for sub in out["submissions"]:
        if sub.get("id") is None and sub.get("var") in sub_vars:
            sub["id"] = sub_vars[sub["var"]]
    return out


def _object_paths(src, obj, path, rel, out, depth=0):
    """util.submit.send -> js:<rel>#send for each function in a (nested) object literal."""
    if depth > 4:
        return
    for pair in obj.named_children:
        if pair.type != "pair":
            continue
        key = _strip_quotes(_text(src, pair.child_by_field_name("key")))
        v = pair.child_by_field_name("value")
        if v is None:
            continue
        if v.type in ("function_expression", "arrow_function", "function"):
            out[f"{path}.{key}"] = f"js:{rel}#{key}"
        elif v.type == "object":
            _object_paths(src, v, f"{path}.{key}", rel, out, depth + 1)


# ------------------------------------------------------------------ XML: MyBatis mappers, eXBuilder6 .clx
_SQL_TABLE = re.compile(r"\b(?:FROM|JOIN|UPDATE|INTO|MERGE\s+INTO|USING)\s+([A-Za-z_][\w$#]*(?:\.[A-Za-z_][\w$#]*)?)", re.I)
_SQL_KEYWORDS = set("""SELECT FROM WHERE AND OR NOT IN IS NULL JOIN LEFT RIGHT INNER OUTER FULL ON AS BY GROUP ORDER
HAVING UNION ALL DISTINCT CASE WHEN THEN ELSE END INSERT INTO VALUES UPDATE SET DELETE MERGE USING MATCHED EXISTS
BETWEEN LIKE ASC DESC NVL NVL2 DECODE TO_CHAR TO_DATE TO_NUMBER SUBSTR TRIM SYSDATE COUNT SUM MAX MIN AVG ROWNUM
WITH OVER PARTITION ROW_NUMBER COALESCE LPAD RPAD ROUND TRUNC FLOOR CEIL ABS MOD LENGTH UPPER LOWER INSTR REPLACE
ADD_MONTHS MONTHS_BETWEEN LAST_DAY DUAL TRUE FALSE LIMIT OFFSET FETCH FIRST NEXT ROWS ONLY CONNECT START PRIOR
NOCYCLE LEVEL SIBLINGS INTERVAL DAY MONTH YEAR ESCAPE ANY SOME MINUS INTERSECT CROSS NATURAL LATERAL KEEP DENSE_RANK RANK
LISTAGG WITHIN NULLS LAST CAST CALL BEGIN DECLARE IF ELSIF ELSE LOOP FOR WHILE RETURN RETURNING EXCEPTION RAISE OUT
NUMBER VARCHAR2 VARCHAR CHAR DATE TIMESTAMP INTEGER BOOLEAN COMMIT ROLLBACK OTHERS NO_DATA_FOUND SQLERRM SQLCODE
NEXTVAL CURRVAL SYSTIMESTAMP USER ROWID OF EACH ROW BEFORE AFTER INSTEAD TRIGGER REFERENCING NEW OLD MERGE
PROCEDURE FUNCTION PACKAGE BODY IS REPLACE CREATE TYPE TABLE INDEX VIEW CURSOR OPEN CLOSE EXIT CONTINUE""".split())


def _strip_overrides(text: str, overrides: str | None, at_start: bool) -> str:
    if not overrides:
        return text
    t = text.strip()
    for o in sorted((x.strip() for x in overrides.split("|") if x.strip()), key=len, reverse=True):
        if at_start and t.upper().startswith(o.upper()):
            return t[len(o):]
        if not at_start and t.upper().endswith(o.upper()):
            return t[:-len(o)]
    return t


_PROP = re.compile(r"\$\{\s*([\w.]+)\s*\}")


def _fragment(xml_text: str, props: dict):
    """A <sql> fragment parsed again with the include's <property> values put in for ${name}."""
    if props:
        xml_text = _PROP.sub(lambda m: props.get(m.group(1), m.group(0)), xml_text)
    return ET.fromstring(xml_text)


def _mybatis_sql(el, frags=None, ns="", props=None, trail=None, found=None) -> tuple[str, list[str]]:
    """SQL text of a statement with dynamic tags expanded the way MyBatis renders them (every branch kept):
    <where> adds WHERE and drops a leading AND/OR, <set> adds SET and drops a trailing comma, <trim> applies
    prefix/suffix and their overrides, <foreach> keeps open/close; the test expressions separately.
    <include refid> puts the <sql> fragment in place (re-review K4): frags maps 'ns.id' to the fragment's XML
    text (this file's, or every mapper's once linked), a refid without a namespace is this namespace's, the
    include's <property> values replace ${name}, nested includes expand in turn (a cycle stops). found
    collects {'refid', 'resolved'} for every include met."""
    tests = []
    frags, props, trail = frags or {}, props or {}, trail or ()
    found = found if found is not None else []
    parts = [el.text or ""]
    for c in el:
        tag = c.tag.split("}")[-1] if isinstance(c.tag, str) else ""
        if tag in ("if", "when") and c.get("test"):
            tests.append(c.get("test"))
        if tag == "include":
            refid = _PROP.sub(lambda m: props.get(m.group(1), m.group(0)), c.get("refid") or "")
            # MyBatis: a refid with a dot is already qualified, one without is this namespace's
            full = refid if "." in refid or not ns else f"{ns}.{refid}"
            sub_props = dict(props)
            for pr in c:
                if (pr.tag.split("}")[-1] if isinstance(pr.tag, str) else "") == "property" and pr.get("name"):
                    sub_props[pr.get("name")] = _PROP.sub(lambda m: props.get(m.group(1), m.group(0)), pr.get("value") or "")
            if full in frags and full not in trail:
                fns = full.rsplit(".", 1)[0] if "." in full else ns
                inner, t2 = _mybatis_sql(_fragment(frags[full], sub_props), frags, fns, sub_props, trail + (full,), found)
                tests += t2
                found.append({"refid": full, "resolved": True})
                inner = f" {inner} "
            else:
                found.append({"refid": full, "resolved": False, "cycle": full in trail})
                inner = f" /*include {full}*/ "
            parts.append(inner)
            parts.append(c.tail or "")
            continue
        inner, t2 = _mybatis_sql(c, frags, ns, props, trail, found)
        tests += t2
        if tag == "where":
            inner = " WHERE " + _strip_overrides(inner, "AND |OR |AND\n|OR\n|AND\t|OR\t", True) + " "
        elif tag == "set":
            inner = " SET " + _strip_overrides(inner, ",", False) + " "
        elif tag == "trim":
            body = _strip_overrides(inner, c.get("prefixOverrides"), True)
            body = _strip_overrides(body, c.get("suffixOverrides"), False)
            inner = f" {c.get('prefix') or ''} {body} {c.get('suffix') or ''} "
        elif tag == "foreach":
            inner = f" {c.get('open') or ''}{inner}{c.get('close') or ''} "
        parts.append(inner)
        parts.append(c.tail or "")
    return "".join(parts), tests


def _split_top(expr: str, words=("AND", "OR"), joins: list | None = None) -> list[str]:
    """Top-level parts joined by AND/OR (the AND of 'BETWEEN a AND b' is not a join). joins, when given,
    receives the joining words found."""
    out, depth, cur, between = [], 0, [], False
    toks = re.split(r"(\(|\)|'(?:[^']|'')*'|\s+)", expr)
    for t in toks:
        if t is None or t == "":
            continue
        if t == "(":
            depth += 1
        elif t == ")":
            depth -= 1
        w = t.strip().upper()
        if depth == 0 and w == "BETWEEN":
            between = True
        elif depth == 0 and w == "AND" and between:
            between = False
            cur.append(t)
            continue
        if depth == 0 and w in words:
            out.append("".join(cur).strip())
            cur = []
            if joins is not None:
                joins.append(w)
            continue
        cur.append(t)
    out.append("".join(cur).strip())
    return [x for x in out if x]


_CLAUSE_START = re.compile(r"\b(WHERE|ON|HAVING)\b", re.I)
_CLAUSE_STOP = re.compile(r"\bGROUP\s+BY\b|\bORDER\s+BY\b|\bHAVING\b|\bUNION\b|\bMINUS\b|\bINTERSECT\b|"
                          r"\b(?:LEFT|RIGHT|INNER|FULL|CROSS)?\s*(?:OUTER\s+)?JOIN\b|\bWHERE\b|\bCONNECT\s+BY\b|"
                          r"\bSTART\s+WITH\b|\bFOR\s+UPDATE\b", re.I)


def _depths(sql: str) -> list[int]:
    """Parenthesis depth at each character; quoted strings do not count."""
    out, d, q = [], 0, False
    for ch in sql:
        if ch == "'":
            q = not q
        elif not q and ch == "(":
            d += 1
        elif not q and ch == ")":
            d -= 1
        out.append(d)
    return out


def _clauses(sql: str) -> list[str]:
    return [p for p, _ in _clause_items(sql)]


def _clause_items(sql: str) -> list[tuple[str, bool]]:
    """Predicate texts of WHERE / ON / HAVING clauses, each at its own parenthesis depth: a sub-query's WHERE is
    its own clause, and the outer clause runs past the sub-query to its own end (review C2). With each, whether
    its clause joins predicates with OR at the top (then one predicate alone does not decide the row)."""
    depth = _depths(sql)
    stops = [(m.start(), m.end()) for m in _CLAUSE_STOP.finditer(sql)]
    preds = []
    for m in _CLAUSE_START.finditer(sql):
        if m.start() > 0 and sql[m.start() - 1] in ".#{$":
            continue
        d, i = depth[m.start()], m.end()
        end = len(sql)
        for j in range(i, len(sql)):
            if depth[j] < d:  # the ')' that closes the group this clause is in
                end = j
                break
        for a, b in stops:
            if i <= a < end and depth[a] == d and a != m.start():
                end = a
                break
        joins: list = []
        parts = _split_top(sql[i:end], joins=joins)
        for p in parts:
            p = re.sub(r"\s+", " ", p).strip()
            if p and p.upper() not in ("1=1",) and re.search(r"[<>=!]|\bIN\b|\bLIKE\b|\bBETWEEN\b|\bIS\b|\bEXISTS\b", p, re.I):
                preds.append((p, "OR" in joins))
    return preds


_SQL_IDENT = re.compile(r"(?<![\w$#.:{])([A-Za-z_][\w$#]*)(?:\.([A-Za-z_][\w$#]*))?(?![\w$#])")


def _sql_code_only(sql: str) -> str:
    """SQL without string literals, comments and bind expressions (their words are not columns)."""
    t = re.sub(r"/\*.*?\*/", " ", sql, flags=re.S)
    t = re.sub(r"--[^\n]*", " ", t)
    t = re.sub(r"'(?:[^']|'')*'", " ", t)
    t = re.sub(r"[#$]\{[^}]*\}", " ", t)
    return re.sub(r"<!\[CDATA\[|\]\]>", " ", t)


def sql_facts(sql: str) -> dict:
    """Tables, columns and binds. Columns in any letter case, with or without a table alias; table names,
    their aliases, column aliases (AS x), function names and keywords are not columns."""
    code = _sql_code_only(sql)
    tables = sorted({t.upper() for t in _SQL_TABLE.findall(code)} - {"DUAL"})
    aliases = set()
    for m in re.finditer(r"\b(?:FROM|JOIN|UPDATE|INTO|USING)\s+[A-Za-z_][\w$#.]*\s+(?:AS\s+)?([A-Za-z_][\w$#]*)", code, re.I):
        aliases.add(m.group(1).upper())
    for m in re.finditer(r",\s*[A-Za-z_][\w$#.]*\s+(?:AS\s+)?([A-Za-z_][\w$#]*)\s*(?=,|\bWHERE\b|$)", code, re.I):
        aliases.add(m.group(1).upper())
    for m in re.finditer(r"\bAS\s+([A-Za-z_][\w$#]*)", code, re.I):
        aliases.add(m.group(1).upper())
    aliases -= _SQL_KEYWORDS
    short_tables = {t.split(".")[-1] for t in tables}
    cols = set()
    for m in _SQL_IDENT.finditer(code):
        a, b = m.group(1), m.group(2)
        after = code[m.end():m.end() + 2].lstrip()
        if after.startswith("("):
            continue  # function or procedure call
        if b:
            if b.upper() in short_tables or b.upper() in tables:
                continue  # schema.table
            cols.add(b.upper())
            continue
        w = a.upper()
        if w in _SQL_KEYWORDS or w in short_tables or w in aliases or w.isdigit():
            continue
        cols.add(w)
    binds = sorted(set(re.findall(r"[#$]\{\s*([\w.]+)", sql)))
    return {"tables": tables, "columns": sorted(cols), "binds": binds}


_MAPPER_STATEMENTS = ("select", "insert", "update", "delete")


def mapper_statement(out, el, ns, rel, ln, frags, kind=None) -> dict:
    """One mapper statement: its SQL with includes expanded, its facts and its atoms (appended to out)."""
    st = kind or (el.tag.split("}")[-1] if isinstance(el.tag, str) else "")
    sid = el.get("id", "")
    node = f"sql:{ns}.{sid}" if ns else f"sql:{sid}"
    found: list = []
    sql, tests = _mybatis_sql(el, frags, ns, found=found)
    facts = sql_facts(sql)
    writes = sorted({t.upper() for t in re.findall(r"\b(?:UPDATE|INTO|MERGE\s+INTO|DELETE\s+FROM|DELETE)\s+([A-Za-z_][\w$#]*)", sql, re.I)}
                    - {"FROM"})
    row = {"id": node, "kind": st, "file": rel, "line": ln, "tables": facts["tables"], "writes": writes,
           "columns": facts["columns"], "binds": facts["binds"],
           "includes": [f["refid"] for f in found if f["resolved"]],
           "unresolved_includes": [f["refid"] for f in found if not f["resolved"]],
           "calls": [c.upper() for c in re.findall(r"\bcall\s+([\w$#.]+)", sql, re.I)]
           + [c.upper() for c in _sql_function_calls(sql)]}
    out["statements"].append(row)
    if st == "sql":
        return row  # a fragment's conditions are read where it is included, inside its statement's clauses
    for i, (p, has_or) in enumerate(_clause_items(sql)):
        _sql_atom(out, rel, ln, node, "sql_predicate", p, i, or_joined=has_or)
    for i, m in enumerate(re.finditer(r"\bCASE\b.*?\bEND\b|\b(?:DECODE|NVL2?|COALESCE)\s*\([^()]*(?:\([^()]*\)[^()]*)*\)", sql, re.I | re.S)):
        _sql_atom(out, rel, ln, node, "sql_case", m.group(0), 100 + i)
    for i, t in enumerate(tests):
        parts = _logic_parts(t)  # 'age != null and age >= 65': one atom per part (review M3)
        ors = bool(re.search(r"\|\||\sor\s", t, re.I))
        for k, part in enumerate(parts):
            _sql_atom(out, rel, ln, node, "dynamic_condition", part, 200 + 10 * i + k,
                      or_joined=ors and len(parts) > 1, test=t)
    return row


_SQL_BUILTIN = {"NVL", "NVL2", "DECODE", "COALESCE", "TO_CHAR", "TO_DATE", "TO_NUMBER", "SUBSTR", "TRIM", "COUNT", "SUM",
                "MAX", "MIN", "AVG", "ROUND", "TRUNC", "FLOOR", "CEIL", "ABS", "MOD", "LENGTH", "UPPER", "LOWER", "INSTR",
                "REPLACE", "ADD_MONTHS", "MONTHS_BETWEEN", "LAST_DAY", "LPAD", "RPAD", "ROW_NUMBER", "RANK", "DENSE_RANK",
                "LISTAGG", "CAST", "EXISTS", "IN", "NOT", "AND", "OR", "VALUES", "OVER", "PARTITION", "SYSDATE", "GREATEST",
                "LEAST", "EXTRACT", "REGEXP_LIKE", "REGEXP_SUBSTR", "REGEXP_REPLACE", "NULLIF", "LTRIM", "RTRIM", "CONCAT",
                "WHEN", "THEN", "ELSE", "CASE", "ON", "USING", "INTO", "FROM", "WHERE", "SELECT", "KEEP", "WITHIN", "ANY",
                "ALL", "SOME", "CHR", "ASCII", "NVL", "SIGN", "POWER", "SQRT", "TO_TIMESTAMP", "SYSTIMESTAMP", "NEXT_DAY",
                "COUNT", "XMLAGG", "XMLELEMENT", "LAG", "LEAD", "FIRST_VALUE", "LAST_VALUE", "STDDEV", "VARIANCE", "MEDIAN"}


_PLSQL_BUILTIN = {"RAISE_APPLICATION_ERROR", "DBMS_OUTPUT.PUT_LINE", "SQLERRM", "SQLCODE", "TO_CLOB", "EMPTY_CLOB",
                  "SYS_GUID", "USER", "UID", "NUMBER", "VARCHAR2", "CHAR", "DATE", "INTEGER", "BOOLEAN",
                  "PLS_INTEGER", "RETURN", "LOOP", "WHILE", "IF", "ELSIF", "EXIT", "OPEN", "FETCH", "CLOSE",
                  "EXECUTE", "IMMEDIATE", "DBMS_LOB.SUBSTR", "TABLE", "VARCHAR", "NVARCHAR2", "RAW", "CLOB",
                  "BLOB", "TIMESTAMP", "INTERVAL", "NUMERIC", "DECIMAL", "FLOAT", "SUBSTRB", "LENGTHB"}


def _sql_function_calls(sql: str) -> list[str]:
    """Names called like functions in SQL that are not Oracle built-ins: user functions/procedures, whose
    source is in the database (fetched read-only through the Oracle MCP when no .sql file holds them)."""
    code = _sql_code_only(sql)
    out = []
    for m in re.finditer(r"(?<![\w$#.])([A-Za-z_][\w$#]*(?:\.[A-Za-z_][\w$#]*){0,2})\s*\(", code):
        name = m.group(1).upper()
        if name.split(".")[-1] in _SQL_BUILTIN or name in _SQL_KEYWORDS:
            continue
        out.append(name)
    return sorted(set(out))


def _blank_doctype(text: str) -> str:
    """<!DOCTYPE ...> replaced by spaces of the same length, newlines kept, so line numbers stay true."""
    return re.sub(r"<!DOCTYPE[^>]*>", lambda m: re.sub(r"[^\n]", " ", m.group(0)), text, count=1)


def _profile(profile):
    if profile is None:
        from . import platform
        global _DEFAULT_PROFILE
        if _DEFAULT_PROFILE is None:
            _DEFAULT_PROFILE = platform.load()
        return _DEFAULT_PROFILE
    return profile


_DEFAULT_PROFILE = None


def _screen_facts(root, text, line_of, ex):
    """eXBuilder6 화면의 이벤트 바인딩(컨트롤·이벤트·핸들러)과 다른 화면을 여는 속성. 태그·속성 이름은 프로필 값."""
    local = lambda e: e.tag.split("}")[-1].lower() if isinstance(e.tag, str) else ""  # noqa: E731
    ltags = {t.lower() for t in ex.get("listener_tags") or ()}
    ev_attr, h_attr = ex.get("listener_event_attr", "name"), ex.get("listener_handler_attr", "handler")
    id_attr, app_name = ex.get("control_id_attr", "id"), ex.get("app_control_name", "app")
    refs = {k.lower(): v for k, v in (ex.get("app_ref_attrs") or {}).items()}
    parent = {c: p for p in root.iter() for c in p}
    events, app_refs, controls = [], [], []
    pos = 0
    for el in root.iter():
        lt = local(el)
        if el.get(id_attr) and lt not in ltags:
            controls.append({"id": el.get(id_attr), "type": lt})
        if lt in ltags and el.get(h_attr):
            p = parent.get(el)
            ctl = p.get(id_attr) if p is not None and p.get(id_attr) else app_name
            h = el.get(h_attr)
            at = text.find(f'{h_attr}="{h}"', pos)
            at = at if at >= 0 else text.find(f'{h_attr}="{h}"')
            if at >= 0:
                pos = at + 1
            events.append({"control": ctl, "event": el.get(ev_attr) or "", "handler": h,
                           "line": line_of(len(text[:at].encode("utf-8"))) if at >= 0 else 1})
        for attr in refs.get(lt, ()):
            if el.get(attr):
                app_refs.append({"tag": lt, "app": el.get(attr)})
    return events, app_refs, controls


def scan_xml(src: bytes, rel: str, profile=None) -> dict | None:
    out = {"methods": [], "atoms": [], "calls": [], "strings": [], "submissions": [], "statements": [], "screen": None}
    text = _blank_doctype(src.decode("utf-8", "replace"))
    try:
        root = ET.fromstring(text)
    except ET.ParseError as e:
        return {"error": f"XML 해석 실패: {e}"} | out
    tag = root.tag.split("}")[-1]
    line_of = _lines(src)
    if tag == "sqlMap":
        # iBATIS 2 sqlMap: not read (re-review M1); counted and listed so nobody takes its absence for coverage
        return {"skipped": "iBATIS sqlMap(읽지 않음)", "ibatis_sqlmap": True}
    if tag == "mapper":
        ns = root.get("namespace", "")
        frags = {}
        for el in root:
            if isinstance(el.tag, str) and el.tag.split("}")[-1] == "sql" and el.get("id"):
                frags[f"{ns}.{el.get('id')}" if ns else el.get("id")] = ET.tostring(el, encoding="unicode")
        out["sql_fragments"] = frags
        out["mapper_xml"] = {}
        for el in root:
            st = el.tag.split("}")[-1] if isinstance(el.tag, str) else ""
            if st not in _MAPPER_STATEMENTS + ("sql",):
                continue
            sid = el.get("id", "")
            m = re.search(rf'<{st}\b[^>]*\bid\s*=\s*["\']{re.escape(sid)}["\']', text)
            ln = line_of(len(text[:m.start()].encode("utf-8"))) if m else 1
            row = mapper_statement(out, el, ns, rel, ln, frags, st)
            if row["unresolved_includes"]:
                out["mapper_xml"][row["id"]] = {"xml": ET.tostring(el, encoding="unicode"), "line": ln, "ns": ns,
                                                "kind": st}
        return out
    ex = _profile(profile).get("exbuilder6") or {}
    if tag == "screen" or rel.lower().endswith(tuple(e.lower() for e in ex.get("screen_extensions") or (".clx",))):
        out["screen"] = f"screen:{rel}"
        ev, refs, ctls = _screen_facts(root, text, line_of, ex)
        out["ui_events"], out["app_refs"], out["ui_controls"] = ev, refs, ctls
        for el in root.iter():
            et = el.tag.split("}")[-1] if isinstance(el.tag, str) else ""
            if et.lower() == "submission" and el.get("id"):
                out["submissions"].append({"id": el.get("id"), "action": el.get("action")})
        return out
    return _batch_xml(root, tag, rel, line_of, text, out)


_BATCH_TAGS = {"job", "step", "tasklet", "chunk", "batchlet", "job-detail", "jobdetail", "trigger", "scheduled-tasks",
               "scheduled"}


def _batch_xml(root, tag, rel, line_of, text, out):
    """Spring Batch / JSR-352 job XML, Quartz job data, <task:scheduled>: each job is an entry point that leads to
    the classes it names (bean class, ref, tasklet, reader/processor/writer, job-class)."""
    local = lambda e: e.tag.split("}")[-1] if isinstance(e.tag, str) else ""  # noqa: E731
    if not any(local(e).lower() in _BATCH_TAGS for e in root.iter()):
        return None
    beans = {}
    for e in root.iter():
        if local(e) == "bean" and e.get("id") and e.get("class"):
            beans[e.get("id")] = e.get("class")
    jobs = []
    for e in root.iter():
        lt = local(e).lower()
        if lt == "job" and (e.get("id") or e.get("name")):
            jobs.append((e.get("id") or e.get("name"), e))
        elif lt in ("job-detail", "jobdetail"):
            name = next((c.text for c in e if local(c) == "name" and c.text), None) or e.get("name") or e.get("id")
            if name:
                jobs.append((name.strip(), e))
        elif lt == "scheduled":
            jobs.append((f"{e.get('ref')}.{e.get('method')}", e))
    out["batch_jobs"] = []
    for jid, e in jobs:
        classes, methods = set(), set()
        for x in e.iter():
            for k, v in x.attrib.items():
                kk = k.split("}")[-1]
                if kk in ("ref", "reader", "writer", "processor", "tasklet", "bean", "listener") and v in beans:
                    classes.add(beans[v])
                elif kk in ("class", "job-class", "jobClass") and "." in v:
                    classes.add(v)
            if local(x) in ("job-class", "jobClass") and x.text:
                classes.add(x.text.strip())
        if e.get("method") and e.get("ref") in beans:
            classes.add(beans[e.get("ref")])
            methods.add(e.get("method"))
        pos = text.find(jid)
        ln = line_of(len(text[:pos].encode("utf-8"))) if pos >= 0 else 1
        out["batch_jobs"].append({"id": f"batchjob:{rel}#{jid}", "file": rel, "line": ln,
                                  "classes": sorted(c.split(".")[-1] for c in classes), "methods": sorted(methods),
                                  "classes_fqn": sorted(classes)})
    return out if out["batch_jobs"] else None


# ------------------------------------------------------------------ PL/SQL (packages, procedures, functions, triggers)
_PLSQL_UNIT = re.compile(r"\bCREATE\s+(?:OR\s+REPLACE\s+)?(?:EDITIONABLE\s+|NONEDITIONABLE\s+)?"
                         r"(PACKAGE\s+BODY|PACKAGE|PROCEDURE|FUNCTION|TRIGGER)\s+(?:\"?[\w$#]+\"?\.)?\"?([\w$#]+)\"?", re.I)
_PLSQL_SUB = re.compile(r"^\s*(PROCEDURE|FUNCTION)\s+([\w$#]+)", re.I | re.M)


def _plsql_blank(text: str) -> str:
    """Comments and string contents replaced by spaces of the same length (offsets and lines stay put)."""
    def blank(m):
        return re.sub(r"[^\n]", " ", m.group(0))
    t = re.sub(r"/\*.*?\*/|--[^\n]*", blank, text, flags=re.S)
    return re.sub(r"'(?:[^']|'')*'", lambda m: "'" + " " * (len(m.group(0)) - 2) + "'", t)


_PLSQL_COND = re.compile(r"\b(IF|ELSIF|WHEN)\b", re.I)
_PLSQL_STMT = re.compile(r"\b(SELECT|UPDATE|DELETE|INSERT|MERGE)\b", re.I)


def _plsql_conditions(code: str) -> list[tuple[int, int]]:
    """(start, end) of each IF / ELSIF / WHEN condition up to its THEN. 'END IF' is not a condition, and a WHEN
    whose condition is one bare name is an exception handler (WHEN NO_DATA_FOUND THEN), not a business test."""
    out = []
    for m in _PLSQL_COND.finditer(code):
        if re.search(r"\bEND\s*$", code[max(0, m.start() - 12):m.start()], re.I):
            continue
        t = re.compile(r"\bTHEN\b", re.I).search(code, m.end())
        if t is None or ";" in code[m.end():t.start()]:
            continue
        cond = code[m.end():t.start()]
        if m.group(1).upper() == "WHEN" and re.fullmatch(r"\s*[A-Za-z_][\w$#.]*(?:\s+OR\s+[A-Za-z_][\w$#.]*)*\s*", cond):
            continue
        out.append((m.end(), t.start()))
    return out


_SQLPLUS_END = re.compile(r"^[ \t]*/[ \t]*$", re.M)


def _plsql_statements(code: str) -> list[tuple[int, int]]:
    """(start, end) of each SQL statement in a PL/SQL body, ending at its own semicolon (strings are blanked in
    code, so a ';' inside a literal does not end it); a sub-query stays inside its statement."""
    out, pos = [], 0
    while True:
        m = _PLSQL_STMT.search(code, pos)
        if m is None:
            return out
        end = code.find(";", m.start())
        end = len(code) if end < 0 else end
        out.append((m.start(), end))
        pos = end + 1


def scan_plsql(src: bytes, rel: str) -> dict:
    text = src.decode("utf-8", "replace")
    code = _plsql_blank(text)  # for finding units and keywords: comments and string contents blanked
    nocomment = re.sub(r"/\*.*?\*/|--[^\n]*", lambda m: re.sub(r"[^\n]", " ", m.group(0)), text, flags=re.S)
    line_of = _lines(src)
    out = {"methods": [], "atoms": [], "calls": [], "strings": [], "plsql_units": [], "jobs": []}
    units = list(_PLSQL_UNIT.finditer(code))
    segments = []
    for i, m in enumerate(units):
        kind, name = m.group(1).upper().split()[0], m.group(2).upper()
        end = units[i + 1].start() if i + 1 < len(units) else len(code)
        slash = _SQLPLUS_END.search(code, m.end(), end)   # SQL*Plus의 '/' 줄: 단위가 거기서 끝난다
        if slash:
            end = slash.start()
        if kind == "PACKAGE" and "BODY" in m.group(1).upper():
            subs = list(_PLSQL_SUB.finditer(code, m.end(), end))
            for j, sm in enumerate(subs):
                send = subs[j + 1].start() if j + 1 < len(subs) else end
                segments.append((f"{name}.{sm.group(2).upper()}", "PROCEDURE", sm.start(), send))
        elif kind == "PACKAGE":
            continue  # specification: declarations only
        else:
            segments.append((name, kind, m.start(), end))
    for name, kind, a, b in segments:
        nid = f"plsql:{name}"
        body = code[a:b]
        ln = line_of(len(text[:a].encode("utf-8")))
        facts = sql_facts(body)
        writes = sorted({t.upper() for t in re.findall(r"\b(?:UPDATE|INSERT\s+INTO|MERGE\s+INTO|DELETE\s+FROM)\s+([A-Za-z_][\w$#]*)", body, re.I)})
        calls = sorted({c.upper() for c in re.findall(r"\b([A-Za-z_][\w$#]*(?:\.[A-Za-z_][\w$#]*)?)\s*\(", body)}
                       - _SQL_KEYWORDS)
        unit = {"id": nid, "kind": kind, "file": rel, "line": ln, "tables": facts["tables"],
                "writes": writes, "columns": facts["columns"], "calls": calls,
                "entry": "trigger" if kind == "TRIGGER" else None}
        if kind == "TRIGGER":  # BEFORE INSERT OR UPDATE OF STAT ON T_X: the table writes that fire it (link-1)
            tm = re.search(r"\b(?:BEFORE|AFTER|INSTEAD\s+OF)\b(.*?)\bON\s+(?:\"?[\w$#]+\"?\.)?\"?([\w$#]+)\"?",
                           body, re.I | re.S)
            if tm:
                unit["on_table"] = tm.group(2).upper()
                unit["events"] = sorted({e.upper() for e in re.findall(r"\b(INSERT|UPDATE|DELETE)\b", tm.group(1), re.I)})
        out["plsql_units"].append(unit)
        for i, (cs, ce) in enumerate(_plsql_conditions(body)):
            cond = nocomment[a + cs:a + ce]  # same offsets, string literals kept
            joins: list = []
            preds = _split_top(cond, joins=joins)
            for k, pred in enumerate(preds):
                pl = line_of(len(text[:a + cs].encode("utf-8")))
                _sql_atom(out, rel, pl, nid, "plsql_condition", pred, 1000 * i + k, or_joined="OR" in joins,
                          has_else=bool(re.search(r"\bELSE\b", body[ce:], re.I)) and len(preds) == 1)
        # review M2: loop conditions, EXIT WHEN, ':=' that compares or computes, DECODE/CASE in the body
        for i, m in enumerate(re.finditer(r"\bWHILE\b(.*?)\bLOOP\b|\bEXIT\s+WHEN\b(.*?);", body, re.I | re.S)):
            g = 1 if m.group(1) is not None else 2
            cs, ce = m.start(g), m.end(g)
            joins = []
            preds = _split_top(nocomment[a + cs:a + ce], joins=joins)
            for k, pred in enumerate(preds):
                _sql_atom(out, rel, line_of(len(text[:a + cs].encode("utf-8"))), nid,
                          "plsql_loop" if g == 1 else "plsql_exit", pred, 3000 + 10 * i + k, or_joined="OR" in joins)
        for i, m in enumerate(re.finditer(r"(?<![\w$#.])([A-Za-z_][\w$#.]*)\s*:=\s*([^;]+);", body)):
            rhs = nocomment[a + m.start(2):a + m.end(2)].strip()
            pl = line_of(len(text[:a + m.start()].encode("utf-8")))
            if _top_op(rhs):  # V_OK := V_INCOME <= V_LIMIT;
                _sql_atom(out, rel, pl, nid, "plsql_assign_compare", rhs, 4000 + i)
                out["atoms"][-1]["assigns"] = m.group(1).upper()
            elif re.search(r"[-+*/]|\b(ROUND|TRUNC|FLOOR|CEIL|MOD)\s*\(", _plsql_blank(rhs), re.I):
                _sql_atom(out, rel, pl, nid, "plsql_compute", f"{m.group(1)} := {rhs}", 4000 + i)
                out["atoms"][-1].update(op=":=", assigns=m.group(1).upper())
        for i, m in enumerate(re.finditer(r"\bDECODE\s*\([^()]*(?:\([^()]*\)[^()]*)*\)", body, re.I)):
            _sql_atom(out, rel, line_of(len(text[:a + m.start()].encode("utf-8"))), nid, "sql_case",
                      nocomment[a + m.start():a + m.end()], 8000 + i)
        n = 0
        for ss, se in _plsql_statements(body):
            for p, has_or in _clause_items(nocomment[a + ss:a + se]):
                _sql_atom(out, rel, line_of(len(text[:a + ss].encode("utf-8"))), nid, "sql_predicate", p, 5000 + n,
                          or_joined=has_or)
                n += 1
    for m in re.finditer(r"job_action\s*=>\s*'([^']+)'", text, re.I):
        action = re.sub(r"^\s*(?:BEGIN\s+)?|;?\s*(?:END;?)?\s*$", "", m.group(1), flags=re.I)
        target = re.match(r"([\w$#]+(?:\.[\w$#]+)?)", action)
        if target:
            out["jobs"].append({"id": f"dbjob:{rel}#{target.group(1).upper()}", "file": rel,
                                "line": line_of(len(text[:m.start()].encode("utf-8"))), "target": target.group(1).upper()})
    return out


_SQL_OP = re.compile(r"(<=|>=|<>|!=|==|=|<|>|\bNOT\s+IN\b|\bIN\b|\bNOT\s+LIKE\b|\bLIKE\b|\bBETWEEN\b|\bIS\s+NOT\b|\bIS\b)", re.I)


def _top_op(t: str):
    """The comparison operator at parenthesis depth 0 (a function call's arguments do not count)."""
    depth = _depths(t)
    for m in _SQL_OP.finditer(t):
        if depth[m.start()] == 0:
            return m
    return None


_INCLUDE_MARK = re.compile(r"/\*include ([\w.$#{}]+)\*/")


def _sql_atom(out, rel, ln, node, kind, text, n, or_joined=False, has_else=False, test=None):
    pending = _INCLUDE_MARK.findall(text)  # an include not resolved: kept on the atom, not in its text
    t = re.sub(r"\s+", " ", _INCLUDE_MARK.sub(" ", text)).strip()
    if not t:
        return
    m = _top_op(t)
    facts = sql_facts(t)
    op = re.sub(r"\s+", " ", m.group(1).upper()) if m else ""
    atom = {"id": f"{rel}:{ln}:{node.split(':', 1)[1]}#{n}", "file": rel, "line": ln, "owner": node, "kind": kind,
            "op": {"NOT IN": "NOT_IN"}.get(op, op), "text": t, "context": kind,
            "identifiers": facts["columns"] + facts["binds"],
            "literals": [a or b for a, b in re.findall(r"'([^']*)'|(?<![\w.])(\d+(?:\.\d+)?)\b", t)],
            "binds": facts["binds"]}
    if m and kind not in ("sql_case", "plsql_compute"):
        atom["left"], atom["right"] = t[:m.start()].strip(), t[m.end():].strip()
        # a WHERE / IF predicate holds for the rows (branch) it lets through, unless OR joins it to others;
        # the ELSE of a single-predicate PL/SQL IF is its negation
        ckind = {"plsql_condition": "plsql_if", "plsql_loop": "loop", "plsql_exit": "exit",
                 "plsql_assign_compare": "expression"}.get(kind, "sql")
        atom["cond"] = {"kind": ckind,
                        "then": None if or_joined or ckind == "expression" else True,
                        "else": False if has_else and not or_joined else None,
                        "logic": ["||"] if or_joined else []}
    if test is not None:
        atom["test"] = test
    if pending:
        atom["unresolved_includes"] = pending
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


def _decode_source(src: bytes) -> tuple[bytes, str]:
    """Source as UTF-8 bytes. Korean sources saved as EUC-KR/CP949 are converted, so text and identifiers read
    correctly; byte offsets are taken on the converted bytes."""
    if src.startswith(b"\xef\xbb\xbf"):
        return src[3:], "utf-8-sig"
    try:
        src.decode("utf-8")
        return src, "utf-8"
    except UnicodeDecodeError:
        pass
    try:
        return src.decode("cp949").encode("utf-8"), "cp949"
    except UnicodeDecodeError:
        return src.decode("utf-8", "replace").encode("utf-8"), "utf-8(깨진 바이트 대체)"


def _open_path(path: Path) -> Path:
    """Windows paths of 260 characters or more need the \\\\?\\ prefix to be opened."""
    s = str(path.resolve())
    if os.name == "nt" and len(s) >= 260 and not s.startswith("\\\\?\\"):
        return Path("\\\\?\\" + s)
    return path


def stable_ids(r: dict, rel: str) -> None:
    """Atom IDs from what the atom is, not where it sits: <file>:<owner>:<kind>:<hash of the normalized text>,
    with ~2, ~3 for repeats inside the same owner. Editing other lines of the file keeps the IDs; the line
    number stays a field."""
    import json as _json
    bases = []
    for a in r.get("atoms", []):
        owner = a["owner"].split(":", 1)[-1]
        if owner.startswith(rel):
            owner = owner[len(rel):] or "(file)"
        bases.append(f"{rel}:{owner}:{a['kind']}:" + store.fingerprint(f"{a['op']}|{a['text']}", 8))
    count = {}
    for b in bases:
        count[b] = count.get(b, 0) + 1
    # The same text twice in one owner: every copy is told apart by its branch (then/else, logic, context), so
    # removing one copy does not hand its ID to another (review: '~n' shifted). Copies that are the same even
    # there keep a number; a code rule that cites one records its line and is re-checked when it moves.
    sub, seen = {}, {}
    for a, b in zip(r.get("atoms", []), bases):
        if count[b] == 1:
            a["id"] = b
            continue
        ctx = store.fingerprint(_json.dumps([a.get("cond"), a.get("context")], ensure_ascii=False, sort_keys=True), 4)
        k = f"{b}~{ctx}"
        sub[k] = sub.get(k, 0) + 1
        a["_k"] = k
    for a in r.get("atoms", []):
        k = a.pop("_k", None)
        if k is None:
            continue
        seen[k] = seen.get(k, 0) + 1
        a["id"] = k if sub[k] == 1 else f"{k}.{seen[k]}"


_DB_TYPE_EXT = {"PACKAGE BODY": "pkb", "PACKAGE": "pks", "FUNCTION": "fnc", "PROCEDURE": "prc", "TRIGGER": "trg",
                "TYPE BODY": "plb", "TYPE": "pls"}


def db_source_put(work, rows: list, queried_at: str, query: str = "", source: str = "oracle-mcp") -> dict:
    """PL/SQL fetched read-only from the database (ALL_SOURCE / USER_SOURCE rows: OWNER?, NAME, TYPE, LINE,
    TEXT) written as code/db_source/<OWNER.>NAME.<ext>.sql, with a manifest of when and how it was read, so
    the next scan reads it as '@db/<file>'. The rows are the user's database's own text: kept in the work
    folder only."""
    if not queried_at:
        raise ValueError("queried_at(조회 시각)이 필요합니다: 언제 DB에서 읽었는지 남깁니다")
    groups = {}
    for r in rows:
        k = {str(x).upper(): v for x, v in r.items()}
        missing = [x for x in ("NAME", "TYPE", "LINE", "TEXT") if x not in k]
        if missing:
            raise ValueError(f"ALL_SOURCE 행에 {missing} 열이 없습니다")
        key = (str(k.get("OWNER") or "").upper(), str(k["NAME"]).upper(), str(k["TYPE"]).upper())
        groups.setdefault(key, []).append((int(k["LINE"]), str(k["TEXT"] or "")))
    d = store.path(work, "code_db_source")
    d.mkdir(parents=True, exist_ok=True)
    mp = d / "manifest.json"
    manifest = store.read_json(mp) or {"objects": {}}
    written = []
    for (owner, name, typ), lines in sorted(groups.items()):
        lines.sort()
        nums = [n for n, _ in lines]
        gaps = sorted(set(range(1, max(nums) + 1)) - set(nums))
        body = "".join(t if t.endswith("\n") else t + "\n" for _, t in lines)
        text = "CREATE OR REPLACE " + body.lstrip() + ("/\n" if not body.rstrip().endswith("/") else "")
        obj = f"{owner}.{name}" if owner else name
        fname = f"{obj}.{_DB_TYPE_EXT.get(typ, 'sql')}.sql"
        (d / fname).write_text(text, encoding="utf-8")
        manifest["objects"][f"{obj}|{typ}"] = {"file": fname, "type": typ, "lines": len(lines), "line_gaps": gaps,
                                               "sha256": store.file_digest(d / fname), "queried_at": queried_at,
                                               "query": query, "source": source}
        written.append({"object": obj, "type": typ, "file": fname, "lines": len(lines), "line_gaps": gaps})
    store.write_json(mp, manifest)
    return {"written": written, "manifest": str(mp), "next": "code scan을 다시 실행하면 '@db/' 파일로 읽습니다"}


def scan_file(path: Path, rel: str) -> dict:
    raw = _open_path(path).read_bytes()
    src, enc = _decode_source(raw)
    return scan_bytes(src, rel, enc)


def scan_bytes(src: bytes, rel: str, enc: str = "utf-8", profile=None) -> dict:
    """Facts of one file from its UTF-8 bytes (the decoding policy is the caller's: scan_file, facts.index_file)."""
    low = rel.lower()
    try:
        if low.endswith(".java"):
            r = scan_java(src, rel)
        elif low.endswith(".js"):
            r = scan_js(src, rel)
        elif low.endswith((".xml", ".clx")):
            r = scan_xml(src, rel, profile)
            if r is None:
                return {"skipped": "매퍼·화면·배치 작업이 아닌 XML"}
        elif low.endswith(PLSQL_EXT):
            r = scan_plsql(src, rel)
            if not r["plsql_units"] and not r["jobs"]:
                return {"skipped": "PL/SQL 단위가 없는 SQL 파일"}
        else:
            return {"skipped": "대상 확장자 아님"}
    except Exception as e:  # a file the parser cannot read is a recorded gap, not a crash
        return {"error": f"{type(e).__name__}: {e}"}
    if "error" not in r:
        stable_ids(r, rel)
    if enc != "utf-8":
        r["encoding"] = enc
    return r


def parse_roots(root) -> list[tuple[str, Path]]:
    """--root D:\\src (one system, label '') or several --root online=D:\\ssis-ubu-online --root batch=D:\\ssis-ubu-batch.
    Several roots are separate deployments: files are named <label>/<path> and each is linked on its own."""
    items = [root] if isinstance(root, (str, Path)) else list(root)
    out = []
    for it in items:
        it = str(it)
        label, sep, path = it.partition("=")
        if not sep or not re.fullmatch(r"[A-Za-z][\w-]*", label):
            label, path = "", it
        out.append((label, Path(path).resolve()))
    if len(out) > 1 and (any(not lb for lb, _ in out) or len({lb for lb, _ in out}) != len(out)):
        raise ValueError("소스 최상위가 여럿이면 이름=경로로 서로 다른 이름을 붙입니다 (예: online=D:\\ssis-ubu-online)")
    return out


def _merge_stats(a, b):
    if isinstance(a, bool) or not isinstance(a, (int, list, dict)):
        return a
    if isinstance(a, int):
        return a + b
    if isinstance(a, list):
        return a + b
    return {k: _merge_stats(a[k], b[k]) if k in a and k in b else a.get(k, b.get(k)) for k in {**a, **b}}


_SYSTEM_LOCAL = ("java:", "sql:", "url:", "sub:")  # names that two deployments can both use for different code


def link_systems(results: dict, profile=None) -> tuple[dict, list]:
    """Link each system (file label before the first '/') on its own, so online's CommonDao.select is not batch's.
    The database (@db/ PL/SQL, triggers, jobs) is one, shared by both. A node name used by two systems gets
    '@<label>' in each."""
    labels = sorted({rel.split("/", 1)[0] for rel in results if not rel.startswith("@db/")})
    shared = {rel: r for rel, r in results.items() if rel.startswith("@db/")}
    parts = []
    for lb in labels:
        sub = {rel: r for rel, r in results.items() if rel.startswith(lb + "/")} | shared
        parts.append((lb, *link(sub, profile)))
    owners = {}
    for lb, g, _ in parts:
        for nid in g["nodes"]:
            if nid.startswith(_SYSTEM_LOCAL):
                owners.setdefault(nid, set()).add(lb)
    clash = {nid for nid, lbs in owners.items() if len(lbs) > 1}
    nodes, edges, atoms, stats, seen_atoms = {}, [], [], None, set()
    for lb, g, ats in parts:
        ren = (lambda x, lb=lb: f"{x}@{lb}" if x in clash else x)
        for nid, n in g["nodes"].items():
            nodes[ren(nid)] = n | ({"system": lb} if not nid.startswith(("plsql:", "@db")) else {})
        for e in g["edges"]:
            edges.append(e | {"from": ren(e["from"]), "to": ren(e["to"])})
        for a in ats:
            if a["id"] in seen_atoms:  # @db/ atoms come out of every system's linking
                continue
            seen_atoms.add(a["id"])
            atoms.append(a | {"owner": ren(a["owner"])})
        stats = g["link_stats"] if stats is None else _merge_stats(stats, g["link_stats"])
    uniq, seen = [], set()
    for e in edges:
        k = (e["from"], e["to"], e["via"])
        if k not in seen:
            seen.add(k)
            uniq.append(e)
    stats = dict(stats or {})
    stats["systems"] = labels
    stats["names_in_two_systems"] = len(clash)
    return {"nodes": nodes, "edges": uniq, "link_stats": stats}, atoms


def scan(root, work: str | Path, include=None, exclude=None, progress=None) -> dict:
    roots = parse_roots(root)
    include = include or DEFAULT_INCLUDE
    exclude = DEFAULT_EXCLUDE + list(exclude or [])
    cache_dir = store.path(work, "code_cache")
    cache_dir.mkdir(parents=True, exist_ok=True)
    files, results = [], {}
    excluded, other_ext, long_paths = {}, 0, []
    for label, root in roots:
        for dp, dn, fn in os.walk(root):
            dn[:] = sorted(d for d in dn if d not in (".git", "node_modules"))
            for f in sorted(fn):
                p = Path(dp) / f
                rel = p.relative_to(root).as_posix()
                if label:
                    rel = f"{label}/{rel}"
                if len(str(p)) >= 260:
                    long_paths.append(rel)
                r = "/" + rel
                if not any(fnmatch.fnmatch(r, "*" + x if not x.startswith("*") else x) for x in include):
                    other_ext += 1
                    continue
                hit = next((x for x in exclude if fnmatch.fnmatch(r, x)), None)
                if hit:
                    excluded[hit] = excluded.get(hit, 0) + 1
                    continue
                files.append((p, rel))
    # PL/SQL fetched read-only from the database (Oracle MCP, ALL_SOURCE) by db_source_put: scanned as '@db/...'
    dbdir = store.path(work, "code_db_source")
    if dbdir.is_dir():
        for p in sorted(dbdir.glob("*.sql")):
            files.append((p, f"@db/{p.name}"))
    hits = 0
    for i, (p, rel) in enumerate(files, 1):
        digest = store.file_digest(_open_path(p))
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
    from . import platform
    prof = platform.load(work)  # 작업 폴더 profiles/*.json(사람이 확인한 DAO 래퍼 등)
    graph, atoms = link_systems(results, prof) if len(roots) > 1 else link(results, prof)
    errors = {rel: r["error"] for rel, r in results.items() if "error" in r}
    # technical atoms are not given to Qwen: a fixed sample per reason goes to a person (review M3)
    tech_counts, by_reason = {}, {}
    for a in atoms:
        if a.get("technical"):
            tech_counts[a["technical_reason"]] = tech_counts.get(a["technical_reason"], 0) + 1
            by_reason.setdefault(a["technical_reason"], []).append(a)
    sample = []
    for why in sorted(by_reason):
        rows = sorted(by_reason[why], key=lambda a: store.fingerprint(a["id"]))[:TECH_SAMPLE]
        sample += [{k: a.get(k) for k in ("id", "file", "line", "owner", "kind", "text", "technical_reason")} for a in rows]
    store.write_jsonl(store.path(work, "code_technical_sample"), sample)
    skipped = {}
    for r in results.values():
        if "skipped" in r:
            skipped[r["skipped"]] = skipped.get(r["skipped"], 0) + 1
    summary = {
        "root": str(roots[0][1]) if len(roots) == 1 else {lb: str(pth) for lb, pth in roots},
        "files": len(files), "cache_hits": hits,
        "parsed": sum(1 for r in results.values() if "skipped" not in r and "error" not in r),
        "files_excluded_by_pattern": excluded, "files_other_extension": other_ext, "files_skipped": skipped,
        "long_paths": len(long_paths), "long_path_examples": long_paths[:20],
        "encodings": {e: sum(1 for r in results.values() if r.get("encoding") == e)
                      for e in sorted({r.get("encoding") for r in results.values() if r.get("encoding")})},
        "errors": len(errors), "error_files": dict(list(errors.items())[:100]),
        "atoms": len(atoms), "technical_atoms": sum(1 for a in atoms if a.get("technical")),
        "technical_by_reason": tech_counts, "technical_sample": f"{store.path(work, 'code_technical_sample').name} "
                                                             f"({len(sample)}개: 사람이 표본으로 확인)",
        "nodes": len(graph["nodes"]), "edges": len(graph["edges"]),
        "edges_by_name": sum(1 for e in graph["edges"] if e.get("by_name")),
        "calls_to_library_types": graph["link_stats"]["library_calls"],
        "calls_ambiguous_unlinked": graph["link_stats"]["ambiguous_calls"],
        "actions_to_mappings": {"exact": graph["link_stats"]["actions"]["exact"],
                                "normalized": graph["link_stats"]["actions"]["normalized"],
                                "unmatched": len(graph["link_stats"]["actions"]["unmatched"]),
                                "unmatched_examples": graph["link_stats"]["actions"]["unmatched"][:50]},
        "db_objects_without_source": dict(list(graph["link_stats"]["db_objects_without_source"].items())[:200]),
        "db_objects_without_source_count": len(graph["link_stats"]["db_objects_without_source"]),
        "include_edges": sum(1 for e in graph["edges"] if e["via"] == "include"),
        "unresolved_includes": dict(list(graph["link_stats"]["unresolved_includes"].items())[:100]),
        "ibatis_sqlmap_files": sum(1 for r in results.values() if r.get("ibatis_sqlmap")),
        "dao_calls_linked": graph["link_stats"]["dao_calls"]["linked"],
        "dao_calls_unresolved": graph["link_stats"]["dao_calls"]["unresolved"][:100],
        "dao_calls_unresolved_count": len(graph["link_stats"]["dao_calls"]["unresolved"]),
        "dao_calls_statement_not_found": graph["link_stats"]["dao_calls"]["statement_not_found"][:100],
        "dao_calls_statement_not_found_count": len(graph["link_stats"]["dao_calls"]["statement_not_found"]),
        "dao_learned": graph["link_stats"].get("dao_learned", {}),
        "entries": {k: sum(1 for n in graph["nodes"].values() if n.get("entry") == k)
                    for k in ("screen", "batch", "url_unreferenced", "trigger", "db_job", "batch_job")},
    }
    store.write_jsonl(store.path(work, "code_atoms"), atoms)
    AtomIndex.build(work, atoms)
    store.write_json(store.path(work, "code_graph"), graph | {"summary": summary})
    return summary


class AtomIndex:
    """code/atoms.sqlite: atom lookups by ID without loading the whole ledger (100,000-file sources)."""

    def __init__(self, work):
        import sqlite3
        self.path = store.path(work, "code_atoms").with_suffix(".sqlite")
        src = store.path(work, "code_atoms")
        if not self.path.exists() or (src.exists() and src.stat().st_mtime > self.path.stat().st_mtime):
            AtomIndex.build(work, store.iter_jsonl(src))
        self.db = sqlite3.connect(str(self.path))

    @staticmethod
    def build(work, atoms) -> None:
        import json
        import sqlite3
        p = store.path(work, "code_atoms").with_suffix(".sqlite")
        p.parent.mkdir(parents=True, exist_ok=True)
        tmp = p.with_name(f"{p.name}.{os.getpid()}.tmp")
        if tmp.exists():
            tmp.unlink()
        db = sqlite3.connect(str(tmp))
        db.execute("CREATE TABLE atoms (id TEXT PRIMARY KEY, owner TEXT, body TEXT)")
        db.executemany("INSERT OR REPLACE INTO atoms VALUES (?, ?, ?)",
                       ((a["id"], a["owner"], json.dumps(a, ensure_ascii=False)) for a in atoms))
        db.execute("CREATE INDEX atoms_owner ON atoms(owner)")
        db.commit()
        db.close()
        os.replace(tmp, p)

    # Windows cannot replace a database file another connection holds open: callers close it (with-block)
    def close(self) -> None:
        if getattr(self, "db", None) is not None:
            self.db.close()
            self.db = None

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        self.close()

    def __del__(self):
        self.close()

    def __contains__(self, atom_id) -> bool:
        return self.db.execute("SELECT 1 FROM atoms WHERE id = ?", (atom_id,)).fetchone() is not None

    def get(self, atom_id):
        import json
        row = self.db.execute("SELECT body FROM atoms WHERE id = ?", (atom_id,)).fetchone()
        return json.loads(row[0]) if row else None


def expand_includes(results: dict) -> dict:
    """Second pass for <include refid> that its own file could not resolve (re-review K4): every mapper's
    <sql> fragments together, the statements that waited on one are read again, their atoms replaced in place
    (IDs recomputed for the file, so the rest keep theirs). Returns the refids still unresolved."""
    frags = {}
    for r in results.values():
        frags.update(r.get("sql_fragments") or {})
    unresolved = {}
    for rel, r in list(results.items()):
        waiting = r.get("mapper_xml") or {}
        if not waiting:
            continue
        r = dict(r, statements=list(r["statements"]), atoms=list(r["atoms"]))
        for sid, w in waiting.items():
            out = {"atoms": [], "statements": []}
            row = mapper_statement(out, ET.fromstring(w["xml"]), w["ns"], rel, w["line"], frags, w["kind"])
            r["statements"] = [row if s_["id"] == sid else s_ for s_ in r["statements"]]
            old = [i for i, a in enumerate(r["atoms"]) if a["owner"] == sid]
            at = old[0] if old else len(r["atoms"])
            rest = [a for a in r["atoms"] if a["owner"] != sid]
            at = sum(1 for i, a in enumerate(r["atoms"]) if i < at and a["owner"] != sid)
            r["atoms"] = rest[:at] + out["atoms"] + rest[at:]
            for ref in row["unresolved_includes"]:
                unresolved.setdefault(ref, []).append(sid)
        stable_ids(r, rel)
        results[rel] = r
    return unresolved


def _url_key(u: str) -> str:
    u = u.split("?")[0].split("#")[0].strip()
    u = "/" + u.lstrip("/")
    u = re.sub(r"\.(do|json|ajax|action|xml)$", "", u, flags=re.I)
    return u.rstrip("/") or "/"


def link(results: dict, profile=None) -> tuple[dict, list]:
    """profile: 플랫폼 프로필(없으면 기본 rulekit/platforms). DAO 학습 기준·확인된 래퍼를 쓴다."""
    profile = _profile(profile)
    results = dict(results)
    unresolved_includes = expand_includes(results)
    nodes, edges, atoms = {}, [], []
    methods_by_name, methods_by_class = {}, {}
    implementors, supers_of = {}, {}
    stmts_full, stmts_short = {}, {}
    url_to_methods = {}
    sub_actions = {}
    plsql_units, batch_jobs, db_jobs = {}, [], []
    constants, const_by_simple, const_concat = {}, {}, {}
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
        if r.get("screen") and rel.lower().endswith(".clx.js") and (results.get(rel[:-3]) or {}).get("screen"):
            r.pop("screen")  # Income.clx is in the source too: one screen, Income.clx -> its script
        if r.get("screen"):
            nodes[r["screen"]] = {"type": "screen", "file": rel, "line": 1, "entry": "screen"}
        for u in r.get("plsql_units", []):
            nodes[u["id"]] = {"type": "plsql", "kind": u["kind"], "file": u["file"], "line": u["line"],
                              "tables": u["tables"], "writes": u["writes"], "columns": u["columns"]}
            if u.get("entry"):
                nodes[u["id"]]["entry"] = u["entry"]
            plsql_units[u["id"][6:]] = u
        for j in r.get("batch_jobs", []):
            nodes[j["id"]] = {"type": "batch_job", "file": j["file"], "line": j["line"], "entry": "batch_job"}
            batch_jobs.append(j)
        for j in r.get("jobs", []):
            nodes[j["id"]] = {"type": "db_job", "file": j["file"], "line": j["line"], "entry": "db_job"}
            db_jobs.append(j)
        for k, v in (r.get("constants") or {}).items():
            constants[k] = v
            const_by_simple.setdefault(k.split(".")[-1], set()).add(k)
        for k, v in (r.get("const_concat") or {}).items():
            const_concat[k] = v
            const_by_simple.setdefault(k.split(".")[-1], set()).add(k)
        atoms.extend(r.get("atoms", []))
    for u, ms in url_to_methods.items():
        nodes[f"url:{u}"] = {"type": "url"}
        for m in ms:
            edges.append({"from": f"url:{u}", "to": m, "via": "mapping"})
    # a screen's submission action goes straight to a controller's @RequestMapping (user, 12-11): the same
    # path, or the same once the leading slash, query string, '.do'-style suffix and a context path are set aside
    by_norm = {}
    for u in url_to_methods:
        by_norm.setdefault(_url_key(u), set()).add(u)
    stats_url = {"exact": 0, "normalized": 0, "unmatched": []}
    for sid, acts in sub_actions.items():
        nodes[f"sub:{sid}"] = {"type": "submission"}
        for a in acts:
            nodes.setdefault(f"url:{a}", {"type": "url"})
            edges.append({"from": f"sub:{sid}", "to": f"url:{a}", "via": "action"})
            if a in url_to_methods:
                stats_url["exact"] += 1
                continue
            key = _url_key(a)
            hit = by_norm.get(key) or set()
            if not hit:  # /ssis/income/find.do -> /income/find (one segment of context path)
                tail = "/" + key.split("/", 2)[2] if key.count("/") >= 2 else None
                hit = by_norm.get(tail, set()) if tail else set()
            if len(hit) == 1:
                edges.append({"from": f"url:{a}", "to": f"url:{next(iter(hit))}", "via": "action_mapping"})
                stats_url["normalized"] += 1
            else:
                stats_url["unmatched"].append({"submission": sid, "action": a, "candidates": sorted(hit)})
    # screens -> their script (exactly <name>.js or <stem>.js; a prefix would also catch Income2.js for Income.clx)
    for rel, r in results.items():
        if r.get("screen"):
            for other in (rel + ".js", rel.rsplit(".", 1)[0] + ".js"):  # Income.clx.js or Income.js
                if other in results:
                    edges.append({"from": r["screen"], "to": f"js:{other}", "via": "screen_script"})
            for sub in r.get("submissions", []):
                if sub.get("id"):
                    edges.append({"from": r["screen"], "to": f"sub:{sub['id']}", "via": "declares"})
    # calls
    known_types = set(methods_by_class) | set(supers_of)
    all_method_ids = {m["id"] for r in results.values() for m in r.get("methods", [])}
    js_object_methods = {}  # util.submit.send -> {js:ui/common/util.js#send}
    for rel, r in results.items():
        for path, mid in (r.get("js_objects") or {}).items():
            js_object_methods.setdefault(path, set()).add(mid)
    stats = {"library_calls": 0, "ambiguous_calls": 0, "actions": stats_url}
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
            if c.get("callback"):
                t = f"js:{rel}#{c['name']}"
                if t in all_method_ids and t != c["from"]:
                    edges.append({"from": c["from"], "to": t, "via": "callback", "line": c["line"]})
                continue
            if rel.endswith(".js") and not rtype and recv:
                hit = js_object_methods.get(f"{recv.removeprefix('window.')}.{c['name']}", set()) & all_method_ids
                if hit:
                    for t in sorted(hit):
                        edges.append({"from": c["from"], "to": t, "via": "call", "line": c["line"]})
                    continue
                # app.lookup("x").send(), dsList.getRowCount(): a platform (cpr) object, not a function in the
                # source. Linking it by name would join every send/clear the project defines.
                stats["library_calls"] += 1
                continue
            if rel.endswith(".js") and not rtype and not recv:
                own = f"js:{rel}#{c['name']}"  # a plain call goes to the function of that name in the same file
                if own in all_method_ids and own != c["from"]:
                    edges.append({"from": c["from"], "to": own, "via": "call", "line": c["line"]})
                    continue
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
    # commonDao.select*("ns.id", ...): a first-class edge to the statement it names, or a listed gap
    def const_string(name, cls, seen=()):
        key = name if name in constants or name in const_concat else f"{cls}.{name}"
        if key not in constants and key not in const_concat:
            cand = const_by_simple.get(name.split(".")[-1], set())
            key = next(iter(cand)) if len(cand) == 1 else None
        if key is None or key in seen:
            return None
        if key in constants:
            return constants[key] if isinstance(constants[key], str) else None
        return resolve_parts(const_concat[key], key.split(".")[0], seen + (key,))

    def resolve_parts(parts, cls, seen=()):
        text = ""
        for kind, v in parts:
            if kind == "lit":
                text += v
            elif kind == "name":
                c = const_string(v, cls, seen)
                if c is None:
                    return None
                text += c
            else:
                return None
        return text
    # DAO 호출은 이름으로 정하지 않는다(link-1과 같은 학습, 설계도 §9.4): (받는 형식, 메서드, 인자 위치)마다
    # 문자열 인자가 실제 문장 ID인 건수·비율이 프로필 기준 이상이거나, 사람이 확인한 래퍼(mybatis.dao_methods)면 DAO다.
    mb = (profile or {}).get("mybatis") or {}
    learn_cfg = mb.get("dao_learning") or {"min_hits": 2, "min_ratio": 0.6}
    seeds = {(str(d.get("type", "")).split(".")[-1], d.get("method", ""), int(d.get("arg", 0)))
             for d in mb.get("dao_methods") or ()}
    learn, cands = {}, []
    for rel, r in results.items():
        meths = r.get("methods", [])
        for c in r.get("calls", []):
            if not c.get("str_args") or c.get("mi") is None or c["mi"] >= len(meths):
                continue
            cls = meths[c["mi"]]["class"]
            rt = (c.get("receiver_type") or "").split("<")[0].split(".")[-1]
            tname = rt or "?" + c.get("receiver", "").split(".")[-1]
            for pos, parts in c["str_args"]:
                key = (tname, c["name"], pos)
                sid = resolve_parts([tuple(x) for x in parts], cls)
                cnt = learn.setdefault(key, [0, 0])
                if sid is not None and sid in stmts_full:
                    cnt[0] += 1
                elif sid is not None and _MAPPER_ID.match(sid):
                    cnt[1] += 1
                expr = "".join(v for _, v in parts)
                cands.append((key, c, sid, expr, rel))
    mh, mr = int(learn_cfg.get("min_hits", 2)), float(learn_cfg.get("min_ratio", 0.6))
    dao_keys = {k for k, (h, m) in learn.items() if (h >= mh and h / (h + m) >= mr) or k in seeds}
    stats["dao_learned"] = {f"{k[0]}#{k[1]}@{k[2]}": {"hits": learn[k][0], "misses": learn[k][1]}
                            for k in sorted(dao_keys)}
    dao_unresolved, dao_missing, dao_linked = [], [], 0
    for key, c, sid, expr, rel in cands:
        if key not in dao_keys:
            continue
        if sid is None:
            dao_unresolved.append({"from": c["from"], "line": c["line"], "expr": expr, "file": rel})
        elif sid in stmts_full:
            edges.append({"from": c["from"], "to": stmts_full[sid], "via": "dao_call", "line": c["line"],
                          "method": c["name"]})
            dao_linked += 1
        else:
            dao_missing.append({"from": c["from"], "line": c["line"], "id": sid, "file": rel})
    stats["dao_calls"] = {"linked": dao_linked, "unresolved": dao_unresolved, "statement_not_found": dao_missing}
    # <include refid>: the statement reads the fragment's SQL (K4)
    for rel, r in results.items():
        for s_ in r.get("statements", []):
            for ref in s_.get("includes", []):
                if f"sql:{ref}" in nodes:
                    edges.append({"from": s_["id"], "to": f"sql:{ref}", "via": "include"})
    stats["unresolved_includes"] = {k: sorted(set(v)) for k, v in sorted(unresolved_includes.items())}
    # MyBatis mapper interface: IncomeMapper.findInputs() runs <mapper namespace="...IncomeMapper"> id="findInputs"
    for full, sid in stmts_full.items():
        if "." in full:
            ns, stid = full.rsplit(".", 1)
            jm = f"java:{ns.split('.')[-1]}.{stid}"
            if jm in nodes:
                edges.append({"from": jm, "to": sid, "via": "mapper_interface"})
    # SQL statements and PL/SQL units calling PL/SQL units (CALL PKG.PROC, PKG.PROC(...) inside a body)
    def plsql_target(name):
        name = name.upper()
        if name in plsql_units:
            return f"plsql:{name}"
        tail = name.split(".")[-1]
        cand = [k for k in plsql_units if k == tail or k.endswith("." + tail)]
        return f"plsql:{cand[0]}" if len(cand) == 1 else None
    for rel, r in results.items():
        for s_ in r.get("statements", []):
            for c in s_.get("calls", []):
                t = plsql_target(c)
                if t:
                    edges.append({"from": s_["id"], "to": t, "via": "plsql_call"})
        for u in r.get("plsql_units", []):
            pkg = u["id"][6:].split(".")[0] if "." in u["id"][6:] else None
            for c in u.get("calls", []):
                t = plsql_target(c) or (plsql_target(f"{pkg}.{c}") if pkg else None)
                if t and t != u["id"]:
                    edges.append({"from": u["id"], "to": t, "via": "plsql_call"})
    for j in db_jobs:
        t = plsql_target(j["target"])
        if t:
            edges.append({"from": j["id"], "to": t, "via": "db_job"})
    # functions/procedures that SQL or PL/SQL calls with no source in the scan: fetch them read-only from the
    # database (Oracle MCP, ALL_SOURCE) and put them with db_source_put; array element reads look the same,
    # so these are candidates
    no_source = {}
    for rel, r in results.items():
        callers = [(s_["id"], s_.get("calls", [])) for s_ in r.get("statements", [])]
        callers += [(u["id"], u.get("calls", [])) for u in r.get("plsql_units", [])]
        for cid, calls in callers:
            pkg = cid[6:].split(".")[0] if cid.startswith("plsql:") and "." in cid[6:] else None
            for c in calls:
                c = c.upper()
                if c.split(".")[-1] in _SQL_BUILTIN or c in _SQL_KEYWORDS or c in _PLSQL_BUILTIN:
                    continue
                if plsql_target(c) or (pkg and plsql_target(f"{pkg}.{c}")) or f"plsql:{c}" == cid:
                    continue
                no_source.setdefault(c, set()).add(cid)
    stats["db_objects_without_source"] = {k: sorted(v) for k, v in sorted(no_source.items())}
    _BATCH_METHODS = ("execute", "executeInternal", "read", "process", "write", "run", "doExecute")
    for j in batch_jobs:
        for cls in j["classes"]:
            names = j["methods"] or _BATCH_METHODS
            for mname in names:
                for mid in methods_by_class.get(cls, {}).get(mname, ()):
                    edges.append({"from": j["id"], "to": mid, "via": "batch_job"})
    # constants: an atom naming a static final field gets its value (M3)
    for a in atoms:
        if not a["owner"].startswith("java:"):
            continue
        cls = a["owner"][5:].split(".")[0]
        found = {}
        for ident in a.get("identifiers", []):
            key = ident if ident in constants else f"{cls}.{ident}" if f"{cls}.{ident}" in constants else None
            if key is None and len(const_by_simple.get(ident.split(".")[-1], ())) == 1:
                key = next(iter(const_by_simple[ident.split(".")[-1]]))
            if key in constants:  # a concatenated string constant is resolved for DAO IDs only
                found[ident] = constants[key]
        if found:
            a["constants"] = found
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
TECH_SAMPLE = 30  # technical atoms per reason in the review sample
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
