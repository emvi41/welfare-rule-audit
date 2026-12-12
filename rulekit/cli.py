"""Command line: `python -X utf8 -m rulekit --work <작업폴더> <명령> ...` (or `py -3.14 rk.py ...` on the closed PC).

Every command prints one JSON object to stdout and exits 0 when the command ran (a check that finds open
items still exits 0 and says complete:false), 2 when the input is wrong, 1 on an unexpected error.
Long commands (code scan of a big tree, compare) can run in the background: `job start -- code scan --root D:\\src`.
"""
from __future__ import annotations

import argparse
import json
import os
import sys
import traceback
from pathlib import Path

from . import api, jobs, store


def _frameworks(items):
    """--framework fw 또는 --framework fw=artifactId@판 → None(자동) | {이름: 좌표 또는 None}."""
    if not items:
        return None
    out = {}
    for it in items:
        lb, _, coord = it.partition("=")
        out[lb] = coord or None
    return out


def _load_rows(p: str):
    text = Path(p).read_text(encoding="utf-8-sig").strip()
    if not text:
        return []
    if text[0] == "[" or (text[0] == "{" and "\n{" not in text):
        data = json.loads(text)
        return data if isinstance(data, list) else [data]
    return store.read_jsonl(p)


def build_parser() -> argparse.ArgumentParser:
    ap = argparse.ArgumentParser(prog="rulekit", description="지침·코드 규칙 장부와 대조 도구")
    ap.add_argument("--work", required=True, help="작업 폴더(장부가 저장되는 곳)")
    ap.add_argument("--ascii", action="store_true",
                    help="출력의 한글을 \\uXXXX로(코드 페이지 949 콘솔에서 깨지지 않게). 환경 변수 RULEKIT_ASCII=1도 같음")
    sub = ap.add_subparsers(dest="group", required=True)

    t = sub.add_parser("terms", help="공통 용어 사전").add_subparsers(dest="cmd", required=True)
    x = t.add_parser("import", help="와이즈메타(ssis-api) 조회 결과(JSON/JSONL) 가져오기")
    x.add_argument("--file", required=True)
    x.add_argument("--kind", choices=["term", "word", "code"], default="term", help="code=공통코드(그룹·코드값·뜻)")
    x.add_argument("--map", action="append", help="필드 지정, 예: name=stndTrmNm (여러 번)")
    x = t.add_parser("codes", help="가져온 공통코드 보기")
    x.add_argument("--group", dest="code_group")
    x = t.add_parser("resolve", help="말·식별자를 용어 ID로")
    x.add_argument("words", nargs="+")
    x = t.add_parser("add", help="임시 용어(PRJ-) 등록")
    x.add_argument("--name", required=True)
    x.add_argument("--synonym", action="append")
    x.add_argument("--physical", action="append")
    x.add_argument("--note")
    x = t.add_parser("alias", help="동의어·약어·물리명 추가")
    x.add_argument("--id", required=True)
    x.add_argument("--alias", required=True)
    x.add_argument("--kind", choices=["synonym", "abbreviation", "physical"], default="synonym")
    x = t.add_parser("promote", help="임시 용어를 표준 용어로 승격(규칙의 ID도 바꿈)")
    x.add_argument("--provisional", required=True)
    x.add_argument("--standard", required=True)
    x = t.add_parser("list")
    x.add_argument("--status", choices=["standard", "provisional"])
    x.add_argument("--limit", type=int, default=200)
    x = t.add_parser("check", help="두 단계 규칙의 용어가 모두 등록 ID인지")
    x.add_argument("--rewrite", action="store_true", help="승격된 임시 ID를 표준 ID로 바꿔 저장")

    g = sub.add_parser("guideline", help="1단계: 지침 조각 장부").add_subparsers(dest="cmd", required=True)
    x = g.add_parser("ingest", help="쪽 텍스트(JSON 또는 txt/md 폴더)로 장부 만들기")
    x.add_argument("--pages", required=True)
    x.add_argument("--previous-work", help="이전 판 작업 폴더: 같은 문장의 배정·규칙 재사용")
    x.add_argument("--doc", default="", help="문서 이름(둘째 지침부터). 같은 이름의 문서만 바꾸고 다른 문서는 그대로 둠")
    x.add_argument("--page-count", type=int, help="문서 전체 쪽 수(local-ocr pages.json은 PDF에서 읽어 옴; 폴더·다른 JSON만 필요)")
    x.add_argument("--page-range", help="이번 감사가 다루는 쪽(예: 77 또는 1-150,160-170). 보고서에 범위로 표시됨")
    x.add_argument("--number-conf-min", type=float, help="pages-2 OCR 숫자 신뢰도 문턱(이보다 낮으면 그 쪽은 사람 확인)")
    x = g.add_parser("next", help="아직 배정되지 않은 조각")
    x.add_argument("--limit", type=int, default=20)
    x.add_argument("--page", type=int)
    x.add_argument("--doc")
    x = g.add_parser("confirm-page", help="사람이 쪽을 확인했음을 기록(지금 쪽 글자에 묶임)")
    x.add_argument("--page", type=int, required=True)
    x.add_argument("--kind", required=True, choices=["checked", "no_text", "unmeasured_ok"])
    x.add_argument("--reason", required=True)
    x.add_argument("--by", required=True, help="확인한 사람")
    x.add_argument("--doc", default="")
    x = g.add_parser("assign", help="조각 배정 저장")
    x.add_argument("--from", dest="src", required=True)
    g.add_parser("coverage", help="조각·표지 닫힘 확인")

    c = sub.add_parser("code", help="2단계: 코드 원자·범위").add_subparsers(dest="cmd", required=True)
    x = c.add_parser("scan", help="전체 소스 원자 장부(증분)")
    x.add_argument("--root", required=True, action="append",
                   help="소스 최상위. 시스템이 여럿이면 이름=경로로 되풀이 (예: --root online=D:\\ssis-ubu-online "
                        "--root batch=D:\\ssis-ubu-batch)")
    x.add_argument("--include", action="append")
    x.add_argument("--exclude", action="append")
    x = c.add_parser("db-source", help="오라클 MCP로 읽은 ALL_SOURCE 행(PL/SQL·FUNCTION) 저장")
    x.add_argument("--from", dest="src", required=True, help="행 JSON/JSONL(OWNER?, NAME, TYPE, LINE, TEXT)")
    x.add_argument("--queried-at", required=True, help="조회 시각(ISO 8601)")
    x.add_argument("--query", default="", help="실행한 조회문")
    x = c.add_parser("source-put", help="GitLab MCP(읽기 전용)로 읽은 소스 파일을 커밋별 캐시에 저장")
    x.add_argument("--from", dest="src", required=True, help="파일 JSON/JSONL(path, content 또는 content_base64)")
    x.add_argument("--repo", required=True)
    x.add_argument("--commit", required=True, help="읽은 커밋 SHA")
    x.add_argument("--ref", default="")
    x.add_argument("--fetched-at", required=True)
    x.add_argument("--tree", required=True, help="같은 커밋의 트리 조회 결과 JSON/JSONL(path, name, type, mode, id)")
    x.add_argument("--root-tree-sha", required=True, help="커밋의 tree SHA(첫 조회)")
    x.add_argument("--root-tree-sha-check", required=True, help="커밋의 tree SHA(따로 한 번 더 조회한 값)")
    x = c.add_parser("index", help="사실 색인(facts-1, 증분·병렬)")
    x.add_argument("--root", action="append", required=True, help="소스 최상위 또는 이름=경로(여러 번)")
    x.add_argument("--workers", type=int)
    x.add_argument("--include", action="append")
    x.add_argument("--exclude", action="append")
    x.add_argument("--rehash", action="store_true", help="시각이 같아도 바이트 해시를 다시 확인")
    x = c.add_parser("link", help="연결 그래프(link-1): 사실 색인에서 전체 간선")
    x.add_argument("--framework", action="append", help="framework 최상위 이름 또는 이름=artifactId@판(여러 번)")
    x = c.add_parser("deps", help="pom.xml 사내 의존과 확보 계획")
    x.add_argument("--root", action="append", required=True)
    x.add_argument("--group-projects", required=True, help="GitLab 그룹 프로젝트 목록 JSON/JSONL(이름 문자열 또는 name·path)")
    x.add_argument("--refs", help="{프로젝트 이름: [태그·브랜치]} JSON(있으면 참조 존재를 확인)")
    x = c.add_parser("scope", help="업무 의미 규칙을 만들 범위")
    x.add_argument("--entry", action="append", help="지정 진입점(화면·URL·클래스.메서드)")
    x.add_argument("--entries-file")
    x.add_argument("--term", action="append", help="용어 ID: 그 물리명을 읽고 쓰는 코드의 진입점을 역추적")
    x.add_argument("--column", action="append")
    x.add_argument("--table", action="append")
    x.add_argument("--all-terms", action="store_true", help="사전에 물리명이 있는 모든 용어로 역추적")
    x.add_argument("--all-code", action="store_true", help="전체 소스의 업무 원자를 범위로(전수 장부)")
    x.add_argument("--rule-terms", action="store_true", help="1단계 규칙(TARGET·미정)이 쓰는 용어로 역추적")
    x = c.add_parser("next", help="아직 해석되지 않은 원자(프로그램별)")
    x.add_argument("--programs", type=int, default=5)
    x = c.add_parser("mark", help="비업무 원자 표시(사유 필수)")
    x.add_argument("--from", dest="src", required=True)
    c.add_parser("coverage")

    r = sub.add_parser("rules", help="두 단계 공통 규칙").add_subparsers(dest="cmd", required=True)
    x = r.add_parser("put", help="규칙 저장과 즉시 검사")
    x.add_argument("--from", dest="src", required=True)
    r.add_parser("check", help="전체 규칙 검사")

    b = sub.add_parser("boundary", help="시스템 경계").add_subparsers(dest="cmd", required=True)
    x = b.add_parser("hints")
    x.add_argument("--text", required=True)

    d = sub.add_parser("db", help="오라클 조회 결과 스냅샷").add_subparsers(dest="cmd", required=True)
    x = d.add_parser("put")
    x.add_argument("--from", dest="src", required=True)
    x = d.add_parser("snap-start", help="기준 테이블 스냅샷 받기 시작(검증된 쪽 나누기·행 해시, 설계도 §9.9)")
    x.add_argument("--spec", required=True, help="{table, columns:[{name,type,data_length,char_length}], keys, unique_key, where, page_size}")
    x = d.add_parser("snap-put", help="도구가 낸 조회문의 결과를 넘기고 다음 조회문을 받음")
    x.add_argument("--id", required=True)
    x.add_argument("--from", dest="src", help="조회 결과 행 JSON/JSONL")
    x.add_argument("--failed", help="조회가 오류로 끝났으면 그 오류 글(SCN 조회 권한 없음 등)")
    x = d.add_parser("check-sql", help="oracle19c-mcp에 보내기 전: 읽기 전용 SELECT 한 문장인지")
    x.add_argument("--sql")
    x.add_argument("--sql-file", help="조회문이 든 파일(cmd에서 따옴표가 번거로울 때)")

    m = sub.add_parser("tools", help="사내 MCP 서버(oracle19c-mcp·ssis-api·gitlab) 도구 선택 기록").add_subparsers(
        dest="cmd", required=True)
    x = m.add_parser("put", help="실행 때 읽은 도구 목록과 역할별 선택 기록(쓰기 도구 거절)")
    x.add_argument("--server", required=True)
    x.add_argument("--from", dest="src", required=True,
                   help='{"tools": [이름 목록], "chosen": {역할: 도구 또는 {tool, confirmed_by}}, "listed_at": 시각}')
    m.add_parser("show")

    x = sub.add_parser("compare", help="3단계 대조").add_subparsers(dest="cmd", required=True).add_parser("run")
    x.add_argument("--allow-incomplete", action="store_true",
                   help="장부가 닫히지 않아도 대조(결과에 미완료와 남은 수를 표시)")
    sub.add_parser("report", help="보고서 HTML")

    e = sub.add_parser("engine", help="판정 엔진 작업 폴더(engine/input.json, M8)").add_subparsers(dest="cmd", required=True)
    x = e.add_parser("code-rules", help="2단계 코드 규칙을 진입점 묶음마다 저장소에(끊기면 같은 명령으로 이어 함)")
    x.add_argument("--root", required=True, action="append", help="색인할 때 준 소스 최상위(이름=경로, 여러 번)")
    x.add_argument("--batch", type=int, help="묶음 하나의 진입점 수(기본: 입력 limits.entry_batch 또는 2000)")
    x.add_argument("--reset", action="store_true", help="저장소를 비우고 처음부터")
    e.add_parser("report", help="3단계 판정·보고서(엔진)")
    e.add_parser("status", help="엔진 작업 폴더 상황")
    x = e.add_parser("review", help="판정 사람 확인(3-10)").add_subparsers(dest="sub", required=True)
    y = x.add_parser("next", help="확인 대기 판정(읽기만)")
    y.add_argument("--limit", type=int, default=20)
    y = x.add_parser("put", help="사람이 판정을 확인·기각·보류(콘솔에서 확인 숫자 입력)")
    y.add_argument("--fp", required=True, help="판정 지문(review next의 fp)")
    y.add_argument("--decision", required=True, choices=["확인", "기각", "보류"])
    y.add_argument("--by", required=True, help="확인한 사람")
    y.add_argument("--note", default="")
    x = e.add_parser("pilot", help="실제 파일럿(§13.4, M10): 표본·답안지·집계").add_subparsers(dest="sub", required=True)
    y = x.add_parser("sample", help="층마다 정밀도·재현율 표본을 뽑고 재현율 답안지(도구 판정 없음)를 씀")
    y.add_argument("--replace", action="store_true", help="이미 뽑은 표본·답안지를 버리고 새로")
    y = x.add_parser("precision", help="정밀도 답안지를 씀(재현율 답안지를 다 채운 뒤)")
    y.add_argument("--before-recall", action="store_true", help="재현율 답을 다 채우기 전에 씀(담당자가 다를 때만)")
    x.add_parser("score", help="채운 답안지로 정밀도·재현율·비율·시간 집계(summary.json·summary.txt)")
    x = e.add_parser("qwen", help="1단계 판단 묻기(§11.1 방식 1·2)").add_subparsers(dest="sub", required=True)
    x.add_parser("plan", help="요청 목록 만들기(같은 내용이면 같은 ID, 받은 답 유지)")
    x.add_parser("status")
    y = x.add_parser("next", help="방식 2: 답이 없는 요청과 지시문")
    y.add_argument("--limit", type=int, default=1)
    y = x.add_parser("put", help="방식 2: 답 넘기기(검사 뒤 저장)")
    y.add_argument("--id", required=True)
    y.add_argument("--from", dest="src", required=True, help="답 JSON 또는 모델 출력 글 파일")
    y = x.add_parser("run", help="방식 1: 설정 명령(config.qwen.command)을 요청마다 자식 프로세스로")
    y.add_argument("--limit", type=int)
    sub.add_parser("status", help="전체 진행 상황")

    j = sub.add_parser("job", help="오래 걸리는 명령을 뒤에서").add_subparsers(dest="cmd", required=True)
    x = j.add_parser("start")
    x.add_argument("args", nargs=argparse.REMAINDER, help="-- 뒤에 실행할 명령")
    x = j.add_parser("status")
    x.add_argument("id")
    x.add_argument("--wait", type=float, default=0, help="최대 대기 초(100 이하 권장)")

    x = sub.add_parser("mcp", help="MCP 서버(stdio)")
    x.add_argument("--server", help="분야 서버 하나만(rk-guide·rk-code·rk-terms·rk-db·rk-audit). 없으면 모든 도구")
    x = sub.add_parser("_runjob")
    x.add_argument("id")
    x.add_argument("args", nargs=argparse.REMAINDER)
    return ap


