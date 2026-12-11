"""Project term dictionary: one term ID for the same meaning in guideline rules and code rules.

Why: stage 1 (guideline) and stage 2 (code) are compared through term IDs. If WiseMeta has no standard
term for a word, the two stages must still use the same ID, otherwise matching silently fails.

Model
  standard     STD:<WiseMeta term id or physical name>  imported from WiseMeta search results
  provisional  PRJ-0001 ...                             created here when WiseMeta has none
  A provisional term is promoted later (promote) into a standard one; its ID keeps resolving to the
  standard ID (merged_into), so rules written earlier stay valid and `check --rewrite` updates them.

Lookups accept Korean words (spaces ignored), synonyms and abbreviations, and code identifiers in any
spelling: incRcgtAmt, INC_RCGT_AMT, getIncRcgtAmt, H.INC_RCGT_AMT, #{incRcgtAmt}. An identifier whose
physical name is not registered is composed from standard words (INC=소득, RCGT=인정, AMT=금액 ->
소득인정금액) and looked up by that Korean name.
"""
from __future__ import annotations

import re
import unicodedata
from pathlib import Path

from . import store

TERM_FIELDS_IN_ATOM = ("subject", "item")
_ID_RX = re.compile(r"^(STD:[^\s]+|PRJ-\d{4,})$")

# Field names tried, in order, when importing WiseMeta search results. The real response fields of the
# wisemeta_search_* tools are not confirmed yet ([미확인]); --map overrides these guesses.
GUESS = {
    "term": {
        "id": ["stndTrmId", "trmId", "termId", "stndTermId", "id", "용어ID"],
        "name": ["stndTrmNm", "trmNm", "termName", "stndTermNm", "name", "용어명", "표준용어명"],
        "physical": ["trmEngAbrvNm", "engAbrvNm", "physicalName", "colNm", "columnName", "영문약어명", "물리명"],
        "domain": ["dmnNm", "domainName", "domain", "도메인명"],
        "definition": ["trmDfn", "definition", "dfn", "용어설명", "정의"],
    },
    "word": {
        "name": ["stndWrdNm", "wrdNm", "wordName", "name", "단어명", "표준단어명"],
        "physical": ["wrdEngAbrvNm", "engAbrvNm", "abbreviation", "영문약어명"],
    },
    # common codes (ssis-api = WiseMeta): group = the code column / code group, code = the stored value,
    # name = what it means. Field names are guesses as above ([미확인]); --map overrides.
    "code": {
        "group": ["cdGrpId", "cmmnCdGrpId", "grpCd", "cdId", "codeGroup", "group", "코드그룹", "코드그룹ID", "코드ID"],
        "code": ["cdVal", "cmmnCd", "cd", "code", "dtlCd", "코드값", "상세코드"],
        "name": ["cdValNm", "cmmnCdNm", "cdNm", "codeName", "dtlCdNm", "name", "코드값명", "코드명", "상세코드명"],
    },
}


def _nfkc(s: str) -> str:
    return unicodedata.normalize("NFKC", s or "")


def korean_key(text: str) -> str:
    """Spaces, middle dots and brackets do not change a Korean term: 소득 인정액 = 소득인정액."""
    return re.sub(r"[\s·ㆍ\-_()\[\]「」『』'\"]+", "", _nfkc(text)).lower()


def identifier_parts(name: str) -> list[str]:
    """Upper-case parts of a code identifier, any spelling.

    getIncRcgtAmt / incRcgtAmt / INC_RCGT_AMT / H.INC_RCGT_AMT / #{incRcgtAmt} -> [INC, RCGT, AMT]
    """
    s = _nfkc(name).strip()
    s = re.sub(r"^[#$]\{\s*|\s*\}$", "", s)
    s = re.sub(r",.*$", "", s)  # #{x,jdbcType=..}
    s = s.split(".")[-1]
    if not re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*", s):
        return []
    if "_" not in s and not s.isupper():
        s = re.sub(r"^(get|set|is|has)(?=[A-Z])", "", s)
        s = re.sub(r"(?<=[a-z0-9])(?=[A-Z])|(?<=[A-Z])(?=[A-Z][a-z])", "_", s)
    return [p.upper() for p in s.split("_") if p]


