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


# ----- code rules from the atoms they cite (review M2, re-review K3)
# Qwen does not write a code rule's comparison or value. Each rule atom names ONE code atom (code_atom), the
# side of that comparison its item is on (code_side: left | right) and the branch the effect happens in
# (code_branch: then | else); the tool reads the operator, the negation (from the syntax tree) and a literal or
# constant value from the atom itself. A rule atom that compares with a variable takes value_ref from Qwen.
_ORDER = {"<", "<=", ">", ">="}
_MIRROR = {"<": ">", "<=": ">=", ">": "<", ">=": "<=", "=": "=", "!=": "!="}
_NEGATE = {"<": ">=", "<=": ">", ">": "<=", ">=": "<", "=": "!=", "!=": "=", "in": "not_in", "not_in": "in"}
_ATOM_OP = {"==": "=", "===": "=", "=": "=", "<>": "!=", "!=": "!=", "!==": "!=", "<": "<", "<=": "<=", ">": ">",
            ">=": ">=", "IN": "in", "contains": "in", "BETWEEN": "between", "NOT_IN": "not_in"}
_SCALE = {"천원": 1000, "만원": 10000, "%": Fraction(1, 100)}
CODE_FIELDS = ("code_atom", "code_side", "code_branch")


def _num(x):
    try:
        return Fraction(str(x).replace(",", "").rstrip("LlDdFf").strip())
    except (ValueError, ZeroDivisionError):
        return None


def _operand_value(text: str, atom: dict):
    """A literal or a known constant on one side of a comparison: (value, how) or (None, 'variable')."""
    t = (text or "").strip()
    while t.startswith("(") and t.endswith(")"):
        t = t[1:-1].strip()
    if re.fullmatch(r"-?\d[\d_]*(?:\.\d+)?[LlDdFf]?", t):
        n = _num(t.replace("_", ""))
        return (int(n) if n.denominator == 1 else float(n)), "literal"
    m = re.fullmatch(r"([\"'`])(.*)\1", t, re.S)
    if m:
        return m.group(2), "literal"
    if re.fullmatch(r"\((?:\s*(?:'[^']*'|-?\d+(?:\.\d+)?)\s*,?)+\)", (text or "").strip()):
        return [a or b for a, b in re.findall(r"'([^']*)'|(-?\d+(?:\.\d+)?)", text)], "literal"  # SQL IN (...)
    m = re.fullmatch(r"(-?\d+(?:\.\d+)?|'[^']*')\s+AND\s+(-?\d+(?:\.\d+)?|'[^']*')", t, re.I)
    if m:
        return [x.strip("'") for x in m.groups()], "literal"  # SQL BETWEEN a AND b
    consts = atom.get("constants") or {}
    if t in consts:
        return consts[t], "constant"
    tail = t.split(".")[-1]
    hits = [v for k, v in consts.items() if k.split(".")[-1] == tail]
    if len(hits) == 1:
        return hits[0], "constant"
    return None, "variable"


def derive_code_atom(atom: dict, side: str | None, branch: str | None) -> dict:
    """What one cited code atom says, read by the tool: {op, value?, value_from, operand, problems}."""
    out = {"problems": []}
    base = _ATOM_OP.get(atom.get("op", ""))
    if base is None:
        out["problems"].append(f"원자 {atom.get('id')}의 비교 '{atom.get('op')}'은(는) 규칙 원자로 쓰지 않습니다")
        return out
    if "left" not in atom or "right" not in atom:
        out["problems"].append(f"원자 {atom.get('id')}에서 비교의 양쪽을 읽지 못했습니다")
        return out
    if side not in ("left", "right"):
        out["problems"].append("code_side는 left 또는 right입니다(규칙 item이 코드 비교의 어느 쪽인지)")
        return out
    if base in ("in", "not_in", "between") and side != "left":
        out["problems"].append(f"{base} 비교의 항목은 왼쪽(left)입니다")
        return out
    op = _MIRROR[base] if side == "right" and base in _MIRROR else base
    cond = atom.get("cond") or {"kind": "sql", "then": True, "else": None}
    if branch not in ("then", "else"):
        out["problems"].append("code_branch는 then 또는 else입니다(효과가 일어나는 분기)")
        return out
    holds = cond.get(branch)
    if holds is None:
        out["problems"].append(
            f"원자 {atom.get('id')}는 {branch} 분기에서 참거짓이 혼자 정해지지 않습니다"
            f"({cond.get('kind')}, 결합 {cond.get('logic') or ['OR']}): 다른 조건과 함께 규칙 원자 여러 개로 쓰거나 규칙을 나눕니다")
        return out
    if holds is False:
        if op not in _NEGATE:
            out["problems"].append(f"{op}의 부정을 정할 수 없습니다")
            return out
        op = _NEGATE[op]
    other = atom["right"] if side == "left" else atom["left"]
    value, how = _operand_value(other, atom)
    out.update(op=op, operand=other, value_from=how, negated=holds is False)
    if value is not None:
        out["value"] = value
    return out


