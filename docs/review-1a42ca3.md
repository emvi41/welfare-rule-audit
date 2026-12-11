# 독립 재검토(1a42ca3) 반영 기록

- 대상: `main` 1a42ca3(첫 검토 반영 뒤)에 대한 독립 재검토. 사용자가 연 별도 세션에서 했다.
- 반영 커밋: 9ccd9f5(K1), e4e066c(K3·M3), ecd6bc7(K4·M1), 1ca5005(commonDao·action), 0aa4e56(M2·PL/SQL·GitLab), 4b040ec(K2), b8780e6(오라클 조회 전용), 2b290d7(M4·공통코드·산식), 99774d5(M5~M7·경미), 12057c3(M5 나머지·회귀 시험). 같은 기간에 사용자 요구로 넣은 것(3단계 HTML 보고서, JS 공통 래퍼, 온라인·배치 두 시스템)은 끝의 "검토 밖 변경"에 적었다.
- 판정 표기: **수용**(지적대로 고침), **부분 수용**(고쳤지만 한계가 남거나 방법을 바꿈), **반박**(고치지 않음, 이유를 적음).
- 검증: Python 3.14.6·3.13·3.12·3.11에서 시험 128건 통과(`-W error::ResourceWarning`). 모두 가상 예제다. 실제 사업안내·사내 소스·오라클·Windows 폐쇄망·Qwen Code에서는 실행하지 않았다.

## 치명(K)

| 항목 | 판정 | 고친 것 | 회귀 시험 | 남는 것 |
|---|---|---|---|---|
| K1 지침 쪽 텍스트 계약 | 부분 수용 | 글자 수·관문은 local-ocr-mcp의 `pages-1` 계약에서만 받는다(아무 JSON의 자기신고 `measured_chars`는 계수로 쓰지 않음). 계약의 문서 쪽수로 끝쪽 누락을 찾는다. 관문은 `pass`만 닫히고 `fail`·`low_confidence`·`hold`는 열린 채 남는다. 글자 0쪽은 `pass`여도 사람이 확인해야 닫힌다. 장부가 고쳐지면 쪽 합계를 조각에서 다시 센다(guideline.py:181의 늘 같던 비교). 단위 없는 표 숫자(820,556)도 표지가 된다 | `test_guideline_ledger.py` `ExtractorContractTest` 6건, `test_local_ocr_output_is_read_as_the_contract`(local-ocr pages-1 예시 파일) | **rulekit에 PDF 글자층 추출기를 넣지 않았다.** 사용자가 PDF→텍스트는 local-ocr-mcp가 맡는다고 정했다(2026-12-11). 그래서 local-ocr-mcp 없이 쪽 텍스트만 넣으면 그 쪽들은 `unmeasured`로 남고 사람 확인 전에는 닫히지 않는다 |
| K2 `context.when` 다른 값과 짝지음 | 수용 | 지침 가구원수별 표는 규칙 하나와 값 표(`value_ref.kind: table`)로 쓴다. 코드와 2층으로 비교한다: 구조(항목·연산자·조회 키 묶음)와 값(오라클 스냅샷의 같은 키 행, 조회 시각 기록). when 키가 같고 값이 다른 코드 규칙은 짝에서 빼고 차이로 세지 않는다. 하드코딩 분기는 when 값이 고르는 표 행 하나와 비교하고, 덮은 행을 기록한다. 연도 컬럼은 용어·표준단어로 정해지면 확정, 이름 패턴만으로는 사람 확인 | `test_value_table.py` 10건 | 쿼리가 참거짓을 직접 돌려주는 형태(WHERE 비교)는 원자 하나로 같은 비교에 들어간다는 것만 시험했다. 사내 매퍼로 확인하지 않았다 |
| K3 두 원자를 함께 인용한 우회 | 수용 | 규칙 조건마다 원자 ID 하나와 항목 쪽(left/right)을 지정한다. 연산자·값·부정 여부는 도구가 구문 트리에서 읽는다(Qwen이 쓰지 않음). else 분기는 트리로 확인한다. `age>65 && income<=…`에 `연령>=65`를 붙이던 우회는 거절된다 | `test_rule_checks.py` `CodeAtomTest` 7건(`test_the_k3_bypass_is_refused`) | |
| K4 MyBatis `<include>` | 수용 | `<sql>` 조각을 `refid`로 펼친다(다른 namespace, 중첩, `<property>` 치환). include 간선을 만들고, 못 찾은 refid는 `unresolved_includes`로 보고한다. 조각 자체는 원자 소유자가 아니다 | `test_code_atoms.py` `IncludeTest` 5건 | |

