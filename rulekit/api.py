"""Every operation the skill can call, shared by the command line (cli.py) and the MCP server (mcp_server.py).

Each function takes the work folder first and returns a JSON-serialisable dict.
"""
from __future__ import annotations

import re
import time
from pathlib import Path

from . import boundary as B, codeatoms, coderules, compare as CMP, guideline as G, jobs, report, rules as R, scope as S
from . import store, terms as T


def _list(x):
    if x is None:
        return []
    return x if isinstance(x, list) else [x]


# ----- terms
def terms_import(work, file, kind="term", map=None):
    d = T.Dictionary.load(work)
    mapping = dict(m.split("=", 1) for m in _list(map)) if map and not isinstance(map, dict) else (map or {})
    res = d.import_records(T.records_from_file(file), kind=kind, mapping=mapping)
    d.save(work)
    if res.get("auto_promoted"):
        res["rules_rewritten"] = _rewrite_rules(work, d)
    return res | {"terms": sum(1 for t in d.terms.values() if t["status"] == "standard"), "words": len(d.words)}


def terms_resolve(work, words):
    d = T.Dictionary.load(work)
    return {"results": [d.resolve(w) for w in _list(words)]}


def terms_add(work, name, synonyms=None, physical=None, note=None):
    d = T.Dictionary.load(work)
    r = d.add_provisional(name, _list(synonyms), _list(physical), note)
    d.save(work)
    return r


def terms_alias(work, id, alias, kind="synonym"):
    d = T.Dictionary.load(work)
    d.add_alias(id, alias, kind)
    d.save(work)
    return {"ok": True, "id": d.canonical(id), "alias": alias, "kind": kind}


def terms_promote(work, provisional, standard):
    d = T.Dictionary.load(work)
    d.promote(provisional, standard)
    d.save(work)
    return {"ok": True, "provisional": provisional, "standard": d.canonical(standard),
            "rules_rewritten": _rewrite_rules(work, d)}


def _rewrite_rules(work, d) -> int:
    rewritten = 0
    for key in ("guideline_rules", "code_rules"):
        rows = store.read_jsonl(store.path(work, key))
        if rows:
            rewritten += T.check_rules(d, rows, rewrite=True)["rewritten"]
            store.write_jsonl(store.path(work, key), rows)
    return rewritten


def terms_list(work, status=None, limit=200):
    d = T.Dictionary.load(work)
    rows = [t for t in d.terms.values() if not t.get("merged_into") and (not status or t["status"] == status)]
    return {"count": len(rows), "terms": rows[:limit], "words": len(d.words)}


def terms_check(work, rewrite=False):
    d = T.Dictionary.load(work)
    out = {}
    all_rules = []
    for key in ("guideline_rules", "code_rules"):
        rows = store.read_jsonl(store.path(work, key))
        all_rules += rows
        if rewrite:
            T.check_rules(d, rows, rewrite=True)
            store.write_jsonl(store.path(work, key), rows)
    out = T.check_rules(d, all_rules)
    out["provisional_terms"] = sum(1 for t in d.terms.values() if t["status"] == "provisional" and not t.get("merged_into"))
    return out


