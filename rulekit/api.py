"""Every operation the skill can call, shared by the command line (cli.py) and the MCP server (mcp_server.py).

Each function takes the work folder first and returns a JSON-serialisable dict.
"""
from __future__ import annotations

import hashlib
import json
import re
import time
from pathlib import Path

from . import readonly as RO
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
    import datetime as _dt
    res = d.import_records(T.records_from_file(file), kind=kind, mapping=mapping,
                           imported_at=_dt.datetime.now().astimezone().isoformat(timespec="seconds"))
    d.save(work)
    if res.get("auto_promoted"):
        res["rules_rewritten"] = _rewrite_rules(work, d)
    return res | {"terms": sum(1 for t in d.terms.values() if t["status"] == "standard"), "words": len(d.words)}


def codes_list(work, group=None):
    d = T.Dictionary.load(work)
    if group:
        g = d.codes.get(T.physical_key(group))
        return {"group": T.physical_key(group), "found": bool(g)} | (g or {})
    return {"groups": {k: {"codes": len(v["codes"]), "imported_at": v.get("imported_at")} for k, v in sorted(d.codes.items())}}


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
def guideline_ingest(work, pages, previous_work=None, doc="", page_count=None, page_range=None, number_conf_min=None):
    """Build (or rebuild) one document's fragment ledger. Other documents in the same work folder are kept.
    Assignments whose fragment no longer exists (its text changed) move to assignments.stale.jsonl and are
    reported, with the rules that cite those fragments, so nothing silently points at different text.

    page_count: the document's page count, for input that does not carry it (a folder of transcriptions,
    another JSON). local-ocr's pages.json carries the PDF's own count; a different number given here is an error."""
    cfg = B.load_config(work)
    try:
        src = G.load_document(pages, G.NUMBER_CONF_MIN if number_conf_min is None else float(number_conf_min))
    except G.PagesContractError as e:
        return {"ok": False, "error": str(e)}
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
    if "bookmarks" in src:   # pages-2: 책갈피(개요 트리 1-1의 근거)와 숫자 문턱
        new["docs"][doc].update({"bookmarks": src["bookmarks"], "number_conf_min": src["number_conf_min"]})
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
           "tables": sum(len(p.get("tables") or []) for p in new["pages"]),
           "table_fragments": sum(1 for f in new["fragments"] if "table" in f),
           "headings": sum(len(p.get("headings") or []) for p in new["pages"]),
           "bookmarks": len(src.get("bookmarks") or []),
           "unsure_numbers": sum(len(p.get("unsure_numbers") or []) for p in new["pages"]),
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


_MODEL_NAME = re.compile(r"qwen|claude|gpt|gemini|llama|codex|model|\bai\b|assistant|agent|\bbot\b|llm|auto|system|"
                         r"큐웬|퀜|클로드|모델|에이전트|자동|시스템|도구|인공지능", re.I)


def guideline_confirm_page(work, page, kind, reason, by, doc=""):
    """A person's confirmation of one page, for its text as it is now (a later re-extraction that changes the
    page text voids it). kind: checked (read against the page image) | no_text (the page has no text to
    take) | unmeasured_ok (a transcription nothing can count; the person vouches for completeness)."""
    if kind not in G.CONFIRM_KINDS:
        return {"ok": False, "error": f"kind는 {G.CONFIRM_KINDS} 중 하나"}
    if not (reason or "").strip() or not (by or "").strip():
        return {"ok": False, "error": "reason과 by(확인한 사람)가 필요합니다"}
    if _MODEL_NAME.search(str(by)):
        return {"ok": False, "error": f"by는 확인한 사람의 이름입니다(모델·프로그램 이름 거절): {by}"}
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
    """root: one source top, or several 'label=path' for separate systems (online, batch) linked on their own."""
    t0 = time.time()
    roots = _list(root)
    if not roots:
        return {"ok": False, "error": "root(소스 최상위)가 필요합니다"}
    try:
        codeatoms.parse_roots(roots)
    except ValueError as e:
        return {"ok": False, "error": str(e)}
    res = codeatoms.scan(roots[0] if len(roots) == 1 else roots, work, include=_list(include) or None,
                         exclude=_list(exclude) or None)
    return res | {"seconds": round(time.time() - t0, 2)}


