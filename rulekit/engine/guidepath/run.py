"""지침 → IR 처리 순서(설계도 §8.2 1-1~1-12)를 묶어 돌린다.

입력(`guide-1`):
- `documents`: [{id, kind, priority, effective, pages:[{page, text, unsure_numbers?, _table_lines?}] 또는 text}]
  (`pages`는 `rulekit.guideline.load_document`가 읽은 쪽 목록과 같은 모양)
- `glossary`: 용어 사전(id, domain, codes, meanings, default_subject …)
- `profile`: {guide_markers?, batch?, batch_chars?, screen_batch?, batch2?, number_conf_min?}
- `answers`: 판단 답(`oracle.Answers`)
- `confirmations`: 사람 확인 [{fragment|fid, kind: review(round 필수)|number|closed_group(label)}, {kind: table, table}]
- `code`(선택): {rules, terms?, pairs?, config?, checks?} — 있으면 지침 규칙과 함께 판정 엔진(`pipeline`)에 넣는다

결과(`build`): 규칙·용어·조각 장부·합침·모순 후보·규칙군·묶음 계획. `run`은 판정 목록 끝에 장부 요약을 붙인다.
"""
from __future__ import annotations

import copy

from .. import pipeline
from ..ir import IRError, TermDef
from . import plan as planmod
from . import tables
from .base import (FORMAT, GuideError, S_CLOSED, S_DRAFTED, S_GUIDE, S_HUMAN, S_OPEN, S_REF, S_VALIDATED,
                   CLOSED, C_GUIDE, C_REF, norm)
from .check import Terms, _ir_term, compare_rounds, validate
from .link import World
from .markers import MarkerSet
from .merge import groups as rule_groups, merge
from .oracle import Answers
from .segment import fragments as segment


def _conf_of(confs, fr, kind):
    out = []
    for c in confs:
        if c.get("kind") != kind:
            continue
        if (c.get("fid") and c["fid"] == fr.id) or (c.get("fragment") is not None and norm(c["fragment"]) == fr.quote()):
            out.append(c)
    return out


def _fill(fr, answers, terms, ms, confs, built):
    """1-6·1-7·1-8: 조각 하나를 채우고 검증하고 두 회차를 비교한다."""
    numbers_ok = bool(_conf_of(confs, fr, "number"))
    got = {}
    for rnd in ((1, 2) if fr.risk else (1,)):
        a = answers.fill(fr, rnd)
        if a is None:
            continue
        rules = copy.deepcopy(a.get("rules") or [])
        tbad = tables.attach(rules, built)
        got[rnd] = (rules, a.get("temp_terms") or [],
                    tbad + validate(fr.text, fr.markers, rules, a.get("temp_terms") or [], a.get("closed") or [],
                                    terms, ms, numbers_ok, fr.unsure))
    fr.rounds = {k: v[0] for k, v in got.items()}
    review = _conf_of(confs, fr, "review")
    if review:
        rnd = review[-1].get("round")
        if rnd not in got:
            raise GuideError(f"{fr.seq}: 사람 확인이 고른 회차 {rnd!r}의 답이 없음")
        fr.human = True
        fr.status = S_VALIDATED
        return got[rnd][0], got[rnd][1]
    if 1 not in got:
        fr.status, fr.reasons = S_OPEN, ["1회차 답 없음"]
        return None, None
    r1, t1, bad1 = got[1]
    if bad1:
        fr.status, fr.reasons = S_HUMAN, [f"1회차: {x}" for x in bad1]
        return None, None
    if fr.risk:
        if 2 not in got:
            fr.status, fr.reasons = S_DRAFTED, ["2회차 답 없음"]
            return None, None
        r2, t2, bad2 = got[2]
        if bad2:
            fr.status, fr.reasons = S_HUMAN, [f"2회차: {x}" for x in bad2]
            return None, None
        diffs = compare_rounds(r1, r2, terms, t1, t2)
        if diffs:
            fr.status, fr.reasons = S_HUMAN, [f"두 회차 다름: {x}" for x in diffs]
            return None, None
    fr.status = S_VALIDATED
    return r1, t1


def _stamp(fr, rules, tag=""):
    out = []
    for k, r in enumerate(rules, 1):
        d = copy.deepcopy(r)
        d["id"] = f"{fr.seq}.r{k}{tag}"
        d["side"] = "guide"
        d["evidence"] = {"doc": fr.doc, "fragment": fr.id, "seq": fr.seq, "page": fr.page, "quote": fr.quote()}
        if d.get("closed_group") not in (None, False):
            d["closed_group"] = f"{fr.seq}:{d['closed_group']}"
        out.append(d)
    return out


