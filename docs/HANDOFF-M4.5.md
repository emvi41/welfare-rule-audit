# 설계 스레드 인계(M4.5 진행 중 중단, 2026-12-11)

- 작성: 설계 스레드(cmsg_01HAh64k7NFR6x3QKvMdP1iJYUmDWaQicFSWqr12rVf6Rh)
- 중단 사유: 주간 사용량 97%. 사용자 지시 "일단 재개되면 현재까지 된 부분의 자료를 받고 니가 이어나가"(2026-12-11 19:59Z), "설계스레드에 지금까지 한 내용 다 버리면 안돼 니가 인지해야해"(20:00Z)
- 이어받는 쪽: 코디네이터(메인 대화)
- 같은 문서 위치: 공유 폴더 `/mnt/project-files/.task-notes/cmsg_01HAh64k7NFR6x3QKvMdP1iJYUmDWaQicFSWqr12rVf6Rh/HANDOFF-M4.5.md`, 저장소 `emvi41/welfare-rule-audit` 브랜치 `wip/m4.5-handoff`의 `docs/HANDOFF-M4.5.md`

## 1. 현재 위치

- 저장소: `emvi41/welfare-rule-audit`(공개, 사용자가 공개로 바꿈 14:42Z). main은 `f3c91e0`(M4 완료)까지 push, CI 통과
- 끝난 단계(`tests/corpus/progress.json`): M0, M1, M3.5, M2, M3, M4
- 진행 중: M4.5(전체 규모 경로 수·시간 측정, 완료 기준 "상한 초과 비율 보고", 설계도 §18)
- 진행 중 작업은 브랜치 `wip/m4.5-handoff`에만 있다. main에 넣지 않았다. CI 통과 여부는 보지 않았다(로컬에서는 통과, §4)

## 2. 완료 단계와 커밋(main)

| 단계 | 커밋 | 기록 위치 |
|---|---|---|
| 설계 4.1~4.8판, 검토 1~8차·확인 검토 | 783be25 → … → a3522b6 | `docs/design.md` §20.1~§20.17, `docs/review-*.md` |
| M0 코퍼스 133종·CI | cce9ba7, b21815b, 1c4a75e | §18, §13.2 |
| M1 IR·상자 대수·SQL 3값·주체·상태 치환·판정·차등 시험·계약 | 1feefbf → 3073958, 0f5efe6 | §20.18·§20.19 |
| M3.5 수직 조각(사례 1·32) | 33101de | §20.20 |
| local-ocr pages-2 입력 연결 | ac96965 | §8 |
| M2 사실 색인·DB 스냅샷 | 392d1eb, 39f82a9 | §20.21·§20.22 |
| M3 연결 link-1 | 6ca19e0 | §20.23 |
| M4 전 정리(DAO 이름 하드코딩 → 학습·프로필) | 7b94fed | §17 표 |
| M4 코드 규칙 code-1 1~4단계 | 66a670b, 272ab1f, b2d14f8, f3c91e0 | §9.6 "구현 반영(M4)", §20.24 |

- 시험: main f3c91e0은 CI(ubuntu 3.11~3.14, windows 3.14) 통과. wip 변경 포함 로컬 625건 통과, 엄격한 예상 실패 27건(Python 3.14·3.11)
- 예상 실패로 남은 사례: 정렬 M5 [8, 21, 48, 64, 65, 74, 75, 93, 98], 지침 M6 [1, 2, 12, 14, 15, 19, 22, 23, 25, 35, 36, 39, 42, 49, 73], 보고서 M7 [40, 117, 119]

## 3. 진행 중 작업의 정확한 상태(wip/m4.5-handoff)

### 3.1 된 것

