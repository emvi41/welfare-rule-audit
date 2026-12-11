"""2단계 코드 쪽 규칙화(설계도 §9.5~§9.8, M4): 연결 그래프(link-1) 위에서 진입점마다 효과 지점까지의 경로를 따라가
경로 조건과 효과를 IR 규칙으로 만든다.

- 진입점: 그래프의 화면 이벤트(`event:`)와 배치 잡(`batch:`) 노드. 따라가는 간선: 처리 함수·서브미션·주소·매핑·호출·
  재정의·매퍼 인터페이스·DAO 호출·잡. 호출 지점마다 그 함수 안의 지배 조건(e2e `Guards`)을 붙인다. 반복문·catch 안의
  호출처럼 지배 조건을 구하지 못하는 곳은 버리지 않고 위치 원자(opaque)를 붙인다: 그 아래 효과는 판단 불가 쪽으로 간다.
- 문장: 매퍼 XML을 다시 읽어 `<include>`를 풀고, `<if>`·`<choose>`의 갈래 조합(변형)마다 따로 그린다. 갈래 조건
  (OGNL test)은 매개변수 이름 흐름(§9.5)으로 용어 술어나 상수가 되고, 못 풀면 위치 원자다(동적 SQL은 버리지 않는다).
- 값 흐름(§9.5): `#{키}`의 값은 DAO를 부른 메서드부터 거꾸로 호출자들에서 그 Map에 넣은 값(`put`)을 찾고, 없으면
  화면 요청 데이터의 열이다. 그 열이 선택 컨트롤(콤보 등)에 묶였으면 항목 값마다 선택 원자(`kind: choice`, 출처 =
  그 컨트롤)이고, 입력 컨트롤이나 출처를 모르면 값 집합 미상이다. 자바 식은 프로필의 수 함수 표로 산식이 된다.
- 효과: UPDATE SET·INSERT VALUES의 열 값. 용어의 형식이 코드·참거짓이면 결정(ELIGIBILITY), 수량이면 대입·산식
  (CALCULATION)이다. 값을 모르는 쓰기는 장부의 미해석이다(효과를 지어내지 않는다).
- 맥락(§9.7): 진입점의 메뉴 소속(프로필 `menu`: 화면 파일·배치 잡 → 사업·단계)이다. 사업이 없으면 맥락 미상으로 둔다.
- 전제(§9.6): 프로필이 정한 범주(절차·기술·권한)의 용어에 대한 술어는 조건에서 빼어 `premises`로 옮긴다.

이름·태그·함수 표는 모두 프로필 값이다(`rulekit/platforms/*.json`, 사례·작업 폴더 프로필이 덮어씀).
"""
from __future__ import annotations

import copy
import itertools
import re
import tempfile
import xml.etree.ElementTree as ET
from dataclasses import dataclass, field
from pathlib import Path

from .. import codeatoms as ca
from . import sql3
from .e2e import Glossary, Guards, Unsupported, _find_fn, _split_commas, _Src, norm_name
from .ir import (FALSE, TRUE, And, Atom, Cond, Exists, IRError, Not, Or, Origin, Pred, RowBinding, canon_json,
                 cond_from_json, cond_to_json, normalize_text)
from .substitute import conj

FORMAT = "code-1"
DECIDE_DOMAINS = ("code", "bool")
FREE_VIAS = ("handler", "action", "mapping", "override", "batch_job", "mapper_interface")
GUARDED_VIAS = ("call", "callback", "submission_ref", "dao_call")
ENTRY_KINDS = ("event", "batch_job")


class CodeError(IRError):
    pass


class _NoVal(Exception):
    """값 흐름을 끝까지 풀지 못함(사유)."""


class _ReadVal(_NoVal):
    """값이 DB에서 읽은 한 값(SELECT 값 흐름, §9.6): opaque 원자로 둔다."""

    def __init__(self, atom):
        super().__init__(f"DB 읽기 값 {atom.text}")
        self.atom = atom


def _local(tag) -> str:
    return tag.split("}")[-1].lower() if isinstance(tag, str) else ""


# ================================================================ 값

@dataclass
class Val:
    kind: str                     # lit | expr | choice | read | unknown
    value: object = None          # lit 값 / 산식 JSON / read: DB 한 값 원자
    items: tuple = ()             # 선택 항목 값
    origin: str | None = None     # 선택 원자 출처(컨트롤)
    labels: dict = field(default_factory=dict)
    reason: str = ""


def _lit(v) -> Val:
    return Val("lit", v)


# ================================================================ 경로

@dataclass
class Hop:
    src: str
    via: str
    line: int | None
    dst: str


@dataclass
class Trail:
    entry: str
    hops: list
    conds: list
    stmt: str
    approx: list = field(default_factory=list)      # 지배 조건을 못 구한 호출 지점(사유)
    meta: dict = field(default_factory=dict)        # 지배 조건의 ∃ 읽기 키·방식(효과 기록 read_meta로 넘김, §9.7)


# ================================================================ OGNL test(동적 SQL 갈래 조건)

_OG_TOK = re.compile(r"""\s*(?:(?P<str>'(?:[^'\\]|\\.)*'|"(?:[^"\\]|\\.)*")|(?P<num>-?\d+(?:\.\d+)?)
    |(?P<op>==|!=|<=|>=|&&|\|\||[<>!()])|(?P<id>[A-Za-z_$][\w$.]*(?:\(\))?))""", re.X)
_OG_WORDS = {"and": "&&", "or": "||", "not": "!", "eq": "==", "neq": "!=", "gt": ">", "gte": ">=", "lt": "<", "lte": "<="}
_OG_CMP = {"==": "=", "!=": "!=", "<": "<", "<=": "<=", ">": ">", ">=": ">="}
_FLIP = {"=": "=", "!=": "!=", "<": ">", "<=": ">=", ">": "<", ">=": "<="}


def _og_tokens(s: str) -> list:
    out, i = [], 0
    while i < len(s):
        m = _OG_TOK.match(s, i)
        if not m or m.end() == i:
            if s[i:].strip() == "":
                break
            raise _NoVal(f"OGNL 글자 {s[i:i + 10]!r}")
        k = m.lastgroup
        t = m.group(k)
        if k == "id" and t.lower() in _OG_WORDS:
            k, t = "op", _OG_WORDS[t.lower()]
        elif k == "id" and t in ("null", "true", "false"):
            k = "kw"
        out.append((k, t))
        i = m.end()
    return out


class _Ognl:
    """OGNL 조건식 → IR. 이름은 `name(key)`가 풀고(값·용어·None), 못 풀면 그 조건 전체를 원자로 둔다."""

    def __init__(self, text, name, opaque):
        self.toks, self.i, self.name, self.opaque, self.text = _og_tokens(text), 0, name, opaque, text

    def parse(self) -> Cond:
        c = self.or_()
        if self.i != len(self.toks):
            raise _NoVal("OGNL 끝")
        return c

    def peek(self):
        return self.toks[self.i] if self.i < len(self.toks) else (None, None)

    def or_(self):
        xs = [self.and_()]
        while self.peek() == ("op", "||"):
            self.i += 1
            xs.append(self.and_())
        return xs[0] if len(xs) == 1 else Or(tuple(xs))

    def and_(self):
        xs = [self.not_()]
        while self.peek() == ("op", "&&"):
            self.i += 1
            xs.append(self.not_())
        return xs[0] if len(xs) == 1 else And(tuple(xs))

    def not_(self):
        if self.peek() == ("op", "!"):
            self.i += 1
            return Not(self.not_())
        if self.peek() == ("op", "("):
            self.i += 1
            c = self.or_()
            if self.peek() != ("op", ")"):
                raise _NoVal("OGNL 괄호")
            self.i += 1
            return c
        return self.cmp()

    def operand(self):
        k, t = self.peek()
        self.i += 1
        if k == "str":
            return ("const", t[1:-1])
        if k == "num":
            return ("const", float(t) if "." in t else int(t))
        if k == "kw":
            return ("const", {"null": None, "true": True, "false": False}[t])
        if k == "id":
            return ("name", t)
        raise _NoVal(f"OGNL 피연산자 {t!r}")

    def cmp(self):
        start = self.i
        a = self.operand()
        k, t = self.peek()
        if k == "op" and t in _OG_CMP:
            self.i += 1
            b = self.operand()
            return self.compare(a, _OG_CMP[t], b, start)
        return self.compare(a, "=", ("const", True), start)

    def compare(self, a, op, b, start):
        text = " ".join(t for _, t in self.toks[start:self.i])
        if a[0] == "const" and b[0] == "name":
            a, b, op = b, a, _FLIP[op]
        if a[0] != "name" or b[0] != "const":
            return self.opaque(text)
        r = self.name(a[1])
        if r is None:
            return self.opaque(text)
        if r[0] == "const":
            v, k = r[1], b[1]
            if k is None or v is None:
                hit = (v is None) == (k is None) if op in ("=", "!=") else None
                if hit is None:
                    return self.opaque(text)
                return TRUE if hit == (op == "=") else FALSE
            try:
                ok = {"=": v == k, "!=": v != k, "<": v < k, "<=": v <= k, ">": v > k, ">=": v >= k}[op]
            except TypeError:
                return self.opaque(text)
            return TRUE if ok else FALSE
        _, term, subj = r
        if b[1] is None:
            return Pred(term, subj, "is_null" if op == "=" else "not_null") if op in ("=", "!=") else self.opaque(text)
        if isinstance(b[1], bool):
            return self.opaque(text)
        return Pred(term, subj, op, b[1])


# ================================================================ 코드 쪽

class _Lru(dict):
    """크기 상한이 있는 캐시. 읽거나 넣을 때 맨 뒤로 옮기고, 넘치면 가장 오래 안 쓴 것을 버린다.
    값은 다시 만들 수 있는 것(소스 글자·파싱 결과)만 넣으므로 버려도 출력은 같다."""

    def __init__(self, cap):
        super().__init__()
        self.cap = max(1, int(cap))

    def __getitem__(self, k):
        v = super().pop(k)
        super().__setitem__(k, v)
        return v

    def __setitem__(self, k, v):
        if k in self:
            super().pop(k)
        super().__setitem__(k, v)
        while len(self) > self.cap:
            super().pop(next(iter(self)))


