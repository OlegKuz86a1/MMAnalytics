"""Private, slide-bound legal evidence. An analyst decision never changes raw registry data."""

import time
from dataclasses import asdict
from datetime import date, datetime, timezone

import httpx

from ..research import deep, russian
from . import (
    automatic,
    checkpoints,
    discovery,
    documents,
    group_finance,
    identity_probe,
    identity_search,
    identity_web,
    recipient,
    registry_match,
)
from . import verification as v
from .intro import name_key

FILE = "identity-research.json"
DECISION = "identity-selection.json"
RULE = 1


def verified(report, binding):
    ident = binding.identity
    record = ident.get("registry_record") or {}
    return dict(
        digest=v.digest(report),
        checked=date.today().isoformat(),
        bound=ident["inn"],
        ogrn=binding.ogrn,
        company=ident["legal_name"],
        active=record.get("active", True),
        status=record.get("status"),
        status_date=record.get("status_date"),
        slides=binding.slides,
        basis=binding.basis,
        url=binding.source,
        registry=ident["registry"],
        candidates=[],
        group=False,
    )


def consistent(report, snapshot):
    if (
        snapshot.get("foreign")
        or snapshot.get("historical")
        or snapshot.get("cautions")
        or snapshot.get("incomplete")
        or snapshot["group"]
        or len(snapshot["candidates"]) != 1
    ):
        return False
    if recipient.signals([dict(name="", pages=report["slides"])])[0]:
        return False
    if any(any(automatic.identifiers(page["text"])) for page in report["slides"]):
        return False
    c = snapshot["candidates"][0]
    if c.get("name_only"):
        return False
    if c.get("owner_pages"):
        return bool(
            c.get("public_id") and c.get("legal_url") and c.get("registry_site")
            and c.get("product_url") and deep.host(c["product_url"]) == deep.host(c["legal_url"])
            and c.get("domain_match") and not c["later"]
            and identity_probe.eligible(report) and not automatic.introductions(report)
            and snapshot["recommendation"] == c["inn"]
        )
    if c.get("public_id") and c.get("legal_url") and c.get("applicant"):
        # With no contact domain, require an official registry site and
        # an exact full legal name plus director from the document.
        names = automatic.introductions(report)
        return bool(
            c.get("registry_site")
            and c["director"]
            and not c["later"]
            and identity_probe.eligible(report)
            and set(automatic.domains(report)) <= {deep.host(c["legal_url"])}
            and (c["domain_match"] or c["direct"] or c.get("address_match"))
            and (not names or set(names) == {name_key(c["company"])})
            and snapshot["recommendation"] == c["inn"]
        )
    return (
        (
            (c["direct"] and c["director"])
            or (
                c.get("mailbox")
                and c.get("applicant")
                and identity_probe.eligible(report)
                and not automatic.introductions(report)
            )
        )
        and c["domain_match"]
        and not c["later"]
        and len(automatic.domains(report)) == 1
        and snapshot["recommendation"] == c["inn"]
    )


