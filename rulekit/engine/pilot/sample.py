"""표본 뽑기(설계도 §13.4): 층마다 정밀도 표본(도구 판정에서)과 재현율 표본(판정과 무관한 모집단에서)을 뽑는다.

- 정밀도 표본: 판정 기록 중 층에 든 것에서 무작위로 `precision_n`건. 판정의 층은 그 판정에 든 규칙의 층이다
  (여러 층이면 설정 순서로 앞선 층, 그 수를 따로 센다).
- 재현율 표본: 모집단(`population`) 중 설정의 대상 구분(`targets`, 기본 SYSTEM)인 지침 규칙과 코드 효과 지점에서
  `recall_n`건(지침 몫 `recall_guide_share`, 한쪽이 모자라면 다른 쪽으로). 도구 판정을 보지 않고 뽑는다.
- 같은 설정·같은 입력이면 같은 표본이다(씨앗 `seed`, 항목을 ID 순으로 놓고 뽑는다. 문자열 씨앗이라 OS와 무관).
- 답안지 순서는 층·종류가 드러나지 않게 섞는다. 재현율 답안지에는 도구 판정을 쓰지 않는다.
"""
from __future__ import annotations

import random

from .base import PilotError
from .population import check_strata, stratum_of

FORMAT = "pilot-key-1"
DEFAULTS = {"seed": 0, "precision_n": 100, "recall_n": 100, "recall_guide_share": 0.5, "targets": ["SYSTEM"]}
_EV = 3
_KEYS = set(DEFAULTS) | {"strata"}


def check_config(cfg) -> dict:
    cfg = dict(cfg or {})
    bad = set(cfg) - _KEYS
    if bad:
        raise PilotError(f"파일럿 설정에 모르는 칸: {sorted(bad)}")
    out = dict(DEFAULTS, **{k: v for k, v in cfg.items() if k != "strata"})
    for k in ("precision_n", "recall_n"):
        if not isinstance(out[k], int) or isinstance(out[k], bool) or out[k] < 0:
            raise PilotError(f"{k}: 0 이상 정수")
    if not isinstance(out["seed"], (int, str)) or isinstance(out["seed"], bool):
        raise PilotError("seed: 정수 또는 글")
    sh = out["recall_guide_share"]
    if not isinstance(sh, (int, float)) or isinstance(sh, bool) or not 0 <= sh <= 1:
        raise PilotError("recall_guide_share: 0~1")
    if not isinstance(out["targets"], list) or not out["targets"]:
        raise PilotError("targets: 대상 구분 목록(예: [\"SYSTEM\"])")
    out["strata"] = check_strata(cfg.get("strata"))
    return out


def rule_strata(pop: list, strata: list) -> dict:
    """규칙 ID → 든 층 번호 집합(모든 항목, 대상 구분과 무관)."""
    out: dict = {}
    for it in pop:
        s = stratum_of(it, strata)
        if s is None:
            continue
        for r in it["rules"]:
            out.setdefault(r, set()).add(s)
    return out


def record_rules(rec: dict) -> list:
    return [x["rule"] for k in ("guide", "code") for x in rec.get(k) or () if x.get("rule")]


def record_stratum(rec: dict, by_rule: dict):
    """판정의 층(앞선 층)과 여러 층에 걸쳤는지."""
    ss = set()
    for r in record_rules(rec):
        ss |= by_rule.get(r, set())
    return (min(ss) if ss else None), len(ss) > 1


def _rng(seed, *parts) -> random.Random:
    return random.Random(":".join(str(x) for x in (seed,) + parts))


def _pick(seed, pool: list, n: int, *parts) -> list:
    pool = sorted(pool, key=lambda x: x[0])
    return pool if n >= len(pool) else _rng(seed, *parts).sample(pool, n)


def _where(it: dict) -> str:
    if it["side"] == "guide":
        bits = [str(it[k]) for k in ("doc",) if it.get(k)]
        if it.get("page") is not None:
            bits.append(f"{it['page']}쪽")
        if it.get("quote"):
            bits.append(f"“{it['quote']}”")
        return " ".join(bits) or "(근거 위치 없음)"
    return f"진입점 {it['entry']}"