def _value_equal(rule_value, code_value, unit: str) -> bool:
    rv = rule_value if isinstance(rule_value, list) else [rule_value]
    cv = code_value if isinstance(code_value, list) else [code_value]
    if len(rv) != len(cv) and not (isinstance(rule_value, list) or isinstance(code_value, list)):
        return False
    scale = _SCALE.get(unit or "", 1)

    def norm(v, s=1):
        n = _num(v) if not isinstance(v, bool) else None
        return ("n", n * s) if n is not None else ("s", str(v).strip().lower())
    return sorted({norm(x, scale) for x in rv}) == sorted({norm(x) for x in cv}) or \
        sorted({norm(x) for x in rv}) == sorted({norm(x) for x in cv})


def fill_code_rule(rule: dict, atom_get) -> list[str]:
    """Fill op and value of each code rule atom from its cited atom; the problems found doing it."""
    p, seen = [], {}
    cited = set((rule.get("source") or {}).get("atoms") or [])
    entries = [(f"atoms[{i}]", a) for i, a in enumerate(rule.get("atoms") or []) if isinstance(a, dict)]
    for i, a in enumerate(rule.get("atoms") or []):
        for j, w in enumerate(((a.get("context") or {}).get("when") or []) if isinstance(a, dict) else []):
            if isinstance(w, dict):
                entries.append((f"atoms[{i}].context.when[{j}]", w))
    for where, a in entries:
        cid = a.get("code_atom")
        if not cid or not isinstance(cid, str):
            p.append(f"{where}에 code_atom(인용 원자 ID 하나)이 필요합니다")
            continue
        if cid in seen:
            p.append(f"{where}와 {seen[cid]}가 같은 원자 {cid}를 인용합니다(원자 하나는 규칙 조건 하나)")
            continue
        seen[cid] = where
        if cid not in cited:
            p.append(f"{where}.code_atom {cid}이(가) source.atoms에 없습니다")
            continue
        atom = atom_get(cid) if atom_get else None
        if atom is None:
            continue  # reported as a missing atom
        lines = (rule.setdefault("source", {})).setdefault("atom_lines", {})
        if cid not in lines:
            lines[cid] = atom.get("line")
        elif re.search(r"~[0-9a-f]{4}\.\d+$", cid) and lines[cid] != atom.get("line"):
            p.append(f"{where}: 같은 글자·같은 분기의 원자가 여럿인 {cid}의 줄이 {lines[cid]}에서 {atom.get('line')}로 "
                     "바뀌었습니다. 같은 조건을 가리키는지 원자를 다시 보고, 맞으면 source.atom_lines에서 그 원자를 지우고 규칙을 다시 넣습니다")
            continue
        d = derive_code_atom(atom, a.get("code_side"), a.get("code_branch"))
        if d["problems"]:
            p += [f"{where}: {x}" for x in d["problems"]]
            continue
        if a.get("op") is not None and a["op"] != d["op"]:
            p.append(f"{where}.op {a['op']}: 도구가 원자에서 읽은 비교는 {d['op']}입니다(op는 비워 두면 도구가 채움)")
            continue
        a["op"] = d["op"]
        if "code_form" in a and (a["code_form"] == "negated") != d["negated"]:
            p.append(f"{where}.code_form이 구문 트리와 다릅니다(분기 {a.get('code_branch')}: "
                     f"{'부정' if d['negated'] else '그대로'})")
        a["code_operand"] = d["operand"]
        if "value" in d:
            if a.get("value_ref") is not None:
                p.append(f"{where}: 코드 비교 상대가 {d['value_from']} {d['value']!r}이므로 value_ref가 아니라 value입니다")
            elif "value" in a and not _value_equal(a["value"], d["value"], a.get("unit", "")):
                p.append(f"{where} 값 {a['value']!r}: 원자의 {d['value_from']}은(는) {d['value']!r}입니다(value는 비워 두면 도구가 채움)")
            else:
                a.setdefault("value", d["value"])
        elif a.get("value_ref") is None:
            p.append(f"{where}: 코드가 변수 '{d['operand']}'와 비교하므로 value_ref(그 변수가 무엇인지)가 필요합니다")
        elif "value" in a:
            p.append(f"{where}: 변수와 비교하는 조건에 value를 쓰지 않습니다(value_ref만)")
    return p


