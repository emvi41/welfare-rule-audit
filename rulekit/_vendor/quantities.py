"""Quantities and normative markers in Korean guideline text (deterministic, no model).

The decomposition gate uses these to check meaning, not only characters: every amount, rate, age,
period, count and date that a normative sentence states has to reach a structured field of a rule
(or be explained), and the modal words of a quote (할 수 있다 / 아니 된다) have to agree with the
rule's modality. The same canonical forms let tools/crosswalk.py meet guideline values in code.

Recognised forms (examples)
  amount   : 2,470,000원 · 247만원 · 395만 2천원 · 1억 3,500만 원 · 30만 원
  rate     : 20% · 100분의 20 · 3분의 2
  age      : 만 65세 · 65세 이상
  duration : 30일 이내 · 3개월 · 1년 이상 · 14영업일
  count    : 2인 가구 · 1회 · 3명
  date     : 2026. 1. 1. · 2026년 1월 1일 · 2026-01-01 · 2026년 7월 · 매월 25일 (day_of_month)
Bare numbers without a unit (section numbers, page numbers, 제3조, 2026년 alone) are not quantities.
"""
from __future__ import annotations

import re

_SMALL = {"천": 1_000, "백": 100, "십": 10}
_BIG = {"조": 1_000_000_000_000, "억": 100_000_000, "만": 10_000}
_NUM = r"\d{1,3}(?:,\d{3})+(?:\.\d+)?|\d+(?:\.\d+)?"
_UNIT = r"천만|백만|십만|조|억|만|천|백|십"
_AMOUNT = re.compile(rf"(?<![\d.,])((?:(?:{_NUM})\s*(?:{_UNIT})?\s*)+?)\s*원")
_PART = re.compile(rf"({_NUM})\s*({_UNIT})?")
_FRACTION = re.compile(r"(?<![\d.])(\d+)\s*분의\s*(\d+(?:\.\d+)?)")
_PERCENT = re.compile(r"(?<![\d.])(\d+(?:\.\d+)?)\s*(?:%|％|퍼센트)")
_AGE = re.compile(r"(?:만\s*)?(?<![\d.])(\d{1,3})\s*세(?!대)")
_DATE_YMD = re.compile(r"(?<!\d)(\d{4})\s*(?:[.\-/]|년)\s*(\d{1,2})\s*(?:[.\-/]|월)\s*(\d{1,2})\s*(?:일|\.)?")
_DATE_YM = re.compile(r"(?<!\d)(\d{4})\s*년\s*(\d{1,2})\s*월")
_DAY_OF_MONTH = re.compile(r"매월\s*(\d{1,2})\s*일")
_DURATION = re.compile(r"(?<![\d.])(\d+(?:\.\d+)?)\s*(영업일|개월|주일|주(?![택거소민된요의])|일(?![반부시정자용치괄련])|년|시간)")
_COUNT = re.compile(r"(?<![\d.])(\d+)\s*(인(?![정상하])|명|가구|회(?![의계사])|건(?![강물])|개(?![월선정소]))")
_COMPARATOR = re.compile(r"\s*(이상|초과|이하|미만|이내|미달|넘는|넘지|까지|부터|전|후|경과|동안)")
COMPARATOR_OPS = {"이상": ">=", "초과": ">", "이하": "<=", "미만": "<", "이내": "<=", "미달": "<", "넘는": ">", "넘지": "<="}
GATED_KINDS = ("amount", "rate", "age", "duration", "count", "date", "day_of_month", "table_number")
_TABLE_UNIT = re.compile(r"단위\s*[:：]\s*(백만원|천만원|억원|만원|천원|원|%|％|퍼센트)(?=\s*[;)）\]|]|\s*$)")
_TABLE_FACTORS = {"원": 1, "천원": 1_000, "만원": 10_000, "백만원": 1_000_000,
                  "천만원": 10_000_000, "억원": 100_000_000, "%": .01, "％": .01, "퍼센트": .01}

