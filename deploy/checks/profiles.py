import json
import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from ops import release


def check(target, port, model, live):
    flags = ["plan", "--target", target, "--model", model, "--live", str(live).lower()]
    if live:
        flags.extend(["--gliner", "true", "--nli", "true"])
    values = {
        "MMA_DEMO_HOST": "demo.example.org",
        "MMA_QWEN27_PORT": str(port),
        "MMA_QWEN4_PORT": str(port),
        "MMA_QWEN27_SHA256": "a" * 64,
        "MMA_QWEN4_SHA256": "b" * 64,
        "MMA_WEIGHTS_DIR": "/opt/example/models",
    }
    with patch.dict(os.environ, values), tempfile.TemporaryDirectory() as temp:
        path = Path(temp)
        spec = release.settings(release.parse(flags), "123456abcdef-1")
        release.render(path, spec, True)
        filename = path / "compose.json"
        compose = ["docker", "compose"] if shutil.which("docker") else ["compose"]
        subprocess.run([*compose, "-f", str(filename), "config", "--quiet"], check=True)
        stack = json.loads(filename.read_text())
        services = stack["services"]
        expected_port = 18181 if target == "demo" else 18180
        assert services["gateway"]["ports"] == [f"127.0.0.1:{expected_port}:8080"]
        assert services["gateway"]["environment"]["DEMO_SECURE_COOKIE"] == str(target == "production").lower()
        assert all(service["read_only"] for service in services.values())
        assert not any("ports" in service for key, service in services.items() if key != "gateway")
        if not live:
            assert set(services) == {"gateway"}
            return
        assert set(services) == {"gateway", "worker", "model", "loopback"}
        assert stack["networks"]["analysis"]["internal"]
        assert services["worker"]["networks"] == ["analysis"]
        assert services["worker"]["environment"]["DEMO_ENGINE"] == ("ollama" if port == 11434 else "openai")
        assert all(mount["read_only"] for mount in services["worker"]["volumes"])
        relay = (path / "loopback.conf").read_text()
        assert "listen unix:/bus/model.sock;" in relay
        assert f"server 127.0.0.1:{port};" in relay
        assert ("location = /api/chat " if port == 11434 else "location = /v1/chat/completions ") in relay


if __name__ == "__main__":
    check("demo", 8090, "qwen4", False)
    check("demo", 8090, "qwen4", True)
    check("production", 11434, "qwen3.5:27b-q4_K_M", True)
