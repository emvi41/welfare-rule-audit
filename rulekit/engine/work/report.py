"""3단계 판정·보고서를 작업 폴더에서(설계도 §10.2, §11.3 `audit_compare_start`·`audit_report_start`, M8).

입력: `engine/input.json`(stage3-1). 그 `code`에 `"from_work": true`가 있으면 코드 규칙은 작업 폴더의 저장소
(`coderules`가 끝까지 돈 것)에서 읽는다. 이전 사람 확인(`engine/reviews.jsonl`)은 판정 지문으로 이월한다(3-10).

출력: `engine/report/model.json`(보고서 모형), `engine/report/verdicts.jsonl`(판정 기록, 지문 포함),
`engine/report/index.html`(HTML 한 개), `engine/report/population.jsonl`(파일럿 재현율 모집단: 판정에 든 지침 규칙과
코드 효과 지점 전체, `pilot.population`, M10).
"""
from __future__ import annotations

import copy
import time

from .. import stage3
from ..stage3 import review as rv
from . import layout

_ORDER = {c: i for i, c in enumerate(stage3.CATEGORIES)}


def has_input(work) -> bool:
    return layout.path(work, "input").exists()


def _input(work) -> dict:
    data = layout.read_json(layout.path(work, "input"))
    if not isinstance(data, dict):
        raise ValueError(f"엔진 입력이 없음: {layout.path(work, 'input')}")
    data = copy.deepcopy(data)
    data.setdefault("format", stage3.FORMAT)
    code = data.get("code")
    if isinstance(code, dict) and code.pop("from_work", False):
        code["store"] = str(layout.path(work, "code_store"))
    data["reviews"] = layout.read_jsonl(layout.path(work, "reviews"))
    return data


def run(work) -> dict:
    t = time.perf_counter()
    data = _input(work)
    from ..pilot import population as pp
    pop: list = []
    model = stage3.build(data, on_rules=lambda rules: pop.extend(pp.items(rules)))
    text = stage3.render(model, (data.get("config") or {}).get("max_bytes"))
    bad = stage3.check_html(model, text)
    layout.write_json(layout.path(work, "model"), model)
    layout.write_jsonl(layout.path(work, "verdicts"), model["records"])
    layout.write_jsonl(layout.path(work, "population"), pop)
    p = layout.path(work, "html")
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(text, encoding="utf-8")
    return {"ok": not bad, "engine": True, "summary": model["summary"], "reviews": {
                k: (len(v) if isinstance(v, list) else v) for k, v in model["reviews"].items()},
            "html": str(p), "html_check": bad or "통과", "seconds": round(time.perf_counter() - t, 1)}


def review_next(work, limit=20) -> dict:
    """확인 대기 판정(이월된 확인이 없는 것): 구분 순서(불일치 먼저)대로. 읽기만 한다(Qwen도 부를 수 있음)."""
    recs = layout.read_jsonl(layout.path(work, "verdicts"))
    if not recs:
        return {"ok": False, "error": "판정 기록이 없음: 보고서(engine report)를 먼저 만듦"}
    wait = [r for r in recs if "review" not in r]
    wait.sort(key=lambda r: (_ORDER.get(r["category"], len(_ORDER)), r["function"]))
    out = []
    for r in wait[:int(limit)]:
        d = {k: r[k] for k in ("fp", "function", "verdict", "category", "label") if k in r}
        if r.get("review_stale"):
            d["review_stale"] = r["review_stale"]
        d["guide"] = [{k: g.get(k) for k in ("rule", "doc", "page", "quote") if g.get(k)} for g in r.get("guide") or ()]
        d["code"] = [{k: c.get(k) for k in ("rule", "entry", "context") if c.get(k)} for c in r.get("code") or ()]
        out.append(d)
    return {"ok": True, "waiting": len(wait), "items": out}


def review_put(work, fp: str, decision: str, by: str, note: str = "") -> dict:
    """사람 확인 한 건을 기록한다(사람 전용: 명령줄이 콘솔 확인을 거친 뒤에만 부른다, MCP에는 없음)."""
    recs = {r["fp"]: r for r in layout.read_jsonl(layout.path(work, "verdicts"))}
    if fp not in recs:
        return {"ok": False, "error": "이 지문의 판정이 지금 판정 기록에 없음(보고서를 다시 만든 뒤 확인)"}
    row = rv.entry(recs[fp], decision, by, time.strftime("%Y-%m-%d %H:%M:%S"), note)
    layout.append_jsonl(layout.path(work, "reviews"), row)
    return {"ok": True, "recorded": row, "note": "다음 보고서부터 같은 지문의 판정에 이어 붙음"}


__all__ = ["run", "has_input", "review_next", "review_put"]
