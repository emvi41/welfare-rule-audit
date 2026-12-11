"""What Qwen reads next in stage 2, and whether every business atom in scope was closed.

Qwen gets atoms grouped by the program that owns them (one method, one SQL statement), with the
program's call path from an entry point and the SQL columns it reads, and writes code rules
(rules.py format, source.atoms) or marks an atom non-business:
  code/assignments.jsonl  {"atom": "<atom id>", "class": "non_business", "reason": "페이지 번호 계산"}
"""
from __future__ import annotations

from . import store


def _closed(work) -> tuple[set, set]:
    assigned = set()
    for r in store.read_jsonl(store.path(work, "code_rules")):
        assigned |= set((r.get("source") or {}).get("atoms", []))
    non_business = {a.get("atom") for a in store.read_jsonl(store.path(work, "code_rules").parent / "assignments.jsonl")
                    if a.get("class") == "non_business" and (a.get("reason") or "").strip()}
    return assigned, non_business


def next_batch(work, limit_programs: int = 5) -> dict:
    scope = store.read_json(store.path(work, "code_scope"))
    if scope is None:
        raise FileNotFoundError("code/scope.json이 없습니다. 먼저 code scope를 실행하세요")
    from .codeatoms import AtomIndex
    index = AtomIndex(work)
    graph = store.read_json(store.path(work, "code_graph"), {"nodes": {}, "edges": []})
    assigned, non_business = _closed(work)
    open_ids = [i for i in scope["in_scope_atoms"] if i not in assigned and i not in non_business]
    groups = {}
    with index:
        for i in open_ids:
            a = index.get(i)
            if a:
                groups.setdefault(a["owner"], []).append(a)
    callees = {}
    for e in graph["edges"]:
        if e["to"].startswith("sql:"):
            callees.setdefault(e["from"], []).append(e["to"])
    out = []
    for owner in list(groups)[:limit_programs]:
        node = graph["nodes"].get(owner, {})
        item = {"program": owner, "file": node.get("file"), "line": node.get("line"),
                "atoms": [{k: a[k] for k in ("id", "kind", "line", "op", "text", "left", "right", "identifiers",
                                             "literals", "context", "constants") if k in a} for a in groups[owner]]}
        sqls = callees.get(owner, [])
        if sqls:
            item["reads_sql"] = [{"id": s, "tables": graph["nodes"].get(s, {}).get("tables"),
                                  "columns": graph["nodes"].get(s, {}).get("columns")} for s in sqls]
        if node.get("type") in ("sql", "plsql"):
            item["sql"] = {"tables": node.get("tables"), "columns": node.get("columns"), "binds": node.get("binds")}
        out.append(item)
    return {"open_atoms": len(open_ids), "open_programs": len(groups), "batch": out}


def coverage(work) -> dict:
    scope = store.read_json(store.path(work, "code_scope")) or {}
    assigned, non_business = _closed(work)
    in_scope = scope.get("in_scope_atoms", [])
    open_ids = [i for i in in_scope if i not in assigned and i not in non_business]
    return {"complete": not open_ids, "in_scope_business_atoms": len(in_scope),
            "in_rules": sum(1 for i in in_scope if i in assigned),
            "non_business": sum(1 for i in in_scope if i in non_business and i not in assigned),
            "open": len(open_ids), "open_atoms": open_ids[:200],
            "out_of_scope_business_atoms": (scope.get("atoms") or {}).get("business_out_of_scope"),
            "touching_unreached": len(scope.get("touching_unreached", [])),
            "touching_unreached_nodes": scope.get("touching_unreached", [])[:100]}
