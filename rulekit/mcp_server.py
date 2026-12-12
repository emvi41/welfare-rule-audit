"""MCP server over stdio (newline-delimited JSON-RPC 2.0), standard library only.

Register in Qwen Code settings.json:
  "mcpServers": {"rulekit": {"command": "py", "args": ["-3.14", "C:\\\\...\\\\welfare-rule-audit\\\\rk.py", "--work", "C:\\\\...\\\\work", "mcp"],
                              "timeout": 600000}}
Every tool returns the same JSON the command line prints. Tools whose input can be large take a file path
written by Qwen, so the call stays small. Any tool runs in the background with "background": true; then
poll job_status.
"""
from __future__ import annotations

import json
import sys
import traceback

from . import api, store

PROTOCOL = "2025-06-18"

S = {"type": "string"}
SL = {"type": "array", "items": {"type": "string"}}
I = {"type": "integer"}
B = {"type": "boolean"}
OBJ_LIST = {"type": "array", "items": {"type": "object"}}


def _tool(name, desc, props, required=(), fn=None):
    return {"name": name, "description": desc,
            "inputSchema": {"type": "object", "properties": dict(props, background=B), "required": list(required)},
            "_fn": fn}


def _tree(args):
    if args.get("tree") is not None:
        return args["tree"]
    if args.get("tree_file"):
        from .cli import _load_rows
        return _load_rows(args["tree_file"])
    return None


def _text(args):
    if not args.get("file"):
        raise ValueError("answer 또는 file이 필요합니다")
    from pathlib import Path
    return Path(args["file"]).read_text(encoding="utf-8-sig")


def _rows(args, key):
    if args.get(key) is not None:
        return args[key]
    if args.get("file"):
        from .cli import _load_rows
        return _load_rows(args["file"])
    raise ValueError(f"{key} 또는 file이 필요합니다")


