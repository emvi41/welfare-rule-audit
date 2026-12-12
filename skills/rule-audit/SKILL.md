---
name: rule-audit
description: 복지 사업안내(지침) PDF와 업무 시스템 소스를 같은 용어·같은 형식의 규칙으로 만들고 대조해 미구현·오구현 후보를 찾는다. 지침 규칙 도출(1단계), 소스 규칙 도출(2단계), 대조·보고(3단계), 용어 통일, 연계 시스템 몫 제외, 기준값 오라클 조회 때 사용한다.
---

# 지침·소스 규칙 대조 (rulekit)

너는 판단을 하고, rulekit 도구는 다시 확인할 수 있는 사실을 검사하고 기록한다.
- 네가 정하는 것: 조각이 규칙인지, 규칙의 뜻, 어느 용어인지, 대상 시스템의 몫인지, 원자가 업무 조건인지.
- 도구가 정하는 것: 인용이 원문에 그대로 있는지, 모든 조각·표지·원자가 닫혔는지, 용어가 등록 ID인지, 값·경계 비교, 판정 집계.
- 사람이 정하는 것: 판정의 확정. 판정은 모두 후보다.

## 0. 도구 부르는 법

MCP 서버 `rulekit`이 등록되어 있으면 그 도구(`terms_resolve`, `rules_put` 등)를 쓴다. 없으면 명령줄을 쓴다. 분야별 서버(`rk-guide`·`rk-code`·`rk-terms`·`rk-db`·`rk-audit`)로 나눠 등록되어 있으면 도구 이름은 같고 서버만 다르다.
명령은 cmd 문법으로 한 줄씩 실행한다. 출력은 JSON 하나다.

```
py -3.14 C:\SSISFrameStudio\workspace\welfare-rule-audit\rk.py --work C:\SSISFrameStudio\workspace\rule-work status
```

아래에서 `RK`는 `py -3.14 C:\SSISFrameStudio\workspace\welfare-rule-audit\rk.py --work C:\SSISFrameStudio\workspace\rule-work`를 줄인 것이다. 실제 명령에는 전체를 쓴다.

- 명령은 2분 안에 끝나야 한다. 오래 걸릴 수 있는 명령(전체 소스 스캔, 대조)은 뒤에서 돌린다:
  `RK job start -- code scan --root online=<온라인 소스> --root batch=<배치 소스>` → 나온 `id`로 `RK job status <id> --wait 100`을 `state`가 `done`이나 `failed`가 될 때까지 되풀이한다.
  MCP에서는 같은 도구에 `"background": true`를 넣고 `job_status`로 확인한다.
- 많은 항목(규칙, 배정, 스냅샷)은 작업 폴더 안 파일(JSON 목록 또는 한 줄에 하나)로 쓰고 `--from <파일>`로 넘긴다.
- 매 세션 시작 때 `RK status`로 현황을 본다. 기억보다 이 결과를 믿는다.
- 콘솔에서 한글이 깨지면(코드 페이지 949) `RK` 바로 뒤에 `--ascii`를 붙인다(한글이 `\uXXXX`로 나온다). 환경 변수 `RULEKIT_ASCII=1`도 같다.
- 도구가 `ok: false`나 `problems`를 내면 내용을 고쳐 다시 넣는다. 검사를 피하려고 값을 지우거나 사유를 지어내지 않는다.

### 0.1 사내 MCP 서버 세 개

| 서버 이름 | 하는 일 | 쓰는 단계 |
|---|---|---|
| `oracle19c-mcp` | 기준 테이블 값 조회, 테이블 명세(컬럼·주석), PL/SQL·FUNCTION 스크립트(ALL_SOURCE) | 2·3단계 |
| `ssis-api` | 와이즈메타: 표준용어·표준단어·공통코드 뜻 | 1·2단계 |
| `gitlab` | 소스 파일·트리·검색·커밋 읽기 | 2단계 |

도구 이름은 미리 정해 두지 않는다. 세션에서 처음 쓸 때:
1. 그 서버가 실제로 낸 도구 목록을 읽는다.
2. 역할마다 도구를 하나 고른다. `oracle19c-mcp`: `query`·`table_spec`·`source_text` / `ssis-api`: `term_search`·`word_search`·`code_search` / `gitlab`: `file_read`·`tree_list`·`search`·`commit_read`·`branch_list`.
3. 선택을 기록한다: `RK tools put --server gitlab --from tools_gitlab.json` (`{"tools": [목록 전체], "chosen": {"file_read": "<도구>"}, "listed_at": "<시각>"}`). MCP에서는 `mcp_tools_put`.
   - 이름이 쓰기 도구로 읽히면 도구가 거절한다. 다른 도구를 고른다.
   - 이름만으로 읽기인지 모르는 GitLab 도구는 사람에게 도구 설명을 보여 주고, 사람이 확인하면 `{"tool": "<도구>", "confirmed_by": "<이름>"}`로 쓴다.
