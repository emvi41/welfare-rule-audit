"""합성 코퍼스 판정 유형별 정밀도·재현율(설계도 §13.3, §18 M7 완료 기준). 사람·개발자용.

    python -X utf8 -m tests.scale.score_corpus

판정을 내는 층(IR·코드·지침·정렬·끝까지)의 정답이 있는 사례마다 엔진을 돌리고, 사례·층·변형을 붙인 판정 이름으로
정답표와 맞춰 `stage3.score`로 센다. 연결(`code-link-1`)·DB층·장부 줄처럼 판정이 아닌 결과는 세지 않는다.
이 값은 정답과 같아지도록 만든 합성 사례에서 잰 것이다. 실제 지침·코드의 정확도는 시범 운영(M11)에서 사람이 만든
독립 정답표로 잰다(§13.4).
"""
from __future__ import annotations

import json
from pathlib import Path

from rulekit.engine import corpus_runner as cr
from rulekit.engine.stage3 import score

CASES = Path(__file__).resolve().parent.parent / "corpus" / "cases"
LAYERS = ("ir", "code", "guideline", "align", "e2e")
NOT_VERDICT_FORMATS = ("code-link-1",)
NOT_VERDICT_ROWS = ("지침 장부",)


def _variants(exp):
    if isinstance(exp, dict):
        return [[exp]]
    if exp and isinstance(exp[0], list):
        return exp
    return [exp]


def collect() -> tuple[list, list]:
    """(엔진 판정, 정답) 목록. 이름은 `사례/층/변형/판정 이름`."""
    pred, gold = [], []
    for p in sorted(CASES.glob("*.json")):
        d = json.loads(p.read_text(encoding="utf-8"))
        for layer in LAYERS:
            s = d["layers"].get(layer)
            if not s or not s.get("input") or s.get("expect") is None:
                continue
            ins = s["input"] if isinstance(s["input"], list) else [s["input"]]
            exps = _variants(s["expect"])
            if len(ins) != len(exps):
                raise ValueError(f"사례 {d['id']} {layer}: 입력 {len(ins)}개, 정답 {len(exps)}개")
            for vi, (i, ex) in enumerate(zip(ins, exps)):
                if i.get("format") in NOT_VERDICT_FORMATS:
                    continue
                got = cr.run(layer, i)
                got = got if isinstance(got, list) else [got]
                pre = f"{d['id']}/{layer}/{vi}/"
                names = {g["function"]: g["verdict"] for g in got
                         if isinstance(g, dict) and g.get("function") and g["function"] not in NOT_VERDICT_ROWS}
                for n, v in names.items():
                    pred.append({"function": pre + n, "verdict": v})
                for e in ex:
                    fn = e.get("function")
                    if fn in NOT_VERDICT_ROWS:
                        continue
                    if fn is None:                         # 판정 하나인 사례는 이름 없이 적었다
                        fn = next(iter(names)) if len(names) == 1 else "(이름 없음)"
                    gold.append({"function": pre + fn, "verdict": e["verdict"]})
    return pred, gold


def main():
    pred, gold = collect()
    s = score.score(pred, gold)
    print(f"정답과 같은 판정 {s['agree']}/{s['total']}, 정답에만 {len(s['missing'])}, 엔진에만 {len(s['extra'])}")
    print("판정 유형\t참 양성\t거짓 양성\t거짓 음성\t정밀도\t재현율")
    for k, v in s["by_kind"].items():
        print(f"{k}\t{v['tp']}\t{v['fp']}\t{v['fn']}\t{v['precision']}\t{v['recall']}")
    for c in s["confusion"]:
        print(f"혼동: 정답 {c['gold']} → 엔진 {c['engine']} {c['n']}건")
    return s


if __name__ == "__main__":
    main()
