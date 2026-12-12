"""IR 수준 대조(설계도 §10.1·§10.2 3-1~3-3): 정렬된 IR 묶음 하나를 받아 결정 함수마다 판정을 낸다.

입력은 1·2단계와 정렬(M5)이 끝난 뒤의 모양이다. 지침·코드 규칙, 상태 쓰기·이탈 경로와 읽는 곳, 효과 짝, 맥락별 정렬
상태가 이미 IR로 있다고 보고, 그 뒤의 처리(결정 함수 모으기, 짝, 치환 수준 맞춤, 판정, 통합 대기)를 한다.

묶음 형식(`ir-case-1`, 계약 `contracts/ir-1.schema.json`의 `bundle`):
- `terms`: 용어 형식 목록(`TermDef.from_dict`).
- `rules`: IR-1 규칙(지침·코드). 코드 규칙의 `entry`는 진입점.
- `paths`: 상태 쓰기·이탈 경로(`StatePath.from_dict`) + `context`(그 경로의 코드 효과 지점 맥락 {program, stage}).
- `reads`: 코드가 상태를 읽는 곳. `StateRead` 칸 + `pred`(코드 식 안의 그 술어) + `rules`(그 술어가 이 읽기인 코드 규칙,
  없으면 그 술어를 가진 모든 코드 규칙) + `of_path`(이 읽기가 그 경로 자신의 원래 상태 조건이면 그 경로 ID: 그 경로의
  "실행 직전 상태"라 그 경로를 뺀 나머지 경로로 치환한다, §9.7 다단 치환).
- `pairs`: 효과 정렬 결과. 지침 효과 (용어, 값) ↔ 코드 효과 (용어, 값)과 그 코드 효과 지점에 속한 경로(`paths`).
- `align`: 맥락("사업|단계") → 정렬 항목 → 상태(`done`·`none`·`technical`·`outside`는 닫힘, 나머지는 미완).
  항목이 객체면 `{"status", "rule"}`이고, 그 규칙이 결정 함수에 들어가지 않는 규칙(MANUAL 등)이면 막지 않는다.
- `config`: `confirmed_groups`, `confirmed_extends`, `single_rels`, `menu`(진입점 → 대상 식), `business_keys`,
  `observed`, `volatile_terms`, `depth`.
- `checks`: 기본 `["judge"]`. `"merge"`는 코드 규칙의 증명 동치 병합(§9.8) 결과를 더한다.
"""
from __future__ import annotations

from dataclasses import dataclass, replace
from decimal import Decimal

from . import box as bx
from . import decision as dc
from . import formula as fm
from . import normal
from . import subject as sj
from . import substitute as su
from . import verdict as vd
from .ir import (BOTTOM, TRUE, Atom, IRError, Origin, Pred, Rule, StatePath, TermDef, canon_json, cond_from_json,
                 walk)

V_UNIMPL = "미구현 후보"
V_CODE_ONLY = "코드 단독"
V_NOT_COMPARED = "적용 제외"
S_UNALIGNED = "효과 미정렬"
V_MERGED = "합침"
V_NOT_MERGED = "합치지 않음"
R_GUIDE_OPEN = "지침 상한 열림(펼친 중간 효과)"
V_EFFECT = "효과 다름"
S_NO_CODE_EFFECT = "대응 코드 효과 없음(펼침으로 비교)"
R_CONTEXT_UNKNOWN = "맥락 미상"


class PipelineError(IRError):
    pass


# ---------------------------------------------------------------- 묶음 읽기

@dataclass
class Read:
    sr: su.StateRead
    pred: Pred
    rules: tuple | None
    of_path: str | None = None


@dataclass
class Pair:
    guide: tuple                 # (용어, 값)
    code: tuple                  # (용어, 값)
    paths: tuple = ()


@dataclass
class Bundle:
    terms: dict
    rules: list
    paths: list
    path_ctx: dict
    reads: list
    pairs: list
    align: dict
    cfg: dict
    checks: tuple
    unified: tuple = ()          # 다시 묶은 지침 효과((용어, 값 JSON) → (용어, 값))


def _v(x):
    return BOTTOM if x is None else x


def _unify_effects(d: dict):
    """§10.2 3-0: 같은 코드 효과로 정렬된 지침 효과(다른 장의 임시 효과 용어 등)를 한 용어로 다시 묶는다.
    짝 목록에서 코드 쪽 (용어, 값)이 같은 짝들의 지침 효과를 첫 짝의 지침 효과로 바꾸고(지침 규칙의 효과와 그 효과를
    읽는 `=` 술어), 짝은 하나로 합친다(경로는 합집합). 돌려줌: (바꾼 묶음, [(바뀐 효과, 대표 효과)])."""
    groups: dict = {}
    for p in d.get("pairs") or []:
        groups.setdefault((p["code"]["term"], canon_json(p["code"].get("value"))), []).append(p)
    ren, pairs, unified = {}, [], []
    for ps in groups.values():
        head = ps[0]
        paths = []
        for q in ps:
            for x in q["code"].get("paths") or ():
                if x not in paths:
                    paths.append(x)
            key = (q["guide"]["term"], canon_json(q["guide"].get("value")))
            if q is not head and key != (head["guide"]["term"], canon_json(head["guide"].get("value"))):
                ren[key] = (head["guide"]["term"], head["guide"].get("value"))
                unified.append((key, ren[key]))
        pairs.append({"guide": head["guide"], "code": dict(head["code"], paths=paths)})
    if not ren:
        return d, []

    def rw(x):
        if isinstance(x, list):
            return [rw(v) for v in x]
        if not isinstance(x, dict):
            return x
        y = {k: rw(v) for k, v in x.items()}
        if isinstance(y.get("term"), str) and ("type" in y or y.get("op") == "="):
            k = (y["term"], canon_json(y.get("value")))
            if k in ren:
                y["term"], y["value"] = ren[k]
        return y

    rules = [rw(r) if r.get("side") == "guide" else r for r in d.get("rules") or []]
    return dict(d, rules=rules, pairs=pairs), unified