4. 기록된 `chosen`의 도구만 쓴다. `never_call`에 든 도구는 어떤 이유로도 부르지 않는다. 기록은 `RK tools show`.

**oracle19c-mcp는 조회만 한다.** 이 서버는 INSERT·UPDATE·DELETE를 실행할 수 있지만 절대 실행하지 않는다.
- 실행 전마다 `RK db check-sql --sql "<문장>"`(MCP `sql_check`)를 부른다. `ok: true`가 아니면 실행하지 않는다.
- SELECT(또는 WITH … SELECT) 한 문장만 된다. 세미콜론으로 문장을 잇지 않는다. FOR UPDATE, SELECT INTO, BEGIN … END, 프로시저 호출을 쓰지 않는다.
- 저장할 때도 도구가 같은 검사를 다시 한다: 값(`db put`)은 행마다 `sql`이, 스크립트(`code db-source`)는 `--query`가 있어야 하고, 읽기 전용 SELECT가 아니면 아무것도 저장하지 않는다.

**gitlab은 읽기만 한다.** 파일 만들기·고치기, 브랜치·커밋·병합 요청·이슈·파이프라인 만들기와 실행, 승인, 댓글을 하지 않는다. 사람이 시켜도 이 스킬 안에서는 하지 않고, 사람이 직접 하라고 답한다.

## 1. 용어 사전 (두 단계 공통, 가장 먼저)

규칙의 `subject`·`item`·조건 `item`·`effect.item`·집계 `over`에는 **용어 ID만** 쓴다(`STD:...` 표준, `PRJ-0001` 임시). 낱말을 그대로 쓰면 `rules_put`이 반려하고 추천 ID를 돌려준다.

1. 와이즈메타 MCP로 표준용어(1순위)와 표준단어(2순위)를 검색한다(`stndAsrt` "공통표준", `searchType` equal). 결과를 파일로 저장한다.
2. `RK terms import --file <파일>` (표준단어는 `--kind word`). 이름 필드를 못 찾으면 오류에 있는 필드 목록을 보고 `--map name=<필드> --map physical=<필드>`로 다시 한다.
3. 말이나 식별자를 만나면 `RK terms resolve <말> <변수명> <컬럼명>`.
   - `match`가 name/physical/composed/id면 그 `id`를 쓴다.
   - `none`이면 `candidates`를 본다. 같은 개념이면 `RK terms alias --id <ID> --alias <말>`, 정말 새 개념이면 `RK terms add --name <이름> [--synonym ..] [--physical ..]`로 임시 용어를 만든다.
4. 와이즈메타에 나중에 같은 이름의 표준 용어가 생기면 import가 임시 용어를 자동으로 흡수하고 규칙의 ID를 바꾼다. 이름이 다르면 `RK terms promote --provisional PRJ-0001 --standard STD:...`.
5. `RK terms check`: 모두 등록 ID인지, 한쪽 단계에서만 쓰인 용어(`used_on_one_side_only`)는 무엇인지. 한쪽에만 있는 용어는 같은 개념을 다른 ID로 쓴 것인지 먼저 의심한다.
6. **공통코드**: 코드가 코드 컬럼을 리터럴과 비교하면(`"01".equals(gbn)`, `WHERE BSC_SPRT_GBN_CD IN ('01','02')`) 그 코드의 뜻을 `ssis-api`에서 조회한다(코드 그룹 하나씩). 결과를 파일로 저장해 `RK terms import --kind code --file <파일>`. 그룹·코드값·뜻 필드를 못 찾으면 `--map group=<필드> --map code=<필드> --map name=<필드>`. `RK terms codes [--group <그룹>]`로 확인한다.
   - 규칙에는 지침의 말(`"생계급여"`)과 코드의 값(`"01"`)을 **있는 그대로** 쓴다. 바꾸지 않는다. 대조할 때 도구가 코드값을 뜻으로 읽어 비교한다.
   - 그룹은 그 용어의 물리명(`BSC_SPRT_GBN_CD` 또는 `_CD`를 뗀 이름)으로 찾는다. 그룹 이름이 다르면 코드 규칙 조건에 `"code_group": "<그룹>"`을 쓴다.
   - 뜻을 가져오지 않은 코드는 도구가 추측하지 않는다: '판단 불가(공통코드 뜻 미확보: 그룹·코드값)'. 그 그룹을 조회해 import하고 다시 대조한다.