# ----- stage 1
def guideline_ingest(work, pages, previous_work=None, doc="", page_count=None, page_range=None):
    """Build (or rebuild) one document's fragment ledger. Other documents in the same work folder are kept.
    Assignments whose fragment no longer exists (its text changed) move to assignments.stale.jsonl and are
    reported, with the rules that cite those fragments, so nothing silently points at different text.

    page_count: the document's page count, for input that does not carry it (a folder of transcriptions,
    another JSON). local-ocr's pages.json carries the PDF's own count; a different number given here is an error."""
    cfg = B.load_config(work)
    src = G.load_document(pages)
    doc = doc or ""
    if page_count is not None:
        page_count = int(page_count)
        if page_count < 1:
            raise ValueError("page_count는 1 이상입니다")
        if src.get("page_count") and src["page_count"] != page_count:
            raise ValueError(f"page_count {page_count}이(가) PDF 쪽 수 {src['page_count']}와 다릅니다")
    count = src.get("page_count") or page_count
    new = G.build_ledger(src["pages"], hint_fn=lambda t: B.hints(t, cfg), doc=doc, page_count=count,
                         page_range=G.parse_page_range(page_range))
    new["docs"][doc].update({"source_file": str(pages), "schema": src["schema"], "extractor_doc_id": src["doc_id"],
                             "page_count_from": "pdf" if src.get("page_count") else ("argument" if count else None),
                             "source_sha256": src.get("source_sha256")})
    old = store.read_json(store.path(work, "guideline_ledger"))
    ledger = G.merge_ledger(old, new, doc)
    store.write_json(store.path(work, "guideline_ledger"), ledger)
    ids = {f["id"] for f in ledger["fragments"]}
    assigns = store.read_jsonl(store.path(work, "guideline_assign"))
    stale = [a for a in assigns if a.get("fragment") not in ids]
    if stale:
        store.write_jsonl(store.path(work, "guideline_assign"), [a for a in assigns if a.get("fragment") in ids])
        prev = store.read_jsonl(store.path(work, "guideline_assign_stale"))
        store.write_jsonl(store.path(work, "guideline_assign_stale"), prev + stale)
    stale_ids = {a.get("fragment") for a in stale}
    rules_stale = [r["rule_id"] for r in store.read_jsonl(store.path(work, "guideline_rules"))
                   if set((r.get("source") or {}).get("fragments", [])) - ids]
    states = G.page_states(ledger, store.read_jsonl(store.path(work, "page_confirmations")))
    out = {"doc": doc, "pages": len(new["pages"]), "fragments": len(new["fragments"]),
           "markers": sum(len(f["markers"]) for f in new["fragments"]),
           "empty_pages": [p["page"] for p in new["pages"] if p["empty"]],
           "page_count": count, "page_range": new["docs"][doc]["page_range"],
           "pages_outside_range": new["docs"][doc]["pages_outside_range"][:100],
           "page_gaps": new["docs"][doc]["page_gaps"],
           "other_docs_kept": sorted(k for k in ledger.get("docs", {}) if k != doc),
           "stale_assignments": sorted(stale_ids)[:100], "stale_assignments_count": len(stale_ids),
           "rules_citing_missing_fragments": rules_stale[:100],
           **{k: v[:100] for k, v in states.items() if k != "confirmed_pages"}}
    if previous_work:
        prev_led = store.read_json(store.path(previous_work, "guideline_ledger"), {"fragments": []})
        prev_as = store.read_jsonl(store.path(previous_work, "guideline_assign"))
        prev_rules = {r["rule_id"]: r for r in store.read_jsonl(store.path(previous_work, "guideline_rules"))}
        res = G.reuse_previous(new, prev_led, prev_as)
        remap = {a["reused_from"]: a["fragment"] for a in res["reused"]}
        copied = []
        for r in prev_rules.values():
            fr = (r.get("source") or {}).get("fragments", [])
            if fr and all(f in remap for f in fr):
                nr = dict(r)
                nr["source"] = dict(r["source"], fragments=[remap[f] for f in fr])
                ev = (nr.get("system_boundary") or {}).get("evidence")
                if ev and ev.get("fragment") in remap:
                    nr["system_boundary"] = dict(nr["system_boundary"], evidence=dict(ev, fragment=remap[ev["fragment"]]))
                nr["reused_from_edition"] = str(previous_work)
                copied.append(nr)
        keep_ids = {r["rule_id"] for r in copied}
        reused = [a for a in res["reused"] if all(rid in keep_ids for rid in a.get("rules", []) or [])]
        _upsert(store.path(work, "guideline_assign"), reused, "fragment")
        _upsert(store.path(work, "guideline_rules"), copied, "rule_id")
        out["reused_fragments"] = len(reused)
        out["changed_fragments"] = len(new["fragments"]) - len(reused)
        out["reused_rules"] = len(copied)
    return out


