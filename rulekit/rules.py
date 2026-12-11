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

value_ref also takes "multiplier" (db or item: '기준중위소득의 30%' = {"kind": "item", "item": "STD:..",
"multiplier": 0.3}) and {"kind": "expr", "expr": "STD:A * 0.3 + 1000"} (term IDs, numbers, + - * / ( )).

Design report §8 fields and where they are here:
  condition -> atoms (+ context.when, aggregate); parameters -> value / value_ref (db rows come from the
  snapshot with their query date); formula -> value_ref kind expr; evidence -> source (+ ledger page/fragment);
  terms -> the term dictionary (terms.py), referenced by ID; scope_searched -> written by compare on every
  '미구현 후보'; confidence/status/review -> human confirmations by fingerprint (compare).
  Optional and checked when present: aspect (22 codes), exceptions (rule IDs that exist), timing
  {basis: term ID, from, until, deadline}. side is stage.
"""
from __future__ import annotations

import json
import re
from fractions import Fraction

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
# standard business aspects (welfare-guideline-code-audit config/standard/aspects.yaml, 22 codes)
ASPECTS = ("OVR", "DEF", "ORG", "TGT", "ELG", "INC", "EXC", "BEN", "ADJ", "APP", "INV", "DEC", "APL", "PAY", "MNT",
           "SUS", "TRM", "RCV", "DOC", "SYS", "TRN", "OTH")


def fingerprint(rule: dict, ledger_by_id: dict | None = None) -> str:
    """Stable while the meaning and the source text stay the same: carries human confirmations forward."""
    src = rule.get("source") or {}
    if rule.get("stage") == "guideline" and ledger_by_id:
        basis = [ledger_by_id[f]["fingerprint"] for f in src.get("fragments", []) if f in ledger_by_id]
    else:
        basis = sorted(src.get("atoms", []))
    body = {"stage": rule.get("stage"), "basis": basis, "atoms": rule.get("atoms"), "effect": rule.get("effect")}
    return store.fingerprint(json.dumps(body, ensure_ascii=False, sort_keys=True), 20)


# ----- code rules against the atoms they cite (review M2)
_ORDER = {"<", "<=", ">", ">="}
_MIRROR = {"<": ">", "<=": ">=", ">": "<", ">=": "<=", "=": "=", "!=": "!="}
_NEGATE = {"<": ">=", "<=": ">", ">": "<=", ">=": "<", "=": "!=", "!=": "="}
_ATOM_OP = {"==": "=", "=": "=", "<>": "!=", "!=": "!=", "<": "<", "<=": "<=", ">": ">", ">=": ">=",
            "IN": "in", "contains": "in", "BETWEEN": "between", "LIKE": "like", "IS": "is", "IS NOT": "is not"}
_SCALE = {"천원": 1000, "만원": 10000, "%": Fraction(1, 100)}


def _num(x):
    try:
        return Fraction(str(x).replace(",", "").rstrip("LlDdFf").strip())
    except (ValueError, ZeroDivisionError):
        return None


def _code_values(atoms: list[dict]) -> tuple[set, set]:
    nums, strs = set(), set()
    for a in atoms:
        vals = list(a.get("literals") or [])
        for v in (a.get("constants") or {}).values():
            vals += [str(x) for x in v] if isinstance(v, list) else [str(v)]  # a constant list: each element
        for v in vals:
            n = _num(v)
            if n is not None:
                nums.add(n)
            strs.add(str(v))
            strs.add(str(v).lower())
    return nums, strs


def code_atom_problems(rule: dict, cited: list[dict]) -> list[str]:
    """A code rule says what the atoms it cites say: its comparison is one of theirs (the same, written the
    other way round, or, when the rule atom says code_form: negated, the negation), and a literal value it
    states is a literal or constant in those atoms. A rule that compares with a variable uses value_ref."""
    p = []
    ops = {_ATOM_OP.get(a.get("op", ""), a.get("op", "")) for a in cited}
    order_atoms = sum(1 for a in cited if _ATOM_OP.get(a.get("op", "")) in _ORDER)
    nums, strs = _code_values(cited)
    for i, a in enumerate(rule.get("atoms") or []):
        op = a.get("op")
        negated = (a.get("code_form") or "") == "negated"
        if op in _MIRROR and ops & (set(_MIRROR) | {"in"}):
            want = {_NEGATE[op], _MIRROR[_NEGATE[op]]} if negated else {op, _MIRROR[op]}
            if not ops & want:
                p.append(f"atoms[{i}].op {op}가 인용한 원자의 비교 {sorted(o for o in ops if o)}와 맞지 않습니다"
                         + ("" if negated else " (else·부정 분기에서 읽었으면 code_form: negated)"))
        elif op == "between" and order_atoms < 2 and "between" not in ops:
            p.append(f"atoms[{i}].op between에는 인용 원자에 비교 두 개(하한·상한) 또는 BETWEEN이 필요합니다")
        elif op in ("in", "not_in") and ops and not ops & {"in", "=", "!="}:
            p.append(f"atoms[{i}].op {op}가 인용한 원자의 비교 {sorted(o for o in ops if o)}와 맞지 않습니다")
        if "value" not in a or a.get("value_ref") is not None or op in ("between", "assign", "transition"):
            continue
        vals = a["value"] if isinstance(a["value"], list) else [a["value"]]
        for v in vals:
            n = _num(v) if not isinstance(v, bool) else None
            if n is not None:
                scale = _SCALE.get(a.get("unit", ""), 1)
                if n not in nums and n * scale not in nums:
                    p.append(f"atoms[{i}] 값 {v}이(가) 인용 원자의 리터럴·상수에 없습니다"
                             "(변수와 비교하면 value_ref로 씁니다)")
            elif str(v) not in strs and str(v).lower() not in strs:
                p.append(f"atoms[{i}] 값 '{v}'이(가) 인용 원자의 리터럴·상수에 없습니다")
    return p


def check(rule: dict, *, dictionary: T.Dictionary, fragments: dict, atom_ids, cfg: dict,
          atom_get=None) -> list[str]:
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
        elif atom_get is not None and at:
            p += code_atom_problems(rule, [x for x in (atom_get(a) for a in at) if x])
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
            if ref.get("kind") not in ("db", "item", "expr"):
                p.append(f"atoms[{i}].value_ref.kind는 db·item·expr 중 하나입니다")
            if "multiplier" in ref:
                try:
                    if Fraction(str(ref["multiplier"])) <= 0:
                        raise ValueError
                except (ValueError, ZeroDivisionError):
                    p.append(f"atoms[{i}].value_ref.multiplier는 양수(0.3 또는 3/10)여야 합니다")
            if ref.get("kind") == "expr":
                expr = ref.get("expr") or ""
                if not expr.strip():
                    p.append(f"atoms[{i}].value_ref(expr)에 expr이 필요합니다")
                for tid in re.findall(r"STD:[^\s()*/+\-]+|PRJ-\d{4,}", expr):
                    if not dictionary.known(tid):
                        p.append(f"atoms[{i}].value_ref.expr의 용어 {tid}가 사전에 없습니다")
                bad = re.sub(r"STD:[^\s()*/+\-]+|PRJ-\d{4,}|\d[\d,]*(?:\.\d+)?|[()*/+\-\s]", "", expr)
                if bad:
                    p.append(f"atoms[{i}].value_ref.expr에는 용어 ID·숫자·+-*/()만 씁니다: '{bad[:20]}'")
        agg = a.get("aggregate")
        if agg is not None and (agg.get("fn") not in AGG or not agg.get("over")):
            p.append(f"atoms[{i}].aggregate는 fn {AGG}와 over가 필요합니다")
        for w in (a.get("context") or {}).get("when", []) or []:
            if not isinstance(w, dict) or not w.get("item"):
                p.append(f"atoms[{i}].context.when 항목에 item이 필요합니다")
    # optional fields of design §8 that the comparison does not read, checked when present
    if "aspect" in rule and rule["aspect"] not in ASPECTS:
        p.append(f"aspect는 {ASPECTS} 중 하나입니다: {rule['aspect']}")
    ex = rule.get("exceptions")
    if ex is not None and (not isinstance(ex, list) or not all(isinstance(x, str) and x for x in ex)):
        p.append("exceptions는 규칙 ID 목록입니다")
    tm = rule.get("timing")
    if tm is not None:
        if not isinstance(tm, dict) or set(tm) - {"basis", "from", "until", "deadline"}:
            p.append("timing은 {basis(용어 ID), from, until, deadline}입니다")
        elif tm.get("basis") and not dictionary.known(str(tm["basis"])):
            p.append(f"timing.basis 용어 {tm['basis']}가 사전에 없습니다")
    return p


def check_all(work) -> dict:
    d = T.Dictionary.load(work)
    led = store.read_json(store.path(work, "guideline_ledger"), {"fragments": []})
    fragments = {f["id"]: f for f in led.get("fragments", [])}
    code_atoms = {a["id"]: a for a in store.read_jsonl(store.path(work, "code_atoms"))}
    atom_ids = set(code_atoms)
    cfg = B.load_config(work)
    g = store.read_jsonl(store.path(work, "guideline_rules"))
    c = store.read_jsonl(store.path(work, "code_rules"))
    problems, ids = [], {}
    for r in g + c:
        for msg in check(r, dictionary=d, fragments=fragments, atom_ids=atom_ids, cfg=cfg, atom_get=code_atoms.get):
            problems.append({"rule_id": r.get("rule_id"), "problem": msg})
        rid = r.get("rule_id")
        for x in r.get("exceptions") or []:
            if x not in {q.get("rule_id") for q in g + c}:
                problems.append({"rule_id": rid, "problem": f"exceptions의 규칙 {x}가 없습니다"})
        if rid in ids:
            problems.append({"rule_id": rid, "problem": "같은 rule_id가 두 번 있습니다"})
        ids[rid] = r
    term_result = T.check_rules(d, g + c)
    return {"ok": not problems and term_result["ok"], "guideline_rules": len(g), "code_rules": len(c),
            "problems": problems, "terms": term_result}
