"""소스 확보(설계도 §9.1, M2).

- pom.xml(모든 모듈, parent, `dependencyManagement`, properties 치환)에서 좌표를 모은다.
- 사내 의존은 GitLab 그룹 프로젝트 목록(사람이나 Qwen이 GitLab MCP 읽기 도구로 받은 이름 목록)과 artifactId가
  같은 것이다. 그룹 경로·버전→태그 규칙은 프로필 값이다(코드에 사내 이름을 두지 않는다).
- 확보 순서: 작업 공간에 있으면 그것, 없으면 사람이 내려받을 목록(주소·태그), 보조로 GitLab MCP 파일 읽기.
  MCP로 읽은 파일은 git blob SHA가 검증된 트리의 SHA와 같아야 받아들인다(`verify_listing`, `accept`).
- 도구는 어떤 저장소에도 직접 접속하지 않는다. 입력은 모두 파일·목록이다.
"""
from __future__ import annotations

import base64
import hashlib
import os
import re
import xml.etree.ElementTree as ET
from pathlib import Path


class AcquireError(ValueError):
    pass


# ---------------------------------------------------------------- pom.xml

_PROP = re.compile(r"\$\{([^}]+)\}")
_SKIP_DIRS = {".git", "node_modules", "target", "build", ".svn"}


def _local(tag: str) -> str:
    return tag.rsplit("}", 1)[-1]


def _child(el, name):
    if el is None:
        return None
    for c in el:
        if _local(c.tag) == name:
            return c
    return None


def _text(el, name):
    c = _child(el, name)
    return c.text.strip() if c is not None and c.text and c.text.strip() else None


def _deps(el):
    out = []
    if el is None:
        return out
    for d in el:
        if _local(d.tag) != "dependency":
            continue
        out.append({k: _text(d, k) for k in ("groupId", "artifactId", "version", "scope", "type", "classifier")})
    return out


def parse_pom(data: bytes, rel: str) -> dict:
    """pom.xml 한 개의 날 값(치환 전). 이름공간이 있든 없든 같다."""
    try:
        root = ET.fromstring(data)
    except ET.ParseError as e:
        raise AcquireError(f"{rel}: pom.xml을 읽을 수 없음: {e}") from None
    if _local(root.tag) != "project":
        raise AcquireError(f"{rel}: 최상위 요소가 project가 아님")
    par = _child(root, "parent")
    props = {}
    pe = _child(root, "properties")
    if pe is not None:
        for c in pe:
            props[_local(c.tag)] = (c.text or "").strip()
    dm = _child(_child(root, "dependencyManagement"), "dependencies")
    mods = _child(root, "modules")
    return {
        "rel": rel,
        "groupId": _text(root, "groupId"), "artifactId": _text(root, "artifactId"), "version": _text(root, "version"),
        "packaging": _text(root, "packaging") or "jar",
        "parent": None if par is None else {k: _text(par, k) for k in ("groupId", "artifactId", "version")}
        | {"relativePath": _text(par, "relativePath")},
        "properties": props,
        "modules": [m.text.strip() for m in (mods if mods is not None else []) if _local(m.tag) == "module" and m.text],
        "dependencies": _deps(_child(root, "dependencies")),
        "managed": _deps(dm),
    }


def find_poms(roots) -> list[tuple[str, Path]]:
    """작업 공간 최상위들 아래의 pom.xml(빌드 산출물 폴더 제외). (이름/상대 경로, 경로) 목록, 순서 고정."""
    out = []
    for label, root in roots:
        root = Path(root)
        for dp, dn, fn in os.walk(root):
            dn[:] = sorted(d for d in dn if d not in _SKIP_DIRS)
            if "pom.xml" in fn:
                p = Path(dp) / "pom.xml"
                rel = p.relative_to(root).as_posix()
                out.append((f"{label}/{rel}" if label else rel, p))
    return out


