"""규칙군 대응표(설계도 §10.2 3-9): 규칙군마다 판정 구분별 수와 양방향 덮인 비율.

규칙군은 1단계가 만든 묶음(`groups`: 개요 맨 위 제목 · 효과 용어@단계 · 사업, §8)을 쓴다. 묶음이 없거나 묶음에 들지 않는
판정은 (효과 용어@단계, 사업)으로 묶는다. 코드 단독 판정도 같은 (효과, 사업)의 규칙군에 넣어 한 줄에서 양쪽을 본다.

- 지침 → 코드 덮인 비율: 지침 결정 함수(적용 제외 빼고) 중 코드 규칙이 짝으로 든 것의 비율
- 코드 → 지침 덮인 비율: 코드 결정 함수 중 지침 규칙이 짝으로 든 것의 비율
분모가 0이면 비율은 없음(null)이다.

결정 함수 하나가 여러 묶음의 규칙을 모을 수 있다(개요 항목 둘에 걸친 조건 등). 그 판정은 가장 앞 묶음에 속하고
(`family`, 셈·덮인 비율은 여기서만 한다), 다른 묶음에는 함께 보이는 판정(`shared`)으로 건다(그 묶음 ID는 판정의 `families`에 적음).
판정이 하나도 없는 묶음도 줄로 남긴다(판정 0, 비율 없음) — 그 묶음이 어디서 판정되는지 함께 보이는 판정으로 안다.
"""
from __future__ import annotations

from collections import Counter

from .base import C_NOT_COMPARED, C_UNIMPL, CATEGORIES


def _effect_key(fn: str, rules) -> tuple:
    """판정 이름(`용어=값@단계`, `code:…`, `rule:ID`)과 든 규칙의 맥락에서 (효과@단계, 사업)."""
    name = fn[5:] if fn.startswith("code:") else fn
    name = name.split("#", 1)[0]
    term, _, stage = name.partition("@")
    term = term.split("=", 1)[0]
    prg = None
    for r in rules:
        ctx = (r.get("context") if isinstance(r, dict) else None) or {}
        if ctx.get("program"):
            prg = ctx["program"]
            break
    return (f"{term}@{stage}" if stage else term, prg or "")


def _rate(a: int, b: int):
    return None if b == 0 else round(a / b, 4)


def make(records: list, groups: list | None, rule_data: dict) -> list:
    """records: `records.make` 결과(각각에 `family`를 채운다), groups: 1단계 규칙군 목록 또는 None,
    rule_data: 규칙 ID → 규칙 dict. 돌려줌: 규칙군 행 목록(이름 순)."""
    by_rule: dict = {}
    for i, g in enumerate(groups or ()):
        for rid in g.get("rules") or ():
            by_rule.setdefault(rid, i)
    fams: dict = {}
    eff_fam: dict = {}

    def fam(key, name, outline, effect, program):
        if key not in fams:
            fams[key] = {"name": name, "outline": outline, "effect": effect, "program": program, "records": [],
                         "shared": []}
        return key

    for i, g in enumerate(groups or ()):
        key = ("g", i)
        fam(key, g.get("outline") or g.get("effect") or "", g.get("outline") or "", g.get("effect") or "",
            g.get("program") or "")
        eff_fam.setdefault((g.get("effect") or "", g.get("program") or ""), key)
    for r in records:
        gids = [x["rule"] for x in r.get("guide") or ()]
        hit = sorted({by_rule[x] for x in gids if x in by_rule})
        if hit:
            key = ("g", hit[0])
            for h in hit[1:]:
                fams[("g", h)]["shared"].append(r)
        else:
            rules = [rule_data.get(x["rule"]) or {} for x in (r.get("guide") or []) + (r.get("code") or [])]
            ek = _effect_key(r["function"], rules)
            key = eff_fam.get(ek)
            if key is None:
                key = fam(("e",) + ek, ek[0] + (f" · {ek[1]}" if ek[1] else ""), "", ek[0], ek[1])
                eff_fam[ek] = key
        fams[key]["records"].append(r)
    out = []
    for key in sorted(fams, key=lambda k: (fams[k]["name"], fams[k]["program"], str(k))):
        f = fams[key]
        cnt = Counter(r["category"] for r in f["records"])
        g_fn = [r for r in f["records"] if r.get("guide") and r["category"] != C_NOT_COMPARED]
        g_ok = [r for r in g_fn if r.get("code") and r["category"] != C_UNIMPL]
        c_fn = [r for r in f["records"] if r.get("code")]
        c_ok = [r for r in c_fn if r.get("guide")]
        fid = f"F{len(out) + 1:04d}"
        for r in f["records"]:
            r["family"] = fid
        for r in f["shared"]:
            r.setdefault("families", [])
            r["families"].append(fid)
        out.append({"id": fid, "name": f["name"], "outline": f["outline"], "effect": f["effect"],
                    "program": f["program"], "total": len(f["records"]), "shared": len(f["shared"]),
                    "by_category": {c: cnt[c] for c in CATEGORIES if cnt[c]},
                    "guide_functions": len(g_fn), "guide_covered": len(g_ok), "guide_rate": _rate(len(g_ok), len(g_fn)),
                    "code_functions": len(c_fn), "code_covered": len(c_ok), "code_rate": _rate(len(c_ok), len(c_fn))})
    return out


def members(records: list, families: list) -> dict:
    """규칙군 ID → 펼칠 때 보일 판정(제 판정 + 함께 보이는 판정), 판정 순서 그대로."""
    out = {f["id"]: [] for f in families}
    for r in records:
        out[r["family"]].append(r)
        for fid in r.get("families") or ():
            out[fid].append(r)
    return out


def totals(families: list) -> dict:
    s = {k: sum(f[k] for f in families) for k in ("guide_functions", "guide_covered", "code_functions", "code_covered")}
    s["guide_rate"] = _rate(s["guide_covered"], s["guide_functions"])
    s["code_rate"] = _rate(s["code_covered"], s["code_functions"])
    return s


__all__ = ["make", "members", "totals"]
