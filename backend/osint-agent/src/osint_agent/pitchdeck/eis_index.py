"""Rebuildable local catalogue of published EIS contracts, separate from private projects."""

import asyncio
import json
import os
import re
import sqlite3
from contextlib import closing
from datetime import date, timedelta
from io import BytesIO
from pathlib import Path
from urllib.parse import parse_qs, urlsplit
from zipfile import ZipFile

import httpx
from lxml import etree as xml

from ..research.russian import legal
from . import eis_client as e

ACTION = "getDocsByOrgRegion"
TYPES = {"44": "contract", "223": "contractCutted"}
BASE = "https://zakupki.gov.ru/epz/"


def request(region, law, day, token):
    if not re.fullmatch("[0-9]{2}", region) or law not in TYPES:
        raise ValueError("invalid scope")
    doc, params = e.request_xml(ACTION, token)
    xml.SubElement(params, "orgRegion").text = region
    xml.SubElement(params, "subsystemType").text = e.SERVICES[law]
    xml.SubElement(params, "documentType" + law).text = TYPES[law]
    xml.SubElement(xml.SubElement(params, "periodInfo"), "exactDate").text = (
        day.isoformat() + "+03:00"
    )
    return xml.tostring(doc, encoding="UTF-8", xml_declaration=True)


def field(node, *names):
    if node is not None:
        for name in names:
            text = node.findtext("{*}" + name)
            if text and text.strip():
                return " ".join(text.split())
    return ""


def organization(node):
    inn = field(node, "INN", "inn")
    if legal(inn):
        return inn, field(node, "shortName", "fullName", "name")[:170]
    return "", ""


def contract(doc, law, region):
    # Only signed contracts. No notices, proceedings, contact or bank details.
    tag = "contract" if law == "44" else "contractData"
    records = doc.findall(".//{*}" + tag)
    if len(records) != 1:
        return
    root = records[0]
    reg = field(root, "regNum", "contractRegNumber")
    if not e.valid_number(law, reg):
        return
    if law == "44":
        url = BASE + "contract/contractCard/common-info.html?reestrNumber=" + reg
        client = root.find("{*}customer")
        suppliers = root.findall("{*}suppliersInfo/{*}supplierInfo")
        parties = [organization(s.find("{*}legalEntityRF/{*}EGRULInfo")) for s in suppliers]
        positions = root.findall("{*}products/{*}product")
        excluded = field(root, "currentContractStage") not in {"E", "ET", "EC"}
    else:
        source = urlsplit(field(root, "urlEIS"))
        card = parse_qs(source.query).get("id", [""])[0]
        if source.hostname not in {"lk.zakupki.gov.ru", "zakupki.gov.ru"} or not re.fullmatch(
            "[0-9]{1,16}", card
        ):
            return
        url = BASE + "contractfz223/card/contract-info.html?id=" + card
        client = root.find("{*}customer/{*}mainInfo")
        parties = [organization(s) for s in root.findall("{*}supplierInfo")]
        positions = root.findall("{*}contractPositions/{*}contractPosition")
        excluded = field(root, "termination") in {"true", "1"} or field(root, "status") != "P"
    buyer, buyer_name = organization(client)
    inn, seller = parties[0] if len(parties) == 1 else ("", "")
    version = field(root, "versionNumber", "version")
    try:
        signed = date.fromisoformat(field(root, "signDate", "contractDate")[:10])
    except ValueError:
        return
    if signed > date.today() or not buyer or buyer == inn:
        return
    subject = field(root, "contractSubject", "subjectContract")
    names = {}
    categories = {}
    for pos in positions[:2000]:
        name = field(pos, "name", "productName")
        if name:
            names[name[:240]] = True
        code = pos.find("{*}okpd2")
        if code is None:
            code = pos.find(".//{*}OKPD2")
        number = field(code, "code")
        if re.fullmatch(r"[0-9.]{2,18}", number):
            categories[number] = field(code, "name")[:150]
    if not subject and not names:
        return
    price = root.find("{*}priceInfo") if law == "44" else root
    amount = field(price, "price")
    currency = field(price.find("{*}currency") if price is not None else None, "code")
    amount = (
        amount + " " + currency
        if re.fullmatch(r"\d{1,16}(?:\.\d{1,4})?", amount) and re.fullmatch("[A-Z]{3}", currency)
        else ""
    )
    return dict(
        reg=reg,
        law=law,
        region=region,
        url=url,
        buyer=buyer,
        buyer_name=buyer_name,
        inn=inn,
        supplier=seller,
        date=signed.isoformat(),
        amount=amount,
        version=int(version) if version.isdigit() and len(version) <= 7 else 0,
        excluded=excluded,
        subject=subject[:900],
        positions=list(names)[:120],
        multiple=len(positions) > 1,
        codes=dict(list(categories.items())[:50]),
    )


