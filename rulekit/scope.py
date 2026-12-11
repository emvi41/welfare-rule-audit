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


def closure(graph, starts, adj=None) -> set:
    fwd = (adj or _adj(graph))[0]
    return _walk(fwd, starts)


def _walk(step, starts) -> set:
    seen, dq = set(starts), deque(starts)
    while dq:
        n = dq.popleft()
        for m in step.get(n, []):
            if m not in seen:
                seen.add(m)
                dq.append(m)
    return seen


def back_to_entries(graph, starts, adj=None) -> tuple[set, dict]:
    """Entry nodes reachable backwards from the starts, with one path each (for the report). A start or a
    program that nothing calls and that is not an entry is its own entry (orphan), so its code is not lost."""
    _, rev = adj or _adj(graph)
    nodes = graph["nodes"]
    parent = {s: None for s in starts}
    dq = deque(starts)
    entries = set()
    while dq:
        n = dq.popleft()
        if nodes.get(n, {}).get("entry"):
            entries.add(n)
        preds = rev.get(n, [])
        if not preds and nodes.get(n, {}).get("type") in ("java", "js", "sql", "plsql") and not nodes[n].get("entry"):
            entries.add(n)  # nothing calls it: an orphan program or statement is its own entry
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


def trace(graph, atoms, targets, adj=None) -> dict:
    """Statements and atoms that touch the target columns/tables, and the entries they lead back to."""
    cols, tabs = set(targets["columns"]), set(targets["tables"])
    hits = set()
    why = {}
    for nid, n in graph["nodes"].items():
        if n["type"] not in ("sql", "plsql"):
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
    entries, paths = back_to_entries(graph, hits, adj)
    # a column read by a large share of all statements (audit columns, use flags) widens the scope to most
    # of the system: reported so the person can drop or narrow that term, never dropped silently
    sql_nodes = [n for n in graph["nodes"].values() if n["type"] in ("sql", "plsql")]
    count = {}
    for n in sql_nodes:
        for c in cols & {T.physical_key(x) for x in n.get("columns", [])}:
            count[c] = count.get(c, 0) + 1
    share = {c: {"statements": count.get(c, 0), "share": round(count.get(c, 0) / len(sql_nodes), 3) if sql_nodes else 0}
             for c in cols}
    wide = sorted(c for c, v in share.items() if v["share"] >= WIDE_SHARE)
    return {"touching": sorted(hits), "why": why, "entries": sorted(entries), "paths": paths,
            "column_share": share, "wide_columns": wide}


WIDE_SHARE = 0.05


def rule_term_ids(work, d) -> list[str]:
    """Terms the guideline rules compare (TARGET and not-yet-decided boundary): tracing only these keeps a
    100,000-file trace to the data the guideline speaks about."""
    out = set()
    for r in store.read_jsonl(store.path(work, "guideline_rules")):
        if ((r.get("system_boundary") or {}).get("value") or "UNKNOWN") not in ("TARGET", "UNKNOWN"):
            continue
        for a in r.get("atoms", []) or []:
            for k in ("item", "unit"):
                v = a.get(k)
                if isinstance(v, str) and d.known(v):
                    out.add(d.canonical(v))
        eff = r.get("effect") or {}
        if isinstance(eff.get("item"), str) and d.known(eff["item"]):
            out.add(d.canonical(eff["item"]))
    return sorted(out)


def build(work, designated=(), term_ids=(), columns=(), tables=(), use_all_terms=False, all_code=False,
          rule_terms=False) -> dict:
    """all_code: every business atom of the whole source is in scope (the full ledger), traced entries still reported.
    Every node that touches the data is in scope even when no entry reaches it (touching_unreached)."""
    graph = store.read_json(store.path(work, "code_graph"))
    if graph is None:
        raise FileNotFoundError("code/graph.json이 없습니다. 먼저 code scan을 실행하세요")
    atoms_path = store.path(work, "code_atoms")  # streamed, never held as a list (re-review M5)
    d = T.Dictionary.load(work)
    if use_all_terms:
        term_ids = list(term_ids) + [tid for tid, t in d.terms.items() if not t.get("merged_into") and t.get("physical")]
    if rule_terms:
        term_ids = list(term_ids) + rule_term_ids(work, d)
    targets = data_targets(d, term_ids, columns, tables)
    adj = _adj(graph)
    des_nodes, des_missing = match_designated(graph, designated)
    tr = trace(graph, store.iter_jsonl(atoms_path), targets, adj) if (targets["columns"] or targets["tables"]) else {
        "touching": [], "why": {}, "entries": [], "paths": {}, "column_share": {}, "wide_columns": []}
    traced = set(tr["entries"])
    touching = set(tr["touching"])
    reached = closure(graph, des_nodes | traced, adj)
    touching_unreached = sorted(touching - reached)
    scope_nodes = set(graph["nodes"]) if all_code else reached | _walk(adj[0], touching)
    # nodes from which some touching node can be reached: one reverse walk instead of one walk per designation
    leads_to_data = _walk(adj[1], touching)
    total = technical = out_scope = 0
    in_scope, out_owners = [], set()
    for a in store.iter_jsonl(atoms_path):
        total += 1
        if a.get("technical"):
            technical += 1
        elif a["owner"] in scope_nodes:
            in_scope.append(a["id"])
        else:
            out_scope += 1
            out_owners.add(a["owner"])
    all_entries = sorted(n for n, v in graph["nodes"].items() if v.get("entry"))
    result = {
        "targets": targets,
        "designated": sorted(des_nodes), "designated_not_found": des_missing,
        "designated_without_data": sorted(n for n in des_nodes if n not in leads_to_data) if touching else [],
        "traced_entries": sorted(traced),
        "traced_not_designated": sorted(traced - des_nodes) if designated else [],
        "trace_paths": {k: v for k, v in tr["paths"].items()},
        "touching": tr["touching"], "touch_reason": tr["why"], "touching_unreached": touching_unreached,
        "rule_terms": rule_term_ids(work, d) if rule_terms else None,
        "column_share": tr["column_share"], "wide_columns": tr["wide_columns"],
        "scope_nodes": len(scope_nodes),
        "atoms": {"total": total, "technical": technical, "business": total - technical,
                  "business_in_scope": len(in_scope), "business_out_of_scope": out_scope},
        "entries_in_source": len(all_entries),
        "entries_reached": sorted(set(all_entries) & scope_nodes),
        "out_of_scope_programs": len(out_owners),
        "mode": "all_code" if all_code else "entries",
        "in_scope_atoms": in_scope,
    }
    store.write_json(store.path(work, "code_scope"), result)
    return result
