"""JavaScript parser in pure Python whose trees have the shape tree-sitter-javascript 0.25 gives.

Used by tools/_ts.py where tree-sitter (a compiled package) cannot be installed. Node types, fields,
anonymous tokens, byte offsets and comment placement follow the tree-sitter grammar, including where its
automatic-semicolon scanner ends a statement (a same-line `// comment` before the line break belongs to the
statement it follows), so scan_exbuilder.py reads the same facts from either parser.
tests/test_portable_parsers_16d.py compares whole trees on sample code.

ES2023 syntax without JSX/TypeScript. A part it cannot parse becomes an ERROR node (has_error).
"""
from __future__ import annotations

import gc
import re
import sys

try:
    from ._syntax import Node, finish, leaf
except ImportError:  # run as a top-level module
    from _syntax import Node, finish, leaf

# ---------------------------------------------------------------- lexing
_SPACE_SEQ = (b"\xc2\xa0", b"\xe3\x80\x80", b"\xef\xbb\xbf", b"\xe2\x80\xa8", b"\xe2\x80\xa9", b"\xe2\x81\xa0",
              b"\xe2\x80\x8b", b"\xe1\x9a\x80", b"\xe2\x80\xaf", b"\xe2\x81\x9f") + tuple(
    b"\xe2\x80" + bytes([c]) for c in range(0x80, 0x8b))
_NONASCII = rb"(?!" + b"|".join(re.escape(s) for s in _SPACE_SEQ) + rb")[\x80-\xff]"
_IDENT = re.compile(rb"(?:[A-Za-z_$]|\\u[0-9a-fA-F]{4}|" + _NONASCII + rb")(?:[A-Za-z0-9_$]|\\u[0-9a-fA-F]{4}|" + _NONASCII + rb")*")
_WS = re.compile(rb"(?:[ \t\r\n\f\v]|" + b"|".join(re.escape(s) for s in _SPACE_SEQ) + rb")+")
_DIG = rb"\d(?:_?\d)*"
_INT = rb"(?:0|0?[1-9](?:_?" + _DIG + rb")?)"
_EXP = rb"(?:[eE][-+]?" + _DIG + rb")"
_NUMBER = re.compile(
    rb"0[xX][0-9a-fA-F](?:_?[0-9a-fA-F])*n?|0[bB][01](?:_?[01])*n?|0[oO][0-7](?:_?[0-7])*n?"
    rb"|" + _INT + rb"\.(?:" + _DIG + rb")?" + _EXP + rb"?"
    rb"|\." + _DIG + _EXP + rb"?"
    rb"|" + _INT + _EXP +
    rb"|" + _DIG + rb"n?")
_PUNCT = re.compile(rb">>>=|\.\.\.|===|!==|\*\*=|<<=|>>=|>>>|&&=|\|\|=|\?\?=|=>|==|!=|<=|>=|&&|\|\||\?\?|\?\.(?![0-9])"
                    rb"|\+\+|--|\+=|-=|\*=|/=|%=|&=|\|=|\^=|\*\*|<<|>>|[{}()\[\];,<>+\-*/%&|^!~?:=.@#]")
_MASTER = re.compile(
    rb"(?P<ws>" + _WS.pattern + rb")"
    rb"|(?P<lc>//[^\n\r]*)"
    rb"|(?P<bc>/\*[\s\S]*?(?:\*/|\Z))"
    rb"|(?P<hb>#![^\n]*)"
    rb"|(?P<id>" + _IDENT.pattern + rb")"
    rb"|(?P<num>" + _NUMBER.pattern + rb")"
    rb"|(?P<q>[\"'])"
    rb"|(?P<bt>`)"
    rb"|(?P<punct>" + _PUNCT.pattern + rb"|[\s\S])")
_ESCAPE = re.compile(rb"\\(?:u\{[0-9a-fA-F]+\}|u[0-9a-fA-F]{4}|x[0-9a-fA-F]{2}|[0-7]{1,3}|\r?\n|\xe2\x80[\xa8\xa9]"
                     rb"|[\xc0-\xdf][\x80-\xbf]|[\xe0-\xef][\x80-\xbf]{2}|[\xf0-\xf7][\x80-\xbf]{3}|[^xu0-7])")

KEYWORDS = {"break", "case", "catch", "class", "const", "continue", "debugger", "default", "delete", "do", "else",
            "export", "extends", "finally", "for", "function", "if", "import", "in", "instanceof", "new", "return",
            "super", "switch", "this", "throw", "try", "typeof", "var", "void", "while", "with", "true", "false",
            "null"}
# words tree-sitter lets stand as identifiers (`_reserved_identifier`, contextual keywords)
SOFT = {"get", "set", "async", "static", "export", "let", "of", "yield", "await", "undefined", "from", "as",
        "target", "meta", "using", "accessor"}
ASSIGN_OPS = {"=", "+=", "-=", "*=", "/=", "%=", "^=", "&=", "|=", ">>=", ">>>=", "<<=", "**=", "&&=", "||=", "??="}
BINARY = {"??": 4, "||": 5, "&&": 6, "|": 7, "^": 8, "&": 9, "==": 10, "!=": 10, "===": 10, "!==": 10,
          "<": 11, ">": 11, "<=": 11, ">=": 11, "instanceof": 11, "in": 11, "<<": 12, ">>": 12, ">>>": 12,
          "+": 13, "-": 13, "*": 14, "/": 14, "%": 14, "**": 15}
UNARY = {"!", "~", "-", "+", "typeof", "void", "delete"}


class ParseError(Exception):
    pass


class Tok:
    __slots__ = ("kind", "start", "end", "text")

    def __init__(self, kind, start, end, text):
        self.kind, self.start, self.end, self.text = kind, start, end, text