def _confirm_page_by_person(ns) -> dict:
    """Review M6: a page confirmation is a person's act. The command asks at the keyboard for a code it shows;
    piped or redirected input (a model running the command) is refused, and the MCP server has no such tool."""
    import secrets
    if not (sys.stdin.isatty() and sys.stdout.isatty()):
        return {"ok": False, "error": "쪽 확인은 사람이 콘솔에서 직접 입력합니다(입력이 파이프·파일이라 거절)"}
    code = f"{secrets.randbelow(9000) + 1000}"
    print(f"{ns.doc + '/' if ns.doc else ''}{ns.page}쪽을 '{ns.kind}'로 확인한 사람: {ns.by}. "
          f"원본과 대조했으면 이 숫자를 입력하세요: {code}", file=sys.stderr)
    try:
        typed = input().strip()
    except EOFError:
        typed = ""
    if typed != code:
        return {"ok": False, "error": "확인 숫자가 다릅니다. 기록하지 않았습니다"}
    return api.guideline_confirm_page(ns.work, ns.page, ns.kind, ns.reason, ns.by, ns.doc)


def _person_code(prompt: str):
    """사람 전용 기록: 콘솔에서 보여 준 숫자를 입력받는다. 입력이 파이프·파일(모델이 실행한 명령)이면 None."""
    import secrets
    if not (sys.stdin.isatty() and sys.stdout.isatty()):
        return None
    code = f"{secrets.randbelow(9000) + 1000}"
    print(f"{prompt} 이 숫자를 입력하세요: {code}", file=sys.stderr)
    try:
        typed = input().strip()
    except EOFError:
        typed = ""
    return typed == code


