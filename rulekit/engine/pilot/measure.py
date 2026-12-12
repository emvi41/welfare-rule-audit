"""채운 답안지 → 정밀도·재현율·비율·시간(설계도 §13.3·§13.4). 결과는 둘이다.

- `result`(사내에 둠): 번호마다 도구 묶음·담당자 답·맞음 여부까지.
- `summary`(밖으로 가져가는 것): 수와 비율만. 층 이름은 S1·S2…로 바꾸고, 규칙 ID·판정 이름·인용·진입점은 넣지 않는다.
  `check_export`가 허용된 글(답·묶음·보고서 구분 이름, 층 별칭, 영문 칸 이름) 밖의 글이 있으면 거절한다.

정밀도: 도구 판정 표본에서, 담당자 답이 도구 묶음과 같은 비율(구분별·묶음별·결함 판정만). 판단 불가·그 밖은
맞출 수 없어 빼고 담당자 답의 분포만 센다. 재현율: 재현율 표본에서, 담당자 답별로 도구가 같은 묶음을 낸 비율과
결함 재현율(담당자가 결함이라 한 것 중 도구가 결함·후보를 낸 비율). 구간은 윌슨 95%. 모름·빈 답은 비율에서 뺀다.
판정 전체(표본 아님)에서 판단 불가·준수·미정 비율과, 모집단 항목 중 판정에 들지 않은 비율(판정 없음)을 함께 낸다.
"""
from __future__ import annotations

import re
from collections import Counter

from ..stage3 import base as sb
from ..stage3 import score as sc
from .base import (A_UNSURE, ANSWERS, DEFECT_ANSWERS, DEFECT_TOOL, G_NONE, G_UNKNOWN, GROUPS, UNMATCHABLE,
                   PilotError, as_answer, first, group, rate, same)
from .population import stratum_of
from .sample import record_rules, record_stratum, rule_strata

SUMMARY = "pilot-summary-1"
CODE_STATS = ("entries", "trails", "effects", "variants", "truncated", "context_unknown", "unresolved_writes",
              "reads_unmodeled", "loop_approx")


def tool_groups(records: list) -> dict:
    """규칙 ID → 그 규칙이 든 판정들의 묶음 집합."""
    out: dict = {}
    for r in records:
        g = group(r.get("category"))
        for x in record_rules(r):
            out.setdefault(x, set()).add(g)
    return out


def _mins(rows) -> dict:
    ms = [x["minutes"] for x in rows if x.get("minutes") is not None]
    return {"items": len(rows), "timed": len(ms), "minutes": round(sum(ms), 1),
            "per_item": round(sum(ms) / len(ms), 2) if ms else None}


def _precision(rows: list) -> dict:
    ans = [x for x in rows if x["answer"] not in (None, A_UNSURE)]
    out = {"answered": len(ans), "unsure": sum(x["answer"] == A_UNSURE for x in rows),
           "blank": sum(x["answer"] is None for x in rows)}
    ok = [x for x in ans if x["group"] not in UNMATCHABLE]
    out["all"] = rate(sum(x["correct"] for x in ok), len(ok))
    d = [x for x in ok if x["group"] in DEFECT_TOOL]
    out["defect"] = rate(sum(x["correct"] for x in d), len(d))
    for key, f in (("by_category", "category"), ("by_group", "group")):
        c = Counter(x[f] for x in ok)
        k = Counter(x[f] for x in ok if x["correct"])
        out[key] = {v: rate(k[v], c[v]) for v in sorted(c, key=_order)}
    un: dict = {}
    for x in ans:
        if x["group"] in UNMATCHABLE:
            un.setdefault(x["group"], Counter())[x["answer"]] += 1
    out["unmatched_answers"] = {g: dict(c) for g, c in un.items()}
    return out


def _recall(rows: list) -> dict:
    ans = [x for x in rows if x["answer"] not in (None, A_UNSURE)]
    out = {"answered": len(ans), "unsure": sum(x["answer"] == A_UNSURE for x in rows),
           "blank": sum(x["answer"] is None for x in rows)}
    c = Counter(x["answer"] for x in ans)
    k = Counter(x["answer"] for x in ans if x["hit"])
    out["by_answer"] = {a: rate(k[a], c[a]) for a in ANSWERS if c[a]}
    d = [x for x in ans if x["answer"] in DEFECT_ANSWERS]
    out["defect"] = rate(sum(x["group"] in DEFECT_TOOL for x in d), len(d))
    out["by_side"] = {s: rate(sum(x["hit"] for x in ans if x["side"] == s), sum(x["side"] == s for x in ans))
                      for s in ("guide", "code")}
    out["tool_none"] = sum(x["group"] == G_NONE for x in ans)
    out["tool_unknown"] = sum(x["group"] == G_UNKNOWN for x in ans)
    s = sc.score([{"id": x["no"], "verdict": as_answer(x["group"])} for x in ans],
                 [{"id": x["no"], "verdict": x["answer"]} for x in ans])
    out["agree"] = rate(s["agree"], len(ans))
    out["confusion"] = s["confusion"]
    return out


