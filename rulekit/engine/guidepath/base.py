"""지침 → IR(설계도 §8, M6) 공통: 입력 형식, 오류, 조각 상태, 조각 자료형."""
from __future__ import annotations

from dataclasses import dataclass, field

from ..ir import IRError

FORMAT = "guide-1"

# 조각 상태(§8.2 1-12). 안내·참조는 닫힘의 한 갈래(규칙 없음)다.
S_OPEN = "open"
S_DRAFTED = "drafted"
S_VALIDATED = "validated"
S_HUMAN = "사람 확인"
S_CLOSED = "closed"
S_GUIDE = "안내"
S_REF = "참조"
S_DROPPED = "뺌"
CLOSED = (S_CLOSED, S_GUIDE, S_REF, S_DROPPED)

# 선별(1-4) 분류
C_RULE = "규칙 있음"
C_DEF = "정의"
C_REF = "참조"
C_GUIDE = "안내"
CLASSES = (C_RULE, C_DEF, C_REF, C_GUIDE)


class GuideError(IRError):
    pass


@dataclass
class Fragment:
    """조각 하나(§8.2 1-2). seq는 문서 안 순번(규칙 ID의 앞부분), id는 지문 ID(재사용용)."""
    seq: str
    id: str
    doc: str
    page: int
    kind: str
    text: str
    outline: tuple = ()
    section: tuple = ()                               # 이 조각을 담는 개요(자기 제목 제외): 형제 조각끼리 같다
    markers: list = field(default_factory=list)
    unsure: list = field(default_factory=list)       # 이 조각에 든 저신뢰 숫자
    table: int | None = None
    fill: bool = False                                # 채우기 대상(표지가 하나라도 있음)
    risk: bool = False                                # 2회차 대상(위험 표지)
    status: str = S_OPEN
    reasons: list = field(default_factory=list)
    klass: str | None = None                          # 선별 분류(표지 0개 조각만)
    rounds: dict = field(default_factory=dict)        # 회차 → 규칙 목록(검증 전 원답)
    temp_terms: list = field(default_factory=list)
    rules: list = field(default_factory=list)         # 최종 규칙(1회차 기준, 연결 반영)
    human: bool = False                               # 사람이 확인해 닫음

    def quote(self) -> str:
        return " ".join(self.text.split())

    def to_json(self) -> dict:
        d = {"seq": self.seq, "id": self.id, "doc": self.doc, "page": self.page, "kind": self.kind,
             "status": self.status, "outline": list(self.outline), "fill": self.fill, "risk": self.risk,
             "rules": [r["id"] for r in self.rules]}
        if self.reasons:
            d["reasons"] = list(self.reasons)
        if self.klass:
            d["class"] = self.klass
        if self.table is not None:
            d["table"] = self.table
        if self.human:
            d["human"] = True
        return d


def norm(text: str) -> str:
    return " ".join((text or "").split())


__all__ = ["FORMAT", "GuideError", "Fragment", "norm", "S_OPEN", "S_DRAFTED", "S_VALIDATED", "S_HUMAN", "S_CLOSED",
           "S_GUIDE", "S_REF", "S_DROPPED", "CLOSED", "C_RULE", "C_DEF", "C_REF", "C_GUIDE", "CLASSES"]
