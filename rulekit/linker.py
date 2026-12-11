"""연결 link-1(설계도 §9.4, M3): 사실 색인(facts-1)에서 전체 연결 그래프를 만든다.

- 입력은 사실 색인 sqlite 하나와 플랫폼 프로필(`rulekit/platforms`, 작업 폴더 `profiles/`)이다. 출력은 연결 그래프
  sqlite(`nodes`·`edges`·`gaps`·`meta`)다. 파일 결과를 메모리에 다 올리지 않는다: 기호표(형식·메서드·문장·화면)를 먼저
  읽고, 호출·문자열은 파일 단위로 읽어 간선을 바로 쓴다.
- ID(§9.3): `java:<시스템>:<FQN>.<메서드>(<인자 수>)`, framework 최상위는 `fw:<artifactId>@<버전>:<FQN>…`. 같은 이름·같은
  인자 수의 오버로드가 있으면 `(<인자 형식들>)`. 문장 `sql:<시스템>:<namespace>.<id>`, DB 객체 `db:<이름>`, 화면
  `ui:<시스템>:<앱 ID>`, 이벤트 `event:<시스템>:<앱 ID>#<컨트롤>.<이벤트>`, 서브미션 `sub:<시스템>:<앱 ID>#<ID>`,
  주소 `url:<시스템>:<경로>`, 화면 스크립트 함수 `js:<시스템>:<경로>#<함수>`.
- 이름만으로 잇지 않는다: 형식은 패키지·import·같은 패키지·중첩·와일드카드·java.lang 순으로 풀고, 못 풀면 장부에 둔다.
  호출은 받는 쪽 형식(지역·매개변수·필드, 상속받은 필드 포함)의 상속 사슬에서 이름·인자 수로 찾고, 같은 인자 수의
  오버로드는 인자 형식으로 고른다. 하위 형식의 재정의는 `override` 간선으로 잇는다(가상 호출은 넓게: 놓치지 않음).
- DAO 호출은 이름으로 정하지 않고 배운다(§9.2): 같은 (받는 형식, 메서드, 인자 위치)의 문자열 인자가 실제 문장 ID인
  비율·건수가 프로필 기준 이상이면 DAO 호출이다. 사람이 확인한 래퍼는 프로필 `mybatis.dao_methods`.
- 화면 쪽 서브미션 ID는 그 화면 안에서만 찾는다(같은 ID가 여러 화면에 있어도 다른 화면으로 새지 않는다).
- 못 이은 것은 `gaps`(종류, 대상, 건수, 예시)에 남긴다: 소스 없는 형식, 못 푼 형식·받는 쪽, 찾지 못한 메서드·문장·
  핸들러·주소, 동적 문장 ID, 모호한 오버로드.
"""
from __future__ import annotations

import json
import re
import sqlite3
import sys
import time
from collections import defaultdict, deque
from pathlib import Path

from . import codeatoms as ca

LINK_VERSION = "link-1"
EXAMPLES = 5
_IDENT = re.compile(r"^[A-Za-z_$][\w$]*$")
_NEW = re.compile(r"^\(?\s*new\s+([A-Za-z_$][\w$.]*)\s*(?:<[^()]*>)?\s*\([^()]*\)\s*\)?$")
_CAST = re.compile(r"^\(\s*\(\s*([A-Za-z_$][\w$.]*)(?:<[^()]*>)?\s*\)\s*[\w$.]+\s*\)$")
_QUAL = re.compile(r"^[A-Za-z_$][\w$]*(?:\.[A-Za-z_$][\w$]*)+$")

_SCHEMA = """
CREATE TABLE IF NOT EXISTS meta(k TEXT PRIMARY KEY, v TEXT);
CREATE TABLE IF NOT EXISTS nodes(id TEXT PRIMARY KEY, kind TEXT, system TEXT, file TEXT, line INTEGER, entry TEXT,
  data TEXT);
CREATE TABLE IF NOT EXISTS edges(src TEXT, dst TEXT, via TEXT, file TEXT, line INTEGER, data TEXT);
CREATE UNIQUE INDEX IF NOT EXISTS edges_key ON edges(src, dst, via);
CREATE INDEX IF NOT EXISTS edges_dst ON edges(dst);
CREATE TABLE IF NOT EXISTS gaps(kind TEXT, ref TEXT, count INTEGER, examples TEXT, PRIMARY KEY(kind, ref));
CREATE TABLE IF NOT EXISTS sites(src TEXT, dst TEXT, via TEXT, line INTEGER, data TEXT, PRIMARY KEY(src, dst, via, line));
"""


class LinkError(RuntimeError):
    pass


def _rows(con, table, rel=None):
    q = f"SELECT rel, seq, id, line, data FROM {table}" + (" WHERE rel = ?" if rel is not None else "") + \
        " ORDER BY rel, seq"
    for r, seq, rid, line, data in con.execute(q, (rel,) if rel is not None else ()):
        x = json.loads(data)
        back = {"file": r, "id": rid, "line": line}
        yield r, seq, {k: back[k] for k in x.pop("~", ())} | x


class _Gaps:
    def __init__(self):
        self.d = {}

    def add(self, kind, ref, example=None):
        g = self.d.setdefault((kind, ref), [0, []])
        g[0] += 1
        if example is not None and len(g[1]) < EXAMPLES and example not in g[1]:
            g[1].append(example)

    def rows(self):
        return [(k, r, c, json.dumps(ex, ensure_ascii=False)) for (k, r), (c, ex) in sorted(self.d.items())]

    def summary(self):
        out = defaultdict(lambda: [0, 0])
        for (k, _), (c, _) in self.d.items():
            out[k][0] += 1
            out[k][1] += c
        return {k: {"distinct": a, "occurrences": b} for k, (a, b) in sorted(out.items())}


