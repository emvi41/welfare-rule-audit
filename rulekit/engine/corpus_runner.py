"""코퍼스 사례 실행기(설계도 §18 M0·M1-h). 층마다 그 층의 입력을 받아 판정 목록을 돌려준다.

- `ir`: IR 묶음(`pipeline` 형식) 하나 또는 변형 목록. 결과는 결정 함수마다 판정 하나(`function` 이름으로 맞춤).
- `e2e`: 지침 문장·대역 답표·소스 조각 입력(`e2e-1`) 하나 또는 변형 목록(M3.5, `e2e.run`).
- `db`: 오라클 MCP 중계 기록(`db-case-1`, `dbsnap.run_transcript`) 또는 GitLab 트리·파일 중계(`gitlab-relay-1`) (M2).
- `code`: 연결(`code-link-1`, M3)·경로 조건과 상태 쓰기(`code-1`, M4).
- `align`: 정렬 전 묶음과 정렬 근거(`align-1`, M5, `align.run`).
- `guideline`: 문서 등록부·쪽 글·대역 판단 답(`guide-1`, M6, `guidepath.run`). 판정 끝에 `지침 장부` 한 줄.
- `report`: 보고서 입력(`stage3-1`, M7, `stage3.run`). 판정마다 보고서 판정 이름·구분 한 줄, 끝에 보고서 줄.
"""
from __future__ import annotations

from . import e2e, pipeline


class NotYet(NotImplementedError):
    pass


def run(layer: str, data):
    if layer == "ir":
        if isinstance(data, list):
            return [pipeline.run(x) for x in data]
        return pipeline.run(data)
    if layer == "e2e":
        return e2e.run(data)
    if layer == "db":
        if isinstance(data, list):
            return [[_db(x)] for x in data]
        return _db(data)
    if layer == "code" and _fmt(data) == "code-link-1":
        from .. import linker
        return linker.run_case(data)
    if layer == "code" and _fmt(data) == "code-1":
        from . import codeside
        return codeside.run(data)
    if layer == "align" and _fmt(data) == "align-1":
        from . import align
        return align.run(data)
    if layer == "report" and _fmt(data) == "stage3-1":
        from . import stage3
        return stage3.run(data)
    if layer == "guideline" and _fmt(data) == "guide-1":
        from . import guidepath
        return guidepath.run(data)
    raise NotYet(f"{layer} 층 실행기는 아직 없음")


def _fmt(data):
    first = data[0] if isinstance(data, list) and data else data
    return first.get("format") if isinstance(first, dict) else None


def _db(data):
    from .. import acquire, dbsnap
    if data.get("format") == "gitlab-relay-1":
        try:
            ver = acquire.verify_listing(data["tree"], data["root_tree_sha"], data["root_tree_sha_check"])
        except acquire.AcquireError as e:
            return {"verdict": "rejected", "subtypes": [str(e)], "warnings": []}
        ok, bad = [], []
        for f in data["files"]:
            (ok if acquire.accept(f, ver["blobs"])[0] is not None else bad).append(f["path"])
        return {"verdict": "rejected" if bad else "accepted", "warnings": [],
                "value": {"accepted": sorted(ok), "refused": sorted(bad), "dirs_rejected": sorted(r["dir"] for r in ver["rejected"])}}
    return dbsnap.run_transcript(data)


__all__ = ["run", "NotYet"]
