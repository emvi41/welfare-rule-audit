"""Stage 3: compare guideline rules with code rules, deterministically, in both directions.

Pairing uses canonical term IDs only (n:m: one guideline rule may meet several code rules). Values are
exact fractions; units are converted; a threshold is tested one step below, at and above it, so `<=`
against `<` at the same value is a mismatch with a sample row, not a judgement call.
A code value read from a criteria table (value_ref kind db) is taken from the read-only snapshot
(compare/db_snapshot.json) with its query date; key values may be bound from the guideline atom's
context ({"HOUSEHOLD_SIZE": {"item": "STD:..."}}).

Verdicts (guideline → code)
  일치 / 불일치 / 부분 구현 / 미구현 후보 / 판단 불가(사유) / 적용 제외(사유)
Code → guideline
  대응 있음 / 지침 근거 없음 후보 / 적용 제외 대응
Candidates only: a person confirms.
"""
from __future__ import annotations

import re
from fractions import Fraction

from . import boundary as B, store, terms as T

UNIT_FACTOR = {"원": 1, "천원": 1000, "만원": 10000, "%": Fraction(1, 100), "비율": 1}
STEP = {"원": Fraction(1), "비율": Fraction(1, 10000)}
SEVERITY = ["불일치", "미구현 후보", "부분 구현", "판단 불가", "미조사", "일치", "적용 제외"]


def _num(v, unit):
    try:
        x = Fraction(str(v).replace(",", ""))
    except (ValueError, ZeroDivisionError):
        return None, unit
    f = UNIT_FACTOR.get(unit)
    if f is not None:
        x *= f
        unit = "원" if unit in ("원", "천원", "만원") else "비율"
    return x, unit


def _pred(op, t):
    return {"=": lambda x: x == t, "!=": lambda x: x != t, "<": lambda x: x < t, "<=": lambda x: x <= t,
            ">": lambda x: x > t, ">=": lambda x: x >= t}.get(op)


def boundary_test(g_op, g_val, c_op, c_val, unit):
    """Rows where the two predicates disagree around both thresholds (empty = same behaviour)."""
    pg, pc = _pred(g_op, g_val), _pred(c_op, c_val)
    if pg is None or pc is None:
        return None
    step = STEP.get(unit, Fraction(1))
    points = sorted({g_val - step, g_val, g_val + step, c_val - step, c_val, c_val + step})
    return [{"input": str(x), "guideline": pg(x), "code": pc(x)} for x in points if pg(x) != pc(x)]


class Snapshot:
    def __init__(self, rows):
        self.rows = rows or []

    def lookup(self, table, column, key):
        hits = []
        for r in self.rows:
            if r.get("table", "").upper() != table.upper() or r.get("column", "").upper() != column.upper():
                continue
            rk = {k.upper(): str(v) for k, v in (r.get("key") or {}).items()}
            if all(rk.get(k.upper()) == str(v) for k, v in key.items()):
                hits.append(r)
        return hits


def _canon(d, tid):
    return d.canonical(tid) if isinstance(tid, str) else tid


def _when(d, atom):
    return {(_canon(d, w["item"])): w.get("value") for w in (atom.get("context") or {}).get("when", []) or []
            if isinstance(w, dict) and w.get("item")}