def code_atom_problems(rule: dict, cited: list[dict]) -> list[str]:
    """Kept for callers of the earlier check: every cited atom by its ID, through fill_code_rule."""
    by_id = {a.get("id"): a for a in cited}
    return fill_code_rule(rule, by_id.get)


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
            p += fill_code_rule(rule, atom_get)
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
            if ref.get("kind") not in ("db", "item", "expr", "table"):
                p.append(f"atoms[{i}].value_ref.kind는 db·item·expr·table 중 하나입니다")
            if ref.get("kind") == "table":
                p += table_problems(ref, f"atoms[{i}].value_ref", dictionary)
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


def table_problems(ref: dict, where: str, dictionary) -> list[str]:
    """A guideline value table (re-review K2): one rule with its values by key, e.g. 선정기준액 by 가구원수 and
    연도. {"kind": "table", "keys": [term IDs], "constants": {term ID: value for the whole table},
    "rows": [{"key": {term ID: value}, "value": number}], "unit": "원"}. Each row names every key that is not a
    constant, once."""
    p = []
    keys = ref.get("keys") or []
    consts = ref.get("constants") or {}
    rows = ref.get("rows") or []
    if not isinstance(keys, list) or not keys:
        p.append(f"{where}.keys(조회 키 용어 ID 목록)가 필요합니다")
        return p
    for k in list(keys) + list(consts):
        if not dictionary.known(str(k)):
            p.append(f"{where}의 키 용어 {k}가 사전에 없습니다")
    if set(consts) - set(keys):
        p.append(f"{where}.constants의 {sorted(set(consts) - set(keys))}는 keys에 없습니다")
    need = set(keys) - set(consts)
    if not rows:
        p.append(f"{where}.rows가 없습니다")
    seen = set()
    for j, r in enumerate(rows):
        key = (r or {}).get("key") or {}
        if set(key) != need:
            p.append(f"{where}.rows[{j}].key는 {sorted(need)}를 하나씩 가져야 합니다: {sorted(key)}")
            continue
        sig = tuple(sorted((k, str(v)) for k, v in key.items()))
        if sig in seen:
            p.append(f"{where}.rows[{j}]: 같은 키의 행이 둘입니다 {dict(sig)}")
        seen.add(sig)
        try:
            Fraction(str(r.get("value")).replace(",", ""))
        except (ValueError, ZeroDivisionError):
            p.append(f"{where}.rows[{j}].value가 수가 아닙니다: {r.get('value')!r}")
    if ref.get("formula") is not None:
        p += expand_formula(ref, where)[1]
    return p


# ----- rows the guideline gives by a formula ('8인 이상 가구: 7인 기준에 7인과 6인의 차이를 더한다')
_FTOK = re.compile(r"\s*(?:(\d[\d,]*(?:\.\d+)?)|(v\(\s*\d+\s*\))|(k)|([()+\-*/]))")
ROUNDING = ("floor", "half_up", "none")


def _feval(expr: str, k: int, v):
    """Arithmetic over numbers, k (the key) and v(n) (the explicit row whose key is n), with Fractions."""
    toks, pos = [], 0
    expr = expr.strip()
    while pos < len(expr):
        m = _FTOK.match(expr, pos)
        if not m or m.end() == pos:
            raise ValueError(f"산식에 쓸 수 없는 글자: '{expr[pos:pos + 10]}'")
        toks.append(m.group(0).strip())
        pos = m.end()
    i = 0

    def atom():
        nonlocal i
        t = toks[i] if i < len(toks) else None
        if t is None:
            raise ValueError("산식이 끝나지 않았습니다")
        i += 1
        if t == "(":
            x = add()
            if i >= len(toks) or toks[i] != ")":
                raise ValueError("괄호가 닫히지 않았습니다")
            i += 1
            return x
        if t == "-":
            return -atom()
        if t == "k":
            return Fraction(k)
        if t.startswith("v("):
            return v(int(t[2:-1]))
        if t[0].isdigit():
            return Fraction(t.replace(",", ""))
        raise ValueError(f"산식 문법 오류: '{t}'")

    def mul():
        nonlocal i
        x = atom()
        while i < len(toks) and toks[i] in "*/":
            op = toks[i]
            i += 1
            y = atom()
            x = x * y if op == "*" else x / y
        return x

    def add():
        nonlocal i
        x = mul()
        while i < len(toks) and toks[i] in "+-":
            op = toks[i]
            i += 1
            y = mul()
            x = x + y if op == "+" else x - y
        return x

    x = add()
    if i != len(toks):
        raise ValueError(f"산식 문법 오류: '{' '.join(toks[i:])}'")
    return x


