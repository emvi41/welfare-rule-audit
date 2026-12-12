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
| `rulekit/terms.py` | 공통 용어 사전: 와이즈메타(ssis-api) 표준용어·표준단어·공통코드 가져오기, 낱말·컬럼명·변수명 → 용어 ID, 공통코드 값 → 뜻, 임시 용어(PRJ-), 승격·자동 흡수 |
| `rulekit/guideline.py` | 1단계 조각 장부: 내용 기반 조각 ID, 표지(수량·비교어·예외·양태·참조), 쪽별 글자 회계(local-ocr `pages-1`), 쪽 상태·사람 확인, 배정 닫힘, 이전 판 재사용 |
| `rulekit/codeatoms.py` | 2단계 원자 장부: Java·JS·MyBatis XML(`<include>` 펼침)·eXBuilder6 화면(`.clx`, 컴파일된 `.clx.js`)·PL/SQL·배치 XML의 비교·조건·SQL 조건, 상수, 호출 그래프(`commonDao.select*("ns.id")`, 공통 JS 객체 `util.submit.send`, 콜백), 온라인·배치 따로 연결, 파일 지문 캐시, 원자 색인(sqlite) |
| `rulekit/scope.py` | 규칙화 범위: 지정 진입점 ∪ 용어(컬럼·테이블)에서 역추적한 진입점, 차이 보고, 넓은 컬럼 경고, `--all-code` |
| `rulekit/boundary.py` | 시스템 경계: TARGET/EXTERNAL/MANUAL/UNKNOWN 검사, 적용 제외 |
| `rulekit/rules.py` | 두 단계 공통 규칙 형식과 검사(코드 규칙은 인용한 원자의 비교·값과 대조), 값 표의 산식 행(8인 이상 가구 등) 계산 |
| `rulekit/compare.py` | 3단계 대조: 용어 ID로 짝짓기, 정확한 분수, 단위 환산, 경계 ±1 시험, 기준 테이블 값(스냅샷), 공통코드 뜻 비교, 값 목록 집합 비교 |
| `rulekit/report.py` | 외부 파일 없는 한 파일 HTML 보고서: 판정 분포·깔때기·쪽 띠·열지도·업무 영역 그림, 규칙별 근거 펼침 |
| `rulekit/jobs.py` | 2분 제한을 넘는 명령을 뒤에서 실행: 같은 명령이면 같은 작업 ID, 맥박(heartbeat)으로 살아 있는지 확인, 죽은 작업은 '중단됨(이어서 가능)', 같은 명령이 둘이면 뒤의 것이 멈춤, `--wait`는 100초까지 |
| `rulekit/mcp_server.py` | MCP 서버(stdio, 도구 44개). `mcp --server rk-guide\|rk-code\|rk-terms\|rk-db\|rk-audit`로 분야별 5개(각 8~16개)로 나눠 띄운다. 사람만 하는 도구(쪽 확인, 판정 확인)는 어느 서버에도 없다 |
| `skills/rule-audit/SKILL.md` | Qwen Code 스킬: 단계별 도구 호출법 |
| `make_bundle.py` | 텍스트 한 파일 반입본(`dist/rulekit-bundle.txt`) 만들기 |
| `tests/` | 가상 예제(생계급여 소득 요건)와 검토 회귀 시험, 코퍼스 133종(`tests/corpus/`, 단계 전 사례는 엄격한 예상 실패) |
| `docs/review-39f41d8.md`, `docs/review-1a42ca3.md` | 독립 검토 항목별 반영·반박 기록 |
| `docs/design.md` | 설계(현재 판) |
| `docs/p0-procedure.md` | 사내 PC 수작업 사전 시험(P0) 순서와 기록 서식 |
| `docs/pilot-procedure.md` | 실제 파일럿(정밀도·재현율 표본, 담당자 독립 정답표, 집계만 반출) 순서와 기록 서식 |
| `rulekit/engine/` | 판정 엔진: IR·결정 함수·판정(`pipeline.py`), 코드 쪽 규칙화(`codeside.py`·`codepath/`, 진입점 묶음마다 sqlite 저장소로 내보내고 끊기면 이어 함), 용어·효과 정렬(`align/`), 지침 쪽 규칙화(`guidepath/`), 대조 결과 정리·보고서(`stage3/`, 규칙군 대응표·정밀도·재현율·HTML 한 개, 사람 확인 이어받기), 실제 파일럿(`pilot/`, 층화 표본·답안지·집계), 측정 틀(`metrics.py`) |
| `rulekit/engine/work/` | 엔진 작업 폴더(`<작업폴더>/engine/`): 코드 규칙 저장소(`coderules.py`), 판정·보고서·사람 확인(`report.py`), Qwen 판단 요청·답 검사(`qwen.py`, 방식 1 자식 프로세스·방식 2 MCP), 지시문(`prompts.py`) |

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
   도구가 많아 한 서버로 부담되면 분야별 서버로 나눠 등록한다. 위 항목 대신 이름만 바꾼 다섯 항목을 더하고, 각 `args` 끝에 `"--server", "rk-guide"`(지침·Qwen 판단), `"rk-code"`(코드), `"rk-terms"`(용어·공통코드), `"rk-db"`(기준 테이블), `"rk-audit"`(규칙·대조·보고·판정 현황)를 붙인다. `status`·`job_status`는 모든 서버에 있다.