class CodeSide:
    def __init__(self, graph, read, gloss: Glossary, profile: dict, platform: dict, db: dict | None = None,
                 cfg: dict | None = None):
        """graph: `linker.Graph`, read(system, rel) → 바이트, profile: 사내 관례(맵 접근자·결속·메뉴·전제 범주),
        platform: 플랫폼 프로필(이름 → 값), db: 테이블 명세(§9.9), cfg: 경로 수·깊이·변형 수 상한."""
        self.g, self.read, self.gloss, self.profile, self.plat = graph, read, gloss, profile, platform
        self.db = db or {}
        self.cfg = dict({"max_depth": 24, "max_trails": 2000, "max_variants": 64, "source_cache": 512}, **(cfg or {}))
        rb = profile.get("row_binding") or {}
        self.keys = {norm_name(k) for k in rb.get("applicant_keys", ())}
        # 가구원 테이블(§9.6 술어 주체): 관계 코드 열·본인 관계 코드·구성원 정의 술어·관계 이름·1인 관계는 프로필 값
        self.members = {m["table"].upper(): m for m in rb.get("member_tables") or ()}
        self.premise_cats = set(profile.get("premise_categories") or ("procedure", "technical", "authority"))
        self.tables = {}
        for t in (self.db.get("tables") or ()):
            cols = {c["name"].upper(): c for c in t.get("columns") or ()}
            self.tables[t["table"].upper()] = {"keys": [k.upper() for k in t.get("keys") or ()], "columns": cols}
        self.cur_terms = {r["term"] for r in profile.get("current_row") or ()}
        self.biz_terms = set(profile.get("business_keys") or ())
        self.pending_unresolved: list = []
        self._meta_sink = None
        self.extra_paths: list = []
        n = self.cfg["source_cache"]                # 파싱한 소스는 상한까지만 들고 오래된 것부터 버림(전체 규모 메모리)
        self._srcs, self._texts, self._fns, self._stmts = _Lru(n), _Lru(n), _Lru(n), {}
        self.ledger: list = []                     # 미해석·근사(장부, §9.10)
        self.stats = {"entries": 0, "trails": 0, "effects": 0, "variants": 0, "unresolved_writes": 0,
                      "truncated": 0, "loop_approx": 0, "reads_unmodeled": 0, "context_unknown": 0}

    # ---------------------------------------------------------------- 파일
    def text(self, system, rel) -> str:
        k = (system, rel)
        if k not in self._texts:
            data = self.read(system, rel)
            if data is None:
                raise CodeError(f"파일 없음 {system}:{rel}")
            self._texts[k] = data.decode("utf-8") if isinstance(data, bytes) else data
        return self._texts[k]

    def src(self, system, rel) -> _Src:
        k = (system, rel)
        if k not in self._srcs:
            lang = "java" if rel.endswith(".java") else "js"
            self._srcs[k] = _Src(rel, self.text(system, rel).encode("utf-8"), lang)
        return self._srcs[k]

    def fn_of(self, node_id):
        """노드 → (_Src, 함수 AST)."""
        if node_id in self._fns:
            return self._fns[node_id]
        n = self.g.node(node_id)
        if n is None or not n.get("file"):
            raise Unsupported(f"함수 {node_id}의 파일 없음")
        src = self.src(n["system"], n["file"])
        if node_id.startswith("js:"):
            name = node_id.split("#")[-1]
        else:
            name = re.sub(r"\(.*\)$", "", node_id).split(".")[-1]
        fn = _find_fn(src, name, n.get("line"))
        if fn is None:
            raise Unsupported(f"함수 {node_id}를 찾지 못함")
        self._fns[node_id] = (src, fn)
        return self._fns[node_id]

    def guards(self, node_id) -> Guards:
        src, fn = self.fn_of(node_id)
        return Guards(src, fn, self.gloss, self.profile)

    # ---------------------------------------------------------------- 진입점과 맥락
    def entries(self):
        return self.g.of_kind(*ENTRY_KINDS)

    def owner(self, entry) -> list:
        """메뉴 표의 열쇠 후보(앞이 우선): 노드 ID, 시스템:파일[#잡], 파일[#잡]."""
        n = self.g.node(entry) or {}
        f = n.get("file") or ""
        if n.get("kind") == "batch_job":
            f = f"{f}#{entry.split('#', 1)[1]}"
        return [entry, f"{n.get('system')}:{f}", f]

    def context(self, entry):
        menu = self.profile.get("menu") or {}
        for k in self.owner(entry):
            if k in menu:
                ctx = dict(menu[k])
                return {x: ctx[x] for x in ("program", "stage") if ctx.get(x) is not None}
        return None

    # ---------------------------------------------------------------- 경로
    def trails(self, entry) -> list:
        out: list = []
        self._walk(entry, entry, [], [], [], set(), 0, out, {})
        return out

    def _walk(self, entry, node, hops, conds, approx, seen, depth, out, meta):
        if depth > self.cfg["max_depth"] or len(out) >= self.cfg["max_trails"]:
            self.stats["truncated"] += 1
            self.ledger.append({"kind": "truncated", "entry": entry, "at": node})
            return
        if node.startswith("sql:"):
            out.append(Trail(entry, list(hops), list(conds), node, list(approx), dict(meta)))
            return
        for e in self.g.out(node):
            lines = (self.g.sites(node, e["to"], e["via"]) or [e["line"]]) if e["via"] in GUARDED_VIAS else [e["line"]]
            for line in lines:
                self._step(entry, node, e, line, hops, conds, approx, seen, depth, out, meta)

    def _step(self, entry, node, e, line, hops, conds, approx, seen, depth, out, meta):
        via, nxt = e["via"], e["to"]
        m = {}
        if via in FREE_VIAS:
            c, ap = TRUE, None
        elif via in GUARDED_VIAS and line is not None:
            self._meta_sink = {}
            try:
                c, ap = _CodeGuards(self, node, (entry, hops, conds, approx, meta)).at(line), None
                m = self._meta_sink
            except Unsupported as x:
                self.stats["loop_approx"] += 1
                c = Atom("unknown", f"지배 조건 미상: {x}", None, site=f"{node}@{line}", side="code")
                ap = str(x)
            finally:
                self._meta_sink = None
        else:
            if via == "statement_literal":
                self.ledger.append({"kind": "statement_not_via_dao", "entry": entry, "at": node, "stmt": nxt})
            return
        key = (nxt, line)
        if key in seen:
            return
        self._walk(entry, nxt, hops + [Hop(node, via, line, nxt)], conds + [c],
                   approx + ([ap] if ap else []), seen | {key}, depth + 1, out, dict(meta, **m) if m else meta)

    # ---------------------------------------------------------------- 문장(동적 SQL 변형)
    def statement(self, stmt):
        """문장 노드 → (종류, [(그린 SQL, 갈래 [(test, 극성 또는 None, 위치)])]). 변형 수가 상한을 넘으면 Unsupported."""
        if stmt in self._stmts:
            return self._stmts[stmt]
        n = self.g.node(stmt)
        if n is None:
            raise Unsupported(f"문장 {stmt}의 노드 없음")
        system, rel = n["system"], n["file"]
        root = ET.fromstring(ca._blank_doctype(self.text(system, rel)))
        ns = root.get("namespace", "")
        full = stmt.split(":", 2)[2]
        el = next((x for x in root if _local(x.tag) and (f"{ns}.{x.get('id')}" if ns else x.get("id")) == full), None)
        if el is None:
            raise Unsupported(f"문장 {stmt}을 {rel}에서 찾지 못함")
        frags = self._fragments(system)
        tree = self._inline(el, frags, ns, {}, ())
        counter = itertools.count(1)
        variants = self._expand(tree, f"{rel}:{n.get('line')}", counter)
        if len(variants) > self.cfg["max_variants"]:
            raise Unsupported(f"동적 SQL 변형 {len(variants)}개(상한 {self.cfg['max_variants']}, {stmt})")
        out = []
        for t, tests in variants:
            sql, _ = ca._mybatis_sql(t, {}, ns)
            out.append((" ".join(sql.split()), tests))
        self._stmts[stmt] = (_local(el.tag), out)
        return self._stmts[stmt]

    def _fragments(self, system) -> dict:
        k = ("frags", system)
        if k not in self._stmts:
            frags = {}
            for sid in self.g.of_kind("statement"):
                nd = self.g.node(sid)
                if nd["system"] != system:
                    continue
                try:
                    root = ET.fromstring(ca._blank_doctype(self.text(system, nd["file"])))
                except (ET.ParseError, CodeError):
                    continue
                ns = root.get("namespace", "")
                for x in root:
                    if _local(x.tag) == "sql" and x.get("id"):
                        frags[f"{ns}.{x.get('id')}" if ns else x.get("id")] = ET.tostring(x, encoding="unicode")
            self._stmts[k] = frags
        return self._stmts[k]

    def _inline(self, el, frags, ns, props, trail):
        """`<include>`를 조각 내용으로 바꾼 사본(조각은 이름 없는 `frag` 요소, 렌더러가 그대로 이어 붙인다)."""
        new = ET.Element(el.tag, dict(el.attrib))
        new.text, new.tail = el.text, el.tail
        for c in el:
            if not isinstance(c.tag, str):
                continue
            if _local(c.tag) == "include":
                refid = ca._PROP.sub(lambda m: props.get(m.group(1), m.group(0)), c.get("refid") or "")
                full = refid if "." in refid or not ns else f"{ns}.{refid}"
                sub = dict(props)
                for pr in c:
                    if _local(pr.tag) == "property" and pr.get("name"):
                        sub[pr.get("name")] = ca._PROP.sub(lambda m: props.get(m.group(1), m.group(0)),
                                                           pr.get("value") or "")
                w = ET.Element("frag")
                w.tail = c.tail
                if full in frags and full not in trail:
                    fe = self._inline(ca._fragment(frags[full], sub), frags,
                                      full.rsplit(".", 1)[0] if "." in full else ns, sub, trail + (full,))
                    w.text = fe.text
                    for x in fe:
                        w.append(x)
                else:
                    raise Unsupported(f"조각 {full}을 풀지 못함")
                new.append(w)
            else:
                new.append(self._inline(c, frags, ns, props, trail))
        return new

    def _expand(self, el, site, counter):
        """요소 하나의 변형 목록 [(요소, 갈래 조건 목록)]. `<if>`는 넣음·뺌, `<choose>`는 갈래 하나."""
        options_per_child = []
        for c in el:
            tag = _local(c.tag)
            if tag == "if":
                n = next(counter)
                where = f"{site}#if{n}"
                opts = [(self._empty(c.tail), [(c.get("test"), False, where)])]
                for cc, conds in self._expand(c, site, counter):
                    cc.tag = "frag"
                    opts.append((cc, [(c.get("test"), True, where)] + conds))
                options_per_child.append(opts)
            elif tag == "choose":
                n = next(counter)
                whens = [x for x in c if _local(x.tag) == "when"]
                other = next((x for x in c if _local(x.tag) == "otherwise"), None)
                opts = []
                for i, w in enumerate(whens):
                    pre = [(x.get("test"), False, f"{site}#choose{n}.{j}") for j, x in enumerate(whens[:i])]
                    for cc, conds in self._expand(w, site, counter):
                        cc.tag, cc.tail = "frag", c.tail
                        opts.append((cc, pre + [(w.get("test"), True, f"{site}#choose{n}.{i}")] + conds))
                allno = [(x.get("test"), False, f"{site}#choose{n}.{j}") for j, x in enumerate(whens)]
                if other is not None:
                    for cc, conds in self._expand(other, site, counter):
                        cc.tag, cc.tail = "frag", c.tail
                        opts.append((cc, allno + conds))
                else:
                    opts.append((self._empty(c.tail), allno))
                options_per_child.append(opts)
            else:
                options_per_child.append(self._expand(c, site, counter))
        out = []
        cap = self.cfg["max_variants"] + 1
        for combo in itertools.product(*options_per_child) if options_per_child else [()]:
            new = ET.Element(el.tag, dict(el.attrib))
            new.text, new.tail = el.text, el.tail
            conds = []
            for cc, cs in combo:
                new.append(copy.deepcopy(cc))
                conds += cs
            out.append((new, conds))
            if len(out) >= cap:
                break
        return out

    @staticmethod
    def _empty(tail):
        e = ET.Element("frag")
        e.tail = tail
        return e

    # ---------------------------------------------------------------- 값 흐름(§9.5)
    def _map_arg(self, node_id, line, callee_name):
        """node_id 함수의 line 줄에서 callee_name을 부르는 호출의 인자 글자 목록."""
        src, fn = self.fn_of(node_id)
        for n in ca._walk(fn):
            if n.type not in ("method_invocation", "call_expression") or not src.holds(n, line):
                continue
            nm = n.child_by_field_name("name") or n.child_by_field_name("function")
            if nm is None or src.text(nm).split(".")[-1] != callee_name:
                continue
            al = n.child_by_field_name("arguments")
            return [src.text(c) for c in (al.named_children if al is not None else []) if c.type != "comment"]
        return None

    def _params(self, node_id):
        src, fn = self.fn_of(node_id)
        ps = fn.child_by_field_name("parameters")
        out = []
        for p in (ps.named_children if ps is not None else []):
            nm = p.child_by_field_name("name")
            if nm is not None:
                out.append(src.text(nm))
        return out

    def value(self, trail: Trail, key: str) -> Val:
        """`#{key}`의 값: 자바 호출자들의 put → 화면 요청 데이터 → 미상."""
        hops = trail.hops
        # DAO 호출 메서드에서 Map 인자 이름
        last = hops[-1]
        callee, sid_pos = self._dao_method_name(last)
        args = self._map_arg(last.src, last.line, callee) if callee else None
        rest = [a for i, a in enumerate(args or []) if i != sid_pos]
        var = rest[0].strip() if len(rest) == 1 else None
        i = len(hops) - 1
        node, line = last.src, last.line
        while var is not None and node.startswith("java:"):
            if not re.fullmatch(r"[A-Za-z_$][\w$]*", var):
                return Val("unknown", reason=f"Map 인자 식 {var}")
            v = self._put_value(node, line, var, key)
            if v is not None:
                return v
            # 호출자로: 이 메서드의 형식 매개변수 위치 → 호출 지점 인자
            ps = self._params(node)
            if var not in ps:
                return Val("unknown", reason=f"Map {var}의 출처가 매개변수가 아님({node})")
            pos = ps.index(var)
            j = i - 1
            while j >= 0 and hops[j].dst != node:
                j -= 1
            if j < 0:
                break
            h = hops[j]
            if h.via in ("mapping",):
                return self._request_value(trail, key)
            if h.via not in ("call", "override", "mapper_interface"):
                break
            if h.via == "override":
                node, i = h.src, j
                continue
            cargs = self._map_arg(h.src, h.line, re.sub(r"\(.*\)$", "", node).split(".")[-1])
            if not cargs or pos >= len(cargs):
                return Val("unknown", reason=f"호출 인자 위치({h.src}:{h.line})")
            var, node, line, i = cargs[pos].strip(), h.src, h.line, j
        if node.startswith("java:") or var is None:
            return Val("unknown", reason=f"#{{{key}}}의 출처 미상")
        return self._request_value(trail, key)

    def _dao_method_name(self, hop):
        src, fn = self.fn_of(hop.src)
        sid = hop.dst.split(":", 2)[2]
        for n in ca._walk(fn):
            if n.type == "method_invocation" and src.holds(n, hop.line):
                al = n.child_by_field_name("arguments")
                kids = [c for c in (al.named_children if al is not None else []) if c.type != "comment"]
                for i, c in enumerate(kids):
                    if c.type == "string_literal" and ca._strip_quotes(src.text(c)) == sid:
                        return src.text(n.child_by_field_name("name")), i
        return None, None

    def _put_value(self, node, line, var, key):
        """메서드 node에서 line 앞의 `var.put("key", 식)`. 없으면 None, 하나이고 지배하면 그 값, 그 밖은 미상."""
        src, fn = self.fn_of(node)
        g = Guards(src, fn, self.gloss, self.profile)
        puts = []
        for n in ca._walk(fn):
            if n.type != "method_invocation":
                continue
            obj, nm = n.child_by_field_name("object"), n.child_by_field_name("name")
            if obj is None or src.text(obj) != var or src.text(nm) not in self._putters():
                continue
            al = n.child_by_field_name("arguments")
            a = [c for c in (al.named_children if al is not None else []) if c.type != "comment"]
            if len(a) == 2 and a[0].type in ("string_literal",) and ca._strip_quotes(src.text(a[0])) == key:
                if src.span(n)[0] < line:
                    puts.append((n, a[1]))
        if not puts:
            return None
        if len(puts) > 1:
            return Val("unknown", reason=f"{var}.put(\"{key}\") 여러 곳(조건부 값)")
        n, e = puts[0]
        try:
            pre = g.at(src.span(n)[0])
            here = g.at(line)
        except Unsupported as x:
            return Val("unknown", reason=str(x))
        if canon_json(cond_to_json(pre)) != canon_json(cond_to_json(here)) and pre != TRUE:
            return Val("unknown", reason=f"{var}.put(\"{key}\")이 호출을 지배하지 않음(조건부 값)")
        g.node = node
        try:
            return self._jval(g, e, 0)
        except _NoVal as x:
            return Val("unknown", reason=str(x))

    def _putters(self):
        return set(self.profile.get("map_putters") or ("put",))

    # ---- 자바 식 → 값
    def _java(self) -> dict:
        return self.plat.get("java-spring") or {}

    def _jtype(self, g: Guards, n, depth=0):
        """'int' | 'real' | None(모름)."""
        if depth > 12 or n is None:
            return None
        src = g.src
        t = n.type
        if t in ("decimal_integer_literal",):
            return "int"
        if t in ("decimal_floating_point_literal",):
            return "real"
        if t == "parenthesized_expression":
            return self._jtype(g, n.named_children[0], depth + 1)
        if t == "cast_expression":
            ty = src.text(n.child_by_field_name("type"))
            return "int" if ty in ("int", "long", "short", "byte") else ("real" if ty in ("double", "float") else None)
        if t == "identifier":
            decl = self._decl_type(g, src.text(n))
            if decl in ("int", "long", "short", "byte", "Integer", "Long"):
                return "int"
            if decl in ("double", "float", "Double", "Float", "BigDecimal"):
                return "real"
            v = g.env.get(src.text(n))
            return self._jtype(g, v, depth + 1) if v is not None else None
        if t == "method_invocation":
            callee, _ = g._callee(n)
            j = self._java()
            if callee in (j.get("integral_calls") or ()):
                return "int"
            if callee in (j.get("real_calls") or ()):
                return "real"
            fn = (j.get("numeric_calls") or {}).get(callee)
            if fn and fn.get("type"):
                return fn["type"]
            return None
        if t == "binary_expression":
            a = self._jtype(g, n.child_by_field_name("left"), depth + 1)
            b = self._jtype(g, n.child_by_field_name("right"), depth + 1)
            if a is None or b is None:
                return None
            return "int" if a == b == "int" else "real"
        return None

    def _decl_type(self, g: Guards, name):
        src = g.src
        for n in ca._walk(g.fn):
            if n.type in ("local_variable_declaration", "formal_parameter"):
                ty = n.child_by_field_name("type")
                for d in n.named_children:
                    nm = d.child_by_field_name("name") if d.type == "variable_declarator" else (
                        n.child_by_field_name("name") if n.type == "formal_parameter" else None)
                    if nm is not None and src.text(nm) == name and ty is not None:
                        return src.text(ty)
        return None

    def _jval(self, g: Guards, n, depth) -> Val:
        try:
            e = self._jexpr(g, n, depth)
        except _ReadVal as x:
            return Val("read", x.atom)
        if isinstance(e, (int, float, str)) and not (isinstance(e, str) and e.startswith("T:")):
            return _lit(e)
        return Val("expr", e)

    def _jexpr(self, g: Guards, n, depth):
        """자바 식 → 산식 인자(수, 글자 상수, 용어 ID, 산식). 못 풀면 _NoVal."""
        if depth > 16 or n is None:
            raise _NoVal("식 깊이")
        src = g.src
        t = n.type
        v, ok = g._lit(n)
        if ok:
            return v
        if t == "parenthesized_expression":
            return self._jexpr(g, n.named_children[0], depth + 1)
        if t == "cast_expression":
            ty = src.text(n.child_by_field_name("type"))
            inner = self._jexpr(g, n.child_by_field_name("value"), depth + 1)
            if ty in ("int", "long", "short", "byte"):
                return {"op": "trunc", "args": [inner, 0]}
            if ty in ("double", "float"):
                return inner
            raise _NoVal(f"형 변환 {ty}")
        if t == "identifier":
            nm = g.name_of(n)
            if nm is not None:
                return self._term_ref(nm)
            val = g.env.get(src.text(n))
            if val is not None:
                return self._jexpr(g, val, depth + 1)
            raise _NoVal(f"변수 {src.text(n)}의 값 미상")
        if t == "method_invocation":
            nm = g.name_of(n)
            if nm is not None:
                return self._term_ref(nm)
            rd = self._dao_read(g, n)
            if rd is not None:
                raise _ReadVal(rd)
            callee, args = g._callee(n)
            spec = (self._java().get("numeric_calls") or {}).get(callee)
            if spec is None:
                raise _NoVal(f"호출 {callee}의 값 미상")
            vals = [self._jexpr(g, a, depth + 1) for a in args]
            return _fill(spec["expr"], vals)
        if t == "binary_expression":
            op = src.text(n.child_by_field_name("operator"))
            a = self._jexpr(g, n.child_by_field_name("left"), depth + 1)
            b = self._jexpr(g, n.child_by_field_name("right"), depth + 1)
            if op in ("+", "-", "*"):
                return {"op": op, "args": [a, b]}
            if op == "/":
                ta = self._jtype(g, n.child_by_field_name("left"))
                tb = self._jtype(g, n.child_by_field_name("right"))
                if ta is None or tb is None:
                    raise _NoVal("나눗셈 피연산자 형식 미상")
                q = {"op": "/", "args": [a, b]}
                return {"op": "trunc", "args": [q, 0]} if ta == tb == "int" else q
            raise _NoVal(f"연산 {op}")
        raise _NoVal(f"식 {t}")

    def _dao_read(self, g: Guards, n):
        """이 호출이 DAO로 SELECT 문장 하나를 읽으면 그 한 값의 opaque 원자(행이 정해지지 않으면 행 미결정), 아니면 None."""
        node = getattr(g, "node", None)
        if node is None:
            return None
        line = g.src.span(n)[0]
        hits = [e["to"] for e in self.g.out(node) if e["to"].startswith("sql:") and e["via"] in GUARDED_VIAS
                and line in (self.g.sites(node, e["to"], e["via"]) or [e["line"]])]
        if len(hits) != 1:
            return None
        stmt = hits[0]
        try:
            kind, variants = self.statement(stmt)
        except Unsupported:
            kind, variants = None, []
        info = self._subquery(variants[0][0]) if kind == "select" and len(variants) == 1 and not variants[0][1] else None
        if info is None or not re.fullmatch(r"[\w$#]+", info["sel"]):
            return Atom("unknown", f"DB 읽기 {stmt}", None, site=stmt, side="code")
        col, sel = info["sel"], info["rownum"] + info["rest"]
        if info["table"] in self.members and info["bound"]:
            role = self._member_role(info)
            mt = self.members[info["table"]]
            single = role is not None and (role[0] == "self" or (role[1].split(":", 1)[-1] in
                                                                {str(x) for x in mt.get("single") or ()}))
            org = self._row_origin(info["table"], [col], role[1] if role else "member", sel)
            return Atom("unknown", col, org, side="code",
                        reason=None if single and not info["rownum"] and self._member_def_ok(info) else "행 미결정")
        return self._lookup_atom(info, stmt, col, [col], sel)

    # ---- DAO 조회 결과의 행 존재 검사(§9.6 "행이 있는지만 쓰면 ∃")
    def _row_check(self, g, n):
        """`행 == null`·`목록.isEmpty()`·`목록.size() op N`·`건수 op N`(COUNT 조회)이 이 메서드의 DAO 조회 결과를 보면
        그 SELECT의 ∃ 조건(동적 SQL 갈래마다)으로 바꾼다. 해당하지 않으면 None(보통 처리)."""
        t = n.type
        if t == "binary_expression":
            op = g.src.text(n.child_by_field_name("operator"))
            left, right = n.child_by_field_name("left"), n.child_by_field_name("right")
            if op in ("==", "!="):
                for a, b in ((left, right), (right, left)):
                    if b is not None and b.type == "null_literal":
                        hit = self._dao_result(g, a)
                        if hit is None:
                            return None
                        ex = self._row_exists(g, hit, "one")
                        return None if ex is None else (Not(ex) if op == "==" else ex)
            for a, b, flip in ((left, right, False), (right, left, True)):
                v, ok = g._lit(b)
                if not ok or not isinstance(v, (int, float)) or op not in _SIZE_OPS:
                    continue
                o = _FLIP[_SIZE_OPS[op]] if flip else _SIZE_OPS[op]
                pos = _nonzero(o, v)
                if pos is None:
                    continue
                hit, how = self._size_of(g, a)
                if hit is None:
                    continue
                ex = self._row_exists(g, hit, how)
                return None if ex is None else (ex if pos else Not(ex))
            return None
        if t == "method_invocation":
            nm = n.child_by_field_name("name")
            al = n.child_by_field_name("arguments")
            if nm is not None and g.src.text(nm) == "isEmpty" and (al is None or not al.named_children):
                hit = self._dao_result(g, n.child_by_field_name("object"))
                ex = self._row_exists(g, hit, "list") if hit is not None else None
                return None if ex is None else Not(ex)
        return None

    def _size_of(self, g, n):
        """`목록.size()` → (조회, "list"), COUNT 조회 결과 → (조회, "count")."""
        n = self._unwrap(g, n)
        if n is not None and n.type == "method_invocation":
            nm = n.child_by_field_name("name")
            if nm is not None and g.src.text(nm) == "size":
                hit = self._dao_result(g, n.child_by_field_name("object"))
                return (hit, "list") if hit is not None else (None, None)
        hit = self._dao_result(g, n)
        return (hit, "count") if hit is not None else (None, None)

    def _unwrap(self, g, n, depth=0):
        """괄호·형 변환·값 보존 호출·한 번만 정해지는 지역 변수를 벗긴다."""
        while n is not None and depth < 12:
            depth += 1
            if n.type in ("parenthesized_expression", "cast_expression"):
                kids = [c for c in n.named_children if c.type not in ("type_identifier", "integral_type", "generic_type",
                                                                      "floating_point_type", "scoped_type_identifier")]
                n = kids[-1] if kids else None
            elif n.type == "identifier" and g.src.text(n) in g.env:
                n = g.env[g.src.text(n)]
            elif n.type == "method_invocation":
                callee, args = g._callee(n)
                if callee in g.preserving and len(args) == 1:
                    n = args[0]
                else:
                    return n
            else:
                return n
        return n

    def _dao_result(self, g, n):
        """식이 이 메서드에서 DAO로 SELECT 문장 하나를 부른 결과면 (호출 줄, 문장, DAO 메서드 노드 후보), 아니면 None."""
        n = self._unwrap(g, n)
        if n is None or n.type != "method_invocation":
            return None
        name = g.src.text(n.child_by_field_name("name"))
        line = g.src.span(n)[0]
        hits = [e for e in self.g.out(g.node) if e["to"].startswith("sql:") and e["via"] == "dao_call"
                and line in (self.g.sites(g.node, e["to"], e["via"]) or [e["line"]])
                and str((e.get("data") or {}).get("dao", "")).endswith("#" + name)]
        if len(hits) != 1:
            return None
        dao = str(hits[0]["data"]["dao"])
        return line, hits[0]["to"], dao

    def _dao_returns(self, g, hit):
        """DAO 메서드의 반환 형식: 소스가 있으면 선언(목록 형식이면 "list", 아니면 "one"), 없으면 프로필
        `mybatis.dao_methods[].returns`, 그래도 없으면 None."""
        line, _, dao = hit
        fqn, meth = dao.rsplit("#", 1)
        mb = self.plat.get("mybatis") or {}
        lists = set(mb.get("result_list_types") or ())
        for e in self.g.out(g.node):
            if e["via"] != "call" or not e["to"].startswith(f"java:{(self.g.node(g.node) or {}).get('system')}:{fqn}.{meth}("):
                continue
            if line not in (self.g.sites(g.node, e["to"], e["via"]) or [e["line"]]):
                continue
            try:
                dsrc, fn = self.fn_of(e["to"])
            except (Unsupported, CodeError):
                break
            ty = fn.child_by_field_name("type")
            if ty is None:
                break
            text = dsrc.text(ty)
            base = re.sub(r"<.*$", "", text).strip().split(".")[-1]
            return "list" if text.rstrip().endswith("]") or base in lists else "one"
        for d in mb.get("dao_methods") or ():
            if d.get("method") == meth and d.get("type") in (fqn, fqn.split(".")[-1]) and d.get("returns") in ("one", "list"):
                return d["returns"]
        return None

    def _row_exists(self, g, hit, how):
        """`_row_exists_calc`의 결과를 같은 입력(메서드, 조회, 검사 방식, 경로 맥락 전체)마다 한 번만 계산한다.
        같은 지배 조건이 갈래마다 되풀이 평가되므로(합성 측정: 호출 632회 중 서로 다른 입력 158) 다시 계산하지 않는다.
        계산 중 생긴 부수 효과(장부 항목, 통계 증가, ∃ 읽기 메타)를 기록해 두었다가 다시 쓸 때 그대로 되풀이하므로
        결과·장부·통계는 캐시가 없을 때와 같다."""
        entry, hops, conds, approx, meta = g.ctx
        key = (g.node, hit, how, entry, repr(hops), repr(conds), repr(approx), repr(sorted(meta.items(), key=repr)))
        cache = self.__dict__.setdefault("_rx_cache", {})
        hitc = cache.get(key)
        if hitc is None:
            n0, st0 = len(self.ledger), dict(self.stats)
            sink = self._meta_sink
            sk0 = dict(sink) if sink is not None else None
            res = self._row_exists_calc(g, hit, how)
            led = self.ledger[n0:]
            dst = {k: v - st0.get(k, 0) for k, v in self.stats.items() if v != st0.get(k, 0)}
            dsk = ({k: v for k, v in sink.items() if k not in sk0 or sk0[k] is not v}
                   if sink is not None and self._meta_sink is sink else None)
            cache[key] = (res, led, dst, dsk)
            return res
        res, led, dst, dsk = hitc
        self.ledger.extend(copy.deepcopy(led))
        for k, v in dst.items():
            self.stats[k] = self.stats.get(k, 0) + v
        if dsk and self._meta_sink is not None:
            self._meta_sink.update(copy.deepcopy(dsk))
        return res

    def _row_exists_calc(self, g, hit, how):
        """조회 hit의 행이 있음(∃) 조건. how: one(한 행 결과의 null 검사)·list(목록 비어 있음·크기)·count(COUNT 결과).
        반환 형식이 맞지 않거나(목록의 null 검사 등) 모르면 None(원자로 남음)."""
        line, stmt, _ = hit
        if how in ("one", "list"):
            ret = self._dao_returns(g, hit)
            if ret != how:
                self.ledger.append({"kind": "row_check_unmodeled", "at": f"{g.node}@{line}", "stmt": stmt,
                                    "reason": f"DAO 반환 형식 {ret or '미상'}에 {how} 검사"})
                return None
        try:
            kind, variants = self.statement(stmt)
        except Unsupported as x:
            self.ledger.append({"kind": "row_check_unmodeled", "at": f"{g.node}@{line}", "stmt": stmt, "reason": str(x)})
            return None
        if kind != "select":
            return None
        entry, hops, conds, approx, meta = g.ctx
        tr = Trail(entry, list(hops) + [Hop(g.node, "dao_call", line, stmt)], list(conds), stmt, list(approx), dict(meta))
        alts = []
        for sql, tests in variants:
            tc = [self._test_cond(tr, t, p, w) for t, p, w in tests]
            body = _exists_body(sql, how == "count")
            info = self._subquery(body) if body else None
            c = self._exists(tr, stmt, body) if info is not None else None
            if c is None:
                # 풀지 못한 ∃(키만 건 행·기준 테이블·조인 등): 같은 테이블·같은 WHERE면 문장이 달라도 같은 원자
                m = self._SUBQ.fullmatch(body) if body else None
                if info is not None and m is not None:
                    where = " ".join((m["where"] or "").split())
                    c = Atom("unknown", f"EXISTS({info['table']}: {where or '*'})",
                             self._row_origin(info["table"], self._cols(where), "self" if info["bound"] else "lookup"),
                             side="code")
                else:
                    c = Atom("unknown", f"행 존재: {stmt}", None, site=f"{stmt}@{line}", side="code")
            alts.append(conj(*tc, c))
        self.ledger.append({"kind": "row_check", "at": f"{g.node}@{line}", "stmt": stmt, "how": how})
        return alts[0] if len(alts) == 1 else Or(tuple(alts))

    def _term_ref(self, name):
        tid = self.gloss.term_of(name)
        if tid is None:
            raise _NoVal(f"이름 {name}에 용어 없음")
        return tid

    # ---- 화면 요청 데이터
    def _ui(self) -> dict:
        return self.plat.get("exbuilder6") or {}

    def _request_value(self, trail: Trail, key: str) -> Val:
        sub = next((h.dst for h in trail.hops if h.dst.startswith("sub:")), None)
        if sub is None:
            return Val("unknown", reason=f"#{{{key}}}: 화면 요청이 아닌 진입점의 매개변수")
        n = self.g.node(sub)
        if n is None or not n.get("file"):
            return Val("unknown", reason=f"서브미션 {sub}의 화면 파일 없음")
        ui = self._ui()
        root = ET.fromstring(ca._blank_doctype(self.text(n["system"], n["file"])))
        sid = sub.split("#", 1)[1]
        cid = ui.get("control_id_attr", "id")
        sub_el = next((x for x in root.iter() if _local(x.tag) in _lower(ui.get("submission_tags") or ["submission"])
                       and x.get(cid) == sid), None)
        if sub_el is None:
            return Val("unknown", reason=f"서브미션 {sid} 요소 없음")
        data_ids = [x.get(ui.get("request_data_attr", "dataid")) for x in sub_el.iter()
                    if _local(x.tag) in _lower(ui.get("request_data_tags") or ["requestdata"])]
        data_ids = [d for d in data_ids if d]
        battr = ui.get("value_bind_attrs") or {}
        hits = []
        for el in root.iter():
            for b in el:
                if _local(b.tag) not in _lower(ui.get("value_bind_tags") or ()):
                    continue
                prop = b.get(battr.get("property", "property"))
                if prop is not None and prop != ui.get("value_property", "value"):
                    continue
                if b.get(battr.get("data", "datacontrolid")) in data_ids and b.get(battr.get("column", "columnname")) == key:
                    hits.append(el)
        if not hits:
            cols = self._data_columns(root, data_ids)
            if key in cols:
                return Val("unknown", reason=f"요청 열 {key}에 묶인 컨트롤 없음(값 출처 미상)")
            return Val("unknown", reason=f"요청 데이터에 열 {key} 없음")
        if len(hits) > 1:
            return Val("unknown", reason=f"요청 열 {key}에 컨트롤 여럿")
        ctl = hits[0]
        if _local(ctl.tag) not in _lower(ui.get("choice_tags") or ()):
            return Val("unknown", reason=f"요청 열 {key}은 입력 컨트롤({_local(ctl.tag)}) 값")
        items = [x for x in ctl.iter() if _local(x.tag) in _lower(ui.get("item_tags") or ["item"])]
        va, la = ui.get("item_value_attr", "value"), ui.get("item_label_attr", "label")
        vals = [x.get(va) for x in items if x.get(va) is not None]
        if not vals:
            return Val("unknown", reason=f"선택 컨트롤 {ctl.get(cid)}의 항목 값 미상")
        app = sub.split(":", 2)[2].split("#")[0]
        return Val("choice", items=tuple(vals), origin=f"ui:{n['system']}:{app}#{ctl.get(cid)}",
                   labels={x.get(va): x.get(la) for x in items})

    def _data_columns(self, root, data_ids):
        ui = self._ui()
        cid = ui.get("control_id_attr", "id")
        cols = set()
        for el in root.iter():
            if el.get(cid) in data_ids:
                for c in el.iter():
                    if _local(c.tag) in _lower(ui.get("data_column_tags") or ["column"]):
                        cols.add(c.get(ui.get("data_column_name_attr", "name")))
        return cols

    # ---------------------------------------------------------------- 문장 → 조건·효과
    def _bind_key(self, text):
        m = re.fullmatch(r"\s*[#$]\{\s*([\w.]+)[^}]*\}\s*", text)
        return m.group(1) if m else None

    def _resolver(self, trail, site, rowsel_keys, table=None, select=()):
        """table을 주면 용어가 아닌 열의 원자는 그 테이블의 신청자 행(행 선택 select) 출처로 만든다(§6)."""
        cs = self

        class R(sql3.Resolver):
            def operand(self, text):
                k = cs._bind_key(text)
                if k is not None:
                    v = cs.value(trail, k)
                    return ("const", v.value) if v.kind == "lit" else None
                tid = cs.gloss.term_of(text.split(".")[-1])
                return ("term", tid, cs.gloss.subject(tid)) if tid else None

            def exists(self, body, neg):
                return cs._exists(trail, site, body)

            def origin(self, text):
                cols = cs._cols(text)
                if table is None or not cols:
                    return None
                return cs._row_origin(table, cols, "self", select)
        return R(site=site)

    # ---------------------------------------------------------------- 하위 질의·가구원 주체(§9.6)
    _SUBQ = re.compile(r"\s*SELECT\s+(?P<sel>.+?)\s+FROM\s+(?P<tab>[\w.$#]+)(?:\s+(?:AS\s+)?(?P<al>(?!WHERE\b)[\w$#]+))?"
                       r"(?:\s+WHERE\s+(?P<where>.+))?\s*", re.I | re.S)

    def _subquery(self, body):
        """조인 없는 하위 질의 → 테이블·별칭·신청자 결속·관계 코드·ROWNUM·구성원 정의 조각·나머지 조각. 모양이 다르면 None."""
        m = self._SUBQ.fullmatch(body.strip())
        if not m:
            return None
        tab = m["tab"].split(".")[-1].upper()
        names = [x for x in (m["al"], m["tab"].split(".")[-1]) if x]
        mt = self.members.get(tab)
        info = {"table": tab, "bound": False, "rels": None, "rownum": [], "member": [], "rest": [],
                "sel": self._unqual(m["sel"].strip(), names), "keys": {}}
        member_def = {normalize_text(x).upper() for x in (mt or {}).get("membership") or ()}
        for part in _split_and(m["where"] or ""):
            q = self._unqual(part.strip(), names)
            mm = re.fullmatch(r"([\w$#]+)\s*=\s*(.+)", q, re.S)
            if mm:
                col, rhs = mm.group(1), mm.group(2).strip()
                if norm_name(col) in self.keys and (self._bind_key(rhs) is not None
                                                     or norm_name(rhs.split(".")[-1]) in self.keys):
                    info["bound"] = True                      # 신청자 결속(바깥 행 또는 매개변수)
                    continue
                info["keys"][col.upper()] = rhs
            if re.fullmatch(r"ROWNUM\s*(=|<=|<)\s*\d+", q, re.I):
                info["rownum"].append(q)
                continue
            if mt and mt.get("relation"):
                mr = re.fullmatch(rf"{re.escape(mt['relation'])}\s*(=|IN)\s*(.+)", q, re.I | re.S)
                if mr:
                    lits = [x.strip() for x in _split_commas(mr.group(2).strip().strip("()"))]
                    vals = [_sql_lit(x) for x in lits]
                    if all(ok for _, ok in vals):
                        info["rels"] = [str(v) for v, _ in vals]
                        continue
            if normalize_text(q).upper() in member_def:
                info["member"].append(q)
                continue
            info["rest"].append(q)
        return info

    @staticmethod
    def _unqual(text, names):
        for n in names:
            text = re.sub(rf"(?<![\w$#.]){re.escape(n)}\.", "", text)
        return text

    def _member_role(self, info):
        """가구원 행의 주체·행 역할: 관계 코드 없음 → (any, member), 본인 코드 → (self, self), 관계 c → (any:rel:c, rel:c)."""
        mt = self.members[info["table"]]
        codes = info["rels"]
        if codes is None:
            return "any", "member"
        if len(codes) == 1 and codes[0] in {str(x) for x in mt.get("self_codes") or ()}:
            return "self", "self"
        names = {(mt.get("relations") or {}).get(c, c) for c in codes}
        if len(names) != 1:
            return None
        rel = f"rel:{names.pop()}"
        return f"any:{rel}", rel

    def _member_def_ok(self, info):
        mt = self.members[info["table"]]
        want = {normalize_text(x).upper() for x in mt.get("membership") or ()}
        return {normalize_text(x).upper() for x in info["member"]} == want

    def _member_resolver(self, trail, site, subject, origin):
        cs = self

        class R(sql3.Resolver):
            def operand(self, text):
                k = cs._bind_key(text)
                if k is not None:
                    v = cs.value(trail, k)
                    return ("const", v.value) if v.kind == "lit" else None
                tid = cs.gloss.term_of(text.split(".")[-1])
                return ("term", tid, subject) if tid else None

            def origin(self, text):
                return origin(text)

            def exists(self, body, neg):
                return None
        return R(site=site)

    def _row_origin(self, table, cols, role, select=()):
        """출처 = 테이블 열 + 행 결속(행 역할·행 선택 술어, §6). 같은 열·같은 행이면 문장이 달라도 같은 원자다."""
        return Origin(f"table:{table}.{','.join(sorted(set(cols))) or '*'}", RowBinding(role, tuple(select)))

    @staticmethod
    def _cols(text):
        return [w.upper() for w in re.findall(r"[A-Za-z_][\w$#]*", re.sub(r"'[^']*'", "", text))
                if w.upper() not in sql3.KEYWORDS]

    def _exists(self, trail, site, body):
        """EXISTS(가구원 행 ∧ φ)의 T 조건(§9.6): 관계·구성원 정의는 주체로 흡수, 남은 업무 술어가 하나면 양화 술어,
        관계만 있으면 존재 술어, 그 밖은 묶음 opaque. 신청자 결속·결속 규칙을 정하지 못하면 None(위치 원자)."""
        info = self._subquery(body)
        if info is None or not info["bound"]:
            return None
        if info["table"] not in self.members:
            return self._exists_own(trail, site, info)
        role = self._member_role(info)
        if role is None:
            return None
        subj, rrole = role
        rest = " AND ".join(info["rest"])
        text = "EXISTS(" + (rest or "*") + ")"
        if not self._member_def_ok(info):
            return Atom("unknown", text, self._row_origin(info["table"], self._cols(rest), rrole, info["member"]),
                        side="code", reason="구성원 정의 다름")
        if not info["rest"]:
            return TRUE if subj in ("self", "any") else Exists(rrole)
        res = self._member_resolver(trail, site, subj,
                                    lambda t: self._row_origin(info["table"], self._cols(t), rrole))
        c = sql3.filter_cond(rest, res)
        if subj == "self" or (isinstance(c, Pred) and c.subject == subj):
            return c
        return Atom("unknown", text, self._row_origin(info["table"], self._cols(rest), rrole), side="code")

    def _exists_own(self, trail, site, info):
        """EXISTS(신청자 행 ∧ φ)(가구원 테이블 아님, §9.6): 키가 모두 정해지면 그 행의 술어(row), 키가 빠지면 신청자의 여러
        키 행을 도는 ∃ 읽기(exists). 읽기의 키·방식은 효과 기록(read_meta)으로 넘겨 상태 읽기가 쓴다(§9.7). 코드·참거짓이
        아닌 용어를 키가 빠진 행에서 읽으면 한 값이 아니므로 행 미결정 원자다."""
        table = info["table"]
        if not info["rest"]:
            return None
        keys = {}
        for tid in sorted(self._key_terms(table)):
            col = next((c for c in info["keys"] if self.gloss.term_of(c) == tid), None)
            if col is None:
                keys[tid] = None
                continue
            v = self._sql_value(trail, info["keys"][col])
            keys[tid], _ = self._key_vals(v, trail, info["keys"][col])
        info["rest"] = [q for q in info["rest"] if not any(re.fullmatch(rf"{re.escape(c)}\s*=.*", q, re.I | re.S)
                                                           for c in info["keys"]
                                                           if self.gloss.term_of(c) in keys)]
        rest = " AND ".join(info["rest"])
        mode = "row" if all(v is not None for v in keys.values()) else "exists"
        sel = [f"{c} = {info['keys'][c]}" for c in sorted(info["keys"]) if self.gloss.term_of(c) in keys]
        c = sql3.filter_cond(rest, self._resolver(trail, site, self.keys, table, sel)) if rest else TRUE
        preds = list(_walk_preds(c))
        if mode == "exists" and (list(_walk_atoms(c)) or any(self._domain(p.term) not in DECIDE_DOMAINS for p in preds)):
            return Atom("unknown", f"EXISTS({rest})", self._row_origin(info["table"], self._cols(rest), "self",
                                                                     [f"{k} 조건 없음" for k, v in keys.items() if v is None]),
                        side="code", reason="행 미결정")
        if self._meta_sink is not None:
            for p in preds:
                self._meta_sink[canon_json(cond_to_json(p))] = {"keys": {k: v for k, v in keys.items()}, "mode": mode,
                                                               "table": table}
        self.ledger.append({"kind": "exists_read", "at": site, "table": table, "mode": mode,
                            "missing_keys": sorted(k for k, v in keys.items() if v is None)})
        return c

    def _scalar(self, trail, site, body, op, rhs):
        """`(SELECT 열 FROM …) op 값`: 행 하나가 정해지면(본인 행·1인 관계·모든 키 같음) 그 행의 술어, 아니면 행 미결정 원자."""
        info = self._subquery(body)
        if info is None or not re.fullmatch(r"[\w$#]+", info["sel"]):
            return None
        col = info["sel"]
        text = f"({col}) {op} {rhs}"
        sel = info["rownum"] + info["rest"]
        if info["table"] in self.members and info["bound"]:
            role = self._member_role(info)
            if role is None:
                return None
            subj, rrole = role
            if not self._member_def_ok(info):
                return Atom("unknown", text, self._row_origin(info["table"], [col], rrole, info["member"]), side="code",
                            reason="구성원 정의 다름")
            mt = self.members[info["table"]]
            single = subj == "self" or rrole.split(":", 1)[1] in {str(x) for x in mt.get("single") or ()}
            if single and not info["rest"]:
                res = self._member_resolver(trail, site, subj,
                                            lambda t: self._row_origin(info["table"], self._cols(t), rrole))
                return sql3.filter_cond(f"{col} {op} {rhs}", res)
            return Atom("unknown", text, self._row_origin(info["table"], [col], rrole, sel), side="code", reason="행 미결정")
        return self._lookup_atom(info, site, text, [col], sel)

    def _lookup_atom(self, info, site, text, cols, sel):
        """한 값 읽기(기준 테이블 등): 테이블 키가 모두 같음 조건으로 정해지지 않으면 행 미결정 원자."""
        spec = self.tables.get(info["table"]) or {}
        keys = [k for k in spec.get("keys") or () if norm_name(k) not in self.keys or not info["bound"]]
        pinned = bool(spec.get("keys")) and not info["rownum"] and all(k in info["keys"] for k in keys)
        select = sel + [f"{k} = {v}" for k, v in sorted(info["keys"].items())]
        return Atom("unknown", text, self._row_origin(info["table"], cols, "self" if info["bound"] else "lookup", select),
                    side="code", reason=None if pinned else "행 미결정")

    def _test_cond(self, trail, test, polarity, where) -> Cond:
        def name(key):
            v = self.value(trail, key)
            if v.kind == "lit":
                return ("const", v.value)
            tid = self.gloss.term_of(key)
            return ("term", tid, self.gloss.subject(tid)) if tid else None

        def opaque(text):
            return Atom("unknown", text, None, site=f"{where}:{text}", side="code")
        try:
            c = _Ognl(test or "", name, opaque).parse()
        except _NoVal:
            c = Atom("unknown", test or "", None, site=where, side="code")
        return c if polarity else Not(c)

    def effects(self, trail: Trail):
        """경로 하나 → 쓰기 목록(변형마다 하나). 쓰기: 조건 조각·행 선택(키·현재 행)·열 값·생략 열."""
        kind, variants = self.statement(trail.stmt)
        if kind not in ("update", "insert"):
            self.stats["reads_unmodeled"] += 1
            return []
        out = []
        site = f"{trail.stmt}"
        for sql, tests in variants:
            self.stats["variants"] += 1
            tc = [self._test_cond(trail, t, p, w) for t, p, w in tests]
            table, sets, where = _parse_write(kind, sql)
            if table is None:
                raise Unsupported(f"{kind.upper()} 모양({trail.stmt})")
            spec = self.tables.get(table) or {}
            self._meta_sink = {}
            try:
                parts, keys, korig, cur, cfilter = self._where(trail, where, site, table)
                meta, self._meta_sink = self._meta_sink, None
            finally:
                self._meta_sink = None
            vals = []
            for col, val in sets:
                c = col.split(".")[-1].upper()
                tid = self.gloss.term_of(c)
                if tid is None:
                    continue
                if tid in self.cur_terms:
                    cur = self._cur_value(trail, val, kind)
                    continue
                if kind == "insert" and tid in self._key_terms(table):
                    v = self._sql_value(trail, val, spec.get("columns", {}).get(c))
                    keys[tid], o = self._key_vals(v, trail, val)
                    if o:
                        korig[tid] = o
                    continue
                v = self._sql_value(trail, val, spec.get("columns", {}).get(c))
                bk = self._bind_key(val)
                # 같은 용어의 입력 값을 그대로 옮겨 적는 것(나이 → AGE)은 결정·계산 효과가 아니다(상태 열이면 경로로만 본다)
                copy = v.kind == "unknown" and bk is not None and self.gloss.term_of(bk.split(".")[-1]) == tid
                vals.append((c, tid, v, "copy" if copy else "set"))
            if kind == "insert":
                named = {c.split(".")[-1].upper() for c, _ in sets}
                for c, cs in sorted((spec.get("columns") or {}).items()):
                    tid = self.gloss.term_of(c)
                    if c in named or tid is None or tid in self.cur_terms or tid in self._key_terms(table):
                        continue
                    d = cs.get("default")
                    if d is None:
                        vals.append((c, tid, _lit(None), "omitted"))
                    else:
                        v, ok = _sql_lit(d)
                        vals.append((c, tid, _lit(v) if ok else Val("unknown", reason=f"DEFAULT 식 {d}"), "default"))
                if cur is None:
                    cur = "unknown" if self._cur_col(table) else "none"
            elif cur is None:
                cur = "all_by_key" if self._cur_col(table) else "none"
            out.append({"conds": list(trail.conds) + tc, "parts": parts, "keys": keys, "key_origins": korig,
                        "current": cur, "current_filter": cfilter, "vals": vals, "kind": kind, "table": table,
                        "read_meta": dict(trail.meta, **meta)})
        return out

    # ---------------------------------------------------------------- 행 선택(키·현재 행, §9.7)
    def _key_terms(self, table):
        """쓰는 행을 고르는 키 열의 용어: 테이블 명세의 키(신청자 결속 열 제외)와 프로필의 사업 키 용어."""
        spec = self.tables.get(table) or {}
        out = {self.gloss.term_of(k) for k in spec.get("keys") or () if norm_name(k) not in self.keys}
        cols = set(spec.get("columns") or ())
        for t in self.biz_terms:
            if not cols or any(self.gloss.term_of(c) == t for c in cols):
                out.add(t)
        out.discard(None)
        return out - self.cur_terms

    def _cur_col(self, table):
        spec = self.tables.get(table) or {}
        return next((c for c in spec.get("columns") or () if self.gloss.term_of(c) in self.cur_terms), None)

    def _key_vals(self, v: Val, trail=None, text=""):
        if v.kind == "lit":
            return [v.value], None
        if v.kind == "choice":
            return list(v.items), None
        k = self._bind_key(text.strip()) if text else None
        src = v.origin or (f"param:{trail.entry}#{k}" if trail is not None and k else f"param:{v.reason}")
        return None, {"source": src, "row": {"role": "self", "select": []}, "text": text.strip()}

    def _cur_rel(self, text):
        """`(SELECT MAX(차수) …)`·`MAX(차수) + 1` 꼴 → ("max", 더하는 수) 또는 None."""
        t = re.sub(r"\s+", " ", text.strip())
        while t.startswith("(") and t.endswith(")"):
            t = t[1:-1].strip()
        m = re.fullmatch(r"(?:SELECT\s+)?(?:NVL\s*\(\s*)?MAX\s*\(\s*([\w.]+)\s*\)(?:\s*,\s*0\s*\))?\s*(?:\+\s*(\d+))?"
                         r"(?:\s+FROM\s+.*)?", t, re.I | re.S)
        if not m or self.gloss.term_of(m.group(1).split(".")[-1]) not in self.cur_terms:
            return None
        sub = re.search(r"\bWHERE\b(.*)$", t, re.I | re.S)
        if re.search(r"\bFROM\b", t, re.I) and not (
                sub and any(norm_name(x.split(".")[-1]) in self.keys for x in re.findall(r"[\w$#.]+", sub.group(1)))):
            return None                       # 신청자 키로 묶지 않은 MAX는 그 사람의 최종 차수가 아니다
        return int(m.group(2) or 0)

    def _cur_value(self, trail, text, kind):
        """INSERT·UPDATE가 현재 행 열에 넣는 값 → current 방식."""
        r = self._cur_rel(text)
        if r is not None and r > 0:
            return "new_latest"
        return "unknown"

    def _where(self, trail, where, site, table=None):
        """WHERE → (조각 [(열 용어 또는 None, 조건)], 키 {용어: 값 목록|None}, 키 출처, 현재 행 방식, 현재 행 조건)."""
        parts, keys, korig, cur, cfilter = [], {}, {}, None, None
        kterms = self._key_terms(table) if table else set()
        sel = []
        for part in _split_and(where):
            m = re.fullmatch(r"([\w.]+)\s*=\s*(.+)", part.strip(), re.S)
            if m and self.gloss.term_of(m.group(1).split(".")[-1]) in kterms:
                sel.append(f"{m.group(1).split('.')[-1].upper()} = {m.group(2).strip()}")
        res = self._resolver(trail, site, self.keys, table, sel)
        for part in _split_and(where):
            sq = re.fullmatch(r"\(\s*(SELECT\b.+)\)\s*(=|<>|!=|<=|>=|<|>)\s*(.+)", part.strip(), re.S | re.I)
            if sq:
                c = self._scalar(trail, site, sq.group(1), sq.group(2), sq.group(3).strip())
                if c is not None:
                    ts = {x.term for x in _walk_preds(c)}
                    parts.append((next(iter(ts)) if len(ts) == 1 else None, c))
                    continue
            m = re.fullmatch(r"([\w.]+)\s*(=|<>|!=|<=|>=|<|>)\s*(.+)", part.strip(), re.S)
            col = m.group(1).split(".")[-1] if m else None
            tid = self.gloss.term_of(col) if col else None
            if m and m.group(2) == "=" and norm_name(col) in self.keys and self._bind_key(m.group(3).strip()) is not None:
                continue                                            # 신청자 결속(같은 행)
            if tid in self.cur_terms:
                rel = self._cur_rel(m.group(3))
                op = {"!=": "!=", "<>": "!="}.get(m.group(2), m.group(2))
                if rel is None:
                    cur = "unknown"
                else:
                    cfilter = conj(cfilter or TRUE, Pred(tid, "self", op, -rel))
                    cur = "filter"
                continue
            if tid in kterms and m.group(2) == "=":
                v = self._sql_value(trail, m.group(3))
                keys[tid], o = self._key_vals(v, trail, m.group(3))
                if o:
                    korig[tid] = o
                continue
            c = sql3.filter_cond(part, res)
            ts = {x.term for x in _walk_preds(c)}
            parts.append((next(iter(ts)) if len(ts) == 1 else None, c))
        return parts, keys, korig, cur, cfilter

    def _sql_value(self, trail, text, colspec=None) -> Val:
        t = text.strip()
        k = self._bind_key(t)
        if k is not None:
            return self.value(trail, k)
        if t.upper() == "NULL":
            cs = colspec or {}
            if cs.get("default_on_null") and cs.get("default") is not None:     # DEFAULT ON NULL(§9.7)
                v, ok = _sql_lit(cs["default"])
                return _lit(v) if ok else Val("unknown", reason=f"DEFAULT 식 {cs['default']}")
            return _lit(None)
        if t.upper() == "DEFAULT":
            d = (colspec or {}).get("default")
            if d is None:
                return _lit(None)
            v, ok = _sql_lit(d)
            return _lit(v) if ok else Val("unknown", reason=f"DEFAULT 식 {d}")
        v, ok = _sql_lit(t)
        if ok:
            return _lit(v)
        return Val("unknown", reason=f"SQL 식 값 {t}")

    # ---------------------------------------------------------------- 규칙
    def _domain(self, tid):
        return (self.gloss.entries.get(tid) or {}).get("domain")

    def _split_premises(self, cond):
        """맨 바깥 연언에서 전제 범주 용어만 쓰는 항을 뺀다 → (남은 조건, 전제 목록)."""
        items = list(cond.items) if isinstance(cond, And) else [cond]
        keep, prem = [], {}
        for x in items:
            terms = {p.term for p in _walk_preds(x)}
            atoms = list(_walk_atoms(x))
            if terms and not atoms and all(self._category(t) in self.premise_cats for t in terms) and len(terms) == 1:
                t = next(iter(terms))
                prem.setdefault(t, []).append(x)
            else:
                keep.append(x)
        out = []
        for t, cs in sorted(prem.items()):
            e = self.gloss.entries[t]
            codes = e.get("codes")
            if not codes:
                keep.extend(cs)
                continue
            allowed = [c for c in codes if all(_eval_code(x, t, c) for x in cs)]
            base = {"term": t, "category": self._category(t), "confirmed_by": "profile"}
            if len(allowed) == 1:
                out.append(base | {"op": "=", "value": allowed[0]})
            else:
                out.append(base | {"op": "in", "value": allowed})
        return conj(*keep), out

    def _category(self, tid):
        return (self.gloss.entries.get(tid) or {}).get("category")

    def build(self) -> tuple[list, list, list]:
        raw = []
        for entry in self.entries():
            self.stats["entries"] += 1
            self._rx_cache = {}                              # 열쇠에 진입점이 들어 있어 다른 진입점엔 안 맞음
            ctx = self.context(entry)
            if ctx is None or "program" not in ctx:
                self.stats["context_unknown"] += 1
                self.ledger.append({"kind": "context_unknown", "entry": entry})
            ctx = ctx or {}
            for tr in self.trails(entry):
                self.stats["trails"] += 1
                try:
                    effs = self.effects(tr)
                except Unsupported as x:
                    self.stats["unresolved_writes"] += 1
                    self.ledger.append({"kind": "unresolved_statement", "entry": entry, "stmt": tr.stmt,
                                        "reason": str(x)})
                    self._unresolved_paths(entry, ctx, tr)
                    continue
                for w in effs:
                    for col, tid, v, how in w["vals"]:
                        raw.append(dict(w, entry=entry, ctx=ctx, col=col, term=tid, val=v, how=how, stmt=tr.stmt,
                                        approx=tr.approx))
        raw = self._contexts(raw)
        self.raw = raw
        state = self._state_terms(raw)
        rules, seen, rule_of = [], {}, []
        for r in raw:
            if r["how"] != "set" and r["term"] not in state:
                continue                                     # 생략·DEFAULT 열은 상태 열일 때만 효과
            ids = []
            for rule in self._rules(r):
                k = canon_json({x: y for x, y in rule.items() if x != "id"})
                if k not in seen:
                    rule["id"] = f"code.{len(rules) + 1}"
                    seen[k] = rule["id"]
                    rules.append(rule)
                ids.append(seen[k])
            rule_of.append((r, ids))
        paths = self._paths(raw, state) + self.extra_paths
        reads = self._reads(rule_of, rules, state, paths)
        return rules, paths, reads

    # ---------------------------------------------------------------- 맥락(§9.7)
    def _contexts(self, raw) -> list:
        """사업 맥락이 없는 쓰기: 사업 키 값이 프로필의 사업 코드 표에 있으면 그 사업, 아니면 같은 쓰기 대상(용어)을 쓰는
        다른 사업마다 맥락 원자를 붙여 그 사업의 판정에 넣는다. 같은 대상이 없으면 맥락 미상으로 둔다."""
        biz_prog = self.profile.get("business_programs") or {}
        for r in raw:
            if "program" in r["ctx"]:
                continue
            for t in self.biz_terms:
                v = r["keys"].get(t)
                if v and len(v) == 1 and str(v[0]) in biz_prog:
                    r["ctx"] = dict(r["ctx"], program=biz_prog[str(v[0])])
        progs: dict = {}
        for r in raw:
            if r["ctx"].get("program"):
                progs.setdefault(r["term"], set()).add(r["ctx"]["program"])
        out = []
        for r in raw:
            ps = progs.get(r["term"]) if "program" not in r["ctx"] else None
            if not ps:
                out.append(r)
                continue
            atom = self._ctx_atom(r)
            self.ledger.append({"kind": "context_atom", "entry": r["entry"], "stmt": r["stmt"], "text": atom.text,
                                "programs": sorted(ps)})
            for prog in sorted(ps):
                out.append(dict(r, ctx=dict(r["ctx"], program=prog), conds=list(r["conds"]) + [atom]))
        return out

    def _ctx_atom(self, r) -> Atom:
        for t in sorted(self.biz_terms):
            o = r["key_origins"].get(t)
            if o:
                return Atom("context", f"사업 = {o.get('text') or '?'}", Origin(o["source"], RowBinding("self")),
                            side="code")
        return Atom("context", f"맥락 미상: {r['entry']}", Origin(f"entry:{r['entry']}", RowBinding("self")),
                    side="code")

    # ---------------------------------------------------------------- 상태 열·쓰기 경로·읽기(§9.7)
    def _state_terms(self, raw) -> set:
        """상태 열: 어떤 경로가 쓰고, 다른 효과의 조건(또는 자기 쓰기의 원래 상태 조건)이 읽는 용어."""
        written = {r["term"] for r in raw if self._domain(r["term"]) in DECIDE_DOMAINS}   # 상태 열은 코드·참거짓 열
        out = set()
        for r in raw:
            for tid, c in r["parts"]:
                for p in _walk_preds(c):
                    if p.term in written:
                        out.add(p.term)
            for c in r["conds"]:
                for p in _walk_preds(c):
                    if p.term in written and p.term != r["term"]:
                        out.add(p.term)
        return out

    def _unresolved_paths(self, entry, ctx, tr):
        """해석하지 못한 쓰기 문장: 문장에 나오는 상태 후보 열마다 미해석 쓰기 경로(값 미상)로 남긴다."""
        try:
            kind, variants = self.statement(tr.stmt)
            text = " ".join(v[0] for v in variants)
        except Unsupported:
            n = self.g.node(tr.stmt) or {}
            kind, text = (n.get("data") or {}).get("kind"), ""
        if kind not in ("update", "insert", "merge", "delete"):
            return
        for w in re.findall(r"[A-Za-z_][\w$#]*", text):
            tid = self.gloss.term_of(w)
            if tid:
                self.pending_unresolved.append((tid, w.upper(), entry, ctx, tr.stmt))

    def _src_state(self, tid, cond):
        """자기 열에 대한 WHERE 술어 → 원래 상태 값 목록(None = 못 구함)."""
        codes = (self.gloss.entries.get(tid) or {}).get("codes")
        vals = None
        for p in _walk_preds(cond):
            if p.op == "=":
                v = [p.value]
            elif p.op == "in":
                v = list(p.value)
            elif p.op == "is_null":
                v = [None]
            elif p.op in ("!=", "not_in") and codes:
                bad = [p.value] if p.op == "!=" else list(p.value)
                v = [c for c in codes if c not in bad]
            else:
                return None
            vals = v if vals is None else [x for x in vals if x in v]
        return vals

    def _paths(self, raw, state) -> list:
        out = []
        for r in raw:
            tid = r["term"]
            if tid not in state:
                continue
            v = r["val"]
            pid = f"W{len(out) + 1}"
            own = [c for t, c in r["parts"] if t == tid]
            rest = [c for t, c in r["parts"] if t != tid]
            cond, _ = self._split_premises(conj(*r["conds"], *rest))
            d = {"id": pid, "column": r["col"], "cond": cond_to_json(cond), "context": dict(r["ctx"]),
                 "resolved": not r["approx"]}
            if v.kind == "lit":
                d["values"], d["via"] = [v.value], ("default" if r["how"] == "default" else "const")
            elif v.kind == "choice":
                d["values"], d["via"] = list(v.items), "choice"
                d["value_origin"] = {"source": v.origin, "row": {"role": "self", "select": []}}
            else:
                d["values"], d["via"] = None, "expr"
            if own:
                ss = self._src_state(tid, conj(*own))
                if ss is None:
                    d["resolved"] = False
                    self.ledger.append({"kind": "unresolved_source_state", "path": pid, "stmt": r["stmt"]})
                else:
                    d["source_state"] = ss
            if r["keys"]:
                d["keys"] = r["keys"]
            if r["key_origins"]:
                d["key_origins"] = {k: {x: y for x, y in o.items() if x != "text"} for k, o in r["key_origins"].items()}
            d["current"] = r["current"]
            if r["current_filter"] is not None:
                d["current_filter"] = cond_to_json(r["current_filter"])
            if r["kind"] == "insert":
                d["inserts"] = True
            d["effect"] = {"term": tid, "values": d["values"]}
            d["sites"] = [r["stmt"]]
            r["path"] = pid
            out.append(d)
        for tid, col, entry, ctx, stmt in self.pending_unresolved:
            if tid in state:
                out.append({"id": f"W{len(out) + 1}", "column": col, "values": None, "via": "expr", "cond": True,
                            "context": dict(ctx), "resolved": False, "current": "none", "sites": [stmt],
                            "effect": {"term": tid, "values": None}})
        return out

    def _reads(self, rule_of, rules, state, paths) -> list:
        """상태 술어를 조건에 둔 규칙 → 읽기(같은 술어·키·현재 행·자기 경로끼리 묶음)."""
        by_id = {r["id"]: r for r in rules}
        groups = {}
        for r, ids in rule_of:
            for rid in ids:
                rule = by_id[rid]
                for p in _walk_preds(cond_from_json(rule["when"])):
                    if p.term not in state:
                        continue
                    meta = (r.get("read_meta") or {}).get(canon_json(cond_to_json(p)))
                    if meta is not None:                     # 다른 테이블의 EXISTS 읽기(§9.6)
                        of_path, keys, cur, mode, table = None, meta["keys"] or None, None, meta["mode"], meta["table"]
                    else:
                        of_path = r.get("path") if p.term == r["term"] else None
                        keys = r["keys"] or None
                        cur = cond_to_json(r["current_filter"]) if r["current_filter"] is not None else None
                        mode, table = "row", r["table"]
                    k = canon_json([cond_to_json(p), keys, cur, of_path, mode])
                    g = groups.setdefault(k, {"pred": p, "keys": keys, "current": cur, "of_path": of_path, "mode": mode,
                                              "column": self._col_of(p.term, table), "rules": set()})
                    g["rules"].add(rid)                      # 집합: 큰 묶음에서 목록 검사가 제곱 시간이 됨
        out = []
        for i, (_, g) in enumerate(sorted(groups.items()), 1):
            p = g["pred"]
            d = {"id": f"R{i}", "column": g["column"], "op": p.op, "term": p.term, "pred": cond_to_json(p),
                 "rules": sorted(g["rules"])}
            if p.value is not None:
                d["value"] = list(p.value) if isinstance(p.value, tuple) else p.value
            if g["keys"]:
                d["keys"] = g["keys"]
            if g["current"] is not None:
                d["current"] = g["current"]
            if g["of_path"]:
                d["of_path"] = g["of_path"]
            if g["mode"] != "row":
                d["mode"], d["members"] = g["mode"], False
            out.append(d)
        return out

    def _col_of(self, tid, table):
        spec = self.tables.get(table) or {}
        for c in spec.get("columns") or ():
            if self.gloss.term_of(c) == tid:
                return c
        phys = (self.gloss.entries.get(tid) or {}).get("physical") or [tid]
        return phys[0].upper()

    def _rules(self, r) -> list:
        v, tid = r["val"], r["term"]
        dom = self._domain(tid)
        base_cond = conj(*r["conds"], *(c for _, c in r["parts"]))
        if v.kind == "lit" and v.value is None:
            return []                                        # NULL 쓰기는 결정 값이 아니다(상태 경로로만)
        if dom in DECIDE_DOMAINS and v.kind == "expr":
            v = Val("unknown", reason="코드 열에 식 값")
        outs = []
        if v.kind in ("unknown", "read"):
            # 값을 풀지 못한 쓰기도 버리지 않는다(§9.6): 코드 값마다 "그 값을 씀" 원자를 단 결정, 그 밖은 opaque 값 효과
            self.stats["unresolved_writes"] += 1
            self.ledger.append({"kind": "unresolved_value", "entry": r["entry"], "stmt": r["stmt"],
                                "column": r["col"], "reason": v.reason or "DB 읽기 값"})
            site = f"{r['stmt']}#{r['col']}"
            codes = (self.gloss.entries.get(tid) or {}).get("codes") or ()
            if dom in DECIDE_DOMAINS and codes:
                for code in codes:
                    atom = Atom("unknown", f"{r['col']} 값 = {code}", None, site=site, side="code")
                    outs.append((conj(base_cond, atom), _lit(code)))
            elif dom not in DECIDE_DOMAINS:
                atom = v.value if v.kind == "read" else Atom("unknown", f"{r['col']} 값", None, site=site, side="code")
                eff = {"type": "assign", "term": tid, "value": cond_to_json(atom)}
                when, prem = self._split_premises(base_cond)
                rule = {"side": "code", "kind": "CALCULATION", "role": "SET", "when": cond_to_json(when), "then": [eff],
                        "context": dict(r["ctx"]), "entry": r["entry"]}
                if prem:
                    rule["premises"] = prem
                self.stats["effects"] += 1
                return [rule]
            else:
                return []
        elif v.kind == "choice":
            for item in v.items:
                lab = v.labels.get(item) or item
                atom = Atom("choice", f"{lab} 선택", Origin(v.origin, RowBinding("self")), side="code")
                outs.append((conj(base_cond, atom), _lit(item)))
        else:
            outs.append((base_cond, v))
        rules = []
        for cond, val in outs:
            when, prem = self._split_premises(cond)
            if dom in DECIDE_DOMAINS:
                if val.kind != "lit":
                    self.ledger.append({"kind": "unresolved_value", "entry": r["entry"], "stmt": r["stmt"],
                                        "column": r["col"], "reason": "코드 열에 식 값"})
                    continue
                kind, role, eff = "ELIGIBILITY", "GRANT", {"type": "decide", "term": tid, "value": val.value}
            elif val.kind == "lit":
                kind, role, eff = "CALCULATION", "SET", {"type": "assign", "term": tid, "value": val.value}
            else:
                kind, role, eff = "CALCULATION", "SET", {"type": "compute", "term": tid, "expr": val.value}
            rule = {"side": "code", "kind": kind, "role": role, "when": cond_to_json(when), "then": [eff],
                    "context": dict(r["ctx"]), "entry": r["entry"]}
            if prem:
                rule["premises"] = prem
            self.stats["effects"] += 1
            rules.append(rule)
        return rules