TOOLS = [
    _tool("terms_import", "ssis-api(와이즈메타) 검색 결과(JSON/JSONL 파일)를 공통 용어 사전에 넣는다. kind=term(표준용어), "
          "word(표준단어) 또는 code(공통코드: 그룹·코드값·뜻; 코드값을 뜻으로 바꿔 지침 말과 비교한다). "
          "필드를 못 찾으면 map으로 지정(예: [\"name=stndTrmNm\"]).",
          {"file": S, "kind": {"type": "string", "enum": ["term", "word", "code"]}, "map": SL}, ["file"],
          lambda w, a: api.terms_import(w, a["file"], a.get("kind", "term"), a.get("map"))),
    _tool("codes_list", "가져온 공통코드(그룹별 코드값→뜻, 가져온 때)를 본다.", {"group": S}, [],
          lambda w, a: api.codes_list(w, a.get("group"))),
    _tool("terms_resolve", "말·컬럼명·변수명을 용어 ID로 바꾼다. match가 none이면 candidates를 보고 고르거나 terms_add로 임시 용어를 만든다.",
          {"words": SL}, ["words"], lambda w, a: api.terms_resolve(w, a["words"])),
    _tool("terms_add", "표준에 없는 개념을 임시 용어(PRJ-0001)로 등록한다. 이미 해석되는 말이면 만들지 않고 그 ID를 돌려준다.",
          {"name": S, "synonyms": SL, "physical": SL, "note": S}, ["name"],
          lambda w, a: api.terms_add(w, a["name"], a.get("synonyms"), a.get("physical"), a.get("note"))),
    _tool("terms_alias", "용어 ID에 동의어·약어·물리명을 더한다. 다른 용어가 이미 쓰는 말이면 거부된다.",
          {"id": S, "alias": S, "kind": {"type": "string", "enum": ["synonym", "abbreviation", "physical"]}}, ["id", "alias"],
          lambda w, a: api.terms_alias(w, a["id"], a["alias"], a.get("kind", "synonym"))),
    _tool("terms_promote", "임시 용어를 표준 용어로 승격하고 두 단계 규칙의 ID를 바꾼다.",
          {"provisional": S, "standard": S}, ["provisional", "standard"],
          lambda w, a: api.terms_promote(w, a["provisional"], a["standard"])),
    _tool("terms_list", "용어 목록.", {"status": {"type": "string", "enum": ["standard", "provisional"]}, "limit": I}, [],
          lambda w, a: api.terms_list(w, a.get("status"), a.get("limit", 200))),
    _tool("terms_check", "두 단계 규칙의 모든 용어가 등록된 ID인지, 한쪽 단계에서만 쓰인 용어가 무엇인지 검사.",
          {"rewrite": B}, [], lambda w, a: api.terms_check(w, a.get("rewrite", False))),
    _tool("guideline_ingest", "1단계 시작: local-ocr의 pages.json(권장: 쪽마다 글자 수·OCR 품질 관문이 같이 옴), 다른 JSON 또는 "
          "txt/md 폴더로 조각 장부를 만든다. doc: 둘째 지침부터 이름을 준다(그 문서만 바뀜). 결과의 held_pages·missing_source_pages·"
          "unmeasured_pages·blank_pages는 사람이 쪽을 확인해야(confirm-page, 사람 명령) 닫힌다. 너는 확인을 대신 기록하지 않는다. "
          "page_count: pages.json이 아닌 입력(폴더·다른 JSON)의 문서 전체 쪽 수(PDF에서 확인한 값). "
          "page_range: 사용자가 정한 감사 범위만 다룰 때(예: 1-150). 범위는 보고서에 그대로 표시된다. "
          "pages-2 입력이면 표 칸 격자·제목·책갈피가 같이 들어오고, 믿지 못할 OCR 숫자가 있는 쪽은 unsure_number_pages로 "
          "사람 확인 전까지 닫히지 않는다(number_conf_min: 숫자 신뢰도 문턱, 사용자가 정할 때만).",
          {"pages": S, "previous_work": S, "doc": S, "page_count": {"type": "integer"}, "page_range": S,
           "number_conf_min": {"type": "number"}}, ["pages"],
          lambda w, a: api.guideline_ingest(w, a["pages"], a.get("previous_work"), a.get("doc", ""), a.get("page_count"),
                                            a.get("page_range"), a.get("number_conf_min"))),
    _tool("guideline_next", "아직 배정하지 않은 지침 조각과 그 표지(수량·비교어·예외·양태·참조).",
          {"limit": I, "page": I, "doc": S}, [],
          lambda w, a: api.guideline_next(w, a.get("limit", 20), a.get("page"), a.get("doc"))),
    _tool("guideline_assign", "조각 배정 저장. 각 항목 {fragment, class: rule|definition|reference|non_rule, rules:[규칙ID], "
          "markers:{m1:'G-0001:atoms[0].value' | 'G-0001:atoms[0].op'(비교어) | 'explained:이유' | 'ref:<조각ID>' | "
          "'ref:page:<쪽>' | 'ref:external:<법령·문서 이름>'(참조)}, reason(non_rule)}. non_rule 조각의 수량·비교어·예외어는 "
          "각각 explained:로 닫는다. 많으면 file(JSON/JSONL).",
          {"assignments": OBJ_LIST, "file": S}, [], lambda w, a: api.guideline_assign(w, _rows(a, "assignments"))),
    _tool("guideline_coverage", "지침 장부 닫힘 확인(모든 조각 배정·모든 표지 연결·글자 회계).", {}, [],
          lambda w, a: api.guideline_coverage(w)),
    _tool("code_scan", "전체 소스의 원자(비교·조건·SQL 조건) 장부와 호출 그래프를 만든다. 파일 지문 캐시로 바뀐 파일만 다시 읽는다. "
          "큰 트리는 background:true. 시스템이 여럿이면 roots에 이름=경로(예: online=D:\\ssis-ubu-online, "
          "batch=D:\\ssis-ubu-batch): 시스템마다 따로 잇고 DB는 함께 쓴다.",
          {"root": S, "roots": SL, "include": SL, "exclude": SL}, [],
          lambda w, a: api.code_scan(w, a.get("roots") or a.get("root"), a.get("include"), a.get("exclude"))),
    _tool("code_index", "사실 색인(facts-1): 모든 소스 파일의 구문 사실을 sqlite 한 파일에 둔다. 바이트·파서 판·프로필이 바뀐 "
          "파일만 다시 읽고 여러 작업자로 나눈다. 큰 트리는 background:true. roots는 code_scan과 같다. 읽지 못한 파일은 "
          "errors(원인 포함)로 낸다.",
          {"root": S, "roots": SL, "workers": I, "include": SL, "exclude": SL, "rehash": B}, [],
          lambda w, a: api.code_index(w, a.get("roots") or a.get("root"), a.get("workers"), a.get("include"),
                                      a.get("exclude"), a.get("rehash"))),
    _tool("code_link", "연결 그래프(link-1): 사실 색인에서 화면·이벤트·서브미션·주소·자바 메서드·문장·DB 객체·배치를 모두 잇고, "
          "못 이은 것은 종류별 장부(gaps)로 낸다. frameworks: framework jar 소스 최상위 {이름: 'artifactId@판'} 또는 이름 목록"
          "(판은 code_deps 계획에서). 생략하면 이름이 계획의 사내 artifactId와 같은 최상위. 큰 트리는 background:true.",
          {"frameworks": {"type": ["object", "array"]}}, [],
          lambda w, a: api.code_link(w, a.get("frameworks"))),
    _tool("code_deps", "pom.xml을 읽어 사내 의존(artifactId가 GitLab 그룹 프로젝트 이름과 같은 것)과 확보 계획을 낸다. "
          "group_projects: GitLab MCP 읽기 도구로 받은 그룹 프로젝트 목록(이름 또는 name·path). refs: {프로젝트: [태그·브랜치]}"
          "(있으면 버전→참조 존재를 확인). 그룹 경로·버전→참조 규칙은 source.json의 dependencies.",
          {"root": S, "roots": SL, "group_projects": {"type": "array"}, "refs": {"type": "object"}},
          ["group_projects"],
          lambda w, a: api.code_deps(w, a.get("roots") or a.get("root"), a["group_projects"], a.get("refs"))),
    _tool("code_db_source_put", "SQL이 부르는데 소스 파일이 없는 함수·프로시저(code_scan 결과 db_objects_without_source)의 원문을 "
          "오라클 MCP로 읽기 전용 조회(SELECT OWNER, NAME, TYPE, LINE, TEXT FROM ALL_SOURCE WHERE NAME IN (...) ORDER BY "
          "OWNER, NAME, TYPE, LINE)한 행을 저장한다. 조회 시각·조회문 필수. 다음 code_scan이 '@db/' 파일로 읽는다.",
          {"rows": OBJ_LIST, "file": S, "queried_at": S, "query": S}, ["queried_at"],
          lambda w, a: api.code_db_source_put(w, _rows(a, "rows"), a["queried_at"], a.get("query", ""))),
    _tool("code_source_put", "GitLab MCP의 읽기 도구(파일 내용 조회)로 가져온 소스 파일을 커밋 SHA별 캐시에 둔다. 각 항목 {path, "
          "content_base64(파일 API가 준 base64 그대로) | content}. tree: 같은 커밋의 트리 조회 결과(각 항목 path·name·type·mode·id, "
          "재귀 또는 쪽을 모두 합친 것), root_tree_sha·root_tree_sha_check: 커밋의 tree SHA를 따로 두 번 조회한 값. 파일 바이트의 "
          "git blob SHA가 검증된 트리의 SHA와 다르면 받지 않는다. 결과의 root로 code_scan한다. 로컬 클론이 있으면 이 도구 대신 "
          "클론을 스캔한다.",
          {"files": OBJ_LIST, "file": S, "repo": S, "commit_sha": S, "ref": S, "fetched_at": S, "tree": OBJ_LIST,
           "tree_file": S, "root_tree_sha": S, "root_tree_sha_check": S},
          ["repo", "commit_sha", "fetched_at", "root_tree_sha", "root_tree_sha_check"],
          lambda w, a: api.code_source_put(w, _rows(a, "files"), a["repo"], a["commit_sha"], a.get("ref", ""),
                                           a["fetched_at"], _tree(a), a["root_tree_sha"],
                                           a["root_tree_sha_check"])),
    _tool("code_scope", "규칙화 범위: 지정 진입점과, 용어·컬럼·테이블을 읽고 쓰는 코드에서 역추적한 진입점의 합집합 아래 원자. "
          "지정했으나 못 찾은 것, 역추적됐으나 지정하지 않은 진입점을 함께 낸다.",
          {"entries": SL, "entries_file": S, "terms": SL, "columns": SL, "tables": SL, "all_terms": B, "all_code": B,
                         "rule_terms": B}, [],
          lambda w, a: api.code_scope(w, a.get("entries"), a.get("entries_file"), a.get("terms"), a.get("columns"),
                                      a.get("tables"), a.get("all_terms", False), a.get("all_code", False),
                                      a.get("rule_terms", False))),
    _tool("code_next", "아직 규칙이 되지 않은 범위 안 원자(프로그램별, 읽는 SQL 컬럼 포함).", {"programs": I}, [],
          lambda w, a: api.code_next(w, a.get("programs", 5))),
    _tool("code_mark", "업무 규칙이 아닌 원자 표시. 각 항목 {atom, reason}(사유 필수).", {"atoms": OBJ_LIST, "file": S}, [],
          lambda w, a: api.code_mark(w, _rows(a, "atoms"))),
    _tool("code_coverage", "범위 안 업무 원자가 모두 규칙이나 비업무로 닫혔는지.", {}, [], lambda w, a: api.code_coverage(w)),
    _tool("rules_put", "규칙 저장(지침 G-·코드 C- 공통 형식)과 즉시 검사. 문제가 있으면 problems를 고쳐 다시 넣는다.",
          {"rules": OBJ_LIST, "file": S}, [], lambda w, a: api.rules_put(w, _rows(a, "rules"))),
    _tool("rules_check", "저장된 모든 규칙 검사(형식·원문 인용·원자·경계·용어).", {}, [], lambda w, a: api.rules_check(w)),
    _tool("boundary_hints", "문장에 대상 시스템·연계 시스템·수작업 단서가 있는지.", {"text": S}, ["text"],
          lambda w, a: api.boundary_hints(w, a["text"])),
    _tool("sql_check", "oracle19c-mcp로 조회하기 전에 부른다: 읽기 전용 SELECT(또는 WITH … SELECT) 한 문장인지. ok가 아니면 실행하지 않는다.",
          {"sql": S}, ["sql"], lambda w, a: api.sql_check(a["sql"])),
    _tool("mcp_tools_put", "사내 MCP 서버(oracle19c-mcp·ssis-api·gitlab)에서 실행 때 읽은 도구 목록과 역할별로 고른 도구를 기록한다. "
          "chosen={역할: 도구이름 또는 {tool, confirmed_by}}. 이름이 쓰기 도구로 읽히면 거절하고, 쓰지 않을 도구 목록(never_call)을 남긴다.",
          {"server": S, "tools": SL, "chosen": {"type": "object"}, "listed_at": S}, ["server", "tools", "chosen", "listed_at"],
          lambda w, a: api.mcp_tools_put(w, a["server"], a["tools"], a["chosen"], a.get("listed_at", ""))),
    _tool("mcp_tools_get", "기록된 사내 MCP 도구 선택과 서버별 역할.", {}, [], lambda w, a: api.mcp_tools_get(w)),
    _tool("db_snap_start", "기준 테이블 하나의 검증된 스냅샷 받기를 시작한다(설계도 §9.9). spec: {table, columns:[{name, type, "
          "data_length, char_length}](ALL_TAB_COLUMNS), keys(기본 키·유일 키 열), unique_key, where(대상 행 조건), page_size}. "
          "결과 next.sql을 oracle19c-mcp로 그대로 실행하고, 그 결과 행을 db_snap_put에 넘긴다. 조회문을 고치지 않는다.",
          {"spec": {"type": "object"}}, ["spec"], lambda w, a: api.db_snap_start(w, a["spec"])),
    _tool("db_snap_put", "db_snap_start·db_snap_put이 낸 next.sql의 결과 행을 넘긴다. 다음 조회문(next) 또는 끝(status: "
          "accepted·rejected·failed)을 돌려준다. 조회가 오류면 rows 대신 failed에 오류 글(SCN 조회 권한 없음은 시점 미고정으로 계속).",
          {"id": S, "rows": OBJ_LIST, "file": S, "failed": S}, ["id"],
          lambda w, a: api.db_snap_put(w, a["id"], _rows(a, "rows"), a.get("failed"))),
    _tool("db_snapshot_put", "오라클 MCP로 조회한 기준값 저장. 각 행 {table, column, key:{컬럼:값}, value, queried_at, sql}. "
          "sql이 없거나 읽기 전용 SELECT가 아니면 아무것도 저장하지 않는다.",
          {"rows": OBJ_LIST, "file": S}, [], lambda w, a: api.db_snapshot_put(w, _rows(a, "rows"))),
    _tool("compare_run", "3단계: 같은 용어 ID끼리 지침·코드 규칙을 대조해 판정한다. 장부가 닫히지 않았으면 대조하지 않고 남은 항목을 돌려준다"
          "(allow_incomplete:true면 미완료 표시를 달고 대조).", {"allow_incomplete": B}, [],
          lambda w, a: api.compare_run(w, a.get("allow_incomplete", False))),
    _tool("report_build", "판정 보고서 HTML.", {}, [], lambda w, a: api.report_build(w)),
    _tool("engine_code_rules", "판정 엔진 2단계: 코드 규칙을 진입점 묶음마다 저장소에 쌓는다(오래 걸림: background:true로 시작하고 "
          "job_status로 본다). 끊기면 같은 인자로 다시 시작하면 끝난 묶음은 건너뛴다. roots는 code_index 때와 같게.",
          {"roots": SL, "batch": I, "reset": B}, ["roots"],
          lambda w, a: api.engine_code_rules(w, a["roots"], a.get("batch"), a.get("reset", False))),
    _tool("engine_report", "판정 엔진 3단계: engine/input.json으로 판정하고 보고서 HTML 한 개를 만든다. 이전 사람 확인은 판정 지문으로 "
          "이어 붙는다(지문이 바뀐 판정은 '다시 확인'으로 표시).", {}, [], lambda w, a: api.engine_report(w)),
    _tool("engine_status", "판정 엔진 작업 폴더 상황(코드 규칙 수, Qwen 요청, 판정 요약, 사람 확인 수).", {}, [],
          lambda w, a: api.engine_status(w)),
    _tool("engine_review_next", "사람 확인을 기다리는 판정(불일치 먼저). 읽기만 한다. 확정은 사람이 명령줄에서 한다.", {"limit": I}, [],
          lambda w, a: api.engine_review_next(w, a.get("limit", 20))),
    _tool("engine_qwen_plan", "1단계 판단 요청 목록을 만든다(선별·1회차·2회차·값 표). 같은 내용이면 같은 ID라 받은 답은 그대로 쓰인다.",
          {}, [], lambda w, a: api.engine_qwen_plan(w)),
    _tool("engine_qwen_status", "1단계 판단 요청과 받은 답의 수.", {}, [], lambda w, a: api.engine_qwen_status(w)),
    _tool("engine_qwen_next", "답이 없는 판단 요청과 지시문(방식 2). 지시문대로 판단해 답 JSON만 engine_qwen_put으로 넘긴다.",
          {"limit": I}, [], lambda w, a: api.engine_qwen_next(w, a.get("limit", 1))),
    _tool("engine_qwen_put", "판단 답을 넘긴다(방식 2). answer는 답 JSON 객체, 또는 그 JSON을 쓴 파일 경로 file. 스키마 검사에 걸리면 "
          "저장하지 않고 problems를 돌려준다.", {"id": S, "answer": {"type": "object"}, "file": S}, ["id"],
          lambda w, a: api.engine_qwen_put(w, a["id"], a["answer"] if a.get("answer") is not None else _text(a))),
    _tool("engine_qwen_run", "방식 1: 설정 명령(config.qwen.command)을 요청마다 자식 프로세스로 부른다(background:true로). 명령이 없거나 "
          "시작되지 않으면 fallback: mcp(방식 2)를 돌려준다.", {"limit": I}, [],
          lambda w, a: api.engine_qwen_run(w, a.get("limit"))),
    _tool("status", "전체 진행 상황.", {}, [], lambda w, a: api.status(w)),
    _tool("job_status", "background로 시작한 작업의 상태. wait초(100 이하)까지 기다린다.", {"id": S, "wait": {"type": "number"}},
          ["id"], lambda w, a: api.job_status(w, a["id"], a.get("wait", 0))),
]
BY_NAME = {t["name"]: t for t in TOOLS}

