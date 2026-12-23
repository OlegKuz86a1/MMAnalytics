import importlib.util
import io
import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

FILE = Path(__file__).resolve().parents[1] / "monitoring" / "setup.py"
SPEC = importlib.util.spec_from_file_location("monitoring_setup", FILE)
setup = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(setup)


class MonitoringTest(unittest.TestCase):
    def setUp(self):
        self.base = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.enterContext(patch.object(setup, "install", return_value=self.base / "release"))
        self.proc = self.enterContext(patch.object(setup, "process"))
        self.enterContext(patch.object(Path, "home", return_value=self.base))
        self.addCleanup(os.umask, os.umask(0o077))

    def test_graphs_use_separate_sources_and_local_ports(self):
        setup.prometheus(self.base)
        unit = (self.base / ".config/systemd/user/mma-prometheus.service").read_text()
        self.assertIn("--web.listen-address=127.0.0.1:9090", unit)
        self.assertIn("--storage.tsdb.retention.size=2GB", unit)
        self.assertIn("--storage.tsdb.retention.time=15d", unit)
        setup.grafana(self.base)
        config = (self.base / "grafana.ini").read_text()
        self.assertIn("http_addr = 127.0.0.1", config)
        self.assertIn("[auth.anonymous]\nenabled = false", config)
        self.assertIn("allow_sign_up = false", config)
        self.assertIn("mma-prometheus", (self.base / "provisioning/datasources/gpu.yaml").read_text())
        self.assertEqual(len(json.loads((self.base / "dashboards/gpu.json").read_text())["panels"]), 11)
        self.assertFalse((self.base / "dashboards/dashboard.json").exists())
        self.assertFalse((self.base / "credentials/audit.env").exists())
        admin = self.base / "credentials/admin"
        self.assertEqual(admin.stat().st_mode & 0o777, 0o600)
        old = admin.read_bytes()
        setup.grafana(self.base)
        self.assertTrue(old == admin.read_bytes())
        self.assertNotIn(old.decode().strip(), config)

    def test_read_only_audit_requires_dedicated_credential(self):
        setup.grafana(self.base)
        with patch.object(setup.sys, "stdin", io.StringIO("invalid")), self.assertRaises(SystemExit):
            setup.audit(self.base, 15432)
        with patch.object(setup.sys, "stdin", io.StringIO("a"*64)):
            setup.audit(self.base, 15432)
        env = self.base / "credentials/audit.env"
        self.assertEqual(env.stat().st_mode & 0o777, 0o600)
        self.assertIn("127.0.0.1:15432", env.read_text())
        source = (self.base / "provisioning/datasources/audit.yaml").read_text()
        self.assertIn("user: mma_grafana", source)
        self.assertIn("isDefault: false", source)
        self.assertNotIn("a" * 64, source)
        self.assertTrue((self.base / "dashboards/dashboard.json").exists())
        sql = (setup.CHARTS / "prepare.sql").read_text()
        self.assertIn("default_transaction_read_only = on", sql)
        self.assertIn("GRANT SELECT ON observability.events, observability.runs, observability.findings", sql)
        for column in ["source_ip", "actor_id", "document_sha256", "object_key", "document_id", "project_id"]:
            self.assertNotIn(column, sql)

    def test_no_overwriting_unrelated_unit(self):
        path = self.base / ".config/systemd/user/mma-prometheus.service"
        path.parent.mkdir(parents=True)
        path.write_text("local")
        with self.assertRaises(SystemExit):
            setup.prometheus(self.base)
        self.assertEqual(path.read_text(), "local")

    def test_no_password_reset_after_loss(self):
        setup.grafana(self.base)
        (self.base / "data/grafana.db").touch()
        (self.base / "credentials/key").unlink()
        with self.assertRaises(SystemExit):
            setup.grafana(self.base)
