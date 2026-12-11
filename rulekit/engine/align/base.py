"""정렬 공통 자료형(설계도 §7.2).

- 정렬 항목(`Item`): 효과 정렬·술어 정렬의 대상 하나. 지침 쪽 임시 용어(조각 글자 구간), 코드 쪽 미정 식별자(열·맵 키),
  표준 용어로 이미 적힌 효과도 항목이 된다. 항목 ID는 묶음에서 쓰인 용어 ID 그대로다.
- 정렬 결정(`Decision`): 항목 하나의 결과. 상태는 `done`(용어 ID로 확정)·`none`(짝 없음)·`technical`(업무 효과 아님)·
  `outside`(대조 범위 밖)·`pending`(미완). 앞의 넷이 닫힘이다(`pipeline`의 닫힘 상태와 같다).
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field

FORMAT = "align-1"
CLOSED = ("done", "none", "technical", "outside")
STATUSES = CLOSED + ("pending",)
EVIDENCE = ("physical", "name", "synonym", "words", "value", "common_code")
STRONG = ("value", "common_code")          # 물리명 정확 일치에 하나 더 붙으면 자동 확정하는 근거(§7.2 4)
R_TERM_OPEN = "용어 미정"
R_NO_MEANING = "공통코드 뜻 없음"


class AlignError(ValueError):
    pass


def norm_text(s: str) -> str:
    """이름 비교용: 공백·문장부호를 빼고 소문자."""
    return re.sub(r"[\s\W_]+", "", str(s)).lower()


def tokens(name: str) -> frozenset:
    """물리명·맵 키를 표준단어 조각으로 나눈다(APPL_ID, applId → {APPL, ID})."""
    s = re.sub(r"([a-z0-9])([A-Z])", r"\1_\2", str(name))
    return frozenset(t for t in re.split(r"[^0-9A-Za-z가-힣]+", s.upper()) if t)


@dataclass
class Item:
    id: str                          # 묶음 안 용어 ID
    side: str                        # "guide" | "code"
    provisional: bool                # 임시 용어·미정 식별자면 참, 표준 용어 ID면 거짓
    text: str | None = None          # 지침 조각 글자 구간
    chunk: str | None = None         # 지침 조각 ID
    column: str | None = None        # 코드 열·맵 키
    values: dict = field(default_factory=dict)   # 원래 값 → 뜻(공통코드·지침 글자)
    technical: bool = False          # 프로필이 확인한 기술 쓰기 열
    effect_contexts: set = field(default_factory=set)   # 효과로 쓰인 맥락("사업|단계")
    pred: bool = False               # 술어에 쓰임
    used_values: set = field(default_factory=set)        # 규칙이 쓰는 값(JSON 글자)


@dataclass
class Candidate:
    term: str
    evidence: list                   # [(종류, 설명)]
    values: dict | None = None       # 항목 값 → 용어 값(공통코드 근거가 만든 대응)

    def kinds(self) -> set:
        return {k for k, _ in self.evidence}


@dataclass
class Decision:
    item: str
    status: str
    term: str | None = None
    values: dict | None = None
    how: str | None = None           # human · auto · same_id · profile · same_as
    candidates: list = field(default_factory=list)
    proposal: dict | None = None     # Qwen 제안(확정 아님)
    notes: list = field(default_factory=list)

    def to_json(self) -> dict:
        d = {"item": self.item, "status": self.status}
        for k in ("term", "values", "how", "proposal"):
            v = getattr(self, k)
            if v is not None:
                d[k] = v
        if self.candidates:
            d["candidates"] = [{"term": c.term, "evidence": [list(e) for e in c.evidence],
                                **({"values": c.values} if c.values is not None else {})} for c in self.candidates]
        if self.notes:
            d["notes"] = list(self.notes)
        return d


def ctx_id(c: dict | None) -> str:
    c = c or {}
    return f"{c.get('program')}|{c.get('stage')}"