def _taken(lists):
    """첫 목록의 i번째를 내주고, 나란한(같은 길이) 목록들의 i번째 자리를 모두 비운다(`load(consume=True)`)."""
    head = lists[0]
    for i in range(len(head)):
        x = head[i]
        for lst in lists:
            lst[i] = None
        yield x


def load(d: dict, consume: bool = False) -> Bundle:
    """IR 묶음(사전) → `Bundle`. 규칙은 원래 조건 사전을 두지 않고 읽는다(`Rule.from_dict(lean=True)`).
    `consume`: 이 묶음을 다른 데서 쓰지 않을 때(3단계가 만든 묶음) 규칙·경로·읽기를 IR로 바꾸는 대로 묶음 목록의
    자리를 비운다. 사전과 IR이 한꺼번에 메모리에 있지 않게 한다(전체 규모 메모리, §20.30). 결과는 같다."""
    if not isinstance(d, dict):
        raise PipelineError("묶음은 객체여야 함")
    d0 = d
    d, unified = _unify_effects(d)

    def rows(key):
        lst = d.get(key) or []
        if not consume:
            return iter(lst)
        other = d0.get(key)                       # 효과 통합(`_unify_effects`)이 새 목록을 만들었으면 원래 목록도
        same = other is not lst and isinstance(other, list) and len(other) == len(lst)
        return _taken([lst, other] if same else [lst])
    terms = {}
    for t in d.get("terms") or []:
        td = TermDef.from_dict(t)
        terms[td.id] = td
    rules = [Rule.from_dict(r, lean=True) for r in rows("rules")]   # 원래 조건 사전은 두지 않음(§20.30)
    ids = [r.id for r in rules]
    if len(set(ids)) != len(ids):
        raise PipelineError("규칙 ID가 겹침")
    paths, path_ctx = [], {}
    for p in rows("paths"):
        p = dict(p)
        ctx = p.pop("context", None)
        sp = StatePath.from_dict(p)
        paths.append(sp)
        if ctx:
            path_ctx[sp.id] = _ctx_id(ctx)
    reads = []
    for r in rows("reads"):
        pred = cond_from_json(r["pred"], f"read {r.get('id')}.pred")
        if not isinstance(pred, Pred):
            raise PipelineError(f"read {r.get('id')}: pred는 술어여야 함")
        value = r.get("value")
        if isinstance(value, list):
            value = tuple(_v(x) for x in value)
        elif value is not None:
            value = _v(value)
        cur = cond_from_json(r["current"], f"read {r['id']}.current") if r.get("current") is not None else None
        sr = su.StateRead(r["id"], r["column"], r["op"], value, r.get("term", pred.term), r.get("mode", "row"),
                          r.get("rel"), r.get("keys"), cur, r.get("row_subject", "self"), bool(r.get("members", True)),
                          r.get("table"))
        reads.append(Read(sr, pred, tuple(r["rules"]) if r.get("rules") is not None else None, r.get("of_path")))
    pairs = [Pair((p["guide"]["term"], p["guide"].get("value")), (p["code"]["term"], p["code"].get("value")),
                  tuple(p["code"].get("paths") or ())) for p in d.get("pairs") or []]
    return Bundle(terms, rules, paths, path_ctx, reads, pairs, d.get("align") or {}, d.get("config") or {},
                  tuple(d.get("checks") or ("judge",)), tuple(unified))


def _uniq_subs(subs) -> list:
    seen, out = set(), []
    for s in subs:
        if id(s) not in seen:
            seen.add(id(s))
            out.append(s)
    return out


def _ctx_id(ctx) -> str:
    if isinstance(ctx, str):
        return ctx
    return f"{ctx.get('program')}|{ctx.get('stage')}"


# ---------------------------------------------------------------- 결정 함수 열쇠와 짝

def _k(key) -> tuple:
    """효과 종류를 뺀 열쇠(짝은 용어·값·맥락으로 맞춘다)."""
    term, _type, value, prg, stage, period = key
    return (term, value, prg, stage, period)


def _label(key, side=None) -> str:
    term, _type, value, prg, stage, period = key
    s = term if value is None else f"{term}={value.strip(chr(34)) if isinstance(value, str) else value}"
    if stage:
        s += f"@{stage}"
    return f"{side}:{s}" if side else s


def _val_json(v):
    return canon_json(v) if v is not None else None


