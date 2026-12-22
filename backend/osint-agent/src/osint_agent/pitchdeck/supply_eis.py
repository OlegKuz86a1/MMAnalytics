"""Follow an EIS notice to a supplier, then look for an itemised receipt."""

import asyncio
import hashlib
import re
from datetime import date
from decimal import Decimal

import httpx

from . import eis, eis_files, eis_specs
from . import eis_client as wire
from . import eis_index as idx
from .eis_index import field


def when(text):
    try:
        day = date.fromisoformat(text[:10])
        return day.isoformat() if 2000 <= day.year and day <= date.today() else ""
    except ValueError:
        return ""


def latest(records):
    """A missing or tied version, including a withdrawal, cannot revive an earlier supplier."""
    versions = [field(r, "versionNumber", "version") for r in records]
    if not versions or any(not re.fullmatch(r"\d{1,7}", x) for x in versions):
        return None
    top = max(map(int, versions))
    winners = [r for r, v in zip(records, versions) if int(v) == top]
    return winners[0] if len(winners) == 1 else None


def notice_link(number):
    return (
        "https://zakupki.gov.ru/223/purchase/public/purchase/info/common-info.html?regNumber="
        + number
    )


def notice(docs, number):
    if not re.fullmatch(r"3[0-9]{10}", number):
        return
    notices, awards = [], []
    for doc in docs:
        tag = wire.xml.QName(doc).localname
        if re.search(r"abandon|cancel|reject|refusal|termination", tag, re.I):
            return
        for node in doc.findall("{*}body/{*}item/*"):
            label = wire.xml.QName(node).localname
            if label.startswith("purchaseNotice") and field(node, "registrationNumber") == number:
                notices.append(node)
            if (
                label == "purchaseContractData"
                and field(node.find("{*}purchaseInfo"), "purchaseNoticeNumber") == number
            ):
                awards.append(node)
    root = latest(notices)
    if root is None or field(root, "status") != "P" or len(root.findall("{*}lots/{*}lot")) != 1:
        return
    buyer, customer = idx.organization(root.find("{*}customer/{*}mainInfo"))
    stamp = when(field(root, "publicationDateTime"))
    title = field(root, "name")
    if not buyer or not customer or not stamp or not title:
        return
    row = dict(
        stage="notice",
        date=stamp,
        law="223",
        number=number,
        buyer=buyer,
        buyer_name=customer,
        subject=title[:650],
        url=notice_link(number),
        refs=eis_specs.references(root),
    )
    # One lot can still have multiple awards. Do not mix their counterparties.
    award = latest(awards)
    if award is None or len({field(x, "registrationNumber") for x in awards}) != 1:
        return row
    if (
        field(award, "status") != "P"
        or field(award.find("{*}customerInfo"), "inn") != buyer
        or not re.fullmatch(number + r"-\d+", field(award, "registrationNumber"))
        or len(award.findall("{*}supplier")) != 1
    ):
        return row
    inn, name = idx.organization(award.find("{*}supplier/{*}mainInfo"))
    created = when(field(award, "contractCreateDate"))
    subject = field(award.find("{*}lot"), "subject")
    if not inn or not name or inn == buyer or not created or not subject:
        return row
    return dict(
        row,
        stage="contract",
        date=created,
        subject=subject[:650],
        inn=inn,
        supplier=name,
        award=field(award, "registrationNumber"),
    )


def receipt(docs, row):
    """44-FZ. Require an actual acceptance date and positive quantity in the same execution."""
    if row["law"] != "44" or row.get("multiple") or not row.get("inn"):
        return
    groups = {}
    for doc in docs:
        for node in doc:
            tag = wire.xml.QName(node).localname
            if tag not in {"contract", "contractProcedure", "contractAvailableForElAct"}:
                return
            if tag == "contractProcedure" and field(node, "regNum") == row["reg"]:
                sid = field(node, "sid")
                if not sid:
                    return
                groups.setdefault(sid, []).append(node)
    hits = []
    for versions in groups.values():
        procedure = latest(versions)
        if procedure is None or field(procedure, "currentContractStage") not in {"E", "EC", "ET"}:
            return
        for part in procedure.findall("{*}executions/{*}execution"):
            acceptance = part.find("{*}docAcceptance")
            day = when(field(acceptance, "deliveryAcceptDate"))
            if not day or day < row["date"] or not field(acceptance, "documentNum"):
                continue
            if field(part, "improperExecutionText").lower() not in ("", "отсутствует", "нет"):
                continue
            for line in part.findall("{*}quantityContractSubjects/{*}quantityContractSubject"):
                label = field(line, "nomenclature") or field(line.find("{*}product"), "name")
                quantity = field(line, "quantity")
                if (
                    label
                    and re.fullmatch(r"[0-9]{1,14}(?:\.\d{1,10})?", quantity)
                    and Decimal(quantity) > 0
                ):
                    hits.append(dict(date=day, quote=label[:380], quantity=quantity))
    return max(hits, key=lambda x: x["date"], default=None)


