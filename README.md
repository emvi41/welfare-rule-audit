# welfare-rule-audit: 지침·소스 규칙 대조 도구(rulekit)

사업안내(지침)와 업무 시스템 소스를 **같은 용어 ID·같은 규칙 형식**으로 만들어 대조하고, 미구현·오구현 **후보**를 찾는 도구와 Qwen Code 스킬이다.

- 판단은 Qwen Code가, 다시 확인할 수 있는 사실의 검사와 기록은 rulekit이, 판정의 확정은 사람이 한다.
- 표준 라이브러리만 쓴다(Python 3.11 이상, 사내 Python 3.14). pip 설치가 필요 없다.
- Java·JavaScript 구문 분석은 `rulekit/_vendor`의 순수 파이썬 파서다(구 레포 welfare-guideline-code-audit에서 가져옴, 출처는 `rulekit/_vendor/ORIGIN.md`).
- 사내 원문·소스·DB 값은 작업 폴더에만 쓴다. 외부로 보내는 기능은 없다.

## 1. 구성

| 위치 | 내용 |
|---|---|
| `rk.py` | 실행기. `py -3.14 rk.py --work <작업폴더> <명령>` |
| `rulekit/terms.py` | 공통 용어 사전: 와이즈메타 표준용어·표준단어 가져오기, 낱말·컬럼명·변수명 → 용어 ID, 임시 용어(PRJ-), 승격·자동 흡수 |
| `rulekit/guideline.py` | 1단계 조각 장부: 내용 기반 조각 ID, 표지(수량·비교어·예외·양태·참조), 쪽별 글자 회계(local-ocr `pages-1`), 쪽 상태·사람 확인, 배정 닫힘, 이전 판 재사용 |
| `rulekit/codeatoms.py` | 2단계 원자 장부: Java·JS·MyBatis XML·eXBuilder6 화면·PL/SQL·배치 XML의 비교·조건·SQL 조건, 상수, 호출 그래프, 파일 지문 캐시, 원자 색인(sqlite) |
| `rulekit/scope.py` | 규칙화 범위: 지정 진입점 ∪ 용어(컬럼·테이블)에서 역추적한 진입점, 차이 보고, 넓은 컬럼 경고, `--all-code` |
| `rulekit/boundary.py` | 시스템 경계: TARGET/EXTERNAL/MANUAL/UNKNOWN 검사, 적용 제외 |
| `rulekit/rules.py` | 두 단계 공통 규칙 형식과 검사(코드 규칙은 인용한 원자의 비교·값과 대조) |
| `rulekit/compare.py` | 3단계 대조: 용어 ID로 짝짓기, 정확한 분수, 단위 환산, 경계 ±1 시험, 기준 테이블 값(스냅샷) |
| `rulekit/report.py` | 정적 HTML 보고서 |
| `rulekit/jobs.py` | 2분 제한을 넘는 명령을 뒤에서 실행 |
| `rulekit/mcp_server.py` | MCP 서버(stdio, 도구 24개) |
| `skills/rule-audit/SKILL.md` | Qwen Code 스킬: 단계별 도구 호출법 |
| `make_bundle.py` | 텍스트 한 파일 반입본(`dist/rulekit-bundle.txt`) 만들기 |
| `tests/` | 가상 예제(생계급여 소득 요건)와 검토 회귀 시험 61건 |
| `docs/review-39f41d8.md` | 독립 검토(39f41d8) 항목별 반영·반박 기록 |

## 2. 설치

### 2.1 개발 PC(인터넷 가능)

```
git clone https://github.com/emvi41/welfare-rule-audit
cd welfare-rule-audit
python -X utf8 -m unittest discover -s tests
```

설치할 패키지는 없다. 키트 파일을 고쳤으면 반입본을 다시 만든다.

```
python -X utf8 make_bundle.py
```

### 2.2 폐쇄망 PC(.md·.txt만 반입)

1. 개발 PC의 `dist/rulekit-bundle.txt` 한 파일을 반입한다(이 파일 자체가 표준 라이브러리만 쓰는 파이썬 프로그램이다).
2. 확인만(쓰지 않음). 반입본 안 파일의 sha256과, 설치 폴더의 파일이 반입본과 같은지를 본다. 다르면 `DIFFERENT <파일>`, 없으면 `MISSING <파일>`을 출력하고 종료 코드 1이다(설치 전에는 모두 MISSING).
   ```
   py -3.14 rulekit-bundle.txt check C:\SSISFrameStudio\workspace\welfare-rule-audit
   ```
3. 설치(각 파일의 sha256을 확인한다. 이미 있는 다른 파일은 지우지 않는다):
   ```
   py -3.14 rulekit-bundle.txt install C:\SSISFrameStudio\workspace\welfare-rule-audit
   ```
4. 스킬 복사: `C:\SSISFrameStudio\workspace\welfare-rule-audit\skills\rule-audit` 폴더를 작업 공간의 `.qwen\skills\rule-audit`로 복사한다.
5. (선택) MCP 등록: Qwen Code `settings.json`의 `mcpServers`에 아래 항목만 더한다. 다른 항목은 그대로 둔다. MCP 없이도 스킬은 명령줄로 같은 일을 한다.
   ```json
   "rulekit": {
     "command": "py",
     "args": ["-3.14", "C:\\SSISFrameStudio\\workspace\\welfare-rule-audit\\rk.py",
              "--work", "C:\\SSISFrameStudio\\workspace\\rule-work", "mcp"],
     "timeout": 600000
   }
   ```