def physical_key(name: str) -> str:
    return "_".join(identifier_parts(name))


def looks_like_identifier(text: str) -> bool:
    t = _nfkc(text).strip()
    return bool(re.fullmatch(r"[#$]?\{?\s*[A-Za-z_][A-Za-z0-9_.]*\s*(,[^}]*)?\}?", t))


class TermError(ValueError):
    pass


class Dictionary:
    def __init__(self, data: dict | None = None):
        data = data or {}
        self.terms: dict[str, dict] = data.get("terms", {})
        self.words: dict[str, str] = data.get("words", {})
        self.next_seq: int = data.get("next_seq", 1)
        # common codes: {GROUP: {"codes": {value: meaning}, "imported_at": iso, "source": "ssis-api"}}
        self.codes: dict[str, dict] = data.get("codes", {})
        self.auto_promoted: list[dict] = []
        self._index()

    # ----- persistence
    @classmethod
    def load(cls, work) -> "Dictionary":
        return cls(store.read_json(store.path(work, "terms"), {}))

    def save(self, work) -> bool:
        return store.write_json(store.path(work, "terms"),
                                {"version": 1, "next_seq": self.next_seq, "terms": self.terms, "words": self.words,
                                 "codes": self.codes})

    # ----- index
    def _index(self) -> None:
        self.by_name: dict[str, str] = {}
        self.by_physical: dict[str, str] = {}
        for tid in self.terms:
            self._index_one(tid)

    def _index_one(self, tid: str) -> None:
        """Add one term's names to the lookup tables (first registration wins, as in a full rebuild).
        Incremental so that importing N terms is O(N), not O(N^2)."""
        t = self.terms[tid]
        if t.get("merged_into"):
            return
        for n in [t.get("name", "")] + list(t.get("synonyms", [])):
            if n:
                self.by_name.setdefault(korean_key(n), tid)
        for p in t.get("physical", []):
            if physical_key(p):
                self.by_physical.setdefault(physical_key(p), tid)

    def _unindex(self, tid: str) -> None:
        for table in (self.by_name, self.by_physical):
            for k in [k for k, v in table.items() if v == tid]:
                del table[k]

    def canonical(self, tid: str) -> str:
        seen = set()
        while tid in self.terms and self.terms[tid].get("merged_into") and tid not in seen:
            seen.add(tid)
            tid = self.terms[tid]["merged_into"]
        return tid

    def known(self, tid: str) -> bool:
        return tid in self.terms

    # ----- common codes (ssis-api)
    def code_group(self, tid, explicit: str | None = None) -> str | None:
        """The code group whose meanings a term's values use: the atom's own code_group, else the term's
        physical name or domain when a group by that name was imported (BSC_SPRT_GBN_CD or BSC_SPRT_GBN)."""
        cands = [explicit] if explicit else []
        t = self.terms.get(self.canonical(tid)) if isinstance(tid, str) else None
        if t:
            cands += list(t.get("physical", [])) + [t.get("domain") or ""]
        for c in cands:
            k = physical_key(c or "")
            for g in (k, re.sub(r"_CD$", "", k), k + "_CD"):
                if g and g in self.codes:
                    return g
        return physical_key(explicit) if explicit else None

    def code_meaning(self, group: str | None, value) -> str | None:
        if not group or group not in self.codes:
            return None
        return self.codes[group]["codes"].get(str(value).strip())

    # ----- lookup
    def compose(self, identifier: str) -> str | None:
        """Korean name built from standard words, or None when a part has no word."""
        parts = identifier_parts(identifier)
        if not parts or any(p not in self.words for p in parts):
            return None
        return "".join(self.words[p] for p in parts)

    def compose_partial(self, identifier: str) -> tuple[str, list[str]]:
        """Korean for the parts that have a standard word, and the parts that have none."""
        parts = identifier_parts(identifier)
        return "".join(self.words.get(p, "") for p in parts), [p for p in parts if p not in self.words]

    def resolve(self, text: str) -> dict:
        """Term for a Korean word or a code identifier.

        match: id | name | physical | composed | none. A none result lists candidates (shared syllables) so
        Qwen can pick one, add a synonym, or create a provisional term.
        A composed name made of a single standard word (AMT -> 금액) is too general to name a term by itself:
        it is offered as a candidate, never matched."""
        text = (text or "").strip()
        out = {"query": text, "id": None, "status": None, "match": "none"}
        tid = None
        if _ID_RX.match(text) and text in self.terms:
            tid, out["match"] = self.canonical(text), "id"
        elif looks_like_identifier(text) and not re.search(r"[가-힣]", text):
            key = physical_key(text)
            if key in self.by_physical:
                tid, out["match"] = self.by_physical[key], "physical"
            else:
                name = self.compose(text)
                single = len(identifier_parts(text)) == 1
                if name and korean_key(name) in self.by_name and not single:
                    tid, out["match"], out["composed_name"] = self.by_name[korean_key(name)], "composed", name
                elif name:
                    out["composed_name"] = name
                    if single:
                        out["note"] = "표준단어 하나로만 된 식별자는 용어로 확정하지 않습니다(후보만)"
                else:
                    partial, unknown = self.compose_partial(text)
                    if unknown:
                        out["unknown_words"] = unknown
                    if partial:
                        out["composed_partial"] = partial
        else:
            key = korean_key(text)
            if key in self.by_name:
                tid, out["match"] = self.by_name[key], "name"
        if tid:
            t = self.terms[tid]
            out.update(id=tid, status=t["status"], name=t.get("name"))
        else:
            out["candidates"] = self.candidates(out.get("composed_name") or out.get("composed_partial") or text)
        return out

    def candidates(self, text: str, limit: int = 5) -> list[dict]:
        key = korean_key(text)
        grams = {key[i:i + 2] for i in range(len(key) - 1)} or {key}
        scored = []
        for tid, t in self.terms.items():
            if t.get("merged_into"):
                continue
            best = 0.0
            for n in [t.get("name", "")] + list(t.get("synonyms", [])):
                k = korean_key(n)
                g = {k[i:i + 2] for i in range(len(k) - 1)} or {k}
                if g and grams:
                    best = max(best, len(g & grams) / len(g | grams))
            if best > 0:
                scored.append((round(best, 3), tid, t.get("name")))
        scored.sort(key=lambda x: (-x[0], x[1]))
        return [{"id": tid, "name": n, "score": s} for s, tid, n in scored[:limit]]

    # ----- changes
    def _claim(self, tid: str, names, physicals, ignore=()) -> None:
        for n in names:
            other = self.by_name.get(korean_key(n))
            if other and other != tid and other not in ignore:
                raise TermError(f"'{n}'은(는) 이미 {other}({self.terms[other].get('name')})의 이름·동의어입니다")
        for p in physicals:
            other = self.by_physical.get(physical_key(p))
            if other and other != tid and other not in ignore:
                raise TermError(f"'{p}'은(는) 이미 {other}({self.terms[other].get('name')})의 물리명입니다")

    def upsert_standard(self, *, name: str, physical=(), source_id: str | None = None, domain=None,
                        definition=None, source="wisemeta") -> str:
        physical = [p for p in physical if p]
        tid = "STD:" + (source_id or (physical_key(physical[0]) if physical else korean_key(name)))
        t = self.terms.get(tid) or {"id": tid, "name": name, "status": "standard", "source": source,
                                    "physical": [], "synonyms": []}
        # A provisional term with exactly the same name or physical name is the same concept: merge it.
        olds = {self.by_name.get(korean_key(name))} | {self.by_physical.get(physical_key(p)) for p in physical}
        olds = [o for o in olds if o and o != tid and self.terms[o]["status"] == "provisional"]
        # Check the claim before anything changes: a conflict with another term leaves the dictionary as it was
        # (no provisional term pointing at a standard term that was never stored).
        self._claim(tid, [name], physical, ignore=set(olds))
        for o in olds:
            self.terms[o]["merged_into"] = tid
            self._unindex(o)
        t["name"] = name
        for p in physical:
            if p not in t["physical"]:
                t["physical"].append(p)
        if domain:
            t["domain"] = domain
        if definition:
            t["definition"] = definition
        self.terms[tid] = t
        self._index_one(tid)
        for o in olds:
            self._absorb(o, tid)
            self.auto_promoted.append({"provisional": o, "standard": tid})
        return tid

    def _absorb(self, prj_id: str, std_id: str) -> None:
        p, s = self.terms[prj_id], self.terms[std_id]
        for n in [p.get("name", "")] + p.get("synonyms", []):
            if n and korean_key(n) not in self.by_name:
                s.setdefault("synonyms", []).append(n)
        for ph in p.get("physical", []):
            if physical_key(ph) not in self.by_physical:
                s.setdefault("physical", []).append(ph)
        self._index_one(std_id)

    def add_provisional(self, name: str, synonyms=(), physical=(), note: str | None = None) -> dict:
        """New PRJ term, unless the name (or a synonym, or a physical name) already resolves."""
        for probe in [name, *synonyms, *physical]:
            r = self.resolve(probe)
            if r["id"]:
                return {"created": False, "id": r["id"], "status": r["status"],
                        "reason": f"'{probe}'이(가) 이미 {r['id']}로 해석됩니다"}
        tid = f"PRJ-{self.next_seq:04d}"
        self.next_seq += 1
        self.terms[tid] = {"id": tid, "name": name, "status": "provisional", "source": "project",
                           "physical": list(physical), "synonyms": list(synonyms)}
        if note:
            self.terms[tid]["note"] = note
        self._index()
        return {"created": True, "id": tid, "status": "provisional"}

    def add_alias(self, tid: str, alias: str, kind: str = "synonym") -> None:
        tid = self.canonical(tid)
        if tid not in self.terms:
            raise TermError(f"없는 용어 ID: {tid}")
        if kind == "physical":
            self._claim(tid, [], [alias])
            self.terms[tid].setdefault("physical", []).append(alias)
        else:
            self._claim(tid, [alias], [])
            self.terms[tid].setdefault("synonyms", []).append(alias)
        self._index()

    def promote(self, prj_id: str, std_id: str) -> None:
        if prj_id not in self.terms or self.terms[prj_id]["status"] != "provisional":
            raise TermError(f"임시 용어가 아닙니다: {prj_id}")
        std_id = self.canonical(std_id)
        if std_id not in self.terms or self.terms[std_id]["status"] != "standard":
            raise TermError(f"표준 용어가 아닙니다: {std_id}")
        self.terms[prj_id]["merged_into"] = std_id
        self._index()
        self._absorb(prj_id, std_id)

    # ----- WiseMeta import
    def import_records(self, records: list[dict], kind: str = "term", mapping: dict | None = None,
                       imported_at: str | None = None) -> dict:
        mapping = mapping or {}
        if kind not in GUESS:
            raise TermError(f"kind는 {sorted(GUESS)} 중 하나입니다: {kind}")
        if not records:
            return {"imported": 0, "skipped": 0}
        keys = set().union(*(r.keys() for r in records if isinstance(r, dict)))

        def field(role):
            if role in mapping:
                return mapping[role]
            return next((k for k in GUESS[kind][role] if k in keys), None)

        name_f, phys_f = field("name"), (field("physical") if "physical" in GUESS[kind] else None)
        if kind == "code" and not (field("group") and field("code")):
            raise TermError("공통코드는 그룹과 코드값 필드가 필요합니다. --map group=<필드> code=<필드>로 지정하세요. "
                            f"있는 필드: {sorted(keys)}")
        if not name_f:
            raise TermError(f"이름 필드를 찾지 못했습니다. --map name=<필드>로 지정하세요. 있는 필드: {sorted(keys)}")
        imported = skipped = 0
        conflicts = []
        for r in records:
            name = str(r.get(name_f) or "").strip()
            phys = str(r.get(phys_f) or "").strip() if phys_f else ""
            if not name:
                skipped += 1
                continue
            if kind == "code":
                grp = physical_key(str(r.get(field("group")) or "")) if field("group") else ""
                val = str(r.get(field("code")) or "").strip() if field("code") else ""
                if not grp or not val:
                    skipped += 1
                    continue
                g = self.codes.setdefault(grp, {"codes": {}, "source": "ssis-api"})
                g["codes"][val] = name
                g["imported_at"] = imported_at
                imported += 1
                continue
            if kind == "word":
                if phys:
                    self.words[phys.upper()] = name
                    imported += 1
                else:
                    skipped += 1
                continue
            try:
                self.upsert_standard(name=name, physical=[phys] if phys else [],
                                     source_id=str(r.get(field("id")) or "") or None if field("id") else None,
                                     domain=r.get(field("domain")) if field("domain") else None,
                                     definition=r.get(field("definition")) if field("definition") else None)
                imported += 1
            except TermError as e:
                conflicts.append(str(e))
        return {"imported": imported, "skipped": skipped, "conflicts": conflicts, "auto_promoted": self.auto_promoted,
                "fields": {"name": name_f, "physical": phys_f, "id": field("id") if kind == "term" else None,
                           **({"group": field("group"), "code": field("code")} if kind == "code" else {})}}


