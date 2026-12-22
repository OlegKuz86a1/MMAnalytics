"""Write only signed, accepted or attributed findings inside the existing report."""

import re
from collections import defaultdict
from decimal import Decimal

from . import peer_review
from .execution_review import clean, key


def money(raw):
    if not raw:
        return ""
    n, currency = raw.split()
    n = f"{Decimal(n):,f}"
    if "." in n:
        n = n.rstrip("0").rstrip(".")
    return n.replace(",", " ").replace(".", ",") + " " + ("₽" if currency == "RUB" else currency)


def when(iso):
    return ".".join(reversed(iso.split("-")))


def terms_text(row):
    order = row.get("order")
    if not order:
        return ""
    if order["unit"] == "усл. ед.":
        return " В договоре объём указан в условных единицах."
    n = order["quantity"].replace(".", ",")
    text = f" Объём по договору — {n} {order['unit']}."
    if order["price"]:
        unit = "тонну" if order["unit"] == "т" else "единицу"
        text += f" Цена за {unit} — {money(order['price'])}."
    return text


def evidence(row):
    parts = [row["date"], row["buyer_name"], row["subject"]]
    if row["supplier"]:
        parts.extend([row["supplier"], "ИНН " + row["inn"]])
    if row["amount"]:
        parts.append(money(row["amount"]))
    if row.get("order"):
        parts.append(terms_text(row).strip())
    if a := row["act"]:
        parts = [
            row["buyer_name"],
            a["date"],
            "Акт № " + a["doc"],
            a["label"],
            a["maker"],
            a["quantity"] + " " + a["unit"],
            money(a["price"]),
            a["location"],
            a["code"],
        ]
    if row["messages"]:
        parts.append("Публикации об исполнении " + ", ".join(row["messages"]))
    return dict(
        place="ЕИС, договор № " + row["reg"], url=row["url"], quote=". ".join(p for p in parts if p)
    )


def line(title, body, refs):
    return dict(title=title, text=body, sources=refs)


def act_phrase(row):
    a = row["act"]
    details = (
        f"{when(a['date'])} по документу № {a['doc']} заказчик принял {a['quantity']} {a['unit']}"
    )
    if a["maker"]:
        details += f" производства {a['maker']}"
    if a["price"]:
        details += f" по цене {money(a['price'])} за единицу"
    return details + "."


def pair_lines(pairs):
    seen = set()
    for pair in sorted(pairs, key=lambda p: not p["direct"]):
        a, b = pair["first"], pair["second"]
        other = b["act"]["maker"]
        if (b["buyer"], other) in seen:
            continue
        seen.add((b["buyer"], other))
        body = (
            f"Один покупатель, {a['buyer_name']}, принял продукцию двух изготовителей. "
            + act_phrase(a)
            + " "
            + act_phrase(b)
        )
        if pair["direct"]:
            title = f"Прямой конкурент по актам приёмки · {other}"
            body += " Совпали назначение, код продукции, единица расчёта и место поставки."
            body += " Стоимость в акте не подтверждает оплату."
        else:
            title = f"Второй производитель у того же покупателя · {other}"
            body += " Сверьте спецификации, место поставки и цену на одинаковый объём."
        yield line(title, body, [evidence(a), evidence(b)])


def upgrade(offers, pairs):
    for pair in pairs:
        if not pair["direct"]:
            continue
        a, b = pair["first"], pair["second"]
        hits = [x for x in offers if key(x["name"]) == key(b["act"]["maker"])]
        if len(hits) != 1 or hits[0]["category"] != "likely":
            continue
        item = hits[0]
        # Never combine two product ranges of the same manufacturer.
        code = b["act"]["code"]
        if not code or not all(code in ref.get("quote", "") for ref in item["pairs"]["product"]):
            continue
        item["pairs"] = dict(
            item["pairs"],
            **{
                axis: [evidence(a), evidence(b)]
                for axis in ("buyers", "business", "region", "deployment")
            },
        )
        item.update(category="direct", gaps=[], label=peer_review.LABELS["direct"])
    offers.sort(key=lambda x: x["category"] != "direct")


def alternatives(research):
    records = {r["reg"]: r for r in research["records"]}
    yield from pair_lines(research["pairs"])
    for lead in research["signals"]:
        row = records[lead["reg"]]
        a = lead["source"]
        sources = [a, evidence(row)]
        buyer = lead["buyer"]
        if lead["kind"] == "planned":
            title = "Другой поставщик в закупках того же заказчика"
            text = lead["text"].rstrip(".")
            if notice := lead.get("notice"):
                sources = [
                    notice["buyers"],
                    notice["ref"],
                    notice["announcement"],
                    evidence(row),
                    a,
                ]
                text = (
                    f"По данным компании {lead['name']}, в {notice['year']} году группа заказчиков "
                    f"получила продукцию {notice['product']}. Среди них указан «{buyer}». "
                    "Объём этого покупателя отдельно не раскрыт. "
                    f"В {notice['published']} году поставщик сообщил о планах новой отгрузки. "
                    "Подтверждения приёмки этой партии не нашли."
                )
            else:
                text = "В публикации описаны планы поставки. " + text + "."
            text += " Для проверки взаимозаменяемости нужны спецификации обеих партий."
        else:
            title = "Другой вариант для того же заказчика"
            text = lead["text"].rstrip(".") + ". Публикация не заменяет акт приёмки по договору."
        yield line(title, text, sources)
    if (
        not research["pairs"]
        and not research["signals"]
        and any(r["inn"] == research["own"] for r in records.values())
    ):
        rows = [r for r in records.values() if r["inn"] == research["own"]][:3]
        yield line(
            "Проверка по заказчикам",
            "Двух актов приёмки сопоставимой продукции разных изготовителей у одного "
            "заказчика не нашли.",
            [evidence(r) for r in rows],
        )