- `tests/scale/measure_paths.py`(새 파일): 합성(함정 포함) → 사실 색인 → 연결 → 코드 규칙 경로 합성까지 돌리고 진입점별 경로 수 분포, 상한 초과 비율, 규칙·원자·장부 종류, 시간, 최대 메모리를 낸다. `--reuse`는 색인·그래프를 다시 쓰고 경로 합성만 잰다
- DAO 조회 결과의 행 존재 검사 → ∃(설계도 §9.6 "행이 있는지만 쓰면 ∃다", 설계에는 있었고 구현이 빠져 있던 것)
  - 시범 측정에서 찾음: 합성 규칙 360건 전부에 `row == null` 원자가 붙어 모두 판단 불가가 됨
  - `rulekit/engine/codeside.py`: `_CodeGuards`(호출 지점 지배 조건에 검사 추가), `_row_check`, `_size_of`, `_unwrap`, `_dao_result`, `_dao_returns`, `_row_exists`, 모듈 함수 `_nonzero`, `_exists_body`, `Trail.meta`(지배 조건의 ∃ 읽기 키·방식을 효과 기록 `read_meta`로 넘김)
  - 다루는 모양: `x == null`/`!= null`(한 행 결과), `list.isEmpty()`, `list.size() op N`, COUNT 조회 결과 `cnt op N`. 0·1 경계(`> 0`, `>= 1`, `!= 0`, `== 0`, `< 1`, `<= 0`)만 ∃/¬∃, 그 밖 문턱은 원자
  - 한 행·목록 구분: DAO 메서드의 선언 반환 형식(소스가 있으면), 없으면 프로필 `mybatis.dao_methods[].returns`(`one`·`list`), 둘 다 없으면 원자 + 장부 `row_check_unmodeled`(사유 "DAO 반환 형식 미상")
  - 목록 형식 이름은 플랫폼 프로필 `rulekit/platforms/mybatis.json`의 `result_list_types`(새 키, 하드코딩 아님). 배열도 목록
  - 동적 SQL `<if>` 갈래마다 (갈래 조건 ∧ ∃)의 합
  - ∃ 본문은 기존 `_exists`(가구원 주체 규칙·본인 행·∃ 읽기)를 그대로 쓴다. 풀지 못한 ∃(키만 건 행·기준 테이블)는 출처 `table:<테이블>.<열>` + 행 결속 원자라 같은 테이블·같은 WHERE면 문장이 달라도 같은 원자
  - GROUP BY·HAVING·UNION·CONNECT BY·FETCH·OFFSET가 있으면 ∃로 바꾸지 않음(원자)
- `tests/test_row_check.py`(새 파일, 11건): 위 모양마다 판정(c1과 같은 좁음·반례 65세) 또는 원자 남음을 단언. 기능을 끄면 16개 단언이 실패하는 것을 확인함(시험이 결함을 잡음)
- 로컬 결과: 전체 625건 통과, 예상 실패 27건(Python 3.14, 3.11), pyflakes 깨끗

### 3.2 안 된 것

- 전체 규모(시스템 2 × 14,286단위, 약 20만 파일) 경로 측정: 인계를 위해 20:02Z에 중단. 사실 색인(3.69GB)과 그래프(1.02GB)는 만들어졌고 경로 합성 결과는 없음. 산출물은 컨테이너에만 있어 사라짐(다시 실행)
- 설계도 §20.25 측정 기록, §9.6 구현 반영 줄 추가(∃ 검사)
- `dist/rulekit-bundle.txt`: wip 브랜치에서 다시 만들어 넣음(profiles 0건 확인). main에 넣기 전 변경이 더 있으면 다시 만든다
- CI 확인(wip 브랜치)
- 측정 도구의 작은 규모 CI 시험(`tests/test_scale_paths.py`로 계획, 만들지 않음)

## 4. 측정 중간값(합성 20단위, 시스템 2, 진입점 79)

| 항목 | ∃ 구현 전 | ∃ 구현 뒤 |
|---|---|---|
| 경로(trails) | 474(진입점당 6, 최대 6) | 같음 |
| 상한 초과 | 0 | 0 |
| 코드 규칙 / 원자가 붙은 규칙 | 360 / 360 | 360 / 360 |
| 원자 글자(가장 많은 것) | `row == null` 360 | `YEAR_CD=#{yearCd}` 360(합성 매퍼의 `<if>` 갈래가 저장 열과 입력을 비교, 용어 비교가 아니므로 원자가 맞음) |
| 장부 | context_unknown 13, context_atom 64, unresolved_value 124(SYSDATE) | 같음 + exists_read 1,264, row_check 632 |
| 경로 합성 시간 | 0.8초, 진입점당 9.8ms | 2.5초, 진입점당 31.2ms |
| 최대 메모리 | 51MB | 54MB |

