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


def check(target, port, model, live, persistent):
    flags = ["plan", "--target", target, "--model", model, "--live", str(live).lower()]
    workspace = target == "workspace"
    if live and not workspace:
        flags.extend(["--gliner", "true", "--nli", "true"])
    values = {
        "MMA_PERSISTENCE": str(persistent).lower(),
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
        if workspace:
            spec["providers_enabled"] = ["checko", "tavily"]
        release.render(path, spec, True)
        filename = path / "compose.json"
        compose = ["docker", "compose"] if shutil.which("docker") else ["compose"]
        subprocess.run([*compose, "-f", str(filename), "config", "--quiet"], check=True)
        stack = json.loads(filename.read_text())
        services = stack["services"]
        expected_port = 18182 if workspace else 18181 if target == "demo" else 18180
        assert services["gateway"]["ports"] == [f"127.0.0.1:{expected_port}:8080"]
        assert services["gateway"]["environment"]["DEMO_SECURE_COOKIE"] == str(target == "production").lower()
        assert all(service["read_only"] for service in services.values())
        assert not any("ports" in service for key, service in services.items() if key not in {"gateway", "db"})
        assert json.loads((path / "release.json").read_text())["prepare_reader"] == persistent
        assert (path / "prepare.sql").is_file() == persistent
        assert not (path / "grafana").exists()
        if persistent:
            assert services["db"]["ports"] == [f"127.0.0.1:{15434 if workspace else 15433 if target == 'demo' else 15432}:5432"]
            assert stack["networks"]["storage"]["internal"]
            assert all("storage" in services[name]["networks"] for name in ("redis", "gateway", "minio", "db"))
            assert set(stack["volumes"]) == {"db_data", "object_data", "redis_data"} | ({"bus"} if live else set()) | ({"workspace_data"} if workspace else set())
            assert services["gateway"]["environment"]["MMA_PERSISTENCE"] == "true"
            assert set(services["gateway"]["secrets"]) == {"db_gateway", "redis_password", "s3_access", "s3_secret"} | ({"workspace_password", "workspace_key"} if workspace else set())
            assert all(value["file"] == "../credentials/" + key for key, value in stack["secrets"].items())
            assert (path / "init.sql").exists()
            assert {k for k, v in services.items() if "db_grafana" in v.get("secrets", [])} == {"db"}
            assert set(stack["secrets"]) == {key for service in services.values() for key in service.get("secrets", [])}
            assert (path / "prepare.sql").read_bytes() == (release.OPS / "grafana/prepare.sql").read_bytes()
            services = {k: v for k, v in services.items() if k not in {"db", "redis", "minio", "provision"}}
        else:
            assert not stack["secrets"] and "storage" not in stack["networks"]
            assert not services["gateway"]["secrets"] and not (path / "init.sql").exists()
        if not live:
            assert set(services) == {"gateway"}
            return
        assert set(services) == {"gateway", "worker", "inference", "model", "loopback"}
        assert stack["networks"]["analysis"]["internal"]
        assert set(services["worker"]["networks"]) == {"analysis", "inference_api"} | ({"audit", "sources"} if workspace else set())
        assert set(services["inference"]["networks"]) == {"inference_api", "runtime"}
        assert services["model"]["networks"] == ["runtime"]
        assert all(stack["networks"][net]["internal"] for net in ("runtime", "inference_api"))
        assert not set(services["inference"]["networks"]).intersection(services["gateway"]["networks"])
        assert "DEMO_LLM_URL" not in services["worker"]["environment"]
        assert services["worker"]["environment"]["MMA_INFERENCE_URL"] == "http://inference:8100"
        if workspace:
            assert services["worker"]["volumes"] == ["workspace_data:/data"]
            assert set(services["worker"]["secrets"]) == {"workspace_key", "workspace_db", "workspace_hmac", "provider_checko", "provider_tavily"}
            assert services["worker"]["environment"]["MMA_DECK_CHECKO_API_KEY_FILE"] == "/run/secrets/provider_checko"
            assert services["gateway"]["environment"]["MMA_WORKSPACE_ENABLED"] == "true"
        else:
            assert "MMA_WORKSPACE_ENABLED" not in services["gateway"]["environment"]
            assert not services["worker"]["volumes"] and not services["worker"]["secrets"]
        assert services["inference"]["environment"]["DEMO_ENGINE"] == ("ollama" if port == 11434 else "openai")
        assert all(mount["read_only"] for mount in services["inference"]["volumes"])
        relay = (path / "loopback.conf").read_text()
        assert "listen unix:/bus/model.sock;" in relay
        assert f"server 127.0.0.1:{port};" in relay
        assert ("location = /api/chat " if port == 11434 else "location = /v1/chat/completions ") in relay


if __name__ == "__main__":
    check("demo", 8090, "qwen4", False, False)
    check("demo", 8090, "qwen4", False, True)
    check("demo", 8090, "qwen4", True, False)
    check("production", 11434, "qwen3.5:27b-q4_K_M", True, True)
    check("workspace", 8090, "qwen4", True, True)