def _review_by_person(ns) -> dict:
    """판정 확정(3-10)은 사람의 일이다(§11.2). 쪽 확인과 같은 콘솔 확인을 거친다. MCP에는 이 도구가 없다."""
    ok = _person_code(f"판정 {ns.fp}을(를) '{ns.decision}'(으)로 기록하는 사람: {ns.by}. 근거를 보고 확인했으면")
    if ok is None:
        return {"ok": False, "error": "판정 확인은 사람이 콘솔에서 직접 입력합니다(입력이 파이프·파일이라 거절)"}
    if not ok:
        return {"ok": False, "error": "확인 숫자가 다릅니다. 기록하지 않았습니다"}
    return api.engine_review_put(ns.work, ns.fp, ns.decision, ns.by, ns.note)


def dispatch(ns) -> dict:
    w, g, c = ns.work, ns.group, getattr(ns, "cmd", None)
    if g == "terms":
        return {"import": lambda: api.terms_import(w, ns.file, ns.kind, ns.map),
                "codes": lambda: api.codes_list(w, ns.code_group),
                "resolve": lambda: api.terms_resolve(w, ns.words),
                "add": lambda: api.terms_add(w, ns.name, ns.synonym, ns.physical, ns.note),
                "alias": lambda: api.terms_alias(w, ns.id, ns.alias, ns.kind),
                "promote": lambda: api.terms_promote(w, ns.provisional, ns.standard),
                "list": lambda: api.terms_list(w, ns.status, ns.limit),
                "check": lambda: api.terms_check(w, ns.rewrite)}[c]()
    if g == "guideline":
        return {"ingest": lambda: api.guideline_ingest(w, ns.pages, ns.previous_work, ns.doc, ns.page_count, ns.page_range,
                                                         ns.number_conf_min),
                "next": lambda: api.guideline_next(w, ns.limit, ns.page, ns.doc),
                "confirm-page": lambda: _confirm_page_by_person(ns),
                "assign": lambda: api.guideline_assign(w, _load_rows(ns.src)),
                "coverage": lambda: api.guideline_coverage(w)}[c]()
    if g == "code":
        return {"scan": lambda: api.code_scan(w, ns.root, ns.include, ns.exclude),
                "scope": lambda: api.code_scope(w, ns.entry, ns.entries_file, ns.term, ns.column, ns.table, ns.all_terms,
                                            ns.all_code, ns.rule_terms),
                "next": lambda: api.code_next(w, ns.programs),
                "db-source": lambda: api.code_db_source_put(w, _load_rows(ns.src), ns.queried_at, ns.query),
                "source-put": lambda: api.code_source_put(w, _load_rows(ns.src), ns.repo, ns.commit, ns.ref,
                                                          ns.fetched_at, _load_rows(ns.tree), ns.root_tree_sha,
                                                          ns.root_tree_sha_check),
                "index": lambda: api.code_index(w, ns.root, ns.workers, ns.include, ns.exclude, ns.rehash),
                "link": lambda: api.code_link(w, _frameworks(ns.framework)),
                "deps": lambda: api.code_deps(w, ns.root, _load_rows(ns.group_projects),
                                              json.loads(Path(ns.refs).read_text(encoding="utf-8-sig")) if ns.refs else None),
                "mark": lambda: api.code_mark(w, _load_rows(ns.src)),
                "coverage": lambda: api.code_coverage(w)}[c]()
    if g == "rules":
        return api.rules_put(w, _load_rows(ns.src)) if c == "put" else api.rules_check(w)
    if g == "boundary":
        return api.boundary_hints(w, ns.text)
    if g == "db":
        if c == "snap-start":
            return api.db_snap_start(w, json.loads(Path(ns.spec).read_text(encoding="utf-8-sig")))
        if c == "snap-put":
            return api.db_snap_put(w, ns.id, _load_rows(ns.src) if ns.src else [], ns.failed)
        if c == "check-sql":
            sql = ns.sql if ns.sql is not None else (Path(ns.sql_file).read_text(encoding="utf-8") if ns.sql_file else "")
            return api.sql_check(sql)
        return api.db_snapshot_put(w, _load_rows(ns.src))
    if g == "tools":
        if c == "show":
            return api.mcp_tools_get(w)
        spec = store.read_json(ns.src) or {}
        return api.mcp_tools_put(w, ns.server, spec.get("tools"), spec.get("chosen"), spec.get("listed_at", ""))
    if g == "compare":
        return api.compare_run(w, ns.allow_incomplete)
    if g == "report":
        return api.report_build(w)
    if g == "engine":
        if c == "code-rules":
            return api.engine_code_rules(w, ns.root, ns.batch, ns.reset)
        if c == "report":
            return api.engine_report(w)
        if c == "status":
            return api.engine_status(w)
        if c == "review":
            if ns.sub == "next":
                return api.engine_review_next(w, ns.limit)
            return _review_by_person(ns)
        if c == "pilot":
            return {"sample": lambda: api.engine_pilot_sample(w, ns.replace),
                    "precision": lambda: api.engine_pilot_precision(w, ns.before_recall),
                    "score": lambda: api.engine_pilot_score(w)}[ns.sub]()
        return {"plan": lambda: api.engine_qwen_plan(w), "status": lambda: api.engine_qwen_status(w),
                "next": lambda: api.engine_qwen_next(w, ns.limit),
                "put": lambda: api.engine_qwen_put(w, ns.id, Path(ns.src).read_text(encoding="utf-8-sig")),
                "run": lambda: api.engine_qwen_run(w, ns.limit)}[ns.sub]()
    if g == "status":
        return api.status(w)
    if g == "job":
        if c == "start":
            args = ns.args[1:] if ns.args[:1] == ["--"] else ns.args
            if not args or args[0] in ("job", "mcp", "_runjob"):
                raise ValueError("job start -- <명령> 형식으로 실행할 명령을 주세요")
            return api.job_start(w, args)
        return api.job_status(w, ns.id, ns.wait)
    raise ValueError(f"알 수 없는 명령: {g} {c}")


