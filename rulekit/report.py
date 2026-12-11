"""Stage 3 report: one self-contained HTML file (no CDN, no other file), summary first, every rule one click deeper.

What a reader sees, top to bottom (user 12-11: easy to read and understand, deep and wide, not wordy, strongly
visual):
  1. state line: complete or not, what is still open (a run on open ledgers is marked, never shown as final)
  2. key numbers: two denominators (guideline→code, code→guideline), the worst findings first
  3. charts drawn here as inline SVG: verdicts by direction, coverage funnel of both sides, rule type × verdict
     heat map, where in the guideline the findings sit (page strip), which source areas hold them
  4. the findings list: filter by verdict / direction / text; each row opens into the evidence: guideline quote
     and pages, both rules' conditions side by side, the same input with the two different answers, the call
     path from the entry screen to the code line and its SQL tables, the criteria-table values with their query
     time, the table rows checked, where a 미구현 후보 was looked for
  5. excluded rules (linked systems, manual work) and how to read the verdicts

Every verdict is a candidate; a person confirms it. Data is embedded as JSON and drawn with textContent only, so
text from the guideline or the source cannot become markup.
"""
from __future__ import annotations

import html
import json
import re
from collections import Counter, deque
from datetime import datetime

from . import compare as C, store

FAMILY_ORDER = ["불일치", "미구현 후보", "부분 구현", "판단 불가", "미조사", "일치", "적용 제외"]
COLOR = {"불일치": "#d64545", "미구현 후보": "#e8833a", "부분 구현": "#e0b43c", "판단 불가": "#8a7fd6",
         "미조사": "#9aa0a6", "일치": "#3a9d5d", "적용 제외": "#5b8fd6"}
CODE_LABEL = {"불일치": "지침 근거 없음 후보", "일치": "대응 있음", "적용 제외": "적용 제외 대응"}
MEANING = [
    ("불일치", "같은 입력에 지침과 코드가 다른 답을 냅니다. 상세에 그 입력과 두 답이 있습니다."),
    ("미구현 후보", "시스템이 할 일인데 같은 용어의 코드 규칙을 찾지 못했습니다. 찾아본 범위가 함께 나옵니다."),
    ("부분 구현", "일부 조건·표 행만 코드에 있습니다."),
    ("판단 불가", "기준값·용어·경계가 확정되지 않아 비교하지 않았습니다. 사유가 함께 나옵니다."),
    ("일치", "조건·값·경계가 같습니다."),
    ("적용 제외", "연계 기관 시스템·수작업·재량의 몫이라 분모에서 뺐습니다."),
    ("지침 근거 없음 후보", "코드에만 있는 조건입니다(코드 → 지침)."),
]


def _e(x) -> str:
    return html.escape(str(x if x is not None else ""))


def _fam(v: str) -> str:
    return C.family(v or "미조사")


def _num(x):
    if isinstance(x, bool):
        return str(x)
    if isinstance(x, (int, float)) or (isinstance(x, str) and re.fullmatch(r"-?\d+(\.\d+)?", x)):
        f = float(x)
        return f"{int(f):,}" if f == int(f) else f"{f:,}"
    return str(x if x is not None else "")


def _pages(frag_ids, frag_page):
    out = []
    for f in frag_ids or []:
        p = frag_page.get(f)
        if p is None:
            m = re.match(r"p(\d+)\.", str(f))
            p = int(m.group(1)) if m else None
        if p is not None and p not in out:
            out.append(p)
    return sorted(out)


# ---------------------------------------------------------------- inline SVG charts
def _svg_direction_bars(g_counts: Counter, c_counts: Counter) -> str:
    rows = [("지침 → 코드", g_counts, False), ("코드 → 지침", c_counts, True)]
    w, lw, bh, gap = 760, 110, 30, 22
    h = len(rows) * (bh + gap) + 34
    out = [f'<svg viewBox="0 0 {w} {h}" class="chart" role="img" aria-label="방향별 판정 분포">']
    for i, (name, cnt, code) in enumerate(rows):
        y = 10 + i * (bh + gap)
        total = sum(cnt.values())
        out.append(f'<text x="0" y="{y + bh / 2 + 5}" class="lbl">{_e(name)}</text>')
        out.append(f'<text x="{w}" y="{y + bh / 2 + 5}" class="lbl" text-anchor="end">{total}건</text>')
        x, span = lw, w - lw - 50
        if not total:
            out.append(f'<rect x="{x}" y="{y}" width="{span}" height="{bh}" rx="4" fill="#eceff1"/>')
            continue
        for fam in FAMILY_ORDER:
            n = cnt.get(fam, 0)
            if not n:
                continue
            bw = span * n / total
            label = CODE_LABEL.get(fam, fam) if code else fam
            out.append(f'<rect x="{x:.1f}" y="{y}" width="{max(bw - 1, 1):.1f}" height="{bh}" fill="{COLOR[fam]}">'
                       f'<title>{_e(label)} {n}건 ({n * 100 / total:.0f}%)</title></rect>')
            if bw > 34:
                out.append(f'<text x="{x + bw / 2:.1f}" y="{y + bh / 2 + 5}" class="in" text-anchor="middle">{n}</text>')
            x += bw
    lx, ly = lw, h - 10
    for fam in FAMILY_ORDER:
        out.append(f'<rect x="{lx}" y="{ly - 9}" width="10" height="10" rx="2" fill="{COLOR[fam]}"/>'
                   f'<text x="{lx + 14}" y="{ly}" class="sm">{_e(fam)}</text>')
        lx += 14 + 12 * len(fam) + 16
    out.append("</svg>")
    return "".join(out)


def _svg_funnel(title: str, steps: list) -> str:
    """steps: [(label, count, note)] drawn as bars shrinking from the first (the denominator)."""
    w, bh, gap, lw = 360, 22, 8, 150
    h = len(steps) * (bh + gap) + 26
    top = max([s[1] for s in steps if isinstance(s[1], (int, float))] + [1])
    out = [f'<svg viewBox="0 0 {w} {h}" class="chart" role="img" aria-label="{_e(title)}">',
           f'<text x="0" y="14" class="ttl">{_e(title)}</text>']
    for i, (label, n, note) in enumerate(steps):
        y = 24 + i * (bh + gap)
        out.append(f'<text x="0" y="{y + 15}" class="sm">{_e(label)}</text>')
        if n is None:
            out.append(f'<text x="{lw}" y="{y + 15}" class="sm muted">모름</text>')
            continue
        bw = (w - lw - 50) * (n / top if top else 0)
        out.append(f'<rect x="{lw}" y="{y}" width="{max(bw, 2):.1f}" height="{bh}" rx="3" fill="#4a6fa5" '
                   f'opacity="{1 - i * 0.12:.2f}"><title>{_e(label)} {n:,} {_e(note or "")}</title></rect>')
        out.append(f'<text x="{lw + max(bw, 2) + 6:.1f}" y="{y + 15}" class="sm">{n:,}</text>')
    out.append("</svg>")
    return "".join(out)


