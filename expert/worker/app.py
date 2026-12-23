import asyncio
import json
import logging
import os
import re
from contextlib import asynccontextmanager
from dataclasses import dataclass
from time import monotonic
from uuid import UUID, uuid4

import httpx
from fastapi import FastAPI, HTTPException, Response

from .analysis import analyze, load_documents, policy_version
from .research import inputs, predictions
from .telemetry import collect, encode, inference_events, measure

LOG = logging.getLogger("uvicorn.error")
ALLOWED_MODELS = {"qwen4", "qwen3.5:27b-q4_K_M"}


def optional_flag(name):
    value = os.getenv(name)
    if value is None:
        return None
    if value.strip().lower() not in {"true", "false"}:
        raise ValueError(f"{name} must be true or false")
    return value.strip().lower() == "true"


@dataclass(frozen=True)
class Settings:
    model: str = "qwen4"
    inference_url: str = "http://inference:8100"
    concurrency: int = 1
    timeout: int = 180
    revision: str | None = None
    gliner: bool | None = None
    nli: bool | None = None

    def __post_init__(self):
        if self.model not in ALLOWED_MODELS or (
            self.revision is not None and not re.fullmatch(r"[a-zA-Z0-9._:-]{1,128}", self.revision)
        ):
            raise ValueError("Invalid model profile")
        if self.inference_url not in {"http://inference:8100", "http://127.0.0.1:8100"}:
            raise ValueError("Invalid local inference URL")
        if not (1 <= self.concurrency <= 3 and 1 <= self.timeout <= 1800):
            raise ValueError("Invalid worker limits")

    def matches(self, health):
        return (
            health["model"] == self.model
            and (self.revision is None or health.get("revision") == self.revision)
            and (self.gliner is None or health.get("gliner") is self.gliner)
            and (self.nli is None or health.get("nli") is self.nli)
        )

    @classmethod
    def from_env(cls):
        return cls(
            model=os.getenv("DEMO_MODEL", cls.model),
            inference_url=os.getenv("MMA_INFERENCE_URL", cls.inference_url).rstrip("/"),
            concurrency=int(os.getenv("DEMO_CONCURRENCY", cls.concurrency)),
            timeout=int(os.getenv("DEMO_LLM_TIMEOUT", cls.timeout)),
            revision=os.getenv("DEMO_MODEL_REVISION") or None,
            gliner=optional_flag("DEMO_GLINER"),
            nli=optional_flag("DEMO_NLI"),
        )


