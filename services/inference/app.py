import asyncio
import json
import logging
import os
import re
from contextlib import asynccontextmanager
from dataclasses import dataclass
from urllib.parse import urlsplit
from uuid import uuid4

import httpx
from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import JSONResponse

from expert.worker.telemetry import collect, measure

from .research import LocalResearch
from .schemas import Completion, NativeChat, Preparation

LOG = logging.getLogger("uvicorn.error")
ALLOWED_MODELS = {"qwen4", "qwen3.5:27b-q4_K_M"}


def flag(name):
    value = os.getenv(name, "false").strip().lower()
    if value not in {"true", "false"}:
        raise ValueError(f"{name} must be true or false")
    return value == "true"


@dataclass(frozen=True)
class Settings:
    model: str = "qwen4"
    llm_url: str = "http://model:8090/v1"
    revision: str = "unverified"
    gliner: bool = False
    nli: bool = False
    concurrency: int = 1
    timeout: int = 180
    engine: str = "auto"

    @property
    def use_ollama(self):
        return self.engine == "ollama" or (
            self.engine == "auto" and self.llm_url == "http://127.0.0.1:11434/v1"
        )

    def __post_init__(self):
        if self.model not in ALLOWED_MODELS or not re.fullmatch(
            r"[a-zA-Z0-9._:-]{1,128}", self.revision
        ):
            raise ValueError("Invalid model profile")
        if self.engine not in {"auto", "openai", "ollama"}:
            raise ValueError("Invalid local LLM engine")
        endpoint = urlsplit(self.llm_url)
        if (
            endpoint.scheme != "http"
            or endpoint.netloc not in {"model:8090", "127.0.0.1:8090", "127.0.0.1:11434"}
            or endpoint.path != "/v1"
            or endpoint.query
            or endpoint.fragment
        ):
            raise ValueError("Invalid local LLM URL")
        if not (1 <= self.concurrency <= 3 and 1 <= self.timeout <= 1800):
            raise ValueError("Invalid inference limits")

    @classmethod
    def from_env(cls):
        return cls(
            model=os.getenv("DEMO_MODEL", cls.model),
            llm_url=os.getenv("DEMO_LLM_URL", cls.llm_url).rstrip("/"),
            revision=os.getenv("DEMO_MODEL_REVISION") or cls.revision,
            gliner=flag("DEMO_GLINER"),
            nli=flag("DEMO_NLI"),
            concurrency=int(os.getenv("DEMO_CONCURRENCY", cls.concurrency)),
            timeout=int(os.getenv("DEMO_LLM_TIMEOUT", cls.timeout)),
            engine=os.getenv("DEMO_ENGINE", cls.engine),
        )


class Engine:
    def __init__(self, settings, transport):
        self.settings = settings
        self.client = httpx.AsyncClient(
            base_url=(
                settings.llm_url.removesuffix("/v1") + "/api/"
                if settings.use_ollama
                else settings.llm_url + "/"
            ),
            trust_env=False,
            follow_redirects=False,
            timeout=settings.timeout,
            transport=transport,
        )
        self.slots = asyncio.Semaphore(settings.concurrency)
        self.preparation_lock = asyncio.Lock()
        self.instance = str(uuid4())
        self.research = None

    def load(self):
        with collect(self.settings.model) as events:
            self.loading_events = events
            try:
                with measure("models.load"):
                    self.research = LocalResearch(self.settings.gliner, self.settings.nli)
            except Exception as exc:
                LOG.error("model_load_failed cause=%s", type(exc).__name__)

    async def exchange(self, method, route, payload=None):
        data = bytearray()
        async with self.client.stream(method, route, json=payload) as reply:
            reply.raise_for_status()
            async for chunk in reply.aiter_bytes():
                if len(data) + len(chunk) > 2 * 1024 * 1024:
                    raise ValueError("Response too long")
                data.extend(chunk)
        return json.loads(data)

    async def available(self):
        if self.research is None:
            return False
        try:
            async with asyncio.timeout(4):
                if self.settings.use_ollama:
                    data = await self.exchange("GET", "tags")
                    return any(
                        row["name"] == self.settings.model
                        and (
                            self.settings.revision == "unverified"
                            or row["digest"] == self.settings.revision
                        )
                        for row in data["models"]
                    )
                data = await self.exchange("GET", "models")
                return any(row["id"] == self.settings.model for row in data["data"])
        except (TimeoutError, httpx.HTTPError, ValueError, KeyError, TypeError, RecursionError):
            return False

    async def generate(self, query):
        if query.model != self.settings.model:
            raise HTTPException(400, "Invalid model")
        if not await self.available():
            raise HTTPException(503, "Model unavailable")
        native = isinstance(query, NativeChat)
        if self.settings.use_ollama and not native:
            query = query.ollama()
        route = "chat" if self.settings.use_ollama else "chat/completions"
        output = await self.exchange("POST", route, query.model_dump(by_alias=True, exclude_none=True))
        if self.settings.use_ollama:
            if output["done"] is not True or output["done_reason"] != "stop":
                raise ValueError("Incomplete completion")
            content = output["message"]["content"]
        else:
            choice = output["choices"][0]
            if choice["finish_reason"] != "stop":
                raise ValueError("Incomplete completion")
            content = choice["message"]["content"]
        if not isinstance(content, str) or not content:
            raise ValueError("Invalid completion")
        message = {"role": "assistant", "content": content}
        if native:
            return {"model": query.model, "message": message, "done": True, "done_reason": "stop"}
        usage = output.get("usage")
        return {
            "model": query.model,
            "choices": [{"index": 0, "message": message, "finish_reason": "stop"}],
            "usage": {
                key: value for key, value in (usage.items() if isinstance(usage, dict) else ())
                if key in {"prompt_tokens", "completion_tokens", "total_tokens"}
                and type(value) is int and value >= 0
            },
        }