def _resolve(d, atom, snap, bind):
    """(value Fraction or item id, unit, provenance) for an atom; value None when it cannot be resolved."""
    unit = atom.get("unit", "")
    ref = atom.get("value_ref")
    if ref is None:
        v, u = _num(atom.get("value"), unit)
        return (v if v is not None else atom.get("value")), u, {"kind": "literal"}
    mult = _multiplier(ref)
    if ref.get("kind") == "item":
        # an item times a factor ('기준중위소득의 30%'): equal only when both the item and the factor are
        return ("item", _canon(d, ref["item"]), str(mult)), unit, {"kind": "item", "multiplier": str(mult)}
    if ref.get("kind") == "expr":
        return ("expr", normalize_expr(d, ref.get("expr", ""))), unit, {"kind": "expr", "expr": ref.get("expr")}
    if ref.get("kind") == "db":
        key = {}
        for k, v in (ref.get("key") or {}).items():
            if isinstance(v, dict) and v.get("item"):
                b = bind.get(_canon(d, v["item"]))
                if b is None:
                    return None, unit, {"kind": "db", "missing": f"키 {k}의 값({v['item']})이 지침 조건에 없습니다"}
                key[k] = b
            else:
                key[k] = v
        hits = snap.lookup(ref["table"], ref["column"], key)
        if len(hits) != 1:
            why = "스냅샷에 행이 없습니다" if not hits else f"행이 {len(hits)}개입니다"
            return None, unit, {"kind": "db", "table": ref["table"], "column": ref["column"], "key": key, "missing": why}
        v, u = _num(hits[0].get("value"), ref.get("unit", unit))
        prov = {"kind": "db", "table": ref["table"], "column": ref["column"], "key": key,
                "queried_at": hits[0].get("queried_at")}
        if v is not None and mult != 1:
            v = v * mult
            prov["multiplier"] = str(mult)
        return v, u, prov
    return None, unit, {"kind": ref.get("kind"), "missing": "알 수 없는 value_ref"}


def _multiplier(ref: dict) -> Fraction:
    m = ref.get("multiplier", 1)
    try:
        return Fraction(str(m))
    except (ValueError, ZeroDivisionError):
        return Fraction(1)


_EXPR_TOKEN = re.compile(r"(STD:[^\s()*/+\-]+|PRJ-\d{4,})|(\d[\d,]*(?:\.\d+)?)|([()*/+\-])|(\S)")


def normalize_expr(d, expr: str) -> str:
    """Spacing, thousands commas, number spelling (0.30 = 0.3) and term aliases taken out of a formula, so the
    same formula written two ways compares equal. Algebra (a*0.3 vs 0.3*a) is not normalized: a different
    spelling is left to a person, never called a mismatch (compare_atom)."""
    out = []
    for term, num, sym, other in _EXPR_TOKEN.findall(expr or ""):
        if term:
            out.append(_canon(d, term))
        elif num:
            out.append(str(Fraction(num.replace(",", ""))))
        else:
            out.append(sym or other)
    return " ".join(out)


def _match_score(d, ga, ca):
    if _canon(d, ga.get("item")) != _canon(d, ca.get("item")):
        return -1
    s = 1
    if ga.get("subject") and ca.get("subject"):
        if _canon(d, ga["subject"]) != _canon(d, ca["subject"]):
            return -1
        s += 1
    return s


def compare_atom(d, ga, ca, snap):
    diffs, unresolved = [], []
    bind = _when(d, ga)
    gv, gu, gprov = _resolve(d, ga, snap, bind)
    cv, cu, cprov = _resolve(d, ca, snap, bind)
    for side, v, prov in (("guideline", gv, gprov), ("code", cv, cprov)):
        if v is None:
            unresolved.append({"side": side, "reason": prov.get("missing", "값 없음"), "ref": prov})
    if unresolved:
        return diffs, unresolved, {"guideline": gprov, "code": cprov}
    ga_agg, ca_agg = ga.get("aggregate"), ca.get("aggregate")
    if (ga_agg or ca_agg) and (not ga_agg or not ca_agg or ga_agg.get("fn") != ca_agg.get("fn")
                               or _canon(d, ga_agg.get("over")) != _canon(d, ca_agg.get("over"))):
        diffs.append({"field": "집계", "guideline": ga_agg, "code": ca_agg})
    gw, cw = _when(d, ga), _when(d, ca)
    for k, v in cw.items():
        if k in gw and str(gw[k]) != str(v):
            diffs.append({"field": "조건", "item": k, "guideline": gw[k], "code": v})
    if isinstance(gv, Fraction) and isinstance(cv, Fraction):
        if gu != cu and gu and cu:
            diffs.append({"field": "단위", "guideline": gu, "code": cu})
        rows = boundary_test(ga.get("op"), gv, ca.get("op"), cv, gu or cu)
        if rows is None:
            if ga.get("op") != ca.get("op") or gv != cv:
                diffs.append({"field": "조건", "guideline": [ga.get("op"), str(gv)], "code": [ca.get("op"), str(cv)]})
        elif rows:
            field = "값" if gv != cv else "경계"
            diffs.append({"field": field, "guideline": [ga.get("op"), str(gv)], "code": [ca.get("op"), str(cv)],
                          "sample": rows[0], "samples": rows})
    elif (isinstance(gv, tuple) and gv[0] == "expr") or (isinstance(cv, tuple) and cv[0] == "expr"):
        if ga.get("op") != ca.get("op"):
            diffs.append({"field": "조건", "guideline": [ga.get("op"), str(gv)], "code": [ca.get("op"), str(cv)]})
        elif gv != cv:
            # two spellings of a formula may still be the same arithmetic: a person decides
            return diffs, [{"side": "both", "reason": "산식이 글자로 달라 같은 계산인지 사람이 확인합니다",
                            "ref": {"kind": "expr", "guideline": gprov.get("expr"), "code": cprov.get("expr")}}], \
                {"guideline": gprov, "code": cprov}
    else:
        if ga.get("op") != ca.get("op") or str(gv) != str(cv):
            diffs.append({"field": "값", "guideline": [ga.get("op"), str(gv)], "code": [ca.get("op"), str(cv)]})
    return diffs, [], {"guideline": gprov, "code": cprov}