class Engine:
    def __init__(self, settings, transport):
        self.settings = settings
        self.client = httpx.AsyncClient(
            base_url=settings.inference_url,
            trust_env=False,
            follow_redirects=False,
            timeout=settings.timeout,
            transport=transport,
        )
        self.slots = asyncio.Semaphore(settings.concurrency)
        self.preparation_lock = asyncio.Lock()
        self.documents = self.prepared_for = self.failed_instance = None

    def prepare(self):
        self.documents = load_documents()

    def set_preparation(self, events):
        self.preparation = {
            "X-MMA-Preparation": encode(events),
            "X-MMA-Instance": str(uuid4()),
        }

    async def ready(self):
        if self.documents is None:
            return False
        try:
            async with self.preparation_lock:
                reply = await self.client.get("/health", timeout=4)
                reply.raise_for_status()
                health = reply.json()
                if not self.settings.matches(health):
                    return False
                instance = str(UUID(health["instance"]))
                if self.failed_instance == instance:
                    return False
                if self.prepared_for != instance:
                    loading = inference_events(health["events"])
                    if any(row["status"] == "failure" for row in loading):
                        self.set_preparation(self.local_events + loading)
                        self.failed_instance = instance
                        return False
                    if health["ready"] is not True:
                        return False
                    with collect(self.settings.model) as events:
                        try:
                            with measure("models.prepare"):
                                data, groups = inputs(self.documents)
                                reply = await self.client.post("/v1/prepare", json=data)
                                result = reply.json()
                                events.extend(inference_events(result.get("events", [])))
                                reply.raise_for_status()
                                if result["instance"] != instance:
                                    raise ValueError("Model service restarted")
                                self.entities, self.labels = predictions(
                                    result, self.documents, groups, health["nli"]
                                )
                                self.prepared_for = instance
                        finally:
                            self.set_preparation(self.local_events + loading + events)
                return health["ready"] is True
        except (httpx.HTTPError, ValueError, LookupError, TypeError, AttributeError):
            return False

    async def ask(self, instruction, inputs, schema, instance):
        payload = {
            "model": self.settings.model,
            "messages": [
                {"role": "system", "content": instruction},
                {"role": "user", "content": json.dumps(inputs, ensure_ascii=False)},
            ],
            "temperature": 0,
            "stream": False,
            "max_tokens": 1500,
            "chat_template_kwargs": {"enable_thinking": False},
            "response_format": {
                "type": "json_schema",
                "json_schema": {"name": "dossier_evidence", "strict": True, "schema": schema},
            },
        }
        response = await self.client.post(
            "/v1/chat/completions", json=payload, headers={"X-MMA-Instance": instance}
        )
        if response.status_code in {429, 503, 504}:
            raise HTTPException(response.status_code, "Модель недоступна.")
        response.raise_for_status()
        data = response.json()
        answer = data["choices"][0]
        if answer.get("finish_reason") != "stop":
            raise ValueError("Incomplete model response")
        return json.loads(answer["message"]["content"])

    async def report(self):
        if self.slots.locked():
            raise HTTPException(429, "Расчёт уже выполняется.")
        async with self.slots:
            with measure("model.ready"):
                if not await self.ready():
                    raise HTTPException(503, "Модель недоступна.")
            instance = self.prepared_for

            async def ask(instruction, inputs, schema):
                return await self.ask(instruction, inputs, schema, instance)

            start = monotonic()
            try:
                versions = await asyncio.wait_for(
                    analyze(ask, self.documents, self.entities, self.labels),
                    timeout=self.settings.timeout,
                )
            except (TimeoutError, httpx.TimeoutException):
                raise HTTPException(504, "Расчёт не завершился в срок.") from None
            except (
                httpx.HTTPError,
                ValueError,
                IndexError,
                KeyError,
                TypeError,
                AttributeError,
            ) as exc:
                LOG.warning("analysis_failed cause=%s", type(exc).__name__)
                raise HTTPException(502, "Не удалось проверить выводы модели.") from None
            LOG.info(
                "analysis_complete model=%s inference=%s policy=%s routed=%d total=%d seconds=%.3f",
                self.settings.model,
                instance,
                policy_version(),
                sum(v is None for v in self.labels.values()),
                len(self.labels),
                monotonic() - start,
            )
            return {"model": self.settings.model, "versions": versions}


def create_app(settings=None, transport=None):
    @asynccontextmanager
    async def lifespan(api):
        engine = Engine(settings or Settings.from_env(), transport)
        try:
            with collect(engine.settings.model) as events:
                try:
                    with measure("prepare"):
                        await asyncio.to_thread(engine.prepare)
                except (OSError, ImportError, ValueError, LookupError, TypeError, RuntimeError, AttributeError):
                    LOG.error("preparation_failed cause=%s", events[0]["error_code"])
            engine.local_events = events
            engine.set_preparation(events)
            api.state.engine = engine
            await engine.ready()
            yield
        finally:
            await engine.client.aclose()

    api = FastAPI(lifespan=lifespan, docs_url=None, redoc_url=None, openapi_url=None)

    @api.get("/live")
    async def live():
        return {"ok": True}

    @api.get("/health")
    async def health(response: Response):
        engine = api.state.engine
        ready = await engine.ready()
        response.headers.update(engine.preparation)
        return {"ready": ready, "model": engine.settings.model}

    @api.post("/analyze")
    async def run(response: Response):
        engine = api.state.engine
        with collect(engine.settings.model) as events:
            try:
                with measure("analysis"):
                    report = await engine.report()
            except HTTPException as exc:
                exc.headers = {"X-MMA-Timings": encode(events)}
                raise
            except (OSError, ValueError, LookupError, TypeError, RuntimeError, AttributeError):
                raise HTTPException(
                    500, "Ошибка расчёта.", headers={"X-MMA-Timings": encode(events)}
                ) from None
        response.headers["X-MMA-Timings"] = encode(events)
        return report

    return api


app = create_app()
