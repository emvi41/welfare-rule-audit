"""보고서 HTML(설계도 §10.6): 외부 파일·CDN 없는 HTML 한 개.

- 처음 그리는 것: 요약(판정 구분별 수, 일치로 세는 수, 경고·증명/표본 수, 양방향 덮인 비율)과 규칙군 표
- 판정 기록: 규칙군마다 JSON을 zlib(deflate)로 압축해 base64 덩어리로 넣고, 규칙군을 펼칠 때 브라우저의
  `DecompressionStream("deflate")`로 풀어 그린다(한 번에 그리는 줄 수 상한, "더 보기")
- 글자는 모두 이스케이프한다(서버 쪽 `html.escape`, 브라우저 쪽 `textContent`). 같은 모형이면 같은 바이트다.
"""
from __future__ import annotations

import base64
import html as _h
import json
import zlib

from .base import C_MATCH, C_MISMATCH, C_CANDIDATE, C_UNIMPL, C_UNKNOWN, CATEGORIES

PAGE_ROWS = 200

_TONE = {C_MISMATCH: "bad", C_CANDIDATE: "warn", C_UNIMPL: "warn", C_UNKNOWN: "mute", C_MATCH: "good"}

_CSS = """
body{font-family:system-ui,'Malgun Gothic',sans-serif;margin:0;color:#1d2330;background:#f6f7f9}
header{background:#1f2a44;color:#fff;padding:14px 22px}header h1{margin:0;font-size:20px}
header p{margin:4px 0 0;font-size:13px;opacity:.85}main{padding:16px 22px;max-width:1400px}
section{background:#fff;border:1px solid #dde1e8;border-radius:8px;padding:14px 16px;margin-bottom:14px}
h2{font-size:16px;margin:0 0 10px}table{border-collapse:collapse;width:100%;font-size:13px}
th,td{border-bottom:1px solid #e8ebf0;padding:5px 7px;text-align:left;vertical-align:top}
th{background:#f0f2f6;font-weight:600}td.n{text-align:right;font-variant-numeric:tabular-nums}
.bar{display:inline-block;height:10px;background:#8da2c7;vertical-align:middle;border-radius:2px}
.bad .bar,.bar.bad{background:#d0564b}.warn .bar,.bar.warn{background:#e0a33a}.good .bar,.bar.good{background:#4c9a6a}
.mute .bar,.bar.mute{background:#9aa0aa}.tag{display:inline-block;padding:1px 6px;border-radius:9px;font-size:12px;
background:#eef1f6;margin:1px 2px}.tag.bad{background:#fbe3e0}.tag.warn{background:#fdf0d8}.tag.good{background:#e2f2e8}
tr.fam{cursor:pointer}tr.fam:hover{background:#f7f9fc}.note{font-size:12px;color:#5a6272}
.alert{background:#fff4e5;border:1px solid #f0c58a;padding:8px 12px;border-radius:6px;margin-bottom:10px;font-size:13px}
pre{white-space:pre-wrap;font-size:12px;background:#f7f8fa;padding:6px;border-radius:4px;margin:4px 0}
button{font-size:12px;margin:6px 4px 0 0}select{font-size:12px}
"""

