"""A public research task has no project id, file input or client-supplied URL."""

import os
import re
from datetime import date
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

from osint_agent.privacy.classification import Classifier
from osint_agent.research.collector import Request, plan
from osint_agent.research.grounding import digest
from osint_agent.research.service import Topic, credentials

Tool = Literal["market", "competitors", "technology", "patents", "radar"]
SECTIONS = {
    "market": ("market", "demand"),
    "competitors": ("competitors",),
    "technology": ("technology",),
    "patents": ("patents",),
    "radar": ("technology", "demand", "patents"),
}


class PublicTopic(BaseModel):
    model_config = ConfigDict(extra="forbid")
    tool: Tool
    patent_only: bool = False
    ru: str = Field(min_length=2, max_length=80)
    en: str = Field(min_length=2, max_length=80)


class ConfirmedTopic(PublicTopic):
    consent: Literal[True]
    preview: str = Field(pattern=r"^[a-f0-9]{64}$")


def connections():
    # The server opts in separately. The legacy registry search stays off.
    if os.getenv("MMA_TOOLS_LIVE") != "1":
        return {}
    public = credentials()
    keys = {
        name: public[name]
        or (os.getenv("MMA_DECK_" + name, "") if name in {"EXA_API_KEY", "TAVILY_API_KEY"} else "")
        for name in ("EXA_API_KEY", "TAVILY_API_KEY", "OPENALEX_API_KEY", "EPO_OPS_TOKEN")
    }
    if os.getenv("MMA_TOOLS_ROSPATENT") == "1":
        keys["ROSPATENT"] = True
        keys["ROSPATENT_TOKEN"] = os.getenv("MMA_PUBLIC_ROSPATENT_TOKEN", "")
    return keys


def prepare(body, keys):
    registry = body.tool == "patents" and keys.get("ROSPATENT")
    web_enabled = keys.get("EXA_API_KEY") or keys.get("TAVILY_API_KEY")
    if body.patent_only and not registry:
        raise RuntimeError("Поиск по Роспатенту отключён.")
    if not registry and not web_enabled:
        raise RuntimeError("Поиск по открытым источникам отключён. Архив доступен.")
    combined = body.ru + " " + body.en
    if (
        Classifier().classify(combined).spans
        or re.search(
            r"\b(?:инн|огрн|фио|пароль|токен|password|secret|bearer|apikey|api key|снилс)\b",
            combined,
            re.I,
        )
        or re.search(r"\b(?:[А-ЯЁ][а-яё]{2,} ){2}[А-ЯЁ][а-яё]{2,}\b", combined)
        or re.search(r"[a-z0-9-]{28,}", combined, re.I)
        or len(re.findall(r"\d", combined)) > 8
        or not re.fullmatch(r"[a-zA-Z0-9 ,()\-]+", body.en)
        or not re.search("[а-яёa-z]{2}", body.ru, re.I)
        or not re.search("[a-z]{2}", body.en, re.I)
        or max(len(body.ru.split()), len(body.en.split())) > 8
    ):
        raise ValueError("Разрешены только общие термины.")
    web = (
        ("split" if keys.get("TAVILY_API_KEY") else "exa") if keys.get("EXA_API_KEY") else "tavily"
    )
    publications = 8 if "patents" in SECTIONS[body.tool] else 0
    topic = Topic(ru=body.ru, en=body.en, web=web, publications=publications)
    day = date.today()
    requests = []
    queries = []
    if registry:
        for lang, term in (("ru", topic.ru), ("en", topic.en)):
            requests.append(Request("patents", lang, "rospatent", term))
            queries.append({"provider": "Роспатент", "text": term, "optional": False})
    for req in plan(topic.ru, topic.en, day):
        if body.patent_only or not web_enabled:
            continue
        if req.section not in SECTIONS[body.tool]:
            continue
        if req.channel == "science":
            if not keys.get("OPENALEX_API_KEY"):
                continue
            provider = "OpenAlex"
        elif req.channel == "ops":
            if not keys.get("EPO_OPS_TOKEN"):
                continue
            provider = "EPO OPS"
        else:
            provider = (
                "Tavily" if web == "tavily" or (web == "split" and req.lang == "ru") else "Exa"
            )
        requests.append(req)
        queries.append({"provider": provider, "text": req.text, "optional": req.second_pass})
    key = f"tool-{body.tool}-" + digest([topic.ru, topic.en])[:24]
    public = dict(
        tool=body.tool, queries=queries, publications=publications, cutoff=day.isoformat()
    )
    return key, topic, tuple(requests), dict(**public, preview=digest(public))