- 환경: 이 개발 컨테이너(Linux, CPU 4, Python 3.14). 사내 PC 값이 아님
- ∃ 구현 뒤 진입점당 시간이 약 3배다. 원인 추정[추론]: `_CodeGuards`를 호출 지점마다 새로 만들어 지역 변수 표를 다시 걷고, ∃마다 문장 펼치기·하위 질의 해석·값 흐름을 다시 함. 캐시가 없다
- 20단위 결과는 규모 근거가 아니다. 10만 × 2 규모 값은 아직 없음

## 5. 이어서 할 일(순서)

1. `wip/m4.5-handoff`를 받아 로컬 시험 625건을 다시 돌린다(§7 명령)
2. 진입점당 시간 3배 문제: `_CodeGuards`를 (메서드 노드)마다 캐시(지역 변수 표는 경로와 무관), `_row_exists` 결과를 (경로 접두의 값 흐름이 같을 때) 캐시할지 검토. 캐시 열쇠에 경로 접두(값 흐름이 달라짐)를 넣지 않으면 틀린다
3. 전체 규모 측정: `python -X utf8 -m tests.scale.measure_paths <폴더> 14286 4`(색인 약 4분, 연결 약 1.5분, 경로 합성은 진입점 약 5.7만 × 진입점당 시간). 결과 JSON을 §20.25에 표로
4. 설계도 갱신: §9.6 구현 반영에 ∃ 검사 한 줄, "아직 하지 않음"에서 "SELECT 결과가 조건이 되는 흐름"을 "null·비어 있음·건수 검사 외의 조건 흐름"으로 좁힘, §20.25 M4.5 측정 기록, `progress.json`에 "M4.5"
5. `python -X utf8 make_bundle.py` 후 `grep -c "rulekit/profiles" dist/rulekit-bundle.txt`가 0인지 확인, 파일 이름으로만 스테이징해 main에 커밋·push, CI(ubuntu 3.11~3.14, windows 3.14) 확인
6. M5(수요 기반 정렬·자동 확정·파생 개념, §7·§18) → M6 → M7 → M8 → M9 → M10. M11은 사내 PC

## 6. 측정 명령·환경 준비

- 클론: `git clone https://github.com/emvi41/welfare-rule-audit && cd welfare-rule-audit && git checkout wip/m4.5-handoff`
- 파이썬: 3.11~3.14(표준 라이브러리만). 이 컨테이너에서는 `python3`(3.13), `python3.14`, `/usr/bin/python3.11`
- 정적 검사 도구: `pip install pyflakes`(CI도 같음, 개발 환경 전용)
- 시험: `python -X utf8 -W error -m unittest discover -s tests`(약 100초)
- 정적 검사: `python -m pyflakes rk.py make_bundle.py $(find rulekit tests -name '*.py' -not -path '*/_vendor/*')`
- 반입본: `python -X utf8 make_bundle.py`(CI가 최신인지 대조)
- 코퍼스 사례 JSON 다시 쓰기: `python3 -m tests.corpus.code_m4_cases`(code층), 다른 층은 각 `tests/corpus/*_cases.py`
- 규모 측정: `python -X utf8 -m tests.scale.measure <폴더> 16667`(M2), `… measure_link <폴더> 14286`(M3), `… measure_paths <폴더> 14286 4 [--reuse]`(M4.5). 디스크 약 5GB(소스 0.8GB, 사실 색인 3.7GB, 그래프 0.8GB)
- 시범: `python -X utf8 -m tests.scale.measure_paths <폴더> 20 1`

## 7. 알려진 함정

