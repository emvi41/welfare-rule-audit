"""Which code is compared with the guideline: entry points found from the data, checked against a list.

Three sources of entry points, all recorded:
  designated  screens/batches a person lists (optional)
  traced      found backwards from the business data: SQL statements that read or write the tables and
              columns of the guideline terms (and code atoms that use those columns), walked back along
              the call graph to screens, batches and URLs that nothing in the source calls
  all         every entry point in the source (screens, batches, unreferenced URLs)

The scope is the forward closure of designated ∪ traced. The report lists designated entries that touch
none of the data (likely a wrong designation) and traced entries nobody designated (likely a missed one).
Business atoms outside the scope are counted, not dropped: they are the code→guideline direction's
"not interpreted" remainder, and widening the trace (more terms/columns) is the way to bring them in.
"""
from __future__ import annotations

from collections import deque

from . import store, terms as T


def _adj(graph):
    fwd, rev = {}, {}
    for e in graph["edges"]:
        fwd.setdefault(e["from"], []).append(e["to"])
        rev.setdefault(e["to"], []).append(e["from"])
    return fwd, rev


def closure(graph, starts) -> set:
    fwd, _ = _adj(graph)
    seen, dq = set(starts), deque(starts)
    while dq:
        n = dq.popleft()
        for m in fwd.get(n, []):
            if m not in seen:
                seen.add(m)
                dq.append(m)
    return seen


def back_to_entries(graph, starts) -> tuple[set, dict]:
    """Entry nodes reachable backwards from the starts, with one path each (for the report)."""
    _, rev = _adj(graph)
    nodes = graph["nodes"]
    parent = {s: None for s in starts}
    dq = deque(starts)
    entries = set()
    while dq:
        n = dq.popleft()
        if nodes.get(n, {}).get("entry"):
            entries.add(n)
        preds = rev.get(n, [])
        if not preds and nodes.get(n, {}).get("type") in ("java", "js") and not nodes[n].get("entry"):
            entries.add(n)  # nothing calls it: an orphan program is its own entry (reported separately)
        for p in preds:
            if p not in parent:
                parent[p] = n
                dq.append(p)
    paths = {}
    for e in entries:
        path, x = [], e
        while x is not None and len(path) < 50:
            path.append(x)
            x = parent.get(x)
        paths[e] = path
    return entries, paths


def match_designated(graph, names) -> tuple[set, list]:
    """Graph nodes for designated names: a node id, a file path, a screen file name, a Class or Class.method."""
    nodes = graph["nodes"]
    found, missing = set(), []
    for raw in names:
        name = raw.strip()
        if not name:
            continue
        hits = {n for n in nodes if n == name}
        if not hits:
            low = name.lower()
            for nid, n in nodes.items():
                f = (n.get("file") or "").lower()
                tail = nid.split(":", 1)[-1].lower()
                if f == low or f.endswith("/" + low) or tail == low or tail.startswith(low + ".") or (
                        n.get("entry") and (f.rsplit("/", 1)[-1].split(".")[0] == low)):
                    hits.add(nid)
        if hits:
            found |= hits
        else:
            missing.append(name)
    return found, missing


def data_targets(dictionary: T.Dictionary | None, term_ids=(), columns=(), tables=()) -> dict:
    cols = {T.physical_key(c) for c in columns if c}
    for tid in term_ids:
        if dictionary is None:
            break
        t = dictionary.terms.get(dictionary.canonical(tid))
        if t:
            cols |= {T.physical_key(p) for p in t.get("physical", [])}
    return {"columns": sorted(c for c in cols if c), "tables": sorted({t.upper() for t in tables if t})}


