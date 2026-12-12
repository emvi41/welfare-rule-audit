"""2단계 코드 쪽 규칙화(설계도 §9.5~§9.8, M4): 연결 그래프(link-1) 위에서 진입점마다 효과 지점까지의 경로를 따라가
경로 조건과 효과를 IR 규칙으로 만든다.

- 진입점: 그래프의 화면 이벤트(`event:`)와 배치 잡(`batch:`) 노드. 따라가는 간선: 처리 함수·서브미션·주소·매핑·호출·
  재정의·매퍼 인터페이스·DAO 호출·잡. 호출 지점마다 그 함수 안의 지배 조건(e2e `Guards`)을 붙인다. 반복문·catch 안의
  호출처럼 지배 조건을 구하지 못하는 곳은 버리지 않고 위치 원자(opaque)를 붙인다: 그 아래 효과는 판단 불가 쪽으로 간다.
- 문장: 매퍼 XML을 다시 읽어 `<include>`를 풀고, `<if>`·`<choose>`의 갈래 조합(변형)마다 따로 그린다. 갈래 조건
  (OGNL test)은 매개변수 이름 흐름(§9.5)으로 용어 술어나 상수가 되고, 못 풀면 위치 원자다(동적 SQL은 버리지 않는다).
- 값 흐름(§9.5): `#{키}`의 값은 DAO를 부른 메서드부터 거꾸로 호출자들에서 그 Map에 넣은 값(`put`)을 찾고, 없으면
  화면 요청 데이터의 열이다. 그 열이 선택 컨트롤(콤보 등)에 묶였으면 항목 값마다 선택 원자(`kind: choice`, 출처 =
  그 컨트롤)이고, 입력 컨트롤이나 출처를 모르면 값 집합 미상이다. 자바 식은 프로필의 수 함수 표로 산식이 된다.
- 효과: UPDATE SET·INSERT VALUES의 열 값. 용어의 형식이 코드·참거짓이면 결정(ELIGIBILITY), 수량이면 대입·산식
  (CALCULATION)이다. 값을 모르는 쓰기는 장부의 미해석이다(효과를 지어내지 않는다).
- 맥락(§9.7): 진입점의 메뉴 소속(프로필 `menu`: 화면 파일·배치 잡 → 사업·단계)이다. 사업이 없으면 맥락 미상으로 둔다.
- 전제(§9.6): 프로필이 정한 범주(절차·기술·권한)의 용어에 대한 술어는 조건에서 빼어 `premises`로 옮긴다.

이름·태그·함수 표는 모두 프로필 값이다(`rulekit/platforms/*.json`, 사례·작업 폴더 프로필이 덮어씀).
"""
from __future__ import annotations

import copy
import tempfile
from pathlib import Path

from .e2e import Glossary, norm_name

from .codepath.base import CodeError, FORMAT, Trail, Val, _Lru, _walk_atoms
from .codepath.source import SourceMixin
from .codepath.paths import PathsMixin
from .codepath.mybatis import MyBatisMixin
from .codepath.values import ValuesMixin
from .codepath.rowcheck import RowCheckMixin
from .codepath.sqlrows import SqlRowsMixin
from .codepath.effects import EffectsMixin
from .codepath.assemble import AssembleMixin

__all__ = ["FORMAT", "CodeSide", "CodeError", "Val", "Trail", "build", "run", "_platform", "_walk_atoms"]