- 작업 폴더의 추적하지 않는 `rulekit/profiles/`(옛 스캐너 프로필 후보 9개 JSON)는 git에 넣지 않고 반입본에도 들어가면 안 된다. 커밋 전 `grep -c "rulekit/profiles" dist/rulekit-bundle.txt` = 0. `git add -A` 금지, 파일 이름으로 스테이징. 사본은 공유 폴더 백업(§12)에 있음
- CI의 Python 3.11은 f-string 식 안의 백슬래시를 허용하지 않는다
- 사실 색인의 상대 경로는 색인 뿌리들의 공통 상위 기준이다(`online/src/...`). 파일을 읽을 때 그 기준을 쓴다(`measure_paths.reader`)
- 경로 합성 코드는 `rulekit/engine/codeside.py` 하나에 약 1,950줄이다. 값 흐름(`value`), 하위 질의(`_subquery`·`_exists`·`_exists_own`·`_scalar`), 쓰기 효과(`effects`), 상태 경로(`_paths`·`_reads`)가 서로 기대므로 한 곳을 고치면 code층 사례 41건과 `test_row_check`를 함께 돌린다
- 코퍼스 사례 정답은 IR층 정답에서 진입점 이름만 바꾼 것이다. 소스가 더 드러내는 효과로 정답을 바꾼 곳(33·60·61·코드 단독 효과)은 각 사례 docstring과 §20.24에 이유가 있다. 정답을 고칠 때 이유를 남긴다
- 설계도 §0 착수 기준: 남은 위험은 판단 불가·경고로 보이게, 하드코딩 금지(이름·패턴은 프로필), 통과는 합성 근거이지 실제 정확도가 아님

## 8. 다음 단계가 읽을 설계도 절

- 전체 순서·완료 기준: §0, §18
- M4.5: §9.6(경로 합성·폭발 제어·술어 주체), §15 규모 목표, §19.1 측정 계획, §20.20~§20.24 이전 측정 기록
- M5(정렬): §7 용어 정렬, §10.1 효과 정렬·짝, §21 D9·D14·D23·D29·D31·D41
- M6(지침): §8, §11, §12, §21 D2·D10·D11·D19~D21
- M7(대조·보고서): §10, §13.3, §21 D1·D25~D27·D33
- 가정·사내 확인 질문: §22

## 9. 이 스레드에서 받은 사용자 지시·답변(원문, UTC)

저장소 밖에만 있던 것이다. 같은 시기 사용자 결정 중 메인 대화 기억(`/channel_private/welfare-audit.md`, MEMORY.md)에 있는 것은 거기를 본다.

- 07:45Z "내가 말을 명시적으로 했지만 하드코딩 식으로 만들지마. 범용성이 반드시 있어야하고 추후 확정성까지 고려해야해."
- 07:50Z pom.xml의 jar(artifactId) ↔ 같은 이름 GitLab 프로젝트(framework 소스 찾기, 설계도 §9.3·D6)
- 07:53Z "작업 진행해, 교차 검증 잊지마라"
- 08:14Z 가장 이상적이고 결함 없는 설계를 만들 것(기억 문서에는 17:14 KST로 기록)
- 08:36Z Qwen Code를 그대로 쓸 것, 중복 제거는 논리적으로 같다고 증명되는 것까지(D15·D17)
- 08:49Z "계속해 결함에 대해 해결된 설계를 계속해 만들어"
- 08:52Z "점점 더 보완되고 완벽해지는 방향으로 개선해야해. 무조건 결함 지적받았다고 제대로된 방향 자체를 잃으면 안돼."
- 09:23Z "계속 진행하도록"
- 10:24Z "그렇게 진행해": 설계 4.8 구현, 남은 위험은 판단 불가·경고, 코퍼스 자동 시험화 + 차등 시험, 실제 지침 1·사업 1 시범(M11), 단계마다 push·CI, 순서 M0 → M1 → M3.5 → M2 → M3 → M4 → M4.5 → M5 → … → M10
- 14:36Z(전달) "사내 정보 하나도 없어 괜찮아 공개로 바꾸고 작업 계속해"
- 14:40Z(전달) 공개 취소, Private 확인, local-ocr-mcp는 건드리지 말 것
- 14:42Z(전달) "공개로 바꿈 계속해"
- 14:49Z(전달) "1·2번 진행해"
- 16:01Z(코디네이터의 말, 사용자 말 아님) 옛 스캐너 DAO 이름 하드코딩을 M4 전에 프로필로 정리(7b94fed로 완료), `@Qualifier`·제네릭 미해결은 판단 불가·넓은 연결로 보고서에 드러나게, 다음 보고는 M4 완료 시 한 번(보냄)
- 19:59Z "일단 재개되면 현재까지 된 부분의 자료를 받고 니가 이어나가"
- 20:00Z "설계스레드에 지금까지 한 내용 다 버리면 안돼 니가 인지해야해"