def _svg_heatmap(rows: list) -> str:
    """rule_type × verdict family over guideline rules: where the findings cluster by kind of rule."""
    types = sorted({r["rt"] or "(없음)" for r in rows})
    if not types:
        return '<p class="muted">지침 규칙이 없습니다.</p>'
    fams = [f for f in FAMILY_ORDER if any(_fam(r["v"]) == f for r in rows)]
    cell = Counter((r["rt"] or "(없음)", _fam(r["v"])) for r in rows)
    mx = max(cell.values())
    cw, ch, lw, th = 84, 26, 150, 40
    w, h = lw + cw * len(fams) + 4, th + ch * len(types) + 4
    out = [f'<svg viewBox="0 0 {w} {h}" class="chart" role="img" aria-label="규칙 유형별 판정">']
    for j, f in enumerate(fams):
        out.append(f'<text x="{lw + j * cw + cw / 2}" y="{th - 10}" class="sm" text-anchor="middle">{_e(f)}</text>')
    for i, t in enumerate(types):
        y = th + i * ch
        out.append(f'<text x="{lw - 8}" y="{y + 17}" class="sm" text-anchor="end">{_e(t)}</text>')
        for j, f in enumerate(fams):
            n = cell.get((t, f), 0)
            op = 0.08 if not n else 0.25 + 0.75 * n / mx
            out.append(f'<rect x="{lw + j * cw + 1}" y="{y + 1}" width="{cw - 2}" height="{ch - 2}" rx="3" '
                       f'fill="{COLOR[f]}" opacity="{op:.2f}" class="hm" data-rt="{_e(t)}" data-fam="{_e(f)}">'
                       f'<title>{_e(t)} · {_e(f)} {n}건</title></rect>')
            if n:
                out.append(f'<text x="{lw + j * cw + cw / 2}" y="{y + 17}" class="in" text-anchor="middle">{n}</text>')
    out.append("</svg>")
    return "".join(out)


def _svg_page_strip(page_list: list, worst_by_page: dict, page_flags: dict) -> str:
    """Every guideline page as a thin column: colour = worst verdict of the rules quoting it; a mark under it =
    a page still open (held OCR, unmeasured, mismatch)."""
    if not page_list:
        return '<p class="muted">지침 장부가 없습니다.</p>'
    n = len(page_list)
    w = 980
    cw = max(w / n, 1.0)
    h = 74
    out = [f'<svg viewBox="0 0 {w} {h}" class="chart strip" role="img" aria-label="지침 쪽별 판정 위치" preserveAspectRatio="none">']
    for i, p in enumerate(page_list):
        x = i * cw
        fam = worst_by_page.get(p)
        fill = COLOR.get(fam, "#e6e9ec") if fam else "#eef0f2"
        out.append(f'<rect x="{x:.2f}" y="4" width="{max(cw - (0.4 if cw > 2 else 0), 0.6):.2f}" height="40" fill="{fill}"'
                   f' class="pg" data-page="{p}"><title>p.{p}{(" · " + _e(fam)) if fam else ""}'
                   f'{(" · " + _e(page_flags[p])) if p in page_flags else ""}</title></rect>')
        if p in page_flags:
            out.append(f'<rect x="{x:.2f}" y="48" width="{max(cw, 1.2):.2f}" height="6" fill="#222"/>')
    step = 50 if n > 300 else 20 if n > 100 else 5
    for i, p in enumerate(page_list):
        if p % step == 0 or n < 6:
            out.append(f'<text x="{i * cw:.1f}" y="70" class="sm">{p}</text>')
    out.append("</svg>")
    return "".join(out)


def _svg_areas(area_counts: dict) -> str:
    """Source areas (first folders of a file path) with their code-side verdicts, most findings first."""
    if not area_counts:
        return '<p class="muted">코드 규칙이 없습니다.</p>'
    items = sorted(area_counts.items(), key=lambda kv: (-(kv[1].get("불일치", 0) + kv[1].get("미구현 후보", 0)),
                                                        -sum(kv[1].values()), kv[0]))[:15]
    mx = max(sum(c.values()) for _, c in items)
    w, bh, gap, lw = 480, 18, 6, 190
    h = len(items) * (bh + gap) + 6
    out = [f'<svg viewBox="0 0 {w} {h}" class="chart" role="img" aria-label="소스 영역별 판정">']
    for i, (area, cnt) in enumerate(items):
        y = i * (bh + gap)
        out.append(f'<text x="{lw - 8}" y="{y + 13}" class="sm" text-anchor="end">{_e(area[-28:])}</text>')
        x = lw
        for fam in FAMILY_ORDER:
            k = cnt.get(fam, 0)
            if not k:
                continue
            bw = (w - lw - 40) * k / mx
            out.append(f'<rect x="{x:.1f}" y="{y}" width="{bw:.1f}" height="{bh}" fill="{COLOR[fam]}">'
                       f'<title>{_e(area)} · {_e(CODE_LABEL.get(fam, fam))} {k}</title></rect>')
            x += bw
        out.append(f'<text x="{x + 5:.1f}" y="{y + 13}" class="sm">{sum(cnt.values())}</text>')
    out.append("</svg>")
    return "".join(out)


# ---------------------------------------------------------------- facts gathered for the page
def _term_names(work) -> dict:
    t = store.read_json(store.path(work, "terms"), {}) or {}
    return {k: v.get("name") or k for k, v in (t.get("terms") or {}).items()}


