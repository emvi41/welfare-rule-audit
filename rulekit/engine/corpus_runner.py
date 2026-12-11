"""코퍼스 사례 실행기(설계도 §18 M0·M1-h). 층마다 그 층의 입력을 받아 판정 목록을 돌려준다.

- `ir`: IR 묶음(`pipeline` 형식) 하나 또는 변형 목록. 결과는 결정 함수마다 판정 하나(`function` 이름으로 맞춤).
- 다른 층(code·guideline·align·db·e2e·report)은 그 단계(M2~M7)에서 더한다.
"""
from __future__ import annotations

from . import pipeline


class NotYet(NotImplementedError):
    pass


def run(layer: str, data):
    if layer == "ir":
        if isinstance(data, list):
            return [pipeline.run(x) for x in data]
        return pipeline.run(data)
    raise NotYet(f"{layer} 층 실행기는 아직 없음")


__all__ = ["run", "NotYet"]
