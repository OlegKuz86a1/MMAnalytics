import asyncio
import base64
import gzip
import json
from contextlib import contextmanager
from contextvars import ContextVar
from datetime import UTC, datetime
from time import perf_counter_ns

import httpx
from fastapi import HTTPException
from pydantic import ValidationError

_active = ContextVar("worker_events", default=None)


class InvalidEvidence(ValueError):
    pass


def error_code(exc):
    if isinstance(exc, (TimeoutError, httpx.TimeoutException)):
        return "TIMEOUT"
    if isinstance(exc, asyncio.CancelledError):
        return "CANCELLED"
    if isinstance(exc, httpx.HTTPStatusError):
        return f"MODEL_HTTP_{exc.response.status_code}"
    if isinstance(exc, HTTPException):
        return {429: "BUSY", 503: "UNAVAILABLE", 504: "TIMEOUT"}.get(
            exc.status_code, f"HTTP_{exc.status_code}"
        )
    if isinstance(exc, httpx.HTTPError):
        return "MODEL_TRANSPORT"
    if isinstance(exc, json.JSONDecodeError):
        return "INVALID_JSON"
    if isinstance(exc, (ValidationError, TypeError, KeyError, IndexError, AttributeError)):
        return "INVALID_STRUCTURE"
    if isinstance(exc, InvalidEvidence):
        return "INVALID_EVIDENCE"
    if isinstance(exc, ValueError):
        return "INVALID_VALUE"
    if isinstance(exc, OSError):
        return "FILE_ERROR"
    return "INTERNAL_ERROR"


@contextmanager
def collect(model):
    rows = []
    token = _active.set((rows, model))
    try:
        yield rows
    finally:
        _active.reset(token)


@contextmanager
def measure(operation, *, event_type="stage.check", source=None, model=None):
    active = _active.get()
    if active is None:
        yield
        return
    rows, selected_model = active
    entry = {
        "event_type": event_type,
        "operation": operation,
        "model": model or (selected_model if event_type == "model.call" else None),
        "document_id": f"D17-{source}" if type(source) is int and 1 <= source <= 4 else None,
        "occurred_at": datetime.now(UTC).isoformat(timespec="microseconds").replace("+00:00", "Z"),
        "status": "success",
        "error_code": None,
    }
    rows.append(entry)
    start = perf_counter_ns()
    try:
        yield
    except BaseException as exc:
        entry["status"] = "failure"
        entry["error_code"] = error_code(exc)
        raise
    finally:
        entry["duration_ms"] = (perf_counter_ns() - start + 500_000) // 1_000_000


def encode(rows):
    data = json.dumps(rows, separators=(",", ":"), ensure_ascii=True).encode()
    return base64.urlsafe_b64encode(gzip.compress(data, mtime=0)).decode("ascii").rstrip("=")
