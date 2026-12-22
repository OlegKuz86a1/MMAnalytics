"""Summarise the signed contracts in this report only. Never count catalogue coverage."""

import re
from collections import defaultdict
from datetime import date
from decimal import Decimal
from urllib.parse import urlsplit


def _valid(row, cutoff):
    try:
        link = urlsplit(row.get("url") or "")
        return (
            link.scheme == "https"
            and link.netloc in ("zakupki.gov.ru", "www.zakupki.gov.ru")
            and link.path.startswith(("/epz/contract/", "/epz/contractfz223/"))
            and not row.get("excluded")
            and str(row.get("law")) in ("44", "223")
            and str(row.get("reg") or "").isdigit()
            and date.fromisoformat(row.get("date") or "") <= cutoff
        )
    except (ValueError, TypeError):
        return False


def _annual(rows):
    groups = defaultdict(list)
    for row in rows:
        groups[row["date"][:4]].append(row)
    result = []
    for year, items in sorted(groups.items(), reverse=True):
        prices = defaultdict(list)
        for row in items:
            match = re.fullmatch(r"(\d{1,16}(?:\.\d{1,4})?) ([A-Z]{3})", row["amount"])
            if match:
                prices[match[2]].append(Decimal(match[1]))
        priced = sum(len(v) for v in prices.values())
        totals = []
        for currency, values in sorted(prices.items()):
            val = format(sum(values), ",f").replace(",", "\u202f").replace(".", ",")
            totals.append(val + " " + ("₽" if currency == "RUB" else currency))
        result.append(
            dict(
                year=year,
                count=len(items),
                total=" + ".join(totals) or "Цена не указана",
                priced=priced,
                last=items[0]["date"],
                buyer=items[0]["buyer"],
                url=items[0]["url"],
            )
        )
    return result


def summarize(intel, report_date):
    try:
        cutoff = date.fromisoformat(report_date[:10])
    except (TypeError, ValueError):
        return []
    entries = {}
    procurement = intel.get("procurement") or {}
    # Pointer records or a match on the supplier's name alone do not prove a sale.
    for row in procurement.get("items") or []:
        if row.get("status") != "verified" or row.get("name") != "Компания проекта":
            continue
        if _valid(row, cutoff):
            entries[(str(row["law"]), str(row["reg"]))] = dict(row, own=True, kind="company")

    seen = set()
    for name in ("market_contracts", "eis_223"):
        for row in (intel.get(name) or {}).get("entries") or []:
            if row.get("kind") not in ("product", "related") or not _valid(row, cutoff):
                continue
            key = str(row["law"]), str(row["reg"])
            old = entries.get(key, {})
            own = bool(old.get("own") or row.get("own"))
            kind = row["kind"]
            if row.get("kind_unverified") or (key in seen and old["kind"] != kind):
                kind = "related"
            seen.add(key)
            entries[key] = dict(row, own=own, kind=kind)

    # A signed 223-FZ contract can also appear under the purchase number.
    # Only use a signed award taken from the official XML, never a price request.
    links = {e["url"] for e in entries.values()}
    for row in (intel.get("supply") or {}).get("items", []):
        if row.get("stage") not in {"contract", "accepted"} or row.get("url") in links:
            continue
        law = str(row.get("law"))
        if _valid(row, cutoff):
            reg = str(row["reg"])
        elif (
            law == "223"
            and re.fullmatch(r"\d{11}-\d+", row.get("award") or "")
            and row["award"].split("-")[0] == row.get("number")
            and row.get("url")
            == "https://zakupki.gov.ru/223/purchase/public/purchase/"
            "info/common-info.html?regNumber="
            + row["number"]
            and not row.get("excluded")
        ):
            try:
                if date.fromisoformat(row.get("date") or "") > cutoff:
                    continue
            except (TypeError, ValueError):
                continue
            reg = row["award"]
        else:
            continue
        kind = "product" if row.get("match") == "exact" else "related"
        entries.setdefault((law, reg), dict(row, kind=kind, own=False))
        links.add(row["url"])

    groups = defaultdict(list)
    for (law, reg), row in entries.items():
        name = row.get("buyer_name") or (
            "ИНН " + str(row["buyer"]) if row.get("buyer") else "Не указан"
        )
        groups[row["kind"]].append(
            dict(
                number=reg,
                law=law,
                buyer=name,
                date=row["date"],
                url=row["url"],
                amount=str(row.get("amount") or ""),
                own=row.get("own") is True,
                subject=row.get("subject") or row.get("product") or row.get("quote") or "",
            )
        )
    result = []
    for kind, title in (
        ("product", "Аналогичная продукция"),
        ("related", "Смежные закупки"),
        ("company", "Другие договоры компании"),
    ):
        rows = sorted(groups[kind], key=lambda r: (r["date"], r["number"]), reverse=True)
        if rows:
            result.append(
                dict(
                    kind=kind,
                    title=title,
                    count=len(rows),
                    first=rows[-1]["date"],
                    last=rows[0]["date"],
                    own=sum(r["own"] for r in rows),
                    annual=_annual(rows),
                    records=rows,
                )
            )
    return result