NEGATE = {"<": ">=", "<=": ">", ">": "<=", ">=": "<", "=": "!=", "!=": "=", "in": "not_in", "not_in": "in",
          "exists": "not_exists", "not_exists": "exists"}


def eligibility(rule) -> tuple[bool, str | None]:
    """(compared, exclusion verdict). Missing-implementation is only claimed for system rules that oblige."""
    ex = B.exclusion(rule)
    if ex:
        return False, ex
    b = (rule.get("system_boundary") or {}).get("value")
    if b == "UNKNOWN" or b is None:
        return False, "판단 불가(경계 미확정)"
    return True, None


def _effect_relation(d, g, c) -> tuple[str, dict | None]:
    """same | opposite | other_item | none, and a difference row when the effects cannot be reconciled."""
    ge, ce = g.get("effect") or {}, c.get("effect") or {}
    if not ge.get("item") or not ce.get("item"):
        return "none", None
    if _canon(d, ge["item"]) != _canon(d, ce["item"]):
        return "other_item", None
    if str(ge.get("value")) == str(ce.get("value")):
        return "same", None
    return "opposite", None


def compare_pair(d, g, c, snap) -> dict:
    """One guideline rule against one code rule: every guideline atom with every code atom of the same item.

    A code rule whose effect is the opposite value of the same item (else branch: 'over the limit -> not met')
    is compared with its condition negated; that is only decidable for a single-condition code rule."""
    rel, _ = _effect_relation(d, g, c)
    out = {"code_rule": c["rule_id"], "effect": rel, "differences": [], "unresolved": [], "matched_atoms": [],
           "values": []}
    c_atoms = list(enumerate(c.get("atoms", []) or []))
    if rel == "other_item":
        out["verdict"] = "다른 효과"  # same input item, decides something else: context, not this rule's implementation
        return out
    if rel == "opposite" and len(c_atoms) != 1:
        out["unresolved"].append({"side": "code", "reason": "효과가 반대인 여러 조건 규칙은 조건의 부정을 정할 수 없습니다(사람 확인)",
                                  "ref": {"kind": "effect"}})
        out["verdict"] = "판단 불가"
        return out
    for gi, ga in enumerate(g.get("atoms", []) or []):
        for ci, ca in c_atoms:
            if _match_score(d, ga, ca) < 0:
                continue
            if rel == "opposite":
                if ca.get("op") not in NEGATE:
                    out["unresolved"].append({"side": "code", "reason": f"op {ca.get('op')}의 부정을 정할 수 없습니다",
                                              "ref": {"kind": "effect"}, "guideline_atom": gi, "code_atom": ci})
                    continue
                ca = dict(ca, op=NEGATE[ca["op"]])
            dd, un, prov = compare_atom(d, ga, ca, snap)
            out["values"].append({"guideline_atom": gi, "code_atom": ci, "values": prov, "negated": rel == "opposite"})
            if un:
                out["unresolved"] += [u | {"guideline_atom": gi, "code_atom": ci} for u in un]
            elif dd:
                out["differences"] += [x | {"guideline_atom": gi, "code_atom": ci, "code_rule": c["rule_id"]}
                                       | ({"negated_code_condition": True} if rel == "opposite" else {}) for x in dd]
            else:
                out["matched_atoms"].append(gi)
    if out["differences"]:
        out["verdict"] = "불일치"
    elif out["unresolved"]:
        out["verdict"] = "판단 불가"
    elif not out["matched_atoms"]:
        out["verdict"] = "대응 원자 없음"
    elif len(set(out["matched_atoms"])) < len(g.get("atoms", []) or []):
        out["verdict"] = "부분 구현"
    else:
        out["verdict"] = "일치"
    return out


