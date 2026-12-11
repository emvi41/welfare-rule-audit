# 데이터 계약(설계도 §5·§18 M1-h)

| 파일 | 계약 | 쓰는 곳 |
|---|---|---|
| `ir-1.schema.json` | 공통 규칙 표현 IR-1(§6·§9.7)과 IR 묶음 `ir-case-1`. 맨 위는 묶음, `$defs`의 `rule`·`cond`·`term`·`path`·`read`는 따로 참조 | `rulekit.engine.pipeline.load`, 코퍼스 IR층 |
| `pages-2.schema.json` | local-ocr-mcp의 쪽 계약(§8.1). 그 저장소 `schema/pages-2.schema.json`과 같은 바이트 | 1단계 지침 읽기 |
| `examples/pages-2-*.json` | local-ocr-mcp가 자기 처리로 만든 고정 예제(글자층 1개, OCR 1개) | 계약 시험 |

- 검사기는 `rulekit/engine/schema.py`(표준 라이브러리, JSON Schema 2020-12의 부분 집합)다. 반입 PC에 jsonschema가 없어서다. 스키마에 검사기가 모르는 낱말이 있으면 검사하지 않고 오류를 낸다.
- `ir-1`의 열거 값은 `rulekit.engine.ir`·`substitute`의 상수와 같아야 한다. 상수를 바꾸면 스키마도 바꾼다(`tests/test_contracts.py`가 대조).
- `pages-2`를 바꾸는 쪽은 local-ocr-mcp다. 바뀌면 스키마와 예제를 그대로 복사해 온다. 옆에 local-ocr-mcp 작업본이 있으면(`LOCAL_OCR_MCP` 환경 변수 또는 `../local-ocr-mcp`) 계약 시험이 두 저장소의 바이트가 같은지 본다.
- 가져온 판: local-ocr-mcp `200abfa`(스키마·예제를 마지막으로 바꾼 커밋).