def _atom_text(a: dict, names: dict) -> str:
    """'소득인정액 ≤ 3,044,848원  (조건: 가구원수 = 7)' from a rule atom."""
    if not isinstance(a, dict):
        return str(a)
    item = names.get(a.get("item"), a.get("item") or "")
    op = {"<=": "≤", ">=": "≥", "!=": "≠"}.get(a.get("op"), a.get("op") or "")
    ref = a.get("value_ref") or {}
    if "value" in a:
        val = _num(a["value"]) + (a.get("unit") or "")
    elif ref.get("kind") == "db":
        keys = ", ".join(f"{c}={names.get(v.get('item'), v.get('item')) if isinstance(v, dict) else v}"
                         for c, v in (ref.get("key") or {}).items())
        val = f"[DB {ref.get('table')}.{ref.get('column')}{(' · ' + keys) if keys else ''}]"
        if ref.get("multiplier"):
            val += f" × {ref['multiplier']}"
    elif ref.get("kind") == "table":
        val = f"[표 {len(ref.get('rows') or [])}행 · 키 {', '.join(names.get(k, k) for k in ref.get('keys') or [])}]"
    elif ref.get("kind") == "item":
        val = f"{names.get(ref.get('item'), ref.get('item'))}" + (f" × {ref['multiplier']}" if ref.get("multiplier") else "")
    elif ref.get("kind") == "expr":
        val = re.sub(r"(STD:[\w.-]+|PRJ-\d+)", lambda m: names.get(m.group(1), m.group(1)), ref.get("expr", ""))
    else:
        val = ""
    when = (a.get("context") or {}).get("when") or []
    cond = ", ".join(f"{names.get(w.get('item'), w.get('item'))} {w.get('op', '=')} {_num(w.get('value'))}" for w in when)
    return f"{item} {op} {val}".strip() + (f"  (조건: {cond})" if cond else "")


def _flow_index(work):
    """Multi-source BFS from the entry points over the call graph, once: parent links give the path from an
    entry (screen, URL, batch job) to any program; forward edges give the SQL each program runs."""
    g = store.read_json(store.path(work, "code_graph"), {}) or {}
    scope = store.read_json(store.path(work, "code_scope"), {}) or {}
    nodes = g.get("nodes") or {}
    fwd = {}
    for e in g.get("edges") or []:
        fwd.setdefault(e["from"], []).append((e["to"], e.get("via", "")))
    starts = list(scope.get("traced_entries") or scope.get("designated") or [])
    if not starts:
        targets = {e["to"] for e in g.get("edges") or []}
        starts = [n for n in fwd if n not in targets and str(n).startswith(("screen:", "job:", "url:", "batch:"))]
    parent = {s: None for s in starts}
    q = deque(starts)
    while q:
        n = q.popleft()
        for m, via in fwd.get(n, []):
            if m not in parent:
                parent[m] = (n, via)
                q.append(m)
    return nodes, fwd, parent


def _path_to(node, parent, limit=14):
    if node not in parent:
        return []
    out, n = [], node
    while n is not None and len(out) < limit:
        p = parent.get(n)
        out.append({"id": n, "via": p[1] if p else ""})
        n = p[0] if p else None
    return list(reversed(out))


def _node_label(nid: str, nodes: dict) -> dict:
    kind, _, rest = str(nid).partition(":")
    n = nodes.get(nid) or {}
    out = {"id": nid, "kind": kind, "name": rest or nid}
    if n.get("file"):
        out["at"] = f"{n['file']}:{n.get('line', '')}"
    if n.get("tables"):
        out["tables"] = n["tables"][:8]
    if n.get("writes"):
        out["writes"] = n["writes"][:8]
    return out


def _needed_atoms(work, ids: set) -> dict:
    """Only the atoms the code rules cite, read by streaming the ledger (it can hold millions of lines)."""
    out = {}
    p = store.path(work, "code_atoms")
    if not ids or not p.exists():
        return out
    with open(p, encoding="utf-8") as f:
        for line in f:
            if not line.strip():
                continue
            a = json.loads(line)
            if a.get("id") in ids:
                out[a["id"]] = {k: a.get(k) for k in ("file", "line", "owner", "kind", "op", "text")}
                if len(out) == len(ids):
                    break
    return out


