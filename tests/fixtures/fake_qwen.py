"""대역 Qwen(시험용): 지시문 파일을 읽고 정답표에서 답을 찾아 JSON 한 개를 출력한다.

사용: fake_qwen.py <지시문 파일> <정답표 JSON(oracle 답 형식, fragment 글 열쇠)> [모드]
모드: ok(기본) | prose(설명 글 속 ```json 칸으로) | bad(분류를 틀리게) | sleep(오래 멈춤) | spawn(손자를 남기고 멈춤)
"""
import json
import os
import subprocess
import sys
import time

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", ".."))
from rulekit.engine.work.prompts import payload_of  # noqa: E402


def norm(t):
    return " ".join((t or "").split())


def main():
    prompt = open(sys.argv[1], encoding="utf-8").read()
    table = json.load(open(sys.argv[2], encoding="utf-8"))
    mode = sys.argv[3] if len(sys.argv) > 3 else "ok"
    if mode == "sleep":
        time.sleep(60)
    if mode == "spawn":
        with open(sys.argv[4], "w") as f:
            child = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(60)"])
            f.write(str(child.pid))
        time.sleep(60)
    p = payload_of(prompt)
    kind = p["kind"]
    if kind == "tables":
        a = next(x for x in table.get("tables") or () if x["table"] == p["table"])
        ans = {k: v for k, v in a.items() if k != "table"}
    elif kind == "screen":
        by = {norm(x["fragment"]): x["class"] for x in table.get("select") or ()}
        ans = {"select": [{"fid": f["fid"], "class": by[f["text"]] if mode != "bad" else "모름"}
                          for f in p["fragments"] if f["text"] in by]}
    else:
        rnd = 1 if kind == "fill-1" else 2
        fill, links = [], []
        for f in p["fragments"]:
            a = next((x for x in table.get("fill") or () if norm(x.get("fragment")) == f["text"] and x.get("round", 1) == rnd),
                     None)
            if a is None:                # 정답표에 그 회차 답이 없으면 답하지 않는다(그 조각은 열린 채로 남음)
                continue
            fill.append(dict({k: v for k, v in a.items() if k not in ("fragment", "round", "fid")}, fid=f["fid"]))
            for k in table.get("links") or ():
                if norm(k.get("fragment")) == f["text"] and k.get("round", rnd) == rnd:
                    links.append(dict({x: v for x, v in k.items() if x not in ("fragment", "round")}, fid=f["fid"]))
        ans = {"fill": fill}
        if links:
            ans["links"] = links
    text = json.dumps(ans, ensure_ascii=False)
    if mode == "prose":
        text = "다음과 같이 판단했습니다.\n```json\n" + text + "\n```\n끝."
    sys.stdout.write(text)


if __name__ == "__main__":
    main()