## 3. 실행

`RK`는 `py -3.14 C:\SSISFrameStudio\workspace\welfare-rule-audit\rk.py --work C:\SSISFrameStudio\workspace\rule-work`를 줄인 것이다. 출력은 JSON 하나이고, 종료 코드는 0 정상·2 입력 오류·1 예상 밖 오류다. 코드 페이지 949 콘솔에서 한글이 깨지면 `RK --ascii …`(또는 환경 변수 `RULEKIT_ASCII=1`)로 한글을 `\uXXXX`로 낸다.

| 순서 | 할 일 | 명령(예) |
|---|---|---|
| 0 | 현황 | `RK status` |
| 1 | 용어 사전: 와이즈메타 결과 가져오기, 낱말·식별자 → 용어 ID | `RK terms import --file std_terms.json` · `RK terms resolve 소득인정액 incmRcgnAmt INCM_RCGN_AMT` · `RK terms check` |
| 2 | 1단계 지침: 쪽 텍스트 넣기 → 조각 받기 → 규칙 넣기 → 배정 → 닫힘 확인(사람이 확인한 쪽은 기록) | `RK guideline ingest --pages pages.json` · `RK guideline next --limit 20` · `RK rules put --from g_rules.json` · `RK guideline assign --from assign.json` · `RK guideline coverage` · `RK guideline confirm-page --page 77 --kind checked --reason … --by <이름>` |
| 3 | 2단계 소스: 원자 장부(뒤에서) → 범위 → 원자 받기 → 규칙 넣기 → 닫힘 확인 | `RK job start -- code scan --root D:\src` · `RK code scope --all-terms` · `RK code next --limit 20` · `RK rules put --from c_rules.json` · `RK code coverage` |
| 4 | 기준 테이블 값: 오라클 MCP(SELECT만) 결과를 스냅샷으로 | `RK db put --from snapshot.json` |
| 5 | 3단계 대조와 보고서 | `RK job start -- compare run` · `RK report` |
| - | 뒤에서 돌린 명령 확인(2분 제한 회피) | `RK job status <id> --wait 100` |

- 명령 전체 목록은 `RK --help`, 그룹별은 `RK code --help` 처럼 본다.
- Qwen Code에서는 스킬 `rule-audit`가 위 순서를 단계별로 안내한다(`skills/rule-audit/SKILL.md`). 판정(대응 있음, 미구현 후보, 지침 근거 없음 후보, 적용 제외, 판단 불가)은 모두 후보이고 사람이 확정한다.

## 4. 검증

| 검증 | 명령 | 기대 결과 |
|---|---|---|
| 단위·통합 시험 | `python -X utf8 -m unittest discover -s tests` | `Ran 61 tests ... OK` |
| 반입본·설치 폴더 대조 | `py -3.14 dist\rulekit-bundle.txt check <설치 폴더>` | `ok: <설치 폴더>`, 종료 코드 0 |
| 실행기 동작 | `RK status` (빈 작업 폴더) | 모든 장부 항목이 `false`인 JSON, 종료 코드 0 |
| MCP 왕복 | 시험의 `InterfaceTest`가 initialize·tools/list·tools/call을 확인 | 위 시험에 포함 |

시험 결과(개발 환경, Linux):
- Python 3.14.6, 3.13, 3.12, 3.11에서 61건 통과(검토 반영 2부 기준, `-W error::ResourceWarning` 포함).
- Windows·cmd·Qwen Code 0.21.4에서의 실행(분리 실행, MCP 등록)은 시험하지 않았다.
- 가상 예제 결과는 도구가 설계대로 움직인다는 뜻일 뿐, 실제 지침·소스에서의 정확도가 아니다.

공개 코드 실측(eGovFrame 공통컴포넌트, 기본 제외 적용, 2,500개 파일, Python 3.14.6, 개발 환경 1회 측정). 검토 반영(SQL 절 분리, PL/SQL, 상수 목록) **이전** 코드의 값이며 반영 뒤 다시 재지 않았다:

| 항목 | 값 |
|---|---|
| 첫 스캔 | 8.5초(약 290 파일/초) |
| 다시 스캔(변경 없음) | 2.1초(캐시 1,884건) |
| 원자 | 43,937(기술 분기 14,179, 업무 29,758) |
| 이름만으로 이은 호출 간선 | 1,008 / 15,426 |
| 컬럼 1개로 역추적한 범위(CONFM_AT) | 진입점 36, 업무 원자 1,649(전체의 5.5%) |
| 넓은 컬럼(USE_AT, 쿼리의 13.6%) | 업무 원자 9,577(32%), `wide_columns` 경고 |

## 5. 출처

- 처음 만든 곳: `emvi41/welfare_audit_ssis` 브랜치 `claude/qwen-rule-kit`의 `qwen-kit/`(커밋 `bafa569`). 그 브랜치는 그대로 둔다.
- 설치 폴더 이름은 이 저장소 이름에 맞춰 `qwen-kit`에서 `welfare-rule-audit`로 바꿨다.
