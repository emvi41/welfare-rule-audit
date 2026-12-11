"""정렬 사전(설계도 §7.1·§7.2): 표준용어(1순위)·표준단어(2순위)·프로젝트 용어와 공통코드 뜻.

입력 `dictionary`:
- `terms`: [{`id`, `name`, `synonyms`, `physical`(물리명 목록), `words`(표준단어 조각), `values`(용어 값 → 뜻),
  `def`(IR 용어 형식: domain·codes·null…)}]. 와이즈메타 표준용어·표준단어와 프로젝트 용어사전을 같은 모양으로 받는다.
- `codes`: {열 물리명: {코드 값: 뜻}} — 공통코드(ssis-api)에서 읽은 값의 뜻.
찾기는 모두 정확 일치다(물리명은 대소문자·구분자 무시, 이름은 공백·문장부호 무시). 추측으로 넓히지 않는다.
"""
from __future__ import annotations

from ..e2e import norm_name
from .base import AlignError, norm_text, tokens


class Dictionary:
    def __init__(self, d: dict | None):
        d = d or {}
        self.terms: dict = {}
        self.by_physical: dict = {}
        self.by_name: dict = {}
        self.by_synonym: dict = {}
        self.by_words: dict = {}
        for t in d.get("terms") or ():
            tid = t.get("id")
            if not tid or tid in self.terms:
                raise AlignError(f"사전 용어 ID 없음·중복: {tid!r}")
            self.terms[tid] = t
            for p in t.get("physical") or ():
                self.by_physical.setdefault(norm_name(p), set()).add(tid)
            if t.get("name"):
                self.by_name.setdefault(norm_text(t["name"]), set()).add(tid)
            for s in t.get("synonyms") or ():
                self.by_synonym.setdefault(norm_text(s), set()).add(tid)
            if t.get("words"):
                self.by_words.setdefault(frozenset(w.upper() for w in t["words"]), set()).add(tid)
        self.codes = {norm_name(k): {str(c): m for c, m in v.items()} for k, v in (d.get("codes") or {}).items()}

    def has(self, tid: str) -> bool:
        return tid in self.terms

    def ir_def(self, tid: str) -> dict | None:
        t = self.terms.get(tid)
        if t is None or "def" not in t:
            return None
        return dict(t["def"], id=tid)

    def physical(self, col: str) -> set:
        return set(self.by_physical.get(norm_name(col), ()))

    def named(self, text: str) -> tuple[set, set]:
        k = norm_text(text)
        return set(self.by_name.get(k, ())), set(self.by_synonym.get(k, ()))

    def worded(self, col: str) -> set:
        return set(self.by_words.get(tokens(col), ()))

    def meanings(self, col: str | None) -> dict:
        return dict(self.codes.get(norm_name(col), {})) if col else {}

    def labels(self, tid: str) -> dict:
        return {str(k): v for k, v in ((self.terms.get(tid) or {}).get("values") or {}).items()}

    def code_of_label(self, tid: str, label: str):
        """용어 값의 뜻이 글자와 정확히 같은 코드 하나(둘 이상이거나 없으면 None)."""
        hits = [c for c, m in self.labels(tid).items() if norm_text(m) == norm_text(label)]
        return hits[0] if len(hits) == 1 else None
