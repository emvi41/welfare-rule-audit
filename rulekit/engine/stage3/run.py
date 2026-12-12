"""3단계 실행(설계도 §10.2 3-0~3-10): 입력 → 판정 → 기록 → 규칙군 대응표 → 보고서 모형 → HTML.

입력(`stage3-1`) — 판정 묶음을 얻는 길 하나:
- `bundle`: 정렬이 끝난 IR 묶음(`ir-case-1`, `pairs`·`align` 포함)
- `align`: 정렬 층 입력(`align-1`). 정렬 기록의 묶음으로 판정하고 정의 비교(3-8)를 더한다(`align.finish`)
- `guide`(+ `code`): 지침 층 입력(`guide-1`, 1단계). `code`가 코드 층 입력(`code-1`, 2단계)이면 코드 규칙·상태 경로를
  만들어 지침 규칙과 한 묶음으로 잇고, `align`이 함께 오면 그 묶음을 정렬한 뒤 판정한다(1·2단계 → 3단계).
  `code`가 IR 조각({rules, terms?, pairs?, config?})이면 지침 층의 `bundle`로 잇는다.
선택: `groups`(1단계 규칙군, `guide`로 오면 그 결과를 씀), `contradictions`(지침 모순 후보 규칙 ID 쌍),
`reviews`(이전 실행의 사람 확인 기록, 판정 지문으로 이월 — `review`),
`gold`(정답표 [{function, verdict}] → 판정 유형별 정밀도·재현율), `config`: {title, subtitle, max_bytes}.

`build`는 보고서 모형, `render`는 HTML, `run`은 코퍼스 보고서층 결과(판정 줄 + 보고서 줄)를 낸다.
"""
from __future__ import annotations

import copy
from collections import Counter

from .. import pipeline as pl
from ..ir import IRError
from . import families as fm
from . import html as hm
from . import records as rc
from . import review as rv
from . import score as sc
from .base import C_MATCH, CATEGORIES, FORMAT, MODEL, Stage3Error

MAX_BYTES = 50 * 1024 * 1024
LIMITS = (
    "판정은 합성·대역 입력으로 시험한 엔진의 후보다. 실제 지침·코드에서의 정확도는 시범 운영(M11)에서 잰다.",
    "일치(경고)·일치(표본)·일치(제외 영역 있음)는 근사나 빠진 영역이 있어 일치로 세지 않는다(§10.4).",
    "미구현 후보는 찾아본 범위 안에서 짝이 없다는 뜻이다. 범위 밖 코드는 말하지 않는다.",
)
V_REPORT = "작성"
REPORT_ROW = "보고서"
V_CONTRADICTION = "모순 후보"


def _bundle(data: dict):
    """판정 묶음, 판정 뒤처리 함수, 1단계 규칙군·모순 후보, 장부 메모, 코드 경로 근거(규칙 ID → 경로)를 얻는다."""
    srcs = [k for k in ("bundle", "align", "guide") if data.get(k) is not None]
    if len(srcs) != 1 and not (srcs == ["align", "guide"]):
        raise Stage3Error(f"판정 묶음을 얻는 길은 bundle·align·guide(+code, +align) 중 하나: {srcs}")
    groups, contra, notes = data.get("groups"), data.get("contradictions"), []
    if data.get("guide") is not None:
        from .. import guidepath as gp
        res = gp.build(data["guide"])
        groups = res["groups"] if groups is None else groups
        contra = res["contradictions"] if contra is None else contra
        led = gp.ledger_entry(res)
        notes.append(f"지침 장부 {led['verdict']} {led['value']['닫힘']}")
        code = data.get("code") or {}
        if code.get("format") == "code-1":
            from .. import codeside
            cin = copy.deepcopy(code)
            cin["guide"] = [dict(r) for r in res["rules"]]
            if data.get("align") is not None:
                cin.pop("alignment", None)
            b, meas = codeside.build(cin, ledger=False)       # 장부는 판정·보고서에 쓰지 않는다(전체 규모 메모리)
            have = {t["id"] for t in b["terms"]}
            b["terms"] = sorted(b["terms"] + [t for t in res["terms"] if t["id"] not in have], key=lambda t: t["id"])
            if res["confirmed_groups"]:
                cfg = b.setdefault("config", {})
                cfg["confirmed_groups"] = sorted(set(cfg.get("confirmed_groups") or ()) | set(res["confirmed_groups"]))
            if data.get("align") is not None:
                b.pop("pairs", None)
                b.pop("align", None)
                ain = dict(data["align"], format="align-1", bundle=b)
                ain["points"] = list(ain.get("points") or ()) + list(meas["points"])
                return _aligned(ain) + (groups, contra, notes, meas["evidence"])
            return b, None, groups, contra, notes, meas["evidence"]
        return gp.bundle(res, code), None, groups, contra, notes, {}
    if data.get("align") is not None:
        return _aligned(data["align"]) + (groups, contra, notes, {})
    return data["bundle"], None, groups, contra, notes, {}