def contract(docs, law, reg):
    if not wire.valid_number(law, reg):
        return
    tag = "contract" if law == "44" else "contractData"
    roots = [
        r
        for doc in docs
        for r in doc.findall(".//{*}" + tag)
        if field(r, "regNum", "contractRegNumber") == reg
    ]
    root = latest(roots)
    if root is None:
        return
    row = idx.contract(root.getroottree().getroot(), law, "")
    if not row or row["excluded"] or row["reg"] != reg:
        return
    refs, number = eis_specs.contract_ref(root.getroottree().getroot(), row)
    row.update(number=number, stage="contract", refs=refs)
    if not row["subject"] and len(row["positions"]) == 1:
        row["subject"] = row["positions"][0]
    if law == "223":
        # Public 223-FZ messages can contain only the date of publication, without an act.
        row["performance"] = any(
            field(p, "contractRegistrationNumber") == reg
            and field(p, "status") == "P"
            and field(p.find("{*}placer"), "inn") == row["buyer"]
            and when(field(p, "publicationDate"))
            for d in docs
            for p in d.findall(".//{*}performanceContract")
        )
    elif hit := receipt(docs, row):
        row.update(acceptance=hit)
    return row


async def records(client, token, service, number):
    return [doc async for doc in eis_specs.registry(client, token, service, number)]


async def follow(client, token, row, key):
    """Checko is an index only. Require matching notice, buyer AND supplier from EIS."""
    if not key or not row.get("inn") or row.get("reg"):
        return
    async with httpx.AsyncClient(trust_env=False, timeout=12) as registry_client:
        payload = await eis.russian.registry(registry_client, key, row["inn"], "223")
    person = dict(name=row["supplier"], inn=row["inn"])
    refs = [r for r in eis.pointers(person, "223", payload) if r["buyer"] == row["buyer"]]
    refs.sort(
        key=lambda r: (
            -len(set(row["subject"].lower().split()) & set(r["product"].lower().split())),
            r["date"] != row["date"],
        )
    )
    for ref in refs[:2]:
        reg = ref["reg"]
        data = contract(await records(client, token, "RD223", reg), "223", reg)
        if data and all(row[x] == data.get(x) for x in ("buyer", "inn", "number")):
            return dict(data, refs=data["refs"] or row["refs"], notice=row["url"])


async def attachment(client, refs):
    for name, url in refs[:3]:
        if not eis_specs.FILE.fullmatch(url):
            continue
        try:
            raw = await wire.download(client, "GET", url, eis_files.MAX)
            lines, member = await asyncio.to_thread(eis_files.read, raw, name)
            if lines:
                return dict(
                    name=member or name,
                    url=url,
                    lines=lines,
                    digest=hashlib.sha256(raw).hexdigest(),
                )
        except Exception:
            continue


async def resolve(client, token, service, number, key):
    from .discovery import limited

    docs = await records(client, token, service, number)
    if service == "RI223":
        row = notice(docs, number)
        if row:
            row = await limited(follow, client, token, row, key, seconds=25) or row
    else:
        law = "44" if service == "RGK" else "223"
        row = contract(docs, law, number)
    if not row:
        return
    refs = row.pop("refs")
    if (
        not refs
        and row["law"] == "223"
        and service != "RI223"
        and re.fullmatch(r"3\d{10}", row["number"])
    ):
        bundle = await limited(
            records, client, token, "RI223", row["number"], seconds=18, default=[]
        )
        note = notice(bundle, row["number"])
        if (
            note
            and note["buyer"] == row["buyer"]
            and (not note.get("inn") or note["inn"] == row.get("inn"))
        ):
            refs = note["refs"]
    if refs:
        row["spec"] = await limited(attachment, client, refs, seconds=22)
    elif row["law"] == "44" and row.get("reg"):
        # The notice, rather than the contract, may contain the technical brief.
        if spec := await limited(eis_specs.retrieve, client, token, row, seconds=32):
            row["spec"] = dict(spec, digest=spec["sha256"])
    return row


async def fetch(plan, token, key):
    if not token or not plan:
        return []
    gate = asyncio.Semaphore(3)
    async with httpx.AsyncClient(verify=wire.russian_tls(), trust_env=False, timeout=14) as client:

        async def one(service, number):
            async with gate:
                try:
                    return await asyncio.wait_for(resolve(client, token, service, number, key), 65)
                except Exception:
                    return {"error": True}

        return await asyncio.gather(*(one(*item) for item in plan))
