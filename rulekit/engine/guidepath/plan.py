"""묶음 계획(설계도 §8.2 단위 정의, 1-4·1-6·1-7). Qwen Code 스킬이 이 계획대로 묻고 답 파일을 쓴다.

- 선별 묶음: 표지가 0개인 조각만, 설정 `screen_batch`(기본 20)개씩.
- 1회차 묶음: 채우기 대상 조각을 문서 순서로 `batch`(기본 5)개·`batch_chars`(기본 1,500자) 이하로.
- 2회차 묶음: 위험 표지 조각만, 거꾸로 된 순서로 `batch2`(기본 batch-1, 최소 1)개씩(다른 묶음 구성과 순서).
  지시문도 다르다(`fill-2`: 역할·대상을 먼저 묻는 형식).
"""
from __future__ import annotations

DEFAULTS = {"batch": 5, "batch_chars": 1500, "screen_batch": 20}


def _chunks(frags, n, chars=None):
    out, cur, size = [], [], 0
    for f in frags:
        ln = len(f.quote())
        if cur and (len(cur) >= n or (chars and size + ln > chars)):
            out.append(cur)
            cur, size = [], 0
        cur.append(f)
        size += ln
    if cur:
        out.append(cur)
    return out


def make(frags, cfg: dict | None = None) -> dict:
    c = dict(DEFAULTS, **{k: v for k, v in (cfg or {}).items() if k in ("batch", "batch_chars", "screen_batch", "batch2")})
    b2 = c.get("batch2") or max(1, c["batch"] - 1)
    live = [f for f in frags if f.status != "뺌" and f.table is None]
    screen = [f for f in live if not f.fill]
    fill1 = [f for f in live if f.fill]
    fill2 = [f for f in reversed(live) if f.risk]
    return {"screen": [[f.seq for f in b] for b in _chunks(screen, c["screen_batch"])],
            "fill-1": [[f.seq for f in b] for b in _chunks(fill1, c["batch"], c["batch_chars"])],
            "fill-2": [[f.seq for f in b] for b in _chunks(fill2, b2, c["batch_chars"])]}


__all__ = ["make", "DEFAULTS"]