# ================================================================ 도움

_SIZE_OPS = {">": ">", ">=": ">=", "<": "<", "<=": "<=", "==": "=", "!=": "!="}


def _nonzero(op, v):
    """`건수 op v`가 '건수 > 0'과 같으면 True, '건수 = 0'과 같으면 False, 그 밖은 None(건수는 0 이상 정수)."""
    if v == 0:
        return {">": True, "!=": True, "=": False, "<=": False}.get(op)
    if v == 1:
        return {">=": True, "<": False}.get(op)
    return None


def _exists_body(sql, count=False):
    """SELECT 문장 → ∃ 하위 질의 본문(정렬은 버림). 묶음·합집합 등 행 존재가 WHERE만으로 정해지지 않으면 None.
    count면 선택 목록이 COUNT 하나여야 한다."""
    s = " ".join(sql.split())
    if re.search(r"\b(GROUP\s+BY|HAVING|UNION|INTERSECT|MINUS|CONNECT\s+BY|FETCH|OFFSET)\b", s, re.I):
        return None
    s = re.sub(r"\s+ORDER\s+BY\s+.*$", "", s, flags=re.I)
    m = re.match(r"\s*SELECT\s+(.+?)\s+FROM\s", s, re.I | re.S)
    if m is None:
        return None
    if count and not re.fullmatch(r"COUNT\s*\(\s*(\*|1|[\w.$#]+)\s*\)", m.group(1).strip(), re.I):
        return None
    return s


