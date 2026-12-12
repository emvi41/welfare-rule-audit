"""파일럿을 작업 폴더에서(설계도 §13.4, M10). 순서: 보고서(`engine report`) → 표본 → 재현율 답안지 채움 →
정밀도 답안지 → 채움 → 집계. 절차와 사람의 몫은 `docs/pilot-procedure.md`.

파일(작업 폴더 `engine/pilot/`):
- `config.json`(사람이 씀): 층·표본 수·씨앗·대상 구분(`sample.DEFAULTS`)
- `key.json`: 표본 열쇠(번호 → 판정 기록 ID·모집단 항목, 답안지에 쓴 줄, 판정 기록 지문)
- `recall.tsv`: 재현율 답안지(도구 판정 없음). `precision.tsv`: 정밀도 답안지(도구 판정 있음)
- `result.json`: 번호별 대조(사내에 둠). `summary.json`·`summary.txt`: 집계만(밖으로 가져가는 것)
"""
from __future__ import annotations

import hashlib
from pathlib import Path

from ..work import layout
from . import measure, sample, sheets
from .base import PilotError

DIR = "engine/pilot"
FILES = {"config": "config.json", "key": "key.json", "recall": "recall.tsv", "precision": "precision.tsv",
         "result": "result.json", "summary": "summary.json", "summary_txt": "summary.txt"}

RECALL_NOTES = [
    "재현율 답안지(설계도 §13.4): 도구 판정을 보기 전에 채웁니다. 보고서 HTML을 열지 마세요.",
    "항목마다 지침 원문과 실제 소스·화면·DB를 보고, 시스템이 지금 어떻게 구현했는지 '정답' 칸에 하나를 씁니다.",
    "정답: 일치 / 불일치(조건·값·대상이 지침과 다름) / 미구현(지침 규칙인데 구현 없음, 지침 규칙만) / "
    "코드 단독(지침에 근거 없는 코드 효과, 코드 효과만) / 대조 제외(연계 시스템 몫 등) / 모름(판단할 수 없음).",
    "'분' 칸에 그 항목에 쓴 시간(분)을, '메모'에 근거를 짧게 씁니다. 다른 칸은 바꾸지 않습니다(확인값으로 검사합니다).",
]
PRECISION_NOTES = [
    "정밀도 답안지(설계도 §13.4): 재현율 답안지를 다 채운 뒤에 엽니다.",
    "항목마다 도구 판정과 근거를 보고, 실제 구현 상태를 '정답' 칸에 하나를 씁니다(도구가 맞으면 도구와 같은 답).",
    "정답: 일치 / 불일치 / 미구현 / 코드 단독 / 대조 제외 / 모름. 일치(경고)·일치(표본)·준수·미정은 일치, "
    "불일치 후보는 불일치와 같은 답으로 봅니다. 판단 불가 판정에는 담당자가 본 실제 상태를 씁니다.",
    "'분'에 그 항목에 쓴 시간(분)을, '메모'에 근거를 짧게 씁니다. 다른 칸은 바꾸지 않습니다.",
]


def path(work, key: str) -> Path:
    return Path(work) / DIR / FILES[key]


def _sha(p: Path) -> str:
    h = hashlib.sha256()
    with open(p, "rb") as f:
        for b in iter(lambda: f.read(1 << 20), b""):
            h.update(b)
    return h.hexdigest()[:16]


def _inputs(work):
    vp, pp = layout.path(work, "verdicts"), layout.path(work, "population")
    if not vp.exists() or not pp.exists():
        raise PilotError("판정 기록·모집단이 없음: 보고서(engine report)를 먼저 만듦")
    return vp, pp


def sample_start(work, replace: bool = False) -> dict:
    vp, pp = _inputs(work)
    if path(work, "key").exists() and not replace:
        raise PilotError("표본이 이미 있음(답안지를 채우던 중일 수 있음). 새로 뽑으려면 --replace")
    cfg = sample.check_config(layout.read_json(path(work, "config")) or {})
    key = sample.draw(layout.read_jsonl(pp), layout.read_jsonl(vp), cfg)
    key["verdicts_sha"], key["population_sha"] = _sha(vp), _sha(pp)
    for k in ("precision", "result", "summary", "summary_txt"):
        if path(work, k).exists():
            path(work, k).unlink()
    layout.write_json(path(work, "key"), key)
    n = sheets.write(path(work, "recall"), sample.RECALL_COLUMNS, [e["row"] for e in key["recall"]], RECALL_NOTES)
    return {"ok": True, "recall_sheet": str(path(work, "recall")), "recall_items": n,
            "precision_items": len(key["precision"]), "strata": key["strata"], "counts": key["counts"],
            "next": "재현율 답안지를 채운 뒤 engine pilot precision"}


def _key(work) -> dict:
    key = layout.read_json(path(work, "key"))
    if not isinstance(key, dict) or key.get("format") != sample.FORMAT:
        raise PilotError("표본이 없음: engine pilot sample 먼저")
    vp, pp = _inputs(work)
    if _sha(vp) != key.get("verdicts_sha") or _sha(pp) != key.get("population_sha"):
        raise PilotError("표본을 뽑은 뒤 보고서가 바뀜(판정 기록·모집단 지문 다름). 표본을 다시 뽑음(--replace)")
    return key


def _rows(entries) -> dict:
    return {e["no"]: e["row"] for e in entries}


def precision_sheet(work, before_recall: bool = False) -> dict:
    """정밀도 답안지를 쓴다. 재현율 답이 모두 채워지기 전에는 거절한다(담당자가 도구 판정을 먼저 보지 않게)."""
    key = _key(work)
    if not before_recall:
        got = sheets.answers(path(work, "recall"), _rows(key["recall"]), {e["no"]: e["side"] for e in key["recall"]})
        empty = [no for no, a in got.items() if a["answer"] is None]
        if empty:
            raise PilotError(f"재현율 답안지에 빈 정답 {len(empty)}건(예: {', '.join(empty[:5])}). 다 채운 뒤 정밀도 답안지를 엶")
    n = sheets.write(path(work, "precision"), sample.PRECISION_COLUMNS, [e["row"] for e in key["precision"]],
                     PRECISION_NOTES)
    return {"ok": True, "precision_sheet": str(path(work, "precision")), "precision_items": n,
            "before_recall": bool(before_recall)}


def score(work) -> dict:
    key = _key(work)
    rec = sheets.answers(path(work, "recall"), _rows(key["recall"]), {e["no"]: e["side"] for e in key["recall"]})
    prec = None
    if path(work, "precision").exists():
        prec = sheets.answers(path(work, "precision"), _rows(key["precision"]))
    meta = layout.read_json(layout.path(work, "code_meta")) or {}
    result, summary = measure.score(key, layout.read_jsonl(layout.path(work, "verdicts")),
                                    layout.read_jsonl(layout.path(work, "population")), prec, rec, meta.get("stats"))
    layout.write_json(path(work, "result"), result)
    layout.write_json(path(work, "summary"), summary)
    p = path(work, "summary_txt")
    p.write_text(measure.text(summary), encoding="utf-8")
    return {"ok": True, "summary": str(path(work, "summary")), "summary_text": str(p), "result": str(path(work, "result")),
            "precision_answered": None if prec is None else summary["all"]["precision"]["answered"],
            "recall_answered": summary["all"]["recall"]["answered"],
            "note": "밖으로는 summary.json·summary.txt(집계)만 가져감. result.json·답안지·key.json은 사내에 둠"}


__all__ = ["sample_start", "precision_sheet", "score", "path", "FILES"]