class Poms:
    """여러 pom을 parent 사슬로 이어 좌표·속성·관리 버전을 푼다."""

    def __init__(self, raw: list[dict]):
        self.raw = {p["rel"]: p for p in raw}
        self.by_rel = {}
        self._coord = {}
        for p in raw:
            g = p["groupId"] or (p["parent"] or {}).get("groupId")
            self._coord[(g, p["artifactId"])] = p["rel"]
            self._coord.setdefault((None, p["artifactId"]), p["rel"])
        self.resolved = {rel: self._resolve(rel, ()) for rel in sorted(self.raw)}

    def _parent_rel(self, p):
        par = p["parent"]
        if not par:
            return None
        rp = par.get("relativePath")
        if rp is not None and rp != "":
            cand = (Path(p["rel"]).parent / rp)
            cand = cand / "pom.xml" if not cand.name.endswith(".xml") else cand
            key = os.path.normpath(cand.as_posix()).replace("\\", "/")
            if key in self.raw and self.raw[key]["artifactId"] == par["artifactId"]:
                return key
        elif rp is None:
            key = os.path.normpath((Path(p["rel"]).parent.parent / "pom.xml").as_posix()).replace("\\", "/")
            if key in self.raw and self.raw[key]["artifactId"] == par["artifactId"]:
                return key
        return self._coord.get((par.get("groupId"), par["artifactId"]))

    def _resolve(self, rel, seen):
        if rel in self.by_rel:
            return self.by_rel[rel]
        if rel in seen:
            raise AcquireError(f"parent 순환: {' → '.join(seen + (rel,))}")
        p = self.raw[rel]
        prel = self._parent_rel(p)
        parent = self._resolve(prel, seen + (rel,)) if prel else None
        props = dict(parent["properties"]) if parent else {}
        props.update(p["properties"])
        g = p["groupId"] or (p["parent"] or {}).get("groupId")
        v = p["version"] or (p["parent"] or {}).get("version")
        builtin = {"project.groupId": g, "project.artifactId": p["artifactId"], "project.version": v,
                   "pom.groupId": g, "pom.artifactId": p["artifactId"], "pom.version": v, "version": v}
        if p["parent"]:
            for k in ("groupId", "artifactId", "version"):
                builtin[f"project.parent.{k}"] = builtin[f"parent.{k}"] = p["parent"].get(k)
        env = {k: x for k, x in {**props, **builtin}.items() if x is not None}
        unresolved = set()

        def sub(s, depth=0):
            if s is None:
                return None

            def one(m):
                k = m.group(1)
                if k in env and depth < 10:
                    return sub(env[k], depth + 1)
                unresolved.add(k)
                return m.group(0)
            return _PROP.sub(one, s)

        managed = {}
        if parent:
            managed.update(parent["managed"])
        for d in p["managed"]:
            d = {k: sub(x) for k, x in d.items()}
            if d.get("scope") == "import":   # BOM import: 같은 작업 공간의 pom이면 그 관리 버전을 들인다
                brel = self._coord.get((d["groupId"], d["artifactId"]))
                if brel and brel != rel and brel not in seen:
                    managed.update(self._resolve(brel, seen + (rel,))["managed"])
                continue
            managed[(d["groupId"], d["artifactId"])] = d
        deps = []
        for d in p["dependencies"]:
            d = {k: sub(x) for k, x in d.items()}
            m = managed.get((d["groupId"], d["artifactId"]))
            if not d.get("version") and m:
                d["version"], d["version_from"] = m.get("version"), "dependencyManagement"
            if not d.get("scope") and m and m.get("scope"):
                d["scope"] = m["scope"]
            deps.append(d)
        out = {"rel": rel, "groupId": sub(g), "artifactId": p["artifactId"], "version": sub(v),
               "packaging": p["packaging"], "parent": prel, "properties": props, "managed": managed,
               "modules": [os.path.normpath((Path(rel).parent / m / "pom.xml").as_posix()).replace("\\", "/")
                           for m in p["modules"]],
               "dependencies": deps, "unresolved_properties": sorted(unresolved)}
        self.by_rel[rel] = out
        return out

    def reactors(self) -> dict:
        """pom마다 그것을 modules로 품는 가장 위 pom(빌드 묶음). modules에 들지 않은 pom은 자기 자신."""
        up = {}
        for rel, p in self.resolved.items():
            for m in p["modules"]:
                if m in self.resolved:
                    up.setdefault(m, rel)
        out = {}
        for rel in self.resolved:
            cur, seen = rel, set()
            while cur in up and cur not in seen:
                seen.add(cur)
                cur = up[cur]
            out[rel] = cur
        return out

    def coordinates(self):
        return sorted({(p["groupId"], p["artifactId"], p["version"]) for p in self.resolved.values()},
                      key=lambda t: tuple(x or "" for x in t))


def read_workspace(roots) -> Poms:
    raw = []
    errors = []
    for rel, p in find_poms(roots):
        try:
            raw.append(parse_pom(p.read_bytes(), rel))
        except AcquireError as e:
            errors.append(str(e))
    pm = Poms(raw)
    pm.errors = errors
    return pm


# ---------------------------------------------------------------- 확보 계획