def trace(graph, atoms, targets) -> dict:
    """Statements and atoms that touch the target columns/tables, and the entries they lead back to."""
    cols, tabs = set(targets["columns"]), set(targets["tables"])
    hits = set()
    why = {}
    for nid, n in graph["nodes"].items():
        if n["type"] != "sql":
            continue
        c = cols & {T.physical_key(x) for x in n.get("columns", [])}
        t = tabs & set(n.get("tables", []))
        if c or t:
            hits.add(nid)
            why[nid] = {"columns": sorted(c), "tables": sorted(t)}
    for a in atoms:
        ids = {T.physical_key(i) for i in a.get("identifiers", [])}
        c = cols & ids
        if c and a["owner"] in graph["nodes"]:
            hits.add(a["owner"])
            why.setdefault(a["owner"], {"columns": [], "tables": []})
            why[a["owner"]]["columns"] = sorted(set(why[a["owner"]]["columns"]) | c)
    entries, paths = back_to_entries(graph, hits)
    # a column read by a large share of all statements (audit columns, use flags) widens the scope to most
    # of the system: reported so the person can drop or narrow that term, never dropped silently
    sql_nodes = [n for n in graph["nodes"].values() if n["type"] == "sql"]
    share = {}
    for c in cols:
        k = sum(1 for n in sql_nodes if c in {T.physical_key(x) for x in n.get("columns", [])})
        share[c] = {"statements": k, "share": round(k / len(sql_nodes), 3) if sql_nodes else 0}
    wide = sorted(c for c, v in share.items() if v["share"] >= WIDE_SHARE)
    return {"touching": sorted(hits), "why": why, "entries": sorted(entries), "paths": paths,
            "column_share": share, "wide_columns": wide}


WIDE_SHARE = 0.05


def build(work, designated=(), term_ids=(), columns=(), tables=(), use_all_terms=False, all_code=False) -> dict:
    """all_code: every business atom of the whole source is in scope (the full ledger), traced entries still reported."""
    graph = store.read_json(store.path(work, "code_graph"))
    if graph is None:
        raise FileNotFoundError("code/graph.json이 없습니다. 먼저 code scan을 실행하세요")
    atoms = store.read_jsonl(store.path(work, "code_atoms"))
    d = T.Dictionary.load(work)
    if use_all_terms:
        term_ids = list(term_ids) + [tid for tid, t in d.terms.items() if not t.get("merged_into") and t.get("physical")]
    targets = data_targets(d, term_ids, columns, tables)
    des_nodes, des_missing = match_designated(graph, designated)
    tr = trace(graph, atoms, targets) if (targets["columns"] or targets["tables"]) else {
        "touching": [], "why": {}, "entries": [], "paths": {}, "column_share": {}, "wide_columns": []}
    traced = set(tr["entries"])
    scope_nodes = set(graph["nodes"]) if all_code else closure(graph, des_nodes | traced)
    des_entries = {n for n in des_nodes}
    des_touch = {}
    for n in des_entries:
        reach = closure(graph, {n})
        des_touch[n] = sorted(reach & set(tr["touching"]))
    business = [a for a in atoms if not a.get("technical")]
    in_scope = [a["id"] for a in business if a["owner"] in scope_nodes]
    out_scope = [a["id"] for a in business if a["owner"] not in scope_nodes]
    all_entries = sorted(n for n, v in graph["nodes"].items() if v.get("entry"))
    result = {
        "targets": targets,
        "designated": sorted(des_nodes), "designated_not_found": des_missing,
        "designated_without_data": sorted(n for n, t in des_touch.items() if not t and tr["touching"]),
        "traced_entries": sorted(traced),
        "traced_not_designated": sorted(traced - des_nodes) if designated else [],
        "trace_paths": {k: v for k, v in tr["paths"].items()},
        "touching": tr["touching"], "touch_reason": tr["why"],
        "column_share": tr["column_share"], "wide_columns": tr["wide_columns"],
        "scope_nodes": len(scope_nodes),
        "atoms": {"total": len(atoms), "technical": len(atoms) - len(business), "business": len(business),
                  "business_in_scope": len(in_scope), "business_out_of_scope": len(out_scope)},
        "entries_in_source": len(all_entries),
        "entries_reached": sorted(set(all_entries) & scope_nodes),
        "out_of_scope_programs": len({a["owner"] for a in business if a["owner"] not in scope_nodes}),
        "mode": "all_code" if all_code else "entries",
        "in_scope_atoms": in_scope,
    }
    store.write_json(store.path(work, "code_scope"), result)
    return result
