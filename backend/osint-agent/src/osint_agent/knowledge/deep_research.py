"""B7. Приём одной проверенной версии исследования рынка и конкурентов (deep-1).

Формат — spec/09_DEEP_RESEARCH.md. Вход — сохранённый отчёт сборщика (JSON)
и область доступа, проверенная сервером. Сборщик и хранилище версий ведёт
Astra; здесь — только приём в историю фонда. Внешних запросов нет.

Правила приёма:
- фонд задаёт сервер: поле файла или выбор в браузере основанием доступа
  не служит; без прав импорт запрещён;
- в историю переносится только блок deep: компания, продукт, дата среза,
  время получения, фрагменты с адресом, типом и статусом. Разделы, сводки
  и прочие поля файла не переносятся, неизвестные поля не передаются дальше;
- повторный импорт той же версии ничего не меняет; тот же идентификатор с
  иным содержимым — конфликт, импорт заблокирован (правила B1, K3.3);
- исходник хранится неизменным, а при чтении применяется актуальная проверка
  сборщика `research.deep.present`: то, что она отклонила, в ответы не попадает.

Три уровня свидетельства:
- page_confirmation — фрагмент обнаружен на странице (matched, адрес действителен);
- search_hint — поисковая подсказка: страница не проверена или недоступна;
  долю, лидерство, продажи, заменяемость и заказ она не подтверждает;
- hypothesis — вывод по правилам кода из подтверждённых фрагментов; не факт.
"""

from __future__ import annotations

import re
from collections.abc import Mapping
from datetime import date, datetime
from typing import Any

from osint_agent.knowledge.history import (
    QUARANTINE_WORKSPACE,
    HistoryService,
    SnapshotEvent,
)
from osint_agent.knowledge.rights import identifiers

DEEP_FORMAT = "deep-1"
DEEP_SOURCE_SYSTEM = "deep-1"
DEEP_SOURCE_TYPE = "deep_research"

PAGE_CONFIRMATION = "page_confirmation"
SEARCH_HINT = "search_hint"
HYPOTHESIS = "hypothesis"
CONTEXT = "context"  # карточка вне поддерживаемых категорий — не свидетельство
DUPLICATE = "duplicate"  # повтор уже активной карточки версии

KINDS = ("profile", "market", "competitor", "demand")  # поддерживаемые категории
CONTEXT_KIND = "context"
STATUSES = ("matched", "lead", "unavailable")
DUPLICATE_STATUS = "duplicate"
REGIONS = ("RU", "global")
_ID = re.compile(r"[0-9a-f]{32}")
_DOMAIN = re.compile(r"[a-z0-9-]+(?:[.][a-z0-9-]+)*[.][a-z]{2,}")
_DATE = re.compile(r"\d{4}-\d{2}-\d{2}")


class DeepFormatError(ValueError):
    """Файл не соответствует формату deep-1. Код причины — в `code`."""

    def __init__(self, code: str, detail: str = "") -> None:
        super().__init__(f"{code}: {detail}" if detail else code)
        self.code = code
        self.detail = detail


def _text(value: Any, code: str, *, limit: int) -> str:
    if not isinstance(value, str) or not value.strip() or len(value) > limit:
        raise DeepFormatError(code)
    return value.strip()


def _iso_date(value: Any, code: str) -> date | None:
    if value is None:
        return None
    if not isinstance(value, str) or not _DATE.fullmatch(value):
        raise DeepFormatError(code)
    try:
        return date.fromisoformat(value)
    except ValueError as exc:
        raise DeepFormatError(code) from exc


def _valid_url(url: Any) -> bool:
    """Адрес страницы признаётся тем же правилом, что и в сборщике:
    https, обычный домен, без локальных адресов и служебных символов."""
    from osint_agent.research.memo_sources import source_url

    return isinstance(url, str) and bool(source_url(url))


