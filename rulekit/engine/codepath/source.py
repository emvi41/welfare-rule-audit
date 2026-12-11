"""소스 파일 읽기·파싱 캐시(상한 있는 LRU)와 함수 AST 찾기."""
from __future__ import annotations

import re

from ..e2e import Guards, Unsupported, _find_fn, _Src

from .base import CodeError


class SourceMixin:
    """소스 파일 읽기·파싱 캐시(상한 있는 LRU)와 함수 AST 찾기. `CodeSide`가 상속한다."""

    # ---------------------------------------------------------------- 파일
    def text(self, system, rel) -> str:
        k = (system, rel)
        if k not in self._texts:
            data = self.read(system, rel)
            if data is None:
                raise CodeError(f"파일 없음 {system}:{rel}")
            self._texts[k] = data.decode("utf-8") if isinstance(data, bytes) else data
        return self._texts[k]

    def src(self, system, rel) -> _Src:
        k = (system, rel)
        if k not in self._srcs:
            lang = "java" if rel.endswith(".java") else "js"
            self._srcs[k] = _Src(rel, self.text(system, rel).encode("utf-8"), lang)
        return self._srcs[k]

    def fn_of(self, node_id):
        """노드 → (_Src, 함수 AST)."""
        if node_id in self._fns:
            return self._fns[node_id]
        n = self.g.node(node_id)
        if n is None or not n.get("file"):
            raise Unsupported(f"함수 {node_id}의 파일 없음")
        src = self.src(n["system"], n["file"])
        if node_id.startswith("js:"):
            name = node_id.split("#")[-1]
        else:
            name = re.sub(r"\(.*\)$", "", node_id).split(".")[-1]
        fn = _find_fn(src, name, n.get("line"))
        if fn is None:
            raise Unsupported(f"함수 {node_id}를 찾지 못함")
        self._fns[node_id] = (src, fn)
        return self._fns[node_id]

    def guards(self, node_id) -> Guards:
        src, fn = self.fn_of(node_id)
        return Guards(src, fn, self.gloss, self.profile)
