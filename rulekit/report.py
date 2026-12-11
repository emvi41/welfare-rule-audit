"""One static HTML page: two denominators, verdicts by colour, differences with a sample row."""
from __future__ import annotations

import html

from . import compare as C, store

COLOURS = {"불일치": "#f9bebe", "미구현 후보": "#f7d9ca", "부분 구현": "#f9dca4", "판단 불가": "#e4deff",
           "미조사": "#e0e0e0", "일치": "#caecc8", "적용 제외": "#cce3fd"}


def _e(x) -> str:
    return html.escape(str(x if x is not None else ""))


def build(work) -> str:
    verdicts = store.read_jsonl(store.path(work, "compare"))
    summary = store.read_json(store.path(work, "summary"), {})
    g = [v for v in verdicts if v["direction"] == "guideline_to_code"]
    c = [v for v in verdicts if v["direction"] == "code_to_guideline"]
    gs, cs = summary.get("guideline_to_code", {}), summary.get("code_to_guideline", {})

    def rows(items, cols):
        out = []
        order = {s: i for i, s in enumerate(C.SEVERITY)}
        for v in sorted(items, key=lambda v: (order.get(C.family(v["verdict"]), 99), v["rule_id"])):
            fam = C.family(v["verdict"])
            cells = "".join(f"<td>{_e(fn(v))}</td>" for _, fn in cols)
            out.append(f'<tr style="background:{COLOURS.get(fam, "#fff")}">{cells}</tr>')
        head = "".join(f"<th>{_e(h)}</th>" for h, _ in cols)
        return f"<table><thead><tr>{head}</tr></thead><tbody>{''.join(out)}</tbody></table>"

    def diff_text(v):
        parts = []
        for d in v.get("differences", []) or []:
            s = f"{d['field']}: 지침 {d.get('guideline')} / 코드 {d.get('code')}"
            if d.get("sample"):
                sm = d["sample"]
                s += f" (입력 {sm['input']}: 지침 {sm['guideline']}, 코드 {sm['code']})"
            parts.append(s)
        for u in v.get("unresolved", []) or []:
            parts.append(f"{u['side']}: {u['reason']}")
        if v.get("missing_atoms"):
            parts.append(f"대응 없는 원자 {v['missing_atoms']}")
        return "; ".join(parts)

    def src(v):
        s = v.get("source") or {}
        return ", ".join(s.get("fragments", []) or s.get("atoms", []))

    g_table = rows(g, [("규칙", lambda v: v["rule_id"]), ("판정", lambda v: v["verdict"]),
                       ("내용", lambda v: v.get("statement")), ("차이·사유", diff_text),
                       ("지침 위치", src), ("코드 규칙", lambda v: ", ".join(v.get("code_rules", []) or []))])
    c_table = rows(c, [("규칙", lambda v: v["rule_id"]), ("판정", lambda v: v["verdict"]),
                       ("내용", lambda v: v.get("statement")), ("코드 위치", src),
                       ("지침 규칙", lambda v: ", ".join(v.get("guideline_rules", []) or []))])

    def counts(s):
        return " · ".join(f"{_e(k)} {n}" for k, n in sorted((s.get("verdicts") or {}).items()))

    page = f"""<!DOCTYPE html><html lang="ko"><head><meta charset="utf-8"><title>지침·코드 대조 결과</title>
<style>body{{font-family:'Malgun Gothic',sans-serif;margin:24px;font-size:14px}}table{{border-collapse:collapse;width:100%;margin:8px 0 24px}}
td,th{{border:1px solid #bbb;padding:4px 6px;vertical-align:top}}th{{background:#f3f3f3}}.n{{font-size:20px;font-weight:bold}}</style></head><body>
<h1>지침·코드 대조 결과</h1>
<p>판정은 도구의 후보이며 확정은 담당자가 한다.</p>
<h2>지침 → 코드</h2><p class="n">대상 규칙 {gs.get('denominator', 0)}건</p><p>{counts(gs)}</p>
<p>적용 제외 {gs.get('excluded', 0)}건(연계 시스템·수작업·재량): {counts({'verdicts': gs.get('excluded_verdicts', {})})}</p>
{g_table}
<h2>코드 → 지침</h2><p class="n">코드 규칙 {cs.get('denominator', 0)}건</p><p>{counts(cs)}</p>
<p>범위 안 업무 원자 {cs.get('in_scope_business_atoms', 0)}개 중 해석되지 않은 원자 {cs.get('atoms_not_interpreted', 0)}개,
범위 밖 업무 원자 {cs.get('atoms_out_of_scope', 0)}개</p>
{c_table}
</body></html>
"""
    store.write_if_changed(store.path(work, "report"), page)
    return str(store.path(work, "report"))
