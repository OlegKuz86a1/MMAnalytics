from __future__ import annotations

import asyncio
import hmac
import os
import re
from ipaddress import ip_network
from pathlib import Path

from starlette.authentication import SimpleUser
from starlette.datastructures import Headers
from starlette.responses import JSONResponse

from osint_agent import main
from osint_agent.api import pitchdeck
from osint_agent.pitchdeck.private import secret, workspace_inference
from osint_agent.processing_jobs import JobQueue


def _network(raw):
    try:
        net = ip_network(raw)
        if net.prefixlen == (24 if net.version == 4 else 48):
            return str(net)
    except ValueError:
        pass
    return None


class Gateway:
    def __init__(self, app, *, key, jobs):
        self.app = app
        self.key = key
        self.jobs = jobs
        self.active = 0

    async def health(self):
        try:
            status = await asyncio.wait_for(pitchdeck.model_status(), timeout=3)
            ready = bool(
                self.jobs.running
                and status.get("model") == "qwen4"
                and status.get("model_installed")
            )
        except asyncio.TimeoutError:
            ready = False
        return JSONResponse(
            dict(
                service="processing",
                ready=ready,
                status="ok" if ready else "unavailable",
                model="qwen4",
                active=self.active + self.jobs.active(),
            ),
            status_code=200 if ready else 503,
        )

    async def __call__(self, scope, receive, send):
        if scope["type"] == "lifespan":
            return await self.app(scope, receive, send)
        if scope["type"] != "http":
            return await send({"type": "websocket.close", "code": 1008})
        if scope["method"] == "GET" and scope["path"] == "/health":
            response = await self.health()
            return await response(scope, receive, send)
        headers = Headers(scope=scope)
        keys = headers.getlist("x-mma-workspace-key")
        actors = headers.getlist("x-mma-actor")
        if (
            len(keys) != 1
            or not hmac.compare_digest(keys[0].encode("latin-1"), self.key)
            or len(actors) != 1
            or not re.fullmatch(r"[A-Za-z0-9._@-]{1,128}", actors[0])
        ):
            response = JSONResponse({"detail": "Доступ запрещён."}, status_code=403)
            return await response(scope, receive, send)
        if not self.jobs.running:
            response = JSONResponse({"detail": "Обработка недоступна."}, status_code=503)
            return await response(scope, receive, send)
        scope["user"] = SimpleUser(actors[0])
        scope["mma_private_gateway"] = True
        scope["mma_request_id"] = headers.get("x-request-id")
        scope["mma_network"] = _network(headers.get("x-mma-network"))
        scope["headers"] = [
            (key, value)
            for key, value in scope["headers"]
            if not key.startswith(b"x-mma-") and key != b"authorization"
        ]
        self.active += 1
        try:
            await self.app(scope, receive, send)
        finally:
            self.active -= 1


def create_app():
    if not workspace_inference():
        raise ValueError("MMA_WORKSPACE_ENABLED=true required")
    key = secret("MMA_WORKSPACE_KEY", required=True).encode()
    if not 32 <= len(key) <= 256:
        raise ValueError("Invalid MMA_WORKSPACE_KEY_FILE")
    dsn = secret("MMA_AUDIT_DATABASE_URL")
    audit_key = (secret("MMA_AUDIT_HMAC_KEY") or "").encode()
    if dsn and (len(audit_key) < 32 or hmac.compare_digest(audit_key, key)):
        raise ValueError("Distinct MMA_AUDIT_HMAC_KEY of at least 32 bytes required")
    pitchdeck.v.credentials()
    app = main.create_app(audit_dsn=dsn, audit_key=audit_key)
    root = Path(os.getenv("PITCHDECK_DATA_DIR") or main.settings.pitchdeck_data_dir)
    jobs = JobQueue(root, app.state.audit_writer)
    app.state.processing = jobs
    app.add_middleware(Gateway, key=key, jobs=jobs)
    return app
