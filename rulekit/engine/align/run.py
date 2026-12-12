"""정렬 층 실행(설계도 §7.2·§7.3·§10.2 3-0~3-2·3-8). 입력 `align-1`:

- `bundle`: 정렬 전 IR 묶음(`ir-case-1`, `pairs`·`align` 없음). 지침 임시 용어·코드 미정 식별자를 용어 ID로 쓴다.
- `items`: {용어 ID: {`side`, `text`·`chunk`(지침), `column`·`values`(코드), `technical`, `provisional`(기본 참)}} —
  임시 용어·미정 식별자의 출처. 여기 없는 용어 ID는 표준 용어다.
- `points`: 코드층이 규칙 밖에서 넘긴 효과 지점 [{`term`, `column`, `context`}] (예: 업무 효과로 내지 않은 기술 쓰기 열).
- `dictionary`: §7.1 사전(`Dictionary`). `profile.technical`: 기술 쓰기 열 물리명.
- `evidence`: 값 근거 [{`item`, `term`, `kind`: "value", `detail`}] (지침 값 표의 키·값 = 기준 테이블 행).
- `confirm`: 사람 확인 [{`item`, `term`·`values` | `status` | `same_as`}]. `qwen`: {항목: {`pick`, `reason`}} (제안).
- `sample_checks`: {항목: 맞음?} 자동 확정 표본 검사 결과. `config`: `sample_rate`·`sample_max_mismatch`·`sample_seed`.

`build`는 정렬 기록(결정·후보·대기열·표본·짝·정렬 상태·다시 쓴 묶음·정의 비교)을, `run`은 판정 목록을 낸다.
"""
from __future__ import annotations

from .. import pipeline
from .base import FORMAT, AlignError
from . import candidates as cd
from . import decide as de
from . import derived as dv
from . import effects as ef
from .dictionary import Dictionary
from .items import collect, decides, walk_preds
from .rewrite import Rewriter


def _impact(bundle: dict, items: dict) -> dict:
    """항목마다 그 항목을 쓰는 SYSTEM 결정 함수 수(효과 용어·값·맥락이 다른 것을 따로 센다)."""
    fns: dict = {}
    for r in bundle.get("rules") or ():
        if not decides(r):
            continue
        side = r.get("side")
        keys = {(e.get("term"), str(e.get("value")), str(r.get("context"))) for e in r.get("then") or ()}
        used = {e.get("term") for e in r.get("then") or ()}
        for k in ("when", "population"):
            used |= {p["term"] for p in walk_preds(r.get(k))}
        for t in used:
            it = items.get((side, t))
            if it is not None:
                fns.setdefault(("code:" if side == "code" else "") + t, set()).update(keys)
    return {k: len(v) for k, v in fns.items()}


def build(data: dict) -> dict:
    if data.get("format") != FORMAT:
        raise AlignError(f"형식은 {FORMAT}")
    b = data.get("bundle") or {}
    if b.get("format") != "ir-case-1":
        raise AlignError("bundle 형식은 ir-case-1")
    if b.get("pairs") or b.get("align"):
        raise AlignError("정렬 전 묶음에 pairs·align이 있으면 안 된다(정렬 층이 만든다)")
    dic = Dictionary(data.get("dictionary"))
    bterms = {t["id"]: t for t in b.get("terms") or ()}
    body, defs = dv.split(b)
    items = collect(b, data, dic)
    cands = {k: cd.find(it, dic, data.get("evidence") or ()) for k, it in items.items()}
    res = de.decide(items, cands, data, dic, bterms, _impact(body, items))
    dec = res["decisions"]
    eff = ef.build(items, dec, body)
    rw = Rewriter(items, dec, eff["code_map"], dic, bterms)
    out = rw.bundle(body)
    out["pairs"] = eff["pairs"]
    if eff["align"]:
        out["align"] = eff["align"]
    defs2 = {}
    for (side, term), (rid, expr) in defs.items():
        if side == "code" and term in eff["code_map"]:
            term = eff["code_map"][term][0]
        defs2[(side, term)] = (rid, _rename_expr(expr, eff["code_map"] if side == "code" else {}))
    def_out, def_warn = dv.compare(defs2)
    return {"format": "align-record-1", "bundle": out, "pairs": eff["pairs"], "align": eff["align"],
            "decisions": [d.to_json() for _, d in sorted(dec.items())], "queue": res["queue"],
            "sample": res["sample"], "definitions": def_out, "definition_warnings": def_warn}


def _rename_expr(e, cmap: dict):
    if isinstance(e, str):
        return cmap[e][0] if e in cmap else e
    if isinstance(e, list):
        return [_rename_expr(x, cmap) for x in e]
    if isinstance(e, dict):
        return {k: _rename_expr(v, cmap) for k, v in e.items()}
    return e


def _fn_terms(bundle: dict | None, pipe=None) -> dict:
    """결정 함수 이름 → 그 함수 규칙(지침·코드)이 조건에 쓴 용어. 그 묶음으로 이미 만든 파이프라인(`pipe`)이 있으면
    다시 읽지 않고 그것을 쓴다(같은 묶음이면 같은 결과, 전체 규모 메모리)."""
    p = pipe if pipe is not None else pipeline.Pipeline(pipeline.load(bundle))
    out: dict = {}
    for grp, side in ((p.gg, "guide"), (p.cg, "code")):
        for fns in (grp.bool_fns, grp.value_fns):
            for key, rules in fns.items():
                if side == "code":
                    t, v, prg, stage, period = p.to_guide(key)
                    key = (t, key[1], v, prg, stage, period)
                lab = pipeline._label(key)
                s = out.setdefault(lab, set())
                for r in rules:
                    for c in (r.when, r.population):
                        if c is not None:
                            s |= {getattr(x, "term", None) for x in _walk(c)} - {None}
    return out


def _walk(c):
    from ..ir import walk
    return walk(c)


def finish(rec: dict, got: list, pipe=None) -> list:
    """정렬 기록과 그 묶음의 판정(`pipeline` 출력)에 정의 비교(3-8)를 더한다: 정의가 다른 용어를 쓰는 판정에 경고,
    끝에 정의 비교 판정. `pipe`: 정렬 기록의 묶음으로 만든 파이프라인(있으면 묶음을 다시 읽지 않는다)."""
    if rec["definition_warnings"]:
        terms = _fn_terms(rec.get("bundle"), pipe)
        for r in got:
            name = r.get("function", "")
            used = set()
            for lab, ts in terms.items():
                if name == lab or name.startswith(lab + "["):
                    used |= ts
            for t, w in sorted(rec["definition_warnings"].items()):
                if t in used and w not in r.setdefault("warnings", []):
                    r["warnings"].append(w)
    return got + rec["definitions"]


def run(data):
    if isinstance(data, list):
        return [run(x) for x in data]
    rec = build(data)
    return finish(rec, pipeline.run(rec["bundle"]))


__all__ = ["build", "finish", "run", "AlignError", "FORMAT"]