class Pipeline:
    def __init__(self, b: Bundle):
        self.b = b
        cfg = b.cfg
        self.gcfg_base = dict(confirmed_groups=frozenset(cfg.get("confirmed_groups") or ()),
                              confirmed_extends=frozenset(cfg.get("confirmed_extends") or ()))
        self.jcfg = vd.JudgeConfig(single_rels=tuple(cfg.get("single_rels") or ()))
        self.scfg = su.SubstConfig(business_keys=tuple(cfg.get("business_keys") or ()),
                                   observed=dict(cfg.get("observed") or {}),
                                   volatile_terms=tuple(cfg.get("volatile_terms") or ()))
        self.depth = int(cfg.get("depth", 4))
        self.menu = {k: cond_from_json(v, f"menu.{k}") for k, v in (cfg.get("menu") or {}).items()}
        self.guide = [r for r in b.rules if r.side == "guide"]
        self.code = [r for r in b.rules if r.side == "code"]
        self.gg = dc.group_rules(self.guide)
        self.cg = dc.group_rules(self.code)
        self.by_id = {r.id: r for r in b.rules}
        # 코드 열쇠 → 지침 열쇠(효과 짝)
        self.pair_by_code = {(p.code[0], _val_json(p.code[1])): p for p in b.pairs}
        self.pair_by_guide = {(p.guide[0], _val_json(p.guide[1])): p for p in b.pairs}
        self._subs: dict = {}
        # 상태(열·테이블) → 그 상태의 경로(번들 순서). 읽기마다 전체 경로를 훑지 않는다(§20.30)
        self._paths_by_col: dict = {}
        self._paths_by_state: dict = {}
        for i, p in enumerate(b.paths):
            self._paths_by_col.setdefault(p.column, []).append(p)
            self._paths_by_state.setdefault((p.column, p.table), []).append((i, p))
        self._paths_for: dict = {}
        self._reads_by_rule: dict | None = None
        self._ctx_cache: dict = {}
        self._reads_any: list = []
        self._pairs_of_path: dict = {}              # 경로 → 그 경로를 효과로 가진 짝(번들 순서)
        for pr in b.pairs:
            for pid in dict.fromkeys(pr.paths):
                self._pairs_of_path.setdefault(pid, []).append(pr)
        self._gbool: dict = {}
        self._opened: list = []
        self._members: dict | None = None

    # -------- 짝
    def to_guide(self, key) -> tuple:
        term, value, prg, stage, period = _k(key)
        p = self.pair_by_code.get((term, value))
        if p is None and value is None:
            p = next((q for q in self.b.pairs if q.code[0] == term), None)
        if p is not None:
            term = p.guide[0]
            value = _val_json(p.guide[1]) if value is not None else None
        return (term, value, prg, stage, period)

    def guide_key(self, term, value, prg):
        """지침 효과 (용어, 값)을 내는 불리언 함수 열쇠(같은 사업)."""
        vj = _val_json(value)
        for k in self.gg.bool_fns:
            if k[0] == term and k[2] == vj and k[3] == prg:
                return k
        return None

    # -------- 중간 술어(§10.1)
    def guide_mids(self, rules, key) -> dict:
        """지침 규칙이 읽는 다른 지침 효과의 결과 술어: (용어, 값) → [술어]."""
        out: dict = {}
        for r in rules:
            for c in (r.when, r.population):
                for x in walk(c) if c is not None else ():
                    if isinstance(x, Pred) and x.op == "=" and x.value is not None:
                        k2 = self.guide_key(x.term, x.value, key[3])
                        if k2 is not None and k2 != key:
                            out.setdefault((x.term, _val_json(x.value)), []).append(x)
        return out

    def reads_of(self, rule: Rule) -> list:
        """그 규칙이 조건에서 읽는 상태 읽기(번들 순서). 규칙 번호 색인과 규칙 번호 없는 읽기만 훑는다(§20.30)."""
        if self._reads_by_rule is None:
            self._reads_by_rule, self._reads_any = {}, []
            for i, rd in enumerate(self.b.reads):
                if rd.rules is None:
                    self._reads_any.append((i, rd))
                else:
                    for rid in dict.fromkeys(rd.rules):
                        self._reads_by_rule.setdefault(rid, []).append((i, rd))
        got = list(self._reads_by_rule.get(rule.id, ()))
        if self._reads_any:
            preds = [x for x in walk(rule.when) if isinstance(x, Pred)]
            got += [(i, rd) for i, rd in self._reads_any if any(x == rd.pred for x in preds)]
            got.sort(key=lambda x: x[0])
        return [rd for _, rd in got]

    def state_paths(self, sr) -> list:
        """읽기가 겨루는 경로(번들 순서): 테이블을 모르면 그 열 이름의 모든 경로, 알면 그 테이블과 테이블 모르는 경로."""
        if sr.table is None:
            return self._paths_by_col.get(sr.column, [])
        k = (sr.column, sr.table)
        if k not in self._paths_for:
            both = self._paths_by_state.get(k, []) + self._paths_by_state.get((sr.column, None), [])
            self._paths_for[k] = [p for _, p in sorted(both, key=lambda x: x[0])]
        return self._paths_for[k]

    def _sub_ctxs(self, s: su.Substitution) -> frozenset:
        """치환의 쓰기·이탈 경로가 속한 맥락(치환마다 한 번)."""
        got = self._ctx_cache.get(id(s))
        if got is None or got[0] is not s:
            ps = list(s.write_paths) + [r.path for r in s.roles if r.role.startswith("exit_")]
            got = self._ctx_cache[id(s)] = (s, frozenset(self.b.path_ctx[p] for p in ps if p in self.b.path_ctx))
        return got[1]

    def sub(self, rd: Read) -> su.Substitution:
        if rd.sr.id not in self._subs:
            paths = [p for p in self.state_paths(rd.sr) if p.id != rd.of_path]
            self._subs[rd.sr.id] = su.substitute_deep(rd.sr, paths, self.b.terms, self.scfg, depth=self.depth)
        return self._subs[rd.sr.id]

    def concept(self, rd: Read):
        """읽는 곳의 중간 개념: 효과 짝이 있으면 그 지침 효과, 없으면 읽기 자신."""
        p = rd.pred
        if p.op == "=":
            pr = self.pair_by_code.get((p.term, _val_json(p.value)))
            if pr is not None:
                return ("pair", pr.guide[0], _val_json(pr.guide[1]))
        return ("read", rd.sr.id)

    # -------- 지침 함수(중간 술어는 늘 펼친다: 깊은 쪽의 코드는 치환기가 이미 펼침)
    def guide_bool(self, key, judge, stack=()) -> tuple:
        if key in stack or len(stack) > self.depth:
            raise dc.DecisionError(f"{dc.R_UNRESOLVED}: 지침 펼침 깊이 상한·순환")
        rules = self.gg.bool_fns[key]
        mapping, ctxs = {}, {_ctx_id({"program": key[3], "stage": key[4]})}
        for (term, vj), preds in self.guide_mids(rules, key).items():
            k2 = self.guide_key(term, canon_json_load(vj), key[3])
            t, c2 = self.guide_bool(k2, judge, stack + (key,))
            ctxs |= c2
            for p in preds:
                mapping[dc.match_key(p)] = self.target(t, k2, judge)
        cfg = dc.GuideConfig(expand=mapping or None, max_depth=self.depth, **self.gcfg_base)
        return dc.build_guide_bool(rules, self.gg.exceptions, judge, cfg), ctxs

    def target(self, t: vd.GuideBool, key, judge) -> vd.Bound:
        """지침 중간 술어를 펼칠 대상(§10.1): 하한 L과 상한 U가 같은 영역이면 그 식이다. 다르면(상한 열림·하한 없음)
        지침 원자 a로 `L ∨ (a ∧ U)`를 만든다. lo·hi의 차이가 opaque에서만 나온다는 판정표의 전제(§10.0.6)를 지키고,
        어느 쪽인지 정해지지 않는 판정은 판단 불가로 나온다. 원자는 가구와 무관한 하나의 값이라, 펼친 함수가 한 판정 안에서
        한 방향(긍정 또는 부정)으로만 나오면 L·U 사이의 모든 함수를 덮는다."""
        try:
            same = judge.space.equal(judge.full(t.L.lo, "guide"), judge.full(t.U.hi, "guide"))
        except (vd.JudgeLimit, bx.TooLarge):
            same = False
        if same:
            return vd.Bound("guide", t.L.lo, t.U.hi)
        lab = _label(key)
        a = Atom("unknown", f"지침 상한 열림:{lab}", Origin(f"guide_open:{lab}"), side="guide")
        if lab not in self._opened:
            self._opened.append(lab)
        return vd.Bound("guide", t.L.lo, t.L.hi).or_(vd.Bound.of("guide", a).and_(vd.Bound("guide", t.U.lo, t.U.hi)))

    def _mark_open(self, v: vd.Verdict) -> vd.Verdict:
        if v.kind == vd.V_UNKNOWN and self._opened and R_GUIDE_OPEN not in v.reasons:
            v.reasons.append(R_GUIDE_OPEN)
        return v

    # -------- 한 함수 비교 준비: 수준 맞춤 후 지침·코드 양쪽
    def sides(self, gkey, crules, judge, value: bool):
        """돌려줌: (지침 쪽 mapping, 코드 규칙(펼침 뒤), 경고, 의존 맥락, 미해석 사유, 상태 수준 정의역 술어)."""
        grules = (self.gg.value_fns if value else self.gg.bool_fns).get(gkey, []) if gkey else []
        prg = gkey[3] if gkey else None
        gmids = self.guide_mids(grules, gkey) if gkey and not value else {}
        dep_term = None
        if value and grules:
            dep = next(((r.data or {}).get("depends_on") for r in grules if (r.data or {}).get("depends_on")), None)
            dep_term = dep.get("term") if dep else None
        # 읽는 곳을 개념별로
        reads: dict = {}
        for r in crules:
            for rd in self.reads_of(r):
                reads.setdefault(self.concept(rd), []).append((r, rd))
        concepts = list(reads)
        for (term, vj) in gmids:
            c = ("pair", term, vj)
            if c not in concepts:
                concepts.append(c)
        entries = {dc.entry_of(r) for r in crules if r.role in ("GRANT", "SET")}
        gmap, cmaps, warn, ctxs, unresolved, state_dom = {}, {}, [], set(), [], []
        for c in concepts:
            items = reads.get(c, [])
            subs = [self.sub(rd) for _, rd in items]
            guide_reads = c[0] == "pair" and ((c[1], c[2]) in gmids or (value and dep_term == c[1]))
            pair = self.pair_by_guide.get((c[1], c[2])) if c[0] == "pair" else None
            gtarget_key = self.guide_key(c[1], canon_json_load(c[2]), prg) if c[0] == "pair" else None
            reading = {dc.entry_of(r) for r, _ in items}
            all_read = guide_reads and bool(entries) and reading >= entries
            if not items:
                level = dc.Level("expand") if gtarget_key is not None else dc.Level("unresolved", [], [dc.R_UNRESOLVED])
            else:
                level = dc.choose_level(subs, aligned=pair is not None, all_read=all_read,
                                        paired_paths=frozenset(pair.paths if pair else ()),
                                        guide_expandable=(not guide_reads) or gtarget_key is not None)
            for s in _uniq_subs(subs):
                ctxs |= self._sub_ctxs(s)
            if level.level == "unresolved":
                unresolved.extend(level.reasons)
                continue
            for w in level.warnings:
                if w not in warn:
                    warn.append(w)
            if level.level == "state":
                pred = items[0][1].pred
                for p in gmids.get((c[1], c[2]), []):
                    gmap[dc.match_key(p)] = vd.Bound.of("guide", pred)
                if value and dep_term == c[1]:
                    state_dom.append(pred)
                continue
            # 같은 깊이 펼침
            for (r, rd), s in zip(items, subs):
                cmaps.setdefault(r.id, {})[dc.match_key(rd.pred)] = vd.Bound.of("code", s.cond)
            if gtarget_key is not None and (c[1], c[2]) in gmids:
                t, c2 = self.guide_bool(gtarget_key, judge)
                ctxs |= c2
                stops = []
                for s in _uniq_subs(subs):              # 같은 치환을 여러 규칙이 읽어도 한 번만(순서는 처음 나온 순)
                    for role in s.roles:
                        if role.role in ("exit_transition", "exit_order"):
                            for pr in self._pairs_of_path.get(role.path, ()):
                                k3 = self.guide_key(pr.guide[0], pr.guide[1], prg)
                                if k3 is not None and k3 not in [x[0] for x in stops]:
                                    stops.append((k3, self.guide_bool(k3, judge)))
                b = self.target(t, gtarget_key, judge)
                for k3, (st, c3) in stops:
                    ctxs |= c3
                    b = b.and_(self.target(st, k3, judge).neg())
                for p in gmids[(c[1], c[2])]:
                    gmap[dc.match_key(p)] = b
        new_rules = []
        for r in crules:
            m = cmaps.get(r.id)
            new_rules.append(replace(r, when=dc.expand(vd.Bound.of("code", r.when), m, self.depth).lo) if m else r)
        return gmap, new_rules, warn, ctxs, unresolved, state_dom

    # -------- 통합 대기(§10.2 3-1)
    def blocking(self, ctxs) -> list:
        out = []
        for c in sorted(ctxs):
            for item, st in (self.b.align.get(c) or {}).items():
                rule = None
                if isinstance(st, dict):
                    rule, st = st.get("rule"), st.get("status", "pending")
                if rule is not None and rule in self.by_id and dc._target(self.by_id[rule]) in dc.NOT_COMPARED:
                    continue
                if st not in dc.CLOSED_STATES and f"{c}:{item}" not in out:
                    out.append(f"{c}:{item}")
        return out

    # -------- 판정
    def judge_bool_fn(self, gkey, crules, label) -> list:
        judge = vd.Judge(dict(self.b.terms), self.jcfg)
        combos, preasons = dc.split_premises(crules) if crules else ({"": []}, [])
        out = []
        for ck, rs in sorted(combos.items()):
            lab = label if not ck else f"{label}[{_premise_label(ck)}]"
            if ck and self._members is not None:
                self._member(lab, self.gg.bool_fns[gkey], rs)      # 전제 조합별 판정: 그 조합의 코드 규칙만
            self._opened = []
            try:
                gmap, rs2, warn, ctxs, unres, _ = self.sides(gkey, rs, judge, False)
                if unres:
                    v = vd._unknown(unres)
                else:
                    gb, gctx = self._guide_with(gkey, judge, gmap)
                    ctxs |= gctx
                    cb = dc.build_code_bool([r for r in rs2 if not dc.is_value_rule(r)],
                                            pop_terms=dc.population_terms(self.gg.bool_fns[gkey], self.b.terms),
                                            menu=self.menu, judge=judge, exceptions=self.cg.exceptions)
                    cb = vd.CodeBool(cb.entries, cb.p_basis, tuple(warn))
                    v = self._mark_open(vd.judge_bool(judge, gb, cb))
                    v = dc.held(v, self.blocking(ctxs))
                    cx_ok = _recheck_bool(judge, gb, cb, v)
                    out.append(_out(lab, v, cx_ok, preasons))
                    continue
            except dc.DecisionError as e:
                v = vd._unknown([dc.R_UNRESOLVED, str(e)])
            out.append(_out(lab, v, None, preasons))
        return out

    def _guide_with(self, gkey, judge, gmap):
        rules = self.gg.bool_fns[gkey]
        ctxs = {_ctx_id({"program": gkey[3], "stage": gkey[4]})}
        cfg = dc.GuideConfig(expand=gmap or None, max_depth=self.depth, **self.gcfg_base)
        return dc.build_guide_bool(rules, self.gg.exceptions, judge, cfg), ctxs

    def judge_value_fn(self, gkey, crules, label) -> list:
        judge = vd.Judge(dict(self.b.terms), self.jcfg)
        grules = self.gg.value_fns[gkey]
        self._opened = []
        try:
            gmap, rs2, warn, ctxs, unres, state_dom = self.sides(gkey, crules, judge, True)
            if unres:
                return [_out(label, vd._unknown(unres), None)]
            ctxs.add(_ctx_id({"program": gkey[3], "stage": gkey[4]}))
            gcfg = dc.GuideConfig(expand=gmap or None, max_depth=self.depth, **self.gcfg_base)
            gv = dc.build_guide_value(grules, self.gg.exceptions, judge, gcfg)
            cv = dc.build_code_value(rs2, self.cg.exceptions)
            cv = vd.CodeValue(cv.entries, tuple(warn))
            D = None
            dep = next(((r.data or {}).get("depends_on") for r in grules if (r.data or {}).get("depends_on")), None)
            if state_dom:
                D = vd.Domain(tuple((vd.Bound.of("code", p), "hi") for p in state_dom))
            elif dep:
                D = self._dep_domain(dep, gkey, judge, ctxs)
            t = self.b.terms.get(gkey[0])
            eps = t.eps if t is not None and t.eps is not None else 0
            v = self._mark_open(vd.judge_value(judge, gv, cv, term_eps=eps, dep=D))
            v = dc.held(v, self.blocking(ctxs))
            return [_out(label, v, _recheck_value(judge, gv, cv, v, D, eps))]
        except dc.DecisionError as e:
            v = vd._unknown([dc.R_UNRESOLVED, str(e)])
        return [_out(label, v, None)]

    def _dep_domain(self, dep, gkey, judge, ctxs):
        """D_val = U_hi(dep) ∧ C_hi(dep)(§10.0.5). dep 함수가 한쪽이라도 없으면 None(정의역 미상)."""
        gk = next((k for k in self.gg.bool_fns if k[0] == dep.get("term") and k[3] == gkey[3]), None)
        if gk is None:
            return None
        ck = [k for k in self.cg.bool_fns if self.to_guide(k) == _k(gk)]
        if not ck:
            return None
        crules = [r for k in ck for r in self.cg.bool_fns[k]]
        gmap, rs2, warn, c2, unres, _ = self.sides(gk, crules, judge, False)
        if unres:
            raise dc.DecisionError(f"{dc.R_UNRESOLVED}: depends_on 함수 " + ", ".join(unres))
        ctxs |= c2
        gb, gctx = self._guide_with(gk, judge, gmap)
        ctxs |= gctx
        cb = dc.build_code_bool(rs2, judge=judge, exceptions=self.cg.exceptions)
        C = vd.any_of("code", (e.C for e in cb.entries))
        return vd.Domain(((gb.U, "hi"), (C, "hi")))

    def run(self) -> list:
        out = []
        if "judge" in self.b.checks:
            out += self._judge_all()
            for (t0, v0), (t1, v1) in self.b.unified:
                head = f"{t1}={v1}" if v1 is not None else t1
                v0 = canon_json_load(v0)
                note = f"효과 통합(§10.2 3-0): {t0 if v0 is None else f'{t0}={v0}'} → {head}"
                for r in out:
                    if r["function"] == head or r["function"].startswith(head + "@"):
                        r.setdefault("notes", []).append(note)
        if "merge" in self.b.checks:
            out += self._merge()
        return out

    def members(self) -> dict:
        """판정 이름 → 그 결정 함수에 든 규칙 ID(지침·코드). 판정 근거(§10.5)와 규칙군 대응표(§10.2 3-9)가 쓴다.
        `run`이 판정과 함께 같은 열쇠·짝·이름으로 채운다(판정을 다시 하지 않음). 예외 규칙은 부모가 든 함수에 붙는다."""
        if self._members is None:
            self._judge_all()
        return self._members

    def _member_ids(self, rules) -> list:
        exc: dict = {}
        for parent, rs in self.gg.exceptions.items():
            exc.setdefault(parent, []).extend(r.id for r in rs)
        out = []
        for r in rules:
            for x in [r.id] + exc.get(r.id, []):
                if x not in out:
                    out.append(x)
        return out

    def _member(self, label, guide=(), code=()):
        m = self._members.setdefault(label, {"guide": [], "code": []})
        m["guide"] += [x for x in self._member_ids(guide) if x not in m["guide"]]
        m["code"] += [r.id for r in code if r.id not in m["code"]]

    def _judge_all(self) -> list:
        out = []
        self._members = {}
        paired_code = set()
        unpaired_guide = []
        for kind, gfns, cfns in (("bool", self.gg.bool_fns, self.cg.bool_fns),
                                 ("value", self.gg.value_fns, self.cg.value_fns)):
            for gkey in sorted(gfns, key=lambda k: canon_json(list(k))):
                ckeys = [k for k in cfns if self.to_guide(k) == _k(gkey)]
                paired_code |= {(kind, k) for k in ckeys}
                label = _label(gkey)
                if not ckeys:
                    unpaired_guide.append((kind, gkey))
                    self._member(label, gfns[gkey])
                    continue
                crules = []
                for k in ckeys:
                    crules += [r for r in cfns[k] if r not in crules]
                self._member(label, gfns[gkey], crules)
                out += (self.judge_bool_fn if kind == "bool" else self.judge_value_fn)(gkey, crules, label)
        unpaired_code = [(kind, k) for kind, cfns in (("bool", self.cg.bool_fns), ("value", self.cg.value_fns))
                         for k in sorted(cfns, key=lambda k: canon_json(list(k))) if (kind, k) not in paired_code]
        # 효과 다름(§10.2 3-7): 같은 용어·같은 맥락에서 지침과 코드가 다른 값을 내고, 그 영역이 겹친다
        effect_pairs = self._effect_pairs(unpaired_guide, unpaired_code)
        used_g = {g for g, _, _ in effect_pairs}
        used_c = {c for _, c, _ in effect_pairs}
        for gk, ck, hh in effect_pairs:
            self._member(_label(gk[1]), (), (self.cg.bool_fns if ck[0] == "bool" else self.cg.value_fns)[ck[1]])
            out.append({"function": _label(gk[1]), "verdict": V_EFFECT, "subtypes": [], "warnings": [],
                        "notes": [f"코드 효과: {_label(ck[1])}"],
                        "counterexamples": [{"what": V_EFFECT, "household": hh.to_json()}] if hh is not None else []})
        for kind, gkey in unpaired_guide:
            if (kind, gkey) in used_g:
                continue
            gfns = self.gg.bool_fns if kind == "bool" else self.gg.value_fns
            targets = {dc._target(r) for r in gfns[gkey]}
            if not targets <= {None, "SYSTEM", "PARTIAL"}:
                continue
            st = self.align_status(gkey)
            if st == "none":
                out.append({"function": _label(gkey), "verdict": V_NOT_COMPARED, "subtypes": [S_NO_CODE_EFFECT],
                            "warnings": []})
                continue
            subs = [S_UNALIGNED] if st is not None and st not in dc.CLOSED_STATES else []
            out.append({"function": _label(gkey), "verdict": V_UNIMPL, "subtypes": subs, "warnings": []})
        left = [ckey for kind, ckey in unpaired_code if (kind, ckey) not in used_c]
        seen = {}
        for ckey in left:
            seen.setdefault(_label(ckey, "code"), set()).add(ckey)
        for kind, ckey in unpaired_code:
            if (kind, ckey) in used_c:
                continue
            lab = _label(ckey, "code")
            if len(seen[lab]) > 1 and ckey[3] is not None:
                # 같은 이름의 코드 효과가 여러 사업·기간에 있으면 사업(·기간)을 붙여 구별한다
                lab += f"#{ckey[3]}" + (f"~{ckey[5]}" if ckey[5] is not None else "")
            self._member(_label(ckey, "code") if ckey[3] is None else lab, (),
                         (self.cg.bool_fns if kind == "bool" else self.cg.value_fns)[ckey])
            if ckey[3] is None:
                # 사업을 정하지 못한 코드 효과(§12.2): 같은 쓰기 대상의 다른 맥락이 없으면 맥락 미상 목록
                out.append({"function": _label(ckey, "code"), "verdict": vd.V_UNKNOWN,
                            "subtypes": [R_CONTEXT_UNKNOWN], "warnings": []})
                continue
            out.append({"function": lab, "verdict": V_CODE_ONLY, "subtypes": [], "warnings": []})
        for rid, tgt in self.gg.not_compared:
            self._member(f"rule:{rid}", [self.by_id[rid]])
            out.append({"function": f"rule:{rid}", "verdict": V_NOT_COMPARED, "subtypes": [tgt], "warnings": []})
        return out

    def align_status(self, key):
        st = (self.b.align.get(_ctx_id({"program": key[3], "stage": key[4]})) or {}).get(key[0])
        if isinstance(st, dict):
            st = st.get("status", "pending")
        return st

    def _effect_pairs(self, unpaired_guide, unpaired_code) -> list:
        """짝 없는 지침 불리언 함수와 짝 없는 코드 함수 중 같은 용어(짝으로 옮긴 뒤)·같은 사업·단계·기간이고 값만 다른 것.
        지침 하한과 코드 조건이 겹치는 구체 가구가 있으면 효과 다름이다(그 가구에서 지침은 v1, 코드는 v2를 낸다)."""
        out = []
        for gk in unpaired_guide:
            if gk[0] != "bool":
                continue
            term, _t, gv, prg, stage, period = gk[1]
            for ck in unpaired_code:
                if ck[0] != "bool" or any(ck == x[1] for x in out):
                    continue
                cterm, cv, cprg, cstage, cperiod = self.to_guide(ck[1])
                if (cterm, cprg, cstage, cperiod) != (term, prg, stage, period) or cv == gv:
                    continue
                judge = vd.Judge(dict(self.b.terms), self.jcfg)
                try:
                    gb, _ = self.guide_bool(gk[1], judge)
                    cb = dc.build_code_bool([r for r in self.cg.bool_fns[ck[1]] if not dc.is_value_rule(r)],
                                            judge=judge, exceptions=self.cg.exceptions)
                    C = vd.any_of("code", (e.C for e in cb.entries))
                    chk = judge.nonempty(vd.EAnd(((gb.L, "lo"), (C, "lo"))))
                except (dc.DecisionError, vd.JudgeLimit):
                    continue
                if chk.ok:
                    out.append((gk, ck, chk.household))
                    break
        return out

    def _merge(self) -> list:
        """증명 동치 병합(§9.8): 쪽마다 같은 효과의 규칙 중 논리적으로 같다고 증명되는 것을 합친다."""
        out = []
        for side, rules in (("guide", self.guide), ("code", self.code)):
            if len(rules) < 2:
                continue
            judge = vd.Judge(dict(self.b.terms), self.jcfg)
            sp = judge.space

            def equiv(a, b, side=side, judge=judge, sp=sp):
                try:
                    return sp.equal(judge.full(a.when, side), judge.full(b.when, side))
                except (vd.JudgeLimit, bx.TooLarge):
                    return False
            m = normal.merge_equivalent(rules, self.b.terms, equiv=equiv)
            groups = [g.members for g in m.merged]
            merged = any(len(g) > 1 for g in groups)
            out.append({"function": f"병합:{side}", "verdict": V_MERGED if merged else V_NOT_MERGED, "subtypes": [],
                        "warnings": [], "notes": [",".join(g) for g in groups if len(g) > 1]})
        return out