_JS = r"""
(function(){
var PAGE=%d;
function el(t,c,x){var e=document.createElement(t);if(c)e.className=c;if(x!==undefined)e.textContent=x;return e;}
async function load(id){
  var s=document.getElementById('d-'+id);if(!s)return [];
  var b=atob(s.textContent.trim());var u=new Uint8Array(b.length);for(var i=0;i<b.length;i++)u[i]=b.charCodeAt(i);
  if(typeof DecompressionStream==='undefined')throw new Error('이 브라우저는 압축 풀기(DecompressionStream)를 지원하지 않습니다');
  var st=new Blob([u]).stream().pipeThrough(new DecompressionStream('deflate'));
  return JSON.parse(await new Response(st).text());
}
function txt(v){return typeof v==='string'?v:JSON.stringify(v,null,1);}
function detail(r){
  var d=el('div');
  var kv=[['판정',r.verdict],['구분',r.category],['증명/표본',r.proof]];
  ['subtypes','warnings','excluded','notes'].forEach(function(k){if(r[k])kv.push([{subtypes:'하위 유형',warnings:'경고',excluded:'제외 영역',notes:'근거 메모'}[k],r[k].join(' / ')]);});
  var t=el('table');kv.forEach(function(p){var tr=el('tr');tr.appendChild(el('th',null,p[0]));tr.appendChild(el('td',null,txt(p[1])));t.appendChild(tr);});d.appendChild(t);
  (r.guide||[]).forEach(function(g){d.appendChild(el('div','note','지침 '+g.rule+(g.doc?' · '+g.doc:'')+(g.page?' · '+g.page+'쪽':'')));if(g.quote)d.appendChild(el('pre',null,g.quote));});
  (r.code||[]).forEach(function(c){d.appendChild(el('div','note','코드 '+c.rule+' · 진입점 '+c.entry+(c.context?' · '+txt(c.context):'')));
    (Array.isArray(c.evidence)?c.evidence:(c.evidence?[c.evidence]:[])).forEach(function(v){
      if(v&&v.steps){d.appendChild(el('pre',null,v.steps.map(function(s){return s.at+'  '+s.via+'  '+s.node;}).concat([(v.statement_at||'')+'  '+v.statement]).join('\n')));}
      else d.appendChild(el('pre',null,txt(v)));});});
  if(r.counterexamples){d.appendChild(el('div','note','반례(구체 가구)'+(r.counterexample_ok===false?' · 재평가 실패':'')));r.counterexamples.forEach(function(x){d.appendChild(el('pre',null,txt(x)));});}
  if(r.entries)d.appendChild(el('pre',null,'진입점 판정 '+txt(r.entries)));
  if(r.review)d.appendChild(el('div','note','사람 확인: '+r.review.decision+' · '+(r.review.by||'')+' · '+(r.review.at||'')+(r.review.note?' · '+r.review.note:'')));
  if(r.review_stale)d.appendChild(el('div','note','이전 확인('+(r.review_stale.decision||'')+', 그때 판정 '+(r.review_stale.old_verdict||'')+')은 판정이나 근거가 바뀌어 다시 확인해야 함'));
  return d;
}
function draw(box,recs,cat,n,fid){
  box.textContent='';var shown=recs.filter(function(r){return !cat||r.category===cat;});
  var t=el('table');var h=el('tr');['판정 이름','보고서 판정','구분','경고'].forEach(function(x){h.appendChild(el('th',null,x));});t.appendChild(h);
  shown.slice(0,n).forEach(function(r){
    var tr=el('tr','fam');[r['function'],r.label,r.category+(r.family!==fid?' · '+r.family+'에서 셈':''),(r.warnings||[]).join(', ')].forEach(function(x){tr.appendChild(el('td',null,x));});
    var dt=el('tr');dt.style.display='none';var td=el('td');td.colSpan=4;dt.appendChild(td);
    tr.onclick=function(){if(!td.firstChild)td.appendChild(detail(r));dt.style.display=dt.style.display==='none'?'':'none';};
    t.appendChild(tr);t.appendChild(dt);});
  box.appendChild(t);
  if(shown.length>n){var b=el('button',null,'더 보기 ('+n+' / '+shown.length+')');b.onclick=function(){draw(box,recs,cat,n+PAGE,fid);};box.appendChild(b);}
}
document.querySelectorAll('tr.fam[data-f]').forEach(function(tr){
  tr.addEventListener('click',async function(){
    var nx=tr.nextElementSibling;if(nx&&nx.classList.contains('open')){nx.remove();return;}
    var row=el('tr','open');var td=el('td');td.colSpan=tr.children.length;row.appendChild(td);tr.after(row);
    td.textContent='푸는 중…';
    try{var recs=await load(tr.dataset.f);td.textContent='';
      var cats={};recs.forEach(function(r){cats[r.category]=(cats[r.category]||0)+1;});
      var sel=el('select');sel.appendChild(el('option',null,'전체 ('+recs.length+')'));sel.options[0].value='';
      Object.keys(cats).forEach(function(c){var o=el('option',null,c+' ('+cats[c]+')');o.value=c;sel.appendChild(o);});
      var box=el('div');sel.onchange=function(){draw(box,recs,sel.value,PAGE,tr.dataset.f);};td.appendChild(sel);td.appendChild(box);draw(box,recs,'',PAGE,tr.dataset.f);
    }catch(e){td.textContent='판정을 풀지 못함: '+e.message;}
  });
});
})();
"""


