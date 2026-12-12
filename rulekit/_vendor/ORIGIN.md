# 출처

이 폴더의 파일은 사용자의 `welfare-guideline-code-audit` 저장소에서 가져왔다.

| 파일 | 원본 | 원본 커밋 | 바꾼 점 |
|---|---|---|---|
| `_syntax.py` | `tools/_syntax.py` | `d2206c3` | 없음 |
| `_javaparse.py` | `tools/_javaparse.py` | `d2206c3` | `_syntax` 가져오기를 패키지 상대 경로 우선으로 |
| `_jsparse.py` | `tools/_jsparse.py` | `d2206c3` | `_syntax` 가져오기를 패키지 상대 경로 우선으로 |
| `quantities.py` | `tools/quantities.py` | `d2206c3` | 금액 찾기를 `_AMOUNT.finditer`에서 같은 결과의 선형 시간 함수 `_amount_spans`로(원래 정규식은 '원' 없는 숫자 많은 조각에서 지수 시간, `tests/test_quantities_linear.py`) |

- 두 파서는 tree-sitter-java 0.23·tree-sitter-javascript 0.25와 같은 트리를 만든다(원 저장소 16d차 트리 대조 이력). 이 키트에서 다시 대조하지 않았다.
- 모두 표준 라이브러리만 쓴다.
- 원본을 고치면 이 폴더에 다시 복사하고 표의 커밋을 바꾼다. 다시 복사할 때 표의 '바꾼 점'을 다시 적용한다(원본 `d2206c3`에는 금액 정규식의 지수 시간 문제가 그대로 있다).
