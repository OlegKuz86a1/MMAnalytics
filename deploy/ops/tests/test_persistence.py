import json
import os
import re
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from ops import release


class PersistenceTest(unittest.TestCase):
    def setUp(self):
        self.temp = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.root = self.temp / "demo"
        self.root.mkdir(mode=0o700)
        self.enterContext(patch.dict(os.environ, {"MMA_DEMO_HOST": "demo.example.org"}, clear=True))
        self.docker = self.enterContext(patch.object(release, "run", return_value=""))

    def test_isolated_default_profiles(self):
        def persistent(name):
            args = release.parse(["plan", "--target", name])
            return release.settings(args, "123456abcdef-1")["persistent"]

        self.assertFalse(persistent("demo"))
        self.assertTrue(persistent("production"))
        os.environ["MMA_PERSISTENCE"] = "true"
        self.assertTrue(persistent("demo"))
        os.environ["MMA_PERSISTENCE"] = "false"
        self.assertFalse(persistent("production"))
        os.environ["MMA_PERSISTENCE"] = "unsafe"
        with self.assertRaises(ValueError):
            persistent("production")

    def test_first_run_and_redeployment_keep_credentials(self):
        release.create_credentials(self.root, "demo")
        folder = self.root / "credentials"
        before = {p.name: p.read_bytes() for p in folder.iterdir()}
        self.assertEqual(folder.stat().st_mode & 0o777, 0o700)
        self.assertEqual((folder / "audit.env").stat().st_mode & 0o777, 0o600)
        self.assertEqual((folder / "db_grafana").stat().st_mode & 0o777, 0o444)
        self.assertIsNotNone(re.fullmatch(rb"[0-9a-f]{64}", before["db_grafana"]))
        self.assertFalse({"grafana_admin", "grafana_key"} & before.keys())
        self.assertFalse(before["db_grafana"] in before["audit.env"])
        self.assertTrue(b"127.0.0.1:15433/mma_audit" in before["audit.env"])
        self.assertTrue(before["db_writer"] in before["audit.env"])
        self.assertFalse(before["db_gateway"] in before["audit.env"])
        self.assertTrue(before["redis_password"] in before["redis_config"])
        self.assertEqual(len(set(before.values())), len(before))
        release.create_credentials(self.root, "demo")
        self.assertTrue(before == {p.name: p.read_bytes() for p in folder.iterdir()})
        self.docker.assert_called_once()
        separate = self.temp / "production"
        separate.mkdir(mode=0o700)
        release.create_credentials(separate, "production")
        prod = (separate / "credentials/audit.env").read_bytes()
        self.assertTrue(b"127.0.0.1:15432/mma_audit" in prod)
        self.assertFalse(before["db_writer"] in prod)
        self.assertTrue(before["db_grafana"] != (separate / "credentials/db_grafana").read_bytes())
        key = re.search(rb"(?m)^MMA_AUDIT_HMAC_KEY=([0-9a-f]{64})$", before["audit.env"])
        self.assertIsNotNone(key)
        self.assertFalse(key[1] in prod)
        self.assertTrue(b"MMA_AUDIT_HMAC_KEY=" in prod)

    def test_upgrade_adds_only_database_reader_key_and_rollback_accepts_legacy(self):
        release.create_credentials(self.root, "demo")
        folder = self.root / "credentials"
        reader = folder / "db_grafana"
        reader.unlink()
        original = {p.name: p.read_bytes() for p in folder.iterdir()}
        legacy = self.root / "123456abcdef-1"
        legacy.mkdir()
        profile = dict(release=legacy.name, persistent=True, live=False, model="qwen4",
                       port=18181, origin="http://127.0.0.1:18181")
        (legacy / "release.json").write_text(json.dumps(profile))
        release.record(self.root, legacy, None)
        release.create_credentials(self.root, "demo")
        self.assertTrue(original == {p.name: p.read_bytes() for p in folder.iterdir() if p != reader})
        upgraded = reader.read_bytes()
        self.assertIsNotNone(re.fullmatch(rb"[0-9a-f]{64}", upgraded))
        release.create_credentials(self.root, "demo")
        self.assertTrue(reader.read_bytes() == upgraded)
        current = self.root / "123456abcdef-2"
        current.mkdir()
        profile.update(release=current.name, prepare_reader=True)
        (current / "release.json").write_text(json.dumps(profile))
        with patch.object(release, "play") as play:
            with self.assertRaisesRegex(ValueError, "setup script"):
                release.change(current, "demo", False)
            play.assert_not_called()
            (current / "prepare.sql").write_text("SELECT 1;")
            release.change(current, "demo", False)
            self.assertTrue(play.call_args.kwargs["prepare_reader"])
            release.change(legacy, "demo", False)
            self.assertFalse(play.call_args.kwargs["prepare_reader"])
        release.record(self.root, legacy, current)
        reader.unlink()
        with self.assertRaisesRegex(ValueError, "reader credential"):
            release.create_credentials(self.root, "demo")
        self.assertFalse(reader.exists())

    def test_invalid_reader_key_is_never_replaced(self):
        release.create_credentials(self.root, "demo")
        reader = self.root / "credentials/db_grafana"
        reader.unlink()
        reader.write_bytes(b"A" * 64)
        reader.chmod(0o444)
        with self.assertRaisesRegex(ValueError, "reader credential"):
            release.create_credentials(self.root, "demo")
        self.assertTrue(reader.read_bytes() == b"A" * 64)
        reader.unlink()
        reader.symlink_to(self.temp / "missing")
        with self.assertRaisesRegex(ValueError, "reader credential"):
            release.create_credentials(self.root, "demo")
        self.assertTrue(reader.is_symlink())

    def test_existing_env_gains_a_key_once(self):
        release.create_credentials(self.root, "demo")
        env = self.root / "credentials/audit.env"
        original = env.read_bytes().split(b"\n")[0]
        env.write_bytes(original)
        release.create_credentials(self.root, "demo")
        updated = env.read_bytes()
        self.assertTrue(updated.startswith(original + b"\nMMA_AUDIT_HMAC_KEY="))
        self.assertEqual(updated.count(b"MMA_AUDIT_HMAC_KEY="), 1)
        self.assertEqual(env.stat().st_mode & 0o777, 0o600)
        release.create_credentials(self.root, "demo")
        self.assertTrue(updated == env.read_bytes())

    def test_invalid_key_does_not_replace_credentials(self):
        release.create_credentials(self.root, "demo")
        env = self.root / "credentials/audit.env"
        invalid = env.read_bytes() + b"MMA_AUDIT_HMAC_KEY=\n"
        env.write_bytes(invalid)
        with self.assertRaisesRegex(ValueError, "Duplicate"):
            release.create_credentials(self.root, "demo")
        self.assertTrue(invalid == env.read_bytes())

    def test_production_toggle_keeps_credentials_and_never_deletes_volumes(self):
        source = self.temp / "app"
        pom = source / "expert/gateway/pom.xml"
        pom.parent.mkdir(parents=True)
        pom.touch()
        root = self.temp / "production"
        root.mkdir(mode=0o700)

        def render(directory, spec, apply):
            (directory / "release.json").write_text(json.dumps(dict(spec, origin="https://demo.example.org", port=18180)))

        def run(*cmd, **kwargs):
            if cmd[:2] == ("git", "rev-parse"):
                return "a" * 40
            return ""

        self.docker.side_effect = run
        self.enterContext(patch.object(release, "render", side_effect=render))
        self.enterContext(patch.object(release, "ensure_idle"))
        self.enterContext(patch.object(release, "play"))
        self.addCleanup(os.umask, os.umask(0o077))
        os.environ["MMA_RELEASE_HOME"] = str(self.temp)
        args = release.parse(["deploy", "--source", str(source), "--target", "production"])

        def credentials():
            return {f.name: f.read_bytes() for f in (root / "credentials").iterdir()}

        release.release(args)
        original = credentials()
        self.assertTrue("audit.env" in original)
        for enabled in (False, True):
            os.environ["MMA_PERSISTENCE"] = str(enabled).lower()
            release.release(args)
            current, prior = release.versions(root)
            self.assertEqual(release.read_profile(current)["persistent"], enabled)
            self.assertEqual(release.read_profile(prior)["persistent"], not enabled)
            self.assertTrue(original == credentials())
        release.release(release.parse(["stop", "--target", "production"]))
        self.assertTrue(original == credentials())
        down = self.docker.call_args.args
        self.assertIn("down", down)
        self.assertNotIn("--volumes", down)
        self.assertNotIn("-v", down)
        release.release(release.parse(["rollback", "--target", "production"]))
        self.assertTrue(original == credentials())

    def test_missing_secret_requires_restore(self):
        release.create_credentials(self.root, "demo")
        key = self.root / "credentials/db_gateway"
        key.unlink()
        reader = self.root / "credentials/db_grafana"
        reader.unlink()
        with self.assertRaisesRegex(ValueError, "Restore"):
            release.create_credentials(self.root, "demo")
        self.assertFalse(key.exists())
        self.assertFalse(reader.exists())

    def test_existing_volume_without_credentials_requires_restore(self):
        self.docker.return_value = "mma-expert-demo_db_data"
        with self.assertRaisesRegex(ValueError, "Restore"):
            release.create_credentials(self.root, "demo")
        self.assertFalse((self.root / "credentials").exists())

    def test_rejects_checkout_and_readable_directory(self):
        self.root.chmod(0o755)
        with self.assertRaisesRegex(ValueError, "Protect"):
            release.create_credentials(self.root, "demo")
        self.root.chmod(0o700)
        (self.temp / ".git").mkdir()
        with self.assertRaisesRegex(ValueError, "Git"):
            release.create_credentials(self.root, "demo")
        self.assertFalse((self.root / "credentials").exists())


if __name__ == "__main__":
    unittest.main()