def sales(research):
    own = research["own"]
    groups = defaultdict(dict)
    for r in research["records"]:
        if not own or r["inn"] != own:
            continue
        groups[r["buyer"], r["mode"]].setdefault(r["reg"], r)
    for rows in groups.values():
        selected = sorted(rows.values(), key=lambda x: x["date"])[:3]
        row = selected[0]
        refs = [evidence(r) for r in selected]
        customer = clean(row["buyer_name"])
        accepted = [r for r in selected if r["act"]]
        if accepted:
            yield line(
                f"Приёмка у заказчика «{customer}»",
                " ".join(act_phrase(r) for r in accepted) + " Оплату нужно проверять отдельно.",
                refs,
            )
            continue
        category = dict(service="Услуги", pilot="Испытания", goods="Договор поставки")[row["mode"]]
        body = row["subject"].strip().rstrip(".")
        if len(body) > 170:
            body = body[:165].rsplit(" ", 1)[0] + "…"
        terms = [
            when(r["date"]) + (" на " + money(r["amount"]) if r["amount"] else "") for r in selected
        ]
        if len(terms) > 1:
            body += (
                f". Заказчик заключил с одним поставщиком {len(terms)} договора. Даты и суммы — "
                + ", ".join(terms)
                + "."
            )
        else:
            body += f". Договор от {terms[0]}."
        if len(terms) == 1:
            body += terms_text(row)
        elif selected[-1].get("order"):
            body += " По последнему договору заказано "
            order = selected[-1]["order"]
            body += f"{order['quantity'].replace('.', ',')} {order['unit']}."
        if row["supplier"]:
            body += f" Поставщик в ЕИС — {row['supplier']}. ИНН совпадает с карточкой компании."
        if row["mode"] == "pilot":
            body += " Условия серийных закупок здесь не указаны."
        body += (
            " Приёмку работ и оплату проверить не удалось."
            if row["mode"] == "service"
            else " Объём принятой партии и оплату проверить не удалось."
        )
        if row.get("copies"):
            body += " Найденную копию документа нужно сверить с оригиналом."
            refs.extend(row["copies"])
        title = (
            f"Партия для испытаний у «{customer}»"
            if row["mode"] == "pilot"
            else f"{category} для «{customer}»"
        )
        yield line(title, body, refs)


def demand(research):
    other = [r for r in research["records"] if r["inn"] != research["own"] or not r["inn"]]
    seen = set()
    for r in sorted(other, key=lambda x: not bool(x["messages"])):
        if r["reg"] in seen or r["act"]:
            continue
        seen.add(r["reg"])
        name = clean(r["buyer_name"])
        title = f"Условия договора с «{name}»"
        body = r["subject"][:175].rstrip(".") + ". Договор от " + when(r["date"])
        if r["amount"]:
            body += " на " + money(r["amount"])
        body += "." + terms_text(r)
        if r["messages"]:
            body += (
                " Даты публикаций об исполнении — "
                + ", ".join(when(t) for t in r["messages"][:3])
                + "."
            )
        if not r["inn"]:
            body += " В карточке не назван поставщик."
        if r["mode"] == "service":
            body += " Цена услуги не сопоставима со стоимостью готового изделия."
        else:
            body += " Объём фактической поставки по этим сведениям установить нельзя."
        yield line(title, body, [evidence(r)])


def insert(ch, research):
    if not research:
        return
    if ch["id"] == "market":
        extra = list(alternatives(research))[:3]
    elif ch["id"] == "traction":
        # A projected benefit during a pilot is not a measured result of a shipment.
        for item in ch["lines"]:
            if not item["title"].startswith("Испытания"):
                continue
            sources = " ".join(s.get("quote", "") for s in item.get("sources", []) if s.get("url"))
            if not re.search(r"позвол\w+ (?:увеличить|снизить|сократить)", sources, re.I):
                continue
            first = item["text"].partition(". ")[0]
            if re.search("испытани", first, re.I) and not re.search(
                r"увелич|сниз|сократ", first, re.I
            ):
                item["text"] = (
                    first + ". Результат испытаний нельзя переносить на все поставки. "
                    "Объём и оплату нужно сверить отдельно."
                )
        extra = list(sales(research))[:3]
    elif ch["id"] == "business":
        extra = list(demand(research))[:2]
    else:
        return
    ch["lines"] = [*extra, *ch["lines"]]
