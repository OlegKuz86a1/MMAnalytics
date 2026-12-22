"""Read contract documents from the EIS getDocsIP service by registry number."""

import asyncio
import re
from datetime import date, datetime, timezone
from io import BytesIO
from urllib.parse import urlsplit
from uuid import uuid4
from zipfile import ZipFile

import httpx
from lxml import etree as xml

from ..research import russian
from ..research.industry_reader import russian_tls

API = "https://int.zakupki.gov.ru/eis-integration/services/getDocsIP"
SOAP = "http://schemas.xmlsoap.org/soap/envelope/"
WS = "http://zakupki.gov.ru/fz44/get-docs-ip/ws"
TOKEN = "individualPerson_token"
HEADERS = {
    "Content-Type": "text/xml; charset=utf-8",
    "SOAPAction": '"http://zakupki.gov.ru/fz44/queue/ws/get-docs-ip"',
}
SERVICES = {"44": "RGK", "223": "RD223"}
ARCHIVE_HOSTS = {"int.zakupki.gov.ru", "int44.zakupki.gov.ru", "int223.zakupki.gov.ru"}


def valid_number(law, number):
    return bool(
        law in SERVICES
        and isinstance(number, str)
        and re.fullmatch(r"[0-9]{19}" if law == "44" else r"[0-9]{23}", number)
    )


def request_xml(operation, token):
    doc = xml.Element(f"{{{SOAP}}}Envelope", nsmap={"soapenv": SOAP, "ws": WS})
    header = xml.SubElement(doc, f"{{{SOAP}}}Header")
    if token:
        xml.SubElement(header, TOKEN).text = token
    body = xml.SubElement(doc, f"{{{SOAP}}}Body")
    request = xml.SubElement(body, f"{{{WS}}}{operation}Request")
    index = xml.SubElement(request, "index")
    xml.SubElement(index, "id").text = str(uuid4())
    xml.SubElement(index, "createDateTime").text = datetime.now(timezone.utc).isoformat(
        timespec="seconds"
    )
    xml.SubElement(index, "mode").text = "PROD"
    params = xml.SubElement(request, "selectionParams")
    return doc, params


def envelope(law, number, token):
    if not valid_number(law, number):
        raise ValueError("number")
    doc, params = request_xml("getDocsByReestrNumber", token)
    xml.SubElement(params, "subsystemType").text = SERVICES[law]
    xml.SubElement(params, "reestrNumber").text = number
    return xml.tostring(doc, encoding="UTF-8", xml_declaration=True)


def parse(data):
    root = xml.fromstring(
        data,
        xml.XMLParser(
            load_dtd=False,
            no_network=True,
            resolve_entities=False,
            remove_comments=True,
            remove_pis=True,
        ),
    )
    if root.getroottree().docinfo.doctype:
        raise ValueError("doctype")
    return root


def archive_urls(data, operation="getDocsByReestrNumber", limit=3):
    root = parse(data)
    rsp = root.find(f"{{{SOAP}}}Body/{{{WS}}}{operation}Response")
    if rsp is None or rsp.find(".//{*}errorInfo") is not None:
        raise ValueError("request")
    links = []
    for node in rsp.findall(".//{*}dataInfo/{*}archiveUrl"):
        url = (node.text or "").strip()
        parts = urlsplit(url)
        if parts.scheme != "https" or parts.netloc not in ARCHIVE_HOSTS or "\\" in url:
            raise ValueError("host")
        if url not in links:
            links.append(url)
    if not links and rsp.findtext(".//{*}noData") not in {"true", "1"}:
        raise ValueError("no response")
    if len(links) > limit:
        raise ValueError("archive limit")
    return links


def values(node, *names):
    return [
        " ".join(x.text.split())
        for x in node.iter()
        if xml.QName(x).localname.lower() in names and x.text and x.text.strip()
    ]


