"""값 흐름: `#{키}` → Map.put → 호출 인자 → 화면 요청 열, 자바 식 값과 형식(§9.5)."""
from __future__ import annotations

import re
import xml.etree.ElementTree as ET

from ... import codeatoms as ca
from ..e2e import Guards, Unsupported
from ..ir import TRUE, canon_json, cond_to_json

from .base import Trail, Val, _NoVal, _ReadVal, _fill, _lit, _local, _lower


class ValuesMixin:
    """값 흐름: `#{키}` → Map.put → 호출 인자 → 화면 요청 열, 자바 식 값과 형식(§9.5). `CodeSide`가 상속한다."""

    # ---------------------------------------------------------------- 값 흐름(§9.5)
    def _map_arg(self, node_id, line, callee_name):
        """node_id 함수의 line 줄에서 callee_name을 부르는 호출의 인자 글자 목록."""
        src, fn = self.fn_of(node_id)
        for n in ca._walk(fn):
            if n.type not in ("method_invocation", "call_expression") or not src.holds(n, line):
                continue
            nm = n.child_by_field_name("name") or n.child_by_field_name("function")
            if nm is None or src.text(nm).split(".")[-1] != callee_name:
                continue
            al = n.child_by_field_name("arguments")
            return [src.text(c) for c in (al.named_children if al is not None else []) if c.type != "comment"]
        return None

    def _params(self, node_id):
        src, fn = self.fn_of(node_id)
        ps = fn.child_by_field_name("parameters")
        out = []
        for p in (ps.named_children if ps is not None else []):
            nm = p.child_by_field_name("name")
            if nm is not None:
                out.append(src.text(nm))
        return out

    def value(self, trail: Trail, key: str) -> Val:
        """`#{key}`의 값: 자바 호출자들의 put → 화면 요청 데이터 → 미상."""
        hops = trail.hops
        # DAO 호출 메서드에서 Map 인자 이름
        last = hops[-1]
        callee, sid_pos = self._dao_method_name(last)
        args = self._map_arg(last.src, last.line, callee) if callee else None
        rest = [a for i, a in enumerate(args or []) if i != sid_pos]
        var = rest[0].strip() if len(rest) == 1 else None
        i = len(hops) - 1
        node, line = last.src, last.line
        while var is not None and node.startswith("java:"):
            if not re.fullmatch(r"[A-Za-z_$][\w$]*", var):
                return Val("unknown", reason=f"Map 인자 식 {var}")
            v = self._put_value(node, line, var, key)
            if v is not None:
                return v
            # 호출자로: 이 메서드의 형식 매개변수 위치 → 호출 지점 인자
            ps = self._params(node)
            if var not in ps:
                return Val("unknown", reason=f"Map {var}의 출처가 매개변수가 아님({node})")
            pos = ps.index(var)
            j = i - 1
            while j >= 0 and hops[j].dst != node:
                j -= 1
            if j < 0:
                break
            h = hops[j]
            if h.via in ("mapping",):
                return self._request_value(trail, key)
            if h.via not in ("call", "override", "mapper_interface"):
                break
            if h.via == "override":
                node, i = h.src, j
                continue
            cargs = self._map_arg(h.src, h.line, re.sub(r"\(.*\)$", "", node).split(".")[-1])
            if not cargs or pos >= len(cargs):
                return Val("unknown", reason=f"호출 인자 위치({h.src}:{h.line})")
            var, node, line, i = cargs[pos].strip(), h.src, h.line, j
        if node.startswith("java:") or var is None:
            return Val("unknown", reason=f"#{{{key}}}의 출처 미상")
        return self._request_value(trail, key)

    def _dao_method_name(self, hop):
        src, fn = self.fn_of(hop.src)
        sid = hop.dst.split(":", 2)[2]
        for n in ca._walk(fn):
            if n.type == "method_invocation" and src.holds(n, hop.line):
                al = n.child_by_field_name("arguments")
                kids = [c for c in (al.named_children if al is not None else []) if c.type != "comment"]
                for i, c in enumerate(kids):
                    if c.type == "string_literal" and ca._strip_quotes(src.text(c)) == sid:
                        return src.text(n.child_by_field_name("name")), i
        return None, None

    def _put_value(self, node, line, var, key):
        """메서드 node에서 line 앞의 `var.put("key", 식)`. 없으면 None, 하나이고 지배하면 그 값, 그 밖은 미상."""
        src, fn = self.fn_of(node)
        g = Guards(src, fn, self.gloss, self.profile)
        puts = []
        for n in ca._walk(fn):
            if n.type != "method_invocation":
                continue
            obj, nm = n.child_by_field_name("object"), n.child_by_field_name("name")
            if obj is None or src.text(obj) != var or src.text(nm) not in self._putters():
                continue
            al = n.child_by_field_name("arguments")
            a = [c for c in (al.named_children if al is not None else []) if c.type != "comment"]
            if len(a) == 2 and a[0].type in ("string_literal",) and ca._strip_quotes(src.text(a[0])) == key:
                if src.span(n)[0] < line:
                    puts.append((n, a[1]))
        if not puts:
            return None
        if len(puts) > 1:
            return Val("unknown", reason=f"{var}.put(\"{key}\") 여러 곳(조건부 값)")
        n, e = puts[0]
        try:
            pre = g.at(src.span(n)[0])
            here = g.at(line)
        except Unsupported as x:
            return Val("unknown", reason=str(x))
        if canon_json(cond_to_json(pre)) != canon_json(cond_to_json(here)) and pre != TRUE:
            return Val("unknown", reason=f"{var}.put(\"{key}\")이 호출을 지배하지 않음(조건부 값)")
        g.node = node
        try:
            return self._jval(g, e, 0)
        except _NoVal as x:
            return Val("unknown", reason=str(x))

    def _putters(self):
        return set(self.profile.get("map_putters") or ("put",))

    # ---- 자바 식 → 값
    def _java(self) -> dict:
        return self.plat.get("java-spring") or {}

    def _jtype(self, g: Guards, n, depth=0):
        """'int' | 'real' | None(모름)."""
        if depth > 12 or n is None:
            return None
        src = g.src
        t = n.type
        if t in ("decimal_integer_literal",):
            return "int"
        if t in ("decimal_floating_point_literal",):
            return "real"
        if t == "parenthesized_expression":
            return self._jtype(g, n.named_children[0], depth + 1)
        if t == "cast_expression":
            ty = src.text(n.child_by_field_name("type"))
            return "int" if ty in ("int", "long", "short", "byte") else ("real" if ty in ("double", "float") else None)
        if t == "identifier":
            decl = self._decl_type(g, src.text(n))
            if decl in ("int", "long", "short", "byte", "Integer", "Long"):
                return "int"
            if decl in ("double", "float", "Double", "Float", "BigDecimal"):
                return "real"
            v = g.env.get(src.text(n))
            return self._jtype(g, v, depth + 1) if v is not None else None
        if t == "method_invocation":
            callee, _ = g._callee(n)
            j = self._java()
            if callee in (j.get("integral_calls") or ()):
                return "int"
            if callee in (j.get("real_calls") or ()):
                return "real"
            fn = (j.get("numeric_calls") or {}).get(callee)
            if fn and fn.get("type"):
                return fn["type"]
            return None
        if t == "binary_expression":
            a = self._jtype(g, n.child_by_field_name("left"), depth + 1)
            b = self._jtype(g, n.child_by_field_name("right"), depth + 1)
            if a is None or b is None:
                return None
            return "int" if a == b == "int" else "real"
        return None

    def _decl_type(self, g: Guards, name):
        src = g.src
        for n in ca._walk(g.fn):
            if n.type in ("local_variable_declaration", "formal_parameter"):
                ty = n.child_by_field_name("type")
                for d in n.named_children:
                    nm = d.child_by_field_name("name") if d.type == "variable_declarator" else (
                        n.child_by_field_name("name") if n.type == "formal_parameter" else None)
                    if nm is not None and src.text(nm) == name and ty is not None:
                        return src.text(ty)
        return None

    def _jval(self, g: Guards, n, depth) -> Val:
        try:
            e = self._jexpr(g, n, depth)
        except _ReadVal as x:
            return Val("read", x.atom)
        if isinstance(e, (int, float, str)) and not (isinstance(e, str) and e.startswith("T:")):
            return _lit(e)
        return Val("expr", e)

    def _jexpr(self, g: Guards, n, depth):
        """자바 식 → 산식 인자(수, 글자 상수, 용어 ID, 산식). 못 풀면 _NoVal."""
        if depth > 16 or n is None:
            raise _NoVal("식 깊이")
        src = g.src
        t = n.type
        v, ok = g._lit(n)
        if ok:
            return v
        if t == "parenthesized_expression":
            return self._jexpr(g, n.named_children[0], depth + 1)
        if t == "cast_expression":
            ty = src.text(n.child_by_field_name("type"))
            inner = self._jexpr(g, n.child_by_field_name("value"), depth + 1)
            if ty in ("int", "long", "short", "byte"):
                return {"op": "trunc", "args": [inner, 0]}
            if ty in ("double", "float"):
                return inner
            raise _NoVal(f"형 변환 {ty}")
        if t == "identifier":
            nm = g.name_of(n)
            if nm is not None:
                return self._term_ref(nm)
            val = g.env.get(src.text(n))
            if val is not None:
                return self._jexpr(g, val, depth + 1)
            raise _NoVal(f"변수 {src.text(n)}의 값 미상")
        if t == "method_invocation":
            nm = g.name_of(n)
            if nm is not None:
                return self._term_ref(nm)
            rd = self._dao_read(g, n)
            if rd is not None:
                raise _ReadVal(rd)
            callee, args = g._callee(n)
            spec = (self._java().get("numeric_calls") or {}).get(callee)
            if spec is None:
                raise _NoVal(f"호출 {callee}의 값 미상")
            vals = [self._jexpr(g, a, depth + 1) for a in args]
            return _fill(spec["expr"], vals)
        if t == "binary_expression":
            op = src.text(n.child_by_field_name("operator"))
            a = self._jexpr(g, n.child_by_field_name("left"), depth + 1)
            b = self._jexpr(g, n.child_by_field_name("right"), depth + 1)
            if op in ("+", "-", "*"):
                return {"op": op, "args": [a, b]}
            if op == "/":
                ta = self._jtype(g, n.child_by_field_name("left"))
                tb = self._jtype(g, n.child_by_field_name("right"))
                if ta is None or tb is None:
                    raise _NoVal("나눗셈 피연산자 형식 미상")
                q = {"op": "/", "args": [a, b]}
                return {"op": "trunc", "args": [q, 0]} if ta == tb == "int" else q
            raise _NoVal(f"연산 {op}")
        raise _NoVal(f"식 {t}")

    def _term_ref(self, name):
        tid = self.gloss.term_of(name)
        if tid is None:
            raise _NoVal(f"이름 {name}에 용어 없음")
        return tid

    # ---- 화면 요청 데이터
    def _ui(self) -> dict:
        return self.plat.get("exbuilder6") or {}

    def _request_value(self, trail: Trail, key: str) -> Val:
        sub = next((h.dst for h in trail.hops if h.dst.startswith("sub:")), None)
        if sub is None:
            return Val("unknown", reason=f"#{{{key}}}: 화면 요청이 아닌 진입점의 매개변수")
        n = self.g.node(sub)
        if n is None or not n.get("file"):
            return Val("unknown", reason=f"서브미션 {sub}의 화면 파일 없음")
        ui = self._ui()
        root = ET.fromstring(ca._blank_doctype(self.text(n["system"], n["file"])))
        sid = sub.split("#", 1)[1]
        cid = ui.get("control_id_attr", "id")
        sub_el = next((x for x in root.iter() if _local(x.tag) in _lower(ui.get("submission_tags") or ["submission"])
                       and x.get(cid) == sid), None)
        if sub_el is None:
            return Val("unknown", reason=f"서브미션 {sid} 요소 없음")
        data_ids = [x.get(ui.get("request_data_attr", "dataid")) for x in sub_el.iter()
                    if _local(x.tag) in _lower(ui.get("request_data_tags") or ["requestdata"])]
        data_ids = [d for d in data_ids if d]
        battr = ui.get("value_bind_attrs") or {}
        hits = []
        for el in root.iter():
            for b in el:
                if _local(b.tag) not in _lower(ui.get("value_bind_tags") or ()):
                    continue
                prop = b.get(battr.get("property", "property"))
                if prop is not None and prop != ui.get("value_property", "value"):
                    continue
                if b.get(battr.get("data", "datacontrolid")) in data_ids and b.get(battr.get("column", "columnname")) == key:
                    hits.append(el)
        if not hits:
            cols = self._data_columns(root, data_ids)
            if key in cols:
                return Val("unknown", reason=f"요청 열 {key}에 묶인 컨트롤 없음(값 출처 미상)")
            return Val("unknown", reason=f"요청 데이터에 열 {key} 없음")
        if len(hits) > 1:
            return Val("unknown", reason=f"요청 열 {key}에 컨트롤 여럿")
        ctl = hits[0]
        if _local(ctl.tag) not in _lower(ui.get("choice_tags") or ()):
            return Val("unknown", reason=f"요청 열 {key}은 입력 컨트롤({_local(ctl.tag)}) 값")
        items = [x for x in ctl.iter() if _local(x.tag) in _lower(ui.get("item_tags") or ["item"])]
        va, la = ui.get("item_value_attr", "value"), ui.get("item_label_attr", "label")
        vals = [x.get(va) for x in items if x.get(va) is not None]
        if not vals:
            return Val("unknown", reason=f"선택 컨트롤 {ctl.get(cid)}의 항목 값 미상")
        app = sub.split(":", 2)[2].split("#")[0]
        return Val("choice", items=tuple(vals), origin=f"ui:{n['system']}:{app}#{ctl.get(cid)}",
                   labels={x.get(va): x.get(la) for x in items})

    def _data_columns(self, root, data_ids):
        ui = self._ui()
        cid = ui.get("control_id_attr", "id")
        cols = set()
        for el in root.iter():
            if el.get(cid) in data_ids:
                for c in el.iter():
                    if _local(c.tag) in _lower(ui.get("data_column_tags") or ["column"]):
                        cols.add(c.get(ui.get("data_column_name_attr", "name")))
        return cols