def run(argv=None) -> int:
    ap = build_parser()
    ns = ap.parse_args(argv)
    asc = ns.ascii or os.environ.get("RULEKIT_ASCII") == "1"

    def out(obj):
        print(store.dumps(obj, ascii_only=asc))

    if ns.group == "mcp":
        from . import mcp_server
        mcp_server.serve(ns.work, server=ns.server)
        return 0
    if ns.group == "_runjob":
        args = ns.args[1:] if ns.args[:1] == ["--"] else ns.args
        owner = jobs.claim(ns.work, ns.id)
        if owner is not None:                   # the same command is already running: this later one stops
            res = {"error": "같은 명령이 이미 실행 중이라 멈춤", "duplicate_of": owner.get("id")}
            jobs.finish(ns.work, ns.id, False, res)
            out(res)
            return 3
        try:
            res = dispatch(ap.parse_args(["--work", ns.work, *args]))
            jobs.finish(ns.work, ns.id, True, res)
            out(res)
            return 0
        except BaseException as e:  # record every failure in the job file
            jobs.finish(ns.work, ns.id, False, {"error": f"{type(e).__name__}: {e}", "trace": traceback.format_exc()[-2000:]})
            raise
        finally:
            jobs.release()
    try:
        res = dispatch(ns)
    except (FileNotFoundError, ValueError, KeyError) as e:
        out({"ok": False, "error": f"{type(e).__name__}: {e}"})
        return 2
    except Exception as e:  # noqa: BLE001
        out({"ok": False, "error": f"{type(e).__name__}: {e}", "trace": traceback.format_exc()[-2000:]})
        return 1
    out(res)
    return 0


def main() -> None:
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
    sys.exit(run())