def documents(data, number, inn):
    """Match roles within a single XML document. Never join separate contracts."""
    with ZipFile(BytesIO(data)) as z:
        if len(z.infolist()) > 128 or sum(f.file_size for f in z.infolist()) > 24000000:
            raise ValueError("zip limit")
        for f in z.infolist():
            if not f.filename.lower().endswith(".xml"):
                continue
            doc = parse(z.read(f))
            # The customer's own registration number is also named regNum.
            records = [
                node
                for node in doc.iter()
                if xml.QName(node).localname in {"contract", "contractData"}
                and any(
                    xml.QName(child).localname in {"regNum", "contractRegNumber", "regNumber"}
                    and (child.text or "").strip() == number
                    for child in node
                )
            ]
            if len(records) != 1:
                continue
            root = records[0]
            version = root.findtext("{*}version") or ""

            def role(*names):
                return {
                    i
                    for n in root.iter()
                    if xml.QName(n).localname.lower() in names
                    for i in values(n, "inn", "innlegalentity", "innip", "inncompany")
                }

            buyers = role("customer", "customerinfo", "customerdata", "customerlegalentity")
            sellers = role(
                "supplier",
                "supplierinfo",
                "supplierdata",
                "supplierlegalentity",
                "supplierindividual",
                "supplierorganization",
                "suppliers",
            )
            if inn not in sellers or inn in buyers or len(buyers) != 1:
                # Do not silently fall back to an older version with different parties.
                yield None
                continue
            buyer = next(iter(buyers))
            if not russian.legal(buyer):
                yield None
                continue
            items = values(root, "subject", "contractsubject", "contractobject", "subjectcontract")
            if not items:
                items = [
                    s
                    for p in root.iter()
                    if xml.QName(p).localname.lower() in {"product", "contractitem"}
                    for child in p
                    if xml.QName(child).localname in {"name", "productName"}
                    for s in [child.text]
                    if s
                ]
            signed = values(
                root, "signdate", "contractdate", "contractsigndate", "contractconclusiondate"
            )
            if not items or not signed:
                yield None
                continue
            when = date.fromisoformat(signed[0][:10])
            if when <= date.today():
                data = dict(buyer=buyer, date=when.isoformat(), product=" · ".join(items)[:300])
                if re.fullmatch(r"[0-9]{1,6}", version):
                    data["version"] = int(version)
                price = root.find("{*}priceInfo")
                if price is None:
                    price = root
                amount = price.findtext("{*}price") or ""
                currency = price.findtext("{*}currency/{*}code") or ""
                if re.fullmatch(r"[0-9]{1,16}(?:\.[0-9]{1,4})?", amount) and re.fullmatch(
                    r"[A-Z]{3}", currency
                ):
                    data["amount"] = amount + " " + currency
                yield data
            else:
                yield None


async def download(client, method, url, limit, **kwargs):
    async with client.stream(method, url, follow_redirects=False, **kwargs) as response:
        response.raise_for_status()
        data = bytearray()
        async for part in response.aiter_bytes(65536):
            if len(data) + len(part) > limit:
                raise ValueError("size")
            data.extend(part)
        return bytes(data)


async def fetch(client, token, item):
    if not token or not russian.legal(item["inn"]):
        raise ValueError("credentials")
    payload = envelope(item["law"], item["reg"], token)
    data = await download(client, "POST", API, 512000, content=payload, headers=HEADERS)
    links = archive_urls(data)
    matches = []
    for link in links:
        try:
            archive = await download(client, "GET", link, 8000000, headers={TOKEN: token})
        except httpx.HTTPStatusError as exc:
            if exc.response.status_code != 404:
                raise
            # EIS sometimes issues the URL before the archive is ready.
            await asyncio.sleep(2)
            archive = await download(client, "GET", link, 8000000, headers={TOKEN: token})
        for row in documents(archive, item["reg"], item["inn"]):
            if row not in matches:
                matches.append(row)
    if not links:
        return "absent", None
    return select(matches, item["buyer"])


def select(matches, buyer):
    if not matches or any(not row or row["buyer"] != buyer for row in matches):
        return "review", None
    if len(matches) == 1:
        return "verified", matches[0]
    versions = {row.get("version") for row in matches}
    if None in versions or len(versions) != len(matches):
        return "review", None
    latest = max(matches, key=lambda x: x["version"])
    return "verified", dict(latest, revisions=len(matches))


async def verify(token, items):
    async with httpx.AsyncClient(verify=russian_tls(), trust_env=False, timeout=12) as client:
        for item in items:
            try:
                status, details = await asyncio.wait_for(fetch(client, token, item), 22)
            except Exception:
                # A SOAP fault or a signed download URL can contain private credentials.
                status, details = "unavailable", None
            item["status"] = status
            if details:
                item.update(details)