def records_from_file(p: str | Path) -> list[dict]:
    """WiseMeta results saved by Qwen: a JSON list, an object holding a list, or JSON lines."""
    import json
    text = Path(p).read_text(encoding="utf-8-sig").strip()
    if not text:
        return []
    if text[0] in "[{":
        try:
            data = json.loads(text)
            if isinstance(data, list):
                return [d for d in data if isinstance(d, dict)]
            for v in data.values():
                if isinstance(v, list) and v and isinstance(v[0], dict):
                    return v
            return [data]
        except json.JSONDecodeError:
            pass
    return store.read_jsonl(p)


# ----- rule checks shared by both stages
def term_refs(rule: dict):
    """(where, value) for every term reference in a rule: atom subject/item, condition items, referenced
    items, aggregate targets, the effect item and the free terms list. `where` is a path _set understands."""
    for i, a in enumerate(rule.get("atoms", []) or []):
        for f in TERM_FIELDS_IN_ATOM:
            if a.get(f) not in (None, ""):
                yield f"atoms[{i}].{f}", a[f]
        for j, w in enumerate((a.get("context") or {}).get("when", []) or []):
            if isinstance(w, dict) and w.get("item") not in (None, ""):
                yield f"atoms[{i}].context.when[{j}].item", w["item"]
        ref = a.get("value_ref") or {}
        if ref.get("kind") == "item" and ref.get("item") not in (None, ""):
            yield f"atoms[{i}].value_ref.item", ref["item"]
        if (a.get("aggregate") or {}).get("over") not in (None, ""):
            yield f"atoms[{i}].aggregate.over", a["aggregate"]["over"]
    if (rule.get("effect") or {}).get("item") not in (None, ""):
        yield "effect.item", rule["effect"]["item"]
    for i, t in enumerate(rule.get("terms", []) or []):
        yield f"terms[{i}]", t