class _CodeGuards(Guards):
    """호출 지점의 지배 조건(§9.6 메서드 안)에 DAO 조회 결과의 행 존재 검사(∃)를 더한다. ctx는 그 지점까지의 경로."""

    def __init__(self, cs, node, ctx):
        src, fn = cs.fn_of(node)
        super().__init__(src, fn, cs.gloss, cs.profile)
        self.cs, self.node, self.ctx = cs, node, ctx

    def cond(self, n, depth=0):
        if depth <= 30 and n is not None:
            c = self.cs._row_check(self, n)
            if c is not None:
                return c
        return super().cond(n, depth)


def _lower(xs):
    return {x.lower() for x in xs}


def _fill(tpl, vals):
    if isinstance(tpl, str) and re.fullmatch(r"\$\d+", tpl):
        i = int(tpl[1:])
        if i >= len(vals):
            raise _NoVal("수 함수 인자 수")
        return vals[i]
    if isinstance(tpl, dict):
        return {k: _fill(v, vals) for k, v in tpl.items()}
    if isinstance(tpl, list):
        return [_fill(v, vals) for v in tpl]
    return tpl


def _walk_preds(c):
    if isinstance(c, Pred):
        yield c
    for x in getattr(c, "items", ()) or ():
        yield from _walk_preds(x)
    if hasattr(c, "item"):
        yield from _walk_preds(c.item)