def _e(x) -> str:
    return _h.escape("" if x is None else str(x), quote=True)


def _pct(r) -> str:
    return "—" if r is None else f"{r * 100:.1f}%"


def _pieces(records: list):
    """기록 목록의 JSON(정렬 열쇠, 빈칸 없음)을 기록 하나씩 낸다. 이어 붙이면 목록 전체를 한 번에 인코딩한 것과 같다."""
    yield b"["
    for i, r in enumerate(records):
        if i:
            yield b","
        yield json.dumps(r, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode("utf-8")
    yield b"]"


def chunk(records: list) -> str:
    """규칙군 덩어리: JSON → zlib(9) → base64. 기록 하나씩 흘려 압축한다(메모리는 기록 하나 크기, §20.30)."""
    z = zlib.compressobj(9)
    out = [z.compress(b) for b in _pieces(records)]
    out.append(z.flush())
    return base64.b64encode(b"".join(out)).decode("ascii")


def unchunk(text: str) -> list:
    return json.loads(zlib.decompress(base64.b64decode(text)).decode("utf-8"))


def _inflated(raw: bytes, step: int = 1 << 16, cap: int = 1 << 20):
    d = zlib.decompressobj()
    for k in range(0, len(raw), step):
        buf = raw[k:k + step]
        while buf:
            yield d.decompress(buf, cap)
            buf = d.unconsumed_tail
    yield d.flush()
    if not d.eof or d.unused_data:
        raise zlib.error("덩어리 끝이 맞지 않음")


def same_text(text: str, records: list) -> bool:
    """덩어리를 푼 JSON 글자가 기록 목록의 JSON(`chunk`와 같은 인코딩)과 바이트로 같은지, 둘 다 흘려 대조한다.
    같으면 푼 내용도 같다. 다르면 거짓(인코딩만 다른 같은 내용일 수 있으니 부르는 쪽이 풀어서 다시 본다)."""
    try:
        got = _inflated(base64.b64decode(text, validate=True))
        have = memoryview(b"")
        for piece in _pieces(records):
            want = memoryview(piece)
            while len(want):
                if not len(have):
                    have = memoryview(next(got))
                    continue
                n = min(len(have), len(want))
                if have[:n] != want[:n]:
                    return False
                have, want = have[n:], want[n:]
        return not len(have) and not any(len(x) for x in got)
    except (ValueError, zlib.error, StopIteration):
        return False


def _summary(m: dict) -> str:
    s = m["summary"]
    total = max(s["total"], 1)
    rows = []
    for c in CATEGORIES:
        n = s["by_category"].get(c, 0)
        if not n:
            continue
        w = max(1, round(300 * n / total))
        rows.append(f'<tr class="{_TONE.get(c, "")}"><td>{_e(c)}</td><td class="n">{n}</td>'
                    f'<td><span class="bar" style="width:{w}px"></span></td></tr>')
    cov = m["coverage"]
    warn = "".join(f'<span class="tag warn">{_e(k)} {v}</span>' for k, v in sorted(s["by_warning"].items()))
    return (f'<section><h2>요약</h2><table><tr><th>구분</th><th>수</th><th></th></tr>{"".join(rows)}</table>'
            f'<p class="note">판정 {s["total"]}건. 일치로 세는 것은 경고·제외 영역·표본이 없는 증명 일치 {s["match_counted"]}건뿐이다'
            f'(§10.4). 증명 {s["by_proof"].get("exact", 0)} · 표본 {s["by_proof"].get("sampled", 0)}.</p>'
            f'<p class="note">지침 → 코드 덮인 비율 {_pct(cov["guide_rate"])} ({cov["guide_covered"]}/{cov["guide_functions"]}), '
            f'코드 → 지침 덮인 비율 {_pct(cov["code_rate"])} ({cov["code_covered"]}/{cov["code_functions"]}).</p>'
            + (f'<p>경고: {warn}</p>' if warn else "") + "</section>")


def _families(m: dict) -> str:
    rows = []
    for f in m["families"]:
        tags = "".join(f'<span class="tag {_TONE.get(c, "")}">{_e(c)} {n}</span>' for c, n in f["by_category"].items())
        if f.get("shared"):
            tags += f'<span class="tag">다른 규칙군에서 셈 {f["shared"]}</span>'
        rows.append(f'<tr class="fam" data-f="{_e(f["id"])}"><td>{_e(f["name"])}</td><td>{_e(f["effect"])}</td>'
                    f'<td>{_e(f["program"])}</td><td class="n">{f["total"]}</td><td>{tags}</td>'
                    f'<td class="n">{_pct(f["guide_rate"])}</td><td class="n">{_pct(f["code_rate"])}</td></tr>')
    return ('<section><h2>규칙군 대응표</h2><p class="note">줄을 누르면 그 규칙군의 판정을 펼친다. 판정 줄을 누르면 근거'
            '(지침 인용·코드 진입점·반례)를 본다.</p><table><tr><th>규칙군</th><th>효과@단계</th><th>사업</th>'
            '<th>판정</th><th>구분</th><th>지침→코드</th><th>코드→지침</th></tr>' + "".join(rows) + "</table></section>")


def _score(m: dict) -> str:
    sc = m.get("score")
    if not sc:
        return ""
    rows = "".join(f'<tr><td>{_e(k)}</td><td class="n">{v["tp"]}</td><td class="n">{v["fp"]}</td><td class="n">{v["fn"]}</td>'
                   f'<td class="n">{_pct(v["precision"])}</td><td class="n">{_pct(v["recall"])}</td></tr>'
                   for k, v in sc["by_kind"].items())
    return (f'<section><h2>정답표 대조</h2><p class="note">정답과 같은 판정 {sc["agree"]}/{sc["total"]}. '
            f'정답에만 있음 {len(sc["missing"])} · 엔진에만 있음 {len(sc["extra"])}.</p><table><tr><th>판정 유형</th>'
            '<th>참 양성</th><th>거짓 양성</th><th>거짓 음성</th><th>정밀도</th><th>재현율</th></tr>' + rows + "</table></section>")


def _reviews(m: dict) -> str:
    rv = m.get("reviews") or {}
    if not (rv.get("carried") or rv.get("stale") or rv.get("orphaned")):
        return ""
    return (f'<section><h2>사람 확인</h2><p class="note">이전 확인을 이어받은 판정 {rv["carried"]} · 판정이 바뀌어 다시 '
            f'확인할 판정 {rv["stale"]} · 확인 대기 {rv["pending"]} · 판정이 없어진 확인 {len(rv.get("orphaned") or ())}'
            '</p></section>')


def _notes(m: dict) -> str:
    items = "".join(f"<li>{_e(x)}</li>" for x in m.get("notes") or ())
    return f'<section><h2>입력 기록</h2><ul class="note">{items}</ul></section>' if items else ""


def _limits(m: dict) -> str:
    items = "".join(f"<li>{_e(x)}</li>" for x in m.get("limits") or ())
    return f'<section><h2>이 보고서가 말하지 않는 것</h2><ul class="note">{items}</ul></section>' if items else ""


def render(model: dict, alerts=()) -> str:
    data = "".join(f'<script type="application/octet-stream" id="d-{_e(f["id"])}">{chunk(model["records_by_family"][f["id"]])}'
                   f"</script>" for f in model["families"])
    alert = "".join(f'<div class="alert">{_e(a)}</div>' for a in list(model.get("alerts") or ()) + list(alerts))
    return ('<!DOCTYPE html><html lang="ko"><head><meta charset="utf-8"><meta name="viewport" '
            'content="width=device-width,initial-scale=1">'
            f'<title>{_e(model["title"])}</title><style>{_CSS}</style></head><body>'
            f'<header><h1>{_e(model["title"])}</h1><p>판정은 엔진이 낸 후보다. 확정은 사람이 한다. '
            f'{_e(model.get("subtitle") or "")}</p></header><main>{alert}{_summary(model)}{_families(model)}'
            f'{_score(model)}{_reviews(model)}{_notes(model)}{_limits(model)}</main>{data}<script>{_JS % PAGE_ROWS}</script></body></html>')


__all__ = ["render", "chunk", "unchunk", "same_text", "PAGE_ROWS"]
