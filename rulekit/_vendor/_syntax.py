"""Syntax tree nodes with the part of the tree-sitter Node API the kit's scanners use.

tools/_javaparse.py and tools/_jsparse.py build these trees in pure Python (the closed-network PC cannot
install tree-sitter, a compiled package). Node types, field names, anonymous tokens, byte offsets and the
placement of comments follow tree-sitter-java 0.23 / tree-sitter-javascript 0.25, so the scanners give the
same facts with either parser (tests/test_portable_parsers_16d.py compares whole trees).

Offsets are UTF-8 byte offsets into the source, as in tree-sitter; points are (row, byte column).
"""
from __future__ import annotations

from bisect import bisect_right

class Tree:
    __slots__ = ("root_node", "src", "_lines")

    def __init__(self, root, src: bytes):
        self.root_node = root
        self.src = src
        self._lines = None

    def point(self, offset: int) -> tuple[int, int]:
        if self._lines is None:
            starts, at = [0], self.src.find(b"\n")
            while at != -1:
                starts.append(at + 1)
                at = self.src.find(b"\n", at + 1)
            self._lines = starts
        row = bisect_right(self._lines, offset) - 1
        return row, offset - self._lines[row]


class Node:
    __slots__ = ("type", "is_named", "start_byte", "end_byte", "children", "fields", "parent", "index",
                 "tree", "_error", "_named")
    is_missing = False

    def __init__(self, type_: str, start: int, end: int, children=None, fields=None, named: bool = True):
        self.type = type_
        self.is_named = named
        self.start_byte = start
        self.end_byte = end
        self.children = children if children is not None else []
        self.fields = fields if fields is not None else [None] * len(self.children)
        self.parent = None
        self.index = 0
        self.tree = None
        self._error = type_ == "ERROR"
        self._named = None

    @property
    def id(self) -> int:
        """Unique while the tree is alive (tree-sitter's node id plays the same role in the scanners)."""
        return id(self)

    # ----- tree-sitter API
    @property
    def named_children(self) -> list:
        if self._named is None:
            self._named = [c for c in self.children if c.is_named]
        return self._named

    @property
    def child_count(self) -> int:
        return len(self.children)

    @property
    def named_child_count(self) -> int:
        return len(self.named_children)

    def child_by_field_name(self, name: str):
        for field, child in zip(self.fields, self.children):
            if field == name:
                return child
        return None

    def children_by_field_name(self, name: str) -> list:
        return [c for f, c in zip(self.fields, self.children) if f == name]

    def field_name_for_child(self, index: int):
        return self.fields[index] if 0 <= index < len(self.fields) else None

    def child(self, index: int):
        return self.children[index] if 0 <= index < len(self.children) else None

    @property
    def prev_sibling(self):
        if self.parent is None or self.index == 0:
            return None
        return self.parent.children[self.index - 1]

    @property
    def next_sibling(self):
        if self.parent is None or self.index + 1 >= len(self.parent.children):
            return None
        return self.parent.children[self.index + 1]

    @property
    def prev_named_sibling(self):
        node = self.prev_sibling
        while node is not None and not node.is_named:
            node = node.prev_sibling
        return node

    @property
    def next_named_sibling(self):
        node = self.next_sibling
        while node is not None and not node.is_named:
            node = node.next_sibling
        return node

    @property
    def start_point(self) -> tuple[int, int]:
        return self.tree.point(self.start_byte)

    @property
    def end_point(self) -> tuple[int, int]:
        return self.tree.point(self.end_byte)

    @property
    def text(self) -> bytes:
        return self.tree.src[self.start_byte:self.end_byte]

    @property
    def has_error(self) -> bool:
        return self._error

    @property
    def is_error(self) -> bool:
        return self.type == "ERROR"

    @property
    def grammar_name(self) -> str:
        return self.type

    def walk(self):
        raise NotImplementedError("use tools/_ts.walk")

    def __repr__(self) -> str:
        return f"<Node type={self.type} start_point={self.start_point} end_point={self.end_point}>"


def leaf(type_: str, start: int, end: int, named: bool = False) -> Node:
    return Node(type_, start, end, [], [], named)


def finish(root: Node, src: bytes, comments: list) -> Tree:
    """Attach comments (extras) where tree-sitter puts them, link parents/indexes and error flags.

    A comment becomes a child of the deepest node whose span holds it: the extras between the first and the
    last child of a node belong to that node (a JavaScript statement ended by an automatic semicolon reaches
    over a same-line comment before the line break, see _jsparse.JSParser.asi); the rest belong to the root.
    """
    tree = Tree(root, src)
    if comments:
        _distribute(root, sorted(comments, key=lambda c: c.start_byte))
    stack = [root]
    order = []
    while stack:
        node = stack.pop()
        order.append(node)
        node.tree = tree
        node._named = None
        for i, child in enumerate(node.children):
            child.parent = node
            child.index = i
            child.tree = tree
            stack.append(child)
    for node in reversed(order):  # children first: an error anywhere below marks the ancestors
        if node._error and node.parent is not None:
            node.parent._error = True
    return tree


def _distribute(node: Node, comments: list) -> None:
    """Put sorted comments lying inside `node` among its children (recursively, deepest holder wins)."""
    work = [(node, comments)]
    while work:
        node, pending = work.pop()
        children, fields = [], []
        j, n = 0, len(pending)
        for field, child in zip(node.fields, node.children):
            while j < n and pending[j].start_byte < child.start_byte:
                children.append(pending[j])
                fields.append(None)
                j += 1
            k = j
            while k < n and pending[k].start_byte < child.end_byte:
                k += 1
            if k > j:
                if child.children:
                    work.append((child, pending[j:k]))
                else:  # cannot happen for well-formed input; keep the comments next to the token
                    children.extend(pending[j:k])
                    fields.extend([None] * (k - j))
                j = k
            children.append(child)
            fields.append(field)
        children.extend(pending[j:])
        fields.extend([None] * (n - j))
        node.children = children
        node.fields = fields