async def select(report, keys, model):
    """Classify literal mentions first. Binding and investment terms remain separate."""
    from . import identity_roles, official_identity, official_sources, role_match
    from .llm import LocalTextClient

    if not keys.get("CHECKO_API_KEY") or not (
        identity_roles.configured() or isinstance(model, LocalTextClient)
    ):
        return await _select_registry(report, keys, model)

    roles = await discovery.limited(identity_roles.analyze, report, model, seconds=145)
    if roles is None:
        return await _select_registry(report, keys, model)
    # A named deal recipient or explicit identifier has its own stricter check.
    hits = recipient.signals([dict(name="", pages=report["slides"])])[0]
    has_id = any(any(automatic.identifiers(page["text"])) for page in report["slides"])
    options, chosen, partial = [], None, False
    if not hits and not has_id:

        async def lookup():
            choices, match, incomplete = await role_match.investigate(
                report, roles, keys["CHECKO_API_KEY"]
            )
            return dict(
                options=choices, binding=asdict(match) if match else None, partial=incomplete
            )

        async def registry_lookup():
            return await checkpoints.checkpoint(
                "identity_registry_roles",
                [
                    identity_roles.revision(),
                    v.digest(report),
                    report.get("_cover_ocr"),
                    report.get("_images"),
                    roles,
                ],
                lookup,
                ttl=900,
                usable=lambda row: bool(row["binding"] and not row["partial"]),
            )

        row = await discovery.limited(registry_lookup, seconds=36)
        partial = row is None or row["partial"]
        if row:
            options = row["options"]
            if row["binding"] and not partial:
                chosen = automatic.Binding(**row["binding"])
    if chosen:
        review = verified(report, chosen)
        review["role_evidence"] = roles
        return dict(binding=asdict(chosen), review=review)

    with official_sources.collect() as state:
        result = await _select_registry(report, keys, model)
    review = result.get("review") or {}
    if binding := result.get("binding"):
        identity = binding["identity"]
        conflict = any(x["inn"] == identity["inn"] and x.get("contradiction") for x in options)
        if (
            not hits
            and not has_id
            and not identity.get("product_owner")
            and not identity.get("maker")
            and official_sources.policy_only(binding["source"], state)
        ):
            result = dict(message="Сайт указал оператора обработки данных. Нужна связь с проектом.")
            review = {}
        elif not hits and role_match.unsafe_binding(roles, identity["legal_name"]):
            result = dict(message="У компании другая роль в проекте. Сверьте получателя средств.")
            review = {}
        elif (
            not hits
            and not has_id
            and review.get("active")
            and (conflict or (
                partial and not review.get("printed_identity")
                and not role_match.corroborated_cover(report, identity)
            ))
        ):
            result = dict(message="Сверка с Чеко не завершена. Проверьте юрлицо.")
            review = {}
        else:
            review["role_evidence"] = roles
            if (owner := identity.get("product_owner")) and owner.get("details"):
                review["owner_url"] = owner["details"]
            return result
    if not review:
        review = dict(
            digest=v.digest(report),
            checked=date.today().isoformat(),
            candidates=[],
            group=bool(identity_search.group_pages(report)),
            brand="",
            incomplete=True,
            recommendation="",
        )
    review["role_evidence"] = roles
    review["role_partial"] = partial
    existing = [
        c for c in review.get("candidates", []) if not role_match.negative(roles, c["company"])
    ]
    if not hits and not has_id and not review.get("foreign") and not review.get("historical"):
        seen = {x["inn"] for x in existing}
        existing.extend(c for c in options if c["inn"] not in seen)
        review["incomplete"] |= partial
    review["candidates"] = existing
    if not hits and not has_id and not any(
        review.get(k) for k in ("foreign", "historical", "cautions")
    ):
        match = await discovery.limited(
            official_identity.research, report, roles, review, state, keys, seconds=52
        )
        if match:
            linked, evidence = match
            proof = verified(report, linked)
            proof.update(role_evidence=roles, official=evidence, role_partial=partial)
            if review.get("group_finance"):
                proof["group_finance"] = review["group_finance"]
            return dict(binding=asdict(linked), review=proof)
    if review.get("recommendation") not in {x["inn"] for x in existing}:
        review["recommendation"] = ""
    if len(existing) == 1 and existing[0].get("name_only"):
        result["message"] = "В Чеко совпало название. Связь с проектом требует проверки."
    elif existing and not review["group"]:
        result["message"] = "Нашли возможные юрлица. Проверьте получателя инвестиций."
    elif not existing and partial and not review.get("cautions"):
        result["message"] = "Данных Чеко недостаточно для однозначного выбора юрлица."
    result["review"] = review
    return result


