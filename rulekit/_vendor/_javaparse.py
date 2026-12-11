"""Java parser in pure Python whose trees have the shape tree-sitter-java 0.23 gives.

Used by tools/_ts.py where tree-sitter (a compiled package) cannot be installed. Node types, fields,
anonymous tokens, byte offsets and comment placement follow the tree-sitter grammar, so scan_java.py reads
the same facts from either parser; tests/test_portable_parsers_16d.py compares whole trees on sample code.

The parser is a hand-written recursive descent one for Java up to 21 (records, switch expressions, text
blocks, patterns, var). A part it cannot parse becomes an ERROR node (has_error), like tree-sitter's.
"""
from __future__ import annotations

import gc
import re
import sys

try:
    from ._syntax import Node, finish, leaf
except ImportError:  # run as a top-level module
    from _syntax import Node, finish, leaf

# ---------------------------------------------------------------- tokens
_SPACES = rb"\xc2\xa0|\xe3\x80\x80|\xef\xbb\xbf|\xe2\x80[\x80-\x8a\xa8\xa9\xaf]|\xe2\x81\x9f|\xe1\x9a\x80"
_WS = rb"(?:[ \t\r\n\f\v]|" + _SPACES + rb")+"
_NONASCII = rb"(?!" + _SPACES + rb")[\x80-\xff]"  # an identifier byte that does not start a Unicode space
_TOKEN = re.compile(rb"(?P<ws>" + _WS + rb")"
                    rb"|(?P<lc>//[^\n]*)"
                    rb"|(?P<bc>/\*[\s\S]*?(?:\*/|\Z))"
                    rb"|(?P<tb>\"\"\")"
                    rb"|(?P<str>\"(?:[^\"\\\n]|\\[\s\S])*\"?)"
                    rb"|(?P<chr>'(?:[^'\\\n]|\\[\s\S])+'?)"
                    rb"|(?P<num>\.?[0-9])"
                    rb"|(?P<id>(?:[A-Za-z_$]|" + _NONASCII + rb")(?:[A-Za-z0-9_$]|" + _NONASCII + rb")*)"
                    rb"|(?P<op>>>>=|<<=|>>=|>>>|\.\.\.|->|::|\+\+|--|&&|\|\||==|!=|<=|>=|\+=|-=|\*=|/=|&=|\|=|\^=|%="
                    rb"|<<|>>|[(){}\[\];,.@=><!~?:+\-*/&|^%\\#`])"
                    rb"|(?P<other>[\s\S])")

_D = rb"(?:0|[1-9](?:_?[0-9]+(?:_+[0-9]+)*)?)"   # DIGITS
_DD = rb"[0-9]+(?:_[0-9]+)*"                       # DECIMAL_DIGITS
_HD = rb"[0-9A-Fa-f]+(?:_[0-9A-Fa-f]+)*"
_EXP = rb"(?:[eE][-+]?" + _DD + rb")"
_NUMBERS = [  # longest match wins; on a tie the earlier entry (tree-sitter's rule order)
    ("decimal_integer_literal", re.compile(_D + rb"[lL]?")),
    ("hex_integer_literal", re.compile(rb"0[xX]" + _HD + rb"[lL]?")),
    ("octal_integer_literal", re.compile(rb"0[oO]?[0-7]+(?:_[0-7]+)*[lL]?")),
    ("binary_integer_literal", re.compile(rb"0[bB][01]+(?:_[01]+)*[lL]?")),
    ("decimal_floating_point_literal", re.compile(
        rb"(?:" + _DD + rb"\.(?:" + _DD + rb")?" + _EXP + rb"?[fFdD]?"
        rb"|\." + _DD + _EXP + rb"?[fFdD]?"
        rb"|" + _D + rb"[eEpP][-+]?" + _DD + rb"[fFdD]?"
        rb"|" + _D + _EXP + rb"?[fFdD])")),
    ("hex_floating_point_literal", re.compile(
        rb"0[xX](?:" + _HD + rb"\.?|(?:" + _HD + rb")?\." + _HD + rb")(?:[eEpP][-+]?" + _D + rb"[fFdD]?)?")),
]
_ESCAPE = re.compile(rb"\\(?:u\{[0-9a-fA-F]+\}|u[0-9a-fA-F]{4}|x[0-9a-fA-F]{2}|[0-7]{1,3}"
                     rb"|[\xc0-\xdf][\x80-\xbf]|[\xe0-\xef][\x80-\xbf]{2}|[\xf0-\xf7][\x80-\xbf]{3}|[^xu0-7])")

KEYWORDS = {
    "abstract", "assert", "boolean", "break", "byte", "case", "catch", "char", "class", "const", "continue",
    "default", "do", "double", "else", "enum", "extends", "final", "finally", "float", "for", "goto", "if",
    "implements", "import", "instanceof", "int", "interface", "long", "native", "new", "package", "private",
    "protected", "public", "return", "short", "static", "strictfp", "super", "switch", "synchronized", "this",
    "throw", "throws", "transient", "try", "void", "volatile", "while", "true", "false", "null",
}
INTEGRAL = {"byte", "short", "int", "long", "char"}
FLOATING = {"float", "double"}
PRIMITIVE = INTEGRAL | FLOATING | {"boolean"}
MODIFIER_WORDS = {"public", "protected", "private", "abstract", "static", "final", "strictfp", "default",
                  "synchronized", "native", "transient", "volatile", "sealed"}
ASSIGN = {"=", "+=", "-=", "*=", "/=", "&=", "|=", "^=", "%=", "<<=", ">>=", ">>>="}
BINARY = {"||": 4, "&&": 5, "|": 6, "^": 7, "&": 8, "==": 9, "!=": 9, "<": 10, ">": 10, "<=": 10, ">=": 10,
          "instanceof": 10, "<<": 11, ">>": 11, ">>>": 11, "+": 12, "-": 12, "*": 13, "/": 13, "%": 13}
LITERAL_START = {"num", "str", "tb", "chr"}


class ParseError(Exception):
    pass


def tokenize(src: bytes):
    kinds, starts, ends, comments = [], [], [], []
    pos, n = 0, len(src)
    match = _TOKEN.match
    while pos < n:
        m = match(src, pos)
        kind = m.lastgroup
        end = m.end()
        if kind == "ws":
            pos = end
            continue
        if kind in ("lc", "bc"):
            comments.append(leaf("line_comment" if kind == "lc" else "block_comment", pos, end, True))
            pos = end
            continue
        if kind == "tb":
            end = _text_block_end(src, pos + 3)
        elif kind == "num":
            best, best_end = None, pos
            for name, rx in _NUMBERS:
                mm = rx.match(src, pos)
                if mm and mm.end() > best_end:
                    best, best_end = name, mm.end()
            if best is None:  # a lone '.' before a digit cannot happen here; treat '.' as an operator
                kind, end = "op", pos + 1
            else:
                kind, end = "num:" + best, best_end
        kinds.append(kind)
        starts.append(pos)
        ends.append(end)
        pos = end
    kinds.append("eof")
    starts.append(n)
    ends.append(n)
    return kinds, starts, ends, comments


def _text_block_end(src: bytes, pos: int) -> int:
    n = len(src)
    while pos < n:
        if src.startswith(b'"""', pos):
            return pos + 3
        pos += 2 if src[pos] == 0x5C else 1
    return n