## 중대(M)

| 항목 | 판정 | 고친 것 | 회귀 시험 | 남는 것 |
|---|---|---|---|---|
| M1 iBATIS sqlMap·`@Select` | 부분 수용 | sqlMap 파일은 세어 `ibatis_sqlmap_files`로 경고한다. 사내 호출 방식인 `commonDao.select/selectOne/selectList/insert/update/delete("ns.id")`를 1급 간선으로 이었다(상수·문자열 연결·지역 변수 추적, 못 읽은 ID와 문이 없는 ID 목록) | `test_ibatis_sqlmap_is_counted_as_a_warning`, `DaoCallTest` 3건 | `@Select`는 지원하지 않는다. 사용자가 애노테이션을 쓰지 않는다고 답했다(2026-12-11) |
| M2 PL/SQL 원자 누락 | 수용 | `WHILE`·`EXIT WHEN`·`:=` 계산·`DECODE` 원자. SQL이 부르는데 소스 파일이 없는 FUNCTION·PROCEDURE는 목록(`db_objects_without_source`)으로 내고, 오라클 MCP로 읽은 `ALL_SOURCE` 행을 조회문·조회 시각과 함께 저장해 다음 스캔에 넣는다 | `DbSourceTest` | |
| M3 기술 분기 분류가 업무 조건을 숨김 | 수용 | null이 섞인 식은 하위식 단위로 판정한다. 반복 변수는 컬렉션 크기·0·1과 비교할 때만 기술 분기이고 `i < maxMonths`는 업무로 남는다. 기술 원자는 이유별 표본(`technical_sample.jsonl`)을 사람이 본다 | `test_loop_counter_against_a_size_is_technical_against_a_limit_is_business`, `test_technical_atoms_go_to_a_person_as_a_sample` | 표본 크기는 이유별 고정 수다. 놓침률을 재지 않았다 |
| M4 형식이 다른 값 | 수용 | 값 목록은 집합으로 비교하고, 목록과 단일 값은 판단 불가로 사람에게 넘긴다. 공통코드는 ssis-api(와이즈메타)에서 가져온 뜻으로 바꿔 비교하고, 뜻이 없으면 판단 불가(추측하지 않음). 효과의 "반대"는 두 값만 있는 경우(참/거짓, Y/N, 충족/미충족, 코드 두 개뿐인 그룹)에만 인정하고 그 밖은 "다른 효과" | `test_codes.py` 7건 | |
| M5 규모 | 부분 수용 | 규칙 검사(`check_all`)와 범위 계산(`code scope`)이 원자 장부를 목록으로 읽지 않는다(sqlite 색인 조회, 한 줄씩 읽기). 색인 재생성도 한 줄씩 넣는다 | `test_check_all_does_not_load_the_atom_ledger`, `test_scope_does_not_load_the_atom_ledger` | `code scan` 자체는 모든 파일 결과와 원자를 메모리에 둔 채 잇는다. 호출 그래프(`graph.json`)도 한 번에 읽는다. 10만 파일 규모의 메모리·시간은 재지 않았다. 검토의 786MB·6GB 추정도 다시 재지 않았다 |
| M6 `confirm-page --by qwen` | 수용 | 쪽 확인은 입력·출력이 모두 콘솔일 때만 받고, 화면에 띄운 네 자리 숫자를 사람이 입력해야 기록된다. 파이프 입력, 모델·에이전트 이름(qwen, claude, gpt, 모델, 자동 등)은 거절한다. MCP 도구에는 쪽 확인이 없다. 한 겹 더 막는 Qwen Code `permissions.deny` 예시를 README §2.2에 넣었다 | `M6Test` 3건 | Qwen Code가 명령을 가상 터미널(pty)로 돌리면 콘솔 검사를 통과할 수 있다. 그래도 화면의 숫자를 입력해야 한다. deny 형식이 0.21.4에서 먹는지는 확인하지 않았다 |
| M7 반려된 고친 판 | 수용 | 고친 판이 검사에서 반려되면 저장된 이전 판에 `revision_rejected`를 표시하고, 규칙 검사의 열린 문제로 남겨 대조가 거절된다 | `test_rejected_revision_is_an_open_problem` | |