def _walk_atoms(c):
    if isinstance(c, Atom):
        yield c
    for x in getattr(c, "items", ()) or ():
        yield from _walk_atoms(x)
    if hasattr(c, "item"):
        yield from _walk_atoms(c.item)


def _eval_code(c, term, code) -> bool:
    if c == TRUE:
        return True
    if c == FALSE:
        return False
    if isinstance(c, Pred):
        if c.term != term:
            raise CodeError("전제 평가")
        if c.op == "=":
            return code == c.value
        if c.op == "!=":
            return code != c.value
        if c.op == "in":
            return code in c.value
        if c.op == "not_in":
            return code not in c.value
        if c.op == "not_null":
            return True
        if c.op == "is_null":
            return False
        raise CodeError(f"전제 연산 {c.op}")
    if isinstance(c, Not):
        return not _eval_code(c.item, term, code)
    if isinstance(c, And):
        return all(_eval_code(x, term, code) for x in c.items)
    if isinstance(c, Or):
        return any(_eval_code(x, term, code) for x in c.items)
    raise CodeError("전제 식")


_UPDATE = re.compile(r"^\s*UPDATE\s+([\w$#.]+)(?:\s+\w+)?\s+SET\s+(.*?)(?:\s+WHERE\s+(.*))?\s*$", re.I | re.S)
_INSERT = re.compile(r"^\s*INSERT\s+INTO\s+([\w$#.]+)\s*\((.*?)\)\s*VALUES\s*\((.*)\)\s*$", re.I | re.S)


