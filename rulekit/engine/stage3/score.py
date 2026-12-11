"""판정 유형별 정밀도·재현율(설계도 §13.3, §18 M7 끝 조건).

정답표(사람이 만든 독립 정답, §13.4·M10)의 판정과 엔진 판정을 판정 이름으로 맞춘다. 판정 유형마다
- 참 양성: 정답과 엔진이 둘 다 그 유형
- 거짓 양성: 엔진은 그 유형, 정답은 다른 유형(또는 정답표에 없는 판정)
- 거짓 음성: 정답은 그 유형, 엔진은 다른 유형(또는 엔진이 내지 않은 판정)
분모가 0이면 그 비율은 없음(null)이다. 합성 코퍼스로 잰 값은 합성 근거이지 실제 정확도가 아니다(§0).
"""
from __future__ import annotations

from collections import Counter


def _rate(a, b):
    return None if b == 0 else round(a / b, 4)


def score(predicted: list, gold: list) -> dict:
    """predicted·gold: {"function", "verdict"} 목록(기록이면 겹침 순번을 붙인 `id`로 맞춘다).
    같은 이름이 둘 이상이면 오류다(정답 대조가 모호)."""
    p, g = {}, {}
    for src, dst, what in ((predicted, p, "엔진"), (gold, g, "정답")):
        for r in src:
            name = r.get("id") or r["function"]
            if name in dst:
                raise ValueError(f"{what} 판정 이름이 겹침: {name}")
            dst[name] = r["verdict"]
    tp, fp, fn = Counter(), Counter(), Counter()
    confusion = Counter()
    for name in sorted(set(p) | set(g)):
        pv, gv = p.get(name), g.get(name)
        confusion[(gv or "(정답 없음)", pv or "(판정 없음)")] += 1
        if pv is not None and pv == gv:
            tp[pv] += 1
            continue
        if pv is not None:
            fp[pv] += 1
        if gv is not None:
            fn[gv] += 1
    kinds = sorted(set(tp) | set(fp) | set(fn))
    by_kind = {k: {"tp": tp[k], "fp": fp[k], "fn": fn[k], "precision": _rate(tp[k], tp[k] + fp[k]),
                   "recall": _rate(tp[k], tp[k] + fn[k])} for k in kinds}
    return {"by_kind": by_kind, "agree": sum(tp.values()), "total": len(set(p) | set(g)),
            "missing": sorted(n for n in g if n not in p), "extra": sorted(n for n in p if n not in g),
            "confusion": [{"gold": a, "engine": b, "n": n} for (a, b), n in sorted(confusion.items()) if a != b]}


__all__ = ["score"]