## 10. 대화로 정한 결정·버린 대안

- 설계 수준 결정 66건과 버린 대안·뒤집히는 조건: 설계도 §21 D1~D66
- 검토 반영·기각 판정: 설계도 §20.1~§20.17, `docs/review-*.md`(11개)
- 구현 중 결정(저장소에 있음): 코퍼스 정답을 소스 층에서 바꾼 이유(§20.24), M3.5·M2·M3 측정 한계(§20.20~§20.23)
- 이 문서에서 처음 적는 구현 중 결정
  - DAO 조회 결과 검사를 ∃로: 설계 §9.6 문장 그대로 구현. 버린 대안 1: 지역 변수 형식(`Object`·`List`)으로 한 행·목록 가리기(선언 형식이 `Object`면 가릴 수 없음). 버린 대안 2: 메서드 이름(`selectOne`)으로 가리기(하드코딩, 사용자 원칙 위반). 채택: DAO 메서드 선언 반환 형식 + 프로필 `returns`
  - 목록 결과의 `== null`은 ∃가 아니다(MyBatis 목록은 null이 아님). 래퍼가 null을 돌려줄 수도 있어 FALSE로 두지 않고 원자로 남김
  - COUNT는 0·1 경계만 ∃로. 다른 문턱은 인원 술어(§9.6 가구원 COUNT)와 겹쳐 아직 원자
  - 사실 색인에 메서드 반환 형식을 더하는 안(파서 버전 atoms-14)은 버렸다. 그래프에서 DAO 메서드 소스를 바로 읽으면 되고, 색인 다시 만들기가 필요 없어서

## 11. 검토에서 나왔지만 아직 반영하지 않은 것·알려진 한계

- 코드 층 한계(§9.6 "아직 하지 않음"에 있음): SELECT 결과가 조건이 되는 흐름 중 null·비어 있음·건수 검사 밖의 것, 조인 하위 질의, 자바 반복 집계의 양화, `@Qualifier`로 구현 좁히기(지금은 후보 모두로 넓게 연결), 제네릭 형식 변수(`unresolved_type`), 경로 조건에서 빠지는 전제의 경로 표시
- 같은 행을 차례로 덮어쓰는 경우를 충돌로 봄(사례 79)
- 코드 용어 중 코드 값이 없는 용어의 값 모르는 쓰기는 버림(코드 값이 있으면 값마다 원자)
- 키가 빠진 행의 ∃ 읽기 중 상태 용어가 아닌 코드 용어는 본인 술어로 근사(장부 `exists_read`)
- 측정 미정(§19.1·§22): A2·A11·A18·A25·A30~A35 등은 P0(사내 PC)·M11에서 잼
- 메모리: 연결 단계 주 프로세스 2,038MB(§20.23). 줄이는 방법(위치표를 sqlite 질의로)은 기록만 하고 하지 않음
- 색인 크기 소스의 약 4.5배(§20.21). 줄이는 방법(`data` JSON을 열로)은 하지 않음

## 12. 컨테이너 밖으로 옮긴 것과 남긴 것

### 12.1 옮긴 곳

