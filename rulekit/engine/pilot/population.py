"""재현율 표본의 모집단과 층(설계도 §13.4): 판정과 무관하게, 판정에 들어간 규칙 전체에서 만든다.

- 지침 규칙: 지침 쪽 규칙 하나가 한 항목이다(대상 구분 `target`을 함께 둔다. 표본은 설정의 대상 구분만 뽑는다).
  한 문장에서 나온 충분 조건(GRANT)과 필요 조건(REQUIRE)은 따로 항목이다(종류/역할 `roles`로 구별해 보인다).
- 코드 효과 지점: 진입점 하나가 효과 하나(결정 함수 열쇠 §10.1: 용어·효과 종류·값·사업·단계·기간)를 내는 곳이 한 항목이다.
  같은 진입점·같은 효과를 내는 코드 규칙(경로별로 갈린 것)은 한 항목으로 모은다.
항목 ID는 내용(규칙 ID, 진입점과 효과 열쇠)의 해시라 같은 입력이면 같다.

층(strata): 설정의 층마다 `program`·`stage`·`term` 목록을 줄 수 있고, 준 칸이 모두 맞는 첫 층에 넣는다
(`term`은 항목의 효과 용어 중 하나가 목록에 있으면 맞음). 층을 주지 않으면 한 층("전체")이다.
"""
from __future__ import annotations

import hashlib

from .. import decision as dc
from ..ir import canon_json
from .base import PilotError

STRATUM_KEYS = ("program", "stage", "term")
ALL = "전체"
_QUOTE = 300


def _hid(prefix: str, obj) -> str:
    return prefix + hashlib.sha1(canon_json(obj).encode("utf-8")).hexdigest()[:12]


def _label(e) -> str:
    v = e.value if e.value is not None else e.to
    return f"{e.term} {e.type}" + (f" = {canon_json(v)}" if v is not None else "")


def _ctx(r) -> dict:
    return ((r.data or {}).get("context") or {}) if isinstance(r.data, dict) else {}


def items(rules: dict) -> list:
    """rules: 규칙 ID → `Rule`(판정 파이프라인이 읽은 전체). 돌려줌: 항목 목록(ID 순)."""
    out, points = [], {}
    for r in rules.values():
        data = r.data if isinstance(r.data, dict) else {}
        ctx = _ctx(r)
        if r.side == "guide":
            tgt = data.get("target")
            ev = data.get("evidence") or {}
            it = {"item": _hid("G-", r.id), "side": "guide", "rules": [r.id],
                  "target": (tgt.get("value") if isinstance(tgt, dict) else None) or "SYSTEM",
                  "roles": [f"{r.kind}/{r.role}"],
                  "terms": sorted({e.term for e in r.then if e.term}), "effects": [_label(e) for e in r.then],
                  "program": ctx.get("program"), "stage": ctx.get("stage")}
            for k in ("doc", "page"):
                if ev.get(k) not in (None, ""):
                    it[k] = ev[k]
            if ev.get("quote"):
                it["quote"] = str(ev["quote"])[:_QUOTE]
            out.append(it)
            continue
        if r.side != "code":
            continue
        entry = dc.entry_of(r)
        for e in r.then:
            key = (entry, dc.function_key(r, e))
            p = points.get(key)
            if p is None:
                p = points[key] = {"item": _hid("C-", [entry, list(key[1])]), "side": "code", "rules": set(), "roles": set(),
                                   "entry": entry, "terms": [e.term] if e.term else [], "effects": [_label(e)],
                                   "program": ctx.get("program"), "stage": ctx.get("stage")}
            p["rules"].add(r.id)
            p["roles"].add(f"{r.kind}/{r.role}")
    for p in points.values():
        p["rules"] = sorted(p["rules"])
        p["roles"] = sorted(p["roles"])
        out.append(p)
    out.sort(key=lambda x: x["item"])
    return out


def check_strata(strata) -> list:
    """설정의 층 목록을 검사하고 정리한다. 없으면 한 층."""
    if not strata:
        return [{"name": ALL}]
    if not isinstance(strata, list):
        raise PilotError("strata는 목록이어야 함")
    seen, out = set(), []
    for i, s in enumerate(strata):
        if not isinstance(s, dict) or not str(s.get("name") or "").strip():
            raise PilotError(f"strata[{i}]: 이름(name)이 필요함")
        if s["name"] in seen:
            raise PilotError(f"층 이름이 겹침: {s['name']}")
        seen.add(s["name"])
        bad = set(s) - {"name", *STRATUM_KEYS}
        if bad:
            raise PilotError(f"층 {s['name']}: 모르는 칸 {sorted(bad)} (쓸 수 있는 칸: name, {', '.join(STRATUM_KEYS)})")
        d = {"name": s["name"]}
        for k in STRATUM_KEYS:
            if k in s:
                v = s[k]
                if not isinstance(v, list) or not v:
                    raise PilotError(f"층 {s['name']}.{k}: 값 목록이어야 함")
                d[k] = [str(x) for x in v]
        out.append(d)
    return out


def stratum_of(item: dict, strata: list):
    """항목이 든 층의 번호(0부터). 어느 층에도 맞지 않으면 None."""
    for i, s in enumerate(strata):
        ok = True
        for k in STRATUM_KEYS:
            if k not in s:
                continue
            if k == "term":
                ok = any(t in s[k] for t in item.get("terms") or ())
            else:
                ok = item.get(k) is not None and str(item.get(k)) in s[k]
            if not ok:
                break
        if ok:
            return i
    return None


__all__ = ["items", "check_strata", "stratum_of", "STRATUM_KEYS", "ALL"]