# Modal families of Korean normative sentences. Only PERMISSION/PROHIBITION are enforced against a rule's
# modality: they change what a system must do (optional/discretionary vs forbidden). OBLIGATION and
# CONSTITUTIVE (definitions, deemed facts, standards) are both binding and are not told apart by the gate.
MODAL_MARKERS = {
    "PROHIBITION": re.compile(r"아니\s*된다|안\s*된다|(?:할|될|받을|신청할|지급할|가입할)\s*수\s*없다|금지(?:한다|된다|하며)|"
                              r"하여서는\s*아니|해서는\s*안"),
    "PERMISSION": re.compile(r"(?:할|될|받을|신청할|지급할|정할|제출할|요청할|활용할|생략할)\s*수\s*있다|수\s*있음|가능하다|가능함"),
    "OBLIGATION": re.compile(r"하여야\s*한다|해야\s*한다|여야\s*한다|하여야\s*함|해야\s*함|하여야\s*하며|하도록\s*한다|반드시"),
    "CONSTITUTIVE": re.compile(r"(?:으로|로)\s*본다|(?:이)?라\s*한다|(?:을|를)\s*말한다|(?:으로|로)\s*한다"),
}
_DEADLINE_WORDS = re.compile(r"지체\s*없이|즉시|매월|매년|분기별|반기별|기한\s*내|기한까지")
_LAW_REF = re.compile(r"「[^」]{1,60}」(?:\s*제\s*\d+\s*조(?:의\s*\d+)?(?:\s*제\s*\d+\s*항)?(?:\s*제\s*\d+\s*호)?)?")
_FORM_REF = re.compile(r"(?:별지|별표)\s*(?:제\s*)?\d+(?:-\d+)?\s*호?\s*(?:서식)?|서식\s*\d+")


def _fmt(v: float) -> str:
    return str(int(v)) if float(v).is_integer() else repr(round(v, 10)).rstrip("0").rstrip(".")


def _num(raw: str) -> float:
    return float(raw.replace(",", ""))


def parse_amount(text: str) -> float | None:
    """'1억 3,500만' -> 135000000.0, '395만 2천' -> 3952000.0, '2,470,000' -> 2470000.0 (a trailing 원 is allowed)."""
    body = re.sub(r"\s*원\s*$", "", text.strip())
    parts = list(_PART.finditer(body))
    if not parts or re.sub(r"\s+", "", "".join(m.group(0) for m in parts)) != re.sub(r"\s+", "", body):
        return None
    total, section = 0.0, 0.0
    for m in parts:
        n, unit = _num(m.group(1)), m.group(2)
        if not unit:
            section += n
        elif unit in _SMALL:
            section += n * _SMALL[unit]
        elif unit in _BIG:
            total += (section + n) * _BIG[unit]
            section = 0.0
        else:  # 천만/백만/십만: a small unit applied to 만
            total += (section + n * _SMALL[unit[0]]) * _BIG["만"]
            section = 0.0
    return total + section


_UNITS = sorted(_UNIT.split("|"), key=len, reverse=True)
_UNIT_CHARS = frozenset("".join(_UNITS))


def _amount_spans(text: str):
    """`_AMOUNT.finditer`와 같은 (group 1 시작, group 1 끝, 일치 끝)을 선형 시간에 낸다.

    `_AMOUNT`는 반복 안의 `\\d+`와 빈 `\\s*` 때문에 숫자 칸을 나누는 방법이 지수 개라, '원'이 뒤따르지 않는 숫자
    많은 조각(표를 줄로 읽은 쪽)에서 끝나지 않는다. 같은 언어를 뒤에서부터 위치마다 한 번씩 판정한다: 일치는 반드시
    처음 만나는 '원'에서 끝나고(반복은 '원'을 지나지 못함), 그룹 1은 시작부터 그 '원' 바로 앞까지다(반복 끝의 `\\s*`가
    탐욕적). 시작은 왼쪽 끝부터 처음으로 성립하는 자리다(`finditer`와 같음). `tests/test_quantities_linear.py`가 원래
    정규식과 무작위 입력에서 같은지 확인한다."""
    n = len(text)
    i = 0
    while True:
        e = text.find("원", i)
        if e < 0:
            return
        s = e   # 이 '원' 앞에서 반복이 쓸 수 있는 글자(숫자·쉼표·점·공백·단위)만 이어진 구간의 시작
        while s > i and (text[s - 1].isdecimal() or text[s - 1] in ",." or text[s - 1].isspace() or text[s - 1] in _UNIT_CHARS):
            s -= 1
        wsend = [0] * (e - s + 1)   # 위치 k에서 공백을 건너뛴 위치
        wsend[e - s] = e
        for k in range(e - 1, s - 1, -1):
            wsend[k - s] = wsend[k + 1 - s] if text[k].isspace() else k
        digend = [0] * (e - s + 1)  # 위치 k에서 숫자를 건너뛴 위치
        digend[e - s] = e
        for k in range(e - 1, s - 1, -1):
            digend[k - s] = digend[k + 1 - s] if text[k].isdecimal() else k
        good = [False] * (e - s + 1)   # good[k]: text[k:e]가 반복 하나 이상 + 공백

        def rest(j: int) -> bool:   # NUM이 j에서 끝난 뒤: 공백·단위?·공백, 그 뒤 '원'이거나 반복이 이어진다
            w = wsend[j - s]
            if w == e or good[w - s]:
                return True
            for u in _UNITS:
                if text.startswith(u, w) and w + len(u) <= e:
                    w2 = wsend[w + len(u) - s]
                    if w2 == e or good[w2 - s]:
                        return True
            return False

        def decimals(j: int) -> bool:   # j에서 선택적 `\.\d+`
            if rest(j):
                return True
            if j + 1 < e and text[j] == "." and text[j + 1].isdecimal():
                return any(rest(k) for k in range(j + 2, digend[j + 1 - s] + 1))
            return False

        later = tail = False   # 같은 숫자 칸에서 k 뒤의 자리 중 good인 것이 있는지, 칸 끝(r)에서 끝나는 NUM이 되는지
        for k in range(e - 1, s - 1, -1):
            if not text[k].isdecimal():
                continue
            r = digend[k - s]
            if r == k + 1:
                later, tail = False, decimals(r)
            ok = later or tail   # `\d+`: 칸을 어느 길이로 끊어도 된다
            if not ok and r - k <= 3 and r + 4 <= e and text[r] == ",":     # `\d{1,3}(?:,\d{3})+`
                j = r
                while j + 4 <= e and text[j] == "," and all(text[x].isdecimal() for x in range(j + 1, j + 4)):
                    j += 4
                    if decimals(j):
                        ok = True
                        break
            good[k - s] = ok
            later = later or ok
        for p in range(s, e):
            if good[p - s] and text[p].isdecimal() and not (p and (text[p - 1].isdecimal() or text[p - 1] in ".,")):
                yield p, e, e + 1
                break
        i = e + 1
        if i > n:
            return