## 2. 1단계: 지침 규칙

입력은 PDF에서 뽑은 쪽 텍스트다. 가장 좋은 입력은 local-ocr의 결과(`schema: local-ocr/pages-2`, 이전 형식 `pages-1`도 읽음)다: 쪽마다 글자층 글자 수와 OCR 글자 수가 따로 재어져 있어, 도구가 조각의 글자 합과 대조한다. pages-2면 표에서 온 조각에 `table` 번호와 칸 격자(`table_grid`: 행·열·합친 칸·머리행)가 붙으니, 표 조각은 줄 글자가 아니라 격자로 읽는다. 믿지 못할 OCR 숫자가 있는 쪽은 `unsure_number_pages`로 남고 사람이 쪽을 확인해야 닫힌다. 그 밖의 형식(`{"pages":[{"page":77,"text":"..."}]}`, `p0077.txt` 폴더)은 글자 수를 잴 수 없어 그 쪽이 '측정 없음'으로 남는다.

1. `RK guideline ingest --pages <파일|폴더>` (이전 판 작업 폴더가 있으면 `--previous-work <폴더>`: 문장이 같은 조각의 배정과 규칙을 그대로 가져온다).
2. `RK guideline next --limit 20`으로 조각을 받는다. 조각마다 표지(`markers`: 수량·비교어·예외어·양태·참조)와 경계 단서(`boundary_hints`)가 붙어 있다.
3. 조각마다 하나를 정한다: `rule` | `definition` | `reference` | `non_rule`(사유 필수).
4. 규칙을 쓴다(아래 형식). 조건 하나는 원자 하나다. 표의 한 행이 기준값이면 그 행 조각도 `source.fragments`에 넣는다.
   - **값 표**: 가구원수·연도별 금액처럼 키별 값이 있는 조건은 규칙 하나에 표로 쓴다(행마다 규칙을 나누지 않는다).
     `"value_ref": {"kind": "table", "keys": ["STD:가구원수", "STD:기준연도"], "constants": {"STD:기준연도": 2026}, "unit": "원", "rows": [{"key": {"STD:가구원수": 1}, "value": 820556}, ...]}`
     - 연도가 해마다 바뀌는 기준은 `constants`에 연도를 둔다. 코드 쪽 기준 테이블에 연도 컬럼이 있으면 도구가 조회 키에 연도가 있는지 본다(근거가 이름 패턴뿐이면 사람 확인).
     - 지침이 산식으로 정한 행(예: "8인 이상 가구는 7인 가구 기준에 7인과 6인 가구 기준의 차이를 더하여 산정" 같은 문장; 실제 문구는 지침에서 읽는다)은 금액을 네가 계산하지 않는다. `"formula": {"key": "STD:가구원수", "from": 8, "to": <지침이나 코드 표의 마지막 가구원 수>, "expr": "v(7) + (k - 7) * (v(7) - v(6))", "round": "floor"}`로 쓰면 도구가 행을 계산한다. `v(n)`은 키가 n인 행의 값, `k`는 키, 쓸 수 있는 것은 수·`+ - * / ( )`뿐이다. `round`는 지침의 끝수 처리(원 미만 절사 `floor`, 반올림 `half_up`, 없음 `none`). 끝수 처리가 지침에 없으면 사람에게 묻는다.