def _parse_write(kind, sql):
    if kind == "update":
        m = _UPDATE.match(sql)
        if not m:
            return None, [], ""
        sets = []
        for x in _split_commas(m.group(2)):
            if "=" not in x:
                return None, [], ""
            a, b = x.split("=", 1)
            sets.append((a.strip(), b.strip()))
        return m.group(1).upper(), sets, m.group(3) or ""
    m = _INSERT.match(sql)
    if not m:
        return None, [], ""
    cols = [c.strip() for c in m.group(2).split(",")]
    vals = _split_commas(m.group(3))
    if len(cols) != len(vals):
        return None, [], ""
    return m.group(1).upper(), list(zip(cols, [v.strip() for v in vals])), ""


def _sql_lit(v: str):
    v = v.strip()
    if v.startswith("'") and v.endswith("'"):
        return v[1:-1].replace("''", "'"), True
    if re.fullmatch(r"-?\d+(?:\.\d+)?", v):
        return (float(v) if "." in v else int(v)), True
    return None, False


def _split_and(where: str) -> list:
    if not where.strip():
        return []
    joins: list = []
    parts = ca._split_top(where, ("AND", "OR"), joins)
    if any(j.upper() == "OR" for j in joins):
        return [where]
    return [p.strip() for p in parts]