def _gather(work) -> dict:
    verdicts = store.read_jsonl(store.path(work, "compare"))
    summary = store.read_json(store.path(work, "summary"), {}) or {}
    names = _term_names(work)
    g_rules = {r["rule_id"]: r for r in store.read_jsonl(store.path(work, "guideline_rules"))}
    c_rules = {r["rule_id"]: r for r in store.read_jsonl(store.path(work, "code_rules"))}
    led = store.read_json(store.path(work, "guideline_ledger"), {}) or {}
    frag_page = {f["id"]: f.get("page") for f in led.get("fragments") or []}
    atom_ids = {a for r in c_rules.values() for a in (r.get("source") or {}).get("atoms", [])}
    atoms = _needed_atoms(work, atom_ids)
    nodes, fwd, parent = _flow_index(work)

    def code_view(cid):
        r = c_rules.get(cid) or {}
        locs, flows = [], []
        for aid in (r.get("source") or {}).get("atoms", []):
            a = atoms.get(aid) or {}
            locs.append({"at": f"{a.get('file', '?')}:{a.get('line', '?')}", "text": a.get("text", ""),
                         "owner": a.get("owner", "")})
            owner = a.get("owner")
            if owner and not any(fl["owner"] == owner for fl in flows):
                path = [_node_label(x["id"], nodes) | {"via": x["via"]} for x in _path_to(owner, parent)]
                sql = [_node_label(m, nodes) | {"via": via} for m, via in fwd.get(owner, []) if str(m).startswith("sql:")]
                flows.append({"owner": owner, "path": path, "sql": sql[:6], "reached": owner in parent})
        return {"id": cid, "st": r.get("statement", ""), "atoms": [_atom_text(a, names) for a in r.get("atoms") or []],
                "locs": locs, "flows": flows}

    rows, page_worst = [], {}
    for v in verdicts:
        d = v["direction"]
        fam = _fam(v["verdict"])
        r = (g_rules if d == "guideline_to_code" else c_rules).get(v["rule_id"]) or {}
        src = v.get("source") or {}
        pages = _pages(src.get("fragments"), frag_page) if d == "guideline_to_code" else []
        eff = r.get("effect") or {}
        row = {"id": v["rule_id"], "d": "g" if d == "guideline_to_code" else "c", "v": v["verdict"], "f": fam,
               "st": v.get("statement") or r.get("statement", ""), "q": src.get("quote", ""), "pg": pages,
               "rt": r.get("rule_type", ""), "as": r.get("aspect", ""),
               "bd": (r.get("system_boundary") or {}).get("value", v.get("boundary", "")),
               "sys": (r.get("system_boundary") or {}).get("system", ""),
               "why": (r.get("system_boundary") or {}).get("reason", ""),
               "atoms": [_atom_text(a, names) for a in r.get("atoms") or []],
               "eff": f"{names.get(eff.get('item'), eff.get('item'))} = {eff.get('value')}" if eff else ""}
        if d == "guideline_to_code":
            row["code"] = [code_view(c) for c in v.get("code_rules") or []]
            row["diffs"] = [{"field": x.get("field"), "g": x.get("guideline"), "c": x.get("code"),
                             "row": x.get("table_row"), "note": x.get("note"), "cr": x.get("code_rule"),
                             "samples": x.get("samples") or ([x["sample"]] if x.get("sample") else [])}
                            for x in v.get("differences") or []]
            row["unres"] = [{"side": u.get("side"), "why": u.get("reason"), "row": u.get("table_row")}
                            for u in v.get("unresolved") or []]
            row["pairs"] = [{"cr": p.get("code_rule"), "v": p.get("verdict"), "eff": p.get("effect"),
                             "n": len(p.get("differences") or [])} for p in v.get("pairs") or []]
            row["vals"] = list(v.get("values") or [])
            tables = []
            for p in v.get("pairs") or []:
                for t in p.get("table") or []:
                    if isinstance(t, dict):
                        tables.append({"cr": p.get("code_rule"), "rows": t.get("rows") or [],
                                       "struct": (t.get("layer") or {}).get("structure"),
                                       "extra": ((t.get("layer") or {}).get("values") or {}).get("db_rows_not_in_guideline") or [],
                                       "excluded": t.get("excluded")})
            row["tables"] = tables
            row["missing_rows"] = v.get("missing_table_rows")
            row["searched"] = v.get("scope_searched")
            row["ocr"] = v.get("ocr_quality") or []
            for p in pages:
                cur = page_worst.get(p)
                if fam != "적용 제외" and (cur is None or FAMILY_ORDER.index(fam) < FAMILY_ORDER.index(cur)):
                    page_worst[p] = fam
        else:
            row["code"] = [code_view(v["rule_id"])]
            row["grs"] = v.get("guideline_rules") or []
        rows.append(row)

    flags = {}
    for p in led.get("pages") or []:
        q = (p.get("quality") or {}).get("gate")
        if q in ("hold", "missing"):
            flags[p["page"]] = "OCR 보류" if q == "hold" else "원문 없음"
        elif p.get("measured") is False:
            flags[p["page"]] = "글자 수 측정 없음"
        elif p.get("expected_chars") is not None and p.get("fragment_chars") is not None \
                and p["expected_chars"] != p["fragment_chars"]:
            flags[p["page"]] = "글자 수 불일치"
    page_list = sorted({p["page"] for p in led.get("pages") or []} | set(page_worst))

    scope = store.read_json(store.path(work, "code_scope"), {}) or {}
    at = scope.get("atoms") or {}
    frs = led.get("fragments") or []
    assigned = {a.get("fragment"): a.get("class") for a in store.read_jsonl(store.path(work, "guideline_assign"))}
    gs = summary.get("guideline_to_code", {})
    g_funnel = [("지침 쪽", len(led.get("pages") or []), ""), ("조각", len(frs), ""),
                ("규칙 조각", sum(1 for f in frs if assigned.get(f["id"]) == "rule"), ""),
                ("지침 규칙", len(g_rules), ""), ("대조 대상(분모)", gs.get("denominator", 0), "적용 제외 뺌")]
    c_funnel = [("코드 원자 전체", at.get("total"), ""), ("업무 원자", at.get("business"), "기술 원자 뺌"),
                ("범위 안 업무 원자", at.get("business_in_scope"), "진입점에서 닿음"),
                ("코드 규칙", len(c_rules), ""),
                ("지침과 대응", sum(1 for r in rows if r["d"] == "c" and r["f"] == "일치"), "")]
    area = {}
    for r in rows:
        if r["d"] != "c":
            continue
        for cv in r["code"]:
            for loc in cv["locs"][:1]:
                parts = loc["at"].split(":")[0].split("/")
                key = "/".join(parts[:2]) if len(parts) > 2 else parts[0]
                area.setdefault(key, Counter())[r["f"]] += 1
    snap = store.read_json(store.path(work, "compare").parent / "db_snapshot.json", []) or []
    return {"rows": rows, "summary": summary, "page_list": page_list, "page_worst": page_worst, "flags": flags,
            "g_funnel": g_funnel, "c_funnel": c_funnel, "areas": area, "scope": scope,
            "snapshot_times": sorted({s.get("queried_at") for s in snap if s.get("queried_at")}),
            "snapshot_rows": len(snap)}