6. 쪽 확인을 Qwen이 실행하지 않게(사람이 직접 추가, 선택): `guideline confirm-page`는 콘솔에서 사람이 보이는 숫자를 입력해야 기록되지만, 한 겹 더 막으려면 작업 공간 `.qwen\settings.json`의 `permissions.deny`에 다음을 더한다. Qwen Code 0.21.4에서 이 형식이 그대로 먹는지는 확인하지 않았다[미확인]. 더한 뒤 Qwen에게 그 명령을 시켜 거절되는지 한 번 본다.
   ```json
   "Bash(py -3.14 * guideline confirm-page*)"
   ```

### 2.3 함께 쓰는 MCP 서버

rulekit은 다른 MCP를 직접 부르지 않는다. Qwen Code가 아래 서버로 조회하고, 그 결과를 rulekit 명령에 넣는다.

| MCP 이름 | 쓰는 단계 | 쓰는 일 | 지킬 것 |
|---|---|---|---|
| local-ocr-mcp | 1단계 | 지침 PDF 쪽 → 텍스트(`pages-1`) | 반입·실행은 보안팀 승인 범위 안에서 |
| ssis-api(와이즈메타) | 1·2·3단계 | 표준용어·표준단어, 공통코드 그룹·코드값의 뜻 | 조회만 |
| gitlab | 2단계 | 소스 내려받기·이력·파일 확인 | 읽기만(만들기·병합·댓글·푸시 금지) |
| oracle19c-mcp | 2·3단계 | 기준 테이블 행(연도별), 테이블 명세, `ALL_SOURCE`의 함수·프로시저 원문 | SELECT만. `db put`·`code db-source`는 조회문이 읽기 전용 SELECT 하나가 아니면 거절한다 |

## 3. 실행

`RK`는 `py -3.14 C:\SSISFrameStudio\workspace\welfare-rule-audit\rk.py --work C:\SSISFrameStudio\workspace\rule-work`를 줄인 것이다. 출력은 JSON 하나이고, 종료 코드는 0 정상·2 입력 오류·1 예상 밖 오류다. 코드 페이지 949 콘솔에서 한글이 깨지면 `RK --ascii …`(또는 환경 변수 `RULEKIT_ASCII=1`)로 한글을 `\uXXXX`로 낸다.