class JSParser:
    def __init__(self, src: bytes, start: int = 0, end: int | None = None, comments: list | None = None):
        self.src = src
        self.limit = len(src) if end is None else end
        self.toks: list[Tok] = []
        self.lex_pos = start
        self.i = 0
        self.comments = comments if comments is not None else []
        self._comment_starts: set[int] = {c.start_byte for c in self.comments}
        self.no_in = False
        self.in_async = False

    # ----- lexer
    def _skip(self, pos: int) -> int:
        src, limit = self.src, self.limit
        while pos < limit:
            m = _WS.match(src, pos, limit)
            if m:
                pos = m.end()
                continue
            if src.startswith(b"//", pos):
                end = pos + 2
                while end < limit and src[end] not in (0x0A, 0x0D) and not src.startswith((b"\xe2\x80\xa8", b"\xe2\x80\xa9"), end):
                    end += 1
                self._comment(pos, end)
                pos = end
                continue
            if src.startswith(b"/*", pos):
                end = src.find(b"*/", pos + 2, limit)
                end = limit if end < 0 else end + 2
                self._comment(pos, end)
                pos = end
                continue
            if pos == 0 and src.startswith(b"#!"):
                end = src.find(b"\n")
                end = limit if end < 0 else end
                self._hashbang = leaf("hash_bang_line", 0, end, True)
                pos = end
                continue
            break
        return pos

    def _comment(self, start: int, end: int) -> None:
        if start not in self._comment_starts:
            self._comment_starts.add(start)
            self.comments.append(leaf("comment", start, end, True))

    def _regex_ok(self) -> bool:
        if not self.toks:
            return True
        t = self.toks[-1]
        if t.kind in ("num", "str", "tmpl", "regex"):
            return False
        if t.kind == "id":
            return t.text in KEYWORDS and t.text not in ("this", "super", "true", "false", "null") or t.text in (
                "typeof", "void", "delete", "in", "instanceof", "new", "return", "throw", "case", "do", "else", "yield", "await")
        return t.text not in (")", "]", "}")

    def _lex(self) -> Tok:
        src, limit = self.src, self.limit
        pos = self.lex_pos
        match = _MASTER.match
        while True:
            if pos >= limit:
                self.lex_pos = limit
                return Tok("eof", limit, limit, "")
            m = match(src, pos, limit)
            kind = m.lastgroup
            if kind == "ws":
                pos = m.end()
                continue
            if kind == "lc" or kind == "bc":
                if kind == "bc" and not m.group().endswith(b"*/"):
                    end = limit
                else:
                    end = m.end()
                if kind == "lc":
                    sep = src.find(b"\xe2\x80", pos, end)
                    while sep >= 0 and (sep + 2 >= end or src[sep + 2] not in (0xA8, 0xA9)):
                        sep = src.find(b"\xe2\x80", sep + 1, end)
                    if sep >= 0:
                        end = sep
                self._comment(pos, end)
                pos = end
                continue
            if kind == "hb":
                if pos == 0:
                    self._hashbang = leaf("hash_bang_line", 0, m.end(), True)
                    pos = m.end()
                    continue
                kind = "punct"
            break
        if kind == "id":
            end = m.end()
            tok = Tok("id", pos, end, src[pos:end].decode("utf-8", "replace"))
        elif kind == "num":
            tok = Tok("num", pos, m.end(), "")
        elif kind == "q":
            tok = Tok("str", pos, self._string_end(pos), "")
        elif kind == "bt":
            tok = Tok("tmpl", pos, self._template_end(pos), "")
        else:
            end = m.end()
            text = src[pos:end].decode("latin-1")
            if (text == "/" or text == "/=") and self._regex_ok():
                tok = Tok("regex", pos, self._regex_end(pos), "")
            else:
                tok = Tok("op", pos, end, text)
        self.lex_pos = tok.end
        return tok

    def _string_end(self, pos: int) -> int:
        src, limit = self.src, self.limit
        quote = src[pos]
        p = pos + 1
        while p < limit:
            c = src[p]
            if c == quote:
                return p + 1
            if c == 0x5C:
                p += 2
                continue
            if c in (0x0A, 0x0D):
                return p
            p += 1
        return limit

    def _template_end(self, pos: int) -> int:
        src, limit = self.src, self.limit
        p = pos + 1
        while p < limit:
            c = src[p]
            if c == 0x60:
                return p + 1
            if c == 0x5C:
                p += 2
                continue
            if c == 0x24 and src[p + 1:p + 2] == b"{":
                p = self._balanced(p + 2)
                continue
            p += 1
        return limit

    def _balanced(self, p: int) -> int:
        """Position after the '}' closing a template substitution starting at p."""
        src, limit = self.src, self.limit
        depth = 1
        while p < limit:
            c = src[p]
            if c in (0x22, 0x27):
                p = self._string_end(p)
                continue
            if c == 0x60:
                p = self._template_end(p)
                continue
            if c == 0x2F and src[p + 1:p + 2] == b"/":
                while p < limit and src[p] != 0x0A:
                    p += 1
                continue
            if c == 0x2F and src[p + 1:p + 2] == b"*":
                end = src.find(b"*/", p + 2, limit)
                p = limit if end < 0 else end + 2
                continue
            if c == 0x7B:
                depth += 1
            elif c == 0x7D:
                depth -= 1
                if depth == 0:
                    return p + 1
            p += 1
        return limit

    def _regex_end(self, pos: int) -> int:
        src, limit = self.src, self.limit
        p = pos + 1
        in_class = False
        while p < limit:
            c = src[p]
            if c == 0x5C:
                p += 2
                continue
            if c == 0x0A:
                return p
            if in_class:
                if c == 0x5D:
                    in_class = False
            elif c == 0x5B:
                in_class = True
            elif c == 0x2F:
                p += 1
                while p < limit and (0x61 <= src[p] <= 0x7A):
                    p += 1
                return p
            p += 1
        return limit

    def tok(self, k: int = 0) -> Tok:
        j = self.i + k
        toks = self.toks
        while len(toks) <= j:
            toks.append(self._lex())
        return toks[j]

    def relex_regex(self) -> None:
        """The current '/' or '/=' starts a regular expression (the parser expected an operand)."""
        t = self.tok()
        del self.toks[self.i:]
        self.lex_pos = t.start
        end = self._regex_end(t.start)
        self.toks.append(Tok("regex", t.start, end, ""))
        self.lex_pos = end

    def relex_division(self) -> None:
        """The current token was read as a regular expression but stands where an operator does."""
        t = self.tok()
        del self.toks[self.i:]
        m = _PUNCT.match(self.src, t.start, self.limit)
        self.toks.append(Tok("op", t.start, m.end(), self.src[t.start:m.end()].decode("latin-1")))
        self.lex_pos = m.end()

    def t(self, k: int = 0) -> str:
        j = self.i + k
        toks = self.toks
        while len(toks) <= j:
            toks.append(self._lex())
        return toks[j].text  # '' for strings, numbers, templates, regexes and the end

    def at(self, *texts) -> bool:
        j = self.i
        toks = self.toks
        while len(toks) <= j:
            toks.append(self._lex())
        return toks[j].text in texts

    def is_ident(self, k: int = 0) -> bool:
        tok = self.tok(k)
        return tok.kind == "id" and tok.text not in KEYWORDS

    def anon(self) -> Node:
        t = self.tok()
        if t.kind == "eof":
            raise ParseError("unexpected end of input")
        self.i += 1
        return leaf(self.src[t.start:t.end].decode("latin-1") if t.kind == "op" else t.text, t.start, t.end)

    def named(self, type_: str) -> Node:
        t = self.tok()
        if t.kind == "eof":
            raise ParseError("unexpected end of input")
        self.i += 1
        return leaf(type_, t.start, t.end, True)

    def expect(self, text: str) -> Node:
        if self.t() != text:
            raise ParseError(f"expected {text!r} at {self.tok().start}, found {self.src[self.tok().start:self.tok().end]!r}")
        return self.anon()

    def identifier(self, type_: str = "identifier") -> Node:
        if not self.is_ident():
            raise ParseError(f"expected identifier at {self.tok().start}")
        return self.named(type_)

    def prev_end(self) -> int:
        return self.toks[self.i - 1].end if self.i > 0 else 0

    def mark(self):
        return self.i, len(self.comments)

    def reset(self, mark) -> None:
        self.i = mark[0]

    @staticmethod
    def node(type_: str, parts, end: int | None = None) -> Node:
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
        node = Node(type_, children[0].start_byte, children[-1].end_byte, children, fields)
        if end is not None and end > node.end_byte:
            node.end_byte = end
        return node

    # ----- automatic semicolons (tree-sitter-javascript's external scanner, as observed)
    def _is_space(self, p: int) -> int:
        """Length of a whitespace character at p (0 if none)."""
        c = self.src[p]
        if c in (0x20, 0x09, 0x0A, 0x0D, 0x0B, 0x0C):
            return 1
        if c >= 0x80:
            for s in _SPACE_SEQ:
                if self.src.startswith(s, p):
                    return len(s)
        return 0

    def _skip_ws_comments(self, p: int):
        """Skip whitespace and comments; None when a '/' starts something else."""
        src, n = self.src, self.limit
        while p < n:
            w = self._is_space(p)
            if w:
                p += w
                continue
            if src[p] == 0x2F:
                if src[p + 1:p + 2] == b"/":
                    while p < n and src[p] != 0x0A:
                        p += 1
                    continue
                if src[p + 1:p + 2] == b"*":
                    end = src.find(b"*/", p + 2, n)
                    p = n if end < 0 else end + 2
                    continue
                return None
            break
        return p

    def asi(self, pos: int):
        """Where an automatic semicolon would stand after `pos`, or None."""
        src, n = self.src, self.limit
        while True:
            p = pos
            restart = False
            while True:
                if p >= n:
                    return pos
                c = src[p]
                if c == 0x7D:
                    return pos
                if c == 0x2F:
                    nxt = src[p + 1:p + 2]
                    if nxt == b"*":
                        end = src.find(b"*/", p + 2, n)
                        p = n if end < 0 else end + 2
                        continue
                    if nxt == b"/":
                        q = self._skip_ws_comments(p)
                        if q is not None and q < n and src[q] == 0x7D:
                            return pos
                        while p < n and src[p] not in (0x0A, 0x0D):
                            p += 1
                        pos = p
                        restart = True
                        break
                    return None
                w = self._is_space(p)
                if not w:
                    return None
                if c == 0x0A:
                    return pos if self._after_newline(p + 1) else None
                p += w
            if not restart:
                return None

    def _after_newline(self, p: int) -> bool:
        src, n = self.src, self.limit
        p = self._skip_ws_comments(p)
        if p is None:
            return False
        if p >= n:
            return True
        c = chr(src[p])
        nxt = chr(src[p + 1]) if p + 1 < n else ""
        if c in "`,:;*%><=[(?^|&/":
            return False
        if c == ".":
            return nxt.isdigit()
        if c == "+":
            return nxt == "+"
        if c == "-":
            return nxt == "-"
        if c == "!":
            return nxt != "="
        if c == "i":
            if nxt != "n":
                return True
            after = chr(src[p + 2]) if p + 2 < n else ""
            if not after.isalpha():
                return False
            if src[p + 2:p + 10] != b"stanceof":
                return True
            last = chr(src[p + 10]) if p + 10 < n else ""
            return last.isalpha()
        return True

    def semicolon(self, parts: list):
        """Explicit ';', or the end position of an automatic one. Raises when neither fits."""
        if self.at(";"):
            parts.append(self.anon())
            return None
        end = self.asi(self.prev_end())
        if end is None:
            if self.tok().kind == "eof":
                return self.prev_end()
            raise ParseError(f"missing semicolon at {self.tok().start}")
        return end

    # ----- program and recovery
    def parse_program(self) -> Node:
        items = []
        self._hashbang = None
        self._skip(0)
        if self._hashbang is not None:
            items.append(self._hashbang)
        while self.tok().kind != "eof":
            items.append(self.recovering(self.statement))
        n = len(self.src)
        start = min([c.start_byte for c in items] + [c.start_byte for c in self.comments] + [n])
        return Node("program", start, n, items, [None] * len(items))

    def recovering(self, parse) -> Node:
        start = self.mark()
        try:
            return parse()
        except (ParseError, IndexError, RecursionError):
            self.reset(start)
            return self.error_node()

    def error_node(self) -> Node:
        first = self.i
        depth = 0
        while self.tok().kind != "eof":
            t = self.tok()
            x = t.text if t.kind == "op" else ""
            if x in ("(", "[", "{"):
                depth += 1
            elif x in (")", "]", "}"):
                if depth == 0:
                    if self.i == first:
                        self.i += 1
                    break
                depth -= 1
                if depth == 0 and x == "}":
                    self.i += 1
                    break
            elif x == ";" and depth == 0:
                self.i += 1
                break
            self.i += 1
            if depth == 0 and self.i > first and self.tok().start > self.toks[self.i - 1].end \
                    and b"\n" in self.src[self.toks[self.i - 1].end:self.tok().start] and self.tok().kind == "id" \
                    and self.tok().text in ("var", "let", "const", "function", "if", "for", "while", "return", "class"):
                break
        if self.i == first:
            self.i += 1
        toks = self.toks[first:self.i]
        children = [leaf(self.src[t.start:t.end].decode("latin-1"), t.start, t.end) for t in toks if t.kind != "eof"]
        if not children:
            t = self.toks[first]
            return leaf("ERROR", t.start, max(t.end, t.start), True)
        return Node("ERROR", children[0].start_byte, children[-1].end_byte, children, [None] * len(children))

    # ----- statements
    def statement(self) -> Node:
        t = self.tok()
        if t.kind == "op":
            x = t.text
            if x == "{":
                key = self.tok(1)
                if key.kind in ("id", "str", "num") and self.t(2) == ":":
                    # `{ a: 1 }` is an object: tree-sitter ranks a labeled statement below it
                    mark = self.mark()
                    try:
                        return self.expression_statement()
                    except ParseError:
                        self.reset(mark)
                return self.statement_block()
            if x == ";":
                return self.node("empty_statement", [self.anon()])
            if x == "@":
                return self.class_declaration()
        elif t.kind == "id":
            x = t.text
            handler = _STATEMENTS.get(x)
            if handler is not None:
                node = handler(self)
                if node is not None:
                    return node
            if x == "async" and self.t(1) == "function" and not self._newline_between(0, 1):
                return self.function(declaration=True)
            if x == "let" and (self.is_ident(1) or self.t(1) in ("[", "{")) and not (self.t(1) == "in" or self.t(1) == "instanceof"):
                return self.lexical_declaration()
            if (t.text not in KEYWORDS or t.text in SOFT) and self.t(1) == ":" and self.tok(1).kind == "op":
                label = self.named("statement_identifier")
                colon = self.anon()
                return self.node("labeled_statement", [("label", label), colon, ("body", self.statement())])
        return self.expression_statement()

    def _newline_between(self, a: int, b: int) -> bool:
        return b"\n" in self.src[self.tok(a).end:self.tok(b).start]

    def expression_statement(self) -> Node:
        parts = [self.expressions()]
        end = self.semicolon(parts)
        return self.node("expression_statement", parts, end)

    def statement_block(self, asi: str = "statement") -> Node:
        """`asi` says when tree-sitter's optional semicolon after '}' takes a same-line comment into the block:
        'function' (a function body: always), 'statement' (a statement's block: only when it holds no
        statement), 'none' (try/catch/finally blocks and method bodies), as observed on tree-sitter 0.25."""
        parts = [self.expect("{")]
        statements = 0
        while not self.at("}"):
            if self.tok().kind == "eof":
                raise ParseError("unterminated block")
            parts.append(self.recovering(self.statement))
            statements += 1
        parts.append(self.anon())
        end = None
        if asi == "function" or (asi == "statement" and not statements):
            end = self.asi(self.prev_end())
        return self.node("statement_block", parts, end)

    def function_body(self, is_async: bool) -> Node:
        saved, self.in_async = self.in_async, is_async
        try:
            return self.statement_block("function")
        finally:
            self.in_async = saved

    def variable_declaration(self) -> Node:
        parts = [self.anon()]
        self.declarators(parts)
        end = self.semicolon(parts)
        return self.node("variable_declaration", parts, end)

    def lexical_declaration(self) -> Node:
        parts = [("kind", self.anon())]
        self.declarators(parts)
        end = self.semicolon(parts)
        return self.node("lexical_declaration", parts, end)

    def declarators(self, parts: list) -> None:
        while True:
            parts.append(self.variable_declarator())
            if self.at(","):
                parts.append(self.anon())
            else:
                break

    def variable_declarator(self) -> Node:
        if self.at("[", "{"):
            name = self.binding_pattern()
        else:
            name = self.identifier()
        parts = [("name", name)]
        if self.at("="):
            parts.append(self.anon())
            parts.append(("value", self.assignment()))
        return self.node("variable_declarator", parts)

    def if_statement(self) -> Node:
        heads = []
        while True:
            parts = [self.anon(), ("condition", self.parenthesized()), ("consequence", self.statement())]
            if self.at("else"):
                else_kw = self.anon()
                if self.at("if"):
                    heads.append((parts, else_kw))
                    continue
                parts.append(("alternative", self.node("else_clause", [else_kw, self.statement()])))
            heads.append((parts, None))
            break
        node = self.node("if_statement", heads[-1][0])
        for parts, else_kw in reversed(heads[:-1]):
            node = self.node("if_statement", parts + [("alternative", self.node("else_clause", [else_kw, node]))])
        return node

    def parenthesized(self) -> Node:
        lp = self.expect("(")
        inner = self.expressions()
        return self.node("parenthesized_expression", [lp, inner, self.expect(")")])

    def for_statement(self) -> Node:
        kw = self.anon()
        await_kw = self.anon() if self.at("await") else None
        lp = self.expect("(")
        header = self._for_in_header()
        if header is not None:
            parts = [kw, await_kw, lp] + header + [self.expect(")"), ("body", self.statement())]
            return self.node("for_in_statement", parts)
        parts = [kw, lp]
        if self.at(";"):
            parts.append(("initializer", self.node("empty_statement", [self.anon()])))
        elif self.at("var") or self.at("const") or (self.at("let") and (self.is_ident(1) or self.t(1) in ("[", "{"))):
            kind = self.t()
            decl = [self.anon() if kind == "var" else ("kind", self.anon())]
            self.no_in = True
            try:
                self.declarators(decl)
            finally:
                self.no_in = False
            decl.append(self.expect(";"))
            parts.append(("initializer", self.node("variable_declaration" if kind == "var" else "lexical_declaration", decl)))
        else:
            self.no_in = True
            try:
                init = self.expressions()
            finally:
                self.no_in = False
            parts += [("initializer", init), self.expect(";")]
        if self.at(";"):
            parts.append(("condition", self.node("empty_statement", [self.anon()])))
        else:
            parts += [("condition", self.expressions()), ("condition", self.expect(";"))]
        if not self.at(")"):
            parts.append(("increment", self.expressions()))
        parts += [self.expect(")"), ("body", self.statement())]
        return self.node("for_statement", parts)

    def _for_in_header(self):
        """[kind, left, operator, right] of `for (x in/of y)`, else None (position restored)."""
        save = self.mark()
        try:
            parts = []
            if self.at("var", "let", "const") and (self.is_ident(1) or self.t(1) in ("[", "{")) \
                    and not (self.at("let") and self.t(1) in ("in", "of")):
                parts.append(("kind", self.anon()))
                left = self.binding_pattern() if self.at("[", "{") else self.identifier()
                parts.append(("left", left))
                if self.at("=") and parts[0][1].type == "var":
                    parts.append(self.anon())
                    self.no_in = True
                    try:
                        parts.append(("value", self.assignment()))
                    finally:
                        self.no_in = False
            else:
                self.no_in = True
                try:
                    left = self.lhs_expression()
                finally:
                    self.no_in = False
                if left.type in ("object", "array"):
                    left = self.to_pattern(left)
                parts.append(("left", left))
            if not self.at("in", "of"):
                raise ParseError("not for-in")
            parts.append(("operator", self.anon()))
            parts.append(("right", self.expressions()))
            if not self.at(")"):
                raise ParseError("not for-in")
            return parts
        except ParseError:
            self.reset(save)
            return None

    def lhs_expression(self) -> Node:
        return self.postfix(self.primary(), allow_call=True)

    def while_statement(self) -> Node:
        return self.node("while_statement", [self.anon(), ("condition", self.parenthesized()), ("body", self.statement())])

    def do_statement(self) -> Node:
        parts = [self.anon(), ("body", self.statement()), self.expect("while"), ("condition", self.parenthesized())]
        if self.at(";"):
            parts.append(self.anon())
        return self.node("do_statement", parts)

    def try_statement(self) -> Node:
        parts = [self.anon(), ("body", self.statement_block("none"))]
        if self.at("catch"):
            catch = [self.anon()]
            if self.at("("):
                catch.append(self.anon())
                catch.append(("parameter", self.binding_pattern() if self.at("[", "{") else self.identifier()))
                catch.append(self.expect(")"))
            catch.append(("body", self.statement_block("none")))
            parts.append(("handler", self.node("catch_clause", catch)))
        if self.at("finally"):
            parts.append(("finalizer", self.node("finally_clause", [self.anon(), ("body", self.statement_block("none"))])))
        if len(parts) == 2:
            raise ParseError("try without catch or finally")
        return self.node("try_statement", parts)

    def switch_statement(self) -> Node:
        kw = self.anon()
        value = self.parenthesized()
        body = [self.expect("{")]
        while not self.at("}"):
            if self.tok().kind == "eof":
                raise ParseError("unterminated switch")
            if self.at("case"):
                case = [self.anon(), ("value", self.expressions()), self.expect(":")]
                kind = "switch_case"
            else:
                case = [self.expect("default"), self.expect(":")]
                kind = "switch_default"
            while not self.at("}", "case", "default") or (self.at("default") and self.t(1) != ":"):
                if self.tok().kind == "eof":
                    raise ParseError("unterminated case")
                case.append(("body", self.recovering(self.statement)))
            body.append(self.node(kind, case))
        body.append(self.anon())
        return self.node("switch_statement", [kw, ("value", value), ("body", self.node("switch_body", body))])

    def return_statement(self) -> Node:
        parts = [self.anon()]
        if not self.at(";") and self.asi(self.prev_end()) is None and self.tok().kind != "eof":
            parts.append(self.expressions())
        end = self.semicolon(parts)
        return self.node("return_statement", parts, end)

    def throw_statement(self) -> Node:
        parts = [self.anon(), self.expressions()]
        end = self.semicolon(parts)
        return self.node("throw_statement", parts, end)

    def jump_statement(self, type_: str) -> Node:
        parts = [self.anon()]
        if self.is_ident() and self.asi(self.prev_end()) is None:
            parts.append(("label", self.named("statement_identifier")))
        end = self.semicolon(parts)
        return self.node(type_, parts, end)

    def debugger_statement(self) -> Node:
        parts = [self.anon()]
        end = self.semicolon(parts)
        return self.node("debugger_statement", parts, end)

    def with_statement(self) -> Node:
        return self.node("with_statement", [self.anon(), ("object", self.parenthesized()), ("body", self.statement())])

    def var_statement(self):
        return self.variable_declaration()

    def const_statement(self):
        return self.lexical_declaration()

    def function_statement(self):
        return self.function(declaration=True)

    def class_statement(self):
        return self.class_declaration()

    def import_statement(self):
        if self.t(1) in ("(", "."):
            return None
        parts = [self.anon()]
        if self.tok().kind == "str":
            parts.append(("source", self.string()))
        else:
            clause = []
            if self.is_ident() and not self.at("from"):
                clause.append(self.identifier())
                if self.at(","):
                    clause.append(self.anon())
            if self.at("*"):
                star = self.anon()
                clause.append(self.node("namespace_import", [star, self.expect("as"), self.identifier()]))
            elif self.at("{"):
                clause.append(self.named_imports("named_imports", "import_specifier"))
            if clause:
                parts.append(self.node("import_clause", clause))
            parts.append(self.expect("from"))
            parts.append(("source", self.string()))
        if self.at("with") and self.t(1) == "{":
            kw = self.anon()
            parts.append(self.node("import_attribute", [kw, self.object()]))
        end = self.semicolon(parts)
        return self.node("import_statement", parts, end)

    def named_imports(self, type_: str, spec: str) -> Node:
        parts = [self.expect("{")]
        while not self.at("}"):
            if self.tok().kind == "str":
                name = self.string()
            elif self.at("default"):
                name = self.anon()
            else:
                name = self.named("identifier")
            item = [("name", name)]
            if self.at("as"):
                item.append(self.anon())
                if self.tok().kind == "str":
                    alias = self.string()
                elif self.at("default"):
                    alias = self.anon()
                else:
                    alias = self.named("identifier")
                item.append(("alias", alias))
            parts.append(self.node(spec, item))
            if self.at(","):
                parts.append(self.anon())
            else:
                break
        parts.append(self.expect("}"))
        return self.node(type_, parts)

    def export_statement(self):
        parts = [self.anon()]
        if self.at("default"):
            parts.append(self.anon())
            k = 1 if self.at("async") else 0
            named = self.t(k) == "function" and (self.is_ident(k + 1) or (self.t(k + 1) == "*" and self.is_ident(k + 2)))
            if named:
                parts.append(("declaration", self.function(declaration=True)))
                return self.node("export_statement", parts)
            if self.at("class") and self.is_ident(1) and not self.at("extends"):
                parts.append(("declaration", self.class_declaration()))
                return self.node("export_statement", parts)
            parts.append(("value", self.assignment()))
            end = self.semicolon(parts)
            return self.node("export_statement", parts, end)
        if self.at("*"):
            star = self.anon()
            if self.at("as"):
                parts.append(self.node("namespace_export", [star, self.anon(), self.named("identifier")]))
            else:
                parts.append(star)
            parts.append(self.expect("from"))
            parts.append(("source", self.string()))
            end = self.semicolon(parts)
            return self.node("export_statement", parts, end)
        if self.at("{"):
            parts.append(self.named_imports("export_clause", "export_specifier"))
            if self.at("from"):
                parts.append(self.anon())
                parts.append(("source", self.string()))
            end = self.semicolon(parts)
            return self.node("export_statement", parts, end)
        parts.append(("declaration", self.statement()))
        return self.node("export_statement", parts)

    # ----- functions and classes
    def function(self, declaration: bool) -> Node:
        parts = []
        if self.at("async"):
            parts.append(self.anon())
        parts.append(self.expect("function"))
        generator = self.at("*")
        if generator:
            parts.append(self.anon())
        if self.is_ident() or (self.tok().kind == "id" and self.t() in SOFT):
            parts.append(("name", self.named("identifier")))
        elif declaration:
            raise ParseError("function declaration without a name")
        parts.append(("parameters", self.formal_parameters()))
        parts.append(("body", self.function_body(parts[0].type == "async")))
        if declaration:
            type_ = "generator_function_declaration" if generator else "function_declaration"
        else:
            type_ = "generator_function" if generator else "function_expression"
        return self.node(type_, parts)

    def formal_parameters(self) -> Node:
        parts = [self.expect("(")]
        while not self.at(")"):
            parts.append(self.parameter())
            if self.at(","):
                parts.append(self.anon())
            else:
                break
        parts.append(self.expect(")"))
        return self.node("formal_parameters", parts)

    def parameter(self) -> Node:
        if self.at("..."):
            dots = self.anon()
            return self.node("rest_pattern", [dots, self.binding_target()])
        target = self.binding_target()
        if self.at("="):
            eq = self.anon()
            return self.node("assignment_pattern", [("left", target), eq, ("right", self.assignment())])
        return target

    def binding_target(self) -> Node:
        if self.at("[", "{"):
            return self.binding_pattern()
        if self.tok().kind == "id" and (self.t() not in KEYWORDS or self.t() in SOFT):
            return self.named("undefined" if self.t() == "undefined" else "identifier")
        raise ParseError(f"expected a binding at {self.tok().start}")

    def binding_pattern(self) -> Node:
        if self.at("["):
            parts = [self.anon()]
            while not self.at("]"):
                if self.at(","):
                    parts.append(self.anon())
                    continue
                parts.append(self.parameter())
                if self.at(","):
                    parts.append(self.anon())
                else:
                    break
            parts.append(self.expect("]"))
            return self.node("array_pattern", parts)
        parts = [self.expect("{")]
        while not self.at("}"):
            if self.at("..."):
                dots = self.anon()
                parts.append(self.node("rest_pattern", [dots, self.binding_target()]))
            elif self.tok().kind == "id" and self.t(1) in (",", "}", "="):
                short = self.named("shorthand_property_identifier_pattern")
                if self.at("="):
                    eq = self.anon()
                    parts.append(self.node("object_assignment_pattern", [("left", short), eq, ("right", self.assignment())]))
                else:
                    parts.append(short)
            else:
                key = self.property_name()
                colon = self.expect(":")
                parts.append(self.node("pair_pattern", [("key", key), colon, ("value", self.parameter())]))
            if self.at(","):
                parts.append(self.anon())
            else:
                break
        parts.append(self.expect("}"))
        return self.node("object_pattern", parts)

    def property_name(self) -> Node:
        tok = self.tok()
        if tok.kind == "str":
            return self.string()
        if tok.kind == "num":
            return self.named("number")
        if tok.kind == "op" and tok.text == "[":
            lb = self.anon()
            expr = self.assignment()
            return self.node("computed_property_name", [lb, expr, self.expect("]")])
        if tok.kind == "op" and tok.text == "#":
            return self.private_name()
        if tok.kind == "id":
            return self.named("property_identifier")
        raise ParseError(f"expected a property name at {tok.start}")

    def private_name(self) -> Node:
        hash_tok = self.tok()
        name = self.tok(1)
        if name.kind != "id" or name.start != hash_tok.end:
            raise ParseError("bad private name")
        self.i += 2
        return leaf("private_property_identifier", hash_tok.start, name.end, True)

    def class_declaration(self) -> Node:
        parts = self._decorators()
        parts.append(self.expect("class"))
        parts.append(("name", self.identifier()))
        if self.at("extends"):
            parts.append(self.node("class_heritage", [self.anon(), self.unary_level()]))
        parts.append(("body", self.class_body()))
        end = self.asi(self.prev_end())
        return self.node("class_declaration", parts, end)

    def _decorators(self) -> list:
        parts = []
        while self.at("@"):
            at = self.anon()
            parts.append(("decorator", self.node("decorator", [at, self.postfix(self.primary(), allow_call=True)])))
        return parts

    def class_expression(self) -> Node:
        parts = self._decorators()
        parts.append(self.expect("class"))
        if self.is_ident() and not self.at("extends"):
            parts.append(("name", self.identifier()))
        if self.at("extends"):
            parts.append(self.node("class_heritage", [self.anon(), self.unary_level()]))
        parts.append(("body", self.class_body()))
        return self.node("class", parts)

    def class_body(self) -> Node:
        parts = [self.expect("{")]
        while not self.at("}"):
            if self.tok().kind == "eof":
                raise ParseError("unterminated class")
            if self.at(";"):
                parts.append(self.anon())
                continue
            if self.at("static") and self.t(1) == "{":
                kw = self.anon()
                parts.append(("member", self.node("class_static_block", [kw, ("body", self.statement_block("none"))])))
                continue
            member = self.class_member()
            parts.append(("member", member))
            if member.type == "method_definition":
                if self.at(";"):
                    parts.append(self.anon())
            else:
                tail = []
                end = self.semicolon(tail)
                parts.extend(tail)
                if end is not None and end > member.end_byte:
                    member.end_byte = end
        parts.append(self.expect("}"))
        return self.node("class_body", parts)

    def class_member(self) -> Node:
        parts = self._decorators()
        if self.at("static") and self.t(1) not in ("(", "=", ";", "}"):
            parts.append(self.anon())
        return self.method_or_field(parts, in_class=True)

    def method_or_field(self, parts: list, in_class: bool) -> Node:
        if self.at("async") and self.t(1) not in ("(", "=", ";", "}", ",", ":") and not self._newline_between(0, 1):
            parts.append(self.anon())
        if self.at("*"):
            parts.append(self.anon())
        elif self.at("get", "set") and self.t(1) not in ("(", "=", ";", "}", ",", ":"):
            parts.append(self.anon())
        name = self.property_name()
        if self.at("("):
            is_async = any(getattr(p, "type", None) == "async" for p in parts if not isinstance(p, tuple))
            params = self.formal_parameters()
            saved, self.in_async = self.in_async, is_async
            try:
                body = self.statement_block("none")
            finally:
                self.in_async = saved
            parts += [("name", name), ("parameters", params), ("body", body)]
            return self.node("method_definition", parts)
        if not in_class:
            raise ParseError("expected a method")
        parts.append(("property", name))
        if self.at("="):
            parts.append(self.anon())
            parts.append(("value", self.assignment()))
        return self.node("field_definition", parts)

    # ----- expressions
    def expressions(self) -> Node:
        first = self.assignment()
        if not self.at(","):
            return first
        parts = [first]
        while self.at(","):
            parts.append(self.anon())
            parts.append(self.assignment())
        return self.node("sequence_expression", parts)

    def arrow_ahead(self) -> bool:
        t = self.tok()
        if t.kind == "id":
            if t.text == "async" and not self._newline_between(0, 1):
                nxt = self.tok(1)
                if nxt.kind == "id" and self.t(2) == "=>":
                    return True
                if self.t(1) == "(":
                    close = self._matching(1)
                    return close is not None and self.t(close) == "=>"
            return (t.text not in KEYWORDS or t.text in SOFT) and self.t(1) == "=>"
        return False

    def _paren_arrow(self) -> bool:
        close = self._matching(0)
        return close is not None and self.t(close) == "=>"

    def _matching(self, k: int):
        """Offset of the token after the bracket matching the one at offset k."""
        depth = 0
        j = k
        while True:
            tok = self.tok(j)
            if tok.kind == "eof":
                return None
            if tok.kind == "op":
                if tok.text in ("(", "[", "{"):
                    depth += 1
                elif tok.text in (")", "]", "}"):
                    depth -= 1
                    if depth == 0:
                        return j + 1
            j += 1

    def arrow_function(self) -> Node:
        parts = []
        if self.at("async") and (self.t(1) == "(" or self.tok(1).kind == "id"):
            parts.append(self.anon())
        if self.at("("):
            parts.append(("parameters", self.formal_parameters()))
        else:
            parts.append(("parameter", self.named("identifier")))
        parts.append(self.expect("=>"))
        is_async = not isinstance(parts[0], tuple) and parts[0].type == "async"
        if self.at("{"):
            parts.append(("body", self.function_body(is_async)))
        else:
            saved, self.in_async = self.in_async, is_async
            try:
                parts.append(("body", self.assignment()))
            finally:
                self.in_async = saved
        return self.node("arrow_function", parts)

    def assignment(self) -> Node:
        tok = self.tok()
        if tok.kind == "op" and tok.text == "(":
            # (a, b) => ... is read first as a parenthesized expression and read again as parameters only when
            # '=>' follows; scanning ahead for the closing ')' at every '(' would be quadratic in nested code
            mark = self.mark()
            try:
                left = self.ternary()
            except ParseError:
                self.reset(mark)
                if self._paren_arrow():
                    return self.arrow_function()
                raise
            if left.type == "parenthesized_expression" and left.start_byte == tok.start and self.at("=>"):
                self.reset(mark)
                return self.arrow_function()
        else:
            if self.arrow_ahead():
                return self.arrow_function()
            if tok.kind == "id" and tok.text == "yield":
                return self.yield_expression()
            left = self.ternary()
        x = self.t()
        if self.tok().kind == "op" and x in ASSIGN_OPS:
            if x == "=":
                if left.type in ("object", "array"):
                    left = self.to_pattern(left)
                op = self.anon()
                return self.node("assignment_expression", [("left", left), op, ("right", self.assignment())])
            op = self.anon()
            return self.node("augmented_assignment_expression", [("left", left), ("operator", op), ("right", self.assignment())])
        return left

    def yield_expression(self) -> Node:
        parts = [self.anon()]
        if self.at("*"):
            parts.append(self.anon())
            parts.append(self.assignment())
        elif not self.at(")", "]", "}", ",", ";", ":") and self.tok().kind != "eof" and self.asi(self.prev_end()) is None:
            parts.append(self.assignment())
        return self.node("yield_expression", parts)

    def to_pattern(self, node: Node) -> Node:
        """An object/array literal on the left of '=' read again as a destructuring pattern."""
        t = node.type
        if t == "object":
            children, fields = [], []
            for f, c in zip(node.fields, node.children):
                if c.type == "pair":
                    value = c.children[2]
                    c = self.node("pair_pattern", [("key", c.children[0]), c.children[1], ("value", self.to_pattern(value))])
                elif c.type == "shorthand_property_identifier":
                    c = leaf("shorthand_property_identifier_pattern", c.start_byte, c.end_byte, True)
                elif c.type == "spread_element":
                    c = self.node("rest_pattern", [c.children[0], self.to_pattern(c.children[1])])
                elif c.type == "_cover_initialized":
                    c = c.children[0]
                children.append(c)
                fields.append(f)
            return Node("object_pattern", node.start_byte, node.end_byte, children, fields)
        if t == "array":
            children = []
            for c in node.children:
                if c.type == "spread_element":
                    c = self.node("rest_pattern", [c.children[0], self.to_pattern(c.children[1])])
                elif c.is_named:
                    c = self.to_pattern(c)
                children.append(c)
            return Node("array_pattern", node.start_byte, node.end_byte, children, [None] * len(children))
        if t == "assignment_expression":
            return self.node("assignment_pattern", [("left", self.to_pattern(node.children[0])), node.children[1],
                                                    ("right", node.children[2])])
        if t == "object_assignment_pattern":
            return node
        return node

    def ternary(self) -> Node:
        cond = self.binary(4)
        if self.at("?") and self.tok().kind == "op":
            q = self.anon()
            saved, self.no_in = self.no_in, False
            try:
                consequence = self.assignment()
            finally:
                self.no_in = saved
            colon = self.expect(":")
            alternative = self.assignment()
            return self.node("ternary_expression", [("condition", cond), q, ("consequence", consequence), colon,
                                                    ("alternative", alternative)])
        return cond

    def binary(self, min_prec: int) -> Node:
        left = self.unary_level()
        while True:
            tok = self.tok()
            if tok.kind == "regex":
                self.relex_division()
                tok = self.tok()
            x = tok.text if tok.kind in ("op", "id") else ""
            prec = BINARY.get(x)
            if prec is None or prec < min_prec or (tok.kind == "id" and x not in ("in", "instanceof")):
                return left
            if x == "in" and self.no_in:
                return left
            op = self.anon()
            right = self.binary(prec if x == "**" else prec + 1)
            left = self.node("binary_expression", [("left", left), ("operator", op), ("right", right)])

    def unary_level(self) -> Node:
        tok = self.tok()
        x = tok.text if tok.kind in ("op", "id") else ""
        if x in UNARY and (tok.kind == "op" or x in ("typeof", "void", "delete")):
            op = self.anon()
            return self.node("unary_expression", [("operator", op), ("argument", self.unary_level())])
        if tok.kind == "op" and x in ("++", "--"):
            op = self.anon()
            return self.node("update_expression", [("operator", op), ("argument", self.unary_level())])
        if tok.kind == "id" and x == "await" and self.t(1) not in (")", "]", "}", ",", ";", ":", "=", ".") \
                and self.tok(1).kind != "eof" and self._await_operator():
            kw = self.anon()
            return self.node("await_expression", [kw, self.unary_level()])
        node = self.postfix(self.primary(), allow_call=True)
        while self.tok().kind == "op" and self.t() in ("++", "--") and self.asi(self.prev_end()) is None:
            node = self.node("update_expression", [("argument", node), ("operator", self.anon())])
        return node

    def _await_operator(self) -> bool:
        """tree-sitter reads `await (x)` as a call of `await` outside async functions, and also inside them
        when a member access, call or index follows the parentheses."""
        if self.t(1) != "(":
            return True
        if not self.in_async:
            return False
        after = self._matching(1)
        if after is None:
            return True
        nxt = self.tok(after)
        return not (nxt.kind == "tmpl" or nxt.text in (".", "?.", "[", "("))

    def arguments(self) -> Node:
        parts = [self.expect("(")]
        saved, self.no_in = self.no_in, False
        try:
            while not self.at(")"):
                if self.at("..."):
                    dots = self.anon()
                    parts.append(self.node("spread_element", [dots, self.assignment()]))
                else:
                    parts.append(self.assignment())
                if self.at(","):
                    parts.append(self.anon())
                else:
                    break
        finally:
            self.no_in = saved
        parts.append(self.expect(")"))
        return self.node("arguments", parts)

    def postfix(self, node: Node, allow_call: bool) -> Node:
        while True:
            tok = self.tok()
            if tok.kind == "tmpl":
                if not allow_call:
                    return node
                node = self.node("call_expression", [("function", node), ("arguments", self.template())])
                continue
            if tok.kind != "op":
                return node
            x = tok.text
            if x == ".":
                dot = self.anon()
                prop = self.private_name() if self.at("#") else self.member_name()
                node = self.node("member_expression", [("object", node), dot, ("property", prop)])
            elif x == "?.":
                chain = self.named("optional_chain")
                if self.at("("):
                    node = self.node("call_expression", [("function", node), ("optional_chain", chain), ("arguments", self.arguments())])
                elif self.at("["):
                    lb = self.anon()
                    index = self._index()
                    node = self.node("subscript_expression", [("object", node), ("optional_chain", chain), lb,
                                                              ("index", index), self.expect("]")])
                else:
                    prop = self.private_name() if self.at("#") else self.member_name()
                    node = self.node("member_expression", [("object", node), ("optional_chain", chain), ("property", prop)])
            elif x == "[":
                lb = self.anon()
                index = self._index()
                node = self.node("subscript_expression", [("object", node), lb, ("index", index), self.expect("]")])
            elif x == "(" and allow_call:
                node = self.node("call_expression", [("function", node), ("arguments", self.arguments())])
            else:
                return node

    def _index(self) -> Node:
        saved, self.no_in = self.no_in, False
        try:
            return self.expressions()
        finally:
            self.no_in = saved

    def member_name(self) -> Node:
        if self.tok().kind != "id":
            raise ParseError(f"expected a property name at {self.tok().start}")
        return self.named("property_identifier")

    def primary(self) -> Node:
        tok = self.tok()
        k = tok.kind
        if k == "num":
            return self.named("number")
        if k == "str":
            return self.string()
        if k == "tmpl":
            return self.template()
        if k == "regex":
            return self.regex()
        if k == "op":
            x = tok.text
            if x == "(":
                saved, self.no_in = self.no_in, False
                try:
                    return self.parenthesized()
                finally:
                    self.no_in = saved
            if x == "[":
                return self.array()
            if x == "{":
                return self.object()
            if x in ("/", "/="):
                self.relex_regex()
                return self.regex()
            if x == "@":
                return self.class_expression()
            if x == "#":
                return self.private_name()
            raise ParseError(f"unexpected {x!r} at {tok.start}")
        if k != "id":
            raise ParseError(f"unexpected token at {tok.start}")
        x = tok.text
        if x == "function" or (x == "async" and self.t(1) == "function" and not self._newline_between(0, 1)):
            return self.function(declaration=False)
        if x == "class":
            return self.class_expression()
        if x == "new":
            return self.new_expression()
        if x in ("this", "super", "true", "false", "null"):
            return self.named(x)
        if x == "undefined":
            return self.named("undefined")
        if x == "import":
            if self.t(1) == ".":
                kw = self.anon()
                return self.node("meta_property", [kw, self.anon(), self.anon()])
            kw = self.anon()
            return self.node("import", [kw])
        if x in KEYWORDS:
            raise ParseError(f"unexpected keyword {x!r} at {tok.start}")
        return self.named("identifier")

    def new_expression(self) -> Node:
        kw = self.anon()
        if self.at(".") and self.t(1) == "target":
            return self.node("meta_property", [kw, self.anon(), self.anon()])
        if self.at("new"):
            ctor = self.new_expression()
        else:
            ctor = self.postfix(self.primary(), allow_call=False)
        parts = [kw, ("constructor", ctor)]
        if self.at("("):
            parts.append(("arguments", self.arguments()))
        return self.node("new_expression", parts)

    def array(self) -> Node:
        parts = [self.anon()]
        saved, self.no_in = self.no_in, False
        try:
            while not self.at("]"):
                if self.at(","):
                    parts.append(self.anon())
                    continue
                if self.at("..."):
                    dots = self.anon()
                    parts.append(self.node("spread_element", [dots, self.assignment()]))
                else:
                    parts.append(self.assignment())
                if self.at(","):
                    parts.append(self.anon())
                else:
                    break
        finally:
            self.no_in = saved
        parts.append(self.expect("]"))
        return self.node("array", parts)

    def object(self) -> Node:
        parts = [self.anon()]
        saved, self.no_in = self.no_in, False
        try:
            while not self.at("}"):
                if self.at(","):
                    parts.append(self.anon())
                    continue
                parts.append(self.object_member())
                if self.at(","):
                    parts.append(self.anon())
                else:
                    break
        finally:
            self.no_in = saved
        parts.append(self.expect("}"))
        return self.node("object", parts)

    def object_member(self) -> Node:
        if self.at("..."):
            dots = self.anon()
            return self.node("spread_element", [dots, self.assignment()])
        tok = self.tok()
        if tok.kind == "id" and self.t(1) in (",", "}") and self.tok(1).kind == "op":
            return self.named("shorthand_property_identifier")
        if tok.kind == "id" and self.t(1) == "=" and self.tok(1).kind == "op":  # {a = 1} (only valid as a pattern)
            short = self.named("shorthand_property_identifier_pattern")
            eq = self.anon()
            return self.node("object_assignment_pattern", [("left", short), eq, ("right", self.assignment())])
        if tok.kind == "id" and tok.text in ("get", "set", "async") and self.t(1) not in ("(", ":", ",", "}") \
                or (tok.kind == "op" and tok.text == "*"):
            return self.method_or_field([], in_class=False)
        key = self.property_name()
        if self.at("("):
            params = self.formal_parameters()
            saved, self.in_async = self.in_async, False
            try:
                body = self.statement_block("none")
            finally:
                self.in_async = saved
            return self.node("method_definition", [("name", key), ("parameters", params), ("body", body)])
        colon = self.expect(":")
        return self.node("pair", [("key", key), colon, ("value", self.assignment())])

    def string(self) -> Node:
        tok = self.tok()
        if tok.kind != "str":
            raise ParseError("expected a string")
        self.i += 1
        s, e = tok.start, tok.end
        src = self.src
        quote = src[s:s + 1].decode()
        children = [leaf(quote, s, s + 1)]
        closed = e - s >= 2 and src[e - 1] == src[s]
        end = e - 1 if closed else e
        pos = s + 1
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
        if closed:
            children.append(leaf(quote, e - 1, e))
        return Node("string", s, e, children, [None] * len(children))

    def template(self) -> Node:
        tok = self.tok()
        self.i += 1
        s, e = tok.start, tok.end
        src = self.src
        children = [leaf("`", s, s + 1)]
        closed = e - s >= 2 and src[e - 1] == 0x60
        end = e - 1 if closed else e
        pos = s + 1
        while pos < end:
            c = src[pos]
            if c == 0x5C:
                m = _ESCAPE.match(src, pos, end)
                stop = m.end() if m else min(pos + 2, end)
                children.append(leaf("escape_sequence", pos, stop, True))
                pos = stop
            elif c == 0x24 and src[pos + 1:pos + 2] == b"{":
                close = self._balanced(pos + 2)
                inner = JSParser(src, pos + 2, close - 1, self.comments)
                inner._comment_starts = self._comment_starts
                expr = inner.expressions()
                if inner.tok().kind != "eof":
                    raise ParseError("bad template substitution")
                sub = [leaf("${", pos, pos + 2), expr, leaf("}", close - 1, close)]
                children.append(Node("template_substitution", pos, close, sub, [None] * 3))
                pos = close
            else:
                stop = pos
                while stop < end and src[stop] != 0x5C and not (src[stop] == 0x24 and src[stop + 1:stop + 2] == b"{"):
                    stop += 1
                children.append(leaf("string_fragment", pos, stop, True))
                pos = stop
        if closed:
            children.append(leaf("`", e - 1, e))
        return Node("template_string", s, e, children, [None] * len(children))

    def regex(self) -> Node:
        tok = self.tok()
        if tok.kind != "regex":
            raise ParseError("expected a regex")
        self.i += 1
        s, e = tok.start, tok.end
        src = self.src
        close = e - 1
        while close > s and src[close] != 0x2F:
            close -= 1
        parts = [leaf("/", s, s + 1)]
        if close > s + 1:
            parts.append(("pattern", leaf("regex_pattern", s + 1, close, True)))
        parts.append(leaf("/", close, close + 1))
        if e > close + 1:
            parts.append(("flags", leaf("regex_flags", close + 1, e, True)))
        return self.node("regex", parts)


def _statement_table():
    p = JSParser
    return {
        "if": p.if_statement, "for": p.for_statement, "while": p.while_statement, "do": p.do_statement,
        "try": p.try_statement, "switch": p.switch_statement, "return": p.return_statement,
        "throw": p.throw_statement, "break": lambda self: self.jump_statement("break_statement"),
        "continue": lambda self: self.jump_statement("continue_statement"), "debugger": p.debugger_statement,
        "with": p.with_statement, "var": p.var_statement, "const": p.const_statement,
        "function": p.function_statement, "class": p.class_statement, "import": p.import_statement,
        "export": p.export_statement,
    }


_STATEMENTS = _statement_table()


def parse(src: bytes):
    """tree-sitter-like Tree of JavaScript source bytes (UTF-8)."""
    if sys.getrecursionlimit() < 20000:
        sys.setrecursionlimit(20000)
    enabled = gc.isenabled()
    gc.disable()  # the tree's parent links are cycles: collecting during the build costs more than the build
    try:
        parser = JSParser(src)
        root = parser.parse_program()
        return finish(root, src, parser.comments)
    finally:
        if enabled:
            gc.enable()
