"""소스 확보(설계도 §9.1, M2): pom 좌표, 사내·외부 구분, 확보 계획, GitLab MCP 읽기 검증."""
import base64
import json
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

from rulekit import acquire as A
from rulekit import api

POM = """<?xml version="1.0"?>
<project xmlns="http://maven.apache.org/POM/4.0.0">
  <modelVersion>4.0.0</modelVersion>
  {parent}
  <artifactId>{aid}</artifactId>
  {extra}
</project>"""


def pom(aid, parent="", extra=""):
    return POM.format(aid=aid, parent=parent, extra=extra)


ROOT_POM = pom("app-parent", extra="""
  <groupId>org.example</groupId><version>2.1.0</version><packaging>pom</packaging>
  <properties><fw.version>3.4.0</fw.version><fw.group>org.example.fw</fw.group></properties>
  <modules><module>app-web</module><module>app-batch</module></modules>
  <dependencyManagement><dependencies>
    <dependency><groupId>${fw.group}</groupId><artifactId>fw-core</artifactId><version>${fw.version}</version></dependency>
    <dependency><groupId>org.lib</groupId><artifactId>lib-json</artifactId><version>9.9</version></dependency>
  </dependencies></dependencyManagement>""")
WEB_POM = pom("app-web", parent="<parent><groupId>org.example</groupId><artifactId>app-parent</artifactId>"
              "<version>2.1.0</version></parent>", extra="""
  <dependencies>
    <dependency><groupId>org.example.fw</groupId><artifactId>fw-core</artifactId></dependency>
    <dependency><groupId>org.example.fw</groupId><artifactId>fw-ui</artifactId><version>${project.version}</version></dependency>
    <dependency><groupId>org.lib</groupId><artifactId>lib-json</artifactId></dependency>
    <dependency><groupId>org.example</groupId><artifactId>app-batch</artifactId><version>${project.version}</version></dependency>
    <dependency><groupId>org.lib</groupId><artifactId>Fw-Mail</artifactId><version>${missing.prop}</version></dependency>
  </dependencies>""")
BATCH_POM = pom("app-batch", parent="<parent><groupId>org.example</groupId><artifactId>app-parent</artifactId>"
                "<version>2.1.0</version></parent>")
FW_UI_POM = pom("fw-ui", extra="<groupId>org.example.fw</groupId><version>2.0.0</version>")
PROFILE = {"gitlab_group": "grp/sub", "version_ref": {"templates": ["{artifactId}-{version}", "v{version}"]}}
GROUP = ["fw-core", "fw-ui", "fw-mail"]


class PomTest(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="rka-"))
        for rel, text in {"ws/app/pom.xml": ROOT_POM, "ws/app/app-web/pom.xml": WEB_POM,
                          "ws/app/app-batch/pom.xml": BATCH_POM, "ws/fw-ui/pom.xml": FW_UI_POM,
                          "ws/app/app-web/target/pom.xml": "<junk"}.items():
            p = self.tmp / rel
            p.parent.mkdir(parents=True, exist_ok=True)
            p.write_text(text, encoding="utf-8")
        self.pm = A.read_workspace([("", self.tmp / "ws")])

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def test_properties_parent_and_management(self):
        web = self.pm.resolved["app/app-web/pom.xml"]
        self.assertEqual((web["groupId"], web["version"]), ("org.example", "2.1.0"))     # parent에서 물려받음
        deps = {d["artifactId"]: d for d in web["dependencies"]}
        self.assertEqual(deps["fw-core"]["version"], "3.4.0")                             # 관리 버전 + 속성 치환
        self.assertEqual(deps["fw-core"]["version_from"], "dependencyManagement")
        self.assertEqual(deps["fw-ui"]["version"], "2.1.0")                               # ${project.version}
        self.assertEqual(web["unresolved_properties"], ["missing.prop"])
        self.assertEqual(self.pm.errors, [])                                              # target/ 은 읽지 않음
        self.assertIn("app/app-batch/pom.xml", web["modules"] + self.pm.resolved["app/pom.xml"]["modules"])

    def test_plan(self):
        pl = A.plan(self.pm, GROUP, PROFILE, refs={"fw-core": ["fw-core-3.4.0", "main"]})
        it = {i["artifactId"]: i for i in pl["internal"]}
        self.assertEqual(set(it), {"fw-core", "fw-ui"})                 # 작업 공간 자신의 모듈(app-batch)은 의존 아님
        self.assertEqual((it["fw-core"]["status"], it["fw-core"]["ref"], it["fw-core"]["version_unverified"]),
                         ("needed", "fw-core-3.4.0", False))
        self.assertEqual(it["fw-core"]["project"], "grp/sub/fw-core")
        self.assertEqual((it["fw-ui"]["status"], it["fw-ui"]["version_mismatch"]), ("present", True))
        self.assertEqual([e["artifactId"] for e in pl["external"]], ["Fw-Mail", "lib-json"])
        self.assertEqual(pl["near_names"][0]["project"], "fw-mail")      # 대소문자만 다른 이름은 사람 확인
        # 참조 목록을 받지 않으면 첫 후보를 쓰되 확인되지 않음으로 둔다
        pl2 = A.plan(self.pm, GROUP, PROFILE)
        self.assertTrue({i["artifactId"]: i for i in pl2["internal"]}["fw-core"]["version_unverified"])
        with self.assertRaises(A.AcquireError):
            A.plan(self.pm, GROUP, {})                                   # 그룹 경로는 프로필 값(코드에 없음)

    def test_api_reads_profile_from_source_config(self):
        from rulekit import api
        kit = self.tmp / "kit" / "skills" / "rule-audit"
        kit.mkdir(parents=True)
        (kit / "source.json").write_text(json.dumps({"dependencies": PROFILE}), encoding="utf-8")
        work = self.tmp / "w"
        r = api.code_deps(work, str(self.tmp / "ws"), [{"path": "grp/sub/fw-core"}, "fw-ui", "fw-mail"],
                          kit_root=self.tmp / "kit")
        self.assertTrue(r["ok"], r)
        self.assertEqual(r["counts"]["internal"], 2)
        self.assertTrue(Path(r["file"]).exists())
        (kit / "source.json").write_text("{}", encoding="utf-8")       # 그룹 경로가 설정에 없으면 거절
        self.assertFalse(api.code_deps(work, str(self.tmp / "ws"), GROUP, kit_root=self.tmp / "kit")["ok"])
        self.assertFalse(api.code_deps(work, str(self.tmp / "ws"), [], kit_root=self.tmp / "kit")["ok"])

    def test_snapshot_and_no_rule(self):
        self.assertTrue(A._ref_for("1.0-SNAPSHOT", "x", PROFILE["version_ref"], None)["version_unverified"])
        self.assertIsNone(A._ref_for("1.0", "x", {}, None)["ref"])


