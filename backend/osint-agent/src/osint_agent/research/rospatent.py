"""Public patent bibliography. Never forward the optional registry token elsewhere."""

import json
import re
from datetime import datetime

import httpx

from osint_agent.market.providers.base import (
    BaseProvider,
    ProviderCapabilities,
    SearchPage,
    SourceStatus,
)

from .patents import BASE, NUMBER

ROOT = "https://searchplatform.rospatent.gov.ru/patsearch/v0.2/"


def bibliography(data):
    hits = data["hits"]
    if not isinstance(hits, list):
        raise ValueError("hits")
    records = []
    for hit in hits:
        try:
            common, biblio = hit["common"], hit["biblio"]
            country = common["publishing_office"]
            serial = common["document_number"]
            kind = common["kind"]
            published = datetime.strptime(common["publication_date"], "%Y.%m.%d").date()
            identifier = hit["id"]
            if not (
                re.fullmatch("[A-Z]{2}", country)
                and re.fullmatch("[0-9]{4,14}", serial)
                and re.fullmatch("[A-Z][0-9]?", kind)
                and re.fullmatch(NUMBER + "_[0-9]{8}", identifier)
                and identifier.split("_")[0] == country + serial + kind
            ):
                continue
            number = country + serial.lstrip("0") + kind
            if not re.fullmatch(NUMBER, number):
                continue
            lang = "ru" if country == "RU" else "en"
            card = next(
                (
                    biblio[k]
                    for k in (lang, "en", "ru", *biblio)
                    if (biblio.get(k) or {}).get("title")
                ),
                None,
            )
            if not card:
                continue
            applicants = [a["name"] for a in card.get("applicant") or [] if a.get("name")]
            classes = [
                a["fullname"]
                for a in (common.get("classification") or {}).get("ipc") or []
                if a.get("fullname")
            ]
            records.append(
                dict(
                    publication=number,
                    publication_date=published.isoformat(),
                    title=card["title"],
                    applicants=applicants,
                    classes=classes,
                    source="rospatent",
                    url=BASE + number + "/" + lang,
                    registry_url=ROOT + "docs/" + identifier,
                    read_level="bibliography",
                )
            )
        except (KeyError, AttributeError, TypeError, ValueError):
            continue
    if hits and not records:
        raise ValueError("unrecognized records")
    return records


class Rospatent(BaseProvider):
    name = "rospatent"

    def __init__(self, client, token=""):
        self.client = client
        self._token = token

    async def capabilities(self):
        return ProviderCapabilities(self.name, notes=["Bibliography only"])

    async def search(self, query, filters=None, cursor=None, budget=10):
        def result(status, rows=None):
            return SearchPage(
                items=rows or [],
                source=self.name,
                status=status,
                coverage="first_page_bibliography",
            )

        if cursor or budget <= 0 or not query.strip():
            return result(SourceStatus.error)
        headers = {"Authorization": "Bearer " + self._token} if self._token else {}
        try:
            async with self.client.stream(
                "POST",
                ROOT + "search",
                json={"q": query, "offset": 0, "limit": min(budget, 20)},
                headers=headers,
                follow_redirects=False,
                timeout=20,
            ) as response:
                if response.status_code == 429:
                    return result(SourceStatus.rate_limited)
                if response.status_code != 200:
                    return result(
                        SourceStatus.unavailable
                        if response.status_code >= 500
                        else SourceStatus.error
                    )
                data = bytearray()
                async for block in response.aiter_bytes():
                    if len(data) + len(block) > 8_000_000:
                        return result(SourceStatus.error)
                    data.extend(block)
            rows = bibliography(json.loads(data))
            return result(SourceStatus.partial if rows else SourceStatus.empty, rows)
        except httpx.HTTPError:
            return result(SourceStatus.unavailable)
        except (ValueError, KeyError, TypeError):
            return result(SourceStatus.error)