| 순서 | 할 일 | 명령(예) |
|---|---|---|
| 0 | 현황 | `RK status` |
| 1 | 용어 사전: 와이즈메타 결과 가져오기(용어·낱말·공통코드), 낱말·식별자 → 용어 ID | `RK terms import --file std_terms.json` · `RK terms import --kind code --file codes.json` · `RK terms resolve 소득인정액 incmRcgnAmt INCM_RCGN_AMT` · `RK terms codes --group INCM_SE_CD` · `RK terms check` |
| 2 | 1단계 지침: 쪽 텍스트 넣기 → 조각 받기 → 규칙 넣기 → 배정 → 닫힘 확인(사람이 확인한 쪽은 기록) | `RK guideline ingest --pages pages.json` · `RK guideline next --limit 20` · `RK rules put --from g_rules.json` · `RK guideline assign --from assign.json` · `RK guideline coverage` · `RK guideline confirm-page --page 77 --kind checked --reason … --by <이름>` |
| 3 | 2단계 소스: 원자 장부(뒤에서) → 범위 → 원자 받기 → 규칙 넣기 → 닫힘 확인 | `RK job start -- code scan --root online=C:\SSISFrameStudio\workspace\ssis-ubu-online --root batch=C:\SSISFrameStudio\workspace\ssis-ubu-batch` · `RK code scope --all-terms` · `RK code next --limit 20` · `RK rules put --from c_rules.json` · `RK code coverage` |
| 4 | 기준 테이블 값: 오라클 MCP(SELECT만) 결과를 스냅샷으로 | `RK db put --from snapshot.json` |
| 5 | 3단계 대조와 보고서 | `RK job start -- compare run` · `RK report` |
| 5' | 엔진 경로(작업 폴더에 `engine/input.json`이 있으면 `compare run`·`report`가 엔진으로 간다) | `RK engine code-rules --root <소스>`(뒤에서 작업, 끊기면 같은 명령으로 이어 함) · `RK engine qwen plan` → `RK engine qwen next`/`put` 또는 `RK engine qwen run` · `RK engine report` · `RK engine status` |
| 6 | 판정 확인(사람만, 콘솔에서) | `RK engine review next` · `RK engine review put --fp <지문> --decision 확인\|기각\|보류 --by <이름>` |
| 7 | 실제 파일럿(사람이 정답, `docs/pilot-procedure.md`) | `RK engine pilot sample` → 담당자가 `engine/pilot/recall.tsv` 채움 → `RK engine pilot precision` → `precision.tsv` 채움 → `RK engine pilot score`(밖으로는 `summary.txt`·`summary.json`만) |
| - | 뒤에서 돌린 명령 확인(2분 제한 회피) | `RK job status <id> --wait 100` |

- 소스 최상위가 하나면 `--root D:\src`, 따로 배포되는 시스템이 여럿이면 `--root 이름=경로`를 되풀이한다. 시스템마다 따로 잇기 때문에 두 시스템에 같은 이름의 클래스·SQL ID가 있으면 `java:CommonDao.select@online`처럼 뒤에 시스템 이름이 붙는다. DB 원문(`code db-source`)은 두 시스템이 함께 쓴다.
- 명령 전체 목록은 `RK --help`, 그룹별은 `RK code --help` 처럼 본다.
- Qwen Code에서는 스킬 `rule-audit`가 위 순서를 단계별로 안내한다(`skills/rule-audit/SKILL.md`). 판정(대응 있음, 미구현 후보, 지침 근거 없음 후보, 적용 제외, 판단 불가)은 모두 후보이고 사람이 확정한다.

## 4. 검증

| 검증 | 명령 | 기대 결과 |
|---|---|---|
| 단위·통합 시험 | `python -X utf8 -m unittest discover -s tests` | `OK`(예상 실패는 단계 전 코퍼스 사례) |
| 반입본·설치 폴더 대조 | `py -3.14 dist\rulekit-bundle.txt check <설치 폴더>` | `ok: <설치 폴더>`, 종료 코드 0 |
| 실행기 동작 | `RK status` (빈 작업 폴더) | 모든 장부 항목이 `false`인 JSON, 종료 코드 0 |
| MCP 왕복 | 시험의 `InterfaceTest`가 initialize·tools/list·tools/call을 확인 | 위 시험에 포함 |

시험 결과(개발 환경, Linux):
- GitHub Actions: Linux Python 3.11~3.14, Windows Python 3.14에서 컴파일·pyflakes·`-W error` 시험·묶음 최신 확인(`.github/workflows/ci.yml`).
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
