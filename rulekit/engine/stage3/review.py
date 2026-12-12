"""판정 지문과 사람 확인의 이월(설계도 §10.2 3-10, §12.3).

- 지문: 판정 이름·판정·하위 유형·증명/표본·반례·진입점 판정과, 그 판정에 든 지침·코드 규칙의 **내용**(규칙 ID 빼고)의
  해시다. 규칙 번호는 실행마다 바뀔 수 있으므로 넣지 않는다. 판정이나 그 근거 규칙이 한 글자라도 바뀌면 지문이 바뀐다.
- 이월: 이전 실행의 확인 기록 중 지문이 같은 것을 그 판정에 다시 붙인다(`review`). 이름은 같은데 지문이 다르면
  "판정 바뀜: 다시 확인"으로 이전 결정을 보이기만 한다(`review_stale`, 확인으로 세지 않음). 판정이 사라진 확인은
  모형의 `reviews.orphaned`에 남긴다(조용히 버리지 않음).
- 확인 기록은 사람이 명령줄에서만 쓴다(§11.2 사람 전용 도구). 이 모듈은 읽고 붙이기만 한다.
"""
from __future__ import annotations

import hashlib

from ..ir import canon_json

DECISIONS = ("확인", "기각", "보류")
_VERDICT_KEYS = ("function", "verdict", "subtypes", "proof", "counterexamples", "entries", "excluded")


def _content_json(rule) -> str:
    """규칙 내용(ID 뺀 원래 사전)의 표준 JSON. IR 규칙은 읽을 때 둔 것(`Rule.content_json`), 사전은 그 자리에서."""
    if hasattr(rule, "content_json"):
        return rule.content_json
    return canon_json({k: v for k, v in (rule or {}).items() if k != "id"})


def fingerprint(rec: dict, members: dict, rules: dict) -> str:
    """판정 기록 한 건의 지문(판정 + 근거 규칙 내용)."""
    m = members.get(rec["function"]) or {}
    body = {k: rec.get(k) for k in _VERDICT_KEYS if rec.get(k) not in (None, [], {})}
    for side in ("guide", "code"):
        body[side] = sorted(_content_json(rules[x]) for x in m.get(side) or () if x in rules)
    return "v1:" + hashlib.sha256(canon_json(body).encode("utf-8")).hexdigest()[:32]


def attach(recs: list, members: dict, rules: dict, reviews: list) -> dict:
    """기록마다 지문(`fp`)을 달고 이전 확인을 이월한다. 돌려줌: 확인 요약(모형 `reviews`)."""
    latest: dict = {}
    for rv in reviews or ():                      # 같은 지문의 확인은 나중 것이 앞선 것을 대신한다
        latest[rv["fp"]] = rv
    by_name: dict = {}
    for rv in latest.values():
        by_name.setdefault(rv.get("function"), []).append(rv)
    used = set()
    n_carried = n_stale = 0
    for r in recs:
        r["fp"] = fingerprint(r, members, rules)
        rv = latest.get(r["fp"])
        if rv is not None:
            r["review"] = {k: rv.get(k) for k in ("decision", "by", "at", "note") if rv.get(k) is not None}
            used.add(rv["fp"])
            n_carried += 1
            continue
        old = [x for x in by_name.get(r["function"]) or () if x["fp"] not in used]
        if old:
            o = old[-1]
            r["review_stale"] = {"decision": o.get("decision"), "by": o.get("by"), "at": o.get("at"),
                                 "old_verdict": o.get("verdict"), "reason": "판정이나 근거 규칙이 바뀜: 다시 확인"}
            used.add(o["fp"])
            n_stale += 1
    orphaned = [{"function": rv.get("function"), "decision": rv.get("decision"), "fp": rv["fp"]}
                for rv in latest.values() if rv["fp"] not in used]
    return {"carried": n_carried, "stale": n_stale, "pending": sum(1 for r in recs if "review" not in r),
            "orphaned": orphaned}


def entry(rec: dict, decision: str, by: str, at: str, note: str = "") -> dict:
    """확인 기록 한 줄(사람 명령이 씀)."""
    if decision not in DECISIONS:
        raise ValueError(f"결정은 {', '.join(DECISIONS)} 중 하나")
    if not by:
        raise ValueError("확인한 사람(by)이 필요함")
    d = {"fp": rec["fp"], "function": rec["function"], "verdict": rec.get("verdict"), "decision": decision,
         "by": by, "at": at}
    if note:
        d["note"] = note
    return d


__all__ = ["fingerprint", "attach", "entry", "DECISIONS"]