# ---------------------------------------------------------------- parser
class JavaParser:
    def __init__(self, src: bytes):
        self.src = src
        self.kinds, self.starts, self.ends, self.comments = tokenize(src)
        self.texts = [src[s:e].decode("latin-1") for s, e in zip(self.starts, self.ends)]
        self.i = 0
        self.sub = 0  # characters of token i already taken ('>' split off '>>' closing type arguments)
        self._match = None

    # ----- token helpers
    def t(self, k: int = 0) -> str:
        j = self.i + k
        if j >= len(self.texts):
            return ""
        return self.texts[j][self.sub:] if k == 0 and self.sub else self.texts[j]

    def mark(self) -> tuple[int, int]:
        return self.i, self.sub

    def reset(self, mark: tuple[int, int]) -> None:
        self.i, self.sub = mark

    def kind(self, k: int = 0) -> str:
        j = self.i + k
        return self.kinds[j] if j < len(self.kinds) else "eof"

    def is_id(self, k: int = 0) -> bool:
        return self.kind(k) == "id" and self.t(k) not in KEYWORDS

    def at(self, *texts) -> bool:
        return self.kinds[self.i] in ("op", "id") and self.t() in texts

    def anon(self) -> Node:
        i = self.i
        if self.kinds[i] == "eof":
            raise ParseError("unexpected end of file")
        start = self.starts[i] + self.sub
        self.i += 1
        self.sub = 0
        return leaf(self.src[start:self.ends[i]].decode("latin-1"), start, self.ends[i])

    def named_leaf(self, type_: str) -> Node:
        i = self.i
        if self.kinds[i] == "eof":
            raise ParseError("unexpected end of file")
        self.i += 1
        return leaf(type_, self.starts[i], self.ends[i], True)

    def expect(self, text: str) -> Node:
        current = self.t()
        if current != text or self.kinds[self.i] not in ("op", "id"):
            if text == ">" and self.kinds[self.i] == "op" and current[:1] == ">" and len(current) > 1:
                start = self.starts[self.i] + self.sub  # '>' out of '>>', '>>>', '>=' closing type arguments
                self.sub += 1
                return leaf(">", start, start + 1)
            raise ParseError(f"expected {text!r} at {self.starts[self.i]}, found {current!r}")
        return self.anon()

    def identifier(self) -> Node:
        if self.kinds[self.i] != "id" or self.texts[self.i] in KEYWORDS:
            raise ParseError(f"expected identifier at {self.starts[self.i]}, found {self.texts[self.i]!r}")
        return self.named_leaf("identifier")

    @staticmethod
    def node(type_: str, parts) -> Node:
        children, fields = [], []
        for part in parts:
            if part is None:
                continue
            if isinstance(part, tuple):
                if part[1] is None:
                    continue
                fields.append(part[0])
                children.append(part[1])
            else:
                fields.append(None)
                children.append(part)
        return Node(type_, children[0].start_byte, children[-1].end_byte, children, fields)

    def matching(self, i: int) -> int:
        """Index of the bracket closing the one at token i (-1 if none)."""
        if self._match is None:
            pairs, stack = {}, []
            opens, closes = {"(": ")", "[": "]", "{": "}"}, {")", "]", "}"}
            for j, (k, x) in enumerate(zip(self.kinds, self.texts)):
                if k != "op":
                    continue
                if x in opens:
                    stack.append(j)
                elif x in closes:
                    while stack and opens[self.texts[stack[-1]]] != x:
                        stack.pop()
                    if stack:
                        pairs[stack.pop()] = j
            self._match = pairs
        return self._match.get(i, -1)

    # ----- program and recovery
    def parse(self) -> Node:
        items = []
        while self.kinds[self.i] != "eof":
            items.append(self.recovering(self.toplevel_item, top=True))
        n = len(self.src)
        start = min([c.start_byte for c in items] + [c.start_byte for c in self.comments] + [n])
        root = Node("program", start, n, items, [None] * len(items))
        return root

    def toplevel_item(self) -> Node:
        if self.at("package") or (self.at("@") and self._annotated_package()):
            return self.package_declaration()
        if self.at("import"):
            return self.import_declaration()
        return self.statement()

    def _annotated_package(self) -> bool:
        j = self.i
        while self.texts[j] == "@" and self.texts[j + 1] != "interface":
            j += 1
            if self.kinds[j] == "id":
                j += 1
            while self.texts[j] == "." and self.kinds[j + 1] == "id":
                j += 2
            if self.texts[j] == "(":
                end = self.matching(j)
                if end < 0:
                    return False
                j = end + 1
        return self.texts[j] == "package"

    def recovering(self, parse, top: bool = False, closers=("}",)) -> Node:
        start = self.i
        try:
            return parse()
        except (ParseError, IndexError, RecursionError):
            self.i = start
            return self.error_node(closers)

    def error_node(self, closers) -> Node:
        """Skip to the end of the current statement: a ';' or before a closing brace, nested brackets whole."""
        first = self.i
        while self.kinds[self.i] != "eof":
            x = self.texts[self.i]
            if self.kinds[self.i] == "op":
                if x in ("(", "[", "{"):
                    end = self.matching(self.i)
                    self.i = end + 1 if end > 0 else self.i + 1
                    if x == "{" and self.i > first + 1:
                        break
                    continue
                if x in closers or x in (")", "]") and self.i > first:
                    if self.i == first:
                        self.i += 1
                    break
                if x == ";":
                    self.i += 1
                    break
            self.i += 1
        last = max(self.i - 1, first)
        children = [leaf(self.texts[j], self.starts[j], self.ends[j]) for j in range(first, last + 1)
                    if self.kinds[j] != "eof"]
        if not children:
            self.i = first + 1
            return leaf("ERROR", self.starts[first], self.ends[first], True)
        err = Node("ERROR", children[0].start_byte, children[-1].end_byte, children, [None] * len(children))
        return err

    # ----- names and annotations
    def name(self) -> Node:
        """_name: identifier or scoped_identifier (package, import, annotation names)."""
        node = self.identifier()
        while self.at(".") and self.is_id(1):
            dot = self.anon()
            node = self.node("scoped_identifier", [("scope", node), dot, ("name", self.identifier())])
        return node

    def package_declaration(self) -> Node:
        parts = []
        while self.at("@"):
            parts.append(self.annotation())
        parts.append(self.expect("package"))
        parts.append(self.name())
        parts.append(self.expect(";"))
        return self.node("package_declaration", parts)

    def import_declaration(self) -> Node:
        parts = [self.expect("import")]
        if self.at("static"):
            parts.append(self.anon())
        node = self.identifier()
        while self.at("."):
            if self.t(1) == "*":
                parts.append(node)
                parts.append(self.anon())
                star = self.anon()
                parts.append(self.node("asterisk", [star]))
                node = None
                break
            dot = self.anon()
            node = self.node("scoped_identifier", [("scope", node), dot, ("name", self.identifier())])
        if node is not None:
            parts.append(node)
        parts.append(self.expect(";"))
        return self.node("import_declaration", parts)

    def annotation(self) -> Node:
        at = self.expect("@")
        name = self.name()
        if self.at("("):
            return self.node("annotation", [at, ("name", name), ("arguments", self.annotation_arguments())])
        return self.node("marker_annotation", [at, ("name", name)])

    def annotation_arguments(self) -> Node:
        parts = [self.expect("(")]
        if not self.at(")"):
            if self.is_id() and self.t(1) == "=":
                while True:
                    key = self.identifier()
                    eq = self.expect("=")
                    parts.append(self.node("element_value_pair", [("key", key), eq, ("value", self.element_value())]))
                    if not self.at(","):
                        break
                    parts.append(self.anon())
            else:
                parts.append(self.element_value())
        parts.append(self.expect(")"))
        return self.node("annotation_argument_list", parts)

    def element_value(self) -> Node:
        if self.at("@"):
            return self.annotation()
        if self.at("{"):
            parts = [self.anon()]
            while not self.at("}"):
                parts.append(self.element_value())
                if self.at(","):
                    parts.append(self.anon())
                else:
                    break
            parts.append(self.expect("}"))
            return self.node("element_value_array_initializer", parts)
        return self.expression()

    def is_annotation_start(self, k: int = 0) -> bool:
        return self.t(k) == "@" and self.kind(k) == "op" and not (self.t(k + 1) == "interface"
                                                                  and self.starts[self.i + k + 1] == self.ends[self.i + k])

    def modifiers(self) -> Node | None:
        parts = []
        while True:
            if self.is_annotation_start():
                parts.append(self.annotation())
            elif self.kind() == "id" and self.t() in MODIFIER_WORDS and not (self.t() == "sealed" and self.t(1) in ("=", ".", "(")):
                if self.t() == "synchronized" and self.t(1) == "(":
                    break
                if self.t() == "default" and self.t(1) in (":", "->"):
                    break
                parts.append(self.anon())
            elif self.t() == "non" and self.t(1) == "-" and self.t(2) == "sealed" \
                    and self.ends[self.i] == self.starts[self.i + 1] and self.ends[self.i + 1] == self.starts[self.i + 2]:
                start = self.starts[self.i]
                self.i += 3
                parts.append(leaf("non-sealed", start, self.ends[self.i - 1]))
            else:
                break
        return self.node("modifiers", parts) if parts else None

    # ----- types
    def type_(self) -> Node:
        if self.is_annotation_start():
            annotations = []
            while self.is_annotation_start():
                annotations.append(self.annotation())
            return self.node("annotated_type", annotations + [self.unannotated_type()])
        return self.unannotated_type()

    def unannotated_type(self) -> Node:
        node = self.simple_type()
        if self.dims_ahead():
            node = self.node("array_type", [("element", node), ("dimensions", self.dimensions())])
        return node

    def dims_ahead(self) -> bool:
        k = 0
        while self.is_annotation_start(k):
            k += 1  # rough: annotations before [] are rare; let dimensions() parse them
            return self.t(k) is not None
        return self.t(k) == "[" and self.t(k + 1) == "]"

    def dimensions(self) -> Node:
        parts = []
        while True:
            save = self.mark()
            annotations = []
            while self.is_annotation_start():
                annotations.append(self.annotation())
            if self.at("[") and self.t(1) == "]":
                parts.extend(annotations)
                parts.append(self.anon())
                parts.append(self.anon())
            else:
                self.reset(save)
                break
        if not parts:
            raise ParseError("expected dimensions")
        return self.node("dimensions", parts)

    def simple_type(self) -> Node:
        x = self.t()
        if self.kind() == "id":
            if x in INTEGRAL:
                return self.node("integral_type", [self.anon()])
            if x in FLOATING:
                return self.node("floating_point_type", [self.anon()])
            if x == "boolean":
                return self.named_leaf("boolean_type")
            if x == "void":
                return self.named_leaf("void_type")
        if not self.is_id():
            raise ParseError(f"expected type at {self.starts[self.i]}")
        node = self.named_leaf("type_identifier")
        while True:
            if self.at("<"):
                node = self.node("generic_type", [node, self.type_arguments()])
            elif self.at(".") and (self.is_id(1) or self.is_annotation_start(1)):
                save = self.mark()
                dot = self.anon()
                annotations = []
                while self.is_annotation_start():
                    annotations.append(self.annotation())
                if not self.is_id():
                    self.reset(save)
                    break
                node = self.node("scoped_type_identifier", [node, dot] + annotations + [self.named_leaf("type_identifier")])
            else:
                break
        return node

    def type_arguments(self) -> Node:
        parts = [self.expect("<")]
        while not (self.t() == ">" or self.t().startswith(">")):
            parts.append(self.wildcard() if self._wildcard_ahead() else self.type_())
            if self.at(","):
                parts.append(self.anon())
            else:
                break
        parts.append(self.expect(">"))
        return self.node("type_arguments", parts)

    def _wildcard_ahead(self) -> bool:
        k = 0
        while self.is_annotation_start(k):
            return self._annotations_then(lambda j: self.texts[j] == "?")
        return self.t() == "?"

    def _annotations_then(self, test) -> bool:
        save = self.mark()
        try:
            while self.is_annotation_start():
                self.annotation()
            return test(self.i)
        except ParseError:
            return False
        finally:
            self.reset(save)

    def wildcard(self) -> Node:
        parts = []
        while self.is_annotation_start():
            parts.append(self.annotation())
        parts.append(self.expect("?"))
        if self.at("extends"):
            parts.append(self.anon())
            parts.append(self.type_())
        elif self.at("super"):
            parts.append(self.named_leaf("super"))
            parts.append(self.type_())
        return self.node("wildcard", parts)

    def type_parameters(self) -> Node:
        parts = [self.expect("<")]
        while True:
            tp = []
            while self.is_annotation_start():
                tp.append(self.annotation())
            if not self.is_id():
                raise ParseError("expected type parameter")
            tp.append(self.named_leaf("type_identifier"))
            if self.at("extends"):
                bound = [self.anon(), self.type_()]
                while self.at("&"):
                    bound.append(self.anon())
                    bound.append(self.type_())
                tp.append(self.node("type_bound", bound))
            parts.append(self.node("type_parameter", tp))
            if self.at(","):
                parts.append(self.anon())
            else:
                break
        parts.append(self.expect(">"))
        return self.node("type_parameters", parts)

    def type_list(self) -> Node:
        parts = [self.type_()]
        while self.at(","):
            parts.append(self.anon())
            parts.append(self.type_())
        return self.node("type_list", parts)

    def try_type_then(self, test, parse=None):
        """Parse a type speculatively; keep it only if test() holds afterwards."""
        save = self.mark()
        try:
            node = (parse or self.unannotated_type)()
            if test():
                return node
        except (ParseError, IndexError):
            pass
        self.reset(save)
        return None

    def restore(self, save) -> None:
        self.reset(save)

    # ----- declarations
    def is_declaration_start(self) -> bool:
        x = self.t()
        if self.kind() != "id" and x != "@":
            return False
        if x in ("class", "interface", "enum"):
            return True
        if x == "@" and self.t(1) == "interface":
            return True
        if x == "record" and self.is_id(1) and self.t(2) in ("(", "<"):
            return True
        return False

    def class_like(self, mods: Node | None) -> Node:
        x = self.t()
        if x == "class":
            return self.class_declaration(mods)
        if x == "interface":
            return self.interface_declaration(mods)
        if x == "enum":
            return self.enum_declaration(mods)
        if x == "record":
            return self.record_declaration(mods)
        if x == "@":
            return self.annotation_type_declaration(mods)
        raise ParseError("expected a type declaration")

    def class_declaration(self, mods) -> Node:
        parts = [mods, self.expect("class"), ("name", self.identifier())]
        if self.at("<"):
            parts.append(("type_parameters", self.type_parameters()))
        if self.at("extends"):
            parts.append(("superclass", self.node("superclass", [self.anon(), self.type_()])))
        if self.at("implements"):
            parts.append(("interfaces", self.node("super_interfaces", [self.anon(), self.type_list()])))
        if self.at("permits"):
            parts.append(("permits", self.node("permits", [self.anon(), self.type_list()])))
        parts.append(("body", self.class_body()))
        return self.node("class_declaration", parts)

    def interface_declaration(self, mods) -> Node:
        parts = [mods, self.expect("interface"), ("name", self.identifier())]
        if self.at("<"):
            parts.append(("type_parameters", self.type_parameters()))
        if self.at("extends"):
            parts.append(self.node("extends_interfaces", [self.anon(), self.type_list()]))
        if self.at("permits"):
            parts.append(("permits", self.node("permits", [self.anon(), self.type_list()])))
        parts.append(("body", self.body("interface_body", self.interface_member)))
        return self.node("interface_declaration", parts)

    def enum_declaration(self, mods) -> Node:
        parts = [mods, self.expect("enum"), ("name", self.identifier())]
        if self.at("implements"):
            parts.append(("interfaces", self.node("super_interfaces", [self.anon(), self.type_list()])))
        parts.append(("body", self.enum_body()))
        return self.node("enum_declaration", parts)

    def enum_body(self) -> Node:
        parts = [self.expect("{")]
        while not self.at(";", "}"):
            if self.kinds[self.i] == "eof":
                raise ParseError("unterminated enum")
            parts.append(self.recovering(self.enum_constant, closers=("}", ";", ",")))
            if self.at(","):
                parts.append(self.anon())
            else:
                break
        if self.at(";"):
            decl = [self.anon()]
            while not self.at("}") and self.kinds[self.i] != "eof":
                decl.append(self.recovering(self.class_member))
            parts.append(self.node("enum_body_declarations", decl))
        parts.append(self.expect("}"))
        return self.node("enum_body", parts)

    def enum_constant(self) -> Node:
        parts = [self.modifiers(), ("name", self.identifier())]
        if self.at("("):
            parts.append(("arguments", self.argument_list()))
        if self.at("{"):
            parts.append(("body", self.class_body()))
        return self.node("enum_constant", parts)

    def record_declaration(self, mods) -> Node:
        parts = [mods, self.anon(), ("name", self.identifier())]
        if self.at("<"):
            parts.append(("type_parameters", self.type_parameters()))
        parts.append(("parameters", self.formal_parameters()))
        if self.at("implements"):
            parts.append(("interfaces", self.node("super_interfaces", [self.anon(), self.type_list()])))
        parts.append(("body", self.class_body()))
        return self.node("record_declaration", parts)

    def annotation_type_declaration(self, mods) -> Node:
        at = self.i
        self.i += 2
        token = leaf("@interface", self.starts[at], self.ends[at + 1])
        parts = [mods, token, ("name", self.identifier()), ("body", self.body("annotation_type_body", self.annotation_member))]
        return self.node("annotation_type_declaration", parts)

    def body(self, type_: str, member) -> Node:
        parts = [self.expect("{")]
        while not self.at("}"):
            if self.kinds[self.i] == "eof":
                raise ParseError("unterminated body")
            parts.append(self.recovering(member))
        parts.append(self.expect("}"))
        return self.node(type_, parts)

    def class_body(self) -> Node:
        return self.body("class_body", self.class_member)

    def class_member(self) -> Node:
        if self.at(";"):
            return self.anon()
        if self.at("{"):
            return self.block()
        if self.at("static") and self.t(1) == "{":
            return self.node("static_initializer", [self.anon(), self.block()])
        mods = self.modifiers()
        if self.is_declaration_start():
            return self.class_like(mods)
        return self.method_or_field(mods, "field_declaration")

    def interface_member(self) -> Node:
        if self.at(";"):
            return self.anon()
        mods = self.modifiers()
        if self.is_declaration_start():
            return self.class_like(mods)
        return self.method_or_field(mods, "constant_declaration")

    def annotation_member(self) -> Node:
        if self.at(";"):
            return self.anon()
        mods = self.modifiers()
        if self.is_declaration_start():
            return self.class_like(mods)
        type_ = self.unannotated_type()
        if self.is_id() and self.t(1) == "(":
            parts = [mods, ("type", type_), ("name", self.identifier()), self.expect("("), self.expect(")")]
            if self.at("[") or self.is_annotation_start():
                parts.append(("dimensions", self.dimensions()))
            if self.at("default"):
                parts.append(self.anon())
                parts.append(("value", self.element_value()))
            parts.append(self.expect(";"))
            return self.node("annotation_type_element_declaration", parts)
        return self.declarators("constant_declaration", mods, type_)

    def method_or_field(self, mods, field_type: str) -> Node:
        type_params = self.type_parameters() if self.at("<") else None
        annotations = []
        if type_params is not None:
            while self.is_annotation_start():
                annotations.append(self.annotation())
        if self.is_id() and self.t(1) == "(":  # constructor
            parts = [mods, ("type_parameters", type_params)] + annotations
            parts += [("name", self.identifier()), ("parameters", self.formal_parameters())]
            if self.at("throws"):
                parts.append(self.throws())
            parts.append(("body", self.constructor_body()))
            return self.node("constructor_declaration", parts)
        if self.is_id() and self.t(1) == "{" and type_params is None:  # record compact constructor
            return self.node("compact_constructor_declaration", [mods, ("name", self.identifier()), ("body", self.block())])
        type_ = self.unannotated_type()
        if (self.is_id() or self.t() in ("record", "yield")) and self.t(1) == "(":
            parts = [mods, ("type_parameters", type_params)] + annotations
            parts += [("type", type_), ("name", self.identifier_or_reserved()), ("parameters", self.formal_parameters())]
            if self.at("[") or (self.is_annotation_start() and self._annotations_then(lambda j: self.texts[j] == "[")):
                parts.append(("dimensions", self.dimensions()))
            if self.at("throws"):
                parts.append(self.throws())
            if self.at(";"):
                parts.append(self.anon())
            else:
                parts.append(("body", self.block()))
            return self.node("method_declaration", parts)
        return self.declarators(field_type, mods, type_)

    def identifier_or_reserved(self) -> Node:
        if self.kind() == "id" and self.t() in ("record", "yield", "sealed", "open", "module", "with"):
            return self.named_leaf("identifier")
        return self.identifier()

    def declarators(self, type_: str, mods, type_node) -> Node:
        parts = [mods, ("type", type_node)]
        while True:
            parts.append(("declarator", self.variable_declarator()))
            if self.at(","):
                parts.append(self.anon())
            else:
                break
        parts.append(self.expect(";"))
        return self.node(type_, parts)

    def variable_declarator(self) -> Node:
        parts = [("name", self.identifier_or_reserved())]
        if self.at("[") or self.is_annotation_start():
            parts.append(("dimensions", self.dimensions()))
        if self.at("="):
            parts.append(self.anon())
            parts.append(("value", self.array_initializer() if self.at("{") else self.expression()))
        return self.node("variable_declarator", parts)

    def array_initializer(self) -> Node:
        parts = [self.expect("{")]
        while not self.at("}"):
            parts.append(self.array_initializer() if self.at("{") else self.expression())
            if self.at(","):
                parts.append(self.anon())
            else:
                break
        parts.append(self.expect("}"))
        return self.node("array_initializer", parts)

    def throws(self) -> Node:
        parts = [self.anon(), self.type_()]
        while self.at(","):
            parts.append(self.anon())
            parts.append(self.type_())
        return self.node("throws", parts)

    def formal_parameters(self) -> Node:
        parts = [self.expect("(")]
        while not self.at(")"):
            parts.append(self.formal_parameter())
            if self.at(","):
                parts.append(self.anon())
            else:
                break
        parts.append(self.expect(")"))
        return self.node("formal_parameters", parts)

    def formal_parameter(self) -> Node:
        mods = self.modifiers()
        type_ = self.unannotated_type()
        if self.at("...") or (self.is_annotation_start() and self._annotations_then(lambda j: self.texts[j] == "...")):
            parts = [mods, type_]
            while self.is_annotation_start():
                parts.append(self.annotation())
            parts.append(self.anon())
            parts.append(self.variable_declarator())
            return self.node("spread_parameter", parts)
        if self.at("this"):
            return self.node("receiver_parameter", [mods, type_, self.named_leaf("this")])
        if self.is_id() and self.t(1) == "." :
            parts = [mods, type_]
            while self.is_id() and self.t(1) == ".":
                parts.append(self.identifier())
                parts.append(self.anon())
            parts.append(self.named_leaf("this"))
            return self.node("receiver_parameter", parts)
        parts = [mods, ("type", type_), ("name", self.identifier_or_reserved())]
        if self.at("[") or self.is_annotation_start():
            parts.append(("dimensions", self.dimensions()))
        return self.node("formal_parameter", parts)

    def constructor_body(self) -> Node:
        parts = [self.expect("{")]
        explicit = self.recovering(self.explicit_constructor_invocation) if self._explicit_ahead() else None
        if explicit is not None:
            parts.append(explicit)
        while not self.at("}"):
            if self.kinds[self.i] == "eof":
                raise ParseError("unterminated constructor")
            parts.append(self.recovering(self.statement))
        parts.append(self.expect("}"))
        return self.node("constructor_body", parts)

    def _explicit_ahead(self) -> bool:
        j = self.i
        if self.texts[j] == "<":
            depth = 0
            while j < len(self.texts):
                if self.texts[j] == "<":
                    depth += 1
                elif self.texts[j].startswith(">"):
                    depth -= len(self.texts[j].rstrip("="))
                    if depth <= 0:
                        j += 1
                        break
                j += 1
        if self.texts[j] in ("this", "super") and self.texts[j + 1] == "(":
            return True
        # outer.super(...)
        k = self.i
        while self.kinds[k] == "id" and self.texts[k] not in KEYWORDS and self.texts[k + 1] == ".":
            k += 2
        return k > self.i and self.texts[k] == "super" and self.texts[k + 1] == "("

    def explicit_constructor_invocation(self) -> Node:
        parts = []
        if self.at("<"):
            parts.append(("type_arguments", self.type_arguments()))
        if self.at("this", "super") and self.t(1) == "(":
            parts.append(("constructor", self.named_leaf(self.t())))
        else:
            obj = self.primary_chain_until_super()
            parts = [("object", obj), self.expect(".")]
            if self.at("<"):
                parts.append(("type_arguments", self.type_arguments()))
            parts.append(("constructor", self.named_leaf("super")))
        parts.append(("arguments", self.argument_list()))
        parts.append(self.expect(";"))
        return self.node("explicit_constructor_invocation", parts)

    def primary_chain_until_super(self) -> Node:
        node = self.identifier()
        while self.at(".") and self.t(1) != "super":
            dot = self.anon()
            node = self.node("field_access", [("object", node), dot, ("field", self.identifier())])
        return node

    # ----- statements
    def block(self) -> Node:
        parts = [self.expect("{")]
        while not self.at("}"):
            if self.kinds[self.i] == "eof":
                raise ParseError("unterminated block")
            parts.append(self.recovering(self.statement))
        parts.append(self.expect("}"))
        return self.node("block", parts)

    def statement(self) -> Node:
        x, k = self.t(), self.kind()
        if k == "op":
            if x == "{":
                return self.block()
            if x == ";":
                return self.anon()
            if x == "@" and not self.is_annotation_start():
                return self.class_like(None)
            if x == "@":
                return self.local_declaration()
        elif k == "id":
            handler = _STATEMENTS.get(x)
            if handler is not None:
                node = handler(self)
                if node is not None:
                    return node
            if (x in MODIFIER_WORDS and x not in ("synchronized", "default")
                    and not (x == "sealed" and (self.t(1) in ASSIGN or self.t(1) in (".", "(", "[", ";", "++", "--", ")"))))\
                    or (x == "non" and self.t(1) == "-" and self.t(2) == "sealed"):
                return self.local_declaration()
            if self.is_declaration_start():
                return self.class_like(None)
            if x not in KEYWORDS and self.t(1) == ":" and self.kind(1) == "op":
                ident = self.identifier()
                colon = self.anon()
                return self.node("labeled_statement", [ident, colon, self.statement()])
            if x in PRIMITIVE or (x not in KEYWORDS and self.local_declaration_ahead()):
                if not (x in PRIMITIVE and self.t(1) in (".", "::")) and not (x in PRIMITIVE and self.t(1) == "[" and not self._prim_decl()):
                    return self.local_declaration()
        return self.expression_statement()

    def _prim_decl(self) -> bool:
        save = self.mark()
        try:
            self.unannotated_type()
            return self.is_id() or self.t() in ("record", "yield")
        except ParseError:
            return False
        finally:
            self.restore(save)

    def local_declaration_ahead(self) -> bool:
        save = self.mark()
        try:
            self.unannotated_type()
            ok = (self.is_id() or (self.kind() == "id" and self.t() in ("record", "yield", "sealed", "open", "module", "with"))) \
                and self.t(1) in ("=", ";", ",", "[", ":") and self.kind(1) == "op"
            return ok
        except (ParseError, IndexError):
            return False
        finally:
            self.restore(save)

    def local_declaration(self) -> Node:
        mods = self.modifiers()
        if self.is_declaration_start():
            return self.class_like(mods)
        type_ = self.unannotated_type()
        return self.declarators("local_variable_declaration", mods, type_)

    def expression_statement(self) -> Node:
        expr = self.expression()
        return self.node("expression_statement", [expr, self.expect(";")])

    def parenthesized(self) -> Node:
        return self.node("parenthesized_expression", [self.expect("("), self.expression(), self.expect(")")])

    def if_statement(self) -> Node:
        # else-if chains are built without recursion (deep chains are common in legacy code)
        heads = []
        while True:
            parts = [self.anon(), ("condition", self.parenthesized()), ("consequence", self.statement())]
            if self.at("else"):
                parts.append(self.anon())
                if self.at("if"):
                    heads.append(parts)
                    continue
                parts.append(("alternative", self.statement()))
            heads.append(parts)
            break
        node = self.node("if_statement", heads[-1])
        for parts in reversed(heads[:-1]):
            node = self.node("if_statement", parts + [("alternative", node)])
        return node

    def while_statement(self) -> Node:
        return self.node("while_statement", [self.anon(), ("condition", self.parenthesized()), ("body", self.statement())])

    def do_statement(self) -> Node:
        parts = [self.anon(), ("body", self.statement()), self.expect("while"), ("condition", self.parenthesized()),
                 self.expect(";")]
        return self.node("do_statement", parts)

    def for_statement(self) -> Node:
        start = self.i
        kw, lp = self.anon(), self.expect("(")
        if self._enhanced_for_ahead():
            parts = [kw, lp, self.modifiers()]
            parts.append(("type", self.unannotated_type()))
            parts.append(("name", self.identifier_or_reserved()))
            if self.at("[") or self.is_annotation_start():
                parts.append(("dimensions", self.dimensions()))
            parts += [self.expect(":"), ("value", self.expression()), self.expect(")"), ("body", self.statement())]
            return self.node("enhanced_for_statement", parts)
        parts = [kw, lp]
        if self.at(";"):
            parts.append(self.anon())
        elif self.t() in ("final", "@") or self.t() in PRIMITIVE or (self.is_id() and self.local_declaration_ahead()):
            parts.append(("init", self.local_declaration()))
        else:
            while True:
                parts.append(("init", self.expression()))
                if self.at(","):
                    parts.append(self.anon())
                else:
                    break
            parts.append(self.expect(";"))
        if not self.at(";"):
            parts.append(("condition", self.expression()))
        parts.append(self.expect(";"))
        while not self.at(")"):
            parts.append(("update", self.expression()))
            if self.at(","):
                parts.append(self.anon())
            else:
                break
        parts.append(self.expect(")"))
        parts.append(("body", self.statement()))
        return self.node("for_statement", parts)

    def _enhanced_for_ahead(self) -> bool:
        close = self.matching(self.i - 1)
        if close < 0:
            return False
        depth = pending = 0
        for j in range(self.i, close):
            x = self.texts[j]
            if self.kinds[j] != "op":
                continue
            if x in ("(", "[", "{"):
                depth += 1
            elif x in (")", "]", "}"):
                depth -= 1
            elif depth:
                continue
            elif x == ";":
                return False
            elif x == "?" and self.texts[j - 1] not in ("<", ","):  # a conditional, not a wildcard
                pending += 1
            elif x == ":":
                if not pending:
                    return True
                pending -= 1
        return False

    def try_statement(self) -> Node:
        kw = self.anon()
        if self.at("("):
            parts = [kw, ("resources", self.resource_specification()), ("body", self.block())]
            kind = "try_with_resources_statement"
        else:
            parts = [kw, ("body", self.block())]
            kind = "try_statement"
        while self.at("catch"):
            parts.append(self.catch_clause())
        if self.at("finally"):
            parts.append(self.node("finally_clause", [self.anon(), self.block()]))
        return self.node(kind, parts)

    def resource_specification(self) -> Node:
        parts = [self.expect("(")]
        while not self.at(")"):
            parts.append(self.resource())
            if self.at(";"):
                parts.append(self.anon())
            else:
                break
        parts.append(self.expect(")"))
        return self.node("resource_specification", parts)

    def resource(self) -> Node:
        save = self.mark()
        if not (self.is_id() and self.t(1) in (";", ")")):
            mods = self.modifiers()
            type_ = self.try_type_then(lambda: (self.is_id() or self.t() in ("record", "yield")) and self.t(1) == "=")
            if type_ is not None:
                parts = [mods, ("type", type_), ("name", self.identifier_or_reserved())]
                if self.at("["):
                    parts.append(("dimensions", self.dimensions()))
                parts += [self.expect("="), ("value", self.expression())]
                return self.node("resource", parts)
            self.restore(save)
        return self.node("resource", [self.postfix(self.primary())])

    def catch_clause(self) -> Node:
        parts = [self.anon(), self.expect("(")]
        mods = self.modifiers()
        types = [self.unannotated_type()]
        while self.at("|"):
            types.append(self.anon())
            types.append(self.unannotated_type())
        param = [mods, self.node("catch_type", types), ("name", self.identifier_or_reserved())]
        if self.at("["):
            param.append(("dimensions", self.dimensions()))
        parts.append(self.node("catch_formal_parameter", param))
        parts.append(self.expect(")"))
        parts.append(("body", self.block()))
        return self.node("catch_clause", parts)

    def return_statement(self) -> Node:
        parts = [self.anon()]
        if not self.at(";"):
            parts.append(self.expression())
        parts.append(self.expect(";"))
        return self.node("return_statement", parts)

    def jump_statement(self, type_: str) -> Node:
        parts = [self.anon()]
        if self.is_id():
            parts.append(self.identifier())
        parts.append(self.expect(";"))
        return self.node(type_, parts)

    def throw_statement(self) -> Node:
        return self.node("throw_statement", [self.anon(), self.expression(), self.expect(";")])

    def synchronized_statement(self):
        if self.t(1) != "(":
            return None
        return self.node("synchronized_statement", [self.anon(), self.parenthesized(), ("body", self.block())])

    def assert_statement(self) -> Node:
        parts = [self.anon(), self.expression()]
        if self.at(":"):
            parts += [self.anon(), self.expression()]
        parts.append(self.expect(";"))
        return self.node("assert_statement", parts)

    def yield_statement(self):
        if self.t(1) in ASSIGN or self.t(1) in (".", "[", "++", "--", ")", ";", ",", "->", "::") or self.t(1) == ":":
            return None
        return self.node("yield_statement", [self.anon(), self.expression(), self.expect(";")])

    def switch_statement(self) -> Node:
        return self.switch_expression()

    def switch_expression(self) -> Node:
        return self.node("switch_expression", [self.anon(), ("condition", self.parenthesized()), ("body", self.switch_block())])

    def switch_block(self) -> Node:
        parts = [self.expect("{")]
        while not self.at("}"):
            if self.kinds[self.i] == "eof":
                raise ParseError("unterminated switch")
            label = self.switch_label()
            if self.at("->"):
                arrow = self.anon()
                if self.at("{"):
                    body = self.block()
                elif self.at("throw"):
                    body = self.throw_statement()
                else:
                    body = self.expression_statement()
                parts.append(self.node("switch_rule", [label, arrow, body]))
                continue
            group = [label]
            group.append(self.expect(":") if self.at(":") else self.expect(","))
            while not self.at("}", "case") and not (self.at("default") and self.t(1) in (":", "->")):
                if self.kinds[self.i] == "eof":
                    raise ParseError("unterminated switch group")
                group.append(self.recovering(self.statement))
            parts.append(self.node("switch_block_statement_group", group))
        parts.append(self.expect("}"))
        return self.node("switch_block", parts)

    def switch_label(self) -> Node:
        if self.at("default"):
            return self.node("switch_label", [self.anon()])
        parts = [self.expect("case")]
        pattern = self.try_pattern()
        if pattern is not None:
            parts.append(pattern)
        else:
            while True:
                parts.append(self.ternary())
                if self.at(",") and not self.t(1) in ("case",):
                    parts.append(self.anon())
                else:
                    break
        if self.kind() == "id" and self.t() == "when":
            parts.append(self.node("guard", [self.anon(), self.expression()]))
        return self.node("switch_label", parts)

    def try_pattern(self):
        save = self.mark()
        try:
            if self.at("final"):
                raise ParseError("rare")
            type_ = self.unannotated_type()
            if self.at("(") and type_.type in ("type_identifier", "scoped_type_identifier", "generic_type"):
                return self.node("pattern", [self.record_pattern(type_)])
            if (self.is_id() or self.t() == "_") and self.t(1) in ("->", ":", "when", ","):
                return self.node("pattern", [self.node("type_pattern", [type_, self.identifier_or_reserved()])])
        except (ParseError, IndexError):
            pass
        self.restore(save)
        return None

    def record_pattern(self, type_) -> Node:
        parts = [type_]
        body = [self.expect("(")]
        while not self.at(")"):
            sub_type = self.unannotated_type()
            if self.at("("):
                body.append(self.record_pattern(sub_type))
            else:
                body.append(self.node("record_pattern_component", [sub_type, self.identifier_or_reserved()]))
            if self.at(","):
                body.append(self.anon())
            else:
                break
        body.append(self.expect(")"))
        parts.append(self.node("record_pattern_body", body))
        return self.node("record_pattern", parts)

    # ----- expressions
    def expression(self) -> Node:
        if self.lambda_ahead():
            return self.lambda_expression()
        left = self.ternary()
        if self.kinds[self.i] == "op" and self.texts[self.i] in ASSIGN:
            op = self.anon()
            return self.node("assignment_expression", [("left", left), ("operator", op), ("right", self.expression())])
        return left

    def lambda_ahead(self) -> bool:
        k = self.kinds[self.i]
        if k == "id":
            return self.texts[self.i + 1] == "->" and self.texts[self.i] not in KEYWORDS
        if k == "op" and self.texts[self.i] == "(":
            close = self.matching(self.i)
            return close > 0 and self.texts[close + 1] == "->"
        return False

    def lambda_expression(self) -> Node:
        if self.at("("):
            close = self.matching(self.i)
            inner = range(self.i + 1, close)
            inferred = close > self.i + 1 and all(
                (self.kinds[j] == "id" and self.texts[j] not in KEYWORDS) if (j - self.i) % 2 == 1 else self.texts[j] == ","
                for j in inner)
            if inferred:
                parts = [self.anon()]
                while not self.at(")"):
                    parts.append(self.identifier_or_reserved())
                    if self.at(","):
                        parts.append(self.anon())
                parts.append(self.expect(")"))
                params = self.node("inferred_parameters", parts)
            else:
                params = self.formal_parameters()
        else:
            params = self.identifier_or_reserved()
        arrow = self.expect("->")
        body = self.block() if self.at("{") else self.expression()
        return self.node("lambda_expression", [("parameters", params), arrow, ("body", body)])

    def ternary(self) -> Node:
        cond = self.binary(0)
        if self.kinds[self.i] == "op" and self.texts[self.i] == "?":
            q = self.anon()
            consequence = self.expression()
            colon = self.expect(":")
            alternative = self.lambda_expression() if self.lambda_ahead() else self.ternary()
            return self.node("ternary_expression", [("condition", cond), q, ("consequence", consequence), colon,
                                                    ("alternative", alternative)])
        return cond

    def binary(self, min_prec: int) -> Node:
        left = self.unary()
        while True:
            x = self.texts[self.i]
            k = self.kinds[self.i]
            prec = BINARY.get(x) if k == "op" or x == "instanceof" else None
            if prec is None or prec < min_prec:
                return left
            if x == "instanceof":
                left = self.instanceof(left)
                continue
            op = self.anon()
            right = self.binary(prec + 1)
            left = self.node("binary_expression", [("left", left), ("operator", op), ("right", right)])

    def instanceof(self, left: Node) -> Node:
        parts = [("left", left), self.anon()]
        if self.at("final"):
            parts.append(self.anon())
        type_ = self.type_()
        if self.at("(") and type_.type in ("type_identifier", "scoped_type_identifier", "generic_type"):
            parts.append(("pattern", self.record_pattern(type_)))
        else:
            parts.append(("right", type_))
            if self.is_id() or (self.kind() == "id" and self.t() in ("record", "yield")):
                parts.append(("name", self.identifier_or_reserved()))
        return self.node("instanceof_expression", parts)

    def unary(self) -> Node:
        x, k = self.texts[self.i], self.kinds[self.i]
        if k == "op":
            if x in ("+", "-", "!", "~"):
                op = self.anon()
                return self.node("unary_expression", [("operator", op), ("operand", self.unary())])
            if x in ("++", "--"):
                op = self.anon()
                return self.node("update_expression", [op, self.unary()])
            if x == "(":
                cast = self.cast()
                if cast is not None:
                    return cast
        node = self.postfix(self.primary())
        while self.kinds[self.i] == "op" and self.texts[self.i] in ("++", "--"):
            node = self.node("update_expression", [node, self.anon()])
        return node

    def cast(self):
        close = self.matching(self.i)
        if close < 0 or self.texts[close + 1] == "->":
            return None
        save = self.mark()
        lp = self.anon()
        types = []
        try:
            types.append(self.type_())
            while self.at("&"):
                types.append(self.anon())
                types.append(self.type_())
            if not self.at(")"):
                raise ParseError("not a cast")
        except (ParseError, IndexError):
            self.restore(save)
            return None
        rp_index = self.i
        nxt, nk = self.texts[rp_index + 1], self.kinds[rp_index + 1]
        primitive = len(types) == 1 and types[0].type in ("integral_type", "floating_point_type", "boolean_type")
        starts_operand = nk in LITERAL_START or nk.startswith("num") or (nk == "id" and (nxt not in KEYWORDS or nxt in (
            "this", "super", "new", "true", "false", "null", "switch") or nxt in PRIMITIVE or nxt == "void")) \
            or (nk == "op" and nxt in ("(", "!", "~", "@"))
        if primitive and nk == "op" and nxt in ("+", "-", "++", "--"):
            starts_operand = True
        if not starts_operand:
            self.restore(save)
            return None
        rp = self.anon()
        parts = [lp]
        for t in types:
            parts.append(("type", t) if t.is_named else t)
        parts.append(rp)
        value = self.lambda_expression() if self.lambda_ahead() else self.unary()
        parts.append(("value", value))
        return self.node("cast_expression", parts)

    def argument_list(self) -> Node:
        parts = [self.expect("(")]
        while not self.at(")"):
            parts.append(self.expression())
            if self.at(","):
                parts.append(self.anon())
            else:
                break
        parts.append(self.expect(")"))
        return self.node("argument_list", parts)

    def string_literal(self) -> Node:
        i = self.i
        self.i += 1
        s, e = self.starts[i], self.ends[i]
        src = self.src
        if src.startswith(b'"""', s):
            return self._text_block(s, e)
        children = [leaf('"', s, s + 1)]
        pos, end = s + 1, (e - 1 if e - s >= 2 and src[e - 1] == 0x22 else e)
        while pos < end:
            if src[pos] == 0x5C:
                m = _ESCAPE.match(src, pos, end)
                stop = m.end() if m else min(pos + 2, end)
                children.append(leaf("escape_sequence", pos, stop, True))
                pos = stop
            else:
                stop = src.find(b"\\", pos, end)
                stop = end if stop < 0 else stop
                children.append(leaf("string_fragment", pos, stop, True))
                pos = stop
        if end < e:
            children.append(leaf('"', e - 1, e))
        return Node("string_literal", s, e, children, [None] * len(children))

    def _text_block(self, s: int, e: int) -> Node:
        src = self.src
        children = [leaf('"""', s, s + 3)]
        pos = s + 3
        end = e - 3 if src.startswith(b'"""', e - 3) and e - 3 >= pos else e
        while pos < end:
            c = src[pos]
            if c == 0x5C:
                nxt = src[pos + 1:pos + 2]
                m = _ESCAPE.match(src, pos, end)
                length = m.end() - pos if m else 2
                if nxt and nxt not in b"bfnrts'\"\\" and length <= 2:
                    pos += 2  # hidden token (line continuation and the like)
                    continue
                children.append(leaf("escape_sequence", pos, pos + length, True))
                pos += length
            elif c == 0x22:
                stop = pos + 1
                while stop < end and src[stop] != 0x22:
                    if src[stop] == 0x5C:
                        if src[stop + 1:stop + 2] == b'"':
                            stop += 2
                            continue
                        break
                    stop += 1
                children.append(leaf("multiline_string_fragment", pos, stop, True))
                pos = stop
            else:
                stop = pos
                while stop < end and src[stop] not in (0x22, 0x5C):
                    stop += 1
                children.append(leaf("multiline_string_fragment", pos, stop, True))
                pos = stop
        if end < e:
            children.append(leaf('"""', end, e))
        return Node("string_literal", s, e, children, [None] * len(children))

    def primary(self) -> Node:
        k, x = self.kinds[self.i], self.texts[self.i]
        if k.startswith("num:"):
            return self.named_leaf(k[4:])
        if k == "str" or k == "tb":
            return self.string_literal()
        if k == "chr":
            return self.named_leaf("character_literal")
        if k == "op":
            if x == "(":
                return self.parenthesized()
            if x == "@":
                raise ParseError("annotation in expression")
            raise ParseError(f"unexpected {x!r} at {self.starts[self.i]}")
        if k != "id":
            raise ParseError(f"unexpected token at {self.starts[self.i]}")
        if x == "true" or x == "false":
            return self.named_leaf(x)
        if x == "null":
            return self.named_leaf("null_literal")
        if x == "this":
            return self.named_leaf("this")
        if x == "super":
            return self.named_leaf("super")
        if x == "new":
            return self.creation(None)
        if x == "switch":
            return self.switch_expression()
        if x in PRIMITIVE or x == "void":
            return self.type_expression()
        if x in KEYWORDS:
            raise ParseError(f"unexpected keyword {x!r} at {self.starts[self.i]}")
        if self.texts[self.i + 1] == "<":
            ref = self.try_type_then(lambda: self.at("::"))
            if ref is not None:
                return self.method_reference(ref)
        if self.texts[self.i + 1] == "(":
            name = self.identifier_or_reserved()
            return self.node("method_invocation", [("name", name), ("arguments", self.argument_list())])
        return self.identifier_or_reserved()

    def type_expression(self) -> Node:
        """int.class, int[].class, int[]::new, void.class."""
        type_ = self.unannotated_type()
        if self.at("::"):
            return self.method_reference(type_)
        dot = self.expect(".")
        return self.node("class_literal", [type_, dot, self.expect("class")])

    def method_reference(self, target: Node) -> Node:
        parts = [target, self.expect("::")]
        if self.at("<"):
            parts.append(self.type_arguments())
        parts.append(self.anon() if self.at("new") else self.identifier_or_reserved())
        return self.node("method_reference", parts)

    def creation(self, outer) -> Node:
        new = self.expect("new")
        type_args = self.type_arguments() if self.at("<") else None
        annotations = []
        while self.is_annotation_start():
            annotations.append(self.annotation())
        type_ = self.simple_type()
        if self.at("[") or (self.is_annotation_start() and self._annotations_then(lambda j: self.texts[j] == "[")):
            parts = [new] + annotations + [("type", type_)]
            if self.t(1) == "]" or self.is_annotation_start():
                parts.append(("dimensions", self.dimensions()))
                parts.append(("value", self.array_initializer()))
            else:
                while True:
                    save = self.mark()
                    ann = []
                    while self.is_annotation_start():
                        ann.append(self.annotation())
                    if self.at("[") and self.t(1) != "]":
                        lb = self.anon()
                        expr = self.expression()
                        parts.append(("dimensions", self.node("dimensions_expr", ann + [lb, expr, self.expect("]")])))
                    else:
                        self.reset(save)
                        break
                if self.at("[") or self.is_annotation_start():
                    save = self.mark()
                    try:
                        parts.append(("dimensions", self.dimensions()))
                    except ParseError:
                        self.reset(save)
            return self.node("array_creation_expression", parts)
        parts = []
        if outer is not None:
            parts += [outer[0], outer[1]]
        parts += [new, ("type_arguments", type_args)] + annotations + [("type", type_), ("arguments", self.argument_list())]
        if self.at("{"):
            parts.append(self.class_body())
        return self.node("object_creation_expression", parts)

    def as_type(self, expr: Node) -> Node:
        """identifier / field_access chain read again as a type (Foo.Bar[].class, a.b.C::new)."""
        if expr.type == "identifier":
            return leaf("type_identifier", expr.start_byte, expr.end_byte, True)
        if expr.type == "field_access" and expr.children[-1].type == "identifier" and len(expr.children) == 3:
            scope = self.as_type(expr.children[0])
            name = expr.children[2]
            return self.node("scoped_type_identifier", [scope, expr.children[1],
                                                        leaf("type_identifier", name.start_byte, name.end_byte, True)])
        raise ParseError("not a type")

    def postfix(self, node: Node) -> Node:
        while True:
            k, x = self.kinds[self.i], self.texts[self.i]
            if k != "op":
                return node
            if x == ".":
                nk, nx = self.kinds[self.i + 1], self.texts[self.i + 1]
                if nx == "new" and nk == "id":
                    dot = self.anon()
                    node = self.creation((node, dot))
                    continue
                if nx == "class" and nk == "id":
                    type_ = self.as_type(node) if node.type in ("identifier", "field_access") else node
                    dot = self.anon()
                    node = self.node("class_literal", [type_, dot, self.anon()])
                    continue
                if nx == "this" and nk == "id":
                    dot = self.anon()
                    node = self.node("field_access", [("object", node), dot, ("field", self.named_leaf("this"))])
                    continue
                if nx == "super" and nk == "id":
                    dot = self.anon()
                    sup = self.named_leaf("super")
                    if self.at("::"):  # Outer.super::m reads Outer.super as a type, as tree-sitter does
                        scope = self.as_type(node) if node.type in ("identifier", "field_access") else node
                        sup = leaf("type_identifier", sup.start_byte, sup.end_byte, True)
                        node = self.method_reference(self.node("scoped_type_identifier", [scope, dot, sup]))
                        continue
                    dot2 = self.expect(".")
                    type_args = self.type_arguments() if self.at("<") else None
                    name = self.identifier_or_reserved()
                    if self.at("("):
                        node = self.node("method_invocation", [("object", node), dot, sup, dot2, ("type_arguments", type_args),
                                                               ("name", name), ("arguments", self.argument_list())])
                    else:
                        node = self.node("field_access", [("object", node), dot, sup, dot2, ("field", name)])
                    continue
                dot = self.anon()
                if self.at("<"):
                    type_args = self.type_arguments()
                    name = self.identifier_or_reserved()
                    node = self.node("method_invocation", [("object", node), dot, ("type_arguments", type_args),
                                                           ("name", name), ("arguments", self.argument_list())])
                    continue
                name = self.identifier_or_reserved()
                if self.at("("):
                    node = self.node("method_invocation", [("object", node), dot, ("name", name),
                                                           ("arguments", self.argument_list())])
                else:
                    node = self.node("field_access", [("object", node), dot, ("field", name)])
                continue
            if x == "[":
                if self.texts[self.i + 1] == "]":  # Foo[].class / Foo[]::new
                    type_ = self.as_type(node) if node.type in ("identifier", "field_access") else node
                    arr = self.node("array_type", [("element", type_), ("dimensions", self.dimensions())])
                    if self.at("::"):
                        node = self.method_reference(arr)
                    else:
                        dot = self.expect(".")
                        node = self.node("class_literal", [arr, dot, self.expect("class")])
                    continue
                lb = self.anon()
                index = self.expression()
                node = self.node("array_access", [("array", node), lb, ("index", index), self.expect("]")])
                continue
            if x == "::":
                node = self.method_reference(node)
                continue
            return node


def _statement_table():
    p = JavaParser
    return {
        "if": p.if_statement, "while": p.while_statement, "do": p.do_statement, "for": p.for_statement,
        "try": p.try_statement, "return": p.return_statement, "throw": p.throw_statement,
        "break": lambda self: self.jump_statement("break_statement"),
        "continue": lambda self: self.jump_statement("continue_statement"),
        "synchronized": p.synchronized_statement, "assert": p.assert_statement, "yield": p.yield_statement,
        "switch": p.switch_statement,
    }


_STATEMENTS = _statement_table()


def parse(src: bytes):
    """tree-sitter-like Tree of Java source bytes (UTF-8)."""
    if sys.getrecursionlimit() < 20000:
        sys.setrecursionlimit(20000)
    enabled = gc.isenabled()
    gc.disable()  # the tree's parent links are cycles: collecting during the build costs more than the build
    try:
        parser = JavaParser(src)
        root = parser.parse()
        return finish(root, src, parser.comments)
    finally:
        if enabled:
            gc.enable()