## 경미

| 항목 | 판정 | 고친 것 / 이유 | 회귀 시험 |
|---|---|---|---|
| XML 줄 번호가 DOCTYPE만큼 밀림 | 수용 | DOCTYPE을 지울 때 줄 수를 지킨다 | `test_doctype_keeps_line_numbers` |
| SKILL.md 쪽 상태 키 이름 | 수용 | `missing_source_pages`·`blank_pages`·`unmeasured_pages`·`held_pages` 등 실제 키로 고쳤다 | 문서 |
| when 값 원자 대조 없음 | 반박 | K3 수정(e4e066c) 뒤에는 when 값도 인용한 원자에서 읽어 맞춰 본다. 재검토 시점 코드(1a42ca3)에는 없었으나 이 반영에서 이미 고쳐졌다 | `WhenTest.test_when_value_is_checked` |
| 반복 변수 비교 숨김 | 수용 | M3과 같다 | 위 M3 시험 |
| 제외 패턴 `*/moment*`·`*jquery*` 과다 | 수용 | `*/jquery/*`·`*/jquery*.js`·`*/moment/*`·`*/moment*.js` 같은 폴더·파일 이름으로 좁혔다(`momentCalc.java` 같은 업무 파일이 빠지지 않음) | `test_library_excludes_do_not_hide_business_code` |
| `~n` 번호 밀림 | 부분 수용 | 코드 원자: 같은 기준 ID가 반복되면 조건·주변 문맥 지문 네 자리(`~xxxx`)로 나누고 완전히 같은 복사본만 `.n`을 붙인다. 하나를 지워도 다른 ID가 움직이지 않는다. 규칙이 인용한 `.n` 원자의 줄이 바뀌면 문제로 알린다. 지침 조각: `~n`을 유지한다. 같은 쪽의 같은 글자 조각이라 번호가 바뀌어도 배정된 내용은 같다 | `RepeatIdTest` 2건 |
| jsonl 동시 쓰기 잠금 없음 | 수용 | 쓰는 API는 작업 폴더 잠금(`.rulekit.lock`, 재진입 가능, 60초 대기, 10분 지난 잠금은 넘겨받음) 안에서 돈다. Windows에서 파일 교체가 잠시 막히면 다시 시도한다 | `test_lock_waits_times_out_and_takes_over_stale` |

## 검토 밖 변경(사용자 요구)

| 변경 | 커밋 | 회귀 시험 |
|---|---|---|
| 오라클 조회 전용 이중 차단(SELECT·WITH 한 문장만, 저장 때 다시 검사), 실행 때 도구 목록에서 역할별 선택 기록(쓰기 이름 거절) | b8780e6 | `test_readonly.py` 6건 |
| 3단계 한 파일 HTML 보고서(외부 파일 없음, 그림 6개, 규칙별 근거 펼침) | 8ad2718 | `test_rulekit.py` 보고서 검사 |
| 지침 값 표의 산식 행(8인 이상 가구 등)을 도구가 계산 | 2b290d7 | `test_formula_rows.py` 4건 |
| eXBuilder6 공통 JS 래퍼(`util.submit.send`, `globals.util`)·콜백·리스너, 컴파일된 `.clx.js` 화면, 서브미션 변수의 action | 9e85452, 4e7888e | `test_js_wrapper.py` 3건 |
| 온라인·배치를 `--root 이름=경로`로 함께 읽고 시스템마다 따로 연결 | 79f009b | `test_two_systems.py` 4건 |

## 하지 않은 것

- 실제 사업안내 PDF·사내 소스·오라클 기준 테이블·와이즈메타로의 정확도 측정.
- Windows·cmd·Qwen Code 0.21.4에서의 실행(뒤에서 실행, MCP 등록, `--ascii`, 쪽 확인 콘솔 검사, `permissions.deny`).
- 10만 파일 규모의 시간·메모리 측정.