def check_rules(d: Dictionary, rules: list[dict], rewrite: bool = False) -> dict:
    """Every term reference must be a registered ID. Free text is reported with its lookup result.

    With rewrite, merged provisional IDs are replaced by their standard ID in place."""
    problems, rewritten, used = [], 0, {}
    for rule in rules:
        rid = rule.get("rule_id") or rule.get("id")
        for where, value in term_refs(rule):
            if isinstance(value, str) and _ID_RX.match(value) and value in d.terms:
                canon = d.canonical(value)
                used.setdefault(canon, set()).add(rule.get("stage", "?"))
                if canon != value and rewrite:
                    _set(rule, where, canon)
                    rewritten += 1
                continue
            r = d.resolve(str(value))
            problems.append({"rule_id": rid, "where": where, "value": value,
                             "suggest": r["id"], "candidates": r.get("candidates", [])})
    one_side = sorted(t for t, stages in used.items() if len(stages) == 1)
    return {"ok": not problems, "problems": problems, "rewritten": rewritten,
            "terms_used": len(used), "used_on_one_side_only": one_side}


def _set(rule: dict, where: str, value: str) -> None:
    obj = rule
    parts = re.findall(r"(\w+)(?:\[(\d+)\])?", where)
    for n, (name, idx) in enumerate(parts):
        last = n == len(parts) - 1
        if idx:
            seq = obj[name]
            if last:
                seq[int(idx)] = value
                return
            obj = seq[int(idx)]
        elif last:
            obj[name] = value
        else:
            obj = obj[name]
