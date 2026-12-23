from __future__ import annotations

import asyncio
import hashlib
import hmac
import logging
import os
import queue
import re
import secrets
import threading
import time
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass, replace
from datetime import datetime, timezone
from functools import wraps
from ipaddress import ip_address, ip_interface
from pathlib import Path
from uuid import UUID, uuid4

from starlette.requests import Request
from starlette.responses import Response

logger = logging.getLogger(__name__)
COLUMNS = (
    "event_id",
    "occurred_at",
    "service",
    "session_id",
    "request_id",
    "run_id",
    "authenticated",
    "actor_id",
    "source_ip",
    "event_type",
    "operation",
    "status",
    "http_status",
    "error_code",
    "duration_ms",
    "model",
    "project_id",
    "document_id",
    "document_type",
    "document_size",
    "document_sha256",
)
INSERT = (
    "INSERT INTO public.audit_events ("
    + ",".join(COLUMNS)
    + ") VALUES ("
    + ",".join("%s" for _ in COLUMNS)
    + ") ON CONFLICT DO NOTHING"
)
COOKIE = "mma_workspace_audit"
LIFETIME = 1800


class EventWriter:
    def __init__(self, dsn):
        self._dsn = dsn
        self._queue = queue.Queue(maxsize=4096)
        self._closed = threading.Event()
        self._thread = None
        self.dropped = 0

    def start(self):
        if self._thread is None or not self._thread.is_alive():
            self._closed.clear()
            self._thread = threading.Thread(target=self._drain, daemon=True, name="workspace-audit")
            self._thread.start()

    def write(self, entry):
        try:
            if self._closed.is_set():
                self._lost(1, "closed")
                return
            self._queue.put_nowait(tuple(entry.get(col) for col in COLUMNS))
        except queue.Full:
            self._lost(1, "full")

    def _lost(self, count, reason):
        self.dropped += count
        if self.dropped == count or self.dropped // 100 > (self.dropped - count) // 100:
            logger.warning("workspace_audit_lost reason=%s total=%d", reason, self.dropped)

    def close(self):
        self._closed.set()
        if self._thread is None:
            return
        self._thread.join(timeout=5)
        if self._thread.is_alive():
            logger.warning("workspace_audit_flush_timeout pending=%d", self._queue.qsize())

    def _drain(self):
        conn = None
        try:
            while not self._closed.is_set() or not self._queue.empty():
                try:
                    rows = [self._queue.get(timeout=0.1)]
                except queue.Empty:
                    continue
                while len(rows) < 64:
                    try:
                        rows.append(self._queue.get_nowait())
                    except queue.Empty:
                        break
                for attempt in range(2):
                    try:
                        if conn is None:
                            import psycopg

                            conn = psycopg.connect(
                                self._dsn,
                                connect_timeout=2,
                                autocommit=True,
                                options="-c statement_timeout=2000 -c lock_timeout=1500",
                            )
                        with conn.cursor() as cur:
                            cur.executemany(INSERT, rows)
                        break
                    except Exception as exc:
                        if conn is not None:
                            conn.close()
                            conn = None
                        if attempt:
                            self._lost(len(rows), type(exc).__name__)
                        self._closed.wait(0.25)
        finally:
            if conn is not None:
                conn.close()


@dataclass(frozen=True)
class Trace:
    writer: EventWriter
    session_id: UUID | None = None
    request_id: UUID | None = None
    run_id: UUID | None = None
    source_ip: str | None = None
    authenticated: bool = False
    actor_id: str | None = None
    project_id: str | None = None


_trace: ContextVar[Trace | None] = ContextVar("workspace_trace", default=None)
_step = ContextVar("workspace_step", default=None)
_stage = ContextVar("workspace_stage", default=None)
STAGES = frozenset(
    {
        "trade",
        "execution",
        "evidence",
        "peers",
        "depth",
        "critic",
        "writer",
        "analysis",
        "category",
        "search",
        "identity",
        "review",
        "study",
        "documents",
        "document",
        "agents",
        "edition",
        "verification",
        "market",
        "suppliers",
        "publications",
        "competitors",
        "qualification",
        "market_lens",
        "field_review",
    }
)


def _uuid(value):
    try:
        return UUID(str(value))
    except ValueError:
        return None


def _ip(client):
    if client:
        try:
            addr = ip_address(client[0])
            addr = getattr(addr, "ipv4_mapped", None) or addr
            return str(ip_interface((addr, 24 if addr.version == 4 else 48)).network)
        except (ValueError, TypeError):
            return None
    return None


def _label(value, limit=96):
    return (
        value
        if isinstance(value, str) and re.fullmatch(rf"[a-zA-Z0-9._:-]{{1,{limit}}}", value)
        else None
    )


def _actor(identity, key=None):
    key = key or os.getenv("MMA_AUDIT_HMAC_KEY", "").encode()
    if key and identity:
        return hmac.digest(key, str(identity).encode(), "sha256").hex()
    return None