def _ref_for(version, artifact, rule, known_refs):
    """버전 → 태그·브랜치. rule: {"templates": [...], "snapshot": "default_branch"|"template"}. 알려진 참조 목록
    (GitLab MCP로 받은 태그·브랜치 이름)이 있으면 그 안에 있는 첫 후보만 확인된 것으로 본다."""
    if not version:
        return {"ref": None, "version_unverified": True, "why": "버전 없음: 기본 브랜치로 읽음"}
    if version.endswith("-SNAPSHOT") and (rule or {}).get("snapshot", "default_branch") == "default_branch":
        return {"ref": None, "version_unverified": True, "why": "SNAPSHOT 버전: 기본 브랜치로 읽음"}
    temps = list((rule or {}).get("templates") or [])
    if not temps:
        return {"ref": None, "version_unverified": True, "why": "버전→참조 규칙이 프로필에 없음: 기본 브랜치로 읽음"}
    cands = [t.format(version=version, artifactId=artifact) for t in temps]
    if known_refs is None:
        return {"ref": cands[0], "candidates": cands, "version_unverified": True,
                "why": "참조 목록을 받지 않아 존재를 확인하지 않음"}
    for c in cands:
        if c in known_refs:
            return {"ref": c, "version_unverified": False}
    return {"ref": None, "candidates": cands, "version_unverified": True,
            "why": "규칙이 만든 참조가 목록에 없음: 기본 브랜치로 읽음"}


def plan(poms: Poms, group_projects, profile: dict, refs: dict | None = None) -> dict:
    """의존 좌표를 사내(그룹 프로젝트 이름과 artifactId 일치)·외부로 나누고, 사내 것마다 확보 방법을 정한다.

    profile: {"gitlab_group": 그룹 경로, "version_ref": {...}} — 사내 이름은 여기에만 있다.
    refs: {프로젝트 이름: [태그·브랜치 이름]} (없으면 참조 존재를 확인하지 않음).
    """
    group = (profile or {}).get("gitlab_group")
    if not group:
        raise AcquireError("프로필에 gitlab_group(GitLab 그룹 경로)이 없습니다")
    names = set(group_projects or [])
    lower = {n.lower(): n for n in names}
    local = {p["artifactId"]: p for p in poms.resolved.values()}
    top = poms.reactors()
    members = {}
    for rel, t in top.items():
        p = poms.resolved[rel]
        members.setdefault(t, set()).add((p["groupId"], p["artifactId"]))
    internal, external, near = {}, {}, []
    for p in poms.resolved.values():
        own = members[top[p["rel"]]]     # 같은 빌드 묶음(modules로 이어진 pom들)의 모듈끼리는 확보 대상이 아니다
        for d in p["dependencies"]:
            a = d.get("artifactId")
            if not a or (d.get("groupId"), a) in own:
                continue
            key = (d.get("groupId"), a, d.get("version"))
            if a in names:
                internal.setdefault(key, []).append(p["rel"])
            else:
                external.setdefault(key, []).append(p["rel"])
                if a.lower() in lower:
                    near.append({"artifactId": a, "project": lower[a.lower()], "why": "대소문자만 다름: 사람 확인"})
    items = []
    for (g, a, v), users in sorted(internal.items(), key=lambda kv: tuple(x or "" for x in kv[0])):
        it = {"groupId": g, "artifactId": a, "version": v, "used_by": sorted(set(users)), "project": f"{group}/{a}"}
        if a in local and local[a]["groupId"] == g:
            lv = local[a]["version"]
            it |= {"status": "present", "path": local[a]["rel"], "workspace_version": lv,
                   "version_mismatch": bool(v and lv and v != lv)}
        else:
            it |= {"status": "needed"} | _ref_for(v, a, profile.get("version_ref"),
                                                  None if refs is None else set((refs or {}).get(a, ())))
        items.append(it)
    ext = [{"groupId": g, "artifactId": a, "version": v, "used_by": sorted(set(u))}
           for (g, a, v), u in sorted(external.items(), key=lambda kv: tuple(x or "" for x in kv[0]))]
    unresolved = {p["rel"]: p["unresolved_properties"] for p in poms.resolved.values() if p["unresolved_properties"]}
    return {"internal": items, "external": ext, "near_names": near, "pom_errors": getattr(poms, "errors", []),
            "unresolved_properties": unresolved,
            "counts": {"poms": len(poms.resolved), "internal": len(items), "external": len(ext),
                       "present": sum(1 for i in items if i["status"] == "present"),
                       "needed": sum(1 for i in items if i["status"] == "needed"),
                       "version_unverified": sum(1 for i in items if i.get("version_unverified"))}}


# ---------------------------------------------------------------- git 객체 해시와 MCP 읽기 검증

def _algo(sha: str):
    return hashlib.sha256 if len(sha) == 64 else hashlib.sha1


def blob_sha(data: bytes, like: str = "0" * 40) -> str:
    return _algo(like)(b"blob %d\0" % len(data) + data).hexdigest()


def _mode(m) -> str:
    return format(int(str(m), 8), "o")     # GitLab은 트리를 "040000"으로 준다. git 객체에는 "40000"