5. **경계(system_boundary)를 반드시 정한다.**
   - `TARGET`: 사회보장정보시스템·사회서비스정보시스템이 하는 일. 연계 자료를 요청·수신·반영하는 일도 TARGET이다.
   - `EXTERNAL`: 연계하는 다른 기관 시스템 안에서 하는 일(그 기관의 산정·판정). `system`에 그 시스템 이름, `reason`, 근거 인용을 쓴다. `implementability`는 `EXTERNAL_SYSTEM`.
   - `MANUAL`: 사람이 시스템 밖에서 하는 일(상담·방문·재량 판단).
   - `UNKNOWN`: 문장으로 알 수 없음. 사람이 고를 후보를 `"candidates": ["TARGET", "EXTERNAL"]`처럼 하나 이상 쓴다. 대조하지 않고 '판단 불가(경계 미확정)'가 된다.
   - `EXTERNAL`의 `system`은 `config/boundary.json`의 `external_systems`(이름·별칭)에 있어야 한다. 없으면 사람에게 그 시스템을 목록에 넣을지 묻는다. 목록을 네가 늘리지 않는다.
   - 한 문장에 두 몫이 섞이면 규칙을 나눈다: 요청·수신·반영은 TARGET 규칙, 상대 기관의 산정은 EXTERNAL 규칙.
   - `boundary_hints`는 단서일 뿐이다. 판단은 문장을 읽고 한다.
   - 연계 시스템은 종류가 많아 목록으로 정하지 않는다. 문장마다 **그 계산·판정을 누가 하는가**로 정한다:

     | 문장 | 경계 |
     |---|---|
     | "~(기관)에서 산정·결정·판정한 ~", "~로부터 통보받은 금액" 의 **산정 자체** | EXTERNAL(그 기관) |
     | 그 값을 요청·조회·수신·저장·반영하는 일, 받은 값으로 하는 비교·선정 | TARGET |
     | "공적자료로 확인", "연계 자료를 활용하여 ~" | TARGET(연계 자료 반영) |
     | 담당 공무원이 조사·상담·판단하고 결과를 입력 | 판단은 MANUAL, 입력값으로 시스템이 하는 판정은 TARGET |
     | 주체가 문장에 없음 | UNKNOWN(후보를 쓴다) |

   - 2단계에서 확인한다: EXTERNAL로 둔 산정을 소스가 직접 계산하고 있거나, TARGET로 둔 값이 연계 수신 테이블(수신 배치·인터페이스가 쓰는 테이블)에서만 온다면 사람에게 알린다. 경계를 네가 바꾸지 않는다.
6. `RK rules put --from <규칙파일>` → 문제를 고친다.
7. `RK guideline assign --from <배정파일>`. 표지는 규칙의 필드에 연결한다: `"markers": {"m2": "G-0001:atoms[0].value", "m1": "G-0001:atoms[0].context.when[0].value"}`.
   - 수량 표지: 연결한 필드의 값·단위가 표지와 같아야 한다.
   - 비교어 표지(이상·이하·초과·미만·이내·미달): 연결한 조건의 `op`가 그 말과 같아야 한다(이상 `>=`, 이하 `<=`, 초과 `>`, 미만 `<`, 이내 `<=`, 미달 `<`).
   - 참조 표지: `ref:<조각ID>`, `ref:page:<쪽>`(두 번째 문서면 `ref:page:<문서>/<쪽>`), 장부 밖 법령·고시는 `ref:external:<이름>`.
   - 규칙에 넣지 않는 표지는 `"explained: 예시 금액"`처럼 사유를 쓴다. `non_rule` 조각에 수량·비교어·예외어가 있으면 하나하나 `explained:`로 닫는다.
8. `RK guideline coverage`가 `complete: true`가 될 때까지 2~7을 되풀이한다. `page_states`도 비어야 한다:
   - `missing_source_pages`(쪽 번호 빠짐), `blank_pages`(글자가 하나도 없음), `unmeasured_pages`(글자 수를 잴 수 없음), `held_pages`(OCR 품질 미달), `char_accounting_mismatch_pages`(조각 글자 합 ≠ 잰 글자 수), `page_count_unknown_docs`(문서 전체 쪽 수를 모름: `--page-count`), `pages_beyond_count`(전체 쪽 수보다 큰 쪽).
   - 이 쪽들은 **사람이** PDF 원본을 보고 확인한다. 너는 확인하지 않고 확인 명령도 실행하지 않는다. 사람이 콘솔에서 직접 친다(화면의 숫자를 입력해야 기록된다; 파이프·모델 이름은 거절):
     `RK guideline confirm-page --page 77 --kind checked --reason "원본과 대조" --by <이름>` (`no_text`: 글자 없는 쪽, `unmeasured_ok`: 잴 수 없는 전사본). 품질 미달 쪽은 `checked`만 된다. 쪽 글자가 바뀌면 확인은 무효가 된다.