class Linker:
    def __init__(self, facts_db, profile: dict, frameworks: dict | None = None):
        self.fdb = Path(facts_db)
        if not self.fdb.exists():
            raise LinkError(f"사실 색인이 없습니다: {self.fdb}")
        self.con = sqlite3.connect(str(self.fdb))
        self.prof = profile
        js = profile.get("java-spring") or {}
        self.lib_pkgs = tuple(js.get("library_packages") or ())
        self.java_lang = set(js.get("java_lang") or ())
        self.primitives = set(js.get("primitives") or ())
        self.bean_anns = set(js.get("bean_annotations") or ())
        self.entry_anns = set(js.get("entry_annotations") or ())
        mb = profile.get("mybatis") or {}
        self.learn = mb.get("dao_learning") or {"min_hits": 2, "min_ratio": 0.6}
        self.dao_seeds = {(d.get("type", ""), d.get("method", ""), int(d.get("arg", 0))) for d in mb.get("dao_methods") or ()}
        self.ex = profile.get("exbuilder6") or {}
        self.db_lib = tuple((profile.get("oracle") or {}).get("library_prefixes") or ())
        self.batch_methods = tuple((profile.get("spring-batch") or {}).get("entry_methods") or ())
        meta = dict(self.con.execute("SELECT k, v FROM meta").fetchall())
        self.labels = json.loads(meta.get("roots") or '[""]')
        self.single = self.labels == [""]
        self.fw = dict(frameworks or {})
        unknown = sorted(set(self.fw) - set(self.labels))
        if unknown:
            raise LinkError(f"framework로 적은 최상위 이름이 색인에 없습니다: {unknown}")
        self.gaps = _Gaps()
        self.stats = defaultdict(int)
        self.submit_actions, self.screen_info, self.screen_scripts = [], {}, {}
        self._rcache = {}
        self.dao_learned = {}

    # ------------------------------------------------------------ 이름·ID

    def sys_of(self, rel):
        if self.single:
            return "main", rel
        s, _, rest = rel.partition("/")
        return s, rest

    def jprefix(self, sys_):
        return f"fw:{self.fw[sys_]}:" if sys_ in self.fw else f"java:{sys_}:"

    def visible(self, sys_):
        """한 시스템이 볼 수 있는 형식: 자기 것, 그다음 framework 최상위들(이름 순)."""
        return [sys_] + sorted(s for s in self.fw if s != sys_)

    # ------------------------------------------------------------ 1. 기호표

    def load(self):
        t0 = time.perf_counter()
        self.files = {}
        for rel, pkg_row in ((r, x) for r, _, x in _rows(self.con, "java_files")):
            self.files[rel] = (pkg_row.get("package") or "", tuple(pkg_row.get("imports") or ()),
                               tuple(pkg_row.get("static_imports") or ()))
        self.types = {}                    # (sys, fqn) -> info
        self.simple_in_pkg = defaultdict(set)   # (sys, pkg) -> {simple}
        for rel, _, c in _rows(self.con, "types"):
            if not c.get("fqn"):
                continue
            s, _ = self.sys_of(rel)
            pkg = self.files.get(rel, ("",))[0]
            info = {"rel": rel, "kind": c.get("kind"), "supers": c.get("super_types") or [],
                    "fields": c.get("fields") or {}, "quals": c.get("field_qualifiers") or {},
                    "anns": c.get("annotations") or {}, "outer": c.get("outer"), "methods": defaultdict(list),
                    "name": c.get("name")}
            key = (s, c["fqn"])
            if key in self.types:
                self.gaps.add("duplicate_type", f"{s}:{c['fqn']}", rel)
                continue
            self.types[key] = info
            top = c["fqn"][len(pkg) + 1:] if pkg and c["fqn"].startswith(pkg + ".") else c["fqn"]
            self.simple_in_pkg[(s, pkg)].add(sys.intern(top.split(".")[0]))
        for rel, seq, m in _rows(self.con, "members"):
            if not m.get("cls_fqn") or not m["id"].startswith("java:"):
                continue
            s, _ = self.sys_of(rel)
            t = self.types.get((s, m["cls_fqn"]))
            if t is None:
                continue
            name = sys.intern(m["name"])
            t["methods"][name].append((len(m.get("params") or ()), tuple(m.get("params") or ()), bool(m.get("varargs")),
                                       rel, seq, m.get("line"), tuple(m.get("urls") or ()), bool(m.get("batch")),
                                       tuple(a for a in m.get("annotations") or () if a in self.entry_anns)))
        # 상위 형식 풀기(선언한 파일 맥락으로)
        self.supers, self.subs = {}, defaultdict(set)
        self.external_super, self.library_super = {}, set()
        for key, t in self.types.items():
            res, ext = [], []
            for st in t["supers"]:
                r = self.resolve_type(key[0], t["rel"], st, key[1])
                if r[0] == "src":
                    res.append(r[1])
                    self.subs[r[1]].add(key)
                elif r[0] in ("external", "unknown"):
                    ext.append(r[1])
                elif r[0] == "library":
                    self.library_super.add(key)
            self.supers[key] = res
            if ext:
                self.external_super[key] = ext
                for e in ext:
                    self.gaps.add("type_without_source", e, f"{t['rel']} {key[1]}")
        self._rcache = {}   # 상위 형식을 다 푼 뒤 다시(중첩 형식은 상위 형식의 멤버일 수 있다)
        by_name = defaultdict(list)        # (파일, 단순 이름) -> FQN: 상수 키는 선언한 형식의 단순 이름
        for (s, fq), t in self.types.items():
            by_name[(t["rel"], t["name"])].append(fq)
        # 상수(문장 ID에 쓰인 static final 문자열)
        self.consts = {}
        for table in ("constants", "const_concat"):
            for rel, _, c in _rows(self.con, table):
                s, _ = self.sys_of(rel)
                cls, _, fld = c["key"].rpartition(".")
                owners = by_name.get((rel, cls)) or []
                if len(owners) == 1:
                    fq = f"{owners[0]}.{fld}"
                else:
                    pkg = self.files.get(rel, ("",))[0]
                    fq = f"{pkg}.{c['key']}" if pkg else c["key"]
                self.consts[(s, fq)] = (table, c.get("value"))
        # 매퍼 문장
        self.stmts = defaultdict(dict)       # sys -> {ns.id: node}
        self.stmt_info = {}
        for rel, _, st in _rows(self.con, "statements"):
            s, _ = self.sys_of(rel)
            full = st["id"][4:]
            node = f"sql:{s}:{full}"
            if full in self.stmts[s]:
                self.gaps.add("duplicate_statement", node, rel)
                continue
            self.stmts[s][full] = node
            self.stmt_info[node] = {"rel": rel, "line": st.get("line"), "kind": st.get("kind"),
                                    "tables": st.get("tables") or [], "writes": st.get("writes") or [],
                                    "includes": st.get("includes") or [], "calls": st.get("calls") or [],
                                    "unresolved": st.get("unresolved_includes") or []}
        self.stats["load_s"] = round(time.perf_counter() - t0, 2)

    # ------------------------------------------------------------ 형식 풀기

    def is_library(self, fqn):
        return fqn.startswith(self.lib_pkgs)

    def find_type(self, sys_, fqn):
        for s in self.visible(sys_):
            if (s, fqn) in self.types:
                return (s, fqn)
        return None

    def resolve_type(self, sys_, rel, text, cur=None):
        """('src', (sys, fqn)) | ('library', fqn) | ('external', fqn) | ('unknown', text) | ('prim', text)."""
        text = ca._no_generics(text or "").replace("...", "").replace("[]", "").strip()
        if not text:
            return ("unknown", "")
        ck = (rel, text, cur)
        hit = self._rcache.get(ck)
        if hit is None:
            hit = self._rcache[ck] = self._resolve(sys_, rel, text, cur)
        return hit

    def _resolve(self, sys_, rel, text, cur):
        if text in self.primitives:
            return ("prim", text)
        pkg, imports, _ = self.files.get(rel, ("", (), ()))
        head, _, rest = text.partition(".")
        if rest:  # Outer.Inner 또는 전체 이름
            f = self.find_type(sys_, text)
            if f:
                return ("src", f)
            h = self._resolve(sys_, rel, head, cur)
            if h[0] == "src":
                f = self.find_type(sys_, f"{h[1][1]}.{rest}")
                return ("src", f) if f else ("unknown", text)
            if h[0] in ("library", "external"):
                return (h[0], f"{h[1]}.{rest}")
            if _QUAL.match(text) and text[:1].islower():
                return ("library", text) if self.is_library(text) else ("external", text)
            return ("unknown", text)
        # 중첩 형식: 지금 형식과 그 바깥들, 그 상위 형식들의 멤버 형식
        c = cur
        while c:
            f = self.find_type(sys_, f"{c}.{text}")
            if f:
                return ("src", f)
            t = self.types.get(self.find_type(sys_, c) or ("", ""))
            for sup in (self.supers.get(self.find_type(sys_, c)) or []) if t else []:
                f = self.find_type(sys_, f"{sup[1]}.{text}")
                if f:
                    return ("src", f)
            c = t.get("outer") if t else None
        for imp in imports:  # 단일 import
            if imp.endswith("." + text):
                f = self.find_type(sys_, imp)
                if f:
                    return ("src", f)
                return ("library", imp) if self.is_library(imp) else ("external", imp)
        for s in self.visible(sys_):  # 같은 패키지
            if text in self.simple_in_pkg.get((s, pkg), ()):
                return ("src", (s, f"{pkg}.{text}" if pkg else text))
        for imp in imports:  # 와일드카드
            if imp.endswith(".*"):
                base = imp[:-2]
                f = self.find_type(sys_, f"{base}.{text}")
                if f:
                    return ("src", f)
        if text in self.java_lang:
            return ("library", f"java.lang.{text}")
        wild_ext = [i[:-2] for i in imports if i.endswith(".*") and not self.is_library(i[:-2])]
        if wild_ext:  # 와일드카드 import가 소스에 없는 패키지를 가리킨다: 그중 하나에 있을 수 있음
            return ("external", f"{wild_ext[0]}.*.{text}" if len(wild_ext) > 1 else f"{wild_ext[0]}.{text}")
        if any(i.endswith(".*") for i in imports):
            return ("library", f"?.{text}")  # java.util.* 같은 라이브러리 와일드카드에서 온 형식
        return ("unknown", text)

    # ------------------------------------------------------------ 메서드 ID·상속

    def mid(self, key, name, arity, params):
        t = self.types[key]
        same = [m for m in t["methods"][name] if m[0] == arity]
        inner = f"{arity}" if len(same) <= 1 else ",".join(params)
        return f"{self.jprefix(key[0])}{key[1]}.{name}({inner})"

    def ancestors(self, key):
        """key 자신부터 위로(넓이 우선), 한 번씩."""
        seen, q, out = {key}, deque([key]), []
        while q:
            k = q.popleft()
            out.append(k)
            for s in self.supers.get(k, ()):
                if s not in seen:
                    seen.add(s)
                    q.append(s)
        return out

    def descendants(self, key):
        seen, q = {key}, deque([key])
        while q:
            k = q.popleft()
            for s in self.subs.get(k, ()):
                if s not in seen:
                    seen.add(s)
                    q.append(s)
        seen.discard(key)
        return seen

    def _arity_ok(self, m, argc):
        return argc is None or m[0] == argc or (m[2] and argc >= m[0] - 1)

    def _pick(self, key, cands, arg_types, rel):
        """같은 인자 수의 오버로드 가운데 인자 형식이 맞는 것. 못 고르면 전부(모호, 장부)."""
        if len(cands) <= 1:
            return cands, False
        known = [(i, t) for i, t in enumerate(arg_types or ()) if t]
        if known:
            def fits(m):
                for i, t in known:
                    if i >= len(m[1]):
                        return False
                    p = m[1][i].replace("...", "")
                    if p.split(".")[-1] != t.split(".")[-1] and not (p in ("Object",)):
                        return False
                return True
            good = [m for m in cands if fits(m)]
            if len(good) == 1:
                return good, False
            if good:
                cands = good
        return cands, True

    def find_method(self, key, name, argc, arg_types, rel):
        """(대상 메서드 ID들, 모호함, 상위에 소스 없는 형식이 있음)."""
        for k in self.ancestors(key):
            ms = [m for m in self.types[k]["methods"].get(name, ()) if self._arity_ok(m, argc)]
            if ms:
                ms, amb = self._pick(k, ms, arg_types, rel)
                return [self.mid(k, name, m[0], m[1]) for m in ms], amb, False
        ancs = self.ancestors(key)
        if any(k in self.external_super for k in ancs):
            return [], False, "external"
        return [], False, "library" if any(k in self.library_super for k in ancs) else None

    # ------------------------------------------------------------ 2. 간선

    def link(self, graph_db) -> dict:
        t0 = time.perf_counter()
        self.load()
        gdb = Path(graph_db)
        gdb.parent.mkdir(parents=True, exist_ok=True)
        tmp = gdb.with_name(gdb.name + ".tmp")
        for p in (tmp, Path(str(tmp) + "-wal"), Path(str(tmp) + "-shm")):
            if p.exists():
                p.unlink()
        self.g = sqlite3.connect(str(tmp))
        self.g.execute("PRAGMA journal_mode=WAL")
        self.g.execute("PRAGMA synchronous=OFF")
        self.g.executescript(_SCHEMA)
        self.nbuf, self.ebuf, self.sbuf = [], [], []
        self._java_nodes()
        self._java_calls()
        self._overrides()
        self._mapper_interfaces()
        self._screens()
        self._web()
        self._batch()
        self._db()
        self._flush(final=True)
        self._entries()
        self.g.executemany("INSERT OR REPLACE INTO gaps VALUES(?,?,?,?)", self.gaps.rows())
        st = dict(self.stats) | {"gaps": self.gaps.summary()}
        n_nodes = self.g.execute("SELECT COUNT(*) FROM nodes").fetchone()[0]
        n_edges = self.g.execute("SELECT COUNT(*) FROM edges").fetchone()[0]
        by_via = dict(self.g.execute("SELECT via, COUNT(*) FROM edges GROUP BY via").fetchall())
        st |= {"nodes": n_nodes, "edges": n_edges, "edges_by_via": by_via, "total_s": round(time.perf_counter() - t0, 2)}
        for k, v in (("version", LINK_VERSION), ("stats", json.dumps(st, ensure_ascii=False)),
                     ("frameworks", json.dumps(self.fw)), ("facts", str(self.fdb))):
            self.g.execute("INSERT OR REPLACE INTO meta VALUES(?, ?)", (k, v))
        self.g.commit()
        self.g.execute("PRAGMA wal_checkpoint(TRUNCATE)")
        self.g.close()
        self.con.close()
        tmp.replace(gdb)
        return st

    def node(self, nid, kind, system, file=None, line=None, entry=None, data=None):
        self.nbuf.append((nid, kind, system, file, line, entry, json.dumps(data, ensure_ascii=False) if data else None))
        if len(self.nbuf) >= 20000:
            self._flush()

    def edge(self, src, dst, via, file=None, line=None, data=None):
        dj = json.dumps(data, ensure_ascii=False) if data else None
        self.ebuf.append((src, dst, via, file, line, dj))
        if line is not None:          # 같은 두 노드 사이 호출 자리가 여럿이어도 모두 남긴다(간선은 하나)
            self.sbuf.append((src, dst, via, line, dj))
        if len(self.ebuf) >= 50000:
            self._flush()

    def _flush(self, final=False):
        if self.nbuf:
            self.g.executemany("INSERT OR IGNORE INTO nodes VALUES(?,?,?,?,?,?,?)", self.nbuf)
            self.nbuf = []
        if self.ebuf:
            self.g.executemany("INSERT OR IGNORE INTO edges VALUES(?,?,?,?,?,?)", self.ebuf)
            self.ebuf = []
        if self.sbuf:
            self.g.executemany("INSERT OR IGNORE INTO sites VALUES(?,?,?,?,?)", self.sbuf)
            self.sbuf = []
        if final:
            self.g.commit()

    def _java_nodes(self):
        self.urls = defaultdict(lambda: defaultdict(set))   # sys -> url -> {method id}
        self.method_at = {}                                  # (rel, seq) -> (method id, key)
        for key, t in self.types.items():
            for name, ms in t["methods"].items():
                for m in ms:
                    mid = self.mid(key, name, m[0], m[1])
                    self.method_at[(m[3], m[4])] = (mid, key)
                    entry = "scheduled" if m[8] else ("main" if name == "main" and m[7] else None)
                    self.node(mid, "method", key[0], m[3], m[5], entry)
                    for u in m[6]:
                        self.urls[key[0]][u].add(mid)

    def _str_value(self, sys_, rel, cls_key, parts, seen=()):
        """문자열 조각 → 값(못 풀면 None). 이름 조각은 같은 형식·import한 형식·static import의 상수."""
        out = ""
        for kind, v in parts:
            if kind == "lit":
                out += v
            elif kind == "name":
                c = self._const(sys_, rel, cls_key, v, seen)
                if c is None:
                    return None
                out += c
            else:
                return None
        return out

    def _const(self, sys_, rel, cls_key, name, seen):
        head, _, field = name.rpartition(".")
        cands = []
        if not head:
            k = cls_key
            while k:  # 자기 형식과 바깥 형식, 상위 형식의 상수
                for a in self.ancestors(k):
                    cands.append(f"{a[1]}.{field}")
                o = self.types[k].get("outer")
                k = self.find_type(sys_, o) if o else None
            for si in self.files.get(rel, ("", (), ()))[2]:
                if si.endswith("." + field):
                    cands.append(si)
                elif si.endswith(".*"):
                    cands.append(f"{si[:-2]}.{field}")
        else:
            r = self.resolve_type(sys_, rel, head, cls_key[1] if cls_key else None)
            if r[0] == "src":
                cands += [f"{a[1]}.{field}" for a in self.ancestors(r[1])]
        for fq in cands:
            for s in self.visible(sys_):
                v = self.consts.get((s, fq))
                if v is None or (s, fq) in seen:
                    continue
                table, val = v
                if table == "constants":
                    return val if isinstance(val, str) else None
                # const_concat: 정의한 형식의 맥락에서 다시 푼다
                owner = self.find_type(s, fq.rsplit(".", 1)[0])
                orel = self.types[owner]["rel"] if owner else rel
                return self._str_value(s, orel, owner, val, seen + ((s, fq),))
        return None

    def _field_type(self, key, name):
        """상속받은 필드까지: (형식 풀기 결과, 한정자)."""
        for k in self.ancestors(key):
            t = self.types[k]
            if name in t["fields"]:
                return self.resolve_type(k[0], t["rel"], t["fields"][name], k[1]), t["quals"].get(name), k
        return None, None, None

    def _receiver(self, sys_, rel, key, c):
        recv = (c.get("receiver") or "").replace("this.", "")
        if c.get("new"):
            return self.resolve_type(sys_, rel, c.get("receiver_type") or "", key[1]), None
        if not recv or recv == "this":
            return ("src", key), None
        if recv == "super":
            sup = self.supers.get(key) or []
            if sup:
                return ("src", sup[0]), None
            ext = self.external_super.get(key)
            return (("external", ext[0]) if ext else ("library", "java.lang.Object")), None
        rt = c.get("receiver_type") or ""
        if rt:
            # 지역 변수·매개변수 형식(필드면 상속까지 같은 형식): 이 파일 맥락으로
            return self.resolve_type(sys_, rel, rt, key[1]), None
        if _IDENT.match(recv):
            ft, q, _ = self._field_type(key, recv)
            if ft is not None:
                return ft, q or recv
            r = self.resolve_type(sys_, rel, recv, key[1])  # 정적 호출 Foo.bar()
            if r[0] != "unknown" or recv[:1].isupper():
                return r, None
            return None, None
        m = _NEW.match(recv) or _CAST.match(recv)     # new S().f(), ((S) o).f()
        if m:
            return self.resolve_type(sys_, rel, m.group(1), key[1]), None
        if _QUAL.match(recv):
            r = self.resolve_type(sys_, rel, recv, key[1])  # a.b.Foo.bar(), Outer.Inner.bar()
            if r[0] != "unknown":
                return r, None
            head, _, tail = recv.partition(".")
            ft, _, _ = self._field_type(key, head)
            if ft is not None and ft[0] == "src" and "." not in tail:
                ft2, q2, _ = self._field_type(ft[1], tail)
                if ft2 is not None:
                    return ft2, q2 or tail
        return None, None

    def _java_calls(self):
        method_names = defaultdict(set)   # 이름 -> {인자 수}: 받는 쪽을 못 풀었을 때 장부 판단용
        for t in self.types.values():
            for name, ms in t["methods"].items():
                for m in ms:
                    method_names[name].add(m[0])
        learn = defaultdict(lambda: [0, 0, 0])   # (형식, 메서드, 위치) -> [맞음, 어긋남, 동적]
        hits, misses, dyn = [], [], []
        cur_rel, buf = None, []

        def run_file(rel, calls):
            sys_, _ = self.sys_of(rel)
            for seq, c in calls:
                at = self.method_at.get((rel, c.get("mi")))
                if at is None:
                    continue
                caller, key = at
                self.stats["java_calls"] += 1
                if c.get("ref"):
                    c = c | {"argc": None}       # 메서드 참조: 인자 수를 모른다
                r, qual = self._receiver(sys_, rel, key, c)
                name = "<init>" if c.get("new") else c["name"]
                tkey = None
                targets, amb = [], False
                if r is None:
                    exts = next((self.external_super[k] for k in self.ancestors(key) if k in self.external_super), None)
                    recv0 = (c.get("receiver") or "").replace("this.", "")
                    if exts and _IDENT.match(recv0) and recv0[:1].islower():
                        # 소스에 없는 상위 형식에서 물려받았을 필드
                        self.gaps.add("call_into_missing_source", f"{exts[0]}#{recv0}.{c['name']}/{c.get('argc', 0)}",
                                      f"{rel}:{c.get('line')}")
                    elif c["name"] in method_names and c.get("argc", 0) in method_names[c["name"]]:
                        self.gaps.add("receiver_unknown", f"{c['name']}/{c.get('argc', 0)}",
                                      f"{rel}:{c.get('line')} {c.get('receiver')}")
                    else:
                        self.stats["library_calls"] += 1
                elif r[0] == "src":
                    tkey = r[1]
                    if c.get("new"):
                        simple = self.types[tkey]["name"]
                        ms = [m for m in self.types[tkey]["methods"].get(simple, ()) if self._arity_ok(m, c.get("argc", 0))]
                        ms, amb = self._pick(tkey, ms, c.get("arg_types"), rel)
                        targets = [self.mid(tkey, simple, m[0], m[1]) for m in ms]
                        if targets:
                            self.stats["constructor_calls"] += 1
                    else:
                        targets, amb, ext = self.find_method(tkey, name, c.get("argc", 0), c.get("arg_types"), rel)
                        if not targets and not c.get("receiver") and "." not in name:
                            k = tkey  # 바깥 형식의 메서드(중첩 클래스 안에서 이름만으로 부름)
                            while not targets and self.types[k].get("outer"):
                                k = self.find_type(k[0], self.types[k]["outer"])
                                if k is None:
                                    break
                                targets, amb, ext2 = self.find_method(k, name, c.get("argc", 0), c.get("arg_types"), rel)
                                ext = ext or ext2
                        if not targets and not c.get("receiver"):
                            targets = self._static_import(sys_, rel, name, c.get("argc", 0))
                        if not targets:
                            if ext == "library" or name in _OBJECT_METHODS:
                                self.stats["library_calls"] += 1
                            elif ext:
                                exts = self.external_super.get(next(k for k in self.ancestors(tkey)
                                                                     if k in self.external_super))
                                self.gaps.add("call_into_missing_source", f"{exts[0]}#{name}/{c.get('argc', 0)}",
                                              f"{rel}:{c.get('line')}")
                            else:
                                self.gaps.add("method_not_found", f"{self.jprefix(tkey[0])}{tkey[1]}#{name}/{c.get('argc', 0)}",
                                              f"{rel}:{c.get('line')}")
                    if amb:
                        self.gaps.add("ambiguous_overload", targets[0].rsplit("(", 1)[0], f"{rel}:{c.get('line')}")
                    for tg in targets:
                        self.edge(caller, tg, "call", rel, c.get("line"), {"ambiguous": True} if amb else None)
                    if targets:
                        self.stats["java_calls_linked"] += 1
                elif r[0] == "library":
                    self.stats["library_calls"] += 1
                elif r[0] == "external":
                    self.gaps.add("type_without_source", r[1], f"{rel}:{c.get('line')}")
                elif r[0] == "unknown":
                    self.gaps.add("unresolved_type", r[1], f"{rel}:{c.get('line')}")
                # DAO 학습 자료: 문자열 인자
                for pos, parts in c.get("str_args") or ():
                    tname = tkey[1] if tkey else (r[1] if r and isinstance(r[1], str) else "?" + (c.get("receiver") or ""))
                    lk = (tname, c["name"], pos)
                    val = self._str_value(sys_, rel, key, parts)
                    if val is None:
                        if any(k == "expr" for k, _ in parts) or any(k == "name" for k, _ in parts):
                            learn[lk][2] += 1
                            dyn.append((lk, caller, rel, c.get("line"), "".join(v for _, v in parts)))
                        continue
                    stmt = self._stmt(sys_, val)
                    if stmt:
                        learn[lk][0] += 1
                        hits.append((lk, caller, stmt, rel, c.get("line")))
                    elif ca._MAPPER_ID.match(val):
                        learn[lk][1] += 1
                        misses.append((lk, caller, rel, c.get("line"), val))

        for rel, seq, c in _rows(self.con, "call_sites"):
            if not rel.endswith(".java"):
                continue
            if rel != cur_rel:
                if buf:
                    run_file(cur_rel, buf)
                cur_rel, buf = rel, []
            buf.append((seq, c))
        if buf:
            run_file(cur_rel, buf)
        # 배운 DAO 메서드
        mh, mr = int(self.learn.get("min_hits", 2)), float(self.learn.get("min_ratio", 0.6))
        dao = {}
        for lk, (h, m, d) in learn.items():
            # 동적 인자(변수로 넘긴 ID)는 DAO인지 아닌지 말해 주지 않는다: 비율은 문장 ID처럼 생긴 문자열 가운데 맞은 몫
            if (h >= mh and h / (h + m) >= mr) or lk in self.dao_seeds:
                dao[lk] = {"hits": h, "misses": m, "dynamic": d}
        self.stats["dao_methods_learned"] = len(dao)
        self.dao_learned = {f"{k[0]}#{k[1]}@{k[2]}": v for k, v in sorted(dao.items())}
        linked = set()
        for lk, caller, stmt, rel, line in hits:
            linked.add((caller, stmt))
            self.edge(caller, stmt, "dao_call" if lk in dao else "statement_literal", rel, line,
                      {"dao": f"{lk[0]}#{lk[1]}"} if lk in dao else None)
            self.stats["dao_calls_linked" if lk in dao else "statement_literals"] += 1
        for lk, caller, rel, line, val in misses:
            if lk in dao:
                self.gaps.add("statement_not_found", val, f"{rel}:{line}")
        for lk, caller, rel, line, expr in dyn:
            if lk in dao:
                self.gaps.add("dynamic_statement_id", f"{lk[0]}#{lk[1]}", f"{rel}:{line} {expr}")
        # 호출 인자가 아닌 곳의 문장 ID 문자열(배열·맵에 담아 넘기기 등)
        for rel, seq, s in _rows(self.con, "strings"):
            if not rel.endswith(".java"):
                continue
            at = self.method_at.get((rel, s.get("mi")))
            if at is None:
                continue
            stmt = self._stmt(self.sys_of(rel)[0], s["value"])
            if stmt and (at[0], stmt) not in linked:
                linked.add((at[0], stmt))
                self.edge(at[0], stmt, "statement_literal", rel, s.get("line"))
                self.stats["statement_literals"] += 1
        self._flush()

    def _static_import(self, sys_, rel, name, argc):
        out = []
        for si in self.files.get(rel, ("", (), ()))[2]:
            owner = si[:-2] if si.endswith(".*") else (si.rsplit(".", 1)[0] if si.endswith("." + name) else None)
            if not owner:
                continue
            k = self.find_type(sys_, owner)
            if k:
                out += self.find_method(k, name, argc, None, rel)[0]
        return out

    def _stmt(self, sys_, val):
        for s in self.visible(sys_):
            n = self.stmts.get(s, {}).get(val)
            if n:
                return n
        return None

    def _overrides(self):
        n = 0
        for key, t in self.types.items():
            ancs = self.ancestors(key)[1:]
            if not ancs:
                continue
            for name, ms in t["methods"].items():
                for m in ms:
                    for a in ancs:
                        hit = [x for x in self.types[a]["methods"].get(name, ()) if x[0] == m[0] and x[2] == m[2]]
                        if len(hit) > 1:
                            hit = [x for x in hit if tuple(p.split(".")[-1] for p in x[1]) ==
                                   tuple(p.split(".")[-1] for p in m[1])] or hit
                        for x in hit:
                            self.edge(self.mid(a, name, x[0], x[1]), self.mid(key, name, m[0], m[1]), "override",
                                      t["rel"], m[5])
                            n += 1
        self.stats["override_edges"] = n
        self._flush()

    def _mapper_interfaces(self):
        n = 0
        for key, t in self.types.items():
            if t["kind"] != "interface":
                continue
            for s in self.visible(key[0]):
                stm = self.stmts.get(s, {})
                for name, ms in t["methods"].items():
                    node = stm.get(f"{key[1]}.{name}")
                    if node:
                        for m in ms:
                            self.edge(self.mid(key, name, m[0], m[1]), node, "mapper_interface", t["rel"], m[5])
                            n += 1
        self.stats["mapper_interface_edges"] = n

    # ------------------------------------------------------------ 화면(eXBuilder6)

    def _screens(self):
        exts = tuple(e.lower() for e in self.ex.get("screen_extensions") or (".clx",))
        self.screens = {}                      # rel -> (sys, app id, node)
        js_fns = defaultdict(set)              # js rel -> {function name}
        for rel, _, m in _rows(self.con, "members"):
            if m["id"].startswith("js:") and "#" in m["id"]:
                js_fns[rel].add(m["id"].split("#", 1)[1])
        for rel, _, x in _rows(self.con, "ui_objects"):
            s, r = self.sys_of(rel)
            low = r.lower()
            ext = next((e for e in exts if low.endswith(e)), None)
            if ext is None and low.endswith(".clx.js"):
                ext = ".clx.js"
            if ext is None:
                continue
            app = r[: len(r) - len(ext)]
            node = f"ui:{s}:{app}"
            self.screens[rel] = (s, app, node)
            self.node(node, "screen", s, rel, 1, "screen")
        # 컴파일된 .clx.js와 원본 .clx가 둘 다 있으면 화면 하나
        for rel in [r for r in self.screens if r.lower().endswith(".clx.js") and r[:-3] in self.screens]:
            del self.screens[rel]
        by_app = defaultdict(list)
        for rel, (s, app, node) in self.screens.items():
            by_app[s].append((app, node))
        self.screen_scripts = {}
        subs_of = defaultdict(dict)            # screen rel -> {sub id: action}
        for rel, _, sb in _rows(self.con, "submissions"):
            sid = sb.get("id")
            if not sid and sb.get("var"):      # app.lookup("subX").action = "/x.do"
                m = re.search(r"lookup\(\s*[\"']([^\"']+)[\"']\s*\)$", sb["var"])
                sid = m.group(1) if m else None
            if sid:
                if sb.get("action") or sid not in subs_of[rel]:
                    subs_of[rel][sid] = sb.get("action")
            elif sb.get("action"):
                self.gaps.add("submission_unnamed", sb["action"], rel)
        for rel, (s, app, node) in self.screens.items():
            script = None
            for cand in (rel.rsplit(".", 1)[0] + ".js", rel + ".js") if not rel.lower().endswith(".js") else (rel,):
                if cand in js_fns or self.con.execute("SELECT 1 FROM files WHERE rel = ?", (cand,)).fetchone():
                    script = cand
                    break
            subs = dict(subs_of.get(rel, {}))
            if script and script != rel:
                for k, v in subs_of.get(script, {}).items():
                    if v or k not in subs:
                        subs[k] = v
            if script:
                self.screen_scripts[script] = rel
            for sid, action in subs.items():
                sn = f"sub:{s}:{app}#{sid}"
                self.node(sn, "submission", s, rel, None, None, {"action": action})
                self.edge(node, sn, "declares", rel)
                if action:
                    self.submit_actions.append((s, sn, action, rel))
                else:
                    self.gaps.add("submission_without_action", sn, rel)
            self.screen_info[rel] = (s, app, node, script, set(subs))
        # 이벤트 → 핸들러
        for rel, _, ev in _rows(self.con, "ui_events"):
            if rel not in self.screen_info:
                continue
            s, app, node, script, _ = self.screen_info[rel]
            en = f"event:{s}:{app}#{ev['control']}.{ev['event']}"
            self.node(en, "event", s, rel, ev.get("line"), "event")
            self.edge(node, en, "declares", rel, ev.get("line"))
            if script and ev["handler"] in js_fns.get(script, ()):
                self.edge(en, f"js:{s}:{self.sys_of(script)[1]}#{ev['handler']}", "handler", rel, ev.get("line"))
            else:
                self.gaps.add("handler_not_found", f"{en}->{ev['handler']}", rel)
        # 다른 화면을 담는 속성(embeddedapp 등)
        for rel, _, ar in _rows(self.con, "app_refs"):
            if rel in self.screen_info:
                s = self.screen_info[rel][0]
                hit = self._app_match(by_app[s], ar["app"])
                if hit:
                    self.edge(self.screen_info[rel][2], hit, "embeds", rel)
                else:
                    self.gaps.add("app_ref_unmatched", ar["app"], rel)
        # 스크립트 함수 노드, 문자열(서브미션 ID·화면 ID), 호출
        js_objects = defaultdict(set)
        for rel, _, mo in _rows(self.con, "modules"):
            s, _ = self.sys_of(rel)
            js_objects[(s, mo["key"])].add(f"js:{s}:{self.sys_of(rel)[1]}#{mo['value'].split('#', 1)[1]}"
                                           if "#" in str(mo.get("value")) else None)
        for rel, fns in js_fns.items():
            s, r = self.sys_of(rel)
            for f in fns:
                self.node(f"js:{s}:{r}#{f}", "js_function", s, rel)
        need_slash = bool(self.ex.get("screen_ref_needs_slash", True))
        for rel, _, st in _rows(self.con, "strings"):
            owner = st.get("from") or ""
            if not rel.lower().endswith(".js") or "#" not in owner:
                continue
            s, r = self.sys_of(rel)
            fn = f"js:{s}:{r}#{owner.split('#', 1)[1]}"
            scr = self.screen_scripts.get(rel)
            v = st["value"]
            if scr and v in self.screen_info[scr][4]:
                self.edge(fn, f"sub:{s}:{self.screen_info[scr][1]}#{v}", "submission_ref", rel, st.get("line"))
            elif (not need_slash or "/" in v) and len(v) > 1:
                hit = self._app_match(by_app[s], v)
                if hit:
                    self.edge(fn, hit, "opens_screen", rel, st.get("line"))
        for rel, _, c in _rows(self.con, "call_sites"):
            if not rel.lower().endswith(".js"):
                continue
            s, r = self.sys_of(rel)
            frm = c["from"]
            src = f"js:{s}:{r}#{frm.split('#', 1)[1]}" if "#" in frm else f"js:{s}:{r}#(file)"
            if "#" not in frm:
                self.node(src, "js_function", s, rel)
            if c.get("callback"):
                if c["name"] in js_fns.get(rel, ()) and f"js:{s}:{r}#{c['name']}" != src:
                    self.edge(src, f"js:{s}:{r}#{c['name']}", "callback", rel, c.get("line"))
                continue
            recv = (c.get("receiver") or "").removeprefix("window.")
            if recv:
                tg = {x for x in js_objects.get((s, f"{recv}.{c['name']}"), ()) if x}
                for t in sorted(tg):
                    self.edge(src, t, "call", rel, c.get("line"))
                if not tg:
                    self.stats["js_platform_calls"] += 1
            elif c["name"] in js_fns.get(rel, ()):
                self.edge(src, f"js:{s}:{r}#{c['name']}", "call", rel, c.get("line"))
        self._flush()

    def _app_match(self, apps, value):
        v = value.strip().lstrip("/")
        for e in self.ex.get("screen_extensions") or (".clx",):
            if v.lower().endswith(e.lower()):
                v = v[: -len(e)]
        if not v:
            return None
        exact = [n for a, n in apps if a == v]
        if exact:
            return exact[0]
        suf = [n for a, n in apps if a.endswith("/" + v)]
        return suf[0] if len(suf) == 1 else None

    def _web(self):
        n_exact = n_norm = 0
        norm = defaultdict(lambda: defaultdict(set))
        for s, um in self.urls.items():
            for u, ms in um.items():
                k = ca._url_key(u)
                norm[s][k].add(u)
                un = f"url:{s}:{k}"
                self.node(un, "url", s)
                for m in ms:
                    self.edge(un, m, "mapping")
        for s, sn, action, rel in self.submit_actions:
            k = ca._url_key(action)
            hit = norm[s].get(k)
            if not hit and k.count("/") >= 2:      # /<컨텍스트>/income/find.do -> /income/find
                hit = norm[s].get("/" + k.split("/", 2)[2])
                if hit:
                    k = "/" + k.split("/", 2)[2]
            if hit:
                self.edge(sn, f"url:{s}:{k}", "action", rel)
                n_exact += ca._url_key(action) == k
                n_norm += ca._url_key(action) != k
            else:
                self.gaps.add("action_unmatched", f"{s}:{action}", sn)
        self.stats["actions_linked"] = n_exact + n_norm
        self.stats["actions_context_stripped"] = n_norm
        self._flush()

    def _batch(self):
        for rel, _, j in _rows(self.con, "jobs"):
            if not j["id"].startswith("batchjob:"):
                continue
            s, r = self.sys_of(rel)
            jn = f"batch:{s}:{r}#{j['id'].split('#', 1)[1]}"
            self.node(jn, "batch_job", s, rel, j.get("line"), "batch_job")
            for cls in j.get("classes_fqn") or j.get("classes") or ():
                key = self.find_type(s, cls)
                if key is None:
                    cand = [k for k in self.types if k[0] in self.visible(s) and k[1].endswith("." + cls)]
                    key = cand[0] if len(cand) == 1 else None
                if key is None:
                    self.gaps.add("batch_class_not_found", cls, rel)
                    continue
                names = j.get("methods") or self.batch_methods
                found = False
                for a in self.ancestors(key):
                    for name in names:
                        for m in self.types[a]["methods"].get(name, ()):
                            self.edge(jn, self.mid(a, name, m[0], m[1]), "batch_job", rel)
                            found = True
                if not found:
                    self.gaps.add("batch_method_not_found", f"{cls}#{'/'.join(names)}", rel)
        self._flush()

    def _db(self):
        units = {}
        for rel, _, u in _rows(self.con, "plsql_units"):
            name = u["id"][6:]
            units[name] = u | {"rel": rel}
            self.node(f"db:{name}", u.get("kind", "").lower() or "plsql", "db", rel, u.get("line"),
                      "trigger" if u.get("kind") == "TRIGGER" else None)

        def target(name, pkg=None):
            name = name.upper()
            if name in units:
                return f"db:{name}"
            if pkg and f"{pkg}.{name}" in units:
                return f"db:{pkg}.{name}"
            tail = name.split(".")[-1]
            cand = [k for k in units if k == tail or k.endswith("." + tail)]
            return f"db:{cand[0]}" if len(cand) == 1 else None
        triggers = defaultdict(list)
        for name, u in units.items():
            if u.get("kind") == "TRIGGER" and u.get("on_table"):
                triggers[u["on_table"]].append((name, set(u.get("events") or ())))
        verb = {"insert": "INSERT", "update": "UPDATE", "delete": "DELETE"}
        for node, st in self.stmt_info.items():
            s = node.split(":", 2)[1]
            # 문장도 노드로 둔다(M4 코드 쪽이 매퍼 파일·줄을 찾는다). data: 종류·쓰는 테이블
            self.node(node, "statement", s, st["rel"], st["line"],
                      data={"kind": st["kind"], "writes": st["writes"]} if st["kind"] or st["writes"] else None)
            for inc in st["includes"]:
                tgt = self._stmt(s, inc)
                if tgt:
                    self.edge(node, tgt, "include", st["rel"], st["line"])
            for ref in st["unresolved"]:
                self.gaps.add("include_not_found", ref, node)
            tables = {x.upper() for x in st["tables"]} | {x.upper() for x in st["writes"]}
            for c in st["calls"]:
                c = c.upper()
                if self._db_skip(c) or c in tables:
                    continue
                t = target(c)
                if t:
                    self.edge(node, t, "db_call", st["rel"], st["line"])
                else:
                    self.gaps.add("db_object_without_source", c, node)
            ev = verb.get(st["kind"] or "")
            for tbl in st["writes"]:
                for name, evs in triggers.get(tbl.upper(), ()):
                    if not ev or not evs or ev in evs:
                        self.edge(node, f"db:{name}", "trigger", st["rel"], st["line"])
        for name, u in units.items():
            pkg = name.split(".")[0] if "." in name else None
            utables = {x.upper() for x in (u.get("tables") or []) + (u.get("writes") or [])}
            for c in u.get("calls") or ():
                if self._db_skip(c.upper()) or c.upper() in utables:
                    continue
                t = target(c, pkg)
                if t and t != f"db:{name}":
                    self.edge(f"db:{name}", t, "db_call", u["rel"], u.get("line"))
                elif not t:
                    self.gaps.add("db_object_without_source", c.upper(), f"db:{name}")
            for tbl in u.get("writes") or ():
                for tn, _ in triggers.get(tbl.upper(), ()):
                    if tn != name:
                        self.edge(f"db:{name}", f"db:{tn}", "trigger", u["rel"], u.get("line"))
        for rel, _, j in _rows(self.con, "jobs"):
            if not j["id"].startswith("dbjob:"):
                continue
            jn = f"dbjob:{j['id'][6:]}"
            self.node(jn, "db_job", "db", rel, j.get("line"), "db_job")
            t = target(j["target"])
            if t:
                self.edge(jn, t, "db_job", rel, j.get("line"))
            else:
                self.gaps.add("db_object_without_source", j["target"], jn)
        self._flush()

    def _db_skip(self, c):
        return (c.split(".")[-1] in ca._SQL_BUILTIN or c in ca._SQL_KEYWORDS or c in ca._PLSQL_BUILTIN
                or c.startswith(self.db_lib))

    def _entries(self):
        """들어오는 간선이 없는 주소는 직접 부르는 진입점(다른 화면·외부 연계)일 수 있다: 표시."""
        self.g.execute("""UPDATE nodes SET entry = 'url_unreferenced' WHERE kind = 'url' AND entry IS NULL
                          AND id NOT IN (SELECT dst FROM edges)""")
        self.g.commit()