def authenticated(identity):
    trace = _trace.get()
    if trace:
        _trace.set(replace(trace, authenticated=True, actor_id=_actor(identity)))


def bind_project(value):
    trace = _trace.get()
    key = _uuid(value)
    if trace and key:
        run = trace.run_id
        if not trace.request_id and (not run or trace.project_id != str(key)):
            run = uuid4()
        _trace.set(replace(trace, project_id=str(key), run_id=run))


class _Timer:
    def __init__(self):
        self.at = datetime.now(timezone.utc)
        self.mark = time.monotonic()

    def interval(self):
        return {
            "occurred_at": self.at,
            "duration_ms": round((time.monotonic() - self.mark) * 1000),
        }


def emit(kind, operation, status, *, occurred_at=None, duration_ms=None, **fields):
    trace = _trace.get()
    if trace is None:
        return
    entry = dict(
        event_id=uuid4(),
        occurred_at=occurred_at or datetime.now(timezone.utc),
        service="workspace",
        session_id=trace.session_id,
        request_id=trace.request_id,
        run_id=trace.run_id,
        authenticated=trace.authenticated,
        actor_id=trace.actor_id,
        source_ip=trace.source_ip,
        project_id=trace.project_id,
        event_type=kind,
        operation=operation[:256],
        status=status,
        duration_ms=duration_ms,
    )
    entry.update(fields)
    try:
        trace.writer.write(entry)
    except Exception as exc:
        logger.warning("workspace_audit_write_failed reason=%s", type(exc).__name__)


def document(kind, operation, *, uid=None, sha=None, size=None, name="", content=None):
    if not _trace.get():
        return
    if content is not None:
        size = len(content)
        sha = sha or hashlib.sha256(content).hexdigest()
    digest = sha if isinstance(sha, str) and re.fullmatch("[a-f0-9]{64}", sha) else None
    extension = Path(name or "").suffix.lower().lstrip(".")
    emit(
        kind,
        operation,
        "success",
        document_id=str(_uuid(uid) or digest or "") or None,
        document_sha256=digest,
        document_size=size,
        document_type=extension if extension in {"pdf", "docx", "xlsx", "pptx", "txt"} else None,
    )


@dataclass
class Span:
    status: str = "success"
    code: str | None = None
    http: int | None = None

    def fail(self, reason):
        self.status = "failure"
        self.code = _label(reason) if isinstance(reason, str) else type(reason).__name__

    def response(self, response):
        self.http = response.status_code
        if self.http >= 400:
            self.fail(f"http_{self.http}")


@contextmanager
def observe(kind, operation, *, model=None):
    span = Span()
    if not _trace.get():
        yield span
        return
    name = _label(model.rsplit("/", 1)[-1], 128) if isinstance(model, str) else None
    if kind == "model.call" and _stage.get():
        operation = f"{_stage.get()}.{operation}"
    timer = _Timer()
    if kind == "report.generate":
        emit(kind, operation, "started", occurred_at=timer.at)
    try:
        yield span
    except asyncio.CancelledError:
        span.status = "cancelled"
        raise
    except Exception as exc:
        if not span.code:
            span.fail(exc)
        raise
    finally:
        emit(
            kind,
            operation,
            span.status,
            **timer.interval(),
            model=name,
            error_code=_label(span.code),
            http_status=span.http,
        )


@contextmanager
def stage(name):
    prefix = name.partition(".")[0] if isinstance(name, str) else ""
    label = prefix if prefix in STAGES else "other"
    token = _stage.set(label)
    try:
        with observe("stage.check", f"report.{label}") as span:
            yield span
    finally:
        _stage.reset(token)


def tracked(kind, operation, *, project_arg=0):
    def decorate(function):
        @wraps(function)
        async def wrapped(*args, **kwargs):
            trace = _trace.get()
            if trace is None:
                return await function(*args, **kwargs)
            scope = _trace.set(replace(trace, run_id=trace.run_id or uuid4()))
            try:
                if project_arg is not None and len(args) > project_arg:
                    bind_project(args[project_arg])
                with observe(kind, operation) as span:
                    token = _step.set(span)
                    try:
                        return await function(*args, **kwargs)
                    finally:
                        _step.reset(token)
            finally:
                _trace.reset(scope)

        return wrapped

    return decorate


def failed(reason):
    if span := _step.get():
        span.fail(reason)


def cancelled():
    if span := _step.get():
        span.status = "cancelled"


async def model_post(client, url, *, operation, model, **kwargs):
    with observe("model.call", operation, model=model) as call:
        result = await client.post(url, **kwargs)
        call.response(result)
        return result


@contextmanager
def recovery(writer):
    token = _trace.set(Trace(writer) if writer else None)
    try:
        yield
    finally:
        _trace.reset(token)


def job_identity():
    trace = _trace.get()
    return {
        "run_id": str((trace and trace.run_id) or uuid4()),
        "session_id": str(trace.session_id) if trace and trace.session_id else None,
        "request_id": str(trace.request_id) if trace and trace.request_id else None,
        "source_ip": trace.source_ip if trace else None,
        "authenticated": bool(trace and trace.authenticated),
        "actor_id": trace.actor_id if trace else None,
    }