def _aligned(ain: dict):
    """정렬 층. 다시 쓴 묶음은 기록에서 떼어 돌려준다(판정이 읽은 뒤 놓을 수 있게). 뒤처리는 판정한 파이프라인을 받는다."""
    from .. import align
    rec = align.build(ain)
    bundle = rec.pop("bundle")
    return bundle, (lambda got, pipe: align.finish(rec, got, pipe))


def _contradictions(pairs, rules: dict) -> list:
    out = []
    for a, b in pairs or ():
        out.append({"function": f"지침:{a}↔{b}", "verdict": V_CONTRADICTION, "subtypes": [], "warnings": []})
    return out


def build(data: dict, on_rules=None) -> dict:
    """on_rules: 판정이 읽은 규칙 전체(규칙 ID → `Rule`)를 받는 함수(파일럿 모집단, M10). 판정·모형은 바꾸지 않는다."""
    if not isinstance(data, dict) or data.get("format") != FORMAT:
        raise Stage3Error(f"형식은 {FORMAT}")
    try:
        bundle, finish, groups, contra, notes, code_ev = _bundle(data)
        # 이 단계가 만든 묶음은 IR로 바꾸는 대로 비운다(사용자가 준 `bundle`은 그대로). 전체 규모 메모리, §20.30
        p = pl.Pipeline(pl.load(bundle, consume=bundle is not data.get("bundle")))
        del bundle
        out = p.run()
        members = dict(p.members())
    except IRError as e:
        raise Stage3Error(f"판정 묶음: {e}") from None
    if finish is not None:
        out = finish(out, p)
    rules = {r.id: r for r in p.b.rules}
    if on_rules is not None:
        on_rules(rules)
    return assemble(out, members, rules, groups=groups, contradictions=contra, notes=notes,
                    code_ev=code_ev, config=data.get("config"), gold=data.get("gold"), reviews=data.get("reviews"))


def assemble(out: list, members: dict, rules: dict, *, groups=None, contradictions=None, notes=(), code_ev=None,
             config=None, gold=None, reviews=None) -> dict:
    """판정 목록 → 보고서 모형(3-9 규칙군 대응표, 3-10 보고서). out: 판정(`pipeline` 출력 모양), members: 판정 이름 →
    {guide, code} 규칙 ID, rules: 규칙 ID → 규칙(`id`·`kind`·`role`·`data`). 판정을 다시 하지 않는다(규모 시험도 이 함수)."""
    cfg = config or {}
    members = dict(members)
    for a, b in contradictions or ():
        members[f"지침:{a}↔{b}"] = {"guide": [x for x in (a, b) if x in rules], "code": []}
    out = list(out) + _contradictions(contradictions, rules)
    recs = rc.make(out, members, rules, code_ev)
    revs = rv.attach(recs, members, rules, reviews)          # 3-10 판정 지문, 이전 사람 확인 이월
    rule_data = {k: r.data for k, r in rules.items() if isinstance(r.data, dict)}
    fams = fm.make(recs, groups, rule_data)
    by_fam = fm.members(recs, fams)
    cnt = Counter(r["category"] for r in recs)
    warn = Counter(w for r in recs for w in set(r.get("warnings") or ()))
    model = {"format": MODEL, "title": cfg.get("title") or "지침 대조 보고서", "subtitle": cfg.get("subtitle") or "",
             "summary": {"total": len(recs), "by_category": {c: cnt[c] for c in CATEGORIES if cnt[c]},
                         "match_counted": cnt[C_MATCH], "by_warning": dict(warn),
                         "by_proof": dict(Counter(r["proof"] for r in recs))},
             "coverage": fm.totals(fams), "families": fams, "records_by_family": by_fam, "records": recs,
             "notes": list(notes or ()), "limits": list(LIMITS) + list(cfg.get("limits") or ()), "alerts": [],
             "reviews": revs}
    if gold is not None:
        model["score"] = sc.score(recs, gold)
    return model