# 설계도 §11.3의 서버 다섯(분야별). 한 프로세스가 `mcp --server 이름`으로 그 분야 도구만 낸다(이름 없으면 전부).
SERVERS = {
    "rk-guide": ("guideline_", "engine_qwen_"),
    "rk-code": ("code_", "engine_code_", "boundary_"),
    "rk-terms": ("terms_", "codes_"),
    "rk-db": ("db_", "sql_check"),
    "rk-audit": ("rules_", "compare_", "report_", "engine_report", "engine_review_", "engine_status"),
}
COMMON = ("status", "job_status", "mcp_tools_put", "mcp_tools_get")
# 오래 걸리는 도구: background를 주지 않아도 작업으로 시작한다(§11.2: 도구는 수 초 안에 끝난다)
JOB_ONLY = ("engine_code_rules", "engine_qwen_run")


def server_of(name: str) -> str | None:
    if name in COMMON:
        return None
    hit = [k for k, pre in SERVERS.items() if any(name.startswith(p) for p in pre)]
    if len(hit) != 1:
        raise KeyError(f"도구 {name}의 서버가 {len(hit)}개")
    return hit[0]


def tools_for(server: str | None) -> list:
    if server is None:
        return TOOLS
    if server not in SERVERS:
        raise ValueError(f"서버 이름은 {', '.join(SERVERS)} 중 하나")
    return [t for t in TOOLS if server_of(t["name"]) in (None, server)]