# ---------------------------------------------------------------- page
CSS = """
:root{--ink:#1f2933;--muted:#6b7785;--line:#dfe3e8;--bg:#f6f7f9;--card:#fff}
*{box-sizing:border-box}body{margin:0;font:14px/1.55 'Malgun Gothic','Apple SD Gothic Neo','Noto Sans KR',sans-serif;color:var(--ink);background:var(--bg)}
header{background:#1f3a5f;color:#fff;padding:18px 28px}header h1{margin:0;font-size:21px}header .sub{opacity:.8;font-size:13px;margin-top:4px}
main{max-width:1180px;margin:0 auto;padding:18px 22px 60px}
section{background:var(--card);border:1px solid var(--line);border-radius:10px;padding:16px 18px;margin:14px 0}
h2{font-size:16px;margin:0 0 10px}h3{font-size:14px;margin:14px 0 6px}
.state{border-radius:8px;padding:10px 14px;font-weight:600}.state.ok{background:#e6f4ea;color:#1e6b3a}.state.open{background:#fff4d6;color:#7a5600;border:1px solid #e0b43c}
.state ul{margin:6px 0 0 18px;font-weight:400}
.kpis{display:grid;grid-template-columns:repeat(auto-fit,minmax(150px,1fr));gap:10px;margin-bottom:8px}
.kpi{border:1px solid var(--line);border-radius:8px;padding:10px 12px;cursor:pointer;background:#fff}.kpi:hover{border-color:#8aa}
.kpi .n{font-size:26px;font-weight:700}.kpi .t{font-size:12px;color:var(--muted)}.kpi i{display:inline-block;width:9px;height:9px;border-radius:2px;margin-right:5px}
.grid2{display:grid;grid-template-columns:1fr 1fr;gap:14px}@media(max-width:860px){.grid2{grid-template-columns:1fr}}
.chart{width:100%;height:auto}.chart .lbl{font-size:13px;fill:var(--ink)}.chart .sm{font-size:11px;fill:#3d4852}.chart .in{font-size:12px;fill:#fff;font-weight:700}
.chart .ttl{font-size:13px;font-weight:700;fill:var(--ink)}.chart .muted,.muted{color:var(--muted);fill:var(--muted)}
.strip{height:90px}.hm,.pg{cursor:pointer}.hm:hover,.pg:hover{stroke:#000;stroke-width:1}
.tools{display:flex;flex-wrap:wrap;gap:6px;align-items:center;margin-bottom:10px}
.chip{border:1px solid var(--line);border-radius:14px;padding:3px 10px;background:#fff;cursor:pointer;font-size:12px}
.chip.on{background:#1f3a5f;color:#fff;border-color:#1f3a5f}.chip i{display:inline-block;width:8px;height:8px;border-radius:50%;margin-right:4px}
input[type=search]{flex:1;min-width:200px;padding:6px 10px;border:1px solid var(--line);border-radius:6px;font:inherit}
.row{border:1px solid var(--line);border-left-width:6px;border-radius:6px;margin:6px 0;background:#fff}
.row>.hd{display:grid;grid-template-columns:78px 150px 1fr 140px;gap:10px;padding:8px 10px;cursor:pointer;align-items:center}
.row>.hd:hover{background:#fafbfc}.badge{font-size:12px;font-weight:700;padding:2px 8px;border-radius:10px;color:#fff;white-space:nowrap;overflow:hidden;text-overflow:ellipsis}
.rid{font-family:Consolas,monospace;font-weight:700}.where{font-size:12px;color:var(--muted);text-align:right;overflow:hidden;text-overflow:ellipsis;white-space:nowrap}
.bd{display:none;border-top:1px dashed var(--line);padding:10px 14px 14px}.row.open>.bd{display:block}
.quote{border-left:3px solid #9fb3c8;background:#f4f7fa;padding:6px 10px;margin:6px 0;white-space:pre-wrap}
.vs{display:grid;grid-template-columns:1fr 1fr;gap:10px}.vs>div{border:1px solid var(--line);border-radius:6px;padding:8px 10px}
@media(max-width:860px){.vs{grid-template-columns:1fr}.row>.hd{grid-template-columns:70px 1fr}.row>.hd .where{display:none}}
.vs h4{margin:0 0 6px;font-size:13px}.mono{font-family:Consolas,monospace;font-size:12.5px}
table.t{border-collapse:collapse;width:100%;margin:6px 0;font-size:13px}table.t td,table.t th{border:1px solid var(--line);padding:4px 7px;text-align:left;vertical-align:top}
table.t th{background:#f1f3f5}td.bad{background:#fde8e8}td.good{background:#e8f5ec}
.flow{display:flex;flex-wrap:wrap;align-items:center;gap:4px;margin:6px 0}.node{border:1px solid #b8c4d0;border-radius:6px;padding:3px 8px;background:#f8fafc;font-size:12px}
.node b{font-size:10.5px;color:#fff;background:#5f7d95;border-radius:3px;padding:0 4px;margin-right:4px}.node.hit{border-color:#d64545;background:#fff1f1}
.node.sql b{background:#7b5ea7}.arrow{color:#8796a5;font-size:12px;text-align:center}.arrow small{display:block;font-size:9.5px;line-height:1;color:#a0aab4}
.legend li{margin:3px 0}.more{display:block;margin:10px auto;padding:6px 18px;border:1px solid var(--line);border-radius:6px;background:#fff;cursor:pointer}
footer{color:var(--muted);font-size:12px;text-align:center;margin-top:20px}
@media print{.tools,.more{display:none}.bd{display:block!important}body{background:#fff}}
"""