def _order(v):
    return (sb.CATEGORIES.index(v) if v in sb.CATEGORIES else len(sb.CATEGORIES),
            GROUPS.index(v) if v in GROUPS else len(GROUPS), v)


def score(key: dict, records: list, pop: list, prec_ans: dict | None, rec_ans: dict | None,
          code_stats: dict | None = None) -> tuple[dict, dict]:
    """key: 표본 열쇠(`sample.draw`), records: 지금 판정 기록, pop: 모집단, *_ans: 번호 → 답(`sheets.answers`).
    돌려줌: (result, summary)."""
    strata_cfg = key["config"]["strata"]
    names = key["strata"]
    by_id = {r["id"]: r for r in records}
    tg = tool_groups(records)
    prows, rrows = [], []
    for e in key["precision"] if prec_ans is not None else ():
        r = by_id.get(e["record"])
        if r is None:
            raise PilotError(f"{e['no']}: 표본의 판정이 지금 판정 기록에 없음(보고서를 다시 만들었으면 표본을 다시 뽑음)")
        a = prec_ans[e["no"]]
        g = group(r.get("category"))
        prows.append({"no": e["no"], "stratum": e["stratum"], "category": r.get("category"), "group": g,
                      "answer": a["answer"], "minutes": a["minutes"],
                      "correct": a["answer"] not in (None, A_UNSURE) and same(g, a["answer"])})
    for e in key["recall"] if rec_ans is not None else ():
        a = rec_ans[e["no"]]
        g = first(set().union(*(tg.get(x, set()) for x in e["rules"])) if e["rules"] else ())
        rrows.append({"no": e["no"], "stratum": e["stratum"], "side": e["side"], "group": g,
                      "answer": a["answer"], "minutes": a["minutes"],
                      "hit": a["answer"] not in (None, A_UNSURE) and same(g, a["answer"])})
    by_rule = rule_strata(pop, strata_cfg)
    whole = [{"verdicts": 0, "unknown": 0, "bound": 0, "guide_items": 0, "guide_none": 0, "code_items": 0,
              "code_none": 0} for _ in names]
    for r in records:
        s, _ = record_stratum(r, by_rule)
        if s is None:
            continue
        w = whole[s]
        w["verdicts"] += 1
        w["unknown"] += r.get("category") == sb.C_UNKNOWN
        w["bound"] += r.get("category") == sb.C_BOUND
    targets = set(key["config"]["targets"])
    for it in pop:
        if it["side"] == "guide" and it.get("target") not in targets:
            continue
        s = stratum_of(it, strata_cfg)
        if s is None:
            continue
        side = it["side"]
        whole[s][f"{side}_items"] += 1
        whole[s][f"{side}_none"] += not any(tg.get(x) for x in it["rules"])

    def block(i=None):
        pr = [x for x in prows if i is None or x["stratum"] == i]
        rr = [x for x in rrows if i is None or x["stratum"] == i]
        ws = whole if i is None else [whole[i]]
        w = {k: sum(x[k] for x in ws) for k in whole[0]} if whole else {}
        return {"population": {k: w.get(k, 0) for k in ("verdicts", "guide_items", "code_items")},
                "whole": {"unknown_ratio": rate(w.get("unknown", 0), w.get("verdicts", 0)),
                          "bound_ratio": rate(w.get("bound", 0), w.get("verdicts", 0)),
                          "no_verdict_guide": rate(w.get("guide_none", 0), w.get("guide_items", 0)),
                          "no_verdict_code": rate(w.get("code_none", 0), w.get("code_items", 0))},
                "precision": _precision(pr) if prec_ans is not None else None,
                "recall": _recall(rr) if rec_ans is not None else None,
                "time": {"precision": _mins(pr), "recall": _mins(rr)}}

    alias = {i: f"S{i + 1}" for i in range(len(names))}
    cfg = key["config"]
    summary = {"format": SUMMARY,
               "config": {k: cfg[k] for k in ("precision_n", "recall_n", "recall_guide_share")} | {"strata": len(names)},
               "counts": {k: v for k, v in key["counts"].items()},
               "strata": {alias[i]: block(i) for i in range(len(names))}, "all": block(),
               "code_stats": {k: (code_stats or {}).get(k) for k in CODE_STATS if (code_stats or {}).get(k) is not None},
               "limits": ["pooled_rates_unweighted"]}
    cs = summary["code_stats"]
    if cs.get("entries"):
        summary["code_ratios"] = {"truncated_per_entry": rate(cs.get("truncated", 0), cs["entries"]),
                                  "context_unknown_per_entry": rate(cs.get("context_unknown", 0), cs["entries"])}
    if cs.get("effects") is not None and cs.get("unresolved_writes") is not None:
        summary.setdefault("code_ratios", {})["unresolved_write_share"] = rate(
            cs["unresolved_writes"], cs["effects"] + cs["unresolved_writes"])
    check_export(summary, set(alias.values()))
    result = {"format": "pilot-result-1", "strata": names, "aliases": {alias[i]: n for i, n in enumerate(names)},
              "precision": prows, "recall": rrows, "summary": summary}
    return result, summary