def _git(*args, cwd=None, data=None):
    return subprocess.run(["git", *args], cwd=cwd, input=data, capture_output=True, check=True).stdout


@unittest.skipUnless(shutil.which("git"), "git 없음")
class GitHashTest(unittest.TestCase):
    """blob·tree 해시를 git 자신이 만든 값과 대조한다."""

    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="rkg-"))
        _git("init", "-q", str(self.tmp))
        files = {"a.txt": b"hello\n", "dir/b.java": "class B {} // 한글\r\n".encode("cp949"),
                 "dir/sub/c.xml": b"<x/>", "dir-x": b"same prefix", "e": b""}
        for rel, data in files.items():
            p = self.tmp / rel
            p.parent.mkdir(parents=True, exist_ok=True)
            p.write_bytes(data)
        self.files = files
        _git("-c", "core.autocrlf=false", "add", "-A", cwd=self.tmp)
        self.root = _git("write-tree", cwd=self.tmp).decode().strip()
        listing = _git("ls-tree", "-r", "-t", self.root, cwd=self.tmp).decode().splitlines()
        self.items = []
        for ln in listing:
            meta, path = ln.split("\t", 1)
            mode, typ, sha = meta.split()
            self.items.append({"path": path, "name": path.rsplit("/", 1)[-1], "type": typ,
                               "mode": "040000" if typ == "tree" else mode, "id": sha})   # GitLab 표기

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def test_blob_and_tree(self):
        for rel, data in self.files.items():
            self.assertEqual(A.blob_sha(data), _git("hash-object", "--stdin", data=data).decode().strip(), rel)
        v = A.verify_listing(self.items, self.root, self.root)
        self.assertEqual(v["rejected"], [])
        self.assertEqual(set(v["blobs"]), set(self.files))

    def test_swapped_path_sha_rejected(self):
        items = [dict(i) for i in self.items]
        a = next(i for i in items if i["path"] == "dir/b.java")
        b = next(i for i in items if i["path"] == "dir/sub/c.xml")
        a["id"], b["id"] = b["id"], a["id"]
        v = A.verify_listing(items, self.root, self.root)
        self.assertNotIn("dir/b.java", v["blobs"])
        self.assertNotIn("dir/sub/c.xml", v["blobs"])
        self.assertIn("a.txt", v["blobs"])                    # 다른 디렉터리는 그대로
        with self.assertRaises(A.AcquireError):
            A.verify_listing(self.items, self.root, "0" * 40)   # 루트를 두 번 조회한 값이 다름

    def test_missing_item_rejects_dir(self):
        items = [i for i in self.items if i["path"] != "dir/b.java"]     # 쪽 하나가 빠진 트리 조회
        v = A.verify_listing(items, self.root, self.root)
        self.assertEqual({r["dir"] for r in v["rejected"]}, {"dir", "dir/sub"})   # 그 디렉터리와 그 아래가 떨어짐
        self.assertEqual(set(v["blobs"]), {"a.txt", "dir-x", "e"})

    def test_accept(self):
        v = A.verify_listing(self.items, self.root, self.root)["blobs"]
        raw = self.files["dir/b.java"]
        data, why = A.accept({"path": "dir/b.java", "content_base64": base64.b64encode(raw).decode()}, v)
        self.assertEqual((data, why), (raw, None))
        data, why = A.accept({"path": "dir/b.java", "content": raw.decode("cp949")}, v)   # 글자로 바꿔 받으면 바이트가 다름
        self.assertIsNone(data)
        self.assertIn("blob SHA 불일치", why)
        self.assertIn("검증된 트리", A.accept({"path": "nope", "content": "x"}, v)[1])

    def test_source_put_requires_verified_tree(self):
        work = self.tmp / "w"
        raw = self.files["a.txt"]
        files = [{"path": "a.txt", "content_base64": base64.b64encode(raw).decode()},
                 {"path": "dir/b.java", "content": "바뀐 내용"}]
        res = api.code_source_put(work, files, "grp/sub/app", "a1b2c3d4e5f6a7b8", "main", "2026-12-11T15:00:00+09:00",
                                  tree=self.items, root_tree_sha=self.root, root_tree_sha_check=self.root)
        self.assertEqual(res["written"], 1)
        self.assertEqual([r["path"] for r in res["refused"]], ["dir/b.java"])
        res = api.code_source_put(work, files[:1], "grp/sub/app", "a1b2c3d4e5f6a7b8", "main", "t")
        self.assertFalse(res["ok"])                            # 트리 검증 없이는 받지 않는다


if __name__ == "__main__":
    unittest.main()
