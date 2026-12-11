"""One rule format for both stages, and its deterministic checks.

{
  "rule_id": "G-0001" | "C-0001",
  "stage": "guideline" | "code",
  "statement": "소득인정액이 생계급여 선정기준 이하이면 생계급여 소득 요건을 충족한다",
  "rule_type": "ELIGIBILITY", "modality": "OBLIGATION", "implementability": "SYSTEM",
  "expected_locus": ["BACKEND_LOGIC", "DB_CRITERIA_TABLE"],
  "system_boundary": {...}                       # guideline rules, see boundary.py
  "atoms": [{"subject": "STD:...", "item": "STD:...", "op": "<=",
             "value": 3044848 | null, "value_ref": {"kind": "db", "table": "...", "column": "...",
             "key": {"HOUSEHOLD_SIZE": 7}} | {"kind": "item", "item": "STD:..."},
             "unit": "원", "context": {"when": [{"item": "STD:...", "op": "=", "value": 7}]},
             "aggregate": {"fn": "sum", "over": "STD:..."}}],
  "effect": {"item": "STD:...", "value": "충족"},
  "source": {"fragments": ["p0077.003"], "quote": "..."}   # guideline
          | {"atoms": ["server/IncomeService.java:13:..."]}   # code
}
Terms are term IDs (terms.py), never free words: both stages must name the same thing the same way.
"""
from __future__ import annotations

import json
import re

from . import boundary as B, store, terms as T

RULE_TYPES = ("DEFINITION", "ELIGIBILITY", "EXCLUSION", "CALCULATION", "PARAMETER", "DEDUCTION", "CLASSIFICATION",
              "STATE_TRANSITION", "DEADLINE", "PROCEDURE", "DATA_REQUIREMENT", "VALIDATION", "NOTIFICATION",
              "EXCEPTION", "TRANSITIONAL", "AUTHORITY")
MODALITIES = ("OBLIGATION", "PERMISSION", "PROHIBITION", "CONSTITUTIVE")
IMPLEMENTABILITY = ("SYSTEM", "PARTIAL_SYSTEM", "MANUAL", "EXTERNAL_SYSTEM", "UNKNOWN")
LOCI = ("UI_VALIDATION", "UI_DISPLAY", "BACKEND_LOGIC", "SQL", "DB_CRITERIA_TABLE", "COMMON_CODE", "PLSQL", "BATCH",
        "EXTERNAL_INTERFACE", "REPORT_FORM", "NONE")
OPS = ("=", "!=", "<", "<=", ">", ">=", "in", "not_in", "between", "exists", "not_exists", "transition", "assign")
UNITS = ("원", "천원", "만원", "비율", "%", "세", "일", "개월", "년", "명", "회", "건", "가구", "코드", "날짜", "")
AGG = ("sum", "count", "exists", "max", "min")


def fingerprint(rule: dict, ledger_by_id: dict | None = None) -> str:
    """Stable while the meaning and the source text stay the same: carries human confirmations forward."""
    src = rule.get("source") or {}
    if rule.get("stage") == "guideline" and ledger_by_id:
        basis = [ledger_by_id[f]["fingerprint"] for f in src.get("fragments", []) if f in ledger_by_id]
    else:
        basis = sorted(src.get("atoms", []))
    body = {"stage": rule.get("stage"), "basis": basis, "atoms": rule.get("atoms"), "effect": rule.get("effect")}
    return store.fingerprint(json.dumps(body, ensure_ascii=False, sort_keys=True), 20)