def _card(
    raw: Any, index: int, cutoff: date, seen_refs: set[str], skipped: list[dict[str, str]]
) -> dict[str, Any] | None:
    where = f"sources[{index}]"
    if not isinstance(raw, Mapping):
        raise DeepFormatError("source_invalid", where)
    ref = _text(raw.get("ref"), "source_ref_invalid", limit=40)
    if ref in seen_refs:
        raise DeepFormatError("source_ref_duplicate", ref)
    seen_refs.add(ref)
    kind, status, region = raw.get("kind"), raw.get("status"), raw.get("region")
    if (
        kind not in (*KINDS, CONTEXT_KIND)
        or status not in (*STATUSES, DUPLICATE_STATUS)
        or region not in REGIONS
    ):
        raise DeepFormatError("source_invalid", f"{where}: kind, status или region")
    if not isinstance(raw.get("url"), str) or not raw["url"]:
        raise DeepFormatError("source_url_missing", where)
    quote = _text(raw.get("quote"), "source_quote_invalid", limit=620)
    when = _iso_date(raw.get("date"), "source_date_invalid")
    if when is not None and when > cutoff:
        # Публикация после даты среза в версию не входит (K5: поздние исключить).
        skipped.append({"ref": ref, "reason": "source_after_cutoff"})
        seen_refs.discard(ref)
        return None
    card: dict[str, Any] = {
        "ref": ref,
        "kind": kind,
        "status": status,
        "region": region,
        "url": raw["url"],
        "quote": quote,
        "date": when.isoformat() if when else None,
    }
    for name in ("title", "host", "provider", "role", "scope", "indicator"):
        value = raw.get(name)
        if isinstance(value, str) and value.strip():
            card[name] = value.strip()
    if (
        isinstance(raw.get("round"), int)
        and not isinstance(raw.get("round"), bool)
        and raw["round"] >= 1
    ):
        card["round"] = raw["round"]
    if "estimate" in raw:
        card["estimate"] = raw["estimate"] is True
    mention = raw.get("corroboration")
    if (
        isinstance(mention, Mapping)
        and isinstance(mention.get("url"), str)
        and isinstance(mention.get("quote"), str)
    ):
        card["corroboration"] = {
            "url": mention["url"],
            "quote": mention["quote"],
            "status": (
                mention.get("status")
                if mention.get("status") in (*STATUSES, DUPLICATE_STATUS)
                else None
            ),
            **({"host": mention["host"]} if isinstance(mention.get("host"), str) else {}),
        }
    return card