지침 규칙 예:
```json
{"rule_id": "G-0001", "stage": "guideline",
 "statement": "소득인정액이 가구원수별 생계급여 선정기준액 이하이면 소득 요건을 충족한다",
 "rule_type": "ELIGIBILITY", "modality": "OBLIGATION", "implementability": "SYSTEM",
 "expected_locus": ["BACKEND_LOGIC", "DB_CRITERIA_TABLE"],
 "system_boundary": {"value": "TARGET", "system": "사회보장정보시스템"},
 "atoms": [{"item": "STD:T001", "op": "<=", "value": 3044848, "unit": "원",
            "context": {"when": [{"item": "STD:T002", "op": "=", "value": 7}]}}],
 "effect": {"item": "STD:T004", "value": "충족"},
 "source": {"fragments": ["p0077.001", "p0077.002"],
            "quote": "소득인정액이 생계급여 선정기준액 이하인 가구는 생계급여 소득 요건을 충족한다."}}
```
선택 필드: `aspect`(OVR DEF ORG TGT ELG INC EXC BEN ADJ APP INV DEC APL PAY MNT SUS TRM RCV DOC SYS TRN OTH 중 하나), `exceptions`(이 규칙을 덮는 예외 규칙 ID 목록), `timing`(`basis`=기준일 용어 ID, `from`·`until`·`deadline`).

값 목록: `rule_type` DEFINITION·ELIGIBILITY·EXCLUSION·CALCULATION·PARAMETER·DEDUCTION·CLASSIFICATION·STATE_TRANSITION·DEADLINE·PROCEDURE·DATA_REQUIREMENT·VALIDATION·NOTIFICATION·EXCEPTION·TRANSITIONAL·AUTHORITY / `op` = != < <= > >= in not_in between exists not_exists transition assign / `unit` 원 천원 만원 비율 % 세 일 개월 년 명 회 건 가구 코드 날짜.

## 3. 2단계: 소스 규칙

0. 소스가 어디 있는지: 작업 공간에 내려받은 소스가 있으면 그 폴더를 쓴다. 없거나 사람이 특정 커밋을 지정하면 `gitlab` MCP의 **읽기 도구만**으로 파일을 읽어(저장소 `git.ssis.or.kr/sys/ssis`, `source.json`) `{"path", "content_base64" | "content"}` 행으로 저장한다. 같은 커밋의 트리 목록(재귀, 쪽을 모두 합침, 각 항목 path·name·type·mode·id)과, 커밋의 tree SHA를 **따로 두 번** 조회한 값도 저장한 뒤 `RK code source-put --from <파일> --repo sys/ssis --commit <읽은 커밋 SHA> --fetched-at <시각> --tree <트리 파일> --root-tree-sha <첫 값> --root-tree-sha-check <두 번째 값>`. 파일 바이트의 git blob SHA가 검증된 트리의 SHA와 다르면 받지 않는다(`refused`). 결과의 `root`가 그 커밋의 소스 폴더다. 커밋을 섞지 않는다.
   - 사내 framework jar: `RK code deps --root <소스 최상위> --group-projects <그룹 프로젝트 목록 파일>`(목록은 `gitlab` MCP 읽기 도구로 `source.json`의 `dependencies.gitlab_group` 그룹을 조회). `internal`의 `status: needed` 항목은 그 `project`·`ref`로 위와 같이 읽는다. `version_unverified`·`near_names`·`unresolved_properties`·`pom_errors`는 보고한다. 그룹 경로가 비어 있으면 사람에게 묻는다.
   - 사실 색인: `RK job start -- code index --root online=… --root batch=…`(바뀐 파일만 다시 읽음). `errors`(읽지 못한 파일과 원인)는 보고한다. framework jar 소스도 같은 색인에 넣는다: 최상위 이름을 그 artifactId로 준다(`--root <artifactId>=<source-put 결과 root>`).
   - 연결 그래프: 색인 뒤 `RK job start -- code link`. framework 최상위는 이름이 `code deps` 계획의 사내 artifactId와 같으면 저절로 정해진다(판이 여럿이면 `notes`에 나오니 `--framework <이름>=<artifactId>@<판>`으로 정한다). 결과의 `gaps`(종류별 건수)를 보고한다: `type_without_source`·`call_into_missing_source`(소스 없는 framework·사내 형식 → 위 deps로 확보), `statement_not_found`·`dynamic_statement_id`·`action_unmatched`·`handler_not_found`(마지막 쿼리까지 이어지지 않는 경로), `receiver_unknown`·`unresolved_type`·`ambiguous_overload`(도구가 풀지 못한 호출). `dao_learned`(도구가 배운 DAO 메서드)가 비었거나 이상하면 사람에게 확인해 프로필 `mybatis.dao_methods`에 적는다.