def build(data: dict) -> dict:
    if not isinstance(data, dict) or data.get("format") != FORMAT:
        raise GuideError(f"형식이 {FORMAT}이 아님")
    docs = data.get("documents") or []
    if not docs:
        raise GuideError("documents가 비었음")
    reg = {}
    for d in docs:
        if d.get("id") in reg:
            raise GuideError(f"문서 ID {d.get('id')}가 겹침")
        reg[d["id"]] = d
    terms = Terms(data.get("glossary") or [])
    profile = data.get("profile") or {}
    ms = MarkerSet(profile.get("guide_markers"))
    answers = Answers(data.get("answers"))
    confs = data.get("confirmations") or []
    frags = [f for d in docs for f in segment(d, ms)]
    live = [f for f in frags if f.status != "뺌"]

    # 1-5 표 → 값 표
    built = {}
    cmin = tables.conf_min(profile)
    tanswers = {a.get("table"): a for a in answers.tables}
    for d in docs:
        for tid, (page, grid) in tables.table_ids(d).items():
            if tid not in tanswers:
                built[tid] = {"table": None, "reasons": ["표 답 없음"], "unsure": [], "confirmed": False}
                continue
            tbl, why, unsure = tables.build(tid, page, grid, tanswers.pop(tid), terms, cmin)
            built[tid] = {"table": tbl, "reasons": why, "unsure": unsure,
                          "confirmed": any(c.get("kind") == "table" and c.get("table") == tid for c in confs)}
    if tanswers:
        raise GuideError(f"표 답의 표가 문서에 없음: {sorted(map(str, tanswers))}")

    # 1-4 선별, 1-6~1-8 채우기·검증·비교
    chosen, temp_terms, round2 = {}, {}, {}
    for fr in live:
        if fr.table is not None:
            tid = f"{fr.doc}#p{fr.page}.t{fr.table + 1}"
            b = built.get(tid)
            fr.klass = "값 표"
            if b is None or b["table"] is None:
                fr.status = S_OPEN if b is None or b["reasons"] == ["표 답 없음"] else S_HUMAN
                fr.reasons = [f"값 표 {tid}: {x}" for x in (b["reasons"] if b else ["표 격자 없음"])]
            elif b["unsure"] and not b["confirmed"]:
                fr.status, fr.reasons = S_HUMAN, [f"값 표 {tid}: 숫자 신뢰도 낮음({', '.join(b['unsure'])})"]
            else:
                fr.status = S_CLOSED
            continue
        if not fr.fill:
            cls = answers.select(fr)
            fr.klass = cls
            if cls is None:
                fr.status, fr.reasons = S_OPEN, ["선별 답 없음"]
                continue
            if cls == C_GUIDE:
                fr.status = S_GUIDE
                continue
            if cls == C_REF:
                fr.status = S_REF
                continue
        rules, temps = _fill(fr, answers, terms, ms, confs, built)
        if rules is None:
            continue
        chosen[fr.seq] = _stamp(fr, rules)
        for t in temps:
            temp_terms[t["id"]] = t
        if fr.risk and not fr.human and 2 in fr.rounds:
            round2[fr.seq] = _stamp(fr, fr.rounds[2], "~2")
    unused = answers.unused_fill()
    if unused:
        raise GuideError(f"채우기 답의 조각이 지침에 없음: {unused}")

    tdefs = {k: TermDef.from_dict(_ir_term(e)) for k, e in terms.entries.items()}
    for t in temp_terms.values():
        tdefs[t["id"]] = TermDef.from_dict(_ir_term(t))
    confirmed_groups = sorted({f"{fr.seq}:{c.get('label')}" for fr in live for c in _conf_of(confs, fr, "closed_group")})

    # 1-9·1-9b·연결 검증. 사람 확인으로 빠진 조각의 규칙을 가리키는 연결이 생기면 그 조각도 빠진다(고정점까지).
    while True:
        frs = [fr for fr in live if fr.seq in chosen]
        w1 = World(frs, copy.deepcopy(chosen), reg, tdefs, answers, 1)
        w1.apply()
        rules2 = {s: (round2[s] if s in round2 else copy.deepcopy(chosen[s])) for s in chosen}
        w2 = World(frs, rules2, reg, tdefs, answers, 2)
        w2.apply()
        w1.validate(set(confirmed_groups))
        bad = dict(w1.reasons)
        for fr in frs:
            if fr.seq in round2 and w1.shape(fr.seq) != w2.shape(fr.seq):
                bad.setdefault(fr.seq, []).append("두 회차 연결 다름")
        if not bad:
            break
        for seq, rs in bad.items():
            fr = next(f for f in live if f.seq == seq)
            fr.status, fr.reasons = S_HUMAN, sorted(set(rs))
            chosen.pop(seq, None)
    final = [r for fr in frs for r in w1.rules_of[fr.seq]]

    # 1-10 통합, 1-11 규칙군
    merged_rules, merges = merge(final, tdefs)
    seq_outline = {fr.seq: fr.outline for fr in live}
    for fr in frs:
        fr.rules = [r for r in w1.rules_of[fr.seq]]
        fr.status = S_CLOSED
    out_terms = terms.ir_terms(temp_terms.values())
    return {"rules": merged_rules, "terms": out_terms, "fragments": frags, "merges": merges,
            "contradictions": w1.contradictions, "groups": rule_groups(merged_rules, seq_outline),
            "confirmed_groups": confirmed_groups, "plan": planmod.make(frags, profile),
            "tables": {k: v["table"] for k, v in built.items() if v["table"] is not None}}