def validate_report(raw: Any) -> tuple[dict[str, Any], dict[str, Any]]:
    """Проверка формата deep-1. Возвращает пакет для истории и заметки о приёме.

    Пакет содержит только поля формата. В заметках — игнорированные поля
    файла и карточки, исключённые по дате среза."""
    if not isinstance(raw, Mapping):
        raise DeepFormatError("report_not_an_object")
    report_id = raw.get("id")
    if not isinstance(report_id, str) or not _ID.fullmatch(report_id):
        raise DeepFormatError("id_invalid")
    created_raw = raw.get("created_at")
    try:
        created = (
            datetime.fromisoformat(created_raw.replace("Z", "+00:00"))
            if isinstance(created_raw, str)
            else None
        )
    except ValueError as exc:
        raise DeepFormatError("created_at_invalid") from exc
    if created is None:
        raise DeepFormatError("created_at_invalid")
    if created.tzinfo is None or created.utcoffset() is None:
        raise DeepFormatError("created_at_timezone_missing")
    cutoff = _iso_date(raw.get("cutoff"), "cutoff_invalid") or date.min
    if cutoff > created.date():
        raise DeepFormatError("cutoff_after_created", cutoff.isoformat())
    ru = _text(raw.get("ru"), "product_invalid", limit=110)
    en = _text(raw.get("en"), "product_invalid", limit=110)
    deep = raw.get("deep")
    if not isinstance(deep, Mapping):
        raise DeepFormatError("deep_missing")
    if deep.get("version") != DEEP_FORMAT:
        raise DeepFormatError("deep_version_unsupported", str(deep.get("version")))
    company = _text(deep.get("company"), "company_invalid", limit=80)
    domain = _text(deep.get("domain"), "domain_invalid", limit=120)
    if not _DOMAIN.fullmatch(domain):
        raise DeepFormatError("domain_invalid", domain)
    rows = deep.get("sources")
    if not isinstance(rows, list):
        raise DeepFormatError("sources_invalid")
    seen: set[str] = set()
    skipped: list[dict[str, str]] = []
    sources = [
        card
        for card in (_card(row, i, cutoff, seen, skipped) for i, row in enumerate(rows))
        if card
    ]
    gaps_raw = deep.get("gaps", [])
    if not isinstance(gaps_raw, list) or not all(isinstance(g, str) for g in gaps_raw):
        raise DeepFormatError("gaps_invalid")
    named_raw = deep.get("named", [])
    if not isinstance(named_raw, list):
        raise DeepFormatError("named_invalid")
    named = []
    for row in named_raw:
        if not isinstance(row, Mapping):
            raise DeepFormatError("named_invalid")
        keep = {
            k: row[k].strip()
            for k in ("ref", "name", "quote")
            if isinstance(row.get(k), str) and row[k].strip()
        }
        second = row.get("second")
        if isinstance(second, Mapping) and isinstance(second.get("url"), str):
            keep["second"] = {
                "url": second["url"],
                "quote": second.get("quote") if isinstance(second.get("quote"), str) else "",
            }
        named.append(keep)
    known_top = {"id", "created_at", "cutoff", "ru", "en", "deep"}
    known_deep = {
        "version",
        "company",
        "domain",
        "industry",
        "sources",
        "gaps",
        "closed",
        "initial",
        "differences",
        "named",
    }
    ignored = sorted(
        [k for k in raw if k not in known_top] + [f"deep.{k}" for k in deep if k not in known_deep]
    )
    package = {
        "format": DEEP_FORMAT,
        "id": report_id,
        "created_at": created.isoformat(),
        "cutoff": cutoff.isoformat(),
        "ru": ru,
        "en": en,
        "deep": {
            "version": DEEP_FORMAT,
            "company": company,
            "domain": domain,
            "sources": sources,
            "gaps": list(dict.fromkeys(gaps_raw)),
            **({"named": named} if named else {}),
            **(
                {"industry": deep["industry"].strip()}
                if isinstance(deep.get("industry"), str) and deep["industry"].strip()
                else {}
            ),
        },
    }
    return package, {"ignored_fields": ignored, "skipped_sources": skipped}


def presented(report: Mapping[str, Any]) -> dict[str, Any]:
    """Копия отчёта после актуальной проверки сборщика. Исходник не меняется."""
    try:
        from osint_agent.research.deep import present
    except Exception as exc:  # noqa: BLE001 — без проверки сборщика версию не выдаём
        raise DeepFormatError("present_unavailable") from exc
    package = dict(report)
    deep = dict(package.get("deep") or {})
    # Проверка сборщика пересчитывает `closed` по актуальным пробелам; в пакете
    # истории этого служебного поля нет — подставляем пустой список.
    deep.setdefault("closed", [])
    deep.setdefault("initial", [])
    deep.setdefault("named", [])
    package["deep"] = deep
    return present(package)


def evidence_level(card: Mapping[str, Any]) -> str:
    """Уровень карточки версии.

    Подтверждение из страницы — только matched по поддерживаемой категории с
    действительным адресом страницы. Контекст (kind=context) и повтор
    (status=duplicate) свидетельством не являются и в ответы не попадают.
    Остальное — поисковая подсказка."""
    if card.get("kind") == CONTEXT_KIND:
        return CONTEXT
    if card.get("status") == DUPLICATE_STATUS:
        return DUPLICATE
    if card.get("status") == "matched" and _valid_url(card.get("url")):
        return PAGE_CONFIRMATION
    return SEARCH_HINT


def deep_origin_id(workspace_id: str, report_id: str) -> str:
    return f"deep:{workspace_id}:{DEEP_SOURCE_SYSTEM}:{report_id}"


