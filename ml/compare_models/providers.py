"""Model adapters for the separate experiment. Production MMA imports none of them."""

from __future__ import annotations

import json
import os
import stat
import subprocess
import tempfile
from pathlib import Path

import httpx
import jsonschema

from .packs import DATA, encoded

MODELS = {
    "giga708": "GigaChat/GigaChat-4-708B-A41",
    "giga37": "GigaChat/GigaChat-4-37B-A3",
    "qwen": "qwen4",
    "astra": "gpt-6.3-astra",
}
CLOUDRU = {"giga37", "giga708"}
URL = "https://foundation-models.api.cloud.ru/v1/chat/completions"
LOCAL = "http://127.0.0.1:18097/v1/chat/completions"
KEY_FILE = DATA / "cloudru.env"


def secret(path=KEY_FILE):
    # No shell, dotenv expansion, shared app environment or inherited proxy.
    try:
        with os.fdopen(os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)) as f:
            meta = os.fstat(f.fileno())
            if (
                not stat.S_ISREG(meta.st_mode)
                or meta.st_uid != os.getuid()
                or meta.st_mode & 0o077
                or meta.st_size > 8192
            ):
                raise ValueError(
                    "Для cloudru.env требуются права 600 и текущий владелец"
                )
            line = f.read().strip()
    except OSError:
        raise ValueError("Проверьте закрытый файл cloudru.env") from None
    name, _, value = line.partition("=")
    if (
        name != "CLOUDRU_API_KEY"
        or not value
        or not value.isascii()
        or not value.isprintable()
        or " " in value
        or any(t in value for t in "'\"")
    ):
        raise ValueError("Укажите Key Secret после CLOUDRU_API_KEY= в cloudru.env")
    return value


def validate(answer, schema):
    try:
        jsonschema.validate(answer, schema)
    except jsonschema.ValidationError:
        raise ValueError("Модель нарушила форму ответа") from None
    return answer


def astra(package):
    # Closed stdin, clean cwd, no service secrets, tools or saved context.
    env = {
        k: os.environ[k]
        for k in ("PATH", "HOME", "LANG", "LC_ALL", "CODEX_HOME")
        if k in os.environ
    }
    with tempfile.TemporaryDirectory(prefix="mma-test-") as tmp:
        schema = Path(tmp) / "format.json"
        schema.write_bytes(encoded(package["schema"]))
        proc = subprocess.run(
            [
                "codex",
                "exec",
                "--ephemeral",
                "--no-read-memories",
                "--no-subagents",
                "--skip-git-repo-check",
                "--sandbox",
                "read-only",
                "--ignore-user-config",
                "--disable",
                "shell_tool",
                "-c",
                'web_search="disabled"',
                "-c",
                'model_reasoning_effort="low"',
                "--model",
                MODELS["astra"],
                "--json",
                "--output-schema",
                str(schema),
                "-",
            ],
            input=package["prompt"].encode(),
            cwd=tmp,
            env=env,
            timeout=240,
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
            check=False,
        )
        events = [json.loads(s) for s in proc.stdout.splitlines() if s.strip()]
    if proc.returncode or not events or events[-1]["type"] != "turn.completed":
        raise ValueError("Сеанс Astra не завершён")
    messages = []
    for e in events:
        if e["type"] in ("turn.failed", "error"):
            raise ValueError("Ошибка сеанса Astra")
        if e["type"].startswith("item."):
            typ = e["item"]["type"]
            if typ not in ("reasoning", "agent_message"):
                raise ValueError("Сеанс Astra использовал постороннюю операцию")
            if typ == "agent_message" and e["type"] == "item.completed":
                messages.append(e["item"]["text"])
    if len(messages) != 1:
        raise ValueError("Ожидался один ответ Astra")
    return json.loads(messages[0]), events[-1].get("usage", {})


def call(model, package, *, transport=None):
    if model == "astra":
        answer, usage = astra(package)
    else:
        external = model in CLOUDRU
        headers = {"Authorization": "Bearer " + secret()} if external else {}
        body = {
            "model": MODELS[model],
            "messages": [{"role": "user", "content": package["prompt"]}],
            "max_tokens": 4096 if model == "giga37" else 2200,
            "stream": False,
            "response_format": {
                "type": "json_schema",
                "json_schema": {
                    "name": "assessment",
                    "strict": True,
                    "schema": package["schema"],
                },
            },
        }
        if model == "qwen":
            body.update(temperature=0, chat_template_kwargs={"enable_thinking": False})
        # Cloud.ru enables reasoning on 37B. Do not copy its reasoning into output.
        with httpx.Client(
            trust_env=False, follow_redirects=False, timeout=300, transport=transport
        ) as client:
            response = client.post(
                URL if external else LOCAL, headers=headers, json=body
            )
        if response.status_code != 200:
            raise ValueError(
                f"HTTP {response.status_code}. Проверьте доступ, лимит и название модели"
            )
        data = response.json()
        first = data["choices"][0]
        if first.get("finish_reason") != "stop" or first["message"].get("tool_calls"):
            raise ValueError("Получен неполный ответ или вызов инструмента")
        answer = json.loads(first["message"]["content"])
        usage = data.get("usage") or {}
    safe_usage = {
        k: v
        for k, v in usage.items()
        if isinstance(v, int)
        and k
        in {
            "input_tokens",
            "output_tokens",
            "prompt_tokens",
            "completion_tokens",
            "total_tokens",
        }
    }
    return validate(answer, package["schema"]), safe_usage