def guideline_confirm_page(work, page, kind, reason, by, doc=""):
    """A person's confirmation of one page, for its text as it is now (a later re-extraction that changes the
    page text voids it). kind: checked (read against the page image) | no_text (the page has no text to
    take) | unmeasured_ok (a transcription nothing can count; the person vouches for completeness)."""
    if kind not in G.CONFIRM_KINDS:
        return {"ok": False, "error": f"kind는 {G.CONFIRM_KINDS} 중 하나"}
    if not (reason or "").strip() or not (by or "").strip():
        return {"ok": False, "error": "reason과 by(확인한 사람)가 필요합니다"}
    led = store.read_json(store.path(work, "guideline_ledger"), {"pages": [], "docs": {}})
    page = int(page)
    row = next((p for p in led["pages"] if p.get("doc", "") == (doc or "") and p["page"] == page), None)
    gap = page in ((led.get("docs") or {}).get(doc or "", {}).get("page_gaps") or [])
    if row is None and not gap:
        return {"ok": False, "error": f"장부에 없는 쪽: {doc or ''}/{page}"}
    fp = row["fingerprint"] if row else store.fingerprint("")
    rec = {"doc": doc or "", "page": page, "kind": kind, "reason": reason, "by": by, "fingerprint": fp,
           "at": time.strftime("%Y-%m-%dT%H:%M:%S")}
    rows = [c for c in store.read_jsonl(store.path(work, "page_confirmations"))
            if not (c.get("doc", "") == rec["doc"] and c.get("page") == page)]
    store.write_jsonl(store.path(work, "page_confirmations"), rows + [rec])
    return {"ok": True, "confirmed": rec}


def guideline_next(work, limit=20, page=None, doc=None):
    led = store.read_json(store.path(work, "guideline_ledger"))
    if led is None:
        raise FileNotFoundError("guideline/ledger.json이 없습니다. 먼저 guideline ingest를 실행하세요")
    batch = G.next_batch(led, store.read_jsonl(store.path(work, "guideline_assign")), limit, page, doc)
    return {"count": len(batch), "fragments": batch}


def guideline_assign(work, assignments):
    led = store.read_json(store.path(work, "guideline_ledger"), {"fragments": []})
    ids = {f["id"] for f in led["fragments"]}
    rows = _list(assignments)
    bad = [a.get("fragment") for a in rows if a.get("fragment") not in ids]
    if bad:
        return {"ok": False, "error": f"장부에 없는 조각: {bad[:10]}"}
    n = _upsert(store.path(work, "guideline_assign"), rows, "fragment")
    return {"ok": True, "saved": n}


def guideline_coverage(work):
    led = store.read_json(store.path(work, "guideline_ledger"))
    if led is None:
        raise FileNotFoundError("guideline/ledger.json이 없습니다. 먼저 guideline ingest를 실행하세요")
    return G.coverage(led, store.read_jsonl(store.path(work, "guideline_assign")),
                      store.read_jsonl(store.path(work, "guideline_rules")),
                      store.read_jsonl(store.path(work, "page_confirmations")))


# ----- stage 2
def code_scan(work, root, include=None, exclude=None):
    t0 = time.time()
    res = codeatoms.scan(root, work, include=_list(include) or None, exclude=_list(exclude) or None)
    return res | {"seconds": round(time.time() - t0, 2)}


def code_db_source_put(work, rows, queried_at, query=""):
    """PL/SQL text read with the Oracle MCP (SELECT ... FROM ALL_SOURCE, read-only) for the functions and
    procedures that SQL calls with no source file: kept with when and how it was read, scanned next time."""
    try:
        return {"ok": True} | codeatoms.db_source_put(work, _list(rows), queried_at, query)
    except ValueError as e:
        return {"ok": False, "error": str(e)}


def source_config(kit_root=None):
    """skills/rule-audit/source.json: where stage 2 gets the source (a local clone first, else the GitLab MCP,
    read-only). A value set by the user; the tool never connects to the repository itself."""
    p = Path(kit_root or Path(__file__).resolve().parent.parent) / "skills" / "rule-audit" / "source.json"
    return store.read_json(p) or {}