def _guide_ev(rec: dict) -> str:
    out = []
    for g in rec.get("guide") or ():
        s = " ".join(x for x in (str(g.get("doc") or ""), f"{g['page']}쪽" if g.get("page") is not None else "") if x)
        q = g.get("quote")
        s = (s + (f" “{str(q)[:200]}”" if q else "")).strip() or str(g.get("rule"))
        if s not in out:                                  # 한 문장의 충분·필요 조건 규칙은 근거가 같다
            out.append(s)
    return " / ".join(out[:_EV]) + (f" 외 {len(out) - _EV}" if len(out) > _EV else "")


def _code_ev(rec: dict) -> str:
    ents = sorted({str(c.get("entry") or c.get("rule")) for c in rec.get("code") or ()})
    return " / ".join(ents[:_EV]) + (f" 외 {len(ents) - _EV}" if len(ents) > _EV else "")


def draw(pop: list, records: list, cfg: dict) -> dict:
    """pop: 모집단 항목, records: 판정 기록, cfg: 확인된 설정(`check_config`). 돌려줌: 표본 열쇠(답안지 줄 포함)."""
    strata = cfg["strata"]
    names = [s["name"] for s in strata]
    by_rule = rule_strata(pop, strata)
    seed = cfg["seed"]
    prec_pool = [[] for _ in strata]
    multi = 0
    for r in records:
        s, many = record_stratum(r, by_rule)
        if s is None:
            continue
        multi += many
        prec_pool[s].append((r["id"], r))
    rec_pool = [{"guide": [], "code": []} for _ in strata]
    targets = set(cfg["targets"])
    for it in pop:
        if it["side"] == "guide" and it.get("target") not in targets:
            continue
        s = stratum_of(it, strata)
        if s is not None:
            rec_pool[s][it["side"]].append((it["item"], it))
    prec, rec = [], []
    for i, name in enumerate(names):
        for rid, r in _pick(seed, prec_pool[i], cfg["precision_n"], "precision", i):
            prec.append({"stratum": i, "record": rid, "row": {
                "층": name, "도구 판정": r.get("label") or r.get("verdict") or "", "구분": r.get("category") or "",
                "판정 이름": r.get("function") or "", "지침 근거": _guide_ev(r), "코드 근거": _code_ev(r)}})
        n = cfg["recall_n"]
        ng = min(round(n * cfg["recall_guide_share"]), len(rec_pool[i]["guide"]))
        nc = min(n - ng, len(rec_pool[i]["code"]))
        ng = min(n - nc, len(rec_pool[i]["guide"]))
        for side, k in (("guide", ng), ("code", nc)):
            for iid, it in _pick(seed, rec_pool[i][side], k, "recall", side, i):
                rec.append({"stratum": i, "item": iid, "side": side, "rules": list(it["rules"]), "row": {
                    "층": name, "종류": "지침 규칙" if side == "guide" else "코드 효과",
                    "역할": ", ".join(it.get("roles") or ()), "효과": "; ".join(it.get("effects") or ()),
                    "근거": _where(it)}})
    for lst, tag, pre in ((prec, "precision-order", "P"), (rec, "recall-order", "R")):
        _rng(seed, tag).shuffle(lst)
        for j, x in enumerate(lst, 1):
            x["no"] = f"{pre}{j}"
            x["row"] = {"번호": x["no"], **x["row"]}
    return {"format": FORMAT, "config": cfg, "strata": names,
            "counts": {"verdicts": len(records), "verdicts_in_strata": sum(len(p) for p in prec_pool),
                       "verdicts_multi_strata": multi,
                       "precision_pool": [len(p) for p in prec_pool],
                       "recall_pool": [{k: len(v) for k, v in p.items()} for p in rec_pool]},
            "precision": prec, "recall": rec}


PRECISION_COLUMNS = ["번호", "층", "도구 판정", "구분", "판정 이름", "지침 근거", "코드 근거"]
RECALL_COLUMNS = ["번호", "층", "종류", "역할", "효과", "근거"]

__all__ = ["FORMAT", "DEFAULTS", "check_config", "draw", "rule_strata", "record_rules", "record_stratum",
           "PRECISION_COLUMNS", "RECALL_COLUMNS"]
