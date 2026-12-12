"""파일럿(설계도 §13.4, M10)의 공통: 비교 묶음, 담당자 답, 신뢰구간.

도구 판정 구분(보고서 16구분, `stage3.base.CATEGORIES`)을 담당자가 고를 수 있는 답의 묶음으로 모은다.
담당자는 구현 상태를 일치·불일치·미구현·코드 단독·대조 제외 중에서 고르고, 확신이 없으면 "모름"을 쓴다.
- 불일치 후보(진입점 좁음·정의역 없는 값 다름·수동 결정)는 도구가 확정하지 않은 불일치다. 정밀도는 따로 세고,
  담당자가 불일치라고 하면 맞은 것으로 본다.
- 준수·미정(상한 준수·하한 준수·지침 조건 미정)과 코드 효과 없음은 위반이 아니므로 일치 묶음이다. 보고서는
  이것을 일치로 세지 않지만(§10.4) 파일럿 비교에서는 "결함이 아님"으로 본다. 그 비율은 따로 보고한다.
- 판단 불가·지침 내부(중복·모순 후보)·중복 통합은 담당자 답과 맞출 수 없다. 정밀도에서 빼고 담당자 답의 분포만 센다.
"""
from __future__ import annotations

import math

from ..stage3 import base as sb


class PilotError(ValueError):
    """파일럿 입력(설정·답안지·작업 폴더)이 잘못됨."""


G_MATCH = "일치"
G_MISMATCH = "불일치"
G_CANDIDATE = "불일치 후보"
G_UNIMPL = "미구현"
G_CODE_ONLY = "코드 단독"
G_UNKNOWN = "판단 불가"
G_EXCLUDED = "대조 제외"
G_OTHER = "그 밖"
G_NONE = "판정 없음"
A_UNSURE = "모름"

GROUPS = (G_MISMATCH, G_CANDIDATE, G_UNIMPL, G_CODE_ONLY, G_UNKNOWN, G_MATCH, G_EXCLUDED, G_OTHER, G_NONE)
DEFECT_ANSWERS = (G_MISMATCH, G_UNIMPL, G_CODE_ONLY)          # 담당자가 결함이라고 한 답
DEFECT_TOOL = (G_MISMATCH, G_CANDIDATE, G_UNIMPL, G_CODE_ONLY)  # 도구가 결함(후보 포함)을 낸 묶음
UNMATCHABLE = (G_UNKNOWN, G_OTHER)                             # 담당자 답과 맞추지 않는 묶음
ANSWERS = (G_MATCH, G_MISMATCH, G_UNIMPL, G_CODE_ONLY, G_EXCLUDED, A_UNSURE)
NOT_FOR_SIDE = {"guide": {G_CODE_ONLY}, "code": {G_UNIMPL}}      # 지침 규칙은 코드 단독일 수 없고 코드 효과는 미구현일 수 없음

CATEGORY_GROUP = {
    sb.C_MISMATCH: G_MISMATCH, sb.C_CANDIDATE: G_CANDIDATE, sb.C_UNIMPL: G_UNIMPL, sb.C_CODE_ONLY: G_CODE_ONLY,
    sb.C_UNKNOWN: G_UNKNOWN, sb.C_GUIDE: G_OTHER, sb.C_BOUND: G_MATCH, sb.C_NO_EFFECT: G_MATCH,
    sb.C_MATCH_EXCL: G_MATCH, sb.C_MATCH_SAMPLED: G_MATCH, sb.C_MATCH_WARNED: G_MATCH, sb.C_MATCH: G_MATCH,
    sb.C_NOT_COMPARED: G_EXCLUDED, sb.C_OUT: G_EXCLUDED, sb.C_MERGE: G_OTHER, sb.C_OTHER: G_OTHER,
}
if set(CATEGORY_GROUP) != set(sb.CATEGORIES):                     # 보고서 구분이 늘면 여기서 막는다
    raise ImportError(f"파일럿 비교 묶음에 없는 보고서 구분: {sorted(set(sb.CATEGORIES) - set(CATEGORY_GROUP))}")

# 한 규칙이 판정 여러 건에 들면 이 순서로 앞선 묶음을 도구의 답으로 본다(결함을 낸 판정이 있으면 결함).
PRIORITY = (G_MISMATCH, G_UNIMPL, G_CODE_ONLY, G_CANDIDATE, G_UNKNOWN, G_MATCH, G_EXCLUDED, G_OTHER)


def group(category: str) -> str:
    return CATEGORY_GROUP.get(category, G_OTHER)


def first(groups) -> str:
    """판정 여러 건의 묶음 → 도구의 답 하나. 없으면 판정 없음."""
    have = set(groups)
    for g in PRIORITY:
        if g in have:
            return g
    return G_NONE


def same(tool_group: str, answer: str) -> bool:
    """도구 묶음과 담당자 답이 같은 구현 상태를 말하는가(불일치 후보는 불일치로 본다)."""
    return tool_group == answer or (tool_group == G_CANDIDATE and answer == G_MISMATCH)


def as_answer(tool_group: str) -> str:
    """정답표 대조(`stage3.score`)용: 도구 묶음을 답 이름으로."""
    return G_MISMATCH if tool_group == G_CANDIDATE else tool_group


def wilson(k: int, n: int, z: float = 1.96):
    """비율 k/n의 윌슨 95% 신뢰구간(소수 넷째 자리). n이 0이면 None. 표본이 작거나 비율이 0·1에 가까워도 구간이 [0, 1] 안이다."""
    if n <= 0:
        return None
    p = k / n
    den = 1 + z * z / n
    mid = (p + z * z / (2 * n)) / den
    half = z * math.sqrt(p * (1 - p) / n + z * z / (4 * n * n)) / den
    return [round(max(0.0, mid - half), 4), round(min(1.0, mid + half), 4)]


def rate(k: int, n: int) -> dict:
    return {"n": n, "k": k, "rate": None if n == 0 else round(k / n, 4), "ci95": wilson(k, n)}


__all__ = ["PilotError", "GROUPS", "ANSWERS", "DEFECT_ANSWERS", "DEFECT_TOOL", "UNMATCHABLE", "NOT_FOR_SIDE",
           "CATEGORY_GROUP", "PRIORITY", "A_UNSURE", "G_MATCH", "G_MISMATCH", "G_CANDIDATE", "G_UNIMPL", "G_CODE_ONLY",
           "G_UNKNOWN", "G_EXCLUDED", "G_OTHER", "G_NONE", "group", "first", "same", "as_answer", "wilson", "rate"]