_KEY = re.compile(r"^[a-z0-9_]+$")


def check_export(obj, aliases: set) -> None:
    """밖으로 가져가는 요약에 허용된 글만 있는지. 숫자·참거짓·없음은 허용. 글은 답·묶음·보고서 구분 이름, 층 별칭,
    형식 이름, 정답표 대조의 빈 표시만. 칸 이름은 영문 소문자이거나 같은 허용 글."""
    ok = set(ANSWERS) | set(GROUPS) | set(sb.CATEGORIES) | set(aliases) | {
        SUMMARY, "(정답 없음)", "(판정 없음)", "pooled_rates_unweighted"}

    def walk(x, at):
        if x is None or isinstance(x, (bool, int, float)):
            return
        if isinstance(x, str):
            if x not in ok:
                raise PilotError(f"내보낼 요약에 허용되지 않은 글({at}): 집계만 내보냄")
            return
        if isinstance(x, dict):
            for k, v in x.items():
                if not (isinstance(k, str) and (_KEY.match(k) or k in ok)):
                    raise PilotError(f"내보낼 요약에 허용되지 않은 칸 이름({at})")
                walk(v, f"{at}.{k}")
            return
        if isinstance(x, (list, tuple)):
            for j, v in enumerate(x):
                walk(v, f"{at}[{j}]")
            return
        raise PilotError(f"내보낼 요약에 알 수 없는 값({at})")
    walk(obj, "summary")


def text(summary: dict) -> str:
    """요약을 읽기 쉬운 글로(밖으로 가져갈 때 .txt로). 요약에 있는 수만 쓴다."""
    def r(x):
        if not x or x.get("rate") is None:
            return "없음(0건)"
        lo, hi = x["ci95"]
        return f"{x['rate']:.3f} ({x['k']}/{x['n']}, 95% {lo:.3f}~{hi:.3f})"
    lines = [f"파일럿 요약 ({summary['format']})", f"층 {summary['config']['strata']}개, 층마다 정밀도 표본 "
             f"{summary['config']['precision_n']}·재현율 표본 {summary['config']['recall_n']}", ""]
    for name, b in list(summary["strata"].items()) + [("전체(층 합침, 가중 없음)", summary["all"])]:
        lines.append(f"[{name}] 판정 {b['population']['verdicts']}건, 지침 항목 {b['population']['guide_items']}, "
                     f"코드 효과 항목 {b['population']['code_items']}")
        w = b["whole"]
        lines.append(f"  판단 불가 비율 {r(w['unknown_ratio'])} / 준수·미정 비율 {r(w['bound_ratio'])}")
        lines.append(f"  판정 없음: 지침 {r(w['no_verdict_guide'])}, 코드 {r(w['no_verdict_code'])}")
        p = b["precision"]
        if p:
            lines.append(f"  정밀도(전체) {r(p['all'])} / 결함 판정 {r(p['defect'])} / 모름 {p['unsure']}·빈 답 {p['blank']}")
            for g, x in p["by_group"].items():
                lines.append(f"    {g}: {r(x)}")
        q = b["recall"]
        if q:
            lines.append(f"  결함 재현율 {r(q['defect'])} / 일치율 {r(q['agree'])} / 판정 없음 {q['tool_none']}·"
                         f"판단 불가 {q['tool_unknown']} / 모름 {q['unsure']}·빈 답 {q['blank']}")
            for a, x in q["by_answer"].items():
                lines.append(f"    담당자 {a}: {r(x)}")
        t = b["time"]
        for k, nm in (("recall", "재현율"), ("precision", "정밀도")):
            if t[k]["timed"]:
                lines.append(f"  {nm} 답 시간: {t[k]['minutes']}분({t[k]['timed']}건, 건당 {t[k]['per_item']}분)")
        lines.append("")
    if summary.get("code_ratios"):
        cr = summary["code_ratios"]
        names = {"truncated_per_entry": "진입점 중 상한으로 잘림", "context_unknown_per_entry": "진입점 중 맥락 모름",
                 "unresolved_write_share": "효과 중 못 이은 쓰기"}
        lines.append("코드 쪽 장부: " + ", ".join(f"{names.get(k, k)} {r(v)}" for k, v in cr.items()))
    return "\n".join(lines) + "\n"


__all__ = ["score", "check_export", "text", "tool_groups", "SUMMARY", "CODE_STATS"]
