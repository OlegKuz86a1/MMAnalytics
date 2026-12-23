"""Private, slide-bound legal evidence. An analyst decision never changes raw registry data."""

import asyncio
from dataclasses import asdict
from datetime import date, datetime, timezone

import httpx

from ..research import russian
from . import automatic, checkpoints, documents, identity_search, recipient, registry_match
from . import verification as v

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
    if snapshot.get("incomplete") or snapshot["group"] or len(snapshot["candidates"]) != 1:
        return False
    if recipient.signals([dict(name="", pages=report["slides"])])[0]:
        return False
    if any(any(automatic.identifiers(page["text"])) for page in report["slides"]):
        return False
    c = snapshot["candidates"][0]
    return (
        c["direct"]
        and c["director"]
        and c["domain_match"]
        and not c["later"]
        and len(automatic.domains(report)) == 1
        and snapshot["recommendation"] == c["inn"]
    )


async def select(report, keys, model):
    """Explicit deal terms take precedence. A group structure alone cannot assign finances."""
    group = identity_search.group_pages(report)
    hits = recipient.signals([dict(name="", pages=report["slides"])])[0]
    message = "Проверьте, какое юрлицо группы получит инвестиции."
    if not group or hits:
        try:
            binding = await automatic.resolve(report, keys["CHECKO_API_KEY"])
            return dict(binding=asdict(binding), review=verified(report, binding))
        except automatic.UnresolvedError as exc:
            message = str(exc)

    try:
        snapshot, records = await asyncio.wait_for(
            identity_search.research(report, keys, model), 120
        )
    except (TimeoutError, httpx.HTTPError):
        return dict(message="Сверка с реестром прервалась. Повторите проверку позже.")
    if consistent(report, snapshot):
        c = snapshot["candidates"][0]
        ident, raw = records[c["inn"]]
        ident["registry_record"] = registry_match.record(raw, c["inn"])
        binding = automatic.Binding(
            ident,
            c["ogrn"],
            c["slides"],
            "В презентации и Чеко совпали название, домен и ФИО руководителя.",
            ident["registry"],
            team_match=True,
        )
        return dict(binding=asdict(binding), review=verified(report, binding))
    if snapshot["candidates"]:
        message = (
            "Установлены связи компаний группы. Уточните получателя инвестиций."
            if snapshot["group"] and any(c["members"] for c in snapshot["candidates"])
            else "Нашли возможные юрлица. Проверьте получателя инвестиций."
        )
    elif snapshot["incomplete"]:
        message = "Чеко вернул неполные данные. Для выбора компании нужна повторная проверка."
    return dict(message=message, review=snapshot)


def save(folder, review):
    if not review:
        return
    record = dict(review, rule=RULE)
    record["token"] = checkpoints.digest(record)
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


def view(folder, report, check, summary):
    review = current(folder, report, check)
    if not review:
        return
    if review.get("bound"):
        summary["identity_review"] = {
            k: review[k] for k in ("checked", "bound", "active", "basis", "status", "status_date")
        }
        summary["identity_review"]["sources"] = [
            dict(url=review["registry"], place="Чеко"),
            dict(url=review["url"], place="Источник"),
            *[dict(file=summary["name"], part=n, place=f"Слайд {n}") for n in review["slides"]],
        ]
        return
    if not review["candidates"]:
        return
    details = {
        k: review[k] for k in ("checked", "token", "group", "brand", "incomplete", "recommendation")
    }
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
