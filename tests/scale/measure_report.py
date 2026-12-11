"""보고서 규모 실측(설계도 §10.6, §18 M7). 사람·개발자용, 시험 묶음에 들지 않는다.

    python -X utf8 -m tests.scale.measure_report [판정 수=100000] [규칙군 수=2000] [내보낼 HTML 경로]

판정을 합성해(판정 유형·경고·제외 영역·반례·지침 인용·코드 경로 근거를 실제 기록 모양대로) 보고서 모형 조립 시간,
HTML 만들기 시간, 파일 크기, 덩어리 확인 시간, 가장 큰 규칙군 덩어리를 풀어 JSON으로 읽는 시간을 잰다.
브라우저가 처음 그리는 시간·펼치는 시간은 이 도구가 재지 않는다(브라우저 없음). 내보낸 HTML을 브라우저로 열어 잰다.
"""
from __future__ import annotations

import json
import random
import sys
import time
from pathlib import Path
from types import SimpleNamespace

from rulekit.engine import pipeline as pl
from rulekit.engine import verdict as vd
from rulekit.engine.stage3 import html as hm
from rulekit.engine.stage3.run import assemble, check_html, render

KINDS = [(vd.V_MATCH, 40), (vd.V_WIDE, 6), (vd.V_NARROW, 6), (vd.V_UNKNOWN, 12), (pl.V_UNIMPL, 8),
         (pl.V_CODE_ONLY, 8), (vd.V_ENTRY_NARROW, 4), (vd.V_VALUE_MISMATCH, 4), (pl.V_NOT_COMPARED, 6),
         (vd.V_UPPER_OK, 3), (vd.V_NO_EFFECT, 3)]
WARNINGS = ["폐쇄 세계 전제", "상태 이탈 순서 전제", "수동 상태 변경 경로 있음", vd.W_JOINT]
QUOTE = "소득인정액이 기준 중위소득 32% 이하인 가구로서 부양의무자 기준을 충족하는 경우에 한하여 생계급여를 지급한다."


def synth(n: int, n_fam: int, seed: int = 0):
    rnd = random.Random(seed)
    kinds = [k for k, w in KINDS for _ in range(w)]
    out, members, rules, groups = [], {}, {}, [{"outline": f"{i + 1}. 규칙군 {i + 1}", "effect": f"T:E{i % 97}@DECIDE",
                                                 "program": f"P{i % 13}", "rules": []} for i in range(n_fam)]
    for i in range(n):
        kind = rnd.choice(kinds)
        fn = f"T:E{i % 97}=V{i}@DECIDE" if kind != pl.V_CODE_ONLY else f"code:T:E{i % 97}=V{i}@DECIDE"
        o = {"function": fn, "verdict": kind, "subtypes": [], "warnings": [], "proof": "exact"}
        if kind == vd.V_MATCH and rnd.random() < 0.3:
            o["warnings"] = rnd.sample(WARNINGS, rnd.randint(1, 2))
        if kind == vd.V_MATCH and rnd.random() < 0.05:
            o["excluded"] = ["특칙 충돌"]
        if kind in (vd.V_WIDE, vd.V_NARROW):
            o["counterexamples"] = [{"what": kind, "entry": f"E{i}", "household": {
                "members": [{"rel": None, "values": {"T:AGE": 64 + i % 3, "T:INC": 1_000_000 + i}}], "house": {}, "atoms": {}}}]
            o["counterexample_ok"] = True
        if kind == vd.V_UNKNOWN:
            o["subtypes"] = ["미분류 조건 의존"]
            o["notes"] = [f"opaque: C:COL{i % 50}"]
        out.append(o)
        g, c = [], []
        if kind != pl.V_CODE_ONLY:
            gid = f"D1#{i}.r1"
            rules[gid] = SimpleNamespace(id=gid, kind="ELIGIBILITY", role="GRANT", data={
                "id": gid, "kind": "ELIGIBILITY", "role": "GRANT", "target": {"value": "SYSTEM"},
                "context": {"program": f"P{i % 13}", "stage": "DECIDE"},
                "evidence": {"doc": "D1", "page": 1 + i // 40, "fragment": f"D1/p{1 + i // 40:04d}.{i:06x}",
                             "seq": f"D1#{i}", "quote": QUOTE}})
            g.append(gid)
            groups[i % n_fam]["rules"].append(gid)
        if kind not in (pl.V_UNIMPL, pl.V_NOT_COMPARED):
            cid = f"code.{i}"
            rules[cid] = SimpleNamespace(id=cid, kind="ELIGIBILITY", role="GRANT", data={
                "id": cid, "entry": f"event:main:ui/S{i % 900}#btn.click", "context": {"program": f"P{i % 13}",
                                                                                     "stage": "DECIDE"}})
            c.append(cid)
        members[fn] = {"guide": g, "code": c}
    code_ev = {cid: [{"entry": r.data["entry"], "statement": f"sql:main:M{k % 400}.upd", "statement_at": f"main:m{k % 400}.xml:{k % 300}",
                      "steps": [{"node": r.data["entry"], "via": "handler", "at": f"main:ui/S{k % 900}.clx:12"},
                                {"node": f"java:main:Svc{k % 700}.run(1)", "via": "dao_call", "at": f"main:Svc{k % 700}.java:{k % 500}"}]}]
               for k, (cid, r) in enumerate(rules.items()) if cid.startswith("code.")}
    return out, members, rules, groups, code_ev


def main(n=100_000, n_fam=2000, out_path=None):
    t = time.perf_counter()
    out, members, rules, groups, code_ev = synth(n, n_fam)
    t_syn = time.perf_counter() - t
    t = time.perf_counter()
    model = assemble(out, members, rules, groups=groups, code_ev=code_ev, config={"title": f"규모 시험 {n:,}건"})
    t_model = time.perf_counter() - t
    t = time.perf_counter()
    text = render(model)
    t_render = time.perf_counter() - t
    size = len(text.encode("utf-8"))
    t = time.perf_counter()
    bad = check_html(model, text)
    t_check = time.perf_counter() - t
    big = max(model["families"], key=lambda f: f["total"] + f["shared"])
    blob = text.split(f'id="d-{big["id"]}">', 1)[1].split("</script>", 1)[0]
    t = time.perf_counter()
    recs = hm.unchunk(blob)
    t_open = time.perf_counter() - t
    first = text.index("<script type=\"application/octet-stream\"") if model["families"] else len(text)
    res = {"verdicts": n, "families": len(model["families"]), "synth_s": round(t_syn, 2), "model_s": round(t_model, 2),
           "render_s": round(t_render, 2), "check_s": round(t_check, 2), "bytes": size, "mb": round(size / 2**20, 1),
           "first_paint_bytes": first, "largest_family": {"id": big["id"], "records": len(recs),
                                                          "chunk_bytes": len(blob), "decode_s": round(t_open, 4)},
           "html_check": bad or "통과", "alerts": model["alerts"], "by_category": model["summary"]["by_category"]}
    if out_path:
        Path(out_path).write_text(text, encoding="utf-8")
        res["written"] = str(out_path)
    print(json.dumps(res, ensure_ascii=False, indent=1))
    return res


if __name__ == "__main__":
    a = sys.argv[1:]
    main(int(a[0]) if a else 100_000, int(a[1]) if len(a) > 1 else 2000, a[2] if len(a) > 2 else None)
