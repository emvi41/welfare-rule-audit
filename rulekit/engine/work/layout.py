"""엔진 작업 폴더 경로(작업 폴더 아래 `engine/`). 기존 작업 폴더 경로(`rulekit.store.LAYOUT`)와 겹치지 않는다."""
from __future__ import annotations

import json
import os
from pathlib import Path

LAYOUT = {
    "input": "engine/input.json",                 # 3단계 입력(stage3-1): guide·code·align 등
    "code_store": "engine/code/stream.sqlite",    # 코드 규칙 저장소(진입점 묶음, 이어 하기)
    "code_meta": "engine/code/meta.json",         # 코드 규칙 수·통계·지문
    "model": "engine/report/model.json",          # 보고서 모형
    "verdicts": "engine/report/verdicts.jsonl",   # 판정 기록(지문 포함)
    "population": "engine/report/population.jsonl",  # 파일럿 재현율 모집단(판정에 든 규칙 전체, M10)
    "html": "engine/report/index.html",
    "reviews": "engine/reviews.jsonl",            # 사람 확인(판정 지문으로 이월)
    "qwen": "engine/qwen",                         # Qwen 요청·답·임시 파일
}


def path(work, key: str) -> Path:
    return Path(work) / LAYOUT[key]


def read_json(p, default=None):
    p = Path(p)
    if not p.exists():
        return default
    return json.loads(p.read_text(encoding="utf-8-sig"))


def write_json(p, obj) -> None:
    p = Path(p)
    p.parent.mkdir(parents=True, exist_ok=True)
    tmp = p.with_name(p.name + ".tmp")
    tmp.write_text(json.dumps(obj, ensure_ascii=False, indent=1, default=_default), encoding="utf-8")
    os.replace(tmp, p)


def read_jsonl(p) -> list:
    p = Path(p)
    if not p.exists():
        return []
    return [json.loads(x) for x in p.read_text(encoding="utf-8-sig").splitlines() if x.strip()]


def write_jsonl(p, rows) -> int:
    p = Path(p)
    p.parent.mkdir(parents=True, exist_ok=True)
    tmp = p.with_name(p.name + ".tmp")
    n = 0
    with open(tmp, "w", encoding="utf-8") as f:
        for r in rows:
            f.write(json.dumps(r, ensure_ascii=False, default=_default) + "\n")
            n += 1
    os.replace(tmp, p)
    return n


def append_jsonl(p, row) -> None:
    p = Path(p)
    p.parent.mkdir(parents=True, exist_ok=True)
    with open(p, "a", encoding="utf-8") as f:
        f.write(json.dumps(row, ensure_ascii=False, default=_default) + "\n")


def _default(o):
    from ..ir import _json_default
    return _json_default(o)