def scope_searched(work) -> dict:
    """What a '미구현 후보' was looked for in (design §8 scope_searched): no code rule names its items within
    this scope, which says nothing about code outside it."""
    sc = store.read_json(store.path(work, "code_scope")) or {}
    at = sc.get("atoms") or {}
    return {"mode": sc.get("mode"), "programs": sc.get("scope_nodes"), "entries_reached": len(sc.get("entries_reached") or []),
            "entries_in_source": sc.get("entries_in_source"), "business_atoms_in_scope": at.get("business_in_scope"),
            "business_atoms_out_of_scope": at.get("business_out_of_scope"),
            "touching_unreached": len(sc.get("touching_unreached") or [])}


def run(work, allow_incomplete: bool = False) -> dict:
    d = T.Dictionary.load(work)
    g_rules = store.read_jsonl(store.path(work, "guideline_rules"))
    c_rules = store.read_jsonl(store.path(work, "code_rules"))
    gate = readiness(work)
    if not gate["ready"] and not allow_incomplete:
        return {"ok": False, "error": "장부가 닫히지 않아 대조하지 않습니다(--allow-incomplete로 미완료 표시를 달고 실행 가능)",
                "readiness": gate}
    snap = Snapshot(store.read_json(store.path(work, "compare").parent / "db_snapshot.json", []))
    quality = page_quality(work)
    searched = scope_searched(work)
    by_item = {}
    for c in c_rules:
        for a in c.get("atoms", []):
            by_item.setdefault(_canon(d, a.get("item")), set()).add(c["rule_id"])
    c_by_id = {c["rule_id"]: c for c in c_rules}
    verdicts, paired_code = [], {}
    for g in g_rules:
        compared, excl = eligibility(g)
        row = {"rule_id": g["rule_id"], "direction": "guideline_to_code", "statement": g.get("statement"),
               "source": g.get("source"), "boundary": (g.get("system_boundary") or {}).get("value")}
        items = {_canon(d, a.get("item")) for a in g.get("atoms", [])}
        cands = sorted(set().union(*(by_item.get(i, set()) for i in items)) if items else set())
        for cid in cands:
            paired_code.setdefault(cid, []).append((g["rule_id"], compared, excl))
        if not compared:
            verdicts.append(row | {"verdict": excl, "code_rules": cands})
            continue
        held = [q for q in (quality.get(f) for f in (g.get("source") or {}).get("fragments", [])) if q]
        unknown_terms = [a.get("item") for a in g.get("atoms", []) if not d.known(str(a.get("item")))]
        if unknown_terms:
            verdicts.append(row | {"verdict": "판단 불가(용어 미확정)", "terms": unknown_terms})
            continue
        if not cands:
            impl = g.get("implementability")
            if impl == "UNKNOWN" or impl is None:
                verdicts.append(row | {"verdict": "판단 불가(구현 가능성 미확정)", "code_rules": []})
            elif impl in ("SYSTEM", "PARTIAL_SYSTEM") and g.get("modality") != "PERMISSION":
                verdicts.append(row | {"verdict": "미구현 후보", "code_rules": [], "scope_searched": searched})
            else:
                verdicts.append(row | {"verdict": "적용 제외(재량·비시스템, 구현 없음)", "code_rules": []})
            if held:
                verdicts[-1]["ocr_quality"] = held
            continue
        pairs = [compare_pair(d, g, c_by_id[cid], snap) for cid in cands]
        if all(p["verdict"] == "다른 효과" for p in pairs):
            impl = g.get("implementability")
            v = ("미구현 후보" if impl in ("SYSTEM", "PARTIAL_SYSTEM") and g.get("modality") != "PERMISSION"
                 else "판단 불가(구현 가능성 미확정)" if impl in ("UNKNOWN", None) else "적용 제외(재량·비시스템, 구현 없음)")
            verdicts.append(row | {"verdict": v, "code_rules": cands, "pairs": pairs,
                                   **({"scope_searched": searched} if v == "미구현 후보" else {}),
                                   "note": "같은 항목을 쓰는 코드 규칙은 있으나 모두 다른 효과를 정합니다"}
                            | ({"ocr_quality": held} if held else {}))
            continue
        diffs = [x for p in pairs for x in p["differences"]]
        unresolved = [u | {"code_rule": p["code_rule"]} for p in pairs for u in p["unresolved"]]
        matched = sorted({gi for p in pairs for gi in p["matched_atoms"]})
        touched = {v["guideline_atom"] for p in pairs for v in p["values"]} | {
            u.get("guideline_atom") for p in pairs for u in p["unresolved"]}
        missing = [gi for gi in range(len(g.get("atoms", []) or [])) if gi not in touched]
        if diffs:
            v = "불일치"  # one contradicting code rule is enough; another one agreeing does not hide it
        elif unresolved:
            v = "판단 불가(기준값 미확보)" if any(u["ref"].get("kind") == "db" for u in unresolved) else "판단 불가(값 미확정)"
        elif missing:
            v = "부분 구현"
        else:
            v = "일치"
        if held and v in ("일치", "불일치", "부분 구현"):
            row["verdict_before_ocr_gate"] = v
            v = "판단 불가(OCR 품질 미달 " + ", ".join(f"p.{q['page']}" for q in held) + ")"
        verdicts.append(row | {"verdict": v, "code_rules": cands, "differences": diffs, "unresolved": unresolved,
                               "missing_atoms": missing, "matched_atoms": len(matched),
                               "values": [x for p in pairs if p["verdict"] != "다른 효과" for x in p["values"]],
                               "pairs": pairs}
                        | ({"ocr_quality": held} if held else {}))
    for c in c_rules:
        pairs = paired_code.get(c["rule_id"], [])
        if not pairs:
            v = "지침 근거 없음 후보"
        elif any(comp for _, comp, _ in pairs):
            v = "대응 있음"
        elif all((ex or "").startswith("적용 제외") for _, _, ex in pairs):
            v = "적용 제외 대응"
        else:
            v = "판단 불가(대응 지침의 경계 미확정)"
        verdicts.append({"rule_id": c["rule_id"], "direction": "code_to_guideline", "statement": c.get("statement"),
                         "source": c.get("source"), "verdict": v, "guideline_rules": [g for g, _, _ in pairs]})
    summary = summarize(work, verdicts)
    summary["readiness"] = gate
    summary["incomplete"] = not gate["ready"]
    store.write_jsonl(store.path(work, "compare"), verdicts)
    store.write_json(store.path(work, "summary"), summary)
    return summary