def find_quantities(text: str) -> list[dict]:
    """Quantities with kind, canonical value, unit, the comparator word that follows, and character span.

    Overlaps are resolved by the order date > amount > rate > age > duration > count, so that
    2026. 1. 1. is one date and 395만 2천원 is one amount."""
    found: list[dict] = []
    taken: list[tuple[int, int]] = []

    def add(kind: str, a: int, b: int, value, unit: str, **extra) -> None:
        if any(not (b <= x or a >= y) for x, y in taken):
            return
        taken.append((a, b))
        item = {"kind": kind, "text": text[a:b].strip(), "start": a, "end": b, "value": value, "unit": unit}
        m = _COMPARATOR.match(text, b)
        if m:
            item["comparator"] = m.group(1)
            if m.group(1) in COMPARATOR_OPS:
                item["op"] = COMPARATOR_OPS[m.group(1)]
        item.update(extra)
        found.append(item)

    for m in _DATE_YMD.finditer(text):
        y, mo, d = int(m.group(1)), int(m.group(2)), int(m.group(3))
        if 1900 <= y <= 2200 and 1 <= mo <= 12 and 1 <= d <= 31:
            add("date", m.start(), m.end(), f"{y:04d}-{mo:02d}-{d:02d}", "date")
    for m in _DATE_YM.finditer(text):
        y, mo = int(m.group(1)), int(m.group(2))
        if 1900 <= y <= 2200 and 1 <= mo <= 12:
            add("date", m.start(), m.end(), f"{y:04d}-{mo:02d}", "month")
    for m in _DAY_OF_MONTH.finditer(text):
        add("day_of_month", m.start(), m.end(), int(m.group(1)), "일")
    for a, b, end in _amount_spans(text):
        group = text[a:b]
        value = parse_amount(group)
        if value is not None:
            start = a + len(group) - len(group.lstrip())
            # a sign, not a range: "-100원" is negative, "100-200원" is a range ending at 200
            if start and text[start - 1] in "-−" and (start < 2 or not text[start - 2].isdigit()):
                start, value = start - 1, -value
            add("amount", start, end, value, "원")
    for m in _FRACTION.finditer(text):
        denominator, numerator = _num(m.group(1)), _num(m.group(2))
        if denominator:
            add("rate", m.start(), m.end(), numerator / denominator, "비율", parts=[numerator, denominator])
    for m in _PERCENT.finditer(text):
        add("rate", m.start(), m.end(), _num(m.group(1)) / 100, "비율", percent=_num(m.group(1)))
    for m in _AGE.finditer(text):
        add("age", m.start(), m.end(), int(m.group(1)), "세")
    for m in _DURATION.finditer(text):
        n, unit = _num(m.group(1)), m.group(2)
        if unit == "년" and n >= 1900:
            continue  # a year label, not a period
        add("duration", m.start(), m.end(), n, unit)
    for m in _COUNT.finditer(text):
        add("count", m.start(), m.end(), int(m.group(1)), m.group(2))
    # Extracted PDF tables repeat a unit in the header instead of every cell.
    # Only whole numeric cells are candidates: year labels/code names/prose are
    # not reinterpreted as amounts. No unit is inferred across a blank/prose
    # boundary or a new [표] block. Original cell text/span remains the quote.
    offset, table_unit, identifier_columns = 0, None, set()
    for line in text.splitlines(keepends=True):
        stripped = line.strip()
        if stripped.startswith("[표]") or not stripped:
            table_unit = None
            identifier_columns = set()
        unit = _TABLE_UNIT.search(line)
        if unit:
            table_unit = unit.group(1)
        if "|" in line:
            for column, cell in enumerate(re.finditer(r"(?:^|\|)([^|]*)", line)):
                raw = cell.group(1)
                literal = raw.strip()
                if literal in {"연도", "년도", "기준연도", "적용연도", "순번", "번호", "구분", "코드"}:
                    identifier_columns.add(column)
                if not re.fullmatch(rf"[+\-−]?(?:{_NUM})", literal):
                    continue
                a = offset + cell.start(1) + len(raw) - len(raw.lstrip())
                b = a + len(literal)
                value = _num(literal.replace("−", "-"))
                kind, output_unit = "table_number", ""
                if table_unit and column not in identifier_columns:
                    value *= _TABLE_FACTORS[table_unit]
                    kind = "rate" if table_unit in ("%", "％", "퍼센트") else "amount"
                    output_unit = "비율" if kind == "rate" else "원"
                add(kind, a, b, value, output_unit, table_unit=table_unit if kind != "table_number" else None,
                    basis="table_header_unit" if kind != "table_number" else "table_numeric_cell")
        elif stripped and not unit and not stripped.startswith("[표]"):
            table_unit = None
            identifier_columns = set()
        offset += len(line)
    return sorted(found, key=lambda q: q["start"])