@contextmanager
def job_trace(writer, project_id, identity):
    trace = Trace(
        writer=writer,
        project_id=project_id,
        run_id=_uuid(identity.get("run_id")),
        request_id=_uuid(identity.get("request_id")),
        session_id=_uuid(identity.get("session_id")),
        authenticated=identity.get("authenticated") is True,
        actor_id=identity.get("actor_id"),
        source_ip=identity.get("source_ip"),
    )
    token = _trace.set(trace if writer else None)
    try:
        yield
    finally:
        _trace.reset(token)


class AuditMiddleware:
    def __init__(self, app, writer, key=None):
        self.app = app
        self.writer = writer
        self.actor_key = key or os.getenv("MMA_AUDIT_HMAC_KEY", "").encode()
        self.key = self.actor_key or secrets.token_bytes(32)

    def _session(self, scope):
        value = Request(scope).cookies.get(COOKIE, "")
        now = int(time.time())
        if re.fullmatch(r"[a-f0-9]{32}\.\d{1,12}\.[a-f0-9]{64}", value, re.ASCII):
            raw, signature = value.rsplit(".", 1)
            sid, issued = raw.split(".")
            if 0 <= now - int(issued) < LIFETIME and hmac.compare_digest(
                hmac.digest(self.key, raw.encode(), "sha256").hex(), signature
            ):
                return UUID(sid), None
        sid = uuid4()
        raw = f"{sid.hex}.{now}"
        value = raw + "." + hmac.digest(self.key, raw.encode(), "sha256").hex()
        cookie = Response()
        cookie.set_cookie(
            COOKIE,
            value,
            max_age=LIFETIME,
            path="/api",
            httponly=True,
            secure=scope["scheme"] == "https",
            samesite="strict",
        )
        return sid, cookie.headers["set-cookie"].encode("ascii")

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http" or not scope["path"].startswith("/api/"):
            return await self.app(scope, receive, send)
        sid, cookie = self._session(scope)
        user = scope.get("user")
        authorized = getattr(user, "is_authenticated", False) is True
        token = _trace.set(
            Trace(
                writer=self.writer,
                session_id=sid,
                request_id=_uuid(scope.get("mma_request_id")) or uuid4(),
                run_id=uuid4(),
                source_ip=scope.get("mma_network") if scope.get("mma_private_gateway")
                else _ip(scope.get("client")),
                authenticated=authorized,
                actor_id=_actor(getattr(user, "username", None), self.actor_key)
                if authorized else None,
            )
        )
        timer = _Timer()
        code = 500
        status = "failure"
        error = None

        async def respond(message):
            nonlocal code
            if message["type"] == "http.response.start":
                code = message["status"]
                if cookie:
                    message.setdefault("headers", []).append((b"set-cookie", cookie))
            await send(message)

        try:
            await self.app(scope, receive, respond)
            status = (
                "denied" if code in (401, 403, 429) else "failure" if code >= 400 else "success"
            )
            error = f"http_{code}" if code >= 400 else None
        except asyncio.CancelledError:
            status = "cancelled"
            code = None
            raise
        except Exception as exc:
            code = 500
            error = _label(type(exc).__name__)
            raise
        finally:
            try:
                interval = timer.interval()
                params = scope.get("path_params", {})
                for k in ("key", "analysis_id", "deal_id", "study_id", "rid"):
                    if k in params:
                        bind_project(params[k])
                        break
                path = getattr(scope.get("route"), "path", None) or "unmatched"
                op = (_label(scope.get("method"), 12) or "HTTP") + " " + path
                if cookie:
                    emit("session.open", "workspace", "success", occurred_at=timer.at)
                endpoint = scope.get("endpoint")
                upload = {
                    ("documents", "create"),
                    ("documents", "preview_upload"),
                    ("documents", "attach"),
                    ("deals", "upload"),
                    ("pitchdeck", "create_analysis"),
                    ("knowledge", "ingest"),
                }
                route = (
                    getattr(endpoint, "__module__", "").split(".")[-1],
                    getattr(endpoint, "__name__", ""),
                )
                if status != "success" and route in upload:
                    emit(
                        "document.upload",
                        op,
                        status,
                        **interval,
                        http_status=code,
                        error_code=error,
                    )
                if route in {
                    ("pitchdeck", "verify_analysis"),
                    ("market", "auto_analysis"),
                    ("materials", "create"),
                    ("documents", "download"),
                    ("deals", "draft"),
                    ("materials", "export_draft"),
                }:
                    event = {
                        "pitchdeck": "stage.check",
                        "market": "report.generate",
                        "materials": "report.export",
                        "documents": "report.export",
                        "deals": "report.generate",
                    }[route[0]]
                    emit(event, op, status, **interval, http_status=code, error_code=error)
                emit("http.request", op, status, **interval, http_status=code, error_code=error)
            finally:
                _trace.reset(token)