1. 전체 소스 원자 장부: `RK job start -- code scan --root online=C:\SSISFrameStudio\workspace\ssis-ubu-online --root batch=C:\SSISFrameStudio\workspace\ssis-ubu-batch` (바뀐 파일만 다시 읽는다). 소스 폴더가 하나면 `--root <소스 최상위>` 하나만 준다. 결과의 `errors`가 0이 아니면 그 파일을 보고한다.
   - 온라인과 배치는 따로 이어진다. 두 시스템에 같은 이름이 있으면 노드 이름 뒤에 `@online`·`@batch`가 붙는다(`java:CommonDao.select@batch`). 진입점을 줄 때 파일은 `online/…`·`batch/…`로 시작한다.
   - 화면은 컴파일된 `*.clx.js`가 화면 진입점(`screen:online/src/main/webapp/ui/…/X.clx.js`)이다. `util.submit.send(app, "서브미션", …)`의 서브미션 이름 → `submission.action`의 URL → 컨트롤러 `@RequestMapping`, 공통 JS 객체 메서드(`util.submit.send`), 이름으로 넘긴 콜백·리스너 함수까지 도구가 잇는다. 공통 객체가 정의된 파일(`cpr-lib/user-modules.js`나 공통 JS)이 소스 폴더에 없으면 그 호출은 `calls_to_library_types`로만 세어진다. 그 수가 크면 공통 JS 위치를 사람에게 묻는다.
   - `db_objects_without_source`: SQL이 부르는데 소스 파일이 없는 FUNCTION·PROCEDURE·PACKAGE. `oracle19c-mcp`로 `ALL_SOURCE`를 조회해(`check-sql` 통과한 SELECT, `ORDER BY LINE`) `RK code db-source --from <행 파일> --queried-at <시각> --query "<조회문>"`으로 저장하고 scan을 다시 돌린다. 그 함수 안의 조건도 원자가 된다.
   - `unresolved_includes`(`<include refid>`를 못 찾음), `dao_calls_unresolved`(commonDao 문자열 ID를 못 읽음), `dao_calls_statement_not_found`(그 ID의 SQL 문이 없음; 둘 다 도구가 배운 DAO 메서드 `dao_learned`에 든 호출만 센다. `dao_learned`가 비었거나 이상하면 사람에게 확인해 작업 폴더 프로필 `mybatis.dao_methods`에 적는다), `actions_to_mappings.unmatched`(화면 action에 맞는 컨트롤러가 없음): 마지막 매퍼 쿼리까지 이어지지 않는 경로다. 보고한다.
2. 범위: `RK code scope --all-terms` (사전에 물리명이 있는 모든 용어의 컬럼을 읽고 쓰는 코드에서 진입점을 역추적). 사람이 진입점 목록을 줬으면 `--entries-file <파일>`도 함께 준다.
   - `designated_not_found`: 지정했지만 소스에 없음 → 사람에게 알린다.
   - `traced_not_designated`: 데이터로는 닿는데 지정하지 않은 진입점 → 사람에게 알린다(지정 누락 후보).
   - `wide_columns`: 거의 모든 쿼리가 읽는 컬럼(사용 여부·등록일 등). 그 용어 때문에 범위가 시스템 대부분으로 커진다. 그 용어가 정말 판정에 필요한지 사람에게 묻는다.
   - 2단계 중 새 용어가 생기면 `code scope --all-terms`를 다시 돌려 범위를 넓힌다.
   - 사람이 전수 해석을 지시하면 `--all-code`.
3. `RK code next --programs 5`로 프로그램(메서드·SQL 문)별 원자를 받는다. 호출 경로와 읽는 SQL 컬럼이 함께 온다. 마지막 매퍼 쿼리까지 따라가 뜻을 정한다.
4. 업무 조건이면 코드 규칙을 쓴다(`source.atoms`에 원자 ID). 도구가 규칙을 인용한 원자와 맞춰 본다:
   - 규칙의 `op`는 원자의 비교와 같거나 좌우를 바꾼 것이어야 한다(`limit > income`은 `income < limit`). else·부정 분기의 조건이면 원자에 `"code_form": "negated"`를 쓰고 부정한 비교를 쓴다(`a < b`의 else는 `>=`).
   - 규칙의 리터럴 값은 원자의 리터럴이나 상수에 있어야 한다(천원·만원·%는 환산해서 본다).
   업무가 아니면 `RK code mark --from <파일>` (`{"atom": "...", "reason": "결과 행을 찾는 키"}`).