def canon_json_load(vj):
    import json
    return None if vj is None else json.loads(vj)


def _premise_label(ck) -> str:
    import json
    ps = [json.loads(x) for x in json.loads(ck)]
    return ";".join(f"{p.get('term')} {p.get('op')} {p.get('value')}" for p in ps)


# ---------------------------------------------------------------- 반례 재평가(§10.0.7, M0 단언)

def _recheck_bool(judge, g: vd.GuideBool, c: vd.CodeBool, v: vd.Verdict):
    """확정 판정의 반례를 구체 가구에서 다시 평가한다. 반례가 없으면 None."""
    if not v.counterexamples:
        return None
    C = vd.any_of("code", (e.C for e in c.entries))
    full = vd.Bound.of("code", TRUE)
    ents = {e.id: e for e in c.entries}
    D = vd.Domain((), tuple(g.exclude))
    for cx in v.counterexamples:
        hh = sj.Household.from_json(cx["household"])
        if not judge.in_domain(D, hh):
            return False
        what = cx["what"]
        if what == vd.V_WIDE:
            e = ents[cx["entry"]]
            ok = judge.eval(e.C, "lo", hh) and not judge.eval(g.U, "hi", hh)
        elif what == vd.V_NARROW:
            ok = judge.eval(g.L, "lo", hh) and not judge.eval(C, "hi", hh)
        elif what == vd.V_ENTRY_NARROW:
            e = ents[cx["entry"]]
            P = e.P or full
            ok = judge.eval(g.L, "lo", hh) and judge.eval(P, "hi", hh) and not judge.eval(e.C, "hi", hh)
        else:
            continue
        if not ok:
            return False
    return True


