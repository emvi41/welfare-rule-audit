"""형식·오류·판정 분류(설계도 §10.4).

판정 유형을 보고서 구분 하나로 옮긴다. 구분은 겹치지 않고, 모르는 판정 유형은 버리지 않고 "분류 없음"으로 센다.
일치는 넷으로 나눈다: 경고·제외 영역·표본이 없는 증명 일치만 "일치"로 세고(§10.4 끝, 착수 조건 1), 제외 영역이 있으면
"일치(제외 영역 있음)", 표본이면 "일치(표본)", 경고가 있으면 "일치(경고)"다.
"""
from __future__ import annotations

from .. import pipeline as pl
from .. import verdict as vd
from ..ir import IRError

FORMAT = "stage3-1"
MODEL = "report-3"


class Stage3Error(IRError):
    pass


C_MISMATCH = "불일치"
C_CANDIDATE = "불일치 후보"
C_UNIMPL = "미구현 후보"
C_CODE_ONLY = "코드 단독"
C_UNKNOWN = "판단 불가"
C_GUIDE = "지침 내부"
C_BOUND = "준수·미정"
C_NO_EFFECT = "코드 효과 없음"
C_MATCH_EXCL = "일치(제외 영역 있음)"
C_MATCH_SAMPLED = "일치(표본)"
C_MATCH_WARNED = "일치(경고)"
C_MATCH = "일치"
C_NOT_COMPARED = "적용 제외"
C_OUT = "대조 범위 밖"
C_MERGE = "중복 통합"
C_OTHER = "분류 없음"

# 보고서 순서(사람이 먼저 볼 것부터). 판정 유형 → 구분.
CATEGORIES = (C_MISMATCH, C_CANDIDATE, C_UNIMPL, C_CODE_ONLY, C_UNKNOWN, C_GUIDE, C_BOUND, C_NO_EFFECT, C_MATCH_EXCL,
              C_MATCH_SAMPLED, C_MATCH_WARNED, C_MATCH, C_NOT_COMPARED, C_OUT, C_MERGE, C_OTHER)

KIND_CATEGORY = {
    vd.V_WIDE: C_MISMATCH, vd.V_NARROW: C_MISMATCH, vd.V_OVERLAP: C_MISMATCH, vd.V_VALUE_MISMATCH: C_MISMATCH,
    vd.V_GUIDE_ONLY: C_MISMATCH, vd.V_ENTRY_ONLY: C_MISMATCH, pl.V_EFFECT: C_MISMATCH, "정의 다름": C_MISMATCH,
    "산식 불일치": C_MISMATCH, "맥락 불일치": C_MISMATCH,
    vd.V_ENTRY_NARROW: C_CANDIDATE, vd.V_VALUE_MISMATCH_NODOM: C_CANDIDATE, vd.V_MANUAL: C_CANDIDATE,
    pl.V_UNIMPL: C_UNIMPL,
    pl.V_CODE_ONLY: C_CODE_ONLY,
    vd.V_UNKNOWN: C_UNKNOWN,
    "중복": C_GUIDE, "모순 후보": C_GUIDE, "독립 허용 확인 후보": C_GUIDE,
    vd.V_UPPER_OK: C_BOUND, vd.V_LOWER_OK: C_BOUND, vd.V_GUIDE_OPEN: C_BOUND,
    vd.V_NO_EFFECT: C_NO_EFFECT,
    pl.V_NOT_COMPARED: C_NOT_COMPARED,
    C_OUT: C_OUT,
    pl.V_MERGED: C_MERGE, pl.V_NOT_MERGED: C_MERGE,
}


def classify(rec: dict) -> str:
    """판정 한 건(`pipeline` 출력 모양) → 보고서 구분."""
    kind = rec.get("verdict")
    if kind in (vd.V_MATCH, vd.V_MATCH_SAMPLED):
        if rec.get("excluded"):
            return C_MATCH_EXCL
        if kind == vd.V_MATCH_SAMPLED or rec.get("proof") == "sampled" or vd.W_SAMPLED in (rec.get("warnings") or ()):
            return C_MATCH_SAMPLED
        if rec.get("warnings"):
            return C_MATCH_WARNED
        return C_MATCH
    return KIND_CATEGORY.get(kind, C_OTHER)


def label(rec: dict) -> str:
    """보고서에 보이는 판정 이름: 엔진이 붙인 이름(`label`)이 있으면 그대로, 없으면 판정(하위 유형).
    제외 영역이 있는 판정은 "제외 영역 밖에서 ○○"(§10.4 부분 판정)."""
    if rec.get("label"):
        return rec["label"]
    k = rec.get("verdict") or ""
    subs = rec.get("subtypes") or []
    s = f"{k}({', '.join(subs)})" if subs else k
    return f"제외 영역 밖에서 {s}" if rec.get("excluded") and k != vd.V_UNKNOWN else s


__all__ = ["FORMAT", "MODEL", "Stage3Error", "CATEGORIES", "KIND_CATEGORY", "classify", "label",
           "C_MISMATCH", "C_CANDIDATE", "C_UNIMPL", "C_CODE_ONLY", "C_UNKNOWN", "C_GUIDE", "C_BOUND", "C_MATCH_EXCL",
           "C_MATCH_SAMPLED", "C_MATCH_WARNED", "C_MATCH", "C_NOT_COMPARED", "C_OUT", "C_MERGE", "C_NO_EFFECT", "C_OTHER"]