JS = r"""
const D=JSON.parse(document.getElementById('data').textContent);
const COLOR=D.color, ORDER=D.order;
const st={dir:'all',fam:new Set(),q:'',page:null,rt:null,shown:60};
function el(t,a,...k){const e=document.createElement(t);if(a)for(const[x,y]of Object.entries(a)){if(x==='cls')e.className=y;else if(x==='style')e.style.cssText=y;else e.setAttribute(x,y)}
 for(const c of k){if(c==null)continue;e.append(c instanceof Node?c:document.createTextNode(String(c)))}return e}
function num(x){if(typeof x==='number'||(/^-?\d+(\.\d+)?$/.test(String(x))))return Number(x).toLocaleString('ko-KR');return x==null?'':(Array.isArray(x)?x.map(num).join(' '):(typeof x==='object'?Object.entries(x).map(([k,v])=>k+'='+num(v)).join(', '):String(x)))}
function match(r){if(st.dir!=='all'&&r.d!==st.dir)return false;if(st.fam.size&&!st.fam.has(r.f))return false;
 if(st.page!==null&&!(r.pg||[]).includes(st.page))return false;if(st.rt!==null&&(r.rt||'(없음)')!==st.rt)return false;
 if(st.q){const s=(r.id+' '+r.st+' '+r.q+' '+r.v+' '+(r.code||[]).map(c=>c.locs.map(l=>l.at).join(' ')).join(' ')).toLowerCase();if(!s.includes(st.q))return false}return true}
function render(){const box=document.getElementById('list');box.textContent='';
 const rows=D.rows.filter(match).sort((a,b)=>ORDER.indexOf(a.f)-ORDER.indexOf(b.f)||(a.d<b.d?-1:a.d>b.d?1:0)||(a.id<b.id?-1:1));
 document.getElementById('count').textContent=rows.length+'건'+(st.page!==null?` · p.${st.page}`:'')+(st.rt!==null?` · ${st.rt}`:'');
 for(const r of rows.slice(0,st.shown))box.append(rowEl(r));
 if(rows.length>st.shown){const b=el('button',{cls:'more'},`${rows.length-st.shown}건 더 보기`);b.onclick=()=>{st.shown+=100;render()};box.append(b)}}
function rowEl(r){const c=COLOR[r.f]||'#999';const w=el('div',{cls:'row',style:`border-left-color:${c}`});
 const where=r.d==='g'?(r.pg&&r.pg.length?'p.'+r.pg.join(', '):''):((r.code[0]||{}).locs||[]).map(l=>l.at).slice(0,1).join('');
 const hd=el('div',{cls:'hd'},el('span',{cls:'rid'},r.id),el('span',{cls:'badge',style:`background:${c}`,title:r.v},r.v),el('span',null,r.st),el('span',{cls:'where',title:where},(r.d==='g'?'지침→코드 ':'코드→지침 ')+where));
 const bd=el('div',{cls:'bd'});let built=false;hd.onclick=()=>{if(!built){detail(r,bd);built=true}w.classList.toggle('open')};w.append(hd,bd);return w}
function flowEl(fl){const f=el('div',{cls:'flow'});
 if(!fl.path.length)f.append(el('span',{cls:'muted'},'진입점에서 닿는 경로가 없습니다(범위 밖이거나 연결 미해결).'));
 fl.path.forEach((n,i)=>{if(i)f.append(el('span',{cls:'arrow'},'→',el('small',null,n.via)));f.append(el('span',{cls:'node'+(n.id===fl.owner?' hit':''),title:(n.at||n.id)},el('b',null,n.kind),n.name))});
 for(const s of fl.sql){f.append(el('span',{cls:'arrow'},'→',el('small',null,s.via||'sql')));f.append(el('span',{cls:'node sql',title:s.at||''},el('b',null,'SQL'),s.name+(s.tables?` [${s.tables.join(', ')}]`:'')+(s.writes&&s.writes.length?` ✎${s.writes.join(', ')}`:'')))}
 return f}
function codeBox(cv){const d=el('div');d.append(el('div',null,el('span',{cls:'rid'},cv.id+' '),cv.st));
 if(cv.atoms.length){const u=el('ul');cv.atoms.forEach(a=>u.append(el('li',{cls:'mono'},a)));d.append(u)}
 for(const l of cv.locs)d.append(el('div',{cls:'mono'},'▸ '+l.at+'  ',el('span',{cls:'muted'},l.text)));
 for(const fl of cv.flows)d.append(flowEl(fl));return d}
function table(head,rows){const t=el('table',{cls:'t'});t.append(el('tr',null,...head.map(h=>el('th',null,h))));for(const r of rows){const tr=el('tr');r.forEach(x=>{if(x&&typeof x==='object'&&'v' in x){tr.append(el('td',{cls:x.cls||''},x.v))}else tr.append(el('td',null,x))});t.append(tr)}return t}
function detail(r,bd){
 if(r.d==='g'){
  bd.append(el('h3',null,'지침'),el('div',{cls:'quote'},r.q||'(인용 없음)'),el('div',{cls:'muted'},(r.pg.length?'쪽 '+r.pg.join(', ')+' · ':'')+(r.rt||'')+(r.bd?' · 경계 '+r.bd+(r.sys?' ('+r.sys+')':''):'')+(r.why?' · '+r.why:'')));
  const vs=el('div',{cls:'vs'});const gl=el('div',null,el('h4',null,'지침 규칙의 조건'));const u=el('ul');r.atoms.forEach(a=>u.append(el('li',{cls:'mono'},a)));gl.append(u);if(r.eff)gl.append(el('div',{cls:'mono'},'⇒ '+r.eff));
  const cd=el('div',null,el('h4',null,'코드 규칙'));if(!r.code.length)cd.append(el('div',{cls:'muted'},'대응하는 코드 규칙 없음'));r.code.forEach(cv=>cd.append(codeBox(cv)));vs.append(gl,cd);bd.append(vs);
  const smp=[];for(const x of r.diffs)for(const s of x.samples||[])smp.push([x.field,x.row||'',num(s.input),{v:String(s.guideline)},{v:String(s.code),cls:'bad'},x.cr||'']);
  if(smp.length)bd.append(el('h3',null,'같은 입력, 다른 답'),table(['차이','표 행','입력','지침','코드','코드 규칙'],smp));
  const df=r.diffs.filter(x=>!(x.samples||[]).length);if(df.length)bd.append(el('h3',null,'차이'),table(['항목','지침','코드','표 행','설명'],df.map(x=>[x.field,num(x.g),num(x.c),x.row||'',x.note||''])));
  const vr=[];for(const v of r.vals||[]){const c=(v.values||{}).code||{};if(c.kind==='db')vr.push([c.table+'.'+c.column,num(c.key),c.missing?{v:c.missing,cls:'bad'}:{v:'스냅샷 행 있음',cls:'good'},c.queried_at||''])}
  if(vr.length)bd.append(el('h3',null,'기준값 (oracle19c-mcp 조회)'),table(['테이블.컬럼','키','값','조회 시각'],vr));
  for(const t of r.tables){bd.append(el('h3',null,'표 행 대조 · '+(t.cr||'')));if(t.excluded){bd.append(el('div',{cls:'muted'},t.excluded));continue}
   if(t.struct)bd.append(el('div',{cls:'mono muted'},'조회 키 지침 '+num(t.struct.guideline_keys)+' / 코드 '+num(Object.keys(t.struct.code_keys||{}))+(t.struct.year_columns&&t.struct.year_columns.length?' · 연도 컬럼 '+t.struct.year_columns.map(y=>y.column+(y.certain?'(확정)':'(이름만)')).join(', '):'')+(t.struct.year_independent?' · 연도 무관':'')));
   bd.append(table(['행','지침 값','DB 값','같음','조회 시각'],t.rows.map(x=>[x.key+(x.derived?' (산식)':''),x.derived?{v:num(x.guideline)+' = '+x.derived,cls:''}:num(x.guideline),x.code==null?{v:'없음',cls:'bad'}:num(x.code),x.same===null?{v:'판단 불가',cls:'bad'}:x.same?{v:'같음',cls:'good'}:{v:'다름',cls:'bad'},x.queried_at||''])));
   if(t.extra.length)bd.append(el('div',{cls:'muted'},'DB에만 있는 행: '+t.extra.map(e=>num(e.key)+' → '+num(e.value)).join(' · ')))}
  if(r.missing_rows)bd.append(el('h3',null,'코드가 다루지 않는 표 행'),el('div',{cls:'mono'},num(r.missing_rows)));
  if(r.unres.length)bd.append(el('h3',null,'판단하지 못한 이유'),table(['쪽','사유','표 행'],r.unres.map(u=>[u.side==='code'?'코드':'지침',u.why,u.row||''])));
  if(r.pairs.length>1)bd.append(el('h3',null,'코드 규칙별 결과'),table(['코드 규칙','결과','효과','차이 수'],r.pairs.map(p=>[p.cr,p.v,p.eff||'',p.n])));
  if(r.searched){const s=r.searched;bd.append(el('h3',null,'찾아본 범위'),el('div',{cls:'mono'},`방식 ${s.mode} · 프로그램 ${num(s.programs)} · 닿은 진입점 ${num(s.entries_reached)}/${num(s.entries_in_source)} · 범위 안 업무 원자 ${num(s.business_atoms_in_scope)} · 범위 밖 ${num(s.business_atoms_out_of_scope)}`))}
  if(r.ocr.length)bd.append(el('div',{cls:'muted'},'OCR 품질: '+r.ocr.map(o=>'p.'+o.page+' '+o.gate).join(', ')));
 }else{
  r.code.forEach(cv=>bd.append(el('h3',null,'코드'),codeBox(cv)));
  bd.append(el('h3',null,'대응 지침 규칙'),el('div',{cls:'mono'},r.grs.length?r.grs.join(', '):'없음: 지침에서 근거를 찾지 못한 조건입니다'));
 }}
function setDir(d){st.dir=d;st.shown=60;document.querySelectorAll('[data-dir]').forEach(b=>b.classList.toggle('on',b.dataset.dir===d));render()}
function toggleFam(f){st.fam.has(f)?st.fam.delete(f):st.fam.add(f);st.shown=60;document.querySelectorAll('[data-fam-chip]').forEach(b=>b.classList.toggle('on',st.fam.has(b.dataset.famChip)));render()}
function clearAll(){st.fam.clear();st.page=null;st.rt=null;st.q='';document.getElementById('q').value='';document.querySelectorAll('[data-fam-chip]').forEach(b=>b.classList.remove('on'));setDir('all')}
function go(){document.getElementById('findings').scrollIntoView({behavior:'smooth'})}
document.querySelectorAll('[data-dir]').forEach(b=>b.onclick=()=>setDir(b.dataset.dir));
document.querySelectorAll('[data-fam-chip]').forEach(b=>b.onclick=()=>toggleFam(b.dataset.famChip));
document.getElementById('q').oninput=e=>{st.q=e.target.value.trim().toLowerCase();st.shown=60;render()};
document.getElementById('clear').onclick=clearAll;
document.querySelectorAll('.kpi[data-go]').forEach(k=>k.onclick=()=>{const [d,f]=k.dataset.go.split('|');clearAll();setDir(d);if(f)toggleFam(f);go()});
document.querySelectorAll('.pg').forEach(p=>p.onclick=()=>{clearAll();st.page=Number(p.dataset.page);setDir('g');go()});
document.querySelectorAll('.hm').forEach(h=>h.onclick=()=>{clearAll();st.rt=h.dataset.rt;setDir('g');toggleFam(h.dataset.fam);go()});
render();
"""


