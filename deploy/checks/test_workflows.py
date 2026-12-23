import subprocess
import unittest
from pathlib import Path

import yaml


ROOT = Path(__file__).resolve().parents[2]
CHECKS = ROOT / ".github/workflows/expert-checks.yml"
RELEASE = ROOT / "deploy/release.yml"


class WorkflowTest(unittest.TestCase):
    def test_pull_requests_have_no_deployment_target(self):
        raw = CHECKS.read_text()
        workflow = yaml.safe_load(raw)
        self.assertEqual(set(workflow["on"]), {"pull_request", "workflow_dispatch"})
        self.assertEqual(workflow["permissions"], {"contents": "read"})
        for job in workflow["jobs"].values():
            self.assertEqual(job["runs-on"], "ubuntu-24.04")
        for value in ("secrets.", "self-hosted", "MMA_APPROVED_SHA", "MMA_DEMO_HOST", "--target production"):
            self.assertNotIn(value, raw)

    def test_release_is_private_manual_and_pinned(self):
        raw = RELEASE.read_text()
        workflow = yaml.safe_load(raw)
        self.assertEqual(set(workflow["on"]), {"workflow_dispatch"})
        job = workflow["jobs"]["release"]
        for condition in ("github.event.repository.private == true", "github.ref == 'refs/heads/main'",
                          "github.repository == vars.MMA_CONTROL_REPOSITORY"):
            self.assertIn(condition, job["if"])
        self.assertIn("vars.MMA_RUNNER_LABEL", str(job["runs-on"]))
        for check in ("vars.MMA_APP_REPOSITORY", "vars.MMA_APPROVED_SHA", "git merge-base --is-ancestor",
                      'git checkout --detach "$APPROVED"'):
            self.assertIn(check, raw)
        self.assertNotIn("secrets.", raw)

    def test_actions_and_shell(self):
        for path in (CHECKS, RELEASE):
            workflow = yaml.safe_load(path.read_text())
            for job in workflow["jobs"].values():
                for step in job["steps"]:
                    if "uses" in step:
                        self.assertRegex(step["uses"], r"^actions/checkout@[a-f0-9]{40}$")
                        self.assertFalse(step["with"]["persist-credentials"])
                    if "run" in step:
                        self.assertNotIn("${{", step["run"])
                        subprocess.run(["bash", "-n", "-c", step["run"]], check=True)
