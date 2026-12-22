import contextlib
import io
import json
import os
import subprocess
import sys
import tempfile
import unittest
import urllib.error
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from ops import release, smoke


class ReleaseTest(unittest.TestCase):
    def setUp(self):
        temp = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        self.source = temp / "app"
        pom = self.source / "expert/gateway/pom.xml"
        pom.parent.mkdir(parents=True)
        pom.touch()
        self.root = temp / "releases/demo"
        self.enterContext(patch.dict(os.environ, {
            "MMA_RELEASE_HOME": str(self.root.parent),
            "MMA_QWEN4_SHA256": "a" * 64,
            "MMA_QWEN27_SHA256": "b" * 64,
            "MMA_QWEN27_PORT": "11434",
        }, clear=True))
        self.addCleanup(os.umask, os.umask(0o077))
        self.enterContext(contextlib.redirect_stdout(io.StringIO()))
        self.enterContext(patch.object(release.subprocess, "run", side_effect=self.command))
        self.health = self.enterContext(patch.object(release.LOCAL, "open"))
        self.health.side_effect = lambda *a, **kw: io.BytesIO(b'{"busy":false}')
        self.switches = []
        self.stops = []
        self.failed = False

    def command(self, argv, *, cwd, **kwargs):
        tool, action, *_ = argv
        output = ""
        if tool == "git":
            self.assertEqual(cwd, self.source)
            self.assertIn(action, ("rev-parse", "status"))
            if action == "rev-parse":
                output = "1234abcd" * 5
        elif tool == "terraform":
            self.assertIn(action, ("init", "validate", "plan", "apply", "output"))
            if action == "plan":
                (cwd / "deploy.tfplan").touch()
            elif action == "output":
                profile = json.loads((cwd / "profile.tfvars.json").read_text())
                output = json.dumps(dict(profile, port=18181, origin="http://127.0.0.1:18181"))
        elif tool == "ansible-playbook":
            book = Path(argv[argv.index("--extra-vars") - 1]).name
            values = json.loads(argv[argv.index("--extra-vars") + 1])
            self.assertIn(book, ("build.yml", "switch.yml"))
            if book == "switch.yml":
                self.switches.append(values)
                if self.failed:
                    self.failed = False
                    raise subprocess.CalledProcessError(2, argv)
        elif tool == "docker" and action == "compose" and "down" in argv:
            self.assertEqual(argv[argv.index("--project-name") + 1], "mma-expert-demo")
            self.stops.append(Path(argv[argv.index("-f") + 1]).parent)
        else:
            self.fail(f"Unexpected command: {tool} {action}")
        return subprocess.CompletedProcess(argv, 0, stdout=output)

    def invoke(self, action="deploy", *flags):
        release.release(release.parse([action, "--source", str(self.source), *flags]))
        return release.versions(self.root)

    def test_plan_does_not_activate(self):
        self.assertEqual(self.invoke("plan"), [None, None])
        self.assertFalse(self.switches)
        self.assertEqual(list(self.root.iterdir()), [])

    def test_deploy_switch_model_and_manual_rollback(self):
        first, _ = self.invoke("deploy", "--live", "true")
        model = "qwen3.5:27b-q4_K_M"
        second, previous = self.invoke("deploy", "--live", "true", "--model", model)
        self.assertEqual(previous, first)
        self.assertNotEqual(first, second)
        self.assertEqual((second / "commit").read_text(), "1234abcd" * 5)
        spec = json.loads((second / "profile.tfvars.json").read_text())
        self.assertEqual((spec["llm_port"], spec["revision"]), (11434, "b" * 64))
        self.assertEqual(self.invoke("rollback"), [first, second])
        self.assertEqual([(v["model"], v["infer"]) for v in self.switches],
                         [("qwen4", True), (model, True), ("qwen4", False)])

    def test_busy_or_unknown_state_prevents_switch_and_stop(self):
        initial = self.invoke()
        for body in (b'{"busy":true}', b'{"ready":true}'):
            for action in ("deploy", "stop"):
                with self.subTest(action=action, body=body):
                    self.health.side_effect = lambda *a, **kw: io.BytesIO(body)
                    with self.assertRaisesRegex(ValueError, "jobs"):
                        self.invoke(action)
                    self.assertEqual(release.versions(self.root), initial)
                    self.assertEqual(len(self.switches), 1)
                    self.assertFalse(self.stops)

    def test_unavailable_worker_does_not_bypass_busy_check(self):
        initial = self.invoke()
        self.health.side_effect = urllib.error.HTTPError(
            "http://127.0.0.1:18181/health", 503, "", {}, io.BytesIO(b'{"busy":true}'))
        with self.assertRaisesRegex(ValueError, "jobs"):
            self.invoke("stop")
        self.assertEqual(release.versions(self.root), initial)
        self.assertFalse(self.stops)

    def test_failed_upgrade_restores_previous_without_inference(self):
        original = self.invoke("deploy", "--live", "true")
        self.failed = True
        with self.assertRaises(subprocess.CalledProcessError):
            self.invoke()
        self.assertEqual(release.versions(self.root), original)
        self.assertEqual(len(self.switches), 3)
        self.assertEqual(self.switches[-1], dict(self.switches[0], infer=False))
        self.assertFalse(self.stops)

    def test_failed_first_deploy_stops_candidate(self):
        self.failed = True
        with self.assertRaises(subprocess.CalledProcessError):
            self.invoke()
        self.assertEqual(release.versions(self.root), [None, None])
        self.assertEqual(self.stops, [Path(self.switches[0]["directory"])])

    def test_stop_is_idempotent_and_reversible(self):
        current, _ = self.invoke()
        self.assertFalse(self.switches[0]["infer"])
        self.assertEqual(self.invoke("stop"), [None, current])
        self.assertEqual(self.invoke("stop"), [None, current])
        self.assertEqual(self.stops, [current])
        self.assertEqual(self.invoke("rollback"), [current, None])
        self.assertFalse(self.switches[-1]["infer"])

    def test_invalid_profiles_are_rejected_before_switch(self):
        with contextlib.redirect_stderr(io.StringIO()), self.assertRaises(SystemExit) as error:
            self.invoke("deploy", "--model", "unknown")
        self.assertEqual(error.exception.code, 2)
        for option in ("--gliner", "--nli"):
            with self.assertRaises(ValueError):
                self.invoke("deploy", option, "true")
        os.environ["MMA_QWEN4_SHA256"] = "invalid"
        with self.assertRaises(ValueError):
            self.invoke("deploy", "--live", "true")
        self.assertFalse(self.switches)


