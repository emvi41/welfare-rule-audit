# 독립 검토(39f41d8) 반영 기록

- 대상: `main` 39f41d8(구 브랜치 `claude/qwen-rule-kit` bafa569를 옮긴 첫 커밋)에 대한 독립 검토.
- 반영: 1부 da215a3, 2부(이 문서와 같은 커밋).
- 판정 표기: **수용**(지적대로 고침), **부분 수용**(고쳤지만 남는 한계가 있음), **반박**(근거가 없어 고치지 않음).
- 결과: 모든 항목에 근거가 있어 **반박한 항목은 없다**. 한계가 남는 항목은 "남는 것"에 적었다.
- 검증: Python 3.14.6·3.13·3.12·3.11에서 시험 61건 통과(`-W error::ResourceWarning` 포함). 모두 가상 예제이며, 실제 사업안내·사내 소스·Windows 폐쇄망에서는 실행하지 않았다.

## 치명(C)

| 항목 | 판정 | 고친 것 | 회귀 시험 | 남는 것 |
|---|---|---|---|---|
| C1 PDF 쪽 텍스트 경로·글자 회계 | 수용 | local-ocr `pages-1` 계약(쪽별 글자층 글자 수·OCR 글자 수·품질 관문)을 받는다. 조각 글자 합이 잰 글자 수와 다르거나, 쪽이 빠졌거나, 품질 미달·측정 없음이면 그 쪽이 열린 채 남는다. 사람의 쪽 확인(`confirm-page`)은 그 쪽의 지금 글자에 묶인다 | `test_guideline_ledger.py` 쪽 상태 5건 | 글자 수 일치는 글자가 다 들어왔다는 뜻이지 맞게 읽었다는 뜻이 아니다 |
| C2 SQL·원자 누락 | 수용 | `<where>`·`<trim>`·`<set>` 처리, 소문자 컬럼, 매퍼 namespace로 매퍼 인터페이스 호출 연결, 아무도 부르지 않는 SQL·프로그램은 스스로 진입점이 되어 범위에 남고 `touching_unreached`를 보고, PL/SQL(패키지·프로시저·함수·트리거)·DB 잡·배치 XML 진입점. 2부에서 PL/SQL의 SQL 조건이 문장 끝(`;`)을 넘어 뒤 코드까지 읽던 결함, `END IF`·예외 처리기(`WHEN NO_DATA_FOUND`)를 조건으로 읽던 결함, 하위 질의의 WHERE에서 바깥 절이 끊기던 결함을 찾아 고쳤다 | `test_code_atoms.py` 9건 | 동적 SQL 문자열 조립(`"SELECT … " + x`)은 원자로 읽지 않는다 |
| C3 비교 짝 | 수용 | 한 지침 규칙에 코드 규칙이 여럿이면 모든 짝을 비교해 가장 나쁜 판정을 내고(`pairs`), 효과(effect)도 비교한다. else 분기의 반대 효과는 같은 규칙으로 본다 | `test_rulekit.py` `test_end_to_end_verdicts` | |

## 중요(M)

