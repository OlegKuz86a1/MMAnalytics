"""Read bibliographic leads from EPO Open Patent Services. No opinion on claims or rights."""
import re
from datetime import datetime

import httpx
from lxml import etree

from osint_agent.market.providers.base import (
    BaseProvider,
    ProviderCapabilities,
    SearchPage,
    SourceStatus,
)

BASE = "https://ops.epo.org/3.2/rest-services/published-data"


def parse_biblio(data: bytes):
    if len(data) > 8_000_000:
        raise ValueError("OPS result too large")
    root = etree.fromstring(data, etree.XMLParser(resolve_entities=False, no_network=True,
                                                 load_dtd=False, recover=False))
    if root.getroottree().docinfo.doctype:
        raise ValueError("DTD not allowed")
    records = []
    for doc in root.xpath('//*[local-name()="exchange-document"]'):
        country, number, kind = (doc.get(key, "") for key in ("country", "doc-number", "kind"))
        if not (re.fullmatch("[A-Z]{2}", country) and re.fullmatch("[A-Za-z0-9]+", number)
                and re.fullmatch("[A-Z][A-Z0-9]?", kind)):
            continue
        def values(tag):
            return list(dict.fromkeys(" ".join("".join(n.itertext()).split())
                        for n in doc.xpath('.//*[local-name()=$name]', name=tag)))
        def dates(tag):
            result = []
            for part in doc.xpath('.//*[local-name()=$name]//*[local-name()="date"]', name=tag):
                try:
                    result.append(datetime.strptime(part.text.strip(), "%Y%m%d").date().isoformat())
                except (ValueError, AttributeError):
                    continue
            return sorted(set(result))
        number_id = ".".join([country, number, kind])
        records.append(dict(
            publication=number_id, family=doc.get("family-id") or None,
            publication_date=next(iter(dates("publication-reference")), None),
            priority_dates=dates("priority-claim"), applicants=values("applicant-name"),
            title=" / ".join(values("invention-title")), classes=values("classification-ipcr"),
            url=f"{BASE}/publication/docdb/{number_id}/biblio",
            source="epo_ops", read_level="bibliography",
        ))
    if not records and not root.xpath('//*[@total-result-count="0"]'):
        raise ValueError("Unexpected OPS response")
    return records


class OpsProvider(BaseProvider):
    name = "epo_ops"

    def __init__(self, token: str, client: httpx.AsyncClient):
        self._token = token
        self.client = client

    async def capabilities(self):
        return ProviderCapabilities(self.name, notes=["Bibliography only, first page"])

    async def search(self, query, filters=None, cursor=None, budget=10):
        def result(status, rows=None):
            return SearchPage(items=rows or [], source=self.name, status=status,
                              coverage="first_page_bibliography")
        if not self._token:
            return result(SourceStatus.not_configured)
        if cursor or budget <= 0 or not query.strip():
            return result(SourceStatus.error)
        try:
            async with self.client.stream(
                "GET", BASE + "/search/biblio", params={"q": query},
                headers={"Authorization": "Bearer " + self._token, "Accept": "application/xml",
                         "X-OPS-Range": f"1-{min(25,budget)}"},
                follow_redirects=False, timeout=20,
            ) as response:
                if response.status_code == 429:
                    return result(SourceStatus.rate_limited)
                if response.status_code != 200:
                    return result(SourceStatus.unavailable if response.status_code >= 500 else SourceStatus.error)
                data = bytearray()
                async for block in response.aiter_bytes():
                    if len(data) + len(block) > 8_000_000:
                        return result(SourceStatus.error)
                    data.extend(block)
            rows = parse_biblio(bytes(data))
            return result(SourceStatus.partial if rows else SourceStatus.empty, rows)
        except httpx.HTTPError:
            return result(SourceStatus.unavailable)
        except (ValueError, etree.XMLSyntaxError):
            return result(SourceStatus.error)