def code_db_source_put(work, rows, queried_at, query=""):
    """PL/SQL text read with the Oracle MCP (SELECT ... FROM ALL_SOURCE, read-only) for the functions and
    procedures that SQL calls with no source file: kept with when and how it was read, scanned next time.
    The query is required and must be one read-only SELECT (second lock after the skill, user 12-11)."""
    chk = RO.check_sql(query)
    if not chk["ok"]:
        return {"ok": False, "error": "query(조회문)가 읽기 전용 SELECT가 아닙니다", "why": chk["why"]}
    try:
        return {"ok": True} | codeatoms.db_source_put(work, _list(rows), queried_at, query)
    except ValueError as e:
        return {"ok": False, "error": str(e)}


def source_config(kit_root=None):
    """skills/rule-audit/source.json: where stage 2 gets the source (a local clone first, else the GitLab MCP,
    read-only). A value set by the user; the tool never connects to the repository itself."""
    p = Path(kit_root or Path(__file__).resolve().parent.parent) / "skills" / "rule-audit" / "source.json"
    return store.read_json(p) or {}


def code_index(work, root, workers=None, include=None, exclude=None, rehash=False):
    """Design §9.2 fact index (facts-1): every source file's parsed facts in one sqlite file, rebuilt only for
    files whose bytes, parser version or profile changed. root: as code_scan (several 'label=path' allowed)."""
    from . import facts as F
    roots = _list(root)
    if not roots:
        return {"ok": False, "error": "root(소스 최상위)가 필요합니다"}
    try:
        codeatoms.parse_roots(roots)
    except ValueError as e:
        return {"ok": False, "error": str(e)}
    db = store.path(work, "code_facts")
    db.parent.mkdir(parents=True, exist_ok=True)
    from . import platform
    try:
        prof = platform.load(work)
    except platform.ProfileError as e:
        return {"ok": False, "error": str(e)}
    st = F.build(roots, db, profile=prof, workers=int(workers) if workers else None, rehash=bool(rehash),
                 include=_list(include) or None, exclude=_list(exclude) or None)
    errs = F.error_ledger(db)
    return {"ok": True, "db": str(db)} | st | {"errors": errs[:50], "errors_total": len(errs)}


def code_link(work, frameworks=None):
    """Design §9.4 link-1 (M3): the whole connection graph from the fact index (code_index first). frameworks:
    which source roots are framework jars, {label: "artifactId@version"} or a list of labels; a label alone takes
    its version from the acquisition plan (code_deps), where its artifactId is an internal dependency. Left out,
    every root whose label is an internal artifactId of the plan (one version) is a framework root."""
    from . import linker, platform
    import json as _json
    import sqlite3 as _sq
    db = store.path(work, "code_facts")
    if not db.exists():
        return {"ok": False, "error": "사실 색인이 없습니다: code_index를 먼저 실행합니다"}
    try:
        prof = platform.load(work)
    except platform.ProfileError as e:
        return {"ok": False, "error": str(e)}
    con = _sq.connect(str(db))
    try:
        row = con.execute("SELECT v FROM meta WHERE k = 'roots'").fetchone()
    finally:
        con.close()
    labels = _json.loads(row[0]) if row else [""]
    plan = store.read_json(store.path(work, "code_deps")) or {}
    versions = {}
    for it in plan.get("internal") or ():
        versions.setdefault(it.get("artifactId"), set()).add(it.get("version"))
    fw, notes = {}, []
    if frameworks is None:
        for lb in labels:
            vs = versions.get(lb) or set()
            if len(vs) == 1:
                fw[lb] = f"{lb}@{next(iter(vs))}"
            elif len(vs) > 1:
                notes.append(f"{lb}: 확보 계획에 판이 여럿({sorted(map(str, vs))}) — frameworks로 정해 주십시오")
    else:
        items = frameworks.items() if isinstance(frameworks, dict) else ((x, None) for x in _list(frameworks))
        for lb, coord in items:
            if coord:
                fw[lb] = coord
                continue
            vs = versions.get(lb) or set()
            if len(vs) != 1:
                return {"ok": False, "error": f"framework 최상위 {lb!r}의 판을 확보 계획에서 하나로 정할 수 없습니다"
                                              f"({sorted(map(str, vs)) or '없음'}): 이름=artifactId@판으로 주십시오"}
            fw[lb] = f"{lb}@{next(iter(vs))}"
    try:
        st = linker.link(db, store.path(work, "code_link"), prof, fw)
    except linker.LinkError as e:
        return {"ok": False, "error": str(e)}
    return {"ok": True, "db": str(store.path(work, "code_link")), "frameworks": fw, "notes": notes} | st