_OBJECT_METHODS = {"equals", "hashCode", "toString", "getClass", "notify", "notifyAll", "wait", "clone", "finalize",
                   "compareTo", "name", "ordinal", "values", "valueOf"}


def link(facts_db, graph_db, profile: dict, frameworks: dict | None = None) -> dict:
    lk = Linker(facts_db, profile, frameworks)
    st = lk.link(graph_db)
    st["dao_learned"] = lk.dao_learned
    return st


# ------------------------------------------------------------------ 코퍼스 사례(code-link-1)

def run_case(data):
    """코퍼스 code층(형식 code-link-1): 합성 소스 최상위들을 임시 폴더에 쓰고 색인·연결한 뒤 탐침에 답한다.
    값: edges {"src -> dst": [via...] | None}, reach {"src -> dst": bool}, gaps ["종류 대상"](정렬)."""
    import tempfile
    from . import facts as F, platform as P
    if isinstance(data, list):
        return [[run_case(x)] for x in data]
    if data.get("format") != "code-link-1":
        raise LinkError(f"형식이 다릅니다: {data.get('format')}")
    prof = P.load()
    for k, v in (data.get("profile") or {}).items():
        prof[k] = (prof.get(k) or {}) | v
    with tempfile.TemporaryDirectory() as td:
        td = Path(td)
        roots = []
        for label, files in sorted(data["roots"].items()):
            base = td / "src" / (label or "main")
            for rel, text in files.items():
                p = base / rel
                p.parent.mkdir(parents=True, exist_ok=True)
                p.write_bytes(text.encode("utf-8"))
            roots.append(f"{label}={base}" if label else str(base))
        F.build(roots if len(roots) > 1 else roots[0], td / "facts.sqlite", profile=prof, workers=1)
        link(td / "facts.sqlite", td / "graph.sqlite", prof, data.get("frameworks"))
        g = Graph(td / "graph.sqlite")
        try:
            probes = data.get("probes") or {}
            edges = {f"{a} -> {b}": (g.edge(a, b) or None) for a, b in probes.get("edges") or ()}
            reach = {f"{a} -> {b}": g.path(a, b) is not None for a, b in probes.get("reach") or ()}
            gaps = sorted(f"{x['kind']} {x['ref']}" for x in g.gaps())
        finally:
            g.close()
    return {"verdict": "linked", "warnings": [], "value": {"edges": edges, "reach": reach, "gaps": gaps}}