def unpack(data, law, region):
    rows = []
    skipped = 0
    with ZipFile(BytesIO(data)) as archive:
        files = archive.infolist()
        if len(files) > 300 or sum(f.file_size for f in files) > 160_000_000:
            raise ValueError("oversized archive")
        for entry in files:
            if not entry.filename.lower().endswith(".xml"):
                continue
            try:
                if entry.file_size > 12_000_000:
                    raise ValueError("oversized document")
                item = contract(e.parse(archive.read(entry)), law, region)
            except (ValueError, xml.XMLSyntaxError):
                item = None
            if item:
                rows.append(item)
            else:
                skipped += 1
    return rows, skipped


def database():
    return Path(os.getenv("MMA_DECK_EIS_DB") or Path.home() / ".cache/mma2/eis/contracts.sqlite")


def index_223(db):
    """Build once during maintenance. Never initiate a schema change from report readers."""
    db.execute("""CREATE INDEX IF NOT EXISTS coverage_223 ON contracts(substr(signed,1,4), signed)
      WHERE excluded=0 AND json_extract(data,'$.law')='223'""")


def connect(path):
    fresh = not path.exists()
    path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    db = sqlite3.connect(path, timeout=12)
    db.executescript("""
    PRAGMA journal_mode=WAL;
    CREATE TABLE IF NOT EXISTS batches(
      region TEXT,law TEXT,day TEXT,skipped INTEGER, PRIMARY KEY(region,law,day));
    CREATE TABLE IF NOT EXISTS contracts(
      id INTEGER PRIMARY KEY, reg TEXT UNIQUE, version INTEGER, signed TEXT,
      data TEXT, excluded INTEGER);
    CREATE INDEX IF NOT EXISTS coverage ON contracts(substr(signed,1,4),
      json_extract(data,'$.region'), signed) WHERE excluded=0;
    CREATE VIRTUAL TABLE IF NOT EXISTS terms USING fts5(title,lines,sector);
    """)
    if fresh:
        index_223(db)
    return db


def ingest(db, region, law, day, archives):
    """Atomic day per region and register. Later runs may backfill older days."""
    skipped = 0
    with db:
        for rows, bad in archives:
            skipped += bad
            for record in rows:
                blob = json.dumps(record, ensure_ascii=False, sort_keys=True)
                prev = db.execute(
                    "SELECT id,version,data FROM contracts WHERE reg=?", (record["reg"],)
                ).fetchone()
                if prev:
                    if prev[1] > record["version"] or prev[2] == blob:
                        continue
                    db.execute("DELETE FROM terms WHERE rowid=?", (prev[0],))
                    if prev[1] == record["version"]:
                        db.execute("UPDATE contracts SET excluded=1 WHERE id=?", (prev[0],))
                        continue
                rid = db.execute(
                    "INSERT OR REPLACE INTO contracts(reg,version,signed,data,excluded) "
                    "VALUES(?,?,?,?,?)",
                    (record["reg"], record["version"], record["date"], blob, record["excluded"]),
                ).lastrowid
                if not record["excluded"]:
                    fields = [
                        record["subject"],
                        " | ".join(record["positions"]),
                        " | ".join(record["codes"].values()),
                    ]
                    db.execute(
                        "INSERT INTO terms(rowid,title,lines,sector) VALUES(?,?,?,?)",
                        (rid, *[s.lower().replace("ё", "е") for s in fields]),
                    )
        db.execute(
            "INSERT OR REPLACE INTO batches VALUES(?,?,?,?)",
            (region, law, day.isoformat(), skipped),
        )
    return skipped