# ================================================================ 사례 실행(code-1)

def _platform(case_profile: dict) -> dict:
    from .. import platform as P
    prof = P.load()
    for k, v in (case_profile or {}).items():
        if k in prof and isinstance(v, dict):
            prof[k] = dict(prof[k]) | v
    return prof


def build(data: dict) -> tuple[dict, dict]:
    """code-1 입력 → (IR 묶음, 측정·장부). 지침 쪽은 IR 규칙 그대로(지침 층은 M6)."""
    from .. import facts as F, linker as L
    if data.get("format") != FORMAT:
        raise CodeError(f"형식이 {FORMAT}이 아님")
    gloss = Glossary(data["glossary"])
    profile = data.get("profile") or {}
    plat = _platform(profile)
    roots = data["code"]["roots"] if "roots" in data["code"] else {"": data["code"]["files"]}
    with tempfile.TemporaryDirectory() as td:
        td = Path(td)
        args, files = [], {}
        for label, fs in sorted(roots.items()):
            base = td / "src" / (label or "main")
            for rel, text in fs.items():
                p = base / rel
                p.parent.mkdir(parents=True, exist_ok=True)
                p.write_bytes(text.encode("utf-8"))
                files[(label or "main", rel)] = text
            args.append(f"{label}={base}" if label else str(base))
        F.build(args if len(args) > 1 else args[0], td / "facts.sqlite", profile=plat, workers=1)
        L.link(td / "facts.sqlite", td / "graph.sqlite", plat)
        g = L.Graph(td / "graph.sqlite")
        try:
            cs = CodeSide(g, lambda s, r: files.get((s, r)), gloss, profile, plat, data.get("db"), data.get("limits"))
            crules, paths, reads = cs.build()
        finally:
            g.close()
    grules = [dict(r, side="guide", id=r.get("id") or f"guide.{i}") for i, r in enumerate(data.get("guide") or (), 1)]
    pairs = []
    for a in data.get("alignment") or ():
        # 짝 경로: 그 값을 상수·DEFAULT로 쓰는 경로. 선택·식 값이나 키 출처 미상(원자가 붙는 경로)은 짝에 넣지 않는다(§10.1).
        # 지침 효과가 사업을 정하면 다른 사업의 쓰기 경로는 그 지침 효과의 구현이 아니다.
        progs = {(r.get("context") or {}).get("program") for r in grules
                 if any(e.get("term") == a["guide"]["term"] for e in r.get("then") or ())}
        progs.discard(None)
        ps = [p["id"] for p in paths if p["effect"]["term"] == a["code"]["term"]
              and a["code"].get("value") in (p["effect"]["values"] or ()) and p.get("via") in ("const", "default")
              and not p.get("key_origins") and (not progs or (p.get("context") or {}).get("program") in progs)]
        pairs.append({"guide": a["guide"], "code": dict(a["code"], paths=ps)})
    for p in paths:
        p.pop("effect", None)
    bundle = {"format": "ir-case-1", "terms": gloss.ir_terms(), "rules": grules + crules, "paths": paths,
              "reads": reads, "pairs": pairs}
    for k in ("align", "config", "checks"):
        if data.get(k) is not None:
            bundle[k] = copy.deepcopy(data[k])
    # 1인 관계(배우자 등)는 프로필의 가구원 테이블 값이다(§6 실현 확인의 가구원 수 한정)
    singles = sorted({f"rel:{x}" for m in (profile.get("row_binding") or {}).get("member_tables") or ()
                      for x in m.get("single") or ()})
    if singles:
        cfg = bundle.setdefault("config", {})
        cfg["single_rels"] = sorted(set(cfg.get("single_rels") or ()) | set(singles))
    return bundle, {"code": cs.stats, "ledger": cs.ledger}


def run(data):
    from . import pipeline
    if isinstance(data, list):
        return [run(x) for x in data]
    bundle, _ = build(data)
    return pipeline.run(bundle)


__all__ = ["FORMAT", "CodeSide", "CodeError", "Val", "Trail", "build", "run"]