def code_source_put(work, files, repo, commit_sha, ref="", fetched_at=""):
    """Files read through the GitLab MCP (read-only tools) kept under code/source_cache/<commit>/<path> with a
    manifest (repo, ref, commit, when, digest), so a scan of that folder names the exact commit it read."""
    import base64
    if not re.fullmatch(r"[0-9a-fA-F]{7,64}", str(commit_sha or "")):
        return {"ok": False, "error": "commit_sha(커밋 SHA)가 필요합니다: 어느 커밋을 읽었는지 남깁니다"}
    if not fetched_at:
        return {"ok": False, "error": "fetched_at(가져온 시각)이 필요합니다"}
    root = store.path(work, "code_source_cache") / str(commit_sha)[:12]
    mp = root.parent / f"{root.name}.manifest.json"
    manifest = store.read_json(mp) or {"repo": repo, "ref": ref, "commit_sha": commit_sha, "files": {}}
    if manifest.get("commit_sha") != commit_sha or manifest.get("repo") != repo:
        return {"ok": False, "error": "같은 폴더에 다른 저장소·커밋이 있습니다"}
    out, refused = [], []
    for f in _list(files):
        rel = str(f.get("path") or "").replace("\\", "/").lstrip("/")
        if not rel or any(part in ("", ".", "..") for part in rel.split("/")) or ":" in rel:
            refused.append({"path": f.get("path"), "why": "경로가 올바르지 않습니다"})
            continue
        if "content" in f:
            data = str(f["content"]).encode("utf-8")
        elif "content_base64" in f:
            data = base64.b64decode(f["content_base64"])
        else:
            refused.append({"path": rel, "why": "content 또는 content_base64가 없습니다"})
            continue
        dst = root / rel
        dst.parent.mkdir(parents=True, exist_ok=True)
        dst.write_bytes(data)
        manifest["files"][rel] = {"sha256": store.file_digest(dst), "bytes": len(data), "fetched_at": fetched_at}
        out.append(rel)
    store.write_json(mp, manifest)
    return {"ok": not refused, "root": str(root), "written": len(out), "refused": refused,
            "files_total": len(manifest["files"]), "next": f"code scan --root {root}"}


def code_scope(work, entries=None, entries_file=None, terms=None, columns=None, tables=None, all_terms=False,
               all_code=False, rule_terms=False):
    names = _list(entries)
    if entries_file:
        names += [l.strip() for l in Path(entries_file).read_text(encoding="utf-8-sig").splitlines()
                  if l.strip() and not l.startswith("#")]
    res = S.build(work, names, _list(terms), _list(columns), _list(tables), use_all_terms=bool(all_terms),
                  all_code=bool(all_code), rule_terms=bool(rule_terms))
    res = dict(res)
    res["in_scope_atoms"] = len(res["in_scope_atoms"])
    res["trace_paths"] = {k: v for k, v in list(res["trace_paths"].items())[:30]}
    res["touching_unreached_count"] = len(res["touching_unreached"])
    res["touching_unreached"] = res["touching_unreached"][:100]
    return res


def code_next(work, programs=5):
    return coderules.next_batch(work, int(programs))


def code_mark(work, atoms):
    rows = []
    items = _list(atoms)
    with codeatoms.AtomIndex(work) as index:
        unknown = [a.get("atom") for a in items if a.get("atom") not in index]
    if unknown:
        return {"ok": False, "error": f"원자 장부에 없는 원자 ID: {unknown[:10]}", "unknown": len(unknown)}
    for a in items:
        if not (a.get("reason") or "").strip():
            return {"ok": False, "error": f"{a.get('atom')}: reason이 필요합니다"}
        rows.append({"atom": a["atom"], "class": "non_business", "reason": a["reason"]})
    n = _upsert(store.path(work, "code_rules").parent / "assignments.jsonl", rows, "atom")
    return {"ok": True, "saved": n}


def code_coverage(work):
    return coderules.coverage(work)


