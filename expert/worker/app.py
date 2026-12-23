import asyncio
import json
import logging
import os
import re
from contextlib import asynccontextmanager
from dataclasses import dataclass
from time import monotonic
from urllib.parse import urlsplit
from uuid import uuid4

import httpx
from fastapi import FastAPI, HTTPException, Response

from .analysis import analyze, load_documents, policy_version
from .research import GLINER_SHA, NLI_SHA, LocalResearch
from .telemetry import collect, encode, measure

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
            raise ValueError("Invalid worker limits")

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
        self.prepared = False

    def prepare(self):
        self.documents = load_documents()
        with measure("models.load"):
            research = LocalResearch(self.settings.gliner, self.settings.nli)
        self.entities, self.labels = research.prepare(self.documents)
        self.prepared = True

    async def ready(self):
        if not self.prepared:
            return False
        try:
            reply = await self.client.get(
                "tags" if self.settings.use_ollama else "models", timeout=4
            )
            reply.raise_for_status()
            if self.settings.use_ollama:
                return any(
                    row["name"] == self.settings.model
                    and (
                        self.settings.revision == "unverified"
                        or row["digest"] == self.settings.revision
                    )
                    for row in reply.json()["models"]
                )
            return any(row["id"] == self.settings.model for row in reply.json()["data"])
        except (httpx.HTTPError, ValueError, KeyError, TypeError):
            return False

    async def ask(self, instruction, inputs, schema):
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
        if self.settings.use_ollama:
            response = await self.client.post(
                "chat",
                json={
                    "model": self.settings.model,
                    "messages": payload["messages"],
                    "stream": False,
                    "think": False,
                    "format": schema,
                    "options": {"seed": 42, "temperature": 0, "num_ctx": 8192, "num_predict": 1200},
                },
            )
            response.raise_for_status()
            output = response.json()
            if not output.get("done") or output.get("done_reason") != "stop":
                raise ValueError("Incomplete Ollama response")
            return json.loads(output["message"]["content"])
        response = await self.client.post("chat/completions", json=payload)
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
            start = monotonic()
            try:
                versions = await asyncio.wait_for(
                    analyze(self.ask, self.documents, self.entities, self.labels),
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
                "analysis_complete model=%s revision=%s policy=%s gliner=%s nli=%s routed=%d total=%d seconds=%.3f",
                self.settings.model,
                self.settings.revision,
                policy_version(),
                GLINER_SHA if self.settings.gliner else "off",
                NLI_SHA if self.settings.nli else "off",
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
            api.state.engine = engine
            api.state.preparation = {
                "X-MMA-Preparation": encode(events),
                "X-MMA-Instance": str(uuid4()),
            }
            yield
        finally:
            await engine.client.aclose()

    api = FastAPI(lifespan=lifespan, docs_url=None, redoc_url=None, openapi_url=None)

    @api.get("/live")
    async def live():
        return {"ok": True}

    @api.get("/health")
    async def health(response: Response):
        response.headers.update(api.state.preparation)
        engine = api.state.engine
        return {"ready": await engine.ready(), "model": engine.settings.model}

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
