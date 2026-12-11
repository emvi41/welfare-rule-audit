"""표지 집합(설계도 §8.2 1-3·1-4): 원자와 표지를 결정적으로 찾고, 채우기 대상·2회차 대상을 정한다.

표지 낱말은 모두 프로필 값이다(`guide_markers`). 이 꾸러미에 딸린 `markers.default.json`이 기본값이고,
프로필이 같은 칸을 주면 그 칸을 바꾼다(하드코딩 금지). 수량·비교어·양태·참조는 1단계 장부(`rulekit.guideline`)의
찾기를 그대로 쓴다(두 경로가 같은 원자를 본다).
"""
from __future__ import annotations

import json
import re
from pathlib import Path

from ... import guideline as gl
from .base import GuideError

_DEFAULT = Path(__file__).with_name("markers.default.json")


class MarkerSet:
    def __init__(self, profile_markers: dict | None = None):
        base = json.loads(_DEFAULT.read_text(encoding="utf-8"))
        over = profile_markers or {}
        if over and not isinstance(over, dict):
            raise GuideError("guide_markers는 객체여야 함")
        cfg = {k: v for k, v in base.items() if not k.startswith("_")}
        for k, v in over.items():
            if k == "words" and isinstance(v, dict):
                cfg["words"] = dict(cfg["words"], **v)
            elif k in cfg:
                cfg[k] = v
        self.cfg = cfg
        try:
            self.words = {k: [re.compile(p) for p in ps] for k, ps in cfg["words"].items()}
            self.drop = [re.compile(p) for p in cfg["drop"]]
            self.outline = [(o["level"], re.compile(o["pattern"])) for o in cfg["outline"]]
            self.role_checks = [dict(c, rx=re.compile(c["pattern"]) if c.get("pattern") else None)
                                for c in cfg["role_checks"]]
        except (re.error, KeyError, TypeError) as e:
            raise GuideError(f"guide_markers 형식: {e}") from None
        self.fill_types = set(cfg["fill"])
        self.risk_types = set(cfg["risk"])
        self.subject_words = cfg.get("subject_words") or {}

    def find(self, text: str) -> list:
        out = gl.find_markers(text)
        n = len(out)
        for cat, rxs in self.words.items():
            seen = set()
            for rx in rxs:
                for m in rx.finditer(text):
                    if m.span() in seen:
                        continue
                    seen.add(m.span())
                    n += 1
                    out.append({"type": cat, "text": m.group(0), "at": m.start(), "id": f"m{n}"})
        return out

    @staticmethod
    def keys(m: dict) -> set:
        k = {m["type"]}
        if m["type"] == "modality":
            k.add(f"modality:{m.get('kind')}")
        return k

    def is_fill(self, markers: list) -> bool:
        return any(self.keys(m) & self.fill_types for m in markers)

    def is_risk(self, markers: list) -> bool:
        return any(self.keys(m) & self.risk_types for m in markers)

    def has(self, markers: list, key: str) -> list:
        return [m for m in markers if key in self.keys(m)]

    def dropped(self, text: str) -> bool:
        return any(rx.search(text) for rx in self.drop)

    def level(self, line: str) -> int | None:
        for lv, rx in self.outline:
            if rx.match(line):
                return lv
        return None


__all__ = ["MarkerSet"]