def _value_at(v, hh, terms):
    """구체 가구에서 값. 산식은 그 가구의 용어 값으로 계산하고, 계산할 수 없으면 None."""
    if not fm.is_formula(v):
        return v
    env = {}
    for t in fm.terms_of(v):
        x = vd._hh_value(hh, t, terms)
        if x is None or isinstance(x, bool) or not isinstance(x, (int, float, Decimal)):
            return None
        env[t] = Decimal(str(x))
    return fm.evaluate(v, env)


def _recheck_value(judge, g: vd.GuideValue, c: vd.CodeValue, v: vd.Verdict, dep, eps):
    """값 효과 확정 판정의 반례를 구체 가구에서 다시 평가한다(§10.0.7). 반례가 없으면 None."""
    cxs = list(v.counterexamples) + [cx for e in v.entries.values() for cx in e.counterexamples]
    if not cxs:
        return None
    D = vd.Domain(dep.include if dep else (), (dep.exclude if dep else ()) + tuple(g.exclude))
    ents = {e.id: e for e in c.entries}

    def on(items, mode, hh):
        return [x[1] for x in items if judge.eval(x[0], mode, hh)]

    for cx in cxs:
        hh = sj.Household.from_json(cx["household"])
        if not judge.in_domain(D, hh):
            return False
        what = cx["what"]
        if what == vd.V_GUIDE_ONLY:
            ok = bool(on(g.items, "lo", hh)) and not any(on(e.items, "hi", hh) for e in c.entries)
        elif what == vd.V_ENTRY_ONLY:
            ok = bool(on(ents[cx["entry"]].items, "lo", hh)) and not on(g.items, "hi", hh)
        elif what == vd.V_VALUE_MISMATCH:
            gv = [_value_at(x, hh, judge.terms) for x in on(g.items, "lo", hh)]
            cv = [_value_at(x, hh, judge.terms) for x in on(ents[cx["entry"]].items, "lo", hh)]
            ok = bool(gv) and bool(cv) and all(
                a is not None and b is not None and vd.same_value(a, b, eps) is False for a in gv for b in cv)
        else:
            continue
        if not ok:
            return False
    return True


