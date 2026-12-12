"""2단계 코드 규칙화를 작업 폴더에서(설계도 §9.5~§9.8, §11.2 `code_rules_start`, M8).

입력: 작업 폴더의 사실 색인(`code index`)과 연결 그래프(`code link`), 엔진 입력(`engine/input.json`)의 `code`
(code-1 모양에서 소스 파일 없이: glossary·profile·db·limits). 소스 글자는 색인할 때 준 소스 최상위에서 읽는다.

진입점 묶음(`limits.entry_batch`, 기본 `DEFAULT_BATCH`)마다 저장소(`engine/code/stream.sqlite`)에 넣고, 중단 뒤 같은
명령을 다시 돌리면 끝난 묶음을 건너뛴다. 입력 지문(엔진 입력의 code 부분, 사실 색인·그래프 파일의 크기·수정 시각,
상한 설정)이 바뀌면 이어 하지 않고 거절한다(`reset`으로 처음부터).
"""
from __future__ import annotations

import sqlite3
from pathlib import Path

from ... import codeatoms, store
from .. import codeside as C
from ..codepath.stream import SqlStore, fingerprint
from ..e2e import Glossary
from . import layout

DEFAULT_BATCH = 2000


def reader(facts_db, roots):
    """(시스템, 상대 경로) → 글자. 상대 경로는 색인이 붙인 이름(뿌리가 여럿이면 `이름/경로`)이고, 색인이 정한 인코딩으로
    읽는다."""
    rmap = dict(codeatoms.parse_roots(roots))
    con = sqlite3.connect(str(facts_db))
    enc = {(s, r): e for s, r, e in con.execute("SELECT system, rel, encoding FROM files")}
    con.close()
    single = list(rmap) == [""]
    by_rel = {r: e for (_, r), e in enc.items()} if single else {}

    def read(system, rel):
        # 뿌리가 하나(이름 없음)면 연결 그래프는 시스템을 "main"으로 부른다: 상대 경로만으로 찾는다
        e = by_rel.get(rel) if single else enc.get((system, rel))
        if e is None:
            return None
        if single:
            p = rmap[""] / rel
        else:
            lb, _, rest = rel.partition("/")
            if lb not in rmap:
                return None
            p = rmap[lb] / rest
        return p.read_bytes().decode(e) if p.exists() else None
    return read


def _code_input(work) -> dict:
    data = layout.read_json(layout.path(work, "input"))
    if not isinstance(data, dict) or not isinstance(data.get("code"), dict):
        raise ValueError(f"엔진 입력에 code가 없음: {layout.path(work, 'input')}")
    code = data["code"]
    if code.get("format") != C.FORMAT:
        raise ValueError(f"엔진 입력 code 형식은 {C.FORMAT}")
    return code


def _file_id(p: Path) -> list:
    st = p.stat()
    return [p.name, st.st_size, st.st_mtime_ns]


def run(work, root, batch=None, reset=False, progress=None) -> dict:
    code = _code_input(work)
    facts, graph = store.path(work, "code_facts"), store.path(work, "code_link")
    for p, step in ((facts, "code index"), (graph, "code link")):
        if not p.exists():
            raise ValueError(f"{p.name}가 없음: {step}를 먼저 실행")
    roots = [root] if isinstance(root, (str, Path)) else list(root or ())
    if not roots:
        raise ValueError("root(색인할 때 준 소스 최상위)가 필요함")
    profile = code.get("profile") or {}
    plat = C._platform(profile, work)
    limits = dict(code.get("limits") or {})
    limits["entry_batch"] = int(batch or limits.get("entry_batch") or DEFAULT_BATCH)
    fp = fingerprint({k: code.get(k) for k in ("glossary", "profile", "db", "limits")}, limits,
                     _file_id(facts), _file_id(graph), sorted(str(x) for x in roots))
    st = SqlStore(layout.path(work, "code_store"))
    if reset:
        st.reset()
    from ... import linker as L
    g = L.Graph(graph)
    try:
        cs = C.CodeSide(g, reader(facts, roots), Glossary(code["glossary"]), profile, plat, code.get("db"), limits)
        before = st.done_count()
        cs.export(st, fingerprint=fp, progress=progress)
        meta = {"fingerprint": fp, "batch": limits["entry_batch"], "resumed_batches": before,
                "stats": st.final_stats(), "counts": {
                    "rules": st.con.execute("SELECT count(*) FROM rules").fetchone()[0],
                    "paths": st.con.execute("SELECT count(*) FROM paths").fetchone()[0],
                    "reads": st.con.execute("SELECT count(*) FROM groups").fetchone()[0]}}
    finally:
        g.close()
        st.close()
    layout.write_json(layout.path(work, "code_meta"), meta)
    return {"ok": True, "store": str(layout.path(work, "code_store"))} | meta


__all__ = ["run", "reader", "DEFAULT_BATCH"]
