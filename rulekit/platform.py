"""플랫폼 프로필(설계도 §9.2): 플랫폼 이름·관례는 코드가 아니라 `rulekit/platforms/*.json` 데이터에 있다.

- 작업 폴더 `profiles/<이름>.json`이 같은 이름의 플랫폼 프로필을 열쇠 단위로 덮어쓴다(사람이 확인한 사내 관례).
- 사실 색인과 연결은 합친 프로필의 지문을 열쇠에 넣는다. 프로필이 바뀌면 다시 색인·연결한다.
"""
from __future__ import annotations

import hashlib
import json
from pathlib import Path

HERE = Path(__file__).resolve().parent / "platforms"


class ProfileError(ValueError):
    pass


def _read(p: Path) -> dict:
    try:
        d = json.loads(p.read_text(encoding="utf-8"))
    except (OSError, ValueError) as e:
        raise ProfileError(f"프로필을 읽을 수 없습니다: {p.name}: {e}") from e
    if not isinstance(d, dict):
        raise ProfileError(f"프로필은 JSON 객체여야 합니다: {p.name}")
    return d


def load(work=None) -> dict:
    """{플랫폼 이름: 값}. 작업 폴더 profiles/*.json이 있으면 열쇠 단위로 덮어쓴다(새 플랫폼 이름도 더할 수 있다)."""
    out = {p.stem: _read(p) for p in sorted(HERE.glob("*.json"))}
    if work is not None:
        for p in sorted((Path(work) / "profiles").glob("*.json")):
            over = _read(p)
            out[p.stem] = dict(out.get(p.stem, {})) | {k: v for k, v in over.items() if k != "about"}
    return out


def fingerprint(profile: dict) -> str:
    return hashlib.sha256(json.dumps(profile, sort_keys=True, ensure_ascii=False).encode()).hexdigest()[:16]


__all__ = ["load", "fingerprint", "ProfileError"]