def page_quality(work) -> dict:
    """fragment id -> {page, gate, reasons} for fragments on pages whose text did not pass the OCR gate and
    that no person has confirmed."""
    led = store.read_json(store.path(work, "guideline_ledger"), {"pages": [], "fragments": []}) or {}
    confirmed = {(c.get("doc", ""), c.get("page")): c for c in
                 store.read_jsonl(store.path(work, "page_confirmations"))}
    bad = {}
    for p in led.get("pages", []):
        q = p.get("quality") or {}
        if q.get("gate") in ("hold", "missing"):
            c = confirmed.get((p.get("doc", ""), p["page"]))
            kinds = ("checked",) if q.get("gate") == "hold" else ("checked", "no_text")
            if c and c.get("fingerprint") == p.get("fingerprint") and c.get("kind") in kinds:
                continue
            bad[(p.get("doc", ""), p["page"])] = {"page": p["page"], "gate": q.get("gate"), "reasons": q.get("reasons", [])}
    return {f["id"]: bad[(f.get("doc", ""), f["page"])] for f in led.get("fragments", [])
            if (f.get("doc", ""), f["page"]) in bad}


def readiness(work) -> dict:
    """Whether the two ledgers are closed and every rule passes its checks: compare runs only on a closed state."""
    from . import coderules, guideline as G, rules as R
    out = {"ready": True, "open": {}}
    led = store.read_json(store.path(work, "guideline_ledger"))
    if led is None:
        out["open"]["guideline"] = "지침 장부 없음"
    else:
        cov = G.coverage(led, store.read_jsonl(store.path(work, "guideline_assign")),
                         store.read_jsonl(store.path(work, "guideline_rules")),
                         store.read_jsonl(store.path(work, "page_confirmations")))
        if not cov["complete"]:
            out["open"]["guideline"] = {k: cov.get(k) for k in (
                "open_fragments_count", "open_markers_count", "problems_count", "open_references_count",
                "char_accounting_mismatch_pages", "unmeasured_pages", "missing_source_pages", "held_pages")}
    if store.path(work, "code_scope").exists():
        cc = coderules.coverage(work)
        if not cc["complete"]:
            out["open"]["code"] = {"open_atoms": cc["open"], "touching_unreached": cc.get("touching_unreached", 0)}
    else:
        out["open"]["code"] = "코드 범위 없음"
    rc = R.check_all(work)
    if not rc["ok"]:
        out["open"]["rules"] = {"problems": len(rc["problems"]), "term_problems": len(rc["terms"]["problems"])}
    out["ready"] = not out["open"]
    return out


