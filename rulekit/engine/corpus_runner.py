"""코퍼스 사례 실행기(설계도 §18 M0·M1-h). 층마다 그 층의 입력을 받아 판정 목록을 돌려준다.

- `ir`: IR 묶음(`pipeline` 형식) 하나 또는 변형 목록. 결과는 결정 함수마다 판정 하나(`function` 이름으로 맞춤).
- `e2e`: 지침 문장·대역 답표·소스 조각 입력(`e2e-1`) 하나 또는 변형 목록(M3.5, `e2e.run`).
- 다른 층(code·guideline·align·db·report)은 그 단계(M2~M7)에서 더한다.
"""
from __future__ import annotations

from . import e2e, pipeline


class NotYet(NotImplementedError):
    pass


def run(layer: str, data):
    if layer == "ir":
        if isinstance(data, list):
            return [pipeline.run(x) for x in data]
        return pipeline.run(data)
    if layer == "e2e":
        return e2e.run(data)
    raise NotYet(f"{layer} 층 실행기는 아직 없음")


__all__ = ["run", "NotYet"]