def _state_html(summary: dict) -> str:
    rd = summary.get("readiness") or {}
    open_ = rd.get("open") or {}
    if not summary.get("incomplete"):
        return '<div class="state ok">두 장부(지침 조각·코드 원자)가 닫힌 뒤의 대조입니다. 판정은 후보이며 확정은 담당자가 합니다.</div>'
    lines = []
    gl = open_.get("guideline")
    if isinstance(gl, dict):
        lines.append(f"지침: 배정 안 된 조각 {gl.get('open_fragments_count', 0)}, 닫히지 않은 표지 {gl.get('open_markers_count', 0)}, "
                     f"풀리지 않은 참조 {gl.get('open_references_count', 0)}, 문제 {gl.get('problems_count', 0)}")
        for k, name in (("missing_source_pages", "원문 미확보 쪽"), ("held_pages", "OCR 보류 쪽"),
                        ("unmeasured_pages", "글자 수를 잴 수 없는 쪽"), ("char_accounting_mismatch_pages", "글자 수 불일치 쪽")):
            if gl.get(k):
                lines.append(f"{name}: {', '.join(map(str, gl[k][:30]))}")
    elif gl:
        lines.append(f"지침: {gl}")
    cd = open_.get("code")
    if isinstance(cd, dict):
        lines.append(f"코드: 배정 안 된 범위 안 원자 {cd.get('open_atoms', 0)}, 진입점에서 닿지 않는 데이터 접근 {cd.get('touching_unreached', 0)}")
    elif cd:
        lines.append(f"코드: {cd}")
    if open_.get("rules"):
        lines.append(f"규칙 검사: 문제 {open_['rules'].get('problems', 0)}, 용어 문제 {open_['rules'].get('term_problems', 0)}")
    return ('<div class="state open">미완료 상태의 대조입니다. 아래 항목이 닫히기 전의 판정은 확정할 수 없습니다.<ul>'
            + "".join(f"<li>{_e(x)}</li>" for x in lines) + "</ul></div>")


def _ranges(pages) -> str:
    """[1,2,3,7,8] -> '1-3, 7-8쪽'."""
    ps = sorted({int(x) for x in pages})
    out, start = [], None
    for i, x in enumerate(ps):
        if start is None:
            start = x
        if i + 1 == len(ps) or ps[i + 1] != x + 1:
            out.append(f"{start}" if start == x else f"{start}-{x}")
            start = None
    return ", ".join(out) + "쪽"