def check_import_authority(
    workspace_id: str | None, actor: Any, *, deal_id: str | None = None
) -> None:
    """Приём разрешён только в явный фонд отправителя; сделка — только с
    правами на неё и на этап. Файл и браузер в проверке не участвуют."""
    from osint_agent.knowledge.access import Principal

    if not isinstance(actor, Principal):
        raise PermissionError("actor_type_unsupported")
    if not workspace_id or workspace_id == QUARANTINE_WORKSPACE:
        raise PermissionError("workspace_required")
    if not actor.is_unrestricted:
        _spaces, deals, stages = actor.rights()
        if workspace_id not in identifiers(actor.allowed_workspaces):
            raise PermissionError("workspace_not_authorized")
        if deal_id is not None and (deal_id not in deals or not stages):
            raise PermissionError("deal_not_authorized")


def import_deep_report(
    report: Any,
    *,
    workspace_id: str | None,
    actor: Any,
    backend: Any,
    deal_id: str | None = None,
) -> dict[str, Any]:
    """Приём одной проверенной версии в историю фонда.

    Правила повтора и конфликта — общие с B1: тот же идентификатор и то же
    содержимое дают «existed» без изменений, тот же идентификатор с иным
    содержимым — «conflict», новая версия не записывается."""
    check_import_authority(workspace_id, actor, deal_id=deal_id)
    package, notes = validate_report(report)
    source = package["deep"]["sources"]
    levels = {PAGE_CONFIRMATION: 0, SEARCH_HINT: 0, CONTEXT: 0, DUPLICATE: 0}
    for card in source:
        levels[evidence_level(card)] += 1
    event = SnapshotEvent(
        workspace_id=workspace_id,
        source_id=package["id"],
        version_no=1,
        status="completed" if not package["deep"]["gaps"] else "partial",
        source_system=DEEP_SOURCE_SYSTEM,
        as_of=date.fromisoformat(package["cutoff"]),
        payload=package,
        actor=str(getattr(actor, "name", "") or ""),
    )
    result = HistoryService(backend).record_snapshot(event, actor)
    return {
        "outcome": result.outcome,
        "reason": result.reason,
        # Строка при любом исходе: при повторе база отдаёт идентификатор объектом UUID.
        "version_id": None if result.version_id is None else str(result.version_id),
        "report_id": package["id"],
        "workspace_id": workspace_id,
        "product": {"ru": package["ru"], "en": package["en"]},
        "cutoff": package["cutoff"],
        "sources": {"total": len(source), **levels},
        **notes,
    }


def _locator(card: Mapping[str, Any], *, ref: str | None = None) -> str:
    import json

    keep = {
        k: card[k]
        for k in ("kind", "status", "region", "date", "round", "role", "scope", "host")
        if k in card
    }
    return json.dumps({"ref": ref or card["ref"], "url": card["url"], **keep}, ensure_ascii=False)


