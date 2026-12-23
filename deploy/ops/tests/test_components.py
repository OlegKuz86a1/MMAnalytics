import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from ops import release


class ComponentsTest(unittest.TestCase):
    def setUp(self):
        self.temp = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        self.root = self.temp / "demo"
        self.root.mkdir(mode=0o700)
        self.active = self.root / ("a" * 12 + "-1")
        self.active.mkdir()
        self.source = self.temp / "app"
        pom = self.source / "expert/gateway/pom.xml"
        pom.parent.mkdir(parents=True)
        pom.touch()
        self.enterContext(patch.dict(os.environ, {"MMA_RELEASE_HOME": str(self.temp),
                                                 "MMA_QWEN4_SHA256": "c" * 64}, clear=True))
        spec = release.settings(release.parse(["plan", "--live", "true"]), self.active.name)
        self.stack = {"name": "mma-expert-demo", "services": {
            name: {"image": f"mma-expert-{name}:{self.active.name}"} for name in release.COMPONENTS
        }}
        self.stack["services"]["model"] = {"image": "nginx:1.28-alpine"}
        for path, obj in {
            "profile.tfvars.json": spec,
            "release.json": dict(spec, origin="http://127.0.0.1:18181", port=18181),
            "compose.json": self.stack,
            "sources.json": {name: "a" * 40 for name in release.COMPONENTS},
        }.items():
            (self.active / path).write_text(json.dumps(obj))
        (self.active / "model.conf").write_text("unchanged")
        release.record(self.root, self.active, None)
        self.addCleanup(os.umask, os.umask(0o077))
        self.enterContext(patch.object(release, "run", side_effect=lambda *a, **k: "b" * 40 if "rev-parse" in a else ""))
        self.play = self.enterContext(patch.object(release, "play"))
        self.idle = self.enterContext(patch.object(release, "ensure_idle"))

    def invoke(self, name, action="deploy"):
        release.release(release.parse([action, "--source", str(self.source), "--component", name]))
        return release.versions(self.root)

    def test_isolated_update_and_rollback(self):
        for name in release.COMPONENTS:
            with self.subTest(name=name):
                self.play.reset_mock()
                new, previous = self.invoke(name)
                self.assertEqual(previous, self.active)
                stack = json.loads((new / "compose.json").read_text())
                self.assertEqual(stack["services"][name].pop("image"), f"mma-expert-{name}:{new.name}")
                stack["services"][name].update(self.stack["services"][name])
                self.assertEqual(self.stack, stack)
                self.assertEqual((new / "model.conf").read_text(), "unchanged")
                self.assertEqual(json.loads((new / "sources.json").read_text()),
                                 {key: ("b" if key == name else "a") * 40 for key in release.COMPONENTS})
                self.assertEqual(self.invoke("all", "rollback"), [self.active, new])
                self.assertEqual([x.args[0] for x in self.play.call_args_list], ["build.yml", "switch.yml", "switch.yml"])
                self.assertEqual({x.kwargs["component"] for x in self.play.call_args_list}, {name})
                self.assertTrue(all(x.kwargs["live"] for x in self.play.call_args_list))
                self.assertFalse(self.play.call_args_list[-1].kwargs["infer"])

    def test_partial_plan_has_no_side_effects(self):
        self.assertEqual(self.invoke("worker", "plan"), [self.active, None])
        self.assertFalse(self.play.called)
        self.assertFalse(self.idle.called)

    def test_failed_upgrade_restores_only_selected_component(self):
        self.play.side_effect = [None, subprocess.CalledProcessError(1, ["smoke"]), None]
        with self.assertRaises(subprocess.CalledProcessError):
            self.invoke("worker")
        self.assertEqual(release.versions(self.root), [self.active, None])
        last = self.play.call_args_list[-1]
        self.assertEqual((last.args[0], last.kwargs["component"], last.kwargs["directory"]),
                         ("switch.yml", "worker", str(self.active)))

    def test_must_bootstrap_and_validate_sources(self):
        (self.active / "sources.json").write_text(json.dumps({key: "c" * 40 for key in release.COMPONENTS}))
        with self.assertRaisesRegex(ValueError, "mismatch"):
            self.invoke("worker")
        release.record(self.root, None, self.active)
        with self.assertRaisesRegex(ValueError, "all services"):
            self.invoke("inference")
        self.assertFalse(self.play.called)

    def test_workspace_credentials_and_profile(self):
        args = release.parse(["plan", "--target", "workspace", "--live", "true"])
        self.assertTrue(release.settings(args, self.active.name)["persistent"])
        for flag, value in (("--live", "false"), ("--nli", "true"), ("--gliner", "true")):
            with self.assertRaises(ValueError):
                release.settings(release.parse(["plan", "--target", "workspace", "--live", "true", flag, value]),
                                 self.active.name)
        root = self.temp / "workspace"
        root.mkdir(mode=0o700)
        release.create_credentials(root, "workspace")
        folder = root / "credentials"
        self.assertIn("@db:5432/mma_audit", (folder / "workspace_db").read_text())
        self.assertIn("127.0.0.1:15434", (folder / "audit.env").read_text())
        self.assertIn((folder / "workspace_hmac").read_text(), (folder / "audit.env").read_text())
        key = (folder / "workspace_key").read_text()
        self.assertNotEqual(key, (folder / "workspace_password").read_text())
        self.assertNotEqual(key, (folder / "workspace_hmac").read_text())
        release.create_credentials(root, "workspace")
        self.assertEqual(key, (folder / "workspace_key").read_text())
        self.assertEqual([], release.provider_files(root))
        path = folder / "provider_checko"
        path.write_text("test-only")
        with self.assertRaises(ValueError):
            release.provider_files(root)
        path.chmod(0o444)
        self.assertEqual(["checko"], release.provider_files(root))
