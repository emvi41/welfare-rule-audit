"""System boundary: which guideline rules belong to the audited systems and which to a linked system.

Many guideline sentences describe work done by another organization's system that the audited systems
only exchange data with (an inquiry is sent, a result comes back). Those parts are not compared.

Every guideline rule carries
  "system_boundary": {"value": "TARGET" | "EXTERNAL" | "MANUAL" | "UNKNOWN",
                      "system": "<name>", "evidence": {"fragment": "p0077.003", "quote": "..."},
                      "reason": "...", "candidates": ["TARGET", "EXTERNAL"]}   # candidates: UNKNOWN only
TARGET    done by an audited system (also the sending/receiving/applying of a linked system's data)
EXTERNAL  done inside another organization's system; the audited side keeps only the exchange.
          system must be one of config external_systems (a person's list), never a name Qwen made up
MANUAL    done by a person outside any system (counselling, visits, judgement)
UNKNOWN   cannot tell from the text: judged '판단 불가(경계 미확정)', never silently compared; it names the
          candidates a person chooses between

A rule that mixes both sides is split: the exchange (request, receive, apply the result) is a TARGET rule,
the computation inside the other system is an EXTERNAL rule. Qwen decides; this module only gives hints
from configured cue words and checks that the decision is complete and quotes the guideline exactly.
"""
from __future__ import annotations

import re

from . import store

VALUES = ("TARGET", "EXTERNAL", "MANUAL", "UNKNOWN")

DEFAULT_CONFIG = {
    "_설명": "대상 시스템과 연계 시스템의 이름·단서어. 이름은 담당자가 채운다. 단서어는 힌트일 뿐 판정이 아니다.",
    "target_systems": [
        {"name": "사회보장정보시스템", "aliases": []},
        {"name": "사회서비스정보시스템", "aliases": []},
    ],
    "external_systems": [],
    "exchange_cues": ["연계", "조회 요청", "요청하여", "회신", "통보받", "제공받", "송신", "수신", "전송", "자료 제공"],
    "manual_cues": ["상담", "방문", "면담", "현장 확인", "확인서 징구", "판단하여", "재량", "협의"],
}


def load_config(work) -> dict:
    p = store.path(work, "boundary")
    cfg = store.read_json(p)
    if cfg is None:
        store.write_json(p, DEFAULT_CONFIG)
        cfg = DEFAULT_CONFIG
    return cfg


def _names(entries) -> list[str]:
    out = []
    for e in entries:
        out.append(e["name"])
        out += e.get("aliases", [])
    return [n for n in out if n]


def hints(text: str, cfg: dict) -> list[dict]:
    """Cue words found in a fragment. A hint is not a decision."""
    out = []
    for n in _names(cfg.get("target_systems", [])):
        if n in text:
            out.append({"cue": n, "suggests": "TARGET"})
    for n in _names(cfg.get("external_systems", [])):
        if n in text:
            out.append({"cue": n, "suggests": "EXTERNAL"})
    for c in cfg.get("exchange_cues", []):
        if c in text:
            out.append({"cue": c, "suggests": "SPLIT_EXCHANGE"})
    for c in cfg.get("manual_cues", []):
        if c in text:
            out.append({"cue": c, "suggests": "MANUAL"})
    return out


def _squash(s: str) -> str:
    return re.sub(r"\s+", "", s or "")


def check_rule(rule: dict, fragments: dict, cfg: dict) -> list[str]:
    """Problems with a guideline rule's boundary decision (empty list = complete and consistent)."""
    b = rule.get("system_boundary")
    if not isinstance(b, dict):
        return ["system_boundary가 없습니다"]
    p = []
    v = b.get("value")
    if v not in VALUES:
        return [f"system_boundary.value가 {VALUES} 중 하나가 아닙니다: {v}"]
    ev = b.get("evidence") or {}
    if v != "TARGET" or ev:
        fid, quote = ev.get("fragment"), ev.get("quote", "")
        if not fid or not quote:
            p.append("경계 판단 근거(evidence.fragment·quote)가 필요합니다")
        elif fid not in fragments:
            p.append(f"근거 조각이 장부에 없습니다: {fid}")
        elif _squash(quote) not in _squash(fragments[fid]["text"]):
            p.append(f"근거 인용이 조각 {fid} 원문에 없습니다")
    if v in ("EXTERNAL", "MANUAL", "UNKNOWN") and not (b.get("reason") or "").strip():
        p.append(f"{v}에는 reason이 필요합니다")
    if v == "EXTERNAL":
        sysname = (b.get("system") or "").strip()
        if not sysname:
            p.append("EXTERNAL에는 연계 시스템 이름(system)이 필요합니다")
        elif sysname in _names(cfg.get("target_systems", [])):
            p.append(f"EXTERNAL인데 system이 대상 시스템입니다: {sysname}")
        elif sysname not in _names(cfg.get("external_systems", [])):
            # the list is what a person agreed are other organizations' systems; a name Qwen made up would
            # quietly take a rule out of the comparison
            p.append(f"연계 시스템 목록(config/boundary.json external_systems)에 없는 이름입니다: {sysname}. "
                     "담당자가 목록에 넣거나 경계를 다시 판단합니다")
    if v == "UNKNOWN":
        cands = b.get("candidates")
        if not isinstance(cands, list) or not cands or any(c not in ("TARGET", "EXTERNAL", "MANUAL") for c in cands):
            p.append("UNKNOWN에는 사람이 고를 후보(candidates: TARGET/EXTERNAL/MANUAL 중 하나 이상)가 필요합니다")
    impl = rule.get("implementability")
    if impl == "EXTERNAL_SYSTEM" and v != "EXTERNAL":
        p.append("implementability EXTERNAL_SYSTEM과 경계 값이 다릅니다")
    if impl == "MANUAL" and v not in ("MANUAL", "UNKNOWN"):
        p.append("implementability MANUAL과 경계 값이 다릅니다")
    if v == "EXTERNAL" and impl in ("SYSTEM", "PARTIAL_SYSTEM"):
        p.append("EXTERNAL 규칙의 implementability는 EXTERNAL_SYSTEM이어야 합니다(교환 부분은 TARGET 규칙으로 나눕니다)")
    return p


def exclusion(rule: dict) -> str | None:
    """Verdict text for a guideline rule kept out of the comparison, or None if it is compared."""
    b = (rule.get("system_boundary") or {}).get("value")
    if b == "EXTERNAL":
        return f"적용 제외(연계 시스템: {(rule.get('system_boundary') or {}).get('system', '')})"
    if b == "MANUAL":
        return "적용 제외(수작업)"
    return None