class CodeSide(SourceMixin, PathsMixin, MyBatisMixin, ValuesMixin, RowCheckMixin, SqlRowsMixin, EffectsMixin,
               AssembleMixin):
    """진입점 → 경로 → 효과 → IR 규칙. 역할별 구현은 `rulekit/engine/codepath/` 모듈에 있다."""

    def __init__(self, graph, read, gloss: Glossary, profile: dict, platform: dict, db: dict | None = None,
                 cfg: dict | None = None):
        """graph: `linker.Graph`, read(system, rel) → 바이트, profile: 사내 관례(맵 접근자·결속·메뉴·전제 범주),
        platform: 플랫폼 프로필(이름 → 값), db: 테이블 명세(§9.9), cfg: 경로 수·깊이·변형 수 상한."""
        self.g, self.read, self.gloss, self.profile, self.plat = graph, read, gloss, profile, platform
        self.db = db or {}
        self.cfg = dict({"max_depth": 24, "max_trails": 2000, "max_variants": 64, "source_cache": 512,
                         "evidence_trails": 3}, **(cfg or {}))
        rb = profile.get("row_binding") or {}
        self.keys = {norm_name(k) for k in rb.get("applicant_keys", ())}
        # 가구원 테이블(§9.6 술어 주체): 관계 코드 열·본인 관계 코드·구성원 정의 술어·관계 이름·1인 관계는 프로필 값
        self.members = {m["table"].upper(): m for m in rb.get("member_tables") or ()}
        self.premise_cats = set(profile.get("premise_categories") or ("procedure", "technical", "authority"))
        self.tables = {}
        for t in (self.db.get("tables") or ()):
            cols = {c["name"].upper(): c for c in t.get("columns") or ()}
            self.tables[t["table"].upper()] = {"keys": [k.upper() for k in t.get("keys") or ()], "columns": cols}
        self.cur_terms = {r["term"] for r in profile.get("current_row") or ()}
        self.biz_terms = set(profile.get("business_keys") or ())
        self.pending_unresolved: list = []
        self._meta_sink = None
        self.extra_paths: list = []
        n = self.cfg["source_cache"]                # 파싱한 소스는 상한까지만 들고 오래된 것부터 버림(전체 규모 메모리)
        self._srcs, self._texts, self._fns, self._stmts = _Lru(n), _Lru(n), _Lru(n), {}
        self.points: set = set()          # 용어집에 없는 열 쓰기(사업, 단계, 테이블, 열): 정렬 층의 코드 효과 지점
        self._unglossed: list = []
        self.ledger: list = []                     # 미해석·근사(장부, §9.10)
        self.evidence: dict = {}                   # 규칙 ID → 진입점 → 효과 경로(파일:줄) 몇 개(보고서 근거, §10.5)
        self.stats = {"entries": 0, "trails": 0, "effects": 0, "variants": 0, "unresolved_writes": 0,
                      "truncated": 0, "loop_approx": 0, "reads_unmodeled": 0, "context_unknown": 0}


def _platform(case_profile: dict, work=None) -> dict:
    """플랫폼 설정(작업 폴더가 있으면 그 profiles/*.json까지, 색인·연결과 같게) 위에 입력 프로필의 같은 열쇠를 덮는다."""
    from .. import platform as P
    prof = P.load(work)
    for k, v in (case_profile or {}).items():
        if k in prof and isinstance(v, dict):
            prof[k] = dict(prof[k]) | v
    return prof


def build(data: dict, *, ledger: bool = True) -> tuple[dict, dict]:
    """code-1 입력 → (IR 묶음, 측정·장부). 지침 쪽은 IR 규칙 그대로(지침 층은 M6).
    `code` 대신 `store`(작업 폴더의 코드 규칙 저장소 경로, `export`가 끝난 것)를 주면 저장한 산출물로 묶음을 만든다.
    `ledger=False`면 저장소의 장부를 읽지 않는다(측정의 `ledger`는 None, 판정·보고서만 할 때)."""
    if data.get("format") != FORMAT:
        raise CodeError(f"형식이 {FORMAT}이 아님")
    gloss = Glossary(data["glossary"])
    if data.get("store"):
        return bundle_of(data, gloss, *from_store(data["store"], ledger=ledger))
    profile = data.get("profile") or {}
    plat = _platform(profile)
    roots = data["code"]["roots"] if "roots" in data["code"] else {"": data["code"]["files"]}
    from .. import facts as F, linker as L
    with tempfile.TemporaryDirectory() as td:
        td = Path(td)
        args, files = [], {}
        for label, fs in sorted(roots.items()):
            base = td / "src" / (label or "main")
            for rel, text in fs.items():
                p = base / rel
                p.parent.mkdir(parents=True, exist_ok=True)
                p.write_bytes(text.encode("utf-8"))
                files[(label or "main", rel)] = text
            args.append(f"{label}={base}" if label else str(base))
        F.build(args if len(args) > 1 else args[0], td / "facts.sqlite", profile=plat, workers=1)
        L.link(td / "facts.sqlite", td / "graph.sqlite", plat)
        g = L.Graph(td / "graph.sqlite")
        try:
            cs = CodeSide(g, lambda s, r: files.get((s, r)), gloss, profile, plat, data.get("db"), data.get("limits"))
            crules, paths, reads = cs.build()
        finally:
            g.close()
    meta = {"code": cs.stats, "ledger": cs.ledger, "points": cs.points, "evidence": cs.evidence}
    return bundle_of(data, gloss, crules, paths, reads, meta)