def build(work) -> str:
    g = _gather(work)
    rows, summary = g["rows"], g["summary"]
    gc = Counter(r["f"] for r in rows if r["d"] == "g")
    cc = Counter(r["f"] for r in rows if r["d"] == "c")
    gs, cs = summary.get("guideline_to_code", {}), summary.get("code_to_guideline", {})

    def kpi(n, title, fam, go):
        col = COLOR.get(fam, "#1f2933")
        return (f'<div class="kpi" data-go="{_e(go)}"><div class="n" style="color:{col}">{n:,}</div>'
                f'<div class="t"><i style="background:{col}"></i>{_e(title)}</div></div>')
    same_input = sum(1 for r in rows if r["d"] == "g" for x in r.get("diffs") or [] if x.get("samples"))
    kpis = "".join([
        kpi(gs.get("denominator", 0), "지침 규칙(대조 대상)", None, "g|"),
        kpi(gc.get("불일치", 0), "불일치", "불일치", "g|불일치"),
        kpi(gc.get("미구현 후보", 0), "미구현 후보", "미구현 후보", "g|미구현 후보"),
        kpi(gc.get("부분 구현", 0), "부분 구현", "부분 구현", "g|부분 구현"),
        kpi(gc.get("판단 불가", 0), "판단 불가", "판단 불가", "g|판단 불가"),
        kpi(gc.get("일치", 0), "일치", "일치", "g|일치"),
        kpi(cc.get("불일치", 0), "지침 근거 없음 후보(코드→지침)", "불일치", "c|불일치"),
        kpi(gs.get("excluded", 0), "적용 제외(연계·수작업)", "적용 제외", "g|적용 제외"),
    ])
    times = g["snapshot_times"]
    sub_note = (f"같은 입력에 다른 답을 낸 차이 {same_input}건 · 기준값 스냅샷 {g['snapshot_rows']}행"
                + (f" (조회 {times[0]}" + (f" ~ {times[-1]}" if len(times) > 1 else "") + ")" if times else ""))
    chips = "".join(f'<span class="chip" data-fam-chip="{_e(f)}"><i style="background:{COLOR[f]}"></i>{_e(f)}</span>'
                    for f in FAMILY_ORDER if gc.get(f) or cc.get(f))
    excluded = [r for r in rows if r["d"] == "g" and r["f"] == "적용 제외"]
    ex_rows = "".join(f"<tr><td class='mono'>{_e(r['id'])}</td><td>{_e(r['v'])}</td><td>{_e(r['st'])}</td>"
                      f"<td>{_e(r['why'])}</td><td>{_e(', '.join(map(str, r['pg'])))}</td></tr>" for r in excluded)
    ex_html = ("<table class='t'><tr><th>규칙</th><th>판정</th><th>내용</th><th>사유</th><th>쪽</th></tr>" + ex_rows
               + "</table>") if excluded else "<p class='muted'>없음</p>"
    legend = "".join(f'<li><b style="color:{COLOR.get(C.family(k), "#333")}">{_e(k)}</b> · {_e(t)}</li>' for k, t in MEANING)
    scope = g["scope"]
    scope_line = (f"코드 범위: {scope.get('mode', '모름')} · 지정 진입점 {len(scope.get('designated') or [])} · "
                  f"소스에서 찾은 진입점 {scope.get('entries_in_source', 0)} · 닿은 진입점 {len(scope.get('entries_reached') or [])} · "
                  f"진입점에서 닿지 않는 데이터 접근 {len(scope.get('touching_unreached') or [])}") if scope else "코드 범위 없음"

    led = store.read_json(store.path(work, "guideline_ledger"), {}) or {}
    ranges = []
    for doc, info in sorted((led.get("docs") or {}).items()):
        pr, cnt = info.get("page_range"), info.get("page_count")
        what = (f"{pr}쪽" if isinstance(pr, str) else _ranges(pr)) if pr else "전체"
        ranges.append(f"{doc or '지침'}: {what}" + (f" (문서 {cnt}쪽 중)" if cnt else ""))
    range_line = "지침 감사 범위 " + (" · ".join(ranges) if ranges else "모름") + \
        " (범위 밖 쪽은 대조하지 않았습니다)" if any((i or {}).get("page_range") for i in (led.get("docs") or {}).values()) \
        else "지침 감사 범위 " + (" · ".join(ranges) if ranges else "모름")

    data = {"rows": rows, "color": COLOR, "order": FAMILY_ORDER}
    data_json = (json.dumps(data, ensure_ascii=False).replace("&", "\\u0026").replace("<", "\\u003c")
                 .replace(">", "\\u003e"))
    now = datetime.now().strftime("%Y-%m-%d %H:%M")

    page = f"""<!DOCTYPE html><html lang="ko"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>지침·코드 대조 결과</title><style>{CSS}</style></head><body>
<header><h1>지침·코드 대조 결과</h1><div class="sub">만든 시각 {_e(now)} · 판정은 도구의 후보이며 확정은 담당자가 합니다</div></header>
<main>
<section>{_state_html(summary)}</section>
<section><h2>한눈에</h2><div class="kpis">{kpis}</div><p class="muted">{_e(sub_note)}</p>
{_svg_direction_bars(gc, cc)}</section>
<section><h2>어디까지 봤나</h2><div class="grid2">{_svg_funnel("지침", g["g_funnel"])}{_svg_funnel("소스", g["c_funnel"])}</div>
<p class="muted">{_e(range_line)}</p><p class="muted">{_e(scope_line)}</p></section>
<section><h2>지침의 어디에서 나왔나</h2><p class="muted">쪽마다 그 쪽을 인용한 규칙의 가장 나쁜 판정 색입니다. 아래 검은 표시는 사람이 볼 쪽(OCR 보류·글자 수 측정 없음·불일치)입니다. 쪽을 누르면 그 쪽의 규칙만 봅니다.</p>
{_svg_page_strip(g["page_list"], g["page_worst"], g["flags"])}</section>
<section><div class="grid2"><div><h2>규칙 유형별 판정</h2>{_svg_heatmap([r for r in rows if r["d"] == "g"])}</div>
<div><h2>소스 영역별 판정(코드 → 지침)</h2>{_svg_areas(g["areas"])}</div></div></section>
<section id="findings"><h2>판정 목록 <span id="count" class="muted"></span></h2>
<div class="tools"><span class="chip on" data-dir="all">전체</span><span class="chip" data-dir="g">지침 → 코드</span><span class="chip" data-dir="c">코드 → 지침</span>
{chips}<input id="q" type="search" placeholder="규칙 ID·문장·파일 경로 검색"><span class="chip" id="clear">초기화</span></div>
<div id="list"></div></section>
<section><h2>적용 제외 ({len(excluded)}건)</h2>{ex_html}</section>
<section><h2>판정 읽는 법</h2><ul class="legend">{legend}</ul>
<p class="muted">분모: 지침 → 코드는 적용 제외를 뺀 지침 규칙 {gs.get('denominator', 0)}건, 코드 → 지침은 코드 규칙 {cs.get('denominator', 0)}건입니다.
범위 안 업무 원자 {cs.get('in_scope_business_atoms', 0)}개 중 해석되지 않은 원자 {cs.get('atoms_not_interpreted', 0)}개, 범위 밖 업무 원자 {cs.get('atoms_out_of_scope', 0)}개.</p></section>
<footer>rulekit · 이 파일 하나로 열립니다(인터넷 불필요)</footer>
</main>
<script type="application/json" id="data">{data_json}</script>
<script>{JS}</script>
</body></html>
"""
    store.write_if_changed(store.path(work, "report"), page)
    return str(store.path(work, "report"))