def loaded(db, region, law, day):
    return db.execute(
        "SELECT 1 FROM batches WHERE region=? AND law=? AND day=?", (region, law, day.isoformat())
    ).fetchone()


async def collect(client, token, region, law, day, limit):
    data = await e.download(
        client, "POST", e.API, 1024000, content=request(region, law, day, token), headers=e.HEADERS
    )
    links = e.archive_urls(data, ACTION, 60)
    if len(links) * 1_500_000 > limit:
        raise ValueError("budget")
    chunks = []
    size = 0

    async def part(url):
        for attempt in range(2):
            try:
                raw = await e.download(client, "GET", url, 16000000, headers={e.TOKEN: token})
                break
            except httpx.HTTPStatusError as exc:
                if attempt or exc.response.status_code != 404:
                    raise
                await asyncio.sleep(2)
        return len(raw), await asyncio.to_thread(unpack, raw, law, region)

    if links:
        await asyncio.sleep(2)
    for pos in range(0, len(links), 3):
        for n, chunk in await asyncio.gather(*(part(url) for url in links[pos : pos + 3])):
            size += n
            if size > limit:
                raise ValueError("budget")
            chunks.append(chunk)
    return chunks, size


def persist(path, region, law, day, chunks):
    with closing(connect(path)) as db:
        return ingest(db, region, law, day, chunks)


async def sync(regions, day, byte_limit=180_000_000):
    path = database()
    token = (os.getenv("MMA_DECK_EIS_TOKEN") or os.getenv("EIS_TOKEN") or "").strip()
    if not token:
        raise ValueError("EIS token is missing")
    results = {}
    async with httpx.AsyncClient(verify=e.russian_tls(), trust_env=False, timeout=35) as client:
        with closing(connect(path)) as db:
            for region in regions:
                for law in TYPES:
                    if loaded(db, region, law, day) or byte_limit < 3_000_000:
                        continue
                    key = f"{region}-{law}-{day}"
                    try:
                        chunks, n = await collect(client, token, region, law, day, byte_limit)
                        byte_limit -= n
                        skipped = await asyncio.to_thread(persist, path, region, law, day, chunks)
                        results[key] = dict(
                            parsed=sum(len(rows) for rows, _ in chunks), skipped=skipped
                        )
                    except Exception as exc:
                        # Keep authenticated URLs and the SOAP envelope out of logs.
                        results[key] = type(exc).__name__
                        break
    return results


def scheduled(day):
    configured = os.getenv("MMA_DECK_EIS_REGIONS", "").split(",")
    if configured != [""]:
        return [r.strip() for r in configured if re.fullmatch("[0-9]{2}", r.strip())][:12]
    # Rotate through regions instead of treating a single city as the whole country.
    regions = [f"{n:02}" for n in range(1, 90) if n not in {77, 78, 80, 81, 82, 84, 85, 88}]
    start = day.toordinal() * 4 % len(regions)
    return [("77" if day.toordinal() % 2 else "78"), *(regions + regions)[start : start + 4]]


if __name__ == "__main__":
    stamp = date.today() - timedelta(days=1)
    summary = asyncio.run(sync(scheduled(stamp), stamp))
    print(json.dumps(summary))
    if any(isinstance(v, str) for v in summary.values()):
        raise SystemExit(1)


def coverage():
    """Cheap live counter for the workbench, separate from the report snapshot."""
    path = database().absolute()
    if not path.is_file():
        return None
    try:
        with closing(sqlite3.connect(path.as_uri() + "?mode=ro", uri=True, timeout=0.25)) as db:
            return db.execute("SELECT COUNT(*) FROM batches").fetchone()[0]
    except sqlite3.Error:
        return None