def family(v: str) -> str:
    for s in SEVERITY:
        if v.startswith(s):
            return s
    if v in ("지침 근거 없음 후보",):
        return "불일치"
    if v in ("대응 있음",):
        return "일치"
    if v in ("적용 제외 대응",):
        return "적용 제외"
    return v


def worst(verdicts) -> str:
    fams = {family(v) for v in verdicts}
    for s in SEVERITY:
        if s in fams:
            return s
    return "미조사"


def summarize(work, verdicts) -> dict:
    scope = store.read_json(store.path(work, "code_scope"), {}) or {}
    g = [v for v in verdicts if v["direction"] == "guideline_to_code"]
    c = [v for v in verdicts if v["direction"] == "code_to_guideline"]
    g_compared = [v for v in g if not v["verdict"].startswith("적용 제외")]
    excluded = [v for v in g if v["verdict"].startswith("적용 제외")]

    def count(rows):
        out = {}
        for r in rows:
            out[r["verdict"]] = out.get(r["verdict"], 0) + 1
        return out

    code_rules = store.read_jsonl(store.path(work, "code_rules"))
    assigned = set()
    for r in code_rules:
        assigned |= set((r.get("source") or {}).get("atoms", []))
    non_business = {a.get("atom") for a in store.read_jsonl(store.path(work, "code_rules").parent / "assignments.jsonl")
                    if a.get("class") == "non_business"}
    in_scope = scope.get("in_scope_atoms", [])
    not_interpreted = [a for a in in_scope if a not in assigned and a not in non_business]
    return {
        "guideline_to_code": {"denominator": len(g_compared), "verdicts": count(g_compared),
                              "excluded": len(excluded), "excluded_verdicts": count(excluded)},
        "code_to_guideline": {"denominator": len(c), "verdicts": count(c),
                              "in_scope_business_atoms": len(in_scope),
                              "atoms_not_interpreted": len(not_interpreted),
                              "atoms_out_of_scope": (scope.get("atoms") or {}).get("business_out_of_scope")},
        "worst": worst([v["verdict"] for v in verdicts]) if verdicts else "미조사",
    }
