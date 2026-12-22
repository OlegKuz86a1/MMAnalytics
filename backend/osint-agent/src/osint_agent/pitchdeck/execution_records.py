"""Read the latest effective EIS documents. Keep only the public fields needed for comparison."""

import re
from collections import defaultdict
from decimal import Decimal

from . import eis_client as wire
from . import eis_specs
from . import supply_eis as supply
from .eis_index import field

REVOKED = re.compile("cancel|refusal|termination|revoke|annul|invalid|reject|withdraw", re.I)


def number(value):
    return bool(re.fullmatch(r"[0-9]{1,14}(?:\.\d{1,12})?", value) and Decimal(value) > 0)


def identifier(node):
    # Personal names and the bank details of the supplier are not evidence of origin.
    label = field(node, "manufacturerName", "producerName") or field(
        node.find("{*}manufacturer"), "name"
    )
    if not label and node is not None:
        named = re.search(
            r"(?:^|[,;]\s*)(?:производитель|изготовитель)\s*:\s*([^;,\n]+)",
            field(node, "nomenclature", "name"),
            re.I,
        )
        if named:
            label = named[1].strip()
    if len(label) > 110 or re.search(r"@|http|[<>]|\d{9}", label):
        return ""
    return label


def receipts(docs, row):
    """Match item, amount and manufacturer within ONE line of ONE dated acceptance document."""
    versions = defaultdict(list)
    for doc in docs:
        for node in doc:
            tag = wire.xml.QName(node).localname
            if tag not in {"contract", "contractProcedure", "contractAvailableForElAct"}:
                return []
            if tag != "contractProcedure" or field(node, "regNum") != row["reg"]:
                continue
            sid = field(node, "sid")
            if not sid:
                return []
            versions[sid].append(node)
    found = {}
    for group in versions.values():
        procedure = supply.latest(group)
        if procedure is None or field(procedure, "currentContractStage") not in {"E", "EC"}:
            return []
        for ex in procedure.findall("{*}executions/{*}execution"):
            act = ex.find("{*}docAcceptance")
            if act is None:
                continue
            day = supply.when(field(act, "deliveryAcceptDate"))
            doc = field(act, "documentNum")
            if (
                not day
                or day < row["date"]
                or not doc
                or len(doc) > 80
                or field(ex, "improperExecutionText").lower() not in ("", "отсутствует", "нет")
            ):
                continue
            attachments = [
                field(a, "url") for a in act.findall(".//{*}receiptDocuments/{*}attachment")
            ]
            files = [u for u in attachments if eis_specs.FILE.fullmatch(u)]
            for line in ex.findall("{*}quantityContractSubjects/{*}quantityContractSubject"):
                product = line.find("{*}product")
                label = field(line, "nomenclature") or field(product, "name")
                qty = field(line, "quantity")
                unit = field(line.find("{*}OKEI"), "nationalCode", "trueNationalCode", "fullName")
                if not unit and product is not None:
                    unit = field(
                        product.find("{*}OKEI"), "nationalCode", "trueNationalCode", "fullName"
                    )
                if not label or not number(qty) or not unit:
                    continue
                key = (day, doc, field(line, "sid", "indexNum") or label)
                price = field(line, "unitPrice")
                currency = field(ex.find("{*}currency"), "code") or field(
                    act.find("{*}currency"), "code"
                )
                code = field(product.find("{*}KTRU"), "code") if product is not None else ""
                location = (
                    field(line, "deliveryPlace")
                    or field(act, "deliveryPlace")
                    or field(ex, "deliveryPlace")
                )
                receipt = dict(
                    code=code,
                    location=location[:150] if len(location) <= 150 else "",
                    date=day,
                    doc=doc,
                    label=label[:380],
                    quantity=qty,
                    unit=unit[:36],
                    maker=identifier(line) or identifier(product),
                    url=files[0] if files else "",
                    price=price + " " + currency
                    if number(price) and re.fullmatch("[A-Z]{3}", currency)
                    else "",
                )
                if key in found and found[key] != receipt:
                    return []
                found[key] = receipt
    return sorted(found.values(), key=lambda x: x["date"], reverse=True)[:50]


def order_line(docs, reg):
    """The schedule is not an acceptance. Never spread a mixed-lot total over line items."""
    doc = supply.latest(
        [
            node
            for root in docs
            for node in root.findall(".//{*}contractData")
            if field(node, "contractRegNumber") == reg
        ]
    )
    if doc is None:
        return {}
    items = doc.findall("{*}contractPositions/{*}contractPosition")
    if len(items) != 1:
        return {}
    line = items[0]
    unit = line.find("{*}okei")
    qty = field(line, "qty")
    code = field(unit, "code")
    name = {"168": "т", "796": "шт.", "006": "м", "166": "кг", "876": "усл. ед."}.get(
        code, field(unit, "name").split(";")[0][:36]
    )
    if not name or not number(qty):
        return {}
    price = field(line, "unitPrice")
    curr = field(line.find("{*}currency"), "code") or field(doc.find("{*}currency"), "code")
    return dict(
        quantity=qty,
        unit=name,
        price=price + " " + curr if number(price) and re.fullmatch("[A-Z]{3}", curr) else "",
    )


def inspect(docs, seed):
    law, reg = seed["law"], seed["reg"]
    # A newer cancellation or a split contract cannot resurrect a supplier from the index.
    for doc in docs:
        if any(
            REVOKED.search(wire.xml.QName(node).localname)
            for node in [doc, *doc, *doc.findall("{*}body/{*}item/*")]
        ):
            return
    row = supply.contract(docs, law, reg)
    if not row or any(seed.get(k) and row[k] != seed[k] for k in ("reg", "date", "buyer", "inn")):
        return
    if not row["buyer_name"] or not row.get("subject"):
        return
    out = {
        k: row[k]
        for k in (
            "reg",
            "law",
            "url",
            "buyer",
            "buyer_name",
            "inn",
            "supplier",
            "subject",
            "amount",
            "date",
            "version",
            "number",
        )
    }
    out["acts"] = receipts(docs, row) if law == "44" and row["inn"] else []
    out["messages"] = []
    if law == "223":
        out["order"] = order_line(docs, reg)
        for doc in docs:
            for note in doc.findall(".//{*}performanceContract"):
                day = supply.when(field(note, "publicationDate"))
                if (
                    field(note, "status") == "P"
                    and day
                    and day >= row["date"]
                    and field(note, "contractRegistrationNumber") == reg
                    and field(note.find("{*}placer"), "inn") == row["buyer"]
                ):
                    out["messages"].append(day)
        out["messages"] = sorted(set(out["messages"]))
    return out