async def _select_registry(report, keys, model):
    """Explicit deal terms take precedence. A group structure alone cannot assign finances."""
    group = identity_search.group_pages(report)
    hits = recipient.signals([dict(name="", pages=report["slides"])])[0]
    message = "Проверьте, какое юрлицо группы получит инвестиции."
    bound = None
    blocked = False
    foreign = identity_web.foreign_name(
        dict(brand="", text=identity_search.pages(report))
    )
    trace = {}
    if not foreign and not group and not hits and keys.get("CHECKO_API_KEY"):
        from . import printed_identity

        hint = report.get("_identity_hint") or {}
        if (
            hint.get("printed_check", {}).get("result") == "verified"
            and hint.get("input_hash") == identity_probe.input_hash(report, model)
            and 0 <= time.time() - hint["created"] < 900
            and printed_identity.lead(report)
        ):
            trace = hint["printed_check"]
            match = automatic.Binding(**hint["binding"])
        else:
            match = await discovery.limited(
                printed_identity.resolve, report, keys["CHECKO_API_KEY"], trace, seconds=25
            )
        if match:
            review = dict(verified(report, match), printed_identity=True, printed_check=trace)
            return dict(binding=asdict(match), review=review)
    if not foreign and not group and not hits and model is not None:
        matched = await discovery.limited(
            identity_probe.select, report, keys["CHECKO_API_KEY"], model, seconds=35
        )
        blocked = bool(matched and matched.get("blocked"))
        if blocked:
            message = "Чеко не подтвердил одно юрлицо по всем данным из презентации."
        elif matched:
            binding = automatic.Binding(**matched["binding"])
            review = verified(report, binding)
            review["extraction"] = dict(model=matched["model"], **matched["evidence"])
            return dict(binding=matched["binding"], review=review)
    if (not group or hits) and not blocked and not foreign:
        try:
            binding = await automatic.resolve(report, keys["CHECKO_API_KEY"])
            bound = dict(binding=asdict(binding), review=verified(report, binding))
            if not group:
                return bound
        except automatic.UnresolvedError as exc:
            message = str(exc)

    result = await discovery.limited(identity_search.research, report, keys, model, seconds=120)
    if not result and not bound:
        return dict(message="Сверка с реестром прервалась. Повторите проверку позже.")
    snapshot, records = result or (dict(candidates=[], incomplete=True), {})
    if trace:
        snapshot["printed_check"] = trace
    if group and (snapshot["candidates"] or bound):
        review = bound["review"] if bound else snapshot
        review["group_finance"] = await discovery.limited(
            group_finance.collect,
            snapshot,
            records,
            keys["CHECKO_API_KEY"],
            bound["review"] if bound else None,
            seconds=36,
            default=dict(checked=review["checked"], partial=True, companies={}, events=[]),
        )
    if bound:
        return bound
    if not blocked and consistent(report, snapshot):
        c = snapshot["candidates"][0]
        ident, raw = records[c["inn"]]
        ident["registry_record"] = registry_match.record(raw, c["inn"])
        if c.get("owner_pages"):
            # Reuse the manufacturer path. Its accounts must never be treated as
            # the project's revenue or used to select the investment recipient.
            ident["maker"] = dict(source=c["product_url"], brand=ident["domain"].split(".")[0])
        binding = automatic.Binding(
            ident,
            c["ogrn"],
            c["slides"],
            "В презентации и на сайте из Чеко совпали разработчик и продукт. "
            "ИНН подтверждён. Руководитель проекта и получатель инвестиций требуют сверки."
            if c.get("owner_pages")
            else c["reasons"][0]
            if c.get("mailbox")
            else ("Название и руководитель совпали с Чеко. Сайт из реестра подтвердил ИНН."
                  if c.get("legal_url") and c.get("registry_site")
                  else "В презентации и Чеко совпали название, домен и ФИО руководителя."),
            c.get("legal_url") or ident["registry"],
            team_match=True,
        )
        proof = verified(report, binding)
        if c.get("owner_pages"):
            proof["product_url"] = c["product_url"]
        return dict(binding=asdict(binding), review=proof)
    if len(snapshot["candidates"]) == 1 and snapshot["candidates"][0].get("name_only"):
        message = "В Чеко совпало название. Связь компании с проектом пока не подтверждена."
    elif snapshot["candidates"]:
        message = (
            "Установлены связи компаний группы. Уточните получателя инвестиций."
            if snapshot["group"] and any(c["members"] for c in snapshot["candidates"])
            else "Нашли возможные юрлица. Проверьте получателя инвестиций."
        )
    elif snapshot.get("foreign") and snapshot.get("historical"):
        message = "В презентации есть иностранная организация. Российское совпадение архивное."
    elif foreign := snapshot.get("foreign"):
        message = (
            f"В презентации указана {foreign['company']}. Получатель инвестиций не установлен."
        )
    elif snapshot.get("cautions"):
        message = "В Чеко есть совпадение. Статус компании требует проверки."
    elif snapshot.get("literal") and snapshot.get("exact_hits", 0) > 1:
        message = "Название совпало у нескольких организаций. Проверьте ИНН заявителя."
    elif history := snapshot.get("historical"):
        basis = "по руководителю и домену" if history.get("via") == "officer" else "по названию"
        message = (
            f"В Чеко найдено совпадение {basis}. {history['company']} прекратило работу "
            f"{history['date']}. Действующее юрлицо не подтверждено."
        )
    elif snapshot.get("group"):
        message = "В презентации указана группа компаний. Получатель инвестиций не подтверждён."
    elif snapshot.get("exact_hits") == 1:
        message = "В Чеко найдено одно точное название. Реквизиты компании требуют сверки."
    elif snapshot.get("overflow"):
        message = "Слишком много одноимённых организаций. Данных для выбора юрлица недостаточно."
    elif snapshot["incomplete"]:
        message = "Чеко вернул неполные данные. Для выбора компании нужна повторная проверка."
    return dict(message=message, review=snapshot)