def check(rule: dict, *, dictionary: T.Dictionary, fragments: dict, atom_ids: set, cfg: dict) -> list[str]:
    p = []
    rid = rule.get("rule_id")
    if not rid or not isinstance(rid, str):
        p.append("rule_id가 없습니다")
    stage = rule.get("stage")
    if stage not in ("guideline", "code"):
        return p + [f"stage가 guideline/code가 아닙니다: {stage}"]
    if not (rule.get("statement") or "").strip():
        p.append("statement가 없습니다")
    if rule.get("rule_type") not in RULE_TYPES:
        p.append(f"rule_type이 잘못됨: {rule.get('rule_type')}")
    if stage == "guideline":
        if rule.get("modality") not in MODALITIES:
            p.append(f"modality가 잘못됨: {rule.get('modality')}")
        if rule.get("implementability") not in IMPLEMENTABILITY:
            p.append(f"implementability가 잘못됨: {rule.get('implementability')}")
        loci = rule.get("expected_locus")
        if not isinstance(loci, list) or not loci or any(x not in LOCI for x in loci):
            p.append(f"expected_locus는 {LOCI} 중 하나 이상의 목록이어야 합니다")
        p += B.check_rule(rule, fragments, cfg)
        src = rule.get("source") or {}
        fr = src.get("fragments") or []
        if not fr:
            p.append("source.fragments가 없습니다")
        missing = [f for f in fr if f not in fragments]
        if missing:
            p.append(f"장부에 없는 조각: {missing}")
        quote = src.get("quote") or ""
        if not quote:
            p.append("source.quote가 없습니다")
        elif not missing:
            whole = re.sub(r"\s+", "", "".join(fragments[f]["text"] for f in fr))
            if re.sub(r"\s+", "", quote) not in whole:
                p.append("source.quote가 원문 조각에 없습니다")
    else:
        src = rule.get("source") or {}
        at = src.get("atoms") or []
        if not at:
            p.append("source.atoms가 없습니다")
        missing = [a for a in at if a not in atom_ids]
        if missing:
            p.append(f"원자 장부에 없는 원자: {missing[:5]}")
    atoms = rule.get("atoms")
    if not isinstance(atoms, list) or not atoms:
        p.append("atoms가 없습니다")
        atoms = []
    for i, a in enumerate(atoms):
        if a.get("op") not in OPS:
            p.append(f"atoms[{i}].op가 잘못됨: {a.get('op')}")
        if a.get("unit", "") not in UNITS:
            p.append(f"atoms[{i}].unit이 잘못됨: {a.get('unit')}")
        if "value" not in a and "value_ref" not in a and a.get("op") not in ("exists", "not_exists"):
            p.append(f"atoms[{i}]에 value 또는 value_ref가 필요합니다")
        ref = a.get("value_ref")
        if ref is not None:
            if ref.get("kind") == "db" and not (ref.get("table") and ref.get("column")):
                p.append(f"atoms[{i}].value_ref(db)에 table·column이 필요합니다")
            if ref.get("kind") == "item" and not ref.get("item"):
                p.append(f"atoms[{i}].value_ref(item)에 item이 필요합니다")
        agg = a.get("aggregate")
        if agg is not None and (agg.get("fn") not in AGG or not agg.get("over")):
            p.append(f"atoms[{i}].aggregate는 fn {AGG}와 over가 필요합니다")
        for w in (a.get("context") or {}).get("when", []) or []:
            if not isinstance(w, dict) or not w.get("item"):
                p.append(f"atoms[{i}].context.when 항목에 item이 필요합니다")
    return p


def check_all(work) -> dict:
    d = T.Dictionary.load(work)
    led = store.read_json(store.path(work, "guideline_ledger"), {"fragments": []})
    fragments = {f["id"]: f for f in led.get("fragments", [])}
    atom_ids = {a["id"] for a in store.read_jsonl(store.path(work, "code_atoms"))}
    cfg = B.load_config(work)
    g = store.read_jsonl(store.path(work, "guideline_rules"))
    c = store.read_jsonl(store.path(work, "code_rules"))
    problems, ids = [], {}
    for r in g + c:
        for msg in check(r, dictionary=d, fragments=fragments, atom_ids=atom_ids, cfg=cfg):
            problems.append({"rule_id": r.get("rule_id"), "problem": msg})
        rid = r.get("rule_id")
        if rid in ids:
            problems.append({"rule_id": rid, "problem": "같은 rule_id가 두 번 있습니다"})
        ids[rid] = r
    term_result = T.check_rules(d, g + c)
    return {"ok": not problems and term_result["ok"], "guideline_rules": len(g), "code_rules": len(c),
            "problems": problems, "terms": term_result}