# command-line form of each tool for background runs
_CLI = {
    "code_scan": lambda a: sum((["--root", x] for x in (a.get("roots") or [a.get("root") or ""])), ["code", "scan"]) + sum((["--include", x] for x in a.get("include") or []), [])
    + sum((["--exclude", x] for x in a.get("exclude") or []), []),
    "code_index": lambda a: sum((["--root", x] for x in (a.get("roots") or [a.get("root") or ""])), ["code", "index"])
    + (["--workers", str(a["workers"])] if a.get("workers") else []) + sum((["--include", x] for x in a.get("include") or []), [])
    + sum((["--exclude", x] for x in a.get("exclude") or []), []) + (["--rehash"] if a.get("rehash") else []),
    "code_link": lambda a: ["code", "link"] + sum((["--framework", k if not v else f"{k}={v}"] for k, v in (
        a.get("frameworks").items() if isinstance(a.get("frameworks"), dict) else ((x, None) for x in a.get("frameworks") or []))), []),
    "compare_run": lambda a: ["compare", "run"] + (["--allow-incomplete"] if a.get("allow_incomplete") else []),
    "guideline_ingest": lambda a: ["guideline", "ingest", "--pages", a["pages"]]
    + (["--previous-work", a["previous_work"]] if a.get("previous_work") else [])
    + (["--doc", a["doc"]] if a.get("doc") else [])
    + (["--page-count", str(a["page_count"])] if a.get("page_count") else [])
    + (["--page-range", a["page_range"]] if a.get("page_range") else [])
    + (["--number-conf-min", str(a["number_conf_min"])] if a.get("number_conf_min") is not None else []),
    "code_scope": lambda a: ["code", "scope"] + sum((["--entry", x] for x in a.get("entries") or []), [])
    + (["--entries-file", a["entries_file"]] if a.get("entries_file") else [])
    + sum((["--term", x] for x in a.get("terms") or []), []) + sum((["--column", x] for x in a.get("columns") or []), [])
    + sum((["--table", x] for x in a.get("tables") or []), []) + (["--all-terms"] if a.get("all_terms") else [])
    + (["--all-code"] if a.get("all_code") else []) + (["--rule-terms"] if a.get("rule_terms") else []),
    "rules_check": lambda a: ["rules", "check"],
    "engine_code_rules": lambda a: ["engine", "code-rules"] + sum((["--root", x] for x in a.get("roots") or []), [])
    + (["--batch", str(a["batch"])] if a.get("batch") else []) + (["--reset"] if a.get("reset") else []),
    "engine_report": lambda a: ["engine", "report"],
    "engine_qwen_run": lambda a: ["engine", "qwen", "run"] + (["--limit", str(a["limit"])] if a.get("limit") else []),
    "report_build": lambda a: ["report"],
    "status": lambda a: ["status"],
    "guideline_coverage": lambda a: ["guideline", "coverage"],
    "code_coverage": lambda a: ["code", "coverage"],
}