- 코드·시험·이 문서: `emvi41/welfare-rule-audit` 브랜치 `wip/m4.5-handoff`
- 작업 메모·스크립트·로그 묶음: 공유 폴더 `.task-notes/cmsg_01HAh64k7NFR6x3QKvMdP1iJYUmDWaQicFSWqr12rVf6Rh/container-backup/container-backup.tar.gz`(153MB, 파일 12,715개, 목록 `manifest.txt`)
  - `/home/claude/scratch`(디버그·확인 스크립트, 시험·CI 로그, 설계 편집본, 측정 결과 JSON), `/home/claude/edits*`(설계도 판별 편집 조각과 조립 스크립트), `/home/claude/m0`(코퍼스 초기 생성 스크립트), 작업 폴더 `rulekit/profiles/`(추적 안 하는 옛 프로필 9개), `/home/user/scratch`(eGovFrame 규모 시험 작업, OCR 개발·측정 작업, 벤치 스크립트, 표본 PDF)
  - 5MB 이상 파일·sqlite·휠·모델·실행 파일은 뺐다(아래)
- 같은 폴더의 기존 파일: `working-notes.md`(07:38Z까지 작업 메모), `local-ocr-mcp.bundle`(05:26Z 시점 git 묶음)

### 12.2 일부러 옮기지 않은 것(다시 만들 수 있음)

| 위치 | 내용 | 다시 얻는 법 |
|---|---|---|
| `/home/claude/scratch/m45`(4.5GB), `m45s` 일부 | 합성 소스·사실 색인·그래프 | `measure_paths` 다시 실행(합성은 씨앗 고정) |
| `/home/claude/scratch/m3run`의 sqlite 2개 | M3 측정 산출물 | `measure_link` 다시 실행 |
| `/home/claude/scratch/ocrw`, `/home/user/scratch/ocrwork`·`ppw`의 5MB 이상 파일 | OCR 중간 이미지·결과 | local-ocr-mcp CI·도구로 다시 만듦 |
| `/home/user/scratch/egovwork`의 sqlite 1개(23MB) | eGovFrame 색인 | eGovFrame 공개 소스로 다시 색인 |
| `/home/user/scratch/rapid`(332MB) | rapidocr 가상 환경·모델 | 공개 패키지(개발 환경 전용) |
| `/home/user/scratch/winwheels`(120MB) | Windows용 휠 21개 | 공개 패키지(개발 환경 전용) |

- 저장소 클론들(`welfare-rule-audit` 외 `welfare_audit_ssis`, `welfare-guideline-code-audit`, `ai-office`, `local-ocr-mcp`)은 push 안 된 커밋이 없다(local-ocr-mcp 350c9fd는 원격에 있음 확인). `ai-office` 클론은 원격보다 22커밋 뒤일 뿐 로컬 변경 없음

### 12.3 확인 목록: 저장소·공유 폴더 밖에 남은 것

- [x] welfare-rule-audit 미커밋 변경 → wip 브랜치
- [x] 측정 도구·새 시험 → wip 브랜치
- [x] 측정 중간값 → 이 문서 §4, 결과 JSON은 백업 묶음
- [x] 스크립트·로그·편집 조각 → 백업 묶음
- [x] 추적 안 하는 `rulekit/profiles/` → 백업 묶음(git에는 넣지 않음)
- [x] 사용자 지시 원문 → §9
- [x] 다른 클론의 push 안 된 커밋 → 없음
- [ ] 진행 중이던 전체 규모 측정 결과 → 없음(중단, §3.2). 다시 실행해야 함
- 남은 것: §12.2 표의 다시 만들 수 있는 산출물뿐

## 13. 열린 질문

- 사내 PC 사양(A11)과 실제 소스 규모·DAO 래퍼 반환 형식(소스가 framework jar에만 있으면 프로필 `returns` 필요)
- P0 결과(사내 PC, 사용자 실행) 아직 없음 → M1.5a 미진행
- M4.5 완료 기준 "상한 초과 비율": 합성에서는 0일 가능성이 높다[추론]. 실제 소스의 상한 초과는 M11에서만 알 수 있음
