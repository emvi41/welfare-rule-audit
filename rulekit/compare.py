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
    if ref.get("kind") == "item":
        return ("item", _canon(d, ref["item"])), unit, {"kind": "item"}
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
        return v, u, {"kind": "db", "table": ref["table"], "column": ref["column"], "key": key,
                      "queried_at": hits[0].get("queried_at")}
    return None, unit, {"kind": ref.get("kind"), "missing": "알 수 없는 value_ref"}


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
    else:
        if ga.get("op") != ca.get("op") or str(gv) != str(cv):
            diffs.append({"field": "값", "guideline": [ga.get("op"), str(gv)], "code": [ca.get("op"), str(cv)]})
    return diffs, [], {"guideline": gprov, "code": cprov}


def eligibility(rule) -> tuple[bool, str | None]:
    """(compared, exclusion verdict). Missing-implementation is only claimed for system rules that oblige."""
    ex = B.exclusion(rule)
    if ex:
        return False, ex
    b = (rule.get("system_boundary") or {}).get("value")
    if b == "UNKNOWN" or b is None:
        return False, "판단 불가(경계 미확정)"
    return True, None


def run(work) -> dict:
    d = T.Dictionary.load(work)
    g_rules = store.read_jsonl(store.path(work, "guideline_rules"))
    c_rules = store.read_jsonl(store.path(work, "code_rules"))
    snap = Snapshot(store.read_json(store.path(work, "compare").parent / "db_snapshot.json", []))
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
        unknown_terms = [a.get("item") for a in g.get("atoms", []) if not d.known(str(a.get("item")))]
        if unknown_terms:
            verdicts.append(row | {"verdict": "판단 불가(용어 미확정)", "terms": unknown_terms})
            continue
        if not cands:
            if g.get("implementability") in ("SYSTEM", "PARTIAL_SYSTEM") and g.get("modality") != "PERMISSION":
                verdicts.append(row | {"verdict": "미구현 후보", "code_rules": []})
            else:
                verdicts.append(row | {"verdict": "적용 제외(재량·비시스템, 구현 없음)", "code_rules": []})
            continue
        diffs, unresolved, matched, missing, provenance = [], [], 0, [], []
        c_atoms = [(cid, i, a) for cid in cands for i, a in enumerate(c_by_id[cid].get("atoms", []))]
        for gi, ga in enumerate(g.get("atoms", [])):
            scored = sorted(((_match_score(d, ga, ca), cid, ci, ca) for cid, ci, ca in c_atoms), key=lambda x: -x[0])
            scored = [s for s in scored if s[0] >= 0]
            if not scored:
                missing.append(gi)
                continue
            best = None
            for _, cid, ci, ca in scored:
                dd, un, prov = compare_atom(d, ga, ca, snap)
                cand = (len(dd) + 10 * len(un), cid, ci, dd, un, prov)
                if best is None or cand[0] < best[0]:
                    best = cand
            _, cid, ci, dd, un, prov = best
            provenance.append({"guideline_atom": gi, "code_rule": cid, "code_atom": ci, "values": prov})
            if un:
                unresolved += [u | {"guideline_atom": gi, "code_rule": cid} for u in un]
            elif dd:
                diffs += [x | {"guideline_atom": gi, "code_rule": cid, "code_atom": ci} for x in dd]
            else:
                matched += 1
        if unresolved:
            v = "판단 불가(기준값 미확보)" if any(u["ref"].get("kind") == "db" for u in unresolved) else "판단 불가(값 미확정)"
        elif diffs:
            v = "불일치"
        elif missing:
            v = "부분 구현"
        else:
            v = "일치"
        verdicts.append(row | {"verdict": v, "code_rules": cands, "differences": diffs, "unresolved": unresolved,
                               "missing_atoms": missing, "matched_atoms": matched, "values": provenance})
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
    store.write_jsonl(store.path(work, "compare"), verdicts)
    store.write_json(store.path(work, "summary"), summary)
    return summary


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