def code_deps(work, root, group_projects, refs=None, kit_root=None):
    """Design §9.1 acquisition plan: the pom.xml files under root, their internal dependencies (artifactId equal
    to a project name in the GitLab group, list read with the GitLab MCP) and how to get each. The group path and
    the version→ref rule come from source.json ("dependencies"), set by the user."""
    from . import acquire as A
    raw = _list(root)
    if not raw:
        return {"ok": False, "error": "root(pom.xml이 있는 소스 최상위)가 필요합니다"}
    try:
        roots = [("", raw[0])] if len(raw) == 1 else codeatoms.parse_roots(raw)
    except ValueError as e:
        return {"ok": False, "error": str(e)}
    names = [x if isinstance(x, str) else (x.get("path") or x.get("name") or "") for x in _list(group_projects)]
    names = [n.rsplit("/", 1)[-1] for n in names if n]
    if not names:
        return {"ok": False, "error": "group_projects(GitLab 그룹의 프로젝트 이름 목록)가 필요합니다"}
    prof = (source_config(kit_root).get("dependencies") or {})
    try:
        res = A.plan(A.read_workspace(roots), names, prof, refs)
    except A.AcquireError as e:
        return {"ok": False, "error": str(e)}
    store.write_json(store.path(work, "code_deps"), res)
    return {"ok": True, "file": str(store.path(work, "code_deps"))} | res