class SmokeTest(unittest.TestCase):
    def setUp(self):
        self.args = SimpleNamespace(port=18180, origin="https://example.test", model="qwen4",
                                    infer=False, live=True)
        self.client = smoke.Gateway(self.args.port, self.args.origin)
        self.enterContext(contextlib.redirect_stdout(io.StringIO()))
        self.enterContext(patch.object(smoke.time, "sleep"))
        self.connect = self.enterContext(patch.object(smoke.http.client, "HTTPConnection"))
        self.connection = self.connect.return_value
        self.health = {"ready": True, "busy": False, "model": "qwen4", "liveEnabled": True}

    def response(self, status, body=b"", cookie=""):
        payload = body if isinstance(body, bytes) else json.dumps(body).encode()
        return SimpleNamespace(status=status, read=lambda n: payload[:n], getheader=lambda *args: cookie)

    def report(self):
        def item(key, status, *sources):
            return dict(key=key, status=status, text=key, sources=list(sources))

        delivery = item("delivery", "confirmed", 1, 2)
        plan = item("plan", "planned", 1)
        return {"model": "qwen4", "versions": [
            dict(version=1, items=[delivery, plan, item("payment", "unconfirmed", 1, 3)], request="Оплата"),
            dict(version=2, items=[delivery, plan, item("payment", "confirmed", 3, 4)], request=""),
        ]}

    def test_rejects_wrong_running_model(self):
        self.connection.getresponse.return_value = self.response(200, dict(self.health, model="wrong"))
        with self.assertRaises(smoke.CheckFailed):
            self.client.wait(self.args)
        self.connection.request.assert_called_once()

    def test_inference_requires_both_flags_and_checks_logout(self):
        for live, infer in ((False, True), (True, False), (True, True)):
            with self.subTest(live=live, infer=infer):
                self.connect.reset_mock()
                self.args.live, self.args.infer = live, infer
                active = dict(active=True, status="idle", model="qwen4", liveEnabled=live)
                inactive = self.response(200, {"active": False})
                responses = [
                    self.response(503), self.response(200, dict(self.health, liveEnabled=live)),
                    self.response(200, b"<script>MacroMind</script>"), inactive,
                    *[self.response(401) for _ in range(5)],
                    self.response(200, active, "test=opaque; HttpOnly; Secure; SameSite=Strict"),
                    self.response(200, self.report()),
                    *[self.response(200, b"%PDF-1.4\n%%EOF") for _ in range(4)],
                ]
                if live and infer:
                    responses.extend([self.response(202, dict(active, status="queued")),
                                      self.response(200, dict(active, status="done", report=self.report()))])
                responses.extend([self.response(204), inactive, self.response(401)])
                self.connection.getresponse.side_effect = responses
                smoke.run(self.args)
                self.assertTrue(all(c.args == ("127.0.0.1", self.args.port) for c in self.connect.call_args_list))
                requests = self.connection.request.call_args_list
                self.assertEqual(sum(c.args == ("POST", "/api/demo/run") for c in requests), int(live and infer))
                self.assertEqual(requests[-3].args, ("DELETE", smoke.SESSION))
                self.assertEqual(requests[-3].kwargs["headers"]["Cookie"], "test=opaque")
                self.assertEqual(requests[-1].args, ("GET", smoke.DOCUMENTS + "1"))

    def test_rejects_unsupported_payment_or_repeated_request(self):
        report = self.report()
        second = report["versions"][1]
        second["request"] = "Оплата"
        with self.assertRaises(smoke.CheckFailed):
            smoke.verify_report(report, live=True)
        second["request"] = ""
        second["items"][-1]["sources"] = [1, 3]
        with self.assertRaises(smoke.CheckFailed):
            smoke.verify_report(report, live=True)


if __name__ == "__main__":
    unittest.main()