def call(work, name, args, server=None) -> dict:
    t = BY_NAME.get(name)
    if t is None or (server is not None and t not in tools_for(server)):
        raise KeyError(f"없는 도구: {name}")
    args = dict(args or {})
    if args.pop("background", False) or name in JOB_ONLY:
        if name not in _CLI:
            raise ValueError(f"{name}은 background로 실행할 수 없습니다(바로 끝나는 도구)")
        return api.job_start(work, _CLI[name](args))
    return t["_fn"](work, args)


def handle(work, msg, server=None) -> dict | None:
    mid, method, params = msg.get("id"), msg.get("method"), msg.get("params") or {}
    if mid is None:  # notification
        return None
    try:
        if method == "initialize":
            res = {"protocolVersion": params.get("protocolVersion", PROTOCOL),
                   "capabilities": {"tools": {"listChanged": False}},
                   "serverInfo": {"name": server or "rulekit", "version": "1.0.0"},
                   "instructions": "지침·코드 규칙 장부 도구. 판단은 모델이, 다시 확인할 수 있는 사실 검사와 기록은 이 도구가 한다."}
        elif method == "ping":
            res = {}
        elif method == "tools/list":
            res = {"tools": [{k: v for k, v in t.items() if k != "_fn"} for t in tools_for(server)]}
        elif method == "tools/call":
            try:
                out = call(work, params.get("name"), params.get("arguments"), server)
                res = {"content": [{"type": "text", "text": store.dumps(out)}], "isError": False}
            except Exception as e:  # tool errors go back to the model as results
                res = {"content": [{"type": "text", "text": store.dumps({"ok": False, "error": f"{type(e).__name__}: {e}"})}],
                       "isError": True}
        else:
            return {"jsonrpc": "2.0", "id": mid, "error": {"code": -32601, "message": f"method not found: {method}"}}
        return {"jsonrpc": "2.0", "id": mid, "result": res}
    except Exception as e:  # noqa: BLE001
        return {"jsonrpc": "2.0", "id": mid, "error": {"code": -32603, "message": str(e), "data": traceback.format_exc()[-1500:]}}


def serve(work, stdin=None, stdout=None, server=None) -> None:
    tools_for(server)                   # 이름이 틀리면 시작하지 않는다
    stdin = stdin or sys.stdin
    stdout = stdout or sys.stdout
    if hasattr(stdin, "reconfigure"):
        stdin.reconfigure(encoding="utf-8")
    if hasattr(stdout, "reconfigure"):
        stdout.reconfigure(encoding="utf-8")
    for line in stdin:
        line = line.strip()
        if not line:
            continue
        try:
            msg = json.loads(line)
        except json.JSONDecodeError as e:
            stdout.write(json.dumps({"jsonrpc": "2.0", "id": None, "error": {"code": -32700, "message": str(e)}}) + "\n")
            stdout.flush()
            continue
        batch = msg if isinstance(msg, list) else [msg]
        for m in batch:
            out = handle(work, m, server)
            if out is not None:
                stdout.write(json.dumps(out, ensure_ascii=False) + "\n")
                stdout.flush()