def index_deep_version(
    repo: Any, version_row: Mapping[str, Any], *, outbox_id: str | None = None
) -> dict[str, Any]:
    """Индексация принятой версии: документ версии, свидетельства и текстовые
    фрагменты. Повтор безопасен: документ находится по ключу происхождения.

    Содержимое берётся после актуальной проверки сборщика: отклонённые ею
    упоминания в свидетельства не попадают. Уровень каждого свидетельства —
    подтверждение из страницы либо поисковая подсказка."""
    from osint_agent.knowledge.ingestion import EXTRACTION_VERSION

    version_id = str(version_row["id"])
    workspace = version_row.get("workspace_id") or ""
    payload = version_row.get("summary_json")
    if isinstance(payload, str):
        import json

        payload = json.loads(payload)
    origin = deep_origin_id(workspace, str(version_row.get("source_id")))
    existing = repo.get_history_document_by_origin(origin, workspace or None)
    if existing:
        if outbox_id:
            repo.mark_outbox_done(outbox_id)
        repo.mark_analysis_version_indexed(version_id)
        return {
            "document_id": str(existing["id"]),
            "skipped": True,
            "evidence_ids": [],
            "levels": {},
        }

    package, _notes = validate_report(payload)
    deep = presented(package)["deep"]
    report_id = package["id"]
    levels = {PAGE_CONFIRMATION: 0, SEARCH_HINT: 0, CONTEXT: 0, DUPLICATE: 0}
    rows: list[tuple[str, Mapping[str, Any], str]] = []
    for card in deep["sources"]:
        level = evidence_level(card)
        levels[level] += 1
        if level in (CONTEXT, DUPLICATE):
            continue  # не свидетельство: в поиск и свидетельства не попадает
        rows.append((card["ref"], card, level))
        mention = card.get("corroboration")
        if level == PAGE_CONFIRMATION and mention and mention.get("status") == "matched":
            rows.append((f"{card['ref']}+", {**card, **mention}, PAGE_CONFIRMATION))

    doc_id = repo.add_document(
        source_type=DEEP_SOURCE_TYPE,
        title=f"Исследование рынка: {deep['company']} · {package['ru']}",
        origin_id=origin,
        metadata={
            "format": DEEP_FORMAT,
            "report_id": report_id,
            "company": deep["company"],
            "domain": deep["domain"],
            "product_ru": package["ru"],
            "product_en": package["en"],
            "cutoff": package["cutoff"],
            "created_at": package["created_at"],
            "gaps": deep["gaps"],
            "provenance": "deep_research",
            "source_levels": levels,
        },
        workspace_id=workspace or None,
        published_at=datetime.fromisoformat(package["cutoff"]),
        version_id=version_id,
    )
    evidence_ids: list[str] = []
    for ref, card, level in rows:
        eid = repo.add_evidence_reviewed(
            card["quote"],
            claim_type=level,
            document_id=doc_id,
            quote=card["quote"],
            locator=_locator(card, ref=ref),
            period=(card.get("date") or "")[:4] or None,
            geography=card.get("region"),
            workspace_id=workspace or None,
            verification_status=str(card.get("status") or "lead"),
        )
        evidence_ids.append(eid)
        levels[level] += 1
        repo.add_chunk(
            document_id=doc_id,
            evidence_id=eid,
            text=card["quote"],
            lang="ru" if card.get("region") == "RU" else "en",
            token_count=max(1, len(card["quote"]) // 4),
            chunk_index=len(evidence_ids) - 1,
            heading=f"deep:{card.get('kind')}:{level}",
            preprocessing_version=EXTRACTION_VERSION,
            profile_id="deep-1",
            version_id=version_id,
        )
    repo.set_document_index_status(doc_id, "ready" if evidence_ids else "empty")
    repo.mark_analysis_version_indexed(version_id)
    if outbox_id:
        repo.mark_outbox_done(outbox_id)
    return {"document_id": doc_id, "skipped": False, "evidence_ids": evidence_ids, "levels": levels}


def process_deep_version(repo: Any, version_id: str) -> dict[str, Any]:
    """Индексирует одну версию и гасит её отложенные события (повтор безопасен)."""
    version = repo.get_analysis_version_row(version_id)
    if version is None:
        raise ValueError("version_not_found")
    result = index_deep_version(repo, version)
    for event in repo.pending_outbox_events(version_id):
        repo.mark_outbox_done(str(event["id"]))
    return result


def bind_version_to_deal(repo: Any, report_id: str, *, workspace_id: str, deal_id: str) -> str:
    """Явная привязка принятой версии к сделке фонда (оператор, не совпадение
    названий). Версия, уже привязанная к другой сделке, не переносится."""
    origin = repo.get_history_document_by_origin(
        deep_origin_id(workspace_id, report_id), workspace_id
    )
    if origin is None:
        raise ValueError("version_not_indexed")
    document = repo.get_document_by_id(str(origin["id"]), allowed_workspaces=[workspace_id])
    if document is None:
        raise ValueError("version_not_available")
    if document.get("deal_id") and document["deal_id"] != deal_id:
        raise ValueError("document_bound_to_other_deal")
    if repo.get_deal_workspace(deal_id) != workspace_id:
        raise ValueError("deal_not_in_workspace")
    if not repo.bind_document_to_deal(
        str(document["id"]), deal_id=deal_id, workspace_id=workspace_id
    ):
        raise ValueError("document_bound_to_other_deal")
    return str(document["id"])