def expand_formula(ref: dict, where: str = "value_ref") -> tuple[list[dict], list[str]]:
    """Rows a value table gets from its formula: {"formula": {"key": <term ID>, "from": 8, "to": 10,
    "expr": "v(7) + (k - 7) * (v(7) - v(6))", "round": "floor"|"half_up"|"none"}}. The formula is the
    guideline's own sentence written as arithmetic; the tool computes each row, so the code's rows for
    8인 이상 are compared with numbers, not with a model's arithmetic. Only for a table whose one varying key
    is the formula key."""
    f = ref.get("formula") or {}
    p, out = [], []
    keys = ref.get("keys") or []
    consts = ref.get("constants") or {}
    vary = [k for k in keys if k not in consts]
    fk = f.get("key")
    if fk not in keys:
        return [], [f"{where}.formula.key는 keys의 용어 ID여야 합니다: {fk}"]
    if vary != [fk]:
        return [], [f"{where}.formula는 상수가 아닌 키가 {fk} 하나인 표에만 씁니다: {vary}"]
    if f.get("round") not in ROUNDING:
        return [], [f"{where}.formula.round는 {ROUNDING} 중 하나입니다(지침의 끝수 처리: 원 미만 절사면 floor)"]
    try:
        lo, hi = int(f.get("from")), int(f.get("to"))
    except (TypeError, ValueError):
        return [], [f"{where}.formula.from·to는 정수입니다(지침이 정한 최대 가구원 수까지; 없으면 코드 표의 마지막 키)"]
    if not (lo <= hi <= lo + 50):
        return [], [f"{where}.formula.from~to가 올바르지 않습니다(최대 51행): {lo}~{hi}"]
    explicit = {}
    for r in ref.get("rows") or []:
        kv = (r.get("key") or {}).get(fk)
        try:
            explicit[int(str(kv))] = Fraction(str(r.get("value")).replace(",", ""))
        except (TypeError, ValueError, ZeroDivisionError):
            continue
    clash = sorted(set(explicit) & set(range(lo, hi + 1)))
    if clash:
        return [], [f"{where}.formula의 범위가 명시한 행과 겹칩니다: {clash}"]

    def v(n):
        if n not in explicit:
            raise ValueError(f"v({n})의 행이 rows에 없습니다")
        return explicit[n]
    for kk in range(lo, hi + 1):
        try:
            x = _feval(str(f.get("expr") or ""), kk, v)
        except (ValueError, ZeroDivisionError) as e:
            return [], [f"{where}.formula.expr: {e}"]
        if f["round"] == "floor":
            x = Fraction(x.numerator // x.denominator)
        elif f["round"] == "half_up":
            x = Fraction((x + Fraction(1, 2)).numerator // (x + Fraction(1, 2)).denominator)
        val = str(x.numerator) if x.denominator == 1 else str(float(x))
        out.append({"key": {fk: kk}, "value": val, "derived": f"산식 {f.get('expr')} (k={kk}, {f['round']})"})
    return out, p


def check_all(work) -> dict:
    d = T.Dictionary.load(work)
    led = store.read_json(store.path(work, "guideline_ledger"), {"fragments": []})
    fragments = {f["id"]: f for f in led.get("fragments", [])}
    cfg = B.load_config(work)
    g = store.read_jsonl(store.path(work, "guideline_rules"))
    c = store.read_jsonl(store.path(work, "code_rules"))
    problems, ids = [], {}
    all_ids = {q.get("rule_id") for q in g + c}
    # atoms through the SQLite index, never the whole ledger in memory (review M5: 100,000-file sources)
    from .codeatoms import AtomIndex
    with AtomIndex(work) as idx:
        for r in g + c:
            for msg in check(r, dictionary=d, fragments=fragments, atom_ids=idx, cfg=cfg, atom_get=idx.get):
                problems.append({"rule_id": r.get("rule_id"), "problem": msg})
    for r in g + c:
        rid = r.get("rule_id")
        if r.get("revision_rejected"):
            problems.append({"rule_id": rid, "problem": "고친 판이 반려되어 이전 판이 남아 있습니다(revision_rejected). "
                                                        "고친 판을 다시 넣어 통과시키기 전에는 대조하지 않습니다"})
        for x in r.get("exceptions") or []:
            if x not in all_ids:
                problems.append({"rule_id": rid, "problem": f"exceptions의 규칙 {x}가 없습니다"})
        if rid in ids:
            problems.append({"rule_id": rid, "problem": "같은 rule_id가 두 번 있습니다"})
        ids[rid] = r
    term_result = T.check_rules(d, g + c)
    return {"ok": not problems and term_result["ok"], "guideline_rules": len(g), "code_rules": len(c),
            "problems": problems, "terms": term_result}
