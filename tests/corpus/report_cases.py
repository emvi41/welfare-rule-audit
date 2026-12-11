"""보고서층 사례(설계도 §13.2, 층 `report`, 단계 M7)의 입력과 정답을 만드는 원본.

입력은 `rulekit.engine.stage3`의 `stage3-1`: 같은 사례 IR층의 묶음(`ir_cases.build`)을 그대로 넣는다. 이 층은 판정이
보고서에 어떻게 보이고 어떻게 세어지는지를 본다(§10.4): 제외 영역이 있는 판정은 "제외 영역 밖에서 ○○"이고, 경고가 붙은
일치는 경고 없는 일치와 따로 세며, 일치로 세는 것은 경고·제외 영역·표본이 없는 증명 일치뿐이다. 끝 줄은 보고서 자체
(구분별 수, 일치로 세는 수, HTML이 모든 판정을 담았는지)다. 정답은 사례 문장에서 정했다(엔진 출력을 옮겨 적지 않음).
고친 뒤에는 `python3 -m tests.corpus.report_cases`로 사례 JSON을 다시 쓴다.
"""
from __future__ import annotations

import json
from pathlib import Path

from tests.corpus import ir_cases as irc

HERE = Path(__file__).resolve().parent
CASES = HERE / "cases"
CASE_FNS: dict = {}

W_CLOSED = "폐쇄 세계 전제"
W_ORDER = "상태 이탈 순서 전제"
W_MANUAL = "수동 상태 변경 경로 있음"


def case(n):
    def deco(fn):
        CASE_FNS[n] = fn
        return fn
    return deco


def _input(bundle):
    return {"format": "stage3-1", "bundle": bundle, "config": {"title": "보고서층 사례"}}


def _row(fn, verdict, shown, category, **kw):
    d = {"function": fn, "verdict": verdict, "value": {"보고서 판정": shown, "구분": category}}
    d.update(kw)
    return d


def _report(counts, counted=0):
    return {"function": "보고서", "verdict": "작성", "value": {"구분별": counts, "일치로 셈": counted, "HTML 확인": "통과"}}


@case(40)
def c40():
    # 특칙 충돌 영역을 뺀 일치는 부분 판정이다: "제외 영역 밖에서 일치"로 보이고 일치로 세지 않는다
    inp, _ = irc.build(40)
    exp = [_row("T:PAY=Y@DECIDE", "일치", "제외 영역 밖에서 일치", "일치(제외 영역 있음)", excluded=["특칙 충돌"]),
           _report({"일치(제외 영역 있음)": 1})]
    return _input(inp), exp


@case(117)
def c117():
    # 상태 이탈 순서 전제에 기댄 일치: 경고가 보이고 경고 붙은 일치로 따로 센다
    inp, _ = irc.build(117)
    exp = [_row("T:PAY=Y@PAY", "일치", "일치", "일치(경고)", warnings=[W_ORDER, W_CLOSED]),
           _report({"일치(경고)": 1})]
    return _input(inp), exp


@case(119)
def c119():
    # 수동 이탈: 지급은 경고 붙은 일치, 중지 화면은 자기 효과(코드 단독)로 따로. 변형(60세)은 넓음 확정(반례 있음)
    inps, _ = irc.build(119)
    base = [_row("T:PAY=Y@PAY", "일치", "일치", "일치(경고)", warnings=[W_MANUAL, W_CLOSED]),
            _row("code:T:STAT=09@SUSPEND", "코드 단독", "코드 단독", "코드 단독"),
            _report({"일치(경고)": 1, "코드 단독": 1})]
    wide = [_row("T:PAY=Y@PAY", "넓음", "넓음", "불일치", warnings=[W_MANUAL, W_CLOSED],
                 counterexample={"what": "넓음", "entry": "E1"}),
            _row("code:T:STAT=09@SUSPEND", "코드 단독", "코드 단독", "코드 단독"),
            _report({"불일치": 1, "코드 단독": 1})]
    return [_input(x) for x in inps], [base, wide]


def build(n):
    return CASE_FNS[n]()


def write():
    changed = []
    for n in sorted(CASE_FNS):
        p = CASES / f"{n:03d}.json"
        d = json.loads(p.read_text(encoding="utf-8"))
        inp, exp = build(n)
        lay = d["layers"]["report"]
        if lay.get("input") != inp or lay.get("expect") != exp:
            lay["input"], lay["expect"] = inp, exp
            p.write_text(json.dumps(d, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
            changed.append(n)
    return changed


if __name__ == "__main__":
    print("다시 쓴 사례:", write())