def forms(quantity: dict) -> set[str]:
    """Canonical strings a structured field may hold for this quantity (rates: fraction and percent)."""
    kind, value = quantity["kind"], quantity["value"]
    if kind == "date":
        return {str(value), str(value).replace("-", "")}
    if kind == "rate":
        return {_fmt(value), _fmt(round(value * 100, 10))}
    return {_fmt(value)}


def value_forms(value) -> set[str]:
    """Canonical strings of one structured value: numbers, numeric strings, Korean quantity strings, ISO dates."""
    if isinstance(value, bool) or value is None:
        return set()
    if isinstance(value, (int, float)):
        return {_fmt(float(value))}
    if not isinstance(value, str):
        return set()
    s = value.strip()
    if re.fullmatch(r"\d{4}-\d{2}(?:-\d{2})?", s):
        return {s, s.replace("-", "")}
    if re.fullmatch(r"\d{8}", s):
        return {s, f"{s[:4]}-{s[4:6]}-{s[6:]}"}
    try:
        return {_fmt(_num(s))}
    except ValueError:
        pass
    out: set[str] = set()
    for q in find_quantities(s):
        out |= forms(q)
    amount = parse_amount(s) if re.search(r"\d", s) else None
    if amount is not None:
        out.add(_fmt(amount))
    return out


def structured_values(obj) -> set[str]:
    """Every canonical value form held anywhere in a JSON-like structure (keys included: tables keyed by 1인/2인)."""
    if isinstance(obj, dict):
        out: set[str] = set()
        for k, v in obj.items():
            out |= value_forms(k) | structured_values(v)
        return out
    if isinstance(obj, list):
        out = set()
        for v in obj:
            out |= structured_values(v)
        return out
    return value_forms(obj)


def numbers_match(a: str, b: str, kind: str | None = None) -> bool:
    """Equal canonical forms, with a small absolute tolerance for rates written to 4 decimals (3분의 2 = 0.6667)."""
    if a == b:
        return True
    try:
        x, y = float(a), float(b)
    except ValueError:
        return False
    return kind == "rate" and abs(x - y) < 5e-5


def modal_families(text: str) -> set[str]:
    """Modal families whose markers occur in the text."""
    return {name for name, rx in MODAL_MARKERS.items() if rx.search(text)}


def markers(text: str) -> dict:
    """Non-numeric normative markers: deadline words, law references, forms."""
    return {"deadline_words": sorted({re.sub(r"\s+", " ", m.group(0)) for m in _DEADLINE_WORDS.finditer(text)}),
            "law_refs": sorted({re.sub(r"\s+", " ", m.group(0)) for m in _LAW_REF.finditer(text)}),
            "forms": sorted({re.sub(r"\s+", " ", m.group(0)).strip() for m in _FORM_REF.finditer(text)})}