# ------------------------------------------------------------------ 그래프 읽기

class Graph:
    def __init__(self, db):
        self.db = Path(db)
        if not self.db.exists():
            raise LinkError(f"연결 그래프가 없습니다: {self.db}")
        self.con = sqlite3.connect(str(self.db))

    def close(self):
        self.con.close()

    def meta(self):
        return dict(self.con.execute("SELECT k, v FROM meta").fetchall())

    def node(self, nid):
        r = self.con.execute("SELECT id, kind, system, file, line, entry, data FROM nodes WHERE id = ?", (nid,)).fetchone()
        if r is None:
            return None
        return {"id": r[0], "kind": r[1], "system": r[2], "file": r[3], "line": r[4], "entry": r[5],
                "data": json.loads(r[6]) if r[6] else None}

    def out(self, src):
        return [{"to": d, "via": v, "file": f, "line": ln, "data": json.loads(x) if x else None}
                for d, v, f, ln, x in self.con.execute(
                    "SELECT dst, via, file, line, data FROM edges WHERE src = ? ORDER BY dst, via", (src,))]

    def sites(self, src, dst, via):
        """src → dst(via) 호출 자리 줄 번호 전부(간선 하나에 묶인 여러 호출)."""
        try:
            r = self.con.execute("SELECT line FROM sites WHERE src = ? AND dst = ? AND via = ? ORDER BY line",
                                 (src, dst, via)).fetchall()
        except sqlite3.OperationalError:       # 표가 없던 그래프
            r = []
        return [x[0] for x in r]

    def into(self, dst):
        return [{"from": s, "via": v, "file": f, "line": ln}
                for s, v, f, ln in self.con.execute(
                    "SELECT src, via, file, line FROM edges WHERE dst = ? ORDER BY src, via", (dst,))]

    def edge(self, src, dst):
        r = self.con.execute("SELECT via FROM edges WHERE src = ? AND dst = ? ORDER BY via", (src, dst)).fetchall()
        return [x[0] for x in r]

    def path(self, src, dst, limit=200000):
        """src에서 dst까지 가장 짧은 경로(노드 목록) 또는 None."""
        prev, q, n = {src: None}, deque([src]), 0
        while q and n < limit:
            x = q.popleft()
            n += 1
            if x == dst:
                out = []
                while x is not None:
                    out.append(x)
                    x = prev[x]
                return out[::-1]
            for (d,) in self.con.execute("SELECT dst FROM edges WHERE src = ?", (x,)):
                if d not in prev:
                    prev[d] = x
                    q.append(d)
        return None

    def of_kind(self, *kinds):
        q = "SELECT id FROM nodes WHERE kind IN (%s) ORDER BY id" % ",".join("?" * len(kinds))
        return [r[0] for r in self.con.execute(q, kinds)]

    def gaps(self, kind=None):
        q = "SELECT kind, ref, count, examples FROM gaps" + (" WHERE kind = ?" if kind else "") + " ORDER BY kind, ref"
        return [{"kind": k, "ref": r, "count": c, "examples": json.loads(e)}
                for k, r, c, e in self.con.execute(q, (kind,) if kind else ())]


__all__ = ["LINK_VERSION", "link", "run_case", "Linker", "Graph", "LinkError"]