def from_store(path, *, ledger: bool = True) -> tuple:
    """작업 폴더 저장소(`SqlStore`, 나 단계까지 끝난 것) → (규칙, 경로, 읽기, 측정·장부). `ledger=False`면 장부는 None."""
    from .codepath.stream import SqlStore
    st = SqlStore(path)
    try:
        if not st.finished():
            raise CodeError(f"코드 규칙 저장소가 끝나지 않음: {path}(코드 규칙 작업을 먼저 끝까지 돌림)")
        out = (list(st.iter_rules()), list(st.iter_paths()), list(st.iter_reads()),
               {"code": st.final_stats(), "ledger": list(st.iter_ledger()) if ledger else None, "points": st.points(),
                "evidence": dict(st.iter_evidence())})
    finally:
        st.close()
    return out


def bundle_of(data: dict, gloss: Glossary, crules, paths, reads, meta) -> tuple[dict, dict]:
    """코드 규칙·경로·읽기 + 지침 규칙·정렬 → IR 묶음(`ir-case-1`)과 측정·장부."""
    profile = data.get("profile") or {}
    grules = [dict(r, side="guide", id=r.get("id") or f"guide.{i}") for i, r in enumerate(data.get("guide") or (), 1)]
    pairs = []
    for a in data.get("alignment") or ():
        # 짝 경로: 그 값을 상수·DEFAULT로 쓰는 경로. 선택·식 값이나 키 출처 미상(원자가 붙는 경로)은 짝에 넣지 않는다(§10.1).
        # 지침 효과가 사업을 정하면 다른 사업의 쓰기 경로는 그 지침 효과의 구현이 아니다.
        progs = {(r.get("context") or {}).get("program") for r in grules
                 if any(e.get("term") == a["guide"]["term"] for e in r.get("then") or ())}
        progs.discard(None)
        ps = [p["id"] for p in paths if p["effect"]["term"] == a["code"]["term"]
              and a["code"].get("value") in (p["effect"]["values"] or ()) and p.get("via") in ("const", "default")
              and not p.get("key_origins") and (not progs or (p.get("context") or {}).get("program") in progs)]
        pairs.append({"guide": a["guide"], "code": dict(a["code"], paths=ps)})
    for p in paths:
        p.pop("effect", None)
    bundle = {"format": "ir-case-1", "terms": gloss.ir_terms(), "rules": grules + list(crules), "paths": paths,
              "reads": reads, "pairs": pairs}
    for k in ("align", "config", "checks"):
        if data.get(k) is not None:
            bundle[k] = copy.deepcopy(data[k])
    # 1인 관계(배우자 등)는 프로필의 가구원 테이블 값이다(§6 실현 확인의 가구원 수 한정)
    singles = sorted({f"rel:{x}" for m in (profile.get("row_binding") or {}).get("member_tables") or ()
                      for x in m.get("single") or ()})
    if singles:
        cfg = bundle.setdefault("config", {})
        cfg["single_rels"] = sorted(set(cfg.get("single_rels") or ()) | set(singles))
    points = [{"term": f"C:{col}", "column": col, "table": table,
               "context": {k: v for k, v in (("program", prg), ("stage", stage)) if v is not None}}
              for prg, stage, table, col in sorted(meta["points"], key=lambda x: tuple(str(v) for v in x))]
    return bundle, {"code": meta["code"], "ledger": meta["ledger"], "points": points, "evidence": meta["evidence"]}


def run(data):
    from . import pipeline
    if isinstance(data, list):
        return [run(x) for x in data]
    bundle, _ = build(data)
    return pipeline.run(bundle)
