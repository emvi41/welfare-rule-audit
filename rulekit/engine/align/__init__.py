"""용어·효과 정렬(설계도 §7, M5). 모듈:

- `base`: 자료형(항목·후보·결정), 형식 이름, 상태
- `dictionary`: 표준용어·표준단어·프로젝트 용어·공통코드 뜻 찾기
- `items`: 수요 기반 정렬 항목 모으기(효과 항목·술어 항목)
- `candidates`: 후보와 근거(이름·동의어·단어 분해·물리명·값·공통코드)
- `decide`: 사람 확인·자동 확정·표본 검사·Qwen 제안·대기열
- `effects`: 효과 정렬 상태와 짝(§10.2 3-0·3-2)
- `rewrite`: 정렬 결과를 IR 묶음에 반영(술어 정렬, 미정은 opaque)
- `derived`: 파생 개념 정의 비교(§10.2 3-8)
- `run`: `align-1` 입력 → 정렬 기록·판정
"""
from .base import FORMAT, AlignError
from .run import build, finish, run

__all__ = ["FORMAT", "AlignError", "build", "finish", "run"]