def _out(label, v: vd.Verdict, cx_ok, extra_notes=()) -> dict:
    kind, subs = v.kind, list(v.subtypes) + [r for r in v.reasons if r not in v.subtypes]
    if kind == vd.V_NO_AREA:
        # 함수 판정의 "비교 영역 없음"은 판단 불가의 하위 유형이다(§10.4, 일치로 세지 않음). 진입점 표시는 그대로 둔다.
        kind, subs = vd.V_UNKNOWN, [vd.V_NO_AREA] + subs
    d = {"function": label, "verdict": kind, "label": v.label, "proof": v.proof,
         "subtypes": subs,
         "warnings": list(v.warnings), "excluded": list(v.excluded), "notes": list(v.notes) + list(extra_notes),
         "counterexamples": list(v.counterexamples) + [cx for e in v.entries.values() for cx in e.counterexamples],
         "counterexample_ok": cx_ok}
    if v.entries:
        d["value"] = {k: e.kind for k, e in v.entries.items()}
    if v.findings:
        d["findings"] = list(v.findings)
    return d


def run(bundle: dict) -> list:
    return Pipeline(load(bundle)).run()


__all__ = ["run", "load", "Pipeline", "Bundle", "V_UNIMPL", "V_CODE_ONLY", "V_NOT_COMPARED", "S_UNALIGNED",
           "V_MERGED", "V_NOT_MERGED", "R_GUIDE_OPEN", "V_EFFECT",
           "S_NO_CODE_EFFECT", "R_CONTEXT_UNKNOWN"]