async def read_json(request, schema):
    if request.headers.get("content-type", "").split(";")[0].strip().lower() != "application/json":
        raise HTTPException(415, "JSON required")
    data = bytearray()
    async for chunk in request.stream():
        if len(data) + len(chunk) > 1024 * 1024:
            raise HTTPException(413, "Request too long")
        data.extend(chunk)
    try:
        return schema.model_validate_json(data)
    except (ValueError, RecursionError):
        raise HTTPException(422, "Invalid request") from None


def create_app(settings=None, transport=None):
    @asynccontextmanager
    async def lifespan(api):
        engine = Engine(settings or Settings.from_env(), transport)
        try:
            api.state.engine = engine
            await asyncio.to_thread(engine.load)
            yield
        finally:
            await engine.client.aclose()

    api = FastAPI(lifespan=lifespan, docs_url=None, redoc_url=None, openapi_url=None)

    @api.get("/live")
    async def live():
        return {"ok": True}

    @api.get("/health")
    async def health():
        engine = api.state.engine
        ready = await engine.available()
        return {
            "ready": ready,
            "status": "ok" if ready else "unavailable",
            "model": engine.settings.model,
            "instance": engine.instance,
            "revision": engine.settings.revision,
            "events": engine.loading_events,
            "gliner": engine.settings.gliner,
            "nli": engine.settings.nli,
        }

    @api.get("/v1/models")
    async def models():
        engine = api.state.engine
        items = [{"id": engine.settings.model, "object": "model"}] if await engine.available() else []
        return {"object": "list", "data": items}

    @api.get("/api/tags")
    async def tags():
        engine = api.state.engine
        if not engine.settings.use_ollama:
            raise HTTPException(404)
        item = {"name": engine.settings.model, "digest": engine.settings.revision}
        return {"models": [item] if await engine.available() else []}

    @api.post("/v1/prepare")
    async def prepare(request: Request):
        engine = api.state.engine
        if engine.research is None:
            raise HTTPException(503, "Models unavailable")
        if engine.preparation_lock.locked():
            raise HTTPException(429, "Busy")
        async with engine.preparation_lock:
            try:
                async with asyncio.timeout(10):
                    data = await read_json(request, Preparation)
            except TimeoutError:
                raise HTTPException(408, "Request timeout") from None
            with collect(engine.settings.model) as events:
                try:
                    entities, scores = await asyncio.to_thread(engine.research.prepare, data.documents)
                except Exception as exc:
                    LOG.warning("inference_failed cause=%s", type(exc).__name__)
                    return JSONResponse({"events": events}, status_code=502)
            return {
                "entities": entities,
                "scores": scores,
                "instance": engine.instance,
                "events": events,
            }

    @api.post("/api/chat")
    @api.post("/v1/chat/completions")
    async def generate(request: Request):
        engine = api.state.engine
        native = request.url.path == "/api/chat"
        if native and not engine.settings.use_ollama:
            raise HTTPException(404)
        if request.headers.get("X-MMA-Instance", engine.instance) != engine.instance:
            raise HTTPException(503, "Model service restarted")
        if engine.slots.locked():
            raise HTTPException(429, "Busy")
        async with engine.slots:
            try:
                async with asyncio.timeout(engine.settings.timeout):
                    query = await read_json(request, NativeChat if native else Completion)
                    return await engine.generate(query)
            except (TimeoutError, httpx.TimeoutException):
                raise HTTPException(504, "Model timeout") from None
            except httpx.HTTPStatusError as exc:
                status = exc.response.status_code
                raise HTTPException(status if status in {429, 503, 504} else 502, "Model error") from None
            except (httpx.HTTPError, ValueError, LookupError, TypeError, RecursionError):
                raise HTTPException(502, "Invalid model response") from None

    return api


app = create_app()
