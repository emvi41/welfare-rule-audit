"""1단계 지침 → IR(설계도 §8, M6).

모듈(처리 순서 §8.2):
- `markers`: 표지 집합(프로필 값, 기본 `markers.default.json`)과 채우기·2회차 대상 판정(1-3·1-4)
- `segment`: 분절·개요 트리·저신뢰 숫자 표시(1-1·1-2)
- `tables`: 표 칸 격자 → 값 표(칸 수·값 읽기·칸 신뢰도, 1-5)
- `plan`: 선별·1회차·2회차 묶음 계획(1-4·1-6·1-7)
- `oracle`: 판단 답(Qwen 몫, 시험은 대역 답표)
- `check`: 결정적 검증과 두 회차 비교(조각 지역 결정 함수, 1-8)
- `link`: 예외·대체·기댐 연결과 두 회차 연결 대조·연결 검증(1-9·1-9b)
- `merge`: 통합과 규칙군(1-10·1-11)
- `run`: 묶어 돌리기와 장부(1-12)
"""
from .base import FORMAT, GuideError
from .run import build, bundle, ledger_entry, run

__all__ = ["FORMAT", "GuideError", "build", "bundle", "ledger_entry", "run"]
