"""측정 틀(설계도 §10.4, §13.4, §13.5, §18 M0-c).

판정 결과를 판정 유형·하위 유형·경고별로 센다. 경고가 붙은 일치는 경고 없는 일치와 따로 센다(§10.4).
차등 시험(§13.5)은 엔진과 기준 구현의 판정 쌍을 세고, 확정 판정이 다르면 불일치로 남긴다.
"""
from collections import Counter

# 판정표(§10.0.7)의 확정 판정. 판단 불가·수동 결정·대조 밖 판정은 확정이 아니다.
CONFIRMED = frozenset({"코드 효과 없음", "겹침", "넓음", "좁음", "진입점 좁음", "일치", "상한 준수", "하한 준수",
                       "지침 조건 미정", "값 일치", "값 불일치"})
UNDECIDED = "판단 불가"
MATCH = "일치"


def summarize(results):
    """results: {"verdict", "subtype"(선택), "warnings"(선택)} 목록. 반환: 유형·하위 유형·경고별 수와 일치 구분."""
    by_verdict, by_subtype, by_warning = Counter(), Counter(), Counter()
    clean = warned = 0
    total = 0
    for r in results:
        total += 1
        v = r["verdict"]
        by_verdict[v] += 1
        if r.get("subtype"):
            by_subtype[(v, r["subtype"])] += 1
        warnings = sorted(set(r.get("warnings") or ()))
        for w in warnings:
            by_warning[w] += 1
        if v == MATCH:
            if warnings:
                warned += 1
            else:
                clean += 1
    return {"total": total, "by_verdict": dict(by_verdict), "by_subtype": {f"{v}/{s}": n for (v, s), n in by_subtype.items()},
            "by_warning": dict(by_warning), "match_clean": clean, "match_warned": warned}


def differential(pairs, allowed_subtypes=frozenset()):
    """pairs: (case_id, engine, reference) 목록. engine·reference는 {"verdict", "subtype"} 사전.

    - 같은 판정: agree
    - 엔진이 판단 불가이고 기준 구현이 확정이며 하위 유형이 허용된 근사: precision_loss
    - 그 밖(확정 판정이 다르거나, 허용되지 않은 판단 불가): mismatch
    """
    out = {"total": 0, "agree": 0, "precision_loss": 0, "mismatch": 0, "mismatches": []}
    for cid, eng, ref in pairs:
        out["total"] += 1
        if eng["verdict"] == ref["verdict"] and eng.get("subtype") == ref.get("subtype"):
            out["agree"] += 1
        elif eng["verdict"] == UNDECIDED and ref["verdict"] in CONFIRMED and eng.get("subtype") in allowed_subtypes:
            out["precision_loss"] += 1
        else:
            out["mismatch"] += 1
            out["mismatches"].append({"case": cid, "engine": eng, "reference": ref})
    return out


def unwarned_approximate_matches(results):
    """착수 조건 1(§0) 점검: 근사를 쓴 판정(`approximations`가 비지 않음)이 경고 없는 일치면 그 결과를 돌려준다."""
    bad = []
    for r in results:
        if r["verdict"] == MATCH and r.get("approximations") and not r.get("warnings"):
            bad.append(r)
    return bad