| 항목 | 판정 | 고친 것 | 회귀 시험 | 남는 것 |
|---|---|---|---|---|
| M1 표지·참조 | 수용 | 비규칙 조각의 금액·비교어·예외어는 하나씩 `explained:`로만 닫는다. 비교어↔`op`(이상 `>=` 이하 `<=` 초과 `>` 미만 `<` 이내 `<=` 미달 `<`). 참조는 `ref:<조각>`·`ref:page:<쪽>`·`ref:external:<이름>`으로 해소 | `test_guideline_ledger.py` 4건 | |
| M2 원자↔규칙 대조 | 수용 | 코드 규칙의 `op`가 인용한 원자의 비교와 같거나 좌우 대칭이어야 하고, else 분기는 `code_form: negated`로 부정을 밝힌다. 리터럴 값은 원자의 리터럴·상수에 있어야 한다(천원·만원·% 환산). 맞지 않으면 `rules_put`이 저장하지 않는다 | `test_rule_checks.py` 6건, `test_equal_threshold_matches` | 원자 하나에 여러 비교가 섞인 식(`a < b && c`)은 원자 단위로만 본다 |
| M3 Java 형태 | 수용 | `BigDecimal` 연산 사슬은 계산 원자 하나, `static final` 상수 값을 원자에 붙임(2부: `Arrays.asList`·`List.of`·배열 상수 목록도), `contains`·`equalsIgnoreCase`·`StringUtils.equals`·`Objects.equals`의 양쪽 값, EUC-KR(CP949) 원본 변환 | `test_code_atoms.py` 4건 | 상수가 다른 상수의 식이면(`A = B * 2`) 값을 계산하지 않는다 |
| M4 문제 규칙의 대조 | 수용 | `rules_put`은 문제 있는 규칙을 저장하지 않고, 남은 문제가 있으면 `compare run`이 거절한다. 보고서에 미완료 배너와 미배정 조각·열린 표지·참조·쪽 상태·열린 원자·규칙 문제 수, 짝별 결과, OCR 품질 열 | `test_incomplete_run_is_marked_in_the_report`, `test_equal_threshold_matches` | |
| M5 용어 병합 충돌 | 수용 | 가져오기·별칭·승격에서 다른 용어와 충돌하면 사전을 바꾸지 않고 `conflicts`로 보고 | `test_provisional_not_duplicated_and_alias_conflict` | |
| M6 성능 | 부분 수용 | 원자 색인을 sqlite(`code/atoms.sqlite`)로 두어 전체 장부를 읽지 않고 ID로 찾고, 연결을 반드시 닫는다(Windows 파일 잠금) | 전체 시험을 `ResourceWarning` 오류로 실행 | 10만 파일 규모 시간은 재지 않았다. README의 eGovFrame 2,500파일 실측은 2부 변경 **이전** 값이다 |
| M7 경계 | 수용 | `EXTERNAL`의 시스템 이름은 `config/boundary.json`의 `external_systems`(사람이 쓰는 목록)에 있어야 한다. `UNKNOWN`은 사람이 고를 `candidates`(TARGET·EXTERNAL·MANUAL 중 하나 이상)가 있어야 한다 | `test_rule_checks.py` 2건, `test_unknown_boundary_never_compared` | |
| M8 ID 안정성 | 수용 | 조각 ID를 내용 기반(`p0077.<6hex>`, 두 번째 문서는 `<문서>/` 접두, 반복은 `~n`)으로. 다시 추출해도 바뀌지 않은 조각의 배정은 유지되고 바뀐 조각의 배정은 stale로 옮긴다. 한 문서를 다시 넣어도 다른 문서는 그대로 | `test_guideline_ledger.py` 3건 | |
| M9 value_ref·설계 필드·위치 | 수용 | `value_ref`에 `multiplier`(기준값의 30%)와 `kind: expr`(용어 ID·숫자·사칙연산) 추가, 대조에서 배수를 곱하고 산식은 글자가 같으면 같은 계산, 다르면 사람에게 넘김(불일치로 만들지 않음). 설계 §8 필드 대응을 `rules.py` 머리말에 적고 `aspect`·`exceptions`·`timing`을 선택 필드로 검사. 모든 '미구현 후보'에 `scope_searched`. 설계 문서 §15.5의 위치를 이 저장소로 고침 | `test_rule_checks.py` 4건 | 산식이 같은 계산인지 기호로 증명하지 않는다 |
| M10 cp949 콘솔 | 부분 수용 | 전역 `--ascii` 또는 `RULEKIT_ASCII=1`로 한글을 `\uXXXX`로 낸다 | `test_ascii_output_for_a_cp949_console` | 실제 Windows cmd·코드 페이지 949에서는 실행하지 않았다 |

## 경미

| 항목 | 판정 | 고친 것 | 회귀 시험 |
|---|---|---|---|
| bundle check가 대상 폴더 미검사 | 수용 | `check`가 설치 폴더의 파일을 반입본과 바이트로 대조해 `MISSING`·`DIFFERENT`를 내고 종료 코드 1. 2부 시험 중 반입본 결함도 찾아 고쳤다: 원문 줄이 `END`로 시작하면(PL/SQL 시험 자료) 파일 끝 표지로 읽혀 파일이 잘렸다. 표지를 `#@FILE`·`#@END`로 바꿔 원문 줄(`#|`)과 겹치지 않게 했다 | `test_text_bundle_installs_a_working_kit` |
| 화면↔스크립트 접두 매칭(codeatoms.py:636) | 수용 | `<이름>.clx.js`와 `<이름>.js`만 정확히 잇는다(`Income2.js`는 `Income.clx`에 붙지 않음) | `test_screen_script_needs_the_exact_name` |
| jobs.py:44 상태 경합 | 수용 | 시작 쪽이 상태 파일을 다시 쓰지 않고 pid를 따로 둔다. 빨리 끝난 작업의 `done`이 `running`으로 덮이지 않는다 | `test_a_fast_job_keeps_its_result` |
| code mark ID 미검증 | 수용 | 원자 장부에 없는 ID면 저장하지 않고 오류 | `test_code_coverage_requires_reasons` |
| 제외 파일 수 미보고 | 수용 | 스캔 결과에 `files_excluded_by_pattern`, `files_other_extension`, `files_skipped` | `test_screen_script_needs_the_exact_name` |
| 260자 경로 미확인 | 부분 수용 | 260자 이상 경로를 세어 보고(`long_paths`)하고 Windows에서는 `\\?\` 접두로 연다 | 없음: Linux에서는 그 경로가 생기지 않아 시험하지 못했다 |
| 임시 파일 경합 | 수용(검토 밖) | 장부 쓰기의 임시 파일 이름에 프로세스 번호를 붙였다 | 전체 시험 |

## 하지 않은 것

- 실제 사업안내 PDF·사내 소스·오라클 기준 테이블로의 정확도 측정.
- Windows·cmd·Qwen Code 0.21.4에서의 실행(뒤에서 실행, MCP 등록, `--ascii`).
- 10만 파일 규모의 시간 측정.
