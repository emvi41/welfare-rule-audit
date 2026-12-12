"""Qwen에게 보내는 지시문(설계도 §11.1: 두 호출 방식이 같은 지시문·같은 입출력 스키마를 쓴다).

지시문은 묶음 종류마다 하나다. 입력은 `[입력 시작]`·`[입력 끝]` 사이의 JSON 한 개이고, 답은 JSON 한 개다.
지시문 글은 프로필 `qwen_prompts`({종류: 글})로 바꿀 수 있다. 바꾼 글에도 입력 자리 `{input}`이 있어야 한다.
"""
from __future__ import annotations

import json

BEGIN, END = "[입력 시작]", "[입력 끝]"

_COMMON = """너는 복지 지침 문장을 규칙 장부에 옮기는 판단만 한다. 도구를 쓰지 말고, 파일을 읽거나 쓰지 말고,
아래 입력만 보고 답 JSON 한 개만 출력한다(설명·머리말 없이). 입력에 없는 조각(fid)을 만들지 않는다.
용어는 입력의 terms에 있는 id만 쓴다. 맞는 용어가 없으면 그 조각의 답에 temp_terms로 임시 용어를 만든다.
""".replace("\n", " ").strip()

TEMPLATES = {
    "screen": _COMMON + """

[할 일] 표지(수량·비교어 등)가 없는 조각들이다. 각 조각을 다음 넷 중 하나로 분류한다:
"규칙 있음"(지급·자격·금액 등 시스템이 따라야 할 규칙이 있음), "정의"(용어의 뜻을 정함), "참조"(다른 문서·절을 가리킴만 함),
"안내"(절차 설명·제목 등 규칙 없음).

[답 형식] {"select": [{"fid": "<조각 fid>", "class": "<넷 중 하나>"}]} — 입력의 모든 조각에 정확히 한 번씩.

""" + BEGIN + "\n{input}\n" + END,
    "fill-1": _COMMON + """

[할 일] 각 조각의 규칙을 IR 규칙으로 옮긴다. 규칙 하나는 {kind, role, when, then, context, target} 모양이다
(id·side·evidence는 쓰지 않는다). 숫자·비교어·기간은 글 그대로 옮긴다. 규칙이 없다고 판단하면 rules를 []로 하고,
원자로 쓰지 않은 수량·비교어 표지는 closed에 사유와 함께 적는다.

[답 형식] {"fill": [{"fid": "<조각 fid>", "rules": [...], "temp_terms": [...]?, "closed": [{"marker": "<표지 글>", "reason": "<사유>"}]?}],
"links": [{"fid": "<조각 fid>", "rule": <이 조각 규칙 순번(1부터)>, "exception_of"|"overrides"|"extends"|"depends_on": {"fid": "<다른 조각>", "rule": <순번>}}]?}
— 입력의 모든 조각에 fill 답이 정확히 한 번씩.

""" + BEGIN + "\n{input}\n" + END,
    "fill-2": _COMMON + """

[할 일] 위험 표지(예외·단서·기간·대체)가 있는 조각을 다시 옮긴다(2회차). 먼저 각 규칙의 역할(role)과 대상(target)을 정하고,
그다음 조건(when)과 효과(then)를 쓴다. 1회차 답은 보여 주지 않는다. 형식은 1회차와 같다.

[답 형식] {"fill": [{"fid": "<조각 fid>", "rules": [...], "temp_terms": [...]?, "closed": [...]?}], "links": [...]?}
— 입력의 모든 조각에 fill 답이 정확히 한 번씩.

""" + BEGIN + "\n{input}\n" + END,
    "tables": _COMMON + """

[할 일] 값 표 하나다. 어느 열이 열쇠(가구원수·연도 등)이고 어느 열이 값(금액·비율)인지, 각 열이 어떤 용어인지 정한다.
합계·주석 줄처럼 값이 아닌 줄은 skip_rows(0부터 센 줄 번호)에 적는다.

[답 형식] {"keys": [{"term": "<용어 id>", "col": <열 번호(0부터)>}], "value": {"term": "<용어 id>", "col": <열 번호>}, "skip_rows": [...]?}

""" + BEGIN + "\n{input}\n" + END,
}
KINDS = tuple(TEMPLATES)


def render(kind: str, payload: dict, overrides: dict | None = None) -> str:
    tpl = (overrides or {}).get(kind) or TEMPLATES[kind]
    if "{input}" not in tpl:
        raise ValueError(f"지시문 {kind}에 입력 자리 {{input}}가 없음")
    return tpl.replace("{input}", json.dumps(payload, ensure_ascii=False, indent=1))


def payload_of(text: str) -> dict:
    """지시문에서 입력 JSON을 꺼낸다(대역 Qwen·시험용)."""
    a, b = text.rindex(BEGIN) + len(BEGIN), text.rindex(END)
    return json.loads(text[a:b])


def answer_of(text: str):
    """모델 출력에서 답 JSON 한 개를 꺼낸다: 전체 → 마지막 ```json 칸 → 첫 `{`부터 마지막 `}`까지."""
    t = (text or "").strip()
    try:
        return json.loads(t)
    except ValueError:
        pass
    k = t.rfind("```json")
    if k >= 0:
        rest = t[k + 7:]
        e = rest.find("```")
        try:
            return json.loads(rest[:e] if e >= 0 else rest)
        except ValueError:
            pass
    a, b = t.find("{"), t.rfind("}")
    if 0 <= a < b:
        return json.loads(t[a:b + 1])
    raise ValueError("출력에 JSON이 없음")


__all__ = ["TEMPLATES", "KINDS", "render", "payload_of", "answer_of", "BEGIN", "END"]
