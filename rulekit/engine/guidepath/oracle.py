"""판단 답(설계도 §8.2의 Qwen 몫): 선별(1-4)·채우기 1·2회차(1-6·1-7)·연결 후보(1-9).

엔진은 답을 묻고 받기만 한다. 사내에서는 Qwen Code 스킬이 `plan`(묶음 계획)을 읽고 답 파일을 쓰며, 시험에서는
대역 답표가 같은 자리를 채운다. 답은 조각 지문 ID(`fid`) 또는 조각 글(`fragment`, 공백 정규화)로 찾는다.

답 형식(`answers`):
- `select`: [{fragment|fid, class}] — class는 규칙 있음·정의·참조·안내
- `fill`: [{fragment|fid, round, rules, temp_terms?, closed?}] — rules는 IR 규칙(id·side·evidence 없이),
  closed는 [{marker: 표지 글, reason}](원자 회계에서 쓰지 않는 수량·비교어를 사유로 닫음)
- `links`: [{fragment|fid, round?, rule: 순번(1부터), exception_of?|overrides?|extends?|depends_on?}]
  — 다른 규칙은 {fragment|fid, rule}로 가리킨다
- `tables`: [{table: 값 표 ID, keys: [{term, col}], value: {term, col}, skip_rows?}] (1-5)
"""
from __future__ import annotations

from .base import CLASSES, GuideError, norm


def _key(a: dict) -> tuple:
    if a.get("fid"):
        return ("id", a["fid"])
    if isinstance(a.get("fragment"), str):
        return ("text", norm(a["fragment"]))
    raise GuideError(f"답에 fid 또는 fragment가 필요함: {a}")


class Answers:
    def __init__(self, data: dict | None):
        data = data or {}
        self.select_ = {}
        for a in data.get("select") or ():
            if a.get("class") not in CLASSES:
                raise GuideError(f"선별 분류 {a.get('class')!r}")
            self.select_[_key(a)] = a["class"]
        self.fill_ = {}
        for a in data.get("fill") or ():
            r = a.get("round", 1)
            if r not in (1, 2):
                raise GuideError(f"채우기 회차 {r!r}")
            k = (_key(a), r)
            if k in self.fill_:
                raise GuideError(f"같은 조각·회차 답이 둘: {k}")
            self.fill_[k] = a
        self.links_ = list(data.get("links") or ())
        self.tables = list(data.get("tables") or ())
        self.used: set = set()

    def select(self, fr):
        for k in (("id", fr.id), ("text", fr.quote())):
            if k in self.select_:
                return self.select_[k]
        return None

    def fill(self, fr, rnd: int):
        for k in (("id", fr.id), ("text", fr.quote())):
            if (k, rnd) in self.fill_:
                self.used.add(("fill", k, rnd))
                return self.fill_[(k, rnd)]
        return None

    def links(self, fr, rnd: int) -> list:
        out = []
        for a in self.links_:
            k = _key(a)
            if k in (("id", fr.id), ("text", fr.quote())) and a.get("round", rnd) == rnd:
                out.append(a)
        return out

    def unused_fill(self) -> list:
        return sorted(f"{k[0][1]}@{k[1]}" for k in self.fill_ if ("fill", k[0], k[1]) not in self.used)


__all__ = ["Answers"]