# ---------------------------------------------------------------- 결과 요약과 판정

def _summary(r: dict) -> str:
    effs = ",".join(f"{e.get('term')}={e.get('value', e.get('to'))}" for e in r.get("then") or ())
    s = f"{r['role']} {effs}"
    if r.get("exception_of"):
        s += " 예외:" + ",".join(r["exception_of"])
    if r.get("overrides"):
        s += " 대체:" + ",".join(r["overrides"])
    if r.get("depends_on"):
        s += f" 기댐:{r['depends_on'].get('term')}"
    if r.get("closed_group"):
        s += f" 닫힌묶음:{r['closed_group']}"
    if r.get("independent"):
        s += " 독립"
    tgt = (r.get("target") or {}).get("value")
    if tgt and tgt != "SYSTEM":
        s += f" 대상:{tgt}"
    return s


def ledger_entry(res: dict) -> dict:
    frs = [f for f in res["fragments"] if f.status != "뺌"]
    closed = [f for f in frs if f.status in CLOSED]
    by_seq: dict = {}
    for r in res["rules"]:
        by_seq.setdefault(r["evidence"]["seq"], []).append(f"{r['id']} {_summary(r)}")
    value = {"닫힘": f"{len(closed)}/{len(frs)}", "상태": {f.seq: f.status for f in frs},
             "규칙": {k: sorted(v) for k, v in sorted(by_seq.items())}}
    human = {f.seq: f.reasons for f in frs if f.reasons}
    if human:
        value["사유"] = human
    if res["merges"]:
        value["합침"] = res["merges"]
    if res["contradictions"]:
        value["모순 후보"] = res["contradictions"]
    dropped = len(res["fragments"]) - len(frs)
    if dropped:
        value["뺌"] = dropped
    return {"function": "지침 장부", "verdict": "닫힘" if len(closed) == len(frs) else "열림", "subtypes": [],
            "warnings": [], "value": value}


def bundle(res: dict, code: dict) -> dict:
    terms = {t["id"]: t for t in res["terms"]}
    for t in code.get("terms") or ():
        terms.setdefault(t["id"], t)
    cfg = dict(code.get("config") or {})
    if res["confirmed_groups"]:
        cfg["confirmed_groups"] = sorted(set(cfg.get("confirmed_groups") or []) | set(res["confirmed_groups"]))
    b = {"format": "ir-case-1", "terms": sorted(terms.values(), key=lambda t: t["id"]),
         "rules": res["rules"] + list(code.get("rules") or ()), "pairs": list(code.get("pairs") or ())}
    if cfg:
        b["config"] = cfg
    if code.get("checks"):
        b["checks"] = code["checks"]
    return b


def run(data):
    if isinstance(data, list):
        return [run(x) for x in data]
    res = build(data)
    out = []
    if data.get("code"):
        try:
            out = pipeline.run(bundle(res, data["code"]))
        except IRError as e:
            raise GuideError(f"판정 묶음: {e}") from None
    return list(out) + [ledger_entry(res)]


__all__ = ["build", "run", "bundle", "ledger_entry"]