5. 기준값이 기준 테이블에 있으면 값을 지어내지 말고 `value_ref`로 쓴다:
   `"value_ref": {"kind": "db", "table": "INCOME_LIMIT", "column": "LIMIT_WON", "key": {"HOUSEHOLD_SIZE": {"item": "STD:T002"}}}`
   키 값을 지침 조건(`context.when`)에서 받는다는 뜻이다.
   기준값의 배수면 `"multiplier": 0.3`(기준중위소득의 30%), 다른 용어의 배수면 `{"kind": "item", "item": "STD:...", "multiplier": 0.3}`, 산식이면 `{"kind": "expr", "expr": "STD:A * 0.3 + 1000"}`(용어 ID·숫자·`+ - * / ( )`만). 산식은 글자가 다르면 같은 계산인지 사람이 본다.
   지침 규칙이 값 표(`kind: table`)면 코드 쪽은 기준 테이블을 읽는 원자 하나에 `value_ref(kind: db)`로 쓰고 `key`에 표의 키를 모두 잇는다(연도 컬럼 포함). 도구가 두 층으로 본다: 구조(항목·연산자·조회 키), 값(지침 표의 행마다 DB 행).
   코드가 가구원수별 값을 `if`·`case`로 박아 두었으면(하드코딩) 분기마다 코드 규칙을 쓰고 `context.when`에 그 키를 쓴다. 도구가 지침 표의 행과 짝짓는다.
6. 기준 테이블 스냅샷(검증된 받기): 테이블 명세(`ALL_TAB_COLUMNS`의 열 이름·형식·DATA_LENGTH·CHAR_LENGTH, 기본 키·유일 키)를 먼저 읽어 `{"table","columns","keys","where","page_size"}` 파일로 쓰고 `RK db snap-start --spec <파일>`. 결과의 `next.sql`을 **고치지 않고** `oracle19c-mcp`로 실행해, 결과 행을 파일로 쓰고 `RK db snap-put --id <id> --from <파일>`. 조회가 오류면 `--failed "<오류 글>"`. `status`가 `accepted`가 될 때까지 되풀이한다. `rejected`·`failed`·`error`면 그 사유를 보고하고, 그 값을 쓰는 판정은 판단 불가(스냅샷 실패)다. `flags`(시점 미고정·약한 검사)는 보고서에 그대로 남는다.
   예전 방식: `oracle19c-mcp`로 `check-sql`을 통과한 SELECT만 실행한다(0.1). 결과를 `{"table","column","key","value","queried_at","sql"}` 행으로 파일에 쓰고 `RK db put --from <파일>`. 지침의 적용 시점(기준일)에 맞는 행을 고른다. 값 표면 그 연도의 **모든 행**을 조회한다(지침에 없는 DB 행도 보고서에 나온다). 테이블 명세(컬럼·주석)가 필요하면 `oracle19c-mcp`의 명세 도구를 쓴다.
7. `RK code coverage`가 `complete: true`가 될 때까지 3~6.

## 4. 3단계: 대조·보고

1. `RK rules check` → 문제 0건. 문제가 남은 규칙이 있으면 `compare run`이 거절한다.
2. `RK terms check` → `ok: true`.
3. `RK compare run` → 판정 요약. `RK report` → `report/index.html`. 닫히지 않은 조각·표지·쪽·원자가 있으면 보고서 맨 위에 '미완료 상태의 대조'와 그 수가 나온다. 그 상태의 결과를 끝난 결과로 보고하지 않는다.
4. 판정 읽기:
   - 불일치: `differences`의 `sample`이 두 규칙이 다르게 답하는 입력이다(예: 3,044,848원에서 지침은 충족, 코드는 미충족). 한 지침 규칙에 코드 규칙이 여럿이면 모든 짝을 보고 가장 나쁜 판정을 낸다(`pairs`).
   - 미구현 후보: 시스템 의무 규칙인데 같은 용어의 코드 규칙이 없다. 용어 ID가 달라서일 수 있으니 `terms check`부터 본다.
   - 판단 불가(기준값 미확보): 스냅샷에 그 키의 행이 없다. 오라클을 다시 조회한다.
   - 판단 불가(공통코드 뜻 미확보): 코드값의 뜻을 아직 가져오지 않았다. `ssis-api`로 그 그룹을 조회해 import한다.
   - 판단 불가(값 목록과 값 하나): 지침은 목록(`in`), 코드는 값 하나(또는 반대)라 같은 조건인지 사람이 본다. 목록끼리는 순서·중복과 상관없이 집합으로 비교한다.
   - 표의 행에 '(산식)'이 붙은 것은 지침 산식으로 도구가 계산한 값이다.
   - 적용 제외(연계 시스템: …)·(수작업): 분모에서 빠지고 보고서에 따로 나온다.
   - 지침 근거 없음 후보(코드→지침): 코드에만 있는 조건.
