"""3단계 대조 결과 정리와 보고서(설계도 §10.2 3-9·3-10, §10.4~§10.6, §18 M7).

판정 자체는 `pipeline`(3-0~3-8)이 낸다. 이 꾸러미는 그 판정을 보고서 단위로 정리한다.

- `base`: 형식·오류·판정 분류(§10.4 판정 유형을 보고서 구분으로)
- `records`: 판정 기록(§10.5 근거: 지침 문서·쪽·인용, 코드 진입점 → 효과 경로(파일:줄)·맥락, 반례, 경고, 제외 영역, 증명·표본)
- `families`: 규칙군 대응표(§10.2 3-9, 양방향 덮인 비율, 여러 묶음에 걸친 판정)
- `score`: 판정 유형별 정밀도·재현율(§13.3, 정답표와 대조)
- `html`: 외부 파일 없는 HTML 한 개(§10.6, 요약·규칙군만 처음 그리고 판정은 압축 덩어리로 넣어 펼칠 때 그림)
- `run`: 입력(`stage3-1`) → 판정 → 보고서 모형(`assemble`) → HTML, 코퍼스 보고서층 실행
"""
from .base import FORMAT, Stage3Error, classify, CATEGORIES
from .run import assemble, build, check_html, run, render

__all__ = ["FORMAT", "Stage3Error", "classify", "CATEGORIES", "build", "assemble", "check_html", "run", "render"]