def render(model: dict, max_bytes: int | None = None) -> str:
    """HTML 한 개. 크기 상한(기본 50MB)을 넘으면 맨 위에 경고를 단다(§10.6, 분할은 사용자가 승인한 경우의 선택 기능)."""
    cap = MAX_BYTES if max_bytes is None else max_bytes
    text = hm.render(model)
    size = len(text.encode("utf-8"))
    if size > cap:
        msg = f"보고서 크기 {size:,}바이트가 상한 {cap:,}바이트를 넘음. 사업·규칙군별 분할은 사용자 승인 뒤 쓰는 선택 기능이다."
        model.setdefault("alerts", []).append(msg)
        text = hm.render(model)
    return text


def check_html(model: dict, text: str) -> list:
    """HTML이 모형을 빠짐없이 담았는지: 규칙군마다 덩어리가 있고, 푼 기록이 모형과 같고, 요약 수가 보인다."""
    import re
    bad = []
    blobs = dict(re.findall(r'<script type="application/octet-stream" id="d-([^"]+)">([^<]*)</script>', text))
    for f in model["families"]:
        if f["id"] not in blobs:
            bad.append(f"덩어리 없음: {f['id']}")
            continue
        recs = model["records_by_family"][f["id"]]
        if not hm.same_text(blobs[f["id"]], recs) and hm.unchunk(blobs[f["id"]]) != recs:   # 글자가 다를 때만 풀어 봄
            bad.append(f"덩어리 내용 다름: {f['id']}")
    for c, n in model["summary"]["by_category"].items():
        if f"<td>{hm._e(c)}</td><td class=\"n\">{n}</td>" not in text:
            bad.append(f"요약 수 없음: {c} {n}")
    if len(blobs) != len(model["families"]):
        bad.append("규칙군 밖 덩어리")
    return bad


def _row(r: dict) -> dict:
    d = {"function": r["function"], "verdict": r["verdict"], "value": {"보고서 판정": r["label"], "구분": r["category"]}}
    for k in ("subtypes", "warnings", "excluded", "notes", "counterexamples"):
        d[k] = list(r.get(k) or ())
    if "counterexample_ok" in r:
        d["counterexample_ok"] = r["counterexample_ok"]
    return d


def run(data):
    """코퍼스 보고서층: 판정마다 한 줄(보고서 판정 이름·구분) + 끝에 보고서 줄(구분별 수, 일치로 세는 수, HTML 확인)."""
    if isinstance(data, list):
        return [run(x) for x in data]
    model = build(data)
    text = render(model, (data.get("config") or {}).get("max_bytes"))
    rows = [_row(r) for r in model["records"]]
    bad = check_html(model, text)
    rows.append({"function": REPORT_ROW, "verdict": V_REPORT, "subtypes": [], "warnings": [],
                 "value": {"구분별": model["summary"]["by_category"], "일치로 셈": model["summary"]["match_counted"],
                           "HTML 확인": bad or "통과"}})
    return rows


__all__ = ["build", "assemble", "render", "run", "check_html", "MAX_BYTES", "V_REPORT", "REPORT_ROW", "V_CONTRADICTION"]