def code_source_put(work, files, repo, commit_sha, ref="", fetched_at="", tree=None, root_tree_sha=None,
                    root_tree_sha_check=None):
    """Files read through the GitLab MCP (read-only tools) kept under code/source_cache/<commit>/<path> with a
    manifest (repo, ref, commit, when, digest), so a scan of that folder names the exact commit it read.

    Design §9.1: a file is kept only when its bytes hash (git blob SHA) to the SHA the verified tree listing gives
    for its path. tree: the tree listing read through the MCP ({path, name, type, mode, id}, recursive or pages
    joined); root_tree_sha / root_tree_sha_check: the commit's tree SHA read twice, separately."""
    from . import acquire as A
    if not re.fullmatch(r"[0-9a-fA-F]{7,64}", str(commit_sha or "")):
        return {"ok": False, "error": "commit_sha(커밋 SHA)가 필요합니다: 어느 커밋을 읽었는지 남깁니다"}
    if not fetched_at:
        return {"ok": False, "error": "fetched_at(가져온 시각)이 필요합니다"}
    if not tree or not root_tree_sha or not root_tree_sha_check:
        return {"ok": False, "error": "tree(트리 조회 결과)와 root_tree_sha·root_tree_sha_check(커밋의 tree SHA를 따로 두 번 "
                                      "조회한 값)가 필요합니다: 받은 파일이 그 커밋의 그 경로 내용인지 확인합니다"}
    try:
        ver = A.verify_listing(_list(tree), root_tree_sha, root_tree_sha_check)
    except A.AcquireError as e:
        return {"ok": False, "error": str(e)}
    root = store.path(work, "code_source_cache") / str(commit_sha)[:12]
    mp = root.parent / f"{root.name}.manifest.json"
    manifest = store.read_json(mp) or {"repo": repo, "ref": ref, "commit_sha": commit_sha, "files": {},
                                       "root_tree_sha": root_tree_sha}
    if manifest.get("commit_sha") != commit_sha or manifest.get("repo") != repo:
        return {"ok": False, "error": "같은 폴더에 다른 저장소·커밋이 있습니다"}
    if manifest.get("root_tree_sha", root_tree_sha) != root_tree_sha:
        return {"ok": False, "error": "같은 커밋인데 루트 tree SHA가 앞서 받은 것과 다릅니다"}
    out, refused = [], []
    for f in _list(files):
        rel = str(f.get("path") or "").replace("\\", "/").lstrip("/")
        if not rel or any(part in ("", ".", "..") for part in rel.split("/")) or ":" in rel:
            refused.append({"path": f.get("path"), "why": "경로가 올바르지 않습니다"})
            continue
        data, why = A.accept(dict(f, path=rel), ver["blobs"])
        if data is None:
            refused.append({"path": rel, "why": why})
            continue
        dst = root / rel
        dst.parent.mkdir(parents=True, exist_ok=True)
        dst.write_bytes(data)
        manifest["files"][rel] = {"sha256": store.file_digest(dst), "blob_sha": ver["blobs"][rel], "bytes": len(data),
                                  "fetched_at": fetched_at}
        out.append(rel)
    store.write_json(mp, manifest)
    return {"ok": not refused, "root": str(root), "written": len(out), "refused": refused,
            "tree_dirs_verified": ver["dirs_verified"], "tree_dirs_rejected": ver["rejected"],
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
    for st in ("guideline", "code"):
        for r in accepted[st]:
            r.pop("revision_rejected", None)
    n = _upsert(store.path(work, "guideline_rules"), accepted["guideline"], "rule_id")
    n += _upsert(store.path(work, "code_rules"), accepted["code"], "rule_id")
    # Review M7: a rejected revision of a rule already stored must not leave the old version looking settled.
    # The stored rule is marked and `rules check` (hence compare) treats it as an open problem until a
    # revision is accepted.
    stale = _mark_rejected_revisions(work, rows, rejected, problems + term_problems)
    return {"ok": not rejected, "saved": n, "rejected": rejected, "problems": problems, "term_problems": term_problems,
            **({"stored_version_kept_but_marked": stale} if stale else {})}


def _mark_rejected_revisions(work, rows, rejected, problems) -> list:
    if not rejected:
        return []
    by_rule = {}
    for p in problems:
        by_rule.setdefault(p.get("rule_id"), []).append(p.get("problem") or f"용어 {p.get('where')}: {p.get('value')}")
    marked = []
    for key in ("guideline_rules", "code_rules"):
        path = store.path(work, key)
        cur = store.read_jsonl(path)
        changed = False
        for r in cur:
            rid = r.get("rule_id")
            if rid in rejected:
                r["revision_rejected"] = {"at": time.strftime("%Y-%m-%dT%H:%M:%S"), "problems": by_rule.get(rid, [])[:20]}
                marked.append(rid)
                changed = True
        if changed:
            store.write_jsonl(path, cur)
    return marked


def rules_check(work):
    return R.check_all(work)


def boundary_hints(work, text):
    return {"hints": B.hints(text, B.load_config(work))}


def db_snapshot_put(work, rows):
    """Criteria-table values read with the Oracle MCP. Each row keeps the SELECT that produced it; a row whose
    query is missing or not one read-only SELECT is refused (nothing is saved), so a value never stands on a
    statement that could have changed the database (user 12-11: never UPDATE/DELETE/INSERT)."""
    p = store.path(work, "compare").parent / "db_snapshot.json"
    cur = store.read_json(p, [])
    rows = _list(rows)
    for r in rows:
        for k in ("table", "column", "key", "value", "queried_at", "sql"):
            if k not in r:
                return {"ok": False, "error": f"스냅샷 행에 {k}가 필요합니다: {r}"}
        chk = RO.check_sql(r["sql"])
        if not chk["ok"]:
            return {"ok": False, "error": "sql이 읽기 전용 SELECT가 아닙니다(아무것도 저장하지 않음)",
                    "why": chk["why"], "row": r}
    for r in rows:
        cur = [c for c in cur if not (c["table"].upper() == r["table"].upper() and c["column"].upper() == r["column"].upper()
                                      and {k.upper(): str(v) for k, v in c["key"].items()} == {k.upper(): str(v) for k, v in r["key"].items()})]
        cur.append(r)
    store.write_json(p, cur)
    return {"ok": True, "rows": len(cur)}


def db_snap_start(work, spec, settings=None):
    """Design §9.9 snapshot of one table: the tool writes each read-only SELECT, Qwen runs it with the Oracle MCP and
    hands the rows back with db_snap_put, until the snapshot is accepted, rejected or failed (table kept changing)."""
    from . import dbsnap
    try:
        s = dbsnap.Session(spec, settings)
        nxt = s.next()
    except dbsnap.SnapshotError as e:
        return {"ok": False, "error": str(e)}
    sid = "dbs-" + hashlib.sha256(json.dumps([spec, time.time()], ensure_ascii=False, default=str).encode()).hexdigest()[:12]
    store.write_json(_snap_state(work, sid), {"settings": settings or {}, "state": s.state})
    return {"ok": True, "id": sid, "next": nxt}


def db_snap_put(work, id, rows=None, failed=None):
    from . import dbsnap
    try:
        p = _snap_state(work, id)
    except ValueError as e:
        return {"ok": False, "error": str(e)}
    saved = store.read_json(p)
    if not saved:
        return {"ok": False, "error": f"받기 {id}가 없습니다"}
    s = dbsnap.Session(None, saved["settings"], saved["state"])
    if s.state["status"] != "open":
        return {"ok": False, "error": f"이미 끝난 받기입니다({s.state['status']})"}
    try:
        nxt = s.put(_list(rows), failed)
    except dbsnap.SnapshotError as e:
        s.state["status"], s.state["reason"] = "error", str(e)
        store.write_json(p, {"settings": saved["settings"], "state": s.state})
        return {"ok": False, "error": str(e), "status": "error"}
    out = {"ok": True, "id": id, "status": s.state["status"]}
    if s.state["status"] == "accepted":
        snap = s.state.pop("snapshot")
        f = store.path(work, "compare").parent / "db_snapshots" / (snap["id"].replace(":", "_") + ".json")
        store.write_json(f, snap)
        s.state["snapshot_id"] = snap["id"]
        out |= {"snapshot_id": snap["id"], "snapshot_file": str(f), "rows": snap["count"], "flags": snap["flags"]}
    elif s.state["status"] != "open":
        out["reason"] = s.state.get("reason")
    else:
        out["next"] = nxt
    store.write_json(p, {"settings": saved["settings"], "state": s.state})
    return out


def _snap_state(work, sid):
    if not re.fullmatch(r"dbs-[0-9a-f]{12}", str(sid)):
        raise ValueError(f"받기 ID 형식이 아닙니다: {sid!r}")
    return store.path(work, "compare").parent / "db_snap" / f"{sid}.json"


def sql_check(sql):
    """Ask before running a statement on oracle19c-mcp: one read-only SELECT / WITH ... SELECT, or why not."""
    return RO.check_sql(sql)


def mcp_tools_put(work, server, tools, chosen, listed_at=""):
    """Which tool of a company MCP server Qwen will use for which role, chosen from the tool list read at run
    time (names are not hard-coded: the user did not list them). Refused: an unknown server, a chosen tool not
    in the list, a role the server does not have, a GitLab tool whose name reads as writing, and an Oracle tool
    whose name reads as writing. A GitLab tool whose name says neither is kept as 'unknown': a person confirms
    it before use (confirmed_by)."""
    server = str(server or "")
    if server not in RO.SERVERS:
        return {"ok": False, "error": f"알 수 없는 MCP 서버: {server}", "servers": RO.SERVERS}
    names = [t.get("name") if isinstance(t, dict) else str(t) for t in _list(tools)]
    names = [n for n in names if n]
    if not names:
        return {"ok": False, "error": "tools(서버가 실제로 낸 도구 목록)가 필요합니다"}
    if not listed_at:
        return {"ok": False, "error": "listed_at(목록을 읽은 시각)이 필요합니다"}
    problems, kept = [], {}
    for role, entry in (chosen or {}).items():
        tool = entry.get("tool") if isinstance(entry, dict) else entry
        who = entry.get("confirmed_by") if isinstance(entry, dict) else None
        if role not in RO.ROLES[server]:
            problems.append(f"{role}: {server}의 역할이 아닙니다({', '.join(RO.ROLES[server])})")
            continue
        if tool not in names:
            problems.append(f"{role}: {tool}은 목록에 없는 도구입니다")
            continue
        kind = RO.classify_tool(tool)
        if server in ("gitlab", "oracle19c-mcp") and kind == "write":
            problems.append(f"{role}: {tool}은 이름이 쓰기 도구입니다. 읽기 도구만 고릅니다")
            continue
        if server == "gitlab" and kind == "unknown" and not who:
            problems.append(f"{role}: {tool}은 이름으로 읽기 도구인지 알 수 없습니다. 사람이 확인하면 confirmed_by에 이름을 씁니다")
            continue
        kept[role] = {"tool": tool, "name_reads_as": kind} | ({"confirmed_by": who} if who else {})
    if problems:
        return {"ok": False, "problems": problems}
    p = store.path(work, "mcp_tools")
    cur = store.read_json(p) or {}
    write_named = sorted(n for n in names if RO.classify_tool(n) == "write")
    cur[server] = {"listed_at": listed_at, "tool_count": len(names), "chosen": kept,
                   "never_call": write_named if server in ("gitlab", "oracle19c-mcp") else [],
                   "unclassified": sorted(n for n in names if RO.classify_tool(n) == "unknown")}
    store.write_json(p, cur)
    return {"ok": True, server: cur[server]}


def mcp_tools_get(work):
    return {"servers": RO.SERVERS, "roles": RO.ROLES, "recorded": store.read_json(store.path(work, "mcp_tools")) or {}}


# ----- stage 3. 엔진 입력(engine/input.json)이 있는 작업 폴더는 엔진 판정(stage3)으로, 없으면 기존 대조(D68)
def _engine_report():
    from .engine.work import report as ER
    return ER


def compare_run(work, allow_incomplete=False):
    if _engine_report().has_input(work):
        return _engine_report().run(work)
    return CMP.run(work, allow_incomplete=bool(allow_incomplete))


def report_build(work):
    if _engine_report().has_input(work):
        res = _engine_report().run(work)
        return dict(res, report=res["html"])
    return {"report": report.build(work)}


# ----- engine work folder (M8, 설계도 §11.2·§11.3): 오래 걸리는 것은 job으로, 끊겨도 같은 명령으로 이어 한다
def engine_code_rules(work, roots, batch=None, reset=False):
    from .engine.work import coderules as EC
    return EC.run(work, _list(roots), batch, bool(reset), progress=jobs.progress)


def engine_report(work):
    return _engine_report().run(work)


def engine_review_next(work, limit=20):
    return _engine_report().review_next(work, limit)


def engine_review_put(work, fp, decision, by, note=""):
    """사람 전용(판정 확인): 명령줄이 콘솔 확인 숫자를 받은 뒤에만 부른다. MCP 도구는 없다."""
    return _engine_report().review_put(work, fp, decision, by, note)


def _pilot():
    from .engine.pilot import run as EP
    return EP


def engine_pilot_sample(work, replace=False):
    """파일럿 표본(§13.4): 사람의 절차 도구라 MCP 도구는 없다(명령줄만)."""
    return _pilot().sample_start(work, replace)


def engine_pilot_precision(work, before_recall=False):
    return _pilot().precision_sheet(work, before_recall)


def engine_pilot_score(work):
    return _pilot().score(work)


def _qwen():
    from .engine.work import qwen as EQ
    return EQ


def engine_qwen_plan(work):
    return _qwen().plan(work)


def engine_qwen_status(work):
    return _qwen().status(work)


def engine_qwen_next(work, limit=1):
    return _qwen().next_batch(work, limit)


def engine_qwen_put(work, id, answer):
    return _qwen().put(work, id, answer)


def engine_qwen_run(work, limit=None):
    return _qwen().run(work, limit, progress=jobs.progress)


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
    if _engine_report().has_input(work):
        out["engine"] = engine_status(work)
    return out


def engine_status(work):
    from .engine.work import layout as EL
    meta = EL.read_json(EL.path(work, "code_meta")) or {}
    model = EL.read_json(EL.path(work, "model")) or {}
    out = {"input": True, "code": {k: meta[k] for k in ("counts", "batch", "resumed_batches") if k in meta} or None,
           "report": {"summary": model.get("summary"), "reviews": {
               k: (len(v) if isinstance(v, list) else v) for k, v in (model.get("reviews") or {}).items()}}
           if model else None}
    try:
        out["qwen"] = {k: v for k, v in _qwen().status(work).items() if k in ("requests", "pending", "by_kind")}
    except ValueError:
        out["qwen"] = None                       # 지침 입력이 없음(코드·정렬만으로 판정하는 작업 폴더)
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


# ----- one writer at a time per work folder (re-review minor: jsonl writes had no lock)
def _locked(fn):
    import functools

    @functools.wraps(fn)
    def run(work, *a, **k):
        try:
            with store.work_lock(work):
                return fn(work, *a, **k)
        except store.LockTimeout as e:
            return {"ok": False, "error": str(e)}
    return run


for _name in ("terms_import", "terms_add", "terms_alias", "terms_promote", "terms_check", "guideline_ingest",
              "guideline_confirm_page", "guideline_assign", "code_db_source_put", "code_source_put", "code_scope",
              "code_mark", "rules_put", "db_snapshot_put", "mcp_tools_put", "compare_run", "report_build", "engine_report",
              "engine_review_put", "engine_qwen_plan", "engine_qwen_put"):
    globals()[_name] = _locked(globals()[_name])