def save(folder, review):
    if not review:
        return
    record = dict(review, rule=RULE)
    # A new year of accounts must not change an analyst's choice of recipient.
    record["token"] = checkpoints.digest(
        {k: value for k, value in record.items() if k not in ("token", "group_finance")}
    )
    documents.store(folder / FILE, record)


def current(folder, report, check):
    review = v.read_bound(folder, report, FILE)
    if not review or review.get("rule") != RULE:
        return None
    if review.get("bound") != ((check or {}).get("profile") or {}).get("inn"):
        return None
    if check and (check.get("ogrn") and check["ogrn"] != review["ogrn"]):
        return None
    return review


def group_founder_note(report, review, filename):
    """Report a registry link, never infer an investment recipient from ownership."""
    data = review.get("group_finance") or {}
    brand = identity_web.root(review.get("brand") or "")
    companies = data.get("companies") or {}
    if not review.get("group") or not companies or len(brand) < 3 or not report.get("slides"):
        return
    pages = identity_search.group_pages(report)
    if not pages:
        return
    owners = {}
    seen = {row["inn"] for row in review.get("candidates", [])}
    for row in review.get("candidates", []):
        child = companies.get(row["inn"])
        if not child or row.get("later") or row.get("name_only"):
            continue
        if child["ogrn"] != row.get("ogrn") or child["inn"] != row["inn"]:
            continue
        matched = [n for n in row.get("slides", []) if n in pages
                   and identity_search.mentions(pages[n], child["company"])]
        if not matched:
            continue
        for edge in child["links"]:
            parent = companies.get(edge["parent"])
            if not parent or parent["inn"] == child["inn"]:
                continue
            if identity_web.root(parent["company"]) == brand:
                owners.setdefault(parent["inn"], {})[child["inn"]] = matched
    if len(owners) != 1:
        return
    inn, members = next(iter(owners.items()))
    if inn in seen or len(members) < 2:
        return
    parent = companies[inn]
    numbers = sorted({n for group in members.values() for n in group})
    refs = [dict(file=filename, part=n, place=f"Слайд {n}") for n in numbers]
    for card in [parent, *(companies[k] for k in sorted(members))]:
        refs.append(dict(url=card["url"], place="Чеко · " + card["company"]))
    return dict(
        company=parent["company"],
        text=(f"ИНН {inn}. В Чеко организация указана среди учредителей компаний "
              f"со схемы группы ({len(members)}). "
              "Участие в капитале не подтверждает, кто получит инвестиции."),
        sources=refs,
    )


