"""담당자 답안지(탭으로 나눈 글, `.tsv`): 쓰고 읽고 검사한다.

- 엑셀·메모장으로 열 수 있게 UTF-8(BOM)로 쓴다. `#`으로 시작하는 줄은 안내이고 읽을 때 건너뛴다.
- 담당자는 `정답`·`분`·`메모` 칸만 채운다. 다른 칸을 바꾸면 그 줄은 표본과 맞지 않아 거절한다(번호·지문 대조).
- 칸 안의 탭·줄바꿈은 빈칸으로 바꿔 쓴다(인용은 보기용이며 판정에 쓰지 않는다).
"""
from __future__ import annotations

import hashlib
import os
from pathlib import Path

from .base import A_UNSURE, ANSWERS, NOT_FOR_SIDE, PilotError

C_NO, C_ANSWER, C_MIN, C_MEMO, C_CHECK = "번호", "정답", "분", "메모", "확인값"
FILL = (C_ANSWER, C_MIN, C_MEMO)


def _cell(v) -> str:
    s = "" if v is None else str(v)
    return " ".join(s.replace("\t", " ").replace("\r", " ").replace("\n", " ").split())


def check_value(row: dict) -> str:
    """보이는 칸(채우는 칸·확인값 제외)의 지문: 담당자가 표본 내용을 바꾸지 않았는지 본다."""
    body = "\t".join(f"{k}={_cell(v)}" for k, v in row.items() if k not in FILL and k != C_CHECK)
    return hashlib.sha1(body.encode("utf-8")).hexdigest()[:10]


def write(path, columns: list, rows: list, notes: list) -> int:
    """rows: 칸 이름 → 값. 채우는 칸과 확인값 칸을 붙여 쓴다."""
    cols = list(columns) + [c for c in FILL if c not in columns] + [C_CHECK]
    lines = [f"# {_cell(n)}" for n in notes]
    lines.append("\t".join(cols))
    for r in rows:
        r = {c: r.get(c, "") for c in columns}
        full = dict(r, **{c: "" for c in FILL if c not in columns})
        full[C_CHECK] = check_value(full)
        lines.append("\t".join(_cell(full.get(c)) for c in cols))
    p = Path(path)
    p.parent.mkdir(parents=True, exist_ok=True)
    tmp = p.with_name(p.name + ".tmp")
    tmp.write_text("\n".join(lines) + "\n", encoding="utf-8-sig")
    os.replace(tmp, p)
    return len(rows)


def read(path) -> list:
    """답안지 → 줄 목록(칸 이름 → 글). 머리줄이 없거나 칸 수가 다르면 오류."""
    p = Path(path)
    if not p.exists():
        raise PilotError(f"답안지가 없음: {p}")
    head, out = None, []
    for n, line in enumerate(p.read_text(encoding="utf-8-sig").splitlines(), 1):
        if not line.strip() or line.startswith("#"):
            continue
        cells = line.split("\t")
        if head is None:
            head = [c.strip() for c in cells]
            if C_NO not in head or C_CHECK not in head or C_ANSWER not in head:
                raise PilotError(f"{p.name} {n}줄: 머리줄에 {C_NO}·{C_ANSWER}·{C_CHECK} 칸이 있어야 함")
            continue
        if len(cells) < len(head):                       # 끝의 빈칸을 지운 편집기
            cells += [""] * (len(head) - len(cells))
        if len(cells) != len(head):
            raise PilotError(f"{p.name} {n}줄: 칸 수 {len(cells)}가 머리줄 {len(head)}와 다름(칸 안에 탭을 넣지 마세요)")
        out.append({h: c.strip() for h, c in zip(head, cells)})
    if head is None:
        raise PilotError(f"{p.name}: 머리줄이 없음")
    return out


def answers(path, key_rows: dict, side_of=None) -> dict:
    """답안지를 표본과 맞춰 읽는다. key_rows: 번호 → 답안지에 쓴 줄(확인값 대조용), side_of: 번호 → guide·code(답 제한).
    돌려줌: 번호 → {answer, minutes, memo}. 답이 빈 줄은 answer None."""
    got = {}
    for r in read(path):
        no = r.get(C_NO, "")
        if no not in key_rows:
            raise PilotError(f"표본에 없는 번호: {no!r}")
        if no in got:
            raise PilotError(f"번호가 두 번 나옴: {no}")
        want = check_value(key_rows[no])
        if r.get(C_CHECK) != want or check_value({k: r.get(k, "") for k in key_rows[no]}) != want:
            raise PilotError(f"번호 {no}: 표본 칸이 바뀌었음(정답·분·메모 칸만 채움)")
        ans = r.get(C_ANSWER) or None
        if ans is not None and ans not in ANSWERS:
            raise PilotError(f"번호 {no}: 정답 {ans!r}은(는) 고를 수 있는 답이 아님({', '.join(ANSWERS)})")
        side = (side_of or {}).get(no)
        if ans is not None and ans in NOT_FOR_SIDE.get(side, ()):
            raise PilotError(f"번호 {no}: {'지침 규칙' if side == 'guide' else '코드 효과'}에는 '{ans}'을(를) 쓸 수 없음")
        mins = r.get(C_MIN) or ""
        if mins:
            try:
                mins = float(mins)
            except ValueError:
                raise PilotError(f"번호 {no}: 분 {mins!r}은(는) 숫자가 아님") from None
            if mins < 0 or mins != mins:
                raise PilotError(f"번호 {no}: 분은 0 이상")
        got[no] = {"answer": ans, "minutes": mins if mins != "" else None, "memo": r.get(C_MEMO) or ""}
    missing = sorted(set(key_rows) - set(got), key=_num)
    if missing:
        raise PilotError(f"답안지에서 빠진 번호: {', '.join(missing[:10])}{' 외' if len(missing) > 10 else ''}")
    return got


def _num(s):
    return (len(s), s)


__all__ = ["write", "read", "answers", "check_value", "C_NO", "C_ANSWER", "C_MIN", "C_MEMO", "C_CHECK", "A_UNSURE"]