# ----- rules, boundary, DB values
def rules_put(work, rules):
    """Check every rule first and save only the ones without problems; the others come back with their problems
    and are not stored, so a rule with a problem never reaches the comparison."""
    rows = _list(rules)
    for r in rows:
        if r.get("stage") not in ("guideline", "code"):
            return {"ok": False, "error": f"{r.get('rule_id')}: stage가 guideline/code가 아닙니다", "saved": 0}
    led = store.read_json(store.path(work, "guideline_ledger"), {"fragments": []})
    by_id = {f["id"]: f for f in led["fragments"]}
    d = T.Dictionary.load(work)
    code_ids = [a for r in rows if r["stage"] == "code" for a in (r.get("source") or {}).get("atoms", []) or []]
    atom_index = codeatoms.AtomIndex(work) if code_ids else None
    cfg = B.load_config(work)
    problems, term_problems, accepted, rejected = [], [], {"guideline": [], "code": []}, []
    for r in rows:
        r["fingerprint"] = R.fingerprint(r, by_id)
        mine = [{"rule_id": r.get("rule_id"), "problem": p}
                for p in R.check(r, dictionary=d, fragments=by_id, atom_ids=atom_index, cfg=cfg,
                        atom_get=atom_index.get if atom_index is not None else None)]
        tp = T.check_rules(d, [r])["problems"]
        if mine or tp:
            problems += mine
            term_problems += tp
            rejected.append(r.get("rule_id"))
        else:
            accepted[r["stage"]].append(r)
    if atom_index is not None:
        atom_index.close()
    n = _upsert(store.path(work, "guideline_rules"), accepted["guideline"], "rule_id")
    n += _upsert(store.path(work, "code_rules"), accepted["code"], "rule_id")
    return {"ok": not rejected, "saved": n, "rejected": rejected, "problems": problems, "term_problems": term_problems}


def rules_check(work):
    return R.check_all(work)


def boundary_hints(work, text):
    return {"hints": B.hints(text, B.load_config(work))}


def db_snapshot_put(work, rows):
    p = store.path(work, "compare").parent / "db_snapshot.json"
    cur = store.read_json(p, [])
    for r in _list(rows):
        for k in ("table", "column", "key", "value", "queried_at"):
            if k not in r:
                return {"ok": False, "error": f"스냅샷 행에 {k}가 필요합니다: {r}"}
        cur = [c for c in cur if not (c["table"].upper() == r["table"].upper() and c["column"].upper() == r["column"].upper()
                                      and {k.upper(): str(v) for k, v in c["key"].items()} == {k.upper(): str(v) for k, v in r["key"].items()})]
        cur.append(r)
    store.write_json(p, cur)
    return {"ok": True, "rows": len(cur)}


# ----- stage 3
def compare_run(work, allow_incomplete=False):
    return CMP.run(work, allow_incomplete=bool(allow_incomplete))


def report_build(work):
    return {"report": report.build(work)}


def status(work):
    out = {"work": str(Path(work).resolve())}
    for k in ("terms", "guideline_ledger", "guideline_rules", "code_atoms", "code_scope", "code_rules", "compare"):
        p = store.path(work, k)
        out[k] = p.exists()
    if out["guideline_ledger"]:
        cov = guideline_coverage(work)
        out["guideline"] = {k: cov[k] for k in ("complete", "fragments", "closed", "markers", "markers_attached",
                                                "open_markers_count", "problems_count")}
    if out["code_scope"]:
        out["code"] = {k: v for k, v in code_coverage(work).items() if k != "open_atoms"}
    if out["terms"]:
        d = T.Dictionary.load(work)
        out["terms_count"] = {"standard": sum(1 for t in d.terms.values() if t["status"] == "standard"),
                              "provisional": sum(1 for t in d.terms.values() if t["status"] == "provisional"
                                                 and not t.get("merged_into")),
                              "words": len(d.words)}
    if out["compare"]:
        out["summary"] = store.read_json(store.path(work, "summary"))
    return out


def job_start(work, args):
    return jobs.start(work, _list(args))


def job_status(work, id, wait=0):
    return jobs.status(work, id, float(wait))


def _upsert(p, rows, key) -> int:
    if not rows:
        return 0
    cur = store.read_jsonl(p)
    idx = {r.get(key): i for i, r in enumerate(cur)}
    for r in rows:
        if r.get(key) in idx:
            cur[idx[r[key]]] = r
        else:
            idx[r.get(key)] = len(cur)
            cur.append(r)
    store.write_jsonl(p, cur)
    return len(rows)
