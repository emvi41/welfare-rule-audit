"""실제 파일럿(설계도 §13.4, §18 M10): 층화 표본, 담당자 독립 정답표, 정밀도·재현율과 집계 내보내기.

- `base`: 비교 묶음(보고서 구분 → 담당자 답), 답 목록, 윌슨 구간
- `population`: 재현율 모집단(지침 규칙, 코드 효과 지점)과 층
- `sample`: 설정 검사, 층마다 정밀도·재현율 표본(씨앗 고정)
- `sheets`: 답안지(.tsv) 쓰기·읽기·검사(표본 칸이 바뀌면 거절)
- `measure`: 정밀도·재현율·비율·시간, 집계만 담은 요약과 그 검사
- `run`: 작업 폴더 순서(표본 → 재현율 답안지 → 정밀도 답안지 → 집계)
"""
from .base import PilotError
from .run import precision_sheet, sample_start, score

__all__ = ["PilotError", "sample_start", "precision_sheet", "score"]