def view(folder, report, check, summary):
    summary.pop("group_finance", None)
    review = current(folder, report, check)
    if not review:
        return
    if data := review.get("group_finance"):
        summary["group_finance"] = group_finance.present(data)
    if review.get("bound"):
        summary["identity_review"] = {
            k: review[k] for k in ("checked", "bound", "active", "basis", "status", "status_date")
        }
        refs = {review["registry"]: "Чеко"}
        refs.setdefault(review["url"], "Источник")
        for citation in (review.get("official") or {}).get("sources", []):
            refs[citation["url"]] = citation["place"]
        if review.get("owner_url"):
            refs[review["owner_url"]] = "Реквизиты правообладателя"
        if review.get("product_url"):
            refs.setdefault(review["product_url"], "Продукт на сайте компании")
        summary["identity_review"]["sources"] = [
            *[dict(url=url, place=place) for url, place in refs.items() if url],
            *[dict(file=summary["name"], part=n, place=f"Слайд {n}") for n in review["slides"]],
        ]
        return
    notes = []
    if founder := group_founder_note(report, review, summary.get("name", "")):
        notes.append(founder)
    for item in review.get("cautions", []):
        status = item["status"]
        if item.get("status_date"):
            status += " от " + ".".join(reversed(item["status_date"].split("-")))
        notes.append(
            dict(
                company=item["company"],
                text=f"ИНН {item['inn']}. По данным Чеко — {status}. "
                "Название есть в презентации. Связь со сделкой требует проверки.",
                sources=[
                    dict(url=item["url"], place="Чеко"),
                    *[
                        dict(file=summary["name"], part=n, place=f"Слайд {n}")
                        for n in item["slides"]
                    ],
                ],
            )
        )
    if not notes and (past := review.get("historical")):
        sources = [dict(url=past["url"], place="Чеко")]
        if past.get("source"):
            sources.append(dict(url=past["source"], place="Публикация"))
        notes.append(
            dict(
                company=past["company"],
                text=f"Компания прекратила работу {past['date']}. "
                     "Действующее юрлицо не подтверждено.",
                sources=sources
                + [
                    dict(file=summary["name"], part=n, place=f"Слайд {n}")
                    for n in past["slides"]
                ],
            )
        )
    if foreign := review.get("foreign"):
        sources = [
            dict(file=summary["name"], part=n, place=f"Слайд {n}") for n in foreign["slides"]
        ]
        if foreign.get("url"):
            sources.append(dict(url=foreign["url"], place="Сайт компании"))
        note = (
            "Название и правовая форма совпали с данными на сайте компании."
            if foreign.get("url")
            else "Название есть в презентации. Внешнего подтверждения пока нет."
        )
        if foreign.get("applicant"):
            note = "В презентации компания указана как заявитель проекта. " + note
        if record := foreign.get("gleif"):
            sources.append(dict(url=record["url"], place="Реестр GLEIF"))
            if record["number_match"]:
                note += " Название и регистрационный номер совпали с данными реестра GLEIF."
            else:
                note += " В GLEIF совпало название. Регистрационный номер требует сверки."
        if (summary.get("recipient") or {}).get("state") != "named":
            note += " Получатель инвестиций не установлен."
        company = dict(foreign, sources=sources, text=note)
        separate = foreign.get("applicant") and review.get("literal")
        if not notes and not review["candidates"] and not separate:
            summary["identity_review"] = dict(foreign=company, checked=review["checked"])
            return
        notes.append(company)
    if not review["candidates"]:
        if (not notes or (foreign or {}).get("applicant")) and (literal := review.get("literal")):
            count = review.get("exact_hits", 0)
            text = "Связь с действующим юрлицом пока не подтверждена."
            if count > 1:
                text = f"Совпадений по названию в Чеко — {count}. Для выбора нужен ИНН."
            notes.append(
                dict(
                    company=literal["company"],
                    text=text,
                    sources=[
                        dict(file=summary["name"], part=n, place=f"Слайд {n}")
                        for n in literal["slides"]
                    ],
                )
            )
        if notes:
            summary["identity_review"] = dict(notes=notes, checked=review["checked"])
        return
    details = {
        k: review[k] for k in ("checked", "token", "group", "brand", "incomplete", "recommendation")
    }
    details["notes"] = notes
    details["candidates"] = []
    for c in review["candidates"]:
        sources = [
            *c["sources"],
            *[dict(file=summary["name"], part=n, place=f"Слайд {n}") for n in c["slides"]],
        ]
        details["candidates"].append(dict(c, sources=sources))
    summary["identity_review"] = details
    role = summary.get("recipient") or {}
    if role.get("state") in ("named", "review"):
        return
    if data and role.get("state") == "unknown" and not role.get("candidate"):
        # A single matching founder is a contact for due diligence, never proof of a deal.
        owners = {link["parent"] for c in data["companies"].values() for link in c["links"]}
        contacts = [
            c for c in details["candidates"] if c["inn"] in owners and c["members"] and c["direct"]
        ]
        if len(contacts) == 1:
            c = contacts[0]
            summary["recipient"] = dict(
                role,
                candidate=dict(
                    company=c["company"],
                    inn=c["inn"],
                    text="Бренд совпадает. Чеко подтверждает участие в компаниях со схемы. "
                    "Уточните у команды, через какое юрлицо оформляют сделку.",
                    sources=c["sources"],
                ),
            )
    details["editable"] = True
    decision = documents.load(folder / DECISION, {})
    details["revision"] = checkpoints.digest(
        [review["token"], summary["revision"], summary["version"], decision]
    )
    if (
        decision.get("token") != review["token"]
        or decision.get("report_revision") != summary["revision"]
    ):
        return
    for c in details["candidates"]:
        if decision.get("inn") == c["inn"] and decision.get("ogrn") == c["ogrn"]:
            details["selection"] = c["inn"]
            summary["recipient"] = dict(
                state="analyst",
                inn=c["inn"],
                text=f"Аналитик указал получателя инвестиций — {c['company']}, ИНН {c['inn']}. "
                "Чеко подтверждает реквизиты. Условия сделки проверяются отдельно.",
                sources=[c["sources"][0]],
            )
            break


async def decide(folder, report, check, summary, revision, inn, key):
    """Only choose an offered and still active legal entity, or explicitly clear the choice."""
    view(folder, report, check, summary)
    details = summary.get("identity_review") or {}
    if not details.get("editable") or details.get("revision") != revision:
        raise ValueError("Список компаний изменился. Обновите отчёт.")
    decision = dict(
        token=details["token"],
        report_revision=summary["revision"],
        inn=inn,
        at=datetime.now(timezone.utc).isoformat(),
    )
    if inn:
        item = next((x for x in details["candidates"] if x["inn"] == inn), None)
        if not item:
            raise ValueError("Выберите компанию из списка.")
        async with httpx.AsyncClient(timeout=12, trust_env=False) as client:
            response = await russian.registry(client, key, inn)
            identity = russian.identify(inn, response)
            if (
                identity["legal_name"] != item["company"]
                or response["data"]["ОГРН"] != item["ogrn"]
            ):
                raise ValueError("Данные Чеко изменились. Повторите проверку.")
        decision["ogrn"] = item["ogrn"]
    documents.store(folder / DECISION, decision)
    return dict(inn=inn)