def tree_sha(entries, like: str = "0" * 40) -> str:
    """entries: [{"name", "mode", "id"}]. git이 트리 객체를 만드는 대로(디렉터리는 이름 뒤 '/'로 정렬)."""
    def key(e):
        n = e["name"].encode("utf-8")
        return n + b"/" if _mode(e["mode"]) == "40000" else n
    body = b"".join(_mode(e["mode"]).encode() + b" " + e["name"].encode("utf-8") + b"\0" + bytes.fromhex(e["id"])
                    for e in sorted(entries, key=key))
    return _algo(like)(b"tree %d\0" % len(body) + body).hexdigest()


def verify_listing(items, root_tree_sha: str, root_tree_sha_check: str) -> dict:
    """GitLab 트리 조회 결과(재귀 평면 목록 또는 여러 쪽을 합친 것: {path, name, type, mode, id})를 루트까지 검증한다.

    - 루트 커밋의 tree SHA는 따로 두 번 조회한 값이 같아야 한다.
    - 목록에 나온 디렉터리마다 그 아래 항목으로 트리 해시를 다시 계산해 상위가 적은 SHA와 맞춘다(루트는 위 값).
      한 디렉터리의 항목이 빠지거나 경로·SHA가 뒤바뀌면 그 디렉터리와 그 아래가 떨어진다.
    돌려주는 값: {"blobs": {경로: blob SHA}(검증된 것만), "rejected": [{dir, why}]}.
    """
    if not root_tree_sha or root_tree_sha != root_tree_sha_check:
        raise AcquireError("루트 tree SHA 두 번 조회한 값이 다르거나 없음")
    by_dir = {}
    for it in items:
        path = str(it["path"]).strip("/")
        d = path.rsplit("/", 1)[0] if "/" in path else ""
        name = path.rsplit("/", 1)[-1]
        if it.get("name") not in (None, name):
            raise AcquireError(f"{path}: 이름({it.get('name')})과 경로가 맞지 않음")
        by_dir.setdefault(d, {})[name] = {"name": name, "mode": it["mode"], "id": it["id"], "type": it.get("type"),
                                          "path": path}
    good, rejected, blobs = {"": root_tree_sha}, [], {}
    for d in sorted(by_dir, key=lambda x: (x.count("/") + (x != ""), x)):
        parent = d.rsplit("/", 1)[0] if "/" in d else ""
        if d != "":
            pe = by_dir.get(parent, {}).get(d.rsplit("/", 1)[-1])
            if parent not in good or pe is None or _mode(pe["mode"]) != "40000":
                rejected.append({"dir": d, "why": "상위 디렉터리가 검증되지 않음"})
                continue
            want = pe["id"]
        else:
            want = root_tree_sha
        got = tree_sha(list(by_dir[d].values()), like=want)
        if got != want:
            rejected.append({"dir": d, "why": f"트리 해시 불일치(계산 {got[:12]}, 기대 {want[:12]}): 항목 누락·뒤바뀜"})
            continue
        good[d] = want
        for e in by_dir[d].values():
            if _mode(e["mode"]) != "40000":
                blobs[e["path"]] = e["id"]
    return {"blobs": blobs, "rejected": rejected, "dirs_verified": len(good)}


def decode_content(f: dict) -> bytes:
    """MCP 응답 내용 → 원래 바이트. base64면 푼다(GitLab 파일 API는 base64를 쓴다)."""
    if "content_base64" in f:
        return base64.b64decode(f["content_base64"], validate=True)
    if f.get("encoding") == "base64":
        return base64.b64decode(f["content"], validate=True)
    if "content" in f:
        return str(f["content"]).encode("utf-8")
    raise AcquireError("content 또는 content_base64가 없습니다")


def accept(f: dict, blobs: dict) -> tuple[bytes | None, str | None]:
    """파일 하나를 받아들일지: 그 바이트의 blob SHA가 검증된 트리의 SHA와 같아야 한다."""
    path = str(f.get("path") or "").strip("/")
    want = blobs.get(path)
    if want is None:
        return None, "검증된 트리 목록에 없는 경로"
    try:
        data = decode_content(f)
    except (AcquireError, ValueError) as e:
        return None, f"내용을 풀 수 없음: {e}"
    got = blob_sha(data, like=want)
    if got != want:
        return None, f"blob SHA 불일치(받은 {got[:12]}, 트리 {want[:12]}): 내용이 바뀌었거나 다른 파일"
    return data, None


__all__ = ["AcquireError", "parse_pom", "find_poms", "Poms", "read_workspace", "plan", "blob_sha", "tree_sha",
           "verify_listing", "decode_content", "accept"]