5. 보고할 때 "후보"라고 쓴다. 확정은 사람이 한다. 가상 예제나 일부 범위의 결과를 전체 정확도로 표현하지 않는다.

## 4.1 판정 엔진 경로 (작업 폴더에 `engine/input.json`이 있을 때)

`engine/input.json`이 있으면 `RK compare run`과 `RK report`는 판정 엔진으로 간다. 현황은 `RK engine status`(MCP `engine_status`).

1. 코드 규칙: `RK engine code-rules --root <소스>`(MCP `engine_code_rules`). 항상 뒤에서 작업으로 돌고 작업 ID를 준다. `RK job status <id> --wait 100`을 되풀이한다.
   - `state`가 `interrupted`(중단됨, 이어서 가능)면 같은 명령을 다시 내린다. 끝난 진입점 묶음은 건너뛰고 이어 한다.
   - 같은 명령이 이미 돌고 있으면 새로 시작하지 않고 그 작업 ID를 돌려준다(`duplicate: true`).
   - 소스나 설정이 바뀌어 저장소와 맞지 않으면 거절한다. 그때만 `--reset`.
2. 지침 판단(1단계 조각이 규칙인지, 규칙의 내용, 표): `RK engine qwen plan`으로 요청을 만든다. 같은 내용의 요청은 같은 ID이고, 이미 받은 답은 다시 묻지 않는다.
   - 방식 2(이 세션이 판단): `RK engine qwen next --limit 5` → 각 요청의 `prompt`를 읽고 그 안의 답 형식(JSON 하나)대로 답을 작업 폴더 안 파일에 쓴다 → `RK engine qwen put --id <요청 ID> --from <파일>`. `ok: false`면 `problems`를 보고 답을 고쳐 다시 넣는다. 조각을 빼거나 지어내지 않는다.
   - 방식 1(도구가 Qwen을 자식으로 부름): 설정 `config.qwen.command`가 있을 때 `RK engine qwen run`(MCP `engine_qwen_run`, 뒤에서 작업). 결과에 `fallback: "mcp"`가 있으면 방식 2로 남은 요청을 처리한다. 방식 1이 돌고 있는 동안 같은 요청을 방식 2로 넣지 않는다.
   - `RK engine qwen status`에서 `pending`이 0이 될 때까지 되풀이한다. 규칙으로 분류된 조각이 생기면 다음 차례 요청이 자동으로 더해진다.
3. 판정과 보고서: `RK engine report`(MCP `engine_report`). 보고서는 `engine/report/index.html` 한 개다.
4. 판정 확인은 **사람만** 한다. `RK engine review next`로 확인할 판정을 볼 수는 있지만, `review put`은 사람이 콘솔에서 직접 입력해야 기록된다(파이프·파일 입력은 거절). 이 스킬은 `review put`을 실행하지 않는다. 같은 판정이면 다음 실행에도 확인이 이어지고, 판정 근거가 바뀌면 그 확인은 '다시 확인 필요'로 표시된다.
5. 실제 파일럿(`RK engine pilot …`, `docs/pilot-procedure.md`)의 답안지(`engine/pilot/*.tsv`)는 **담당자가** 채운다. 이 스킬은 답안지의 정답·분·메모 칸을 쓰지 않고, 재현율 답안지를 채우는 사람에게 보고서나 판정을 보여 주지 않는다. 표본 뽑기·집계 명령은 사용자가 시킬 때만 실행한다.

## 5. 하지 않는 일

- 사내 원문·소스·DB 값을 외부로 보내지 않는다.
- DB에 쓰지 않는다(SELECT만).
- 원문·소스 파일을 고치지 않는다. 작업 폴더에만 쓴다.
- 검사를 통과시키려고 인용·사유·값을 지어내지 않는다.
