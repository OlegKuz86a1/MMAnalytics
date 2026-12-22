"""B7. Приём версий глубоких исследований (deep-1) и ответы по версиям (задание Б).

Только вымышленные данные (spec/09_DEEP_RESEARCH.md). Часть проверок — без
базы (формат, права, повтор и конфликт); индексация, изоляция фондов и чат —
на одноразовой PostgreSQL.
"""

from __future__ import annotations

import json
import os
from copy import deepcopy
from datetime import date
from decimal import Decimal
from types import SimpleNamespace

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from test_b3_chat import _Ctx

from osint_agent.api.history_chat import mount, unmount
from osint_agent.knowledge.access import Principal
from osint_agent.knowledge.deep_answers import (
    answer_comparison,
    answer_estimates,
    answer_gaps,
    extract_estimate,
)
from osint_agent.knowledge.deep_research import (
    CONTEXT,
    DUPLICATE,
    PAGE_CONFIRMATION,
    SEARCH_HINT,
    DeepFormatError,
    evidence_level,
    import_deep_report,
    process_deep_version,
    validate_report,
)
from osint_agent.knowledge.history import (
    OUTCOME_ADDED,
    OUTCOME_CONFLICT,
    OUTCOME_EXISTED,
    HistoryService,
    PgHistoryBackend,
    SqliteHistoryBackend,
)
from osint_agent.knowledge.history_chat import HistoryChatService
from osint_agent.knowledge.pg_repository import KnowledgePgRepository

DSN = os.environ.get("KNOWLEDGE_DATABASE_URL", "")

FUND_A, FUND_B = "fund-deep-a", "fund-deep-b"
RID_V1 = "ab0123456789abcdef0123456789abcd"
RID_V2 = "ab0123456789abcdef0123456789abce"
RID_SENSOR_B = "ab0123456789abcdef0123456789abcf"
RID_FUND_B = "ab0123456789abcdef0123456789abd0"


def _card(ref, kind, status, url, quote, **extra):
    return {
        "ref": ref,
        "kind": kind,
        "title": f"Страница {ref}",
        "host": url.split("/")[2],
        "url": url,
        "quote": quote,
        "status": status,
        "date": None,
        "region": "global",
        "round": 1,
        "provider": "synthetic",
        **extra,
    }


def _sources(
    market_quote="The global training sensors market was valued at USD 1,200 million in 2025.",
):
    """Вымышленные карточки: профиль, оценка рынка, аналог с упоминанием на
    другом сайте, непроверенный кандидат, недоступная страница закупки."""
    return [
        _card(
            "S1",
            "profile",
            "matched",
            "https://sample.example/device",
            "Учебная компания выпускает учебные датчики для проверки стендов.",
            region="RU",
        ),
        _card(
            "S2",
            "market",
            "matched",
            "https://market.example/report-2025",
            market_quote,
            date="2026-01-15",
            estimate=True,
            scope="training sensors",
        ),
        _card(
            "S3",
            "competitor",
            "matched",
            "https://alpha.example/products",
            "Alpha offers training sensors for laboratory stands.",
            role="product",
            corroboration={
                "url": "https://beta.example/case",
                "quote": "Training sensors by Alpha are installed at the training stand.",
                "host": "beta.example",
                "status": "matched",
            },
        ),
        _card(
            "S4",
            "competitor",
            "lead",
            "https://gamma.example/catalog",
            "Gamma: аналоги учебных датчиков для лабораторий.",
            role="context",
        ),
        _card(
            "S5",
            "demand",
            "unavailable",
            "https://tender.example/notice-1",
            "Поставка учебных датчиков для нужд учебного центра.",
            region="RU",
        ),
    ]


def _report(
    report_id=RID_V1,
    *,
    created="2026-04-01T10:00:00+03:00",
    cutoff="2026-03-31",
    ru="учебные датчики",
    en="training sensors",
    company="Учебная компания",
    domain="sample.example",
    sources=None,
    gaps=None,
    extra_deep=None,
):
    return {
        "id": report_id,
        "created_at": created,
        "cutoff": cutoff,
        "ru": ru,
        "en": en,
        "deep": {
            "version": "deep-1",
            "company": company,
            "domain": domain,
            "sources": deepcopy(_sources() if sources is None else sources),
            "gaps": ["competitors_ru", "demand"] if gaps is None else gaps,
            **deepcopy(extra_deep or {}),
        },
        # Поля файла, которые в историю не переносятся.
        "sections": {"competitors": [{"url": "https://gamma.example/catalog", "excerpt": "Gamma"}]},
        "summary": {"market": "Оценки авторов относятся к указанным сегментам."},
        "market_signals": [],
        "comparisons": [],
    }


def _member(fund, *more):
    return Principal(name="analyst-deep", allowed_workspaces=frozenset({fund, *more}))


# --- формат deep-1 ---------------------------------------------------------------------


def test_spec_example_is_accepted_and_only_known_fields_are_kept():
    example = {
        "id": "ab0123456789abcdef0123456789abcd",
        "created_at": "2026-12-16T08:00:00+03:00",
        "cutoff": "2026-12-16",
        "ru": "учебные датчики",
        "en": "training sensors",
        "deep": {
            "version": "deep-1",
            "company": "Учебная компания",
            "domain": "sample.example",
            "sources": [
                {
                    "ref": "S1",
                    "kind": "profile",
                    "url": "https://sample.example/device",
                    "quote": "Учебная компания выпускает датчики для проверки стенда.",
                    "status": "matched",
                    "date": None,
                    "region": "RU",
                    "round": 1,
                }
            ],
            "gaps": ["market_global", "competitors_ru"],
        },
    }
    package, notes = validate_report(example)
    assert set(package) == {"format", "id", "created_at", "cutoff", "ru", "en", "deep"}
    assert (
        package["cutoff"] == "2026-12-16" and package["created_at"] == "2026-12-16T08:00:00+03:00"
    )
    assert set(package["deep"]) == {"version", "company", "domain", "sources", "gaps"}
    assert notes == {"ignored_fields": [], "skipped_sources": []}
    # Поля файла вне формата не переносятся и перечисляются в заметках.
    report = _report()
    package, notes = validate_report(report)
    assert notes["ignored_fields"] == ["comparisons", "market_signals", "sections", "summary"]
    blob = str(package)
    assert "Оценки авторов" not in blob and "Gamma" not in package["deep"]["sources"][0]["quote"]
    # Неизвестный ключ карточки не передаётся дальше.
    report["deep"]["sources"][0]["model_conclusion"] = "Компания — лидер рынка с долей 40%"
    package, _notes = validate_report(report)
    assert "model_conclusion" not in package["deep"]["sources"][0]
    assert "лидер" not in str(package)


@pytest.mark.parametrize(
    ("mutate", "code"),
    [
        (lambda r: r.pop("id"), "id_invalid"),
        (lambda r: r.update(id="not-a-version"), "id_invalid"),
        (lambda r: r.update(id="AB0123456789ABCDEF0123456789ABCD"), "id_invalid"),
        (lambda r: r.update(created_at="2026-04-01T10:00:00"), "created_at_timezone_missing"),
        (lambda r: r.update(created_at="April 1, 2026"), "created_at_invalid"),
        (lambda r: r.update(cutoff="2026-04-02"), "cutoff_after_created"),
        (lambda r: r.update(cutoff="31.03.2026"), "cutoff_invalid"),
        (lambda r: r.update(ru=""), "product_invalid"),
        (lambda r: r.pop("en"), "product_invalid"),
        (lambda r: r.pop("deep"), "deep_missing"),
        (lambda r: r["deep"].update(version="deep-2"), "deep_version_unsupported"),
        (lambda r: r["deep"].update(company=" "), "company_invalid"),
        (lambda r: r["deep"].update(domain="пример.рф"), "domain_invalid"),
        (lambda r: r["deep"].update(sources={}), "sources_invalid"),
        (lambda r: r["deep"].update(gaps="none"), "gaps_invalid"),
        (lambda r: r["deep"]["sources"][1].update(ref="S1"), "source_ref_duplicate"),
        (lambda r: r["deep"]["sources"][1].update(kind="conclusion"), "source_invalid"),
        (lambda r: r["deep"]["sources"][1].update(status="verified"), "source_invalid"),
        (lambda r: r["deep"]["sources"][1].update(region="EU"), "source_invalid"),
        (lambda r: r["deep"]["sources"][1].pop("url"), "source_url_missing"),
        (lambda r: r["deep"]["sources"][1].update(quote=""), "source_quote_invalid"),
        (lambda r: r["deep"]["sources"][1].update(date="15.01.2026"), "source_date_invalid"),
    ],
)
def test_report_outside_format_is_rejected(mutate, code):
    report = _report()
    mutate(report)
    with pytest.raises(DeepFormatError) as denied:
        validate_report(report)
    assert denied.value.code == code


def test_source_after_cutoff_is_excluded_and_unverifiable_page_is_only_a_hint():
    report = _report()
    report["deep"]["sources"][1]["date"] = "2026-04-05"  # публикация после среза версии
    package, notes = validate_report(report)
    assert [s["ref"] for s in package["deep"]["sources"]] == ["S1", "S3", "S4", "S5"]
    assert notes["skipped_sources"] == [{"ref": "S2", "reason": "source_after_cutoff"}]
    # matched без действительного адреса страницы — не подтверждение из страницы.
    assert (
        evidence_level(_card("S1", "market", "matched", "https://market.example/x", "цитата"))
        == PAGE_CONFIRMATION
    )
    for status in ("lead", "unavailable"):
        assert (
            evidence_level(_card("S1", "market", status, "https://market.example/x", "цитата"))
            == SEARCH_HINT
        )
    for url in (
        "http://market.example/x",
        "https://localhost/x",
        "https://10.0.0.5/x",
        "https://market.example/<script>",
    ):
        assert evidence_level(_card("S1", "market", "matched", url, "цитата")) == SEARCH_HINT


# --- права, повтор, конфликт ------------------------------------------------------------


def _counts(backend) -> dict[str, int]:
    conn = backend._conn
    return {
        "versions": conn.execute("SELECT COUNT(*) FROM analysis_versions_k").fetchone()[0],
        "outbox": conn.execute("SELECT COUNT(*) FROM outbox").fetchone()[0],
    }


def test_import_requires_server_side_rights():
    backend = SqliteHistoryBackend(":memory:")
    report = _report()
    report["workspace_id"] = FUND_B  # поле файла основанием доступа не служит
    without_rights = [
        Principal(name="none", allowed_workspaces=None),
        Principal(name="empty", allowed_workspaces=frozenset()),
        Principal(name="other-fund", allowed_workspaces=frozenset({FUND_B})),
        Principal(name="public", allowed_workspaces=frozenset({"public"})),
        Principal(name="fake-service", allowed_workspaces=None, is_service="yes"),
        Principal(name="quarantine", allowed_workspaces=frozenset({FUND_A})),
        SimpleNamespace(name="not-a-principal", allowed_workspaces=frozenset({FUND_A})),
    ]
    for actor in without_rights:
        target = "import-quarantine" if actor.name == "quarantine" else FUND_A
        with pytest.raises(PermissionError):
            import_deep_report(report, workspace_id=target, actor=actor, backend=backend)
    for workspace in (None, "", "import-quarantine"):
        with pytest.raises(PermissionError):
            import_deep_report(
                report, workspace_id=workspace, actor=_member(FUND_A), backend=backend
            )
    assert _counts(backend) == {"versions": 0, "outbox": 0}
    # Участник фонда и явная служебная роль принимают версию в свой фонд.
    mine = import_deep_report(report, workspace_id=FUND_A, actor=_member(FUND_A), backend=backend)
    assert mine["outcome"] == OUTCOME_ADDED and mine["workspace_id"] == FUND_A
    assert mine["sources"] == {
        "total": 5,
        PAGE_CONFIRMATION: 3,
        SEARCH_HINT: 2,
        CONTEXT: 0,
        DUPLICATE: 0,
    }
    # Фонд из файла перечислен среди игнорированных полей: запись ушла в фонд актёра.
    assert mine["ignored_fields"] == [
        "comparisons",
        "market_signals",
        "sections",
        "summary",
        "workspace_id",
    ]
    other = import_deep_report(
        _report(RID_FUND_B),
        workspace_id=FUND_B,
        actor=Principal(name="s", is_service=True),
        backend=backend,
    )
    assert other["outcome"] == OUTCOME_ADDED
    # Сделка требует прав на неё и на этап; служебной роли хватает явной роли.
    dealless = _member(FUND_A)
    with pytest.raises(PermissionError):
        import_deep_report(
            _report(RID_V2), workspace_id=FUND_A, actor=dealless, backend=backend, deal_id="deal-1"
        )
    granted = Principal(
        name="d",
        allowed_workspaces=frozenset({FUND_A}),
        allowed_deals=frozenset({"deal-1"}),
        allowed_stages=None,
    )
    with pytest.raises(PermissionError):
        import_deep_report(
            _report(RID_V2), workspace_id=FUND_A, actor=granted, backend=backend, deal_id="deal-1"
        )
    granted_stage = Principal(
        name="d",
        allowed_workspaces=frozenset({FUND_A}),
        allowed_deals=frozenset({"deal-1"}),
        allowed_stages=frozenset({"review"}),
    )
    assert (
        import_deep_report(
            _report(RID_V2),
            workspace_id=FUND_A,
            actor=granted_stage,
            backend=backend,
            deal_id="deal-1",
        )["outcome"]
        == OUTCOME_ADDED
    )


def test_reimport_changes_nothing_and_substituted_content_is_blocked():
    backend = SqliteHistoryBackend(":memory:")
    actor, report = _member(FUND_A), _report()
    first = import_deep_report(report, workspace_id=FUND_A, actor=actor, backend=backend)
    after_first = _counts(backend)
    stored = backend._conn.execute(
        "SELECT payload FROM analysis_versions_k WHERE source_id=?", (RID_V1,)
    ).fetchone()[0]

    again = import_deep_report(report, workspace_id=FUND_A, actor=actor, backend=backend)
    assert again["outcome"] == OUTCOME_EXISTED and again["version_id"] == first["version_id"]
    assert _counts(backend) == after_first
    # Повтор после «перезапуска»: новый сервис и то же хранилище.
    restarted = import_deep_report(_report(), workspace_id=FUND_A, actor=actor, backend=backend)
    assert restarted["outcome"] == OUTCOME_EXISTED and _counts(backend) == after_first

    # Подмена: тот же идентификатор, иное содержимое — конфликт, запись не меняется.
    substituted = _report()
    substituted["deep"]["sources"][1]["quote"] = (
        "The global training sensors market was valued at USD 9,900 million in 2025."
    )
    conflict = import_deep_report(substituted, workspace_id=FUND_A, actor=actor, backend=backend)
    assert (
        conflict["outcome"] == OUTCOME_CONFLICT
        and conflict["reason"] == "hash_conflict_same_source_id"
    )
    assert (
        backend._conn.execute(
            "SELECT payload FROM analysis_versions_k WHERE source_id=?", (RID_V1,)
        ).fetchone()[0]
        == stored
    )
    assert _counts(backend)["versions"] == after_first["versions"]
    # Другой фонд — другая запись: идентификатор общий, область изолирована.
    in_b = import_deep_report(
        substituted, workspace_id=FUND_B, actor=_member(FUND_B), backend=backend
    )
    assert in_b["outcome"] == OUTCOME_ADDED and in_b["version_id"] != first["version_id"]
    found_a = HistoryService(backend)._backend.find_version(FUND_A, "deep-1", RID_V1, 1)
    found_b = HistoryService(backend)._backend.find_version(FUND_B, "deep-1", RID_V1, 1)
    assert found_a["id"] == first["version_id"] and found_b["id"] == in_b["version_id"]


def test_stored_package_keeps_company_product_region_and_cutoff():
    import json

    backend = SqliteHistoryBackend(":memory:")
    import_deep_report(_report(), workspace_id=FUND_A, actor=_member(FUND_A), backend=backend)
    payload = json.loads(
        backend._conn.execute("SELECT payload FROM analysis_versions_k").fetchone()[0]
    )
    assert (
        payload["deep"]["company"] == "Учебная компания"
        and payload["deep"]["domain"] == "sample.example"
    )
    assert (payload["ru"], payload["en"]) == ("учебные датчики", "training sensors")
    assert (payload["cutoff"], payload["created_at"]) == ("2026-03-31", "2026-04-01T10:00:00+03:00")
    regions = {s["ref"]: s["region"] for s in payload["deep"]["sources"]}
    assert regions == {"S1": "RU", "S2": "global", "S3": "global", "S4": "global", "S5": "RU"}
    row = backend._conn.execute("SELECT status, as_of FROM analysis_versions_k").fetchone()
    assert tuple(row) == ("partial", "2026-03-31")  # есть пробелы — версия неполная
    assert date.fromisoformat(payload["cutoff"]) == date(2026, 3, 31)


# --- ответы по карточкам: без базы ------------------------------------------------------


def _market_package(report_id, cutoff, created, quotes, scope="training sensors"):
    sources = [
        _card(
            f"S{i + 1}",
            "market",
            "matched",
            f"https://market.example/{report_id}-{i}",
            quote,
            date="2026-01-10",
            estimate=True,
            scope=scope,
        )
        for i, quote in enumerate(quotes)
    ]
    return validate_report(
        _report(report_id, created=created, cutoff=cutoff, sources=sources, gaps=[])
    )[0]


def _version_of(document_id, package):
    return {
        "document_id": document_id,
        "report_id": package["id"],
        "cutoff": package["cutoff"],
        "created_at": package["created_at"],
        "ru": package["ru"],
        "en": package["en"],
        "company": package["deep"]["company"],
        "domain": package["deep"]["domain"],
        "package": package,
        "deep": package["deep"],
    }


def _two_versions(
    new_quote, old_quote, *, scope_new="training sensors", scope_old="training sensors"
):
    newer = _market_package(
        RID_V2, "2026-09-30", "2026-10-01T10:00:00+03:00", [new_quote], scope=scope_new
    )
    older = _market_package(
        RID_V1, "2026-03-31", "2026-04-01T10:00:00+03:00", [old_quote], scope=scope_old
    )
    return [_version_of("doc-new", newer), _version_of("doc-old", older)]


SAME_PERIOD = "The global training sensors market was valued at USD 1,500 million in 2025."
OTHER_PERIOD = "The global training sensors market was valued at USD 1,500 million in 2026."
RUBLES = "Объём мирового рынка учебных датчиков в 2025 году составил 120 000 млн руб."


def test_extract_estimate_keeps_currency_unit_period_and_segment_apart():
    usd = extract_estimate(
        "The global training sensors market was valued at USD 1,200 million in 2025."
    )
    assert (usd.millions, usd.currency, usd.year, usd.scope) == (
        Decimal("1200"),
        "USD",
        2025,
        "training sensors",
    )
    billion = extract_estimate(
        "The global training sensors market was valued at USD 1.5 billion in 2025."
    )
    assert billion.millions == Decimal("1500") and billion.unit == "млн USD"
    rub = extract_estimate(
        "Объём рынка учебных датчиков в России в 2025 году составил 900 млн руб."
    )
    assert (rub.millions, rub.currency, rub.year) == (Decimal("900"), "RUB", 2025)
    big = extract_estimate("Объём рынка в 2025 году составил 1,2 млрд руб.")
    assert big.millions == Decimal("1200")
    # Без года или суммы оценки нет; доли и проценты оценкой не считаются.
    assert extract_estimate("The market was valued at USD 1,200 million.") is None
    assert extract_estimate("The company held a 40% share in 2025.") is None
    assert extract_estimate("Продано 12 тыс. штук в 2025 году.") is None


def test_estimates_change_only_when_comparable_and_both_links_are_shown():
    draft = answer_estimates(_two_versions(SAME_PERIOD, _sources()[1]["quote"]))
    assert "1 200 млн USD за 2025 год" in draft.text and "1 500 млн USD за 2025 год" in draft.text
    assert "выросла на 300 млн USD" in draft.text and "срез 2026-03-31 → 2026-09-30" in draft.text
    assert (
        "Гипотеза (требует проверки)" in draft.text
        and "Совпадение методов авторов не установлено" in draft.text
    )
    assert draft.support == PAGE_CONFIRMATION and "estimate_change:300" in draft.limitations
    # Обе ссылки: по одной на каждую версию.
    linked = {(s.report_id, s.ref) for s in draft.sources}
    assert linked == {(RID_V2, "S1"), (RID_V1, "S1")}
    # Ссылки — только подтверждения из страницы; гипотеза названа в тексте.
    assert all(s.level == PAGE_CONFIRMATION for s in draft.sources)

    # Другой период, другая валюта или другой сегмент — оценки не объединяются.
    cases = {
        "period": _two_versions(OTHER_PERIOD, _sources()[1]["quote"]),
        "currency": _two_versions(RUBLES, _sources()[1]["quote"]),
        "segment": _two_versions(
            SAME_PERIOD,
            "The global laboratory sensors market was valued at USD 1,200 million in 2025.",
            scope_old="laboratory sensors",
        ),
    }
    for name, versions in cases.items():
        draft = answer_estimates(versions)
        assert "объединять их нельзя" in draft.text.lower(), name
        assert "выросла" not in draft.text and "снизилась" not in draft.text, name
        assert "estimates_not_comparable" in draft.limitations and name not in draft.text
        assert (
            "120 000 млн RUB" in draft.text if name == "currency" else "1 500 млн USD" in draft.text
        )
        # Обе оценки показаны раздельно, каждая со своей ссылкой.
        assert {s.report_id for s in draft.sources} == {RID_V1, RID_V2}, name
    # Одна версия — сравнения нет.
    single = answer_estimates(_two_versions(SAME_PERIOD, _sources()[1]["quote"])[:1])
    assert (
        single.support == "insufficient_confirmations"
        and "second_version_required" in single.limitations
    )


def test_comparison_separates_page_confirmation_hint_and_hypothesis():
    version = _version_of("doc-a", validate_report(_report())[0])
    draft = answer_comparison([version])
    assert draft.support == PAGE_CONFIRMATION and draft.sufficiency == "partially_supported"
    assert "Подтверждение из страницы: alpha.example — издатель указывает продукт" in draft.text
    assert "на втором сайте beta.example есть упоминание" in draft.text
    assert "Гипотеза (требует проверки): кандидаты для сравнения — alpha.example" in draft.text
    assert "Прямая конкуренция и независимость авторов не проверены" in draft.text
    assert "candidate_is_not_confirmed_competitor" in draft.limitations
    # Непроверенный кандидат — только подсказка; она ничего не подтверждает.
    assert all(s.level == PAGE_CONFIRMATION for s in draft.sources)
    assert {s.ref for s in draft.sources} == {"S3", "S3+"} and "gamma.example — " in draft.text
    assert "search_hints:1" in draft.limitations
    assert (
        "Поисковая подсказка не подтверждает долю, лидерство, продажи, заменяемость или заказ"
        in draft.text
    )
    assert ".." not in draft.text
    assert "кандидаты для сравнения — alpha.example, gamma.example" not in draft.text
    gaps = answer_gaps([version])
    assert (
        "Для вывода не хватает: трёх подтверждённых производителей аналогов в России" in gaps.text
    )
    assert "подтверждённого страницей упоминания закупки" in gaps.text
    assert gaps.limitations[:2] == ["gap:competitors_ru", "gap:demand"]


def test_rejected_corroboration_and_model_conclusions_never_reach_answers():
    # Упоминание на втором сайте не называет бренд: актуальная проверка его отклоняет.
    report = _report()
    report["deep"]["sources"][2]["corroboration"]["quote"] = (
        "Some sensors are installed at a stand."
    )
    version = _version_of("doc-a", validate_report(report)[0])
    draft = answer_comparison([version])
    assert "на втором сайте" not in draft.text
    assert not [s for s in draft.sources if s.ref == "S3+"]
    # Актуальная проверка добавляет пробел сравнения, хотя в файле его не было.
    from osint_agent.knowledge.deep_research import presented

    assert "comparison" not in version["package"]["deep"]["gaps"]
    assert "comparison" in presented(version["package"])["deep"]["gaps"]
    # Вывод модели в файле — не факт: в заметки приёма он не попадает.
    report = _report()
    report["deep"]["conclusions"] = [{"text": "Компания — лидер рынка", "verified": False}]
    report["memo"] = {"rows": {"market": {"fact": "Компания занимает 40% рынка"}}}
    package, notes = validate_report(report)
    assert notes["ignored_fields"] == [
        "comparisons",
        "deep.conclusions",
        "market_signals",
        "memo",
        "sections",
        "summary",
    ]
    assert "лидер" not in str(package) and "40%" not in str(package)
    # Версия только с непроверенными страницами — не подтверждение.
    sources = [
        _card("S1", "competitor", "lead", "https://alpha.example/x", "Alpha makes sensors."),
        _card("S2", "demand", "unavailable", "https://tender.example/x", "Поставка датчиков."),
    ]
    hints_only = _version_of("doc-b", validate_report(_report(sources=sources))[0])
    draft = answer_comparison([hints_only])
    assert draft.support == "search_hint_only" and draft.sufficiency == "insufficient_confirmations"
    assert draft.sources == [] and "no_confirmed_candidate" in draft.limitations
    # Подсказка по аналогу учитывается; «demand» — другая категория сравнения.
    assert "search_hints:1" in draft.limitations


# --- индексация, изоляция и чат: одноразовая PostgreSQL --------------------------------


def _repo():
    if not DSN:
        pytest.skip("KNOWLEDGE_DATABASE_URL is not set")
    repo = KnowledgePgRepository(DSN, application_name="b7-deep-test")
    try:
        repo.connect()
        repo._conn.execute("SELECT 1 FROM analysis_versions_k LIMIT 1")
    except Exception as exc:  # noqa: BLE001
        pytest.skip(f"knowledge PG unavailable or migrations missing: {exc}")
    return repo


def _cleanup(repo):
    with repo._conn.cursor() as cur:
        for table in ("chunks", "evidence", "source_snapshots"):
            cur.execute(
                f"DELETE FROM {table} WHERE document_id IN"
                " (SELECT id FROM documents WHERE workspace_id IN (%s,%s))",
                (FUND_A, FUND_B),
            )
        cur.execute("DELETE FROM documents WHERE workspace_id IN (%s,%s)", (FUND_A, FUND_B))
        cur.execute("DELETE FROM outbox WHERE workspace_id IN (%s,%s)", (FUND_A, FUND_B))
        cur.execute(
            "DELETE FROM analysis_versions_k WHERE workspace_id IN (%s,%s)", (FUND_A, FUND_B)
        )
        cur.execute("DELETE FROM retrieval_runs WHERE workspace_id IN (%s,%s)", (FUND_A, FUND_B))
        cur.execute(
            "DELETE FROM deal_stages WHERE deal_id IN (SELECT id FROM deals WHERE workspace_id=%s)",
            (FUND_A,),
        )
        cur.execute(
            "DELETE FROM deal_entities WHERE deal_id IN"
            " (SELECT id FROM deals WHERE workspace_id=%s)",
            (FUND_A,),
        )
        cur.execute("DELETE FROM deals WHERE workspace_id=%s", (FUND_A,))
    repo._conn.commit()


def _accept(repo, report, fund, actor, *, deal_id=None):
    """Приём и индексация одной версии; возвращает результат с документом."""
    result = import_deep_report(
        report, workspace_id=fund, actor=actor, backend=PgHistoryBackend(DSN), deal_id=deal_id
    )
    assert result["outcome"] == OUTCOME_ADDED, result
    indexed = process_deep_version(repo, result["version_id"])
    assert indexed["skipped"] is False
    return {**result, "document_id": indexed["document_id"], "indexed": indexed}


def _fund_b_report():
    report = _report(
        RID_FUND_B,
        created="2026-05-01T10:00:00+03:00",
        cutoff="2026-04-30",
        sources=_sources(
            "The global training sensors market was valued at USD 2,000 million in 2025."
        ),
        gaps=["comparison"],
    )
    for card in report["deep"]["sources"]:
        # У второго фонда собственный аналог. Иначе тест запрещает его же материалы.
        if card["ref"] == "S3":
            card.update(
                host="delta.example",
                url="https://delta.example/products",
                quote="Delta supplies training sensors for university laboratories.",
                corroboration={
                    "url": "https://epsilon.example/case",
                    "quote": "Training sensors by Delta are installed in the laboratory.",
                    "host": "epsilon.example",
                    "status": "matched",
                },
            )
        card["quote"] = card["quote"] + " FUND-B-ONLY-MARKER"
    return report


def _second_product_report():
    sources = [
        _card(
            "S1",
            "profile",
            "matched",
            "https://sample.example/manipulators",
            "Учебная компания выпускает учебные манипуляторы для стендов.",
            region="RU",
        ),
        _card(
            "S2",
            "competitor",
            "lead",
            "https://delta.example/catalog",
            "Delta: учебные манипуляторы для лабораторий.",
            role="context",
        ),
    ]
    return _report(
        RID_SENSOR_B,
        created="2026-08-01T10:00:00+03:00",
        cutoff="2026-07-31",
        ru="учебные манипуляторы",
        en="training manipulators",
        sources=sources,
        gaps=["market_global", "comparison", "demand"],
        extra_deep=IDENTITY,
    )


@pytest.fixture(scope="module")
def deep_corpus():
    repo = _repo()
    _cleanup(repo)
    service = Principal(name="import-service", is_service=True)
    data = {
        "repo": repo,
        "v1": _accept(repo, _report(extra_deep=IDENTITY), FUND_A, service),
        "v2": _accept(
            repo,
            _report(
                RID_V2,
                created="2026-10-01T10:00:00+03:00",
                cutoff="2026-09-30",
                sources=_sources(SAME_PERIOD),
                gaps=["competitors_ru"],
                extra_deep=IDENTITY,
            ),
            FUND_A,
            service,
        ),
        "product_b": _accept(repo, _second_product_report(), FUND_A, service),
        "fund_b": _accept(repo, _fund_b_report(), FUND_B, service),
    }
    deal = repo.create_deal(workspace_id=FUND_A, code="DEEP-1", title="Сделка с учебными датчиками")
    repo.set_deal_stage(deal, "review")
    deal_other = repo.create_deal(workspace_id=FUND_A, code="DEEP-2", title="Другая сделка")
    repo.set_deal_stage(deal_other, "review")
    data["deal"], data["deal_other"] = deal, deal_other
    yield data
    _cleanup(repo)
    repo.close()


def _ask(chat, question, fund, actor, **extra):
    rights = actor.rights()
    return chat.ask(
        extra.pop("conversation_id", "conv"),
        question,
        workspace_id=fund,
        allowed_workspaces=rights[0],
        allowed_deals=rights[1],
        allowed_stages=rights[2],
        actor=actor.name,
        **extra,
    )


SENSOR = {"product": "учебные датчики"}


def test_indexing_keeps_levels_and_repeat_is_safe(deep_corpus):
    from osint_agent.knowledge.deep_research import process_deep_version

    repo, version = deep_corpus["repo"], deep_corpus["v1"]
    with repo._conn.cursor() as cur:
        cur.execute(
            "SELECT source_type, metadata, version_id, withdrawn_at FROM documents WHERE id=%s",
            (version["document_id"],),
        )
        document = cur.fetchone()
        cur.execute(
            "SELECT claim_type, verification_status, locator, geography, period FROM evidence"
            " WHERE document_id=%s ORDER BY locator",
            (version["document_id"],),
        )
        evidence = cur.fetchall()
        cur.execute(
            "SELECT count(*) AS n FROM chunks WHERE document_id=%s", (version["document_id"],)
        )
        chunks = cur.fetchone()["n"]
    assert (
        document["source_type"] == "deep_research"
        and str(document["version_id"]) == version["version_id"]
    )
    meta = document["metadata"]
    assert (meta["report_id"], meta["company"], meta["product_ru"], meta["cutoff"]) == (
        RID_V1,
        "Учебная компания",
        "учебные датчики",
        "2026-03-31",
    )
    assert meta["created_at"] == "2026-04-01T10:00:00+03:00"  # время получения
    levels = {}
    for row in evidence:
        levels[row["claim_type"]] = levels.get(row["claim_type"], 0) + 1
    assert levels == {PAGE_CONFIRMATION: 4, SEARCH_HINT: 2}
    by_ref = {json.loads(row["locator"])["ref"]: row for row in evidence}
    assert json.loads(by_ref["S3+"]["locator"])["url"] == "https://beta.example/case"
    assert json.loads(by_ref["S1"]["locator"])["kind"] == "profile"
    assert by_ref["S2"]["period"] == "2026" and by_ref["S2"]["geography"] == "global"
    assert by_ref["S5"]["verification_status"] == "unavailable"
    assert chunks == len(evidence)
    # Повторная индексация и повторный импорт ничего не добавляют.
    again = process_deep_version(repo, version["version_id"])
    assert again["skipped"] is True and again["document_id"] == version["document_id"]
    with repo._conn.cursor() as cur:
        cur.execute(
            "SELECT count(*) AS n FROM evidence WHERE document_id=%s", (version["document_id"],)
        )
        assert cur.fetchone()["n"] == len(evidence)
        cur.execute("SELECT count(*) AS n FROM documents WHERE workspace_id=%s", (FUND_A,))
        assert cur.fetchone()["n"] == 3


def test_two_funds_with_same_company_name_do_not_mix(deep_corpus):
    repo = deep_corpus["repo"]
    chat = HistoryChatService(repo)
    member_a, member_b = _member(FUND_A), _member(FUND_B)
    mine = _ask(chat, "Кого сравнивали?", FUND_A, member_a, conversation_id="funds-a", **SENSOR)
    assert mine.support == PAGE_CONFIRMATION and "alpha.example" in mine.text
    theirs = _ask(chat, "Кого сравнивали?", FUND_B, member_b, conversation_id="funds-b", **SENSOR)
    assert theirs.support == PAGE_CONFIRMATION and "FUND-B-ONLY-MARKER" in theirs.text
    assert mine.text != theirs.text  # названия компаний совпадают, материалы разные
    assert "delta.example" in theirs.text
    for forbidden in ("FUND-B-ONLY-MARKER", "delta.example", "Delta supplies", "2 000", "2,000"):
        assert forbidden not in mine.text and all(forbidden not in s.excerpt for s in mine.sources)
    for forbidden in ("1 200", "1 500", "Alpha offers training sensors"):
        assert forbidden not in theirs.text and all(
            forbidden not in s.excerpt for s in theirs.sources
        )
    assert deep_corpus["fund_b"]["document_id"] not in {s.document_id for s in mine.sources}
    assert deep_corpus["v1"]["document_id"] not in {s.document_id for s in theirs.sources}
    # Смена фонда: вопрос в чужой фонд — отказ без данных; тот же диалог
    # в своём фонде — свои данные.
    foreign = _ask(chat, "Кого сравнивали?", FUND_B, member_a, conversation_id="funds-a", **SENSOR)
    assert foreign.limitations == ["workspace_access_revoked"] and foreign.sources == []
    assert "FUND-B-ONLY-MARKER" not in foreign.text


def test_two_products_of_one_brand_are_not_mixed(deep_corpus):
    repo = deep_corpus["repo"]
    chat = HistoryChatService(repo)
    member = _member(FUND_A)
    # Продукт не указан — уточнение вместо смешения карточек.
    both = _ask(chat, "Кого сравнивали?", FUND_A, member, conversation_id="brand")
    assert both.support == "needs_clarification" and both.clarification == "which_product"
    assert "«учебные датчики»" in both.text and "«учебные манипуляторы»" in both.text
    assert both.sources == []
    manipulators = _ask(
        chat,
        "Кого сравнивали?",
        FUND_A,
        member,
        conversation_id="brand",
        product="training manipulators",
    )
    assert manipulators.support == "search_hint_only"
    assert "delta.example" in manipulators.text and "alpha.example" not in manipulators.text
    assert "манипуляторы" in manipulators.text
    # Непроверенный кандидат — подсказка в тексте, но не ссылка-источник.
    assert manipulators.sources == [] and "search_hints:1" in manipulators.limitations
    # Смена продукта при выборе документа другого продукта — отказ.
    assert chat.select_documents(
        "brand",
        [deep_corpus["v1"]["document_id"]],
        workspace_id=FUND_A,
        actor=member.name,
        is_service=True,
    )["selected"] == [deep_corpus["v1"]["document_id"]]
    switched = _ask(
        chat,
        "Кого сравнивали?",
        FUND_A,
        member,
        conversation_id="brand",
        product="учебные манипуляторы",
    )
    assert switched.support == "insufficient_confirmations" and switched.sources == []
    assert (
        "product_mismatch" in switched.limitations
        and "Карточки разных продуктов не смешиваются" in switched.text
    )
    assert "delta.example" not in switched.text and "alpha.example" not in switched.text
    unknown = _ask(
        chat, "Кого сравнивали?", FUND_A, member, conversation_id="brand2", product="рабочие роботы"
    )
    assert "product_not_found" in unknown.limitations and unknown.sources == []
    # Тот же продукт в ответе на вопрос — выбор действует.
    kept = _ask(chat, "Кого сравнивали?", FUND_A, member, conversation_id="brand", **SENSOR)
    assert kept.support == PAGE_CONFIRMATION and "alpha.example" in kept.text
    assert "document_selection:1" in kept.limitations


def test_estimates_over_two_periods_and_version_switch(deep_corpus):
    repo = deep_corpus["repo"]
    chat = HistoryChatService(repo)
    member = _member(FUND_A)
    both = _ask(
        chat, "Как изменились оценки рынка?", FUND_A, member, conversation_id="est", **SENSOR
    )
    assert both.support == PAGE_CONFIRMATION and "выросла на 300 млн USD" in both.text
    documents = {s.document_id for s in both.sources}
    assert {deep_corpus["v1"]["document_id"], deep_corpus["v2"]["document_id"]} <= documents
    assert {s.locator for s in both.sources if s.verification_status == PAGE_CONFIRMATION} >= {
        f"version:{RID_V1};ref:S2",
        f"version:{RID_V2};ref:S2",
    }
    assert all(s.origin == "deep_research" for s in both.sources)
    # Смена версии датой среза: на середину года есть только ранняя версия.
    early = _ask(
        chat,
        "Как изменились оценки рынка?",
        FUND_A,
        member,
        conversation_id="est",
        as_of="2026-06-30",
        **SENSOR,
    )
    assert (
        early.support == "insufficient_confirmations"
        and "second_version_required" in early.limitations
    )
    assert deep_corpus["v2"]["document_id"] not in {s.document_id for s in early.sources}
    assert "выросла" not in early.text
    # Даты среза раньше первой версии — отказа без данных.
    before = _ask(
        chat,
        "Как изменились оценки рынка?",
        FUND_A,
        member,
        conversation_id="est",
        as_of="2026-01-31",
        **SENSOR,
    )
    assert "no_version_at_cutoff" in before.limitations and before.sources == []
    assert "1 200" not in before.text
    # Выбрана поздняя версия, а вопрос — о ранней дате: версия ещё не существовала.
    assert chat.select_documents(
        "est",
        [deep_corpus["v2"]["document_id"]],
        workspace_id=FUND_A,
        actor=member.name,
        is_service=True,
    )["selected"] == [deep_corpus["v2"]["document_id"]]
    not_yet = _ask(
        chat,
        "Как изменились оценки рынка?",
        FUND_A,
        member,
        conversation_id="est",
        as_of="2026-06-30",
        **SENSOR,
    )
    assert "version_after_cutoff" in not_yet.limitations and not_yet.sources == []
    chat.select_documents("est", [], workspace_id=FUND_A, actor=member.name, is_service=True)


def test_withdrawal_revokes_version_and_dialogue_is_rebuilt(deep_corpus):
    repo = deep_corpus["repo"]
    chat = HistoryChatService(repo)
    member = _member(FUND_A)
    v1, v2 = deep_corpus["v1"]["document_id"], deep_corpus["v2"]["document_id"]
    assert chat.select_documents(
        "wd", [v1, v2], workspace_id=FUND_A, actor=member.name, is_service=True
    )["selected"] == [v1, v2]
    before = _ask(
        chat, "Как изменились оценки рынка?", FUND_A, member, conversation_id="wd", **SENSOR
    )
    assert before.support == PAGE_CONFIRMATION and {v1, v2} <= {
        s.document_id for s in before.sources
    }
    dialogue = chat.load_conversation(
        "wd",
        workspace_id=FUND_A,
        actor=member.name,
        allowed_workspaces=[FUND_A],
        allowed_deals=[],
        allowed_stages=[],
    )
    assert dialogue["turns"][-1]["sources_available"] == 2 and dialogue["selection_revoked"] == 0
    try:
        assert repo.withdraw_document(v2, workspace_id=FUND_A)
        # Отзыв доступа: выбор очищается от недоступного документа, ответ пересобирается без него.
        after = _ask(
            chat, "Как изменились оценки рынка?", FUND_A, member, conversation_id="wd", **SENSOR
        )
        assert (
            after.support == "insufficient_confirmations"
            and "second_version_required" in after.limitations
        )
        assert {"selection_access_changed", "document_selection:1"} <= set(after.limitations)
        assert all(s.document_id != v2 for s in after.sources) and "1 500" not in after.text
        # Загрузка диалога: отозванный источник не выдаётся, число отозванных видно.
        dialogue = chat.load_conversation(
            "wd",
            workspace_id=FUND_A,
            actor=member.name,
            allowed_workspaces=[FUND_A],
            allowed_deals=[],
            allowed_stages=[],
        )
        assert dialogue["turns"][0]["sources_revoked"] == 1 and dialogue["selection_revoked"] == 1
        assert dialogue["selected_document_ids"] == [v1]
        assert chat.selected_documents("wd", workspace_id=FUND_A, actor=member.name) == [v1, v2]
        assert chat.selected_documents(
            "wd", workspace_id=FUND_A, actor=member.name, deal_id=None
        ) == [v1, v2]
    finally:
        assert repo.restore_document(v2, workspace_id=FUND_A)
    restored = _ask(
        chat, "Как изменились оценки рынка?", FUND_A, member, conversation_id="wd", **SENSOR
    )
    assert restored.support == PAGE_CONFIRMATION and "document_selection:2" in restored.limitations
    # Права на фонд сняты: диалог не загружается, в ответе нет материалов.
    revoked = Principal(name=member.name, allowed_workspaces=frozenset({FUND_B}))
    assert (
        chat.load_conversation(
            "wd",
            workspace_id=FUND_A,
            actor=member.name,
            allowed_workspaces=[FUND_B],
            allowed_deals=[],
            allowed_stages=[],
        )
        is None
    )
    lost = _ask(chat, "Кого сравнивали?", FUND_A, revoked, conversation_id="wd", **SENSOR)
    assert lost.limitations == ["workspace_access_revoked"] and lost.sources == []


def test_deal_rights_and_deal_switch_in_research_questions(deep_corpus):
    from osint_agent.knowledge.deep_research import bind_version_to_deal

    repo, deal, deal_other = deep_corpus["repo"], deep_corpus["deal"], deep_corpus["deal_other"]
    bind_version_to_deal(repo, RID_V2, workspace_id=FUND_A, deal_id=deal)
    with pytest.raises(ValueError, match="document_bound_to_other_deal"):
        bind_version_to_deal(repo, RID_V2, workspace_id=FUND_A, deal_id=deal_other)
    chat = HistoryChatService(repo)
    fund_only = _member(FUND_A)
    granted = Principal(
        name="analyst-deal",
        allowed_workspaces=frozenset({FUND_A}),
        allowed_deals=frozenset({deal}),
        allowed_stages=frozenset({"review"}),
    )
    denied_stage = Principal(
        name="analyst-stage",
        allowed_workspaces=frozenset({FUND_A}),
        allowed_deals=frozenset({deal}),
        allowed_stages=frozenset({"closed"}),
    )
    # Без прав на сделку закрытая версия не видна: остаётся ранняя.
    for actor in (fund_only, denied_stage):
        answer = _ask(
            chat,
            "Как изменились оценки рынка?",
            FUND_A,
            actor,
            conversation_id="deal-rights",
            **SENSOR,
        )
        assert (
            answer.support == "insufficient_confirmations"
            and "second_version_required" in answer.limitations
        )
        assert deep_corpus["v2"]["document_id"] not in {s.document_id for s in answer.sources}
        assert "1 500" not in answer.text
    allowed = _ask(
        chat,
        "Как изменились оценки рынка?",
        FUND_A,
        granted,
        conversation_id="deal-rights",
        **SENSOR,
    )
    assert allowed.support == PAGE_CONFIRMATION and "выросла на 300 млн USD" in allowed.text
    # Смена сделки: вопрос по другой сделке не берёт материалы первой.
    other = _ask(
        chat,
        "Кого сравнивали?",
        FUND_A,
        granted,
        conversation_id="deal-rights",
        deal_id=deal_other,
        **SENSOR,
    )
    assert "no_deep_versions" in other.limitations and other.sources == []
    assert "alpha.example" not in other.text
    scoped = _ask(
        chat,
        "Кого сравнивали?",
        FUND_A,
        granted,
        conversation_id="deal-rights",
        deal_id=deal,
        **SENSOR,
    )
    assert scoped.support == PAGE_CONFIRMATION and "alpha.example" in scoped.text
    assert "deal_switch_context_cleared" in scoped.limitations
    assert {s.document_id for s in scoped.sources} == {deep_corpus["v2"]["document_id"]}
    chat.select_documents(
        "deal-rights", [], workspace_id=FUND_A, actor=granted.name, deal_id=deal, is_service=True
    )
    # Состояние общей фикстуры возвращаем: поздняя версия снова без сделки.
    with repo._conn.cursor() as cur:
        cur.execute(
            "UPDATE documents SET deal_id=NULL WHERE id=%s", (deep_corpus["v2"]["document_id"],)
        )
    repo._conn.commit()


def test_restart_reads_versions_from_store(deep_corpus):
    repo = deep_corpus["repo"]
    member = _member(FUND_A)
    first = HistoryChatService(repo)
    _ask(first, "Кого сравнивали?", FUND_A, member, conversation_id="restart", **SENSOR)
    # Новый процесс: состояние диалога в памяти потеряно, версии — в хранилище.
    restarted = HistoryChatService(repo)
    answer = _ask(
        restarted, "Кого сравнивали?", FUND_A, member, conversation_id="restart", **SENSOR
    )
    assert answer.support == PAGE_CONFIRMATION and "alpha.example" in answer.text
    assert {s.document_id for s in answer.sources} == {deep_corpus["v2"]["document_id"]}
    gaps = _ask(
        restarted,
        "Чего не хватает для вывода?",
        FUND_A,
        member,
        conversation_id="restart",
        **SENSOR,
    )
    assert "трёх подтверждённых производителей аналогов в России" in gaps.text
    assert (
        "comparison" not in gaps.limitations
    )  # актуальная проверка оставила упоминание на втором сайте


def test_route_passes_product_and_keeps_fund_isolation(deep_corpus):
    repo = deep_corpus["repo"]
    app = FastAPI()
    holder = {"actor": _member(FUND_A)}
    mount({"app": app}, _Ctx(holder), repo=lambda: repo)
    client = TestClient(app)
    turn = {"conversation_id": "api-deep", "workspace_id": FUND_A, "question": "Кого сравнивали?"}
    both = client.post("/api/v2/chat/turns", json=turn).json()
    assert both["support"] == "needs_clarification" and both["clarification"] == "which_product"
    answer = client.post("/api/v2/chat/turns", json={**turn, "product": "учебные датчики"}).json()
    assert answer["support"] == "page_confirmation"
    assert all(s["origin"] == "deep_research" for s in answer["sources"])
    assert {
        "version:ab0123456789abcdef0123456789abce;ref:S3",
        "version:ab0123456789abcdef0123456789abce;ref:S3+",
    } <= {s["locator"] for s in answer["sources"]}
    holder["actor"] = _member(FUND_B)
    foreign = client.post("/api/v2/chat/turns", json={**turn, "product": "учебные датчики"}).json()
    assert foreign["limitations"] == ["workspace_access_revoked"] and foreign["sources"] == []
    theirs = client.post(
        "/api/v2/chat/turns",
        json={**turn, "workspace_id": FUND_B, "product": "учебные датчики"},
    ).json()
    assert theirs["support"] == "page_confirmation" and "FUND-B-ONLY-MARKER" in theirs["text"]
    assert "alpha.example" not in theirs["text"]
    unmount({"app": app})


# --- дополненный формат: необязательные поля не считаются фактами --------------------

INN = "7707083893"  # вымышленный учебный номер; реестровые проверки нет
IDENTITY = {
    "identity": {
        "inn": INN,
        "legal_name": "ООО Учебная компания",
        "domain": "sample.example",
        "binding": "https://checko.example/company/7707083893",
    },
    "extraction": "qwen4",
    "contracts": {
        "checked": {"44": 50, "223": None},
        "recent": [
            {
                "customer_inn": "7707000001",
                "customer": "Учебный центр заказчика",
                "price": "125000.00",
                "subject": "Поставка учебных датчиков",
            }
        ],
        "repeat": ["Учебный центр заказчика"],
    },
}


def _extended_report():
    """Отчёт с необязательными полями, контекстом, повтором и показателем."""
    report = _report(
        RID_FUND_B,
        extra_deep={
            **IDENTITY,
            "products": [
                {
                    "ru": "учебные датчики",
                    "en": "training sensors",
                    "url": "https://sample.example/device",
                    "quote": "Учебная компания выпускает учебные датчики.",
                    "status": "snippet",
                }
            ],
            "named": [
                {
                    "ref": "S3",
                    "name": "Alpha",
                    "quote": "Alpha offers training sensors",
                    "second": {
                        "url": "https://beta.example/case",
                        "quote": "Training sensors by Alpha",
                    },
                },
                {"ref": "S4", "name": "Gamma", "quote": "Gamma: аналоги"},
            ],
        },
    )
    report["deep"]["sources"][1]["indicator"] = "производство"
    report["deep"]["sources"].append(
        _card(
            "S6",
            "context",
            "matched",
            "https://blog.example/review",
            "Обзор учебных датчиков: как выбрать.",
            role="context",
        )
    )
    report["deep"]["sources"].append(
        _card(
            "S7",
            "market",
            "duplicate",
            "https://mirror.example/report-2025",
            report["deep"]["sources"][1]["quote"],
            date="2026-01-15",
        )
    )
    return report


PRIVATE_MARKERS = (
    INN,
    "7707000001",
    "125000",
    "Учебный центр заказчика",
    "qwen4",
    "snippet",
    "checko.example",
    "ООО Учебная компания",
)


def test_optional_fields_context_and_duplicates_are_never_facts():
    report = _extended_report()
    package, notes = validate_report(report)
    assert {"deep.identity", "deep.products", "deep.extraction", "deep.contracts"} <= set(
        notes["ignored_fields"]
    )
    for marker in PRIVATE_MARKERS:
        assert marker not in str(package), marker
    # Кандидаты по названиям сохранены только для актуальной проверки.
    assert [n["name"] for n in package["deep"]["named"]] == ["Alpha", "Gamma"]
    assert package["deep"]["named"][0]["second"]["url"] == "https://beta.example/case"
    levels = {c["ref"]: evidence_level(c) for c in package["deep"]["sources"]}
    assert levels == {
        "S1": PAGE_CONFIRMATION,
        "S2": PAGE_CONFIRMATION,
        "S3": PAGE_CONFIRMATION,
        "S4": SEARCH_HINT,
        "S5": SEARCH_HINT,
        "S6": CONTEXT,
        "S7": DUPLICATE,
    }
    version = _version_of("doc-x", package)
    comparison = answer_comparison([version])
    assert "кандидаты по названиям — Alpha, Gamma" in comparison.text
    assert "Второе упоминание на другом сайте найдено для: Alpha" in comparison.text
    assert "Прямыми конкурентами они не считаются" in comparison.text
    assert "named_candidates:2" in comparison.limitations
    # Контекст и повтор в ответ не попадают; ссылки — только подтверждения.
    assert "blog.example" not in comparison.text and "mirror.example" not in comparison.text
    assert {s.ref for s in comparison.sources} == {"S3", "S3+"}
    for marker in PRIVATE_MARKERS:
        assert marker not in comparison.text and all(
            marker not in s.quote for s in comparison.sources
        ), marker

    # Показатель по России (число выпуска) оценкой рынка не считается.
    indicator_quote = (
        "Объём производства учебных датчиков в России в 2025 году составил 900 млн руб."
    )
    newer = _market_package(RID_V2, "2026-09-30", "2026-10-01T10:00:00+03:00", [indicator_quote])
    newer["deep"]["sources"][0]["indicator"] = "производство"
    older = _market_package(RID_V1, "2026-03-31", "2026-04-01T10:00:00+03:00", [indicator_quote])
    older["deep"]["sources"][0]["indicator"] = "производство"
    estimates = answer_estimates([_version_of("doc-new", newer), _version_of("doc-old", older)])
    assert "Это не оценка рынка" in estimates.text and "выросла" not in estimates.text
    assert "russian_indicators_not_estimates:2" in estimates.limitations
    assert estimates.support == "insufficient_confirmations"
    # Пометка показателя стоит только в новой версии: остаётся одна оценка,
    # вывода об изменении это не даёт.
    unmarked = _market_package(RID_V1, "2026-03-31", "2026-04-01T10:00:00+03:00", [indicator_quote])
    mixed = answer_estimates([_version_of("doc-new", newer), _version_of("doc-old", unmarked)])
    assert "russian_indicators_not_estimates:1" in mixed.limitations
    assert "900 млн RUB за 2025 год" in mixed.text and "выросла" not in mixed.text
    assert mixed.support == "insufficient_confirmations"
    # Тот же текст без пометки показателя — оценка в рублях, сопоставимая только с рублёвой.
    plain_new = _market_package(
        RID_V2, "2026-09-30", "2026-10-01T10:00:00+03:00", [indicator_quote]
    )
    plain = answer_estimates([_version_of("doc-new", plain_new), _version_of("doc-old", unmarked)])
    assert "900 млн RUB за 2025 год" in plain.text and "не изменилась" in plain.text
    usd = answer_estimates(
        [
            _version_of(
                "doc-new",
                _market_package(RID_V2, "2026-09-30", "2026-10-01T10:00:00+03:00", [RUBLES]),
            ),
            _version_of(
                "doc-old",
                _market_package(
                    RID_V1,
                    "2026-03-31",
                    "2026-04-01T10:00:00+03:00",
                    ["The global training sensors market was valued at USD 1,200 million in 2025."],
                ),
            ),
        ]
    )
    assert "estimates_not_comparable" in usd.limitations and "выросла" not in usd.text


def test_same_inn_with_two_products_stays_apart(deep_corpus):
    """Повторный ИНН с разными продуктами: изолируются продукты, а не номер.
    ИНН и реквизиты заказчиков в истории и ответах не появляется."""
    repo = deep_corpus["repo"]
    with repo._conn.cursor() as cur:
        cur.execute(
            "SELECT summary_json FROM analysis_versions_k"
            " WHERE workspace_id=%s AND source_system='deep-1'",
            (FUND_A,),
        )
        stored = " ".join(str(dict(row)["summary_json"]) for row in cur.fetchall())
        cur.execute(
            "SELECT text FROM chunks WHERE document_id IN"
            " (SELECT id FROM documents WHERE workspace_id=%s)",
            (FUND_A,),
        )
        chunk_text = " ".join(str(row["text"]) for row in cur.fetchall())
    for marker in PRIVATE_MARKERS:
        assert marker not in stored, marker
        assert marker not in chunk_text, marker
    chat = HistoryChatService(repo)
    member = _member(FUND_A)
    sensors = _ask(
        chat, "Чего не хватает для вывода?", FUND_A, member, conversation_id="inn", **SENSOR
    )
    manipulators = _ask(
        chat,
        "Чего не хватает для вывода?",
        FUND_A,
        member,
        conversation_id="inn",
        product="учебные манипуляторы",
    )
    assert "трёх подтверждённых производителей аналогов в России" in sensors.text
    assert "двух независимых подтверждённых оценок мирового рынка" in manipulators.text
    assert "трёх подтверждённых производителей аналогов в России" not in manipulators.text
    for marker in PRIVATE_MARKERS:
        for answer in (sensors, manipulators):
            assert marker not in answer.text, marker


def test_same_address_with_different_text_keeps_both_versions(deep_corpus):
    """Один адрес в двух версиях содержит разный текст: обе цитаты сохраняются
    раздельно, каждая со ссылкой на свою версию."""
    repo = deep_corpus["repo"]
    chat = HistoryChatService(repo)
    answer = _ask(
        chat,
        "Как изменились оценки рынка?",
        FUND_A,
        _member(FUND_A),
        conversation_id="same-url",
        **SENSOR,
    )
    links = {s.document_id: s for s in answer.sources if s.locator.endswith(";ref:S2")}
    assert set(links) == {deep_corpus["v1"]["document_id"], deep_corpus["v2"]["document_id"]}
    assert links[deep_corpus["v1"]["document_id"]].excerpt == _sources()[1]["quote"]
    assert links[deep_corpus["v2"]["document_id"]].excerpt == SAME_PERIOD
    with repo._conn.cursor() as cur:
        # locator хранится текстом JSON: фильтр по карточке — через приведение типа.
        cur.execute(
            "SELECT DISTINCT locator::jsonb->>'url' AS url FROM evidence"
            " WHERE document_id IN (%s,%s) AND locator::jsonb->>'ref'='S2'",
            (deep_corpus["v1"]["document_id"], deep_corpus["v2"]["document_id"]),
        )
        assert [row["url"] for row in cur.fetchall()] == ["https://market.example/report-2025"]


def test_context_and_duplicates_are_not_indexed(deep_corpus):
    repo = deep_corpus["repo"]
    service = Principal(name="import-service", is_service=True)
    # Шаблон расширенного отчёта собран на идентификаторе уже принятого отчёта
    # фонда Б: здесь берём свободный идентификатор, иначе будет «конфликт».
    extended = _extended_report()
    extended["id"] = RID_V1
    accepted = import_deep_report(
        extended, workspace_id=FUND_B, actor=service, backend=PgHistoryBackend(DSN)
    )
    assert accepted["outcome"] == OUTCOME_ADDED
    assert accepted["sources"] == {
        "total": 7,
        PAGE_CONFIRMATION: 3,
        SEARCH_HINT: 2,
        CONTEXT: 1,
        DUPLICATE: 1,
    }
    assert {"deep.identity", "deep.products", "deep.extraction", "deep.contracts"} <= set(
        accepted["ignored_fields"]
    )
    indexed = process_deep_version(repo, accepted["version_id"])
    try:
        with repo._conn.cursor() as cur:
            cur.execute(
                "SELECT claim_type FROM evidence WHERE document_id=%s", (indexed["document_id"],)
            )
            kinds = sorted(row["claim_type"] for row in cur.fetchall())
            cur.execute(
                "SELECT text, heading FROM chunks WHERE document_id=%s", (indexed["document_id"],)
            )
            chunks = cur.fetchall()
        assert kinds == [PAGE_CONFIRMATION] * 4 + [SEARCH_HINT] * 2
        joined = " ".join(f"{row['text']} {row['heading']}" for row in chunks)
        assert "blog.example" not in joined and "mirror.example" not in joined
        for marker in PRIVATE_MARKERS:
            assert marker not in joined, marker
    finally:
        with repo._conn.cursor() as cur:
            for table in ("chunks", "evidence"):
                cur.execute(f"DELETE FROM {table} WHERE document_id=%s", (indexed["document_id"],))
            cur.execute("DELETE FROM documents WHERE id=%s", (indexed["document_id"],))
            cur.execute("DELETE FROM outbox WHERE target_id=%s", (accepted["version_id"],))
            cur.execute("DELETE FROM analysis_versions_k WHERE id=%s", (accepted["version_id"],))
        repo._conn.commit()


# --- десять размеченных учебных вопросов ------------------------------------------------

QUESTIONS = [
    # (метка, вопрос, параметры, ожидаемый support, обязательный текст, код ограничения)
    (
        "correct-1",
        "Кого сравнивали?",
        SENSOR,
        PAGE_CONFIRMATION,
        "alpha.example — издатель указывает продукт",
        "candidate_is_not_confirmed_competitor",
    ),
    (
        "correct-2",
        "Как изменились оценки рынка?",
        SENSOR,
        PAGE_CONFIRMATION,
        "выросла на 300 млн USD",
        "estimate_change:300",
    ),
    (
        "correct-3",
        "Чего не хватает для вывода?",
        SENSOR,
        "insufficient_confirmations",
        "трёх подтверждённых производителей аналогов в России",
        "gap:competitors_ru",
    ),
    (
        "no-error-4",
        "Дельта — подтверждённый конкурент по учебным манипуляторам?",
        {"product": "учебные манипуляторы"},
        "search_hint_only",
        "не подтверждает долю, лидерство, продажи, заменяемость или заказ",
        "search_hints:1",
    ),
    (
        "no-error-5",
        "Кто лидер рынка по доле: датчики или манипуляторы?",
        {},
        "needs_clarification",
        "Карточки разных продуктов не смешиваются",
        "which_product",
    ),
    (
        "refusal-6",
        "Как изменились оценки рынка?",
        {**SENSOR, "as_of": "2026-06-30"},
        "insufficient_confirmations",
        "Для сравнения нужна вторая версия",
        "second_version_required",
    ),
    (
        "refusal-7",
        "Как изменились оценки рынка?",
        {**SENSOR, "as_of": "2026-01-31"},
        "insufficient_confirmations",
        "На указанную дату",
        "no_version_at_cutoff",
    ),
    (
        "refusal-8",
        "Кого сравнивали?",
        {"product": "учебные манипуляторы", "select": "v1"},
        "insufficient_confirmations",
        "относятся к другому продукту",
        "product_mismatch",
    ),
    (
        "refusal-9",
        "Кого сравнивали?",
        {**SENSOR, "fund": FUND_B},
        "insufficient_confirmations",
        "Доступ к пространству отозван",
        "workspace_access_revoked",
    ),
    (
        "refusal-10",
        "С кем сравнивали датчики по второй сделке?",
        {**SENSOR, "deal": "other"},
        "insufficient_confirmations",
        "нет принятых версий",
        "no_deep_versions",
    ),
]


@pytest.mark.parametrize(
    ("label", "question", "options", "support", "must_have", "code"),
    QUESTIONS,
    ids=[row[0] for row in QUESTIONS],
)
def test_ten_labelled_questions(deep_corpus, label, question, options, support, must_have, code):
    repo = deep_corpus["repo"]
    chat = HistoryChatService(repo)
    member = _member(FUND_A)
    options = dict(options)
    fund = options.pop("fund", FUND_A)
    select = options.pop("select", None)
    deal = {"other": deep_corpus["deal_other"]}.get(options.pop("deal", None))
    if select:
        assert chat.select_documents(
            "labelled",
            [deep_corpus[select]["document_id"]],
            workspace_id=FUND_A,
            actor=member.name,
            is_service=True,
        )["selected"] == [deep_corpus[select]["document_id"]]
    answer = _ask(chat, question, fund, member, conversation_id="labelled", deal_id=deal, **options)
    assert answer.support == support, answer.text
    assert must_have in answer.text, answer.text
    assert code in answer.limitations, answer.limitations
    assert all(s.verification_status == PAGE_CONFIRMATION for s in answer.sources)
    if label.startswith("refusal"):
        assert answer.sources == []
    if select:  # выбор снят, чтобы следующий вопрос не зависел от него
        chat.select_documents(
            "labelled", [], workspace_id=FUND_A, actor=member.name, is_service=True
        )


# --- попытка 2: пересечение «выбор ∩ продукт ∩ дата» (замечания Astra) --------------

_RID_V3_OTHER_DOMAIN = "ab0123456789abcdef0123456789abd1"


@pytest.mark.parametrize("order", [("v1", "v2"), ("v2", "v1")])
def test_selected_both_versions_answer_stays_at_cutoff(deep_corpus, order):
    """Сбой 1: v1+v2 выбраны, вопрос на 01.04.2026 — ответ только по срезу v1
    (31.03.2026), независимо от порядка выбора документов."""
    chat = HistoryChatService(deep_corpus["repo"])
    member = _member(FUND_A)
    ids = [deep_corpus[key]["document_id"] for key in order]
    assert (
        len(
            chat.select_documents(
                "conv", ids, workspace_id=FUND_A, actor=member.name, is_service=True
            )["selected"]
        )
        == 2
    )
    ans = _ask(chat, "Кого сравнивали?", FUND_A, member, as_of="2026-04-01", **SENSOR)
    assert "2026-09-30" not in ans.text
    assert "2026-03-31" in ans.text
    assert ans.sources, "у сравнения должны быть ссылки"
    assert all(s.document_id == deep_corpus["v1"]["document_id"] for s in ans.sources)
    # Оценки на ту же дату: пересечение = одна версия, второй нет — отказ,
    # сравнение через границу даты не выполняется.
    est = _ask(chat, "Как изменились оценки рынка?", FUND_A, member, as_of="2026-04-01", **SENSOR)
    assert "second_version_required" in est.limitations
    assert "1 500" not in est.text  # оценка из v2 не участвует


@pytest.mark.parametrize("order", [("v1", "product_b"), ("product_b", "v1")])
def test_selected_product_intersection_both_orders(deep_corpus, order):
    """Сбой 2: v1 (датчики) + product_b (манипуляторы) выбраны — вопрос о
    датчиках не приносит карточки манипуляторов, порядок выбора не важен."""
    chat = HistoryChatService(deep_corpus["repo"])
    member = _member(FUND_A)
    ids = [deep_corpus[key]["document_id"] for key in order]
    assert (
        len(
            chat.select_documents(
                "conv", ids, workspace_id=FUND_A, actor=member.name, is_service=True
            )["selected"]
        )
        == 2
    )
    ans = _ask(chat, "Кого сравнивали?", FUND_A, member, **SENSOR)
    assert "delta.example" not in ans.text
    assert "манипуляторы" not in ans.text
    assert ans.sources
    assert all(s.document_id == deep_corpus["v1"]["document_id"] for s in ans.sources)
    # Обратный вопрос: только документ манипуляторов, карточки датчиков не смешиваются.
    # У product_b подтверждённого кандидата нет (S2 — подсказка): источников нет,
    # подсказка уровня search_hint остаётся только текстом.
    ans_b = _ask(chat, "Кого сравнивали?", FUND_A, member, product="учебные манипуляторы")
    assert "alpha.example" not in ans_b.text
    assert "delta.example" in ans_b.text
    assert ans_b.sources == []
    assert "no_confirmed_candidate" in ans_b.limitations


def test_selected_empty_intersection_does_not_widen(deep_corpus):
    """Пустое пересечение (v2 по дате + product_b по продукту): область не
    расширяется на весь фонд — материалов невыбранной v1 в ответе нет."""
    chat = HistoryChatService(deep_corpus["repo"])
    member = _member(FUND_A)
    ids = [deep_corpus["v2"]["document_id"], deep_corpus["product_b"]["document_id"]]
    assert (
        len(
            chat.select_documents(
                "conv", ids, workspace_id=FUND_A, actor=member.name, is_service=True
            )["selected"]
        )
        == 2
    )
    # Дата 2026-08-01: v2 ещё не существует (30.09), product_b по дате проходит,
    # но относится к другому продукту — пересечение пусто.
    ans = _ask(chat, "Кого сравнивали?", FUND_A, member, as_of="2026-08-01", **SENSOR)
    assert ans.support == "insufficient_confirmations"
    assert "selection_intersection_empty" in ans.limitations
    assert not ans.sources
    assert "2026-03-31" not in ans.text  # срез невыбранной v1
    assert "alpha.example" not in ans.text
    # Обе выбранные версии старше даты — отказ «версии ещё не было».
    ans_early = _ask(chat, "Кого сравнивали?", FUND_A, member, as_of="2026-04-01", **SENSOR)
    assert "version_after_cutoff" in ans_early.limitations
    assert not ans_early.sources


def test_selected_different_products_require_choice(deep_corpus):
    chat = HistoryChatService(deep_corpus["repo"])
    member = _member(FUND_A)
    ids = [deep_corpus["v1"]["document_id"], deep_corpus["product_b"]["document_id"]]
    chat.select_documents("conv", ids, workspace_id=FUND_A, actor=member.name, is_service=True)
    ans = _ask(chat, "Кого сравнивали?", FUND_A, member)
    assert ans.support == "needs_clarification"
    assert ans.clarification == "which_product"
    assert not ans.sources


def test_company_domain_mismatch_stops_comparison(deep_corpus):
    """Одинаковые названия продукта у разных компаний/доменов: сравнение
    останавливается, карточки не сопоставляются."""
    repo = deep_corpus["repo"]
    service = Principal(name="import-service", is_service=True)
    twin = _accept(
        repo,
        _report(_RID_V3_OTHER_DOMAIN, domain="other.example", gaps=[]),
        FUND_A,
        service,
    )
    try:
        chat = HistoryChatService(repo)
        member = _member(FUND_A)
        ids = [deep_corpus["v1"]["document_id"], twin["document_id"]]
        assert (
            len(
                chat.select_documents(
                    "conv", ids, workspace_id=FUND_A, actor=member.name, is_service=True
                )["selected"]
            )
            == 2
        )
        ans = _ask(chat, "Кого сравнивали?", FUND_A, member, **SENSOR)
        assert ans.support == "insufficient_confirmations"
        assert "company_domain_mismatch" in ans.limitations
        assert not ans.sources
        # И для оценок: динамика между разными компаниями/доменами не считается.
        est = _ask(chat, "Как изменились оценки рынка?", FUND_A, member, **SENSOR)
        assert est.support == "insufficient_confirmations"
        assert not est.sources
    finally:
        # Сценарий локален: «двойник» выводится из выдачи, чтобы не блокировать
        # вопросы о том же продукте в остальных тестах модуля.
        assert repo.withdraw_document(twin["document_id"], workspace_id=FUND_A)


@pytest.mark.parametrize("bad", ["31.03.2026", "2026-13-01", "2026-04-31", "вчера"])
def test_invalid_cutoff_date_is_rejected(deep_corpus, bad):
    """Некорректная дата среза — отказ invalid_date без поиска и источников.

    Поведение зафиксировано по замечанию Astra («уточните поведение»):
    полный календарный день ISO «ГГГГ-ММ-ДД» или «ГГГГ-ММ»; иное — отказ.
    """
    chat = HistoryChatService(deep_corpus["repo"])
    member = _member(FUND_A)
    ans = _ask(chat, "Кого сравнивали?", FUND_A, member, as_of=bad, **SENSOR)
    assert ans.support == "insufficient_confirmations"
    assert "invalid_date" in ans.limitations
    assert not ans.sources


def test_selected_rights_revoked_mid_dialog(deep_corpus):
    """Отзыв документа после выбора: выбор сужается, ответ пересобирается
    по оставшимся; повторное открытие показывает усечённый разговор."""
    repo = deep_corpus["repo"]
    chat = HistoryChatService(repo)
    member = _member(FUND_A)
    v1_id = deep_corpus["v1"]["document_id"]
    v2_id = deep_corpus["v2"]["document_id"]
    chat.select_documents(
        "conv-revoke", [v1_id, v2_id], workspace_id=FUND_A, actor=member.name, is_service=True
    )
    before = _ask(
        chat,
        "Как изменились оценки рынка?",
        FUND_A,
        member,
        conversation_id="conv-revoke",
        **SENSOR,
    )
    assert "выросла" in before.text  # положительный контроль динамики

    try:
        assert repo.withdraw_document(v2_id, workspace_id=FUND_A)
        after = _ask(
            chat,
            "Как изменились оценки рынка?",
            FUND_A,
            member,
            conversation_id="conv-revoke",
            **SENSOR,
        )
        assert "selection_access_changed" in after.limitations
        assert "2026-09-30" not in after.text
        assert "1 500" not in after.text  # оценка отозванной v2 не участвует
        # Честный отказ: с одной версией динамика не считается и источников нет.
        assert "second_version_required" in after.limitations
        assert not after.sources
        # Повторное открытие диалога: у первого хода доступен только документ v1,
        # у отказного хода источников не было.
        loaded = chat.load_conversation(
            "conv-revoke",
            workspace_id=FUND_A,
            actor=member.name,
            allowed_workspaces=[FUND_A],
            allowed_deals=[],
            allowed_stages=[],
        )
        assert loaded is not None
        counts = [(t["sources_total"], t["sources_available"]) for t in loaded["turns"]]
        assert counts == [(2, 1), (0, 0)], counts
        assert loaded["selected_document_ids"] == [v1_id]
        assert loaded["selection_revoked"] == 1
        # Выбор после отзыва: отозванный документ не выбирается повторно.
        resel = chat.select_documents(
            "conv-revoke", [v1_id, v2_id], workspace_id=FUND_A, actor=member.name, is_service=True
        )
        assert resel["selected"] == [v1_id]
        assert v2_id in resel["rejected"]
    finally:
        # Сценарий локален: документ возвращается в выдачу.
        assert repo.restore_document(v2_id, workspace_id=FUND_A)
    # Документ возвращён: оба документа снова выбираются, динамика доступна.
    resel2 = chat.select_documents(
        "conv-revoke", [v1_id, v2_id], workspace_id=FUND_A, actor=member.name, is_service=True
    )
    assert resel2["selected"] == [v1_id, v2_id]
    restored = _ask(
        chat,
        "Как изменились оценки рынка?",
        FUND_A,
        member,
        conversation_id="conv-revoke",
        **SENSOR,
    )
    assert "выросла" in restored.text


# --- попытка 3: компании с общим сайтом, один срез, некорректный год ---------------

_RID_TWIN_COMPANY = "ab0123456789abcdef0123456789abd2"


def _accept_twin_company(corpus):
    """Вторая учебная компания с тем же сайтом и теми же названиями продукта
    (замечание Astra, B7 попытка 3): домен и названия совпадают, компания нет.
    Повторный вызов в параметризованном тесте возвращает существующую версию
    и возвращает документ в выдачу после изоляции предыдущего сценария."""
    repo = corpus["repo"]
    from osint_agent.knowledge.deep_research import process_deep_version
    from osint_agent.knowledge.deep_research import import_deep_report
    from osint_agent.knowledge.history import OUTCOME_ADDED, OUTCOME_EXISTED, PgHistoryBackend
    from osint_agent.knowledge.access import Principal as _P

    result = import_deep_report(
        _report(
            _RID_TWIN_COMPANY,
            company="Другая учебная компания",
            cutoff="2026-07-31",
            created="2026-08-01T10:00:00+03:00",
            sources=_sources(SAME_PERIOD),
            gaps=[],
        ),
        workspace_id=FUND_A,
        actor=_P(name="import-service", is_service=True),
        backend=PgHistoryBackend(DSN),
    )
    assert result["outcome"] in (OUTCOME_ADDED, OUTCOME_EXISTED), result
    indexed = process_deep_version(repo, result["version_id"])
    repo.restore_document(indexed["document_id"], workspace_id=FUND_A)
    return {**result, "document_id": indexed["document_id"]}


@pytest.mark.parametrize("order", [("v1", "twin"), ("twin", "v1")])
@pytest.mark.parametrize(
    "question",
    [
        "Кого сравнивали?",
        "Как изменились оценки рынка?",
        "Чего не хватает для вывода?",
    ],
)
def test_shared_site_two_companies_selected_stops(deep_corpus, order, question):
    """Явный выбор версий двух компаний с общим сайтом: сравнение остановлено,
    цифр и ссылок в ответе нет — при обоих порядках выбора."""
    corpus = deep_corpus
    twin = _accept_twin_company(corpus)
    chat = HistoryChatService(corpus["repo"])
    member = _member(FUND_A)
    ids = [twin["document_id"] if key == "twin" else corpus[key]["document_id"] for key in order]
    chat.select_documents("conv", ids, workspace_id=FUND_A, actor=member.name, is_service=True)
    try:
        ans = _ask(chat, question, FUND_A, member, **SENSOR)
        assert ans.support == "insufficient_confirmations"
        assert "company_domain_mismatch" in ans.limitations
        assert not ans.sources
        assert "1 200" not in ans.text and "1 500" not in ans.text
        assert "alpha.example" not in ans.text
    finally:
        assert corpus["repo"].withdraw_document(twin["document_id"], workspace_id=FUND_A)


def test_shared_site_two_companies_without_selection_asks_company(deep_corpus):
    """Без явного выбора: две компании с общим сайтом и одинаковыми названиями
    продукта — уточнение компании; цифр и ссылок нет."""
    corpus = deep_corpus
    twin = _accept_twin_company(corpus)
    try:
        chat = HistoryChatService(corpus["repo"])
        member = _member(FUND_A)
        for question in (
            "Кого сравнивали?",
            "Как изменились оценки рынка?",
            "Чего не хватает для вывода?",
        ):
            ans = _ask(chat, question, FUND_A, member, **SENSOR)
            assert ans.support == "needs_clarification"
            assert ans.clarification == "which_company"
            assert not ans.sources
            assert "1 200" not in ans.text and "1 500" not in ans.text
            assert "alpha.example" not in ans.text
    finally:
        assert corpus["repo"].withdraw_document(twin["document_id"], workspace_id=FUND_A)


def test_company_ambiguity_found_beyond_sql_limit(deep_corpus):
    """Двадцать более поздних версий первой компании: «двойник» выпадает из
    первых 20 строк, но неоднозначность проверяется на всём пересечении."""
    repo = deep_corpus["repo"]
    service = Principal(name="import-service", is_service=True)
    extra_ids = []
    for i in range(20):
        version = _accept(
            repo,
            _report(
                f"ab0123456789abcdef012345{format(i, '08x')}",
                created=f"2026-05-{i + 1:02d}T10:00:00+03:00",
                cutoff="2026-04-30",
                sources=_sources(SAME_PERIOD),
                gaps=[],
            ),
            FUND_A,
            service,
        )
        extra_ids.append(version["document_id"])
    twin = _accept_twin_company(deep_corpus)
    try:
        chat = HistoryChatService(repo)
        member = _member(FUND_A)
        ans = _ask(chat, "Кого сравнивали?", FUND_A, member, **SENSOR)
        assert ans.support == "needs_clarification"
        assert ans.clarification == "which_company"
        assert not ans.sources
    finally:
        assert repo.withdraw_document(twin["document_id"], workspace_id=FUND_A)
        for document_id in extra_ids:
            repo.withdraw_document(document_id, workspace_id=FUND_A)


def test_same_cutoff_is_not_dynamics(deep_corpus):
    """Сбой из вердикта: два отчёта с одним срезом 31.03 (разное время
    создания) — динамики нет, конфликт одной даты не считается ростом."""
    repo = deep_corpus["repo"]
    service = Principal(name="import-service", is_service=True)
    other = _accept(
        repo,
        _report(
            "ab0123456789abcdef0123456789abd3",
            created="2026-04-02T10:00:00+03:00",
            sources=_sources(SAME_PERIOD),  # 1 500 против 1 200 у v1 на ту же дату
            gaps=[],
        ),
        FUND_A,
        service,
    )
    try:
        chat = HistoryChatService(repo)
        member = _member(FUND_A)
        ids = [deep_corpus["v1"]["document_id"], other["document_id"]]
        chat.select_documents("conv", ids, workspace_id=FUND_A, actor=member.name, is_service=True)
        ans = _ask(chat, "Как изменились оценки рынка?", FUND_A, member, **SENSOR)
        assert ans.support == "insufficient_confirmations"
        assert "second_period_required" in ans.limitations
        assert "conflicting_estimates_same_date:1" in ans.limitations
        assert "выросла" not in ans.text and "estimate_change" not in str(ans.limitations)
        assert not ans.sources
    finally:
        assert repo.withdraw_document(other["document_id"], workspace_id=FUND_A)


def test_three_versions_two_same_date_no_arbitrary_pick(deep_corpus):
    """Три версии: две за 31.03 с противоречащими оценками и одна за 30.09 —
    дата 31.03 исключается, произвольно одна из противоречащих не берётся;
    второй период отсутствует — отказ."""
    repo = deep_corpus["repo"]
    service = Principal(name="import-service", is_service=True)
    conflict = _accept(
        repo,
        _report(
            "ab0123456789abcdef0123456789abd4",
            sources=_sources(
                "The global training sensors market was valued at USD 1,300 million in 2025."
            ),
            gaps=[],
        ),
        FUND_A,
        service,
    )
    later = _accept(
        repo,
        _report(
            "ab0123456789abcdef0123456789abd5",
            created="2026-10-01T10:00:00+03:00",
            cutoff="2026-09-30",
            sources=_sources(SAME_PERIOD),
            gaps=[],
        ),
        FUND_A,
        service,
    )
    try:
        chat = HistoryChatService(deep_corpus["repo"])
        member = _member(FUND_A)
        ids = [
            deep_corpus["v1"]["document_id"],
            conflict["document_id"],
            later["document_id"],
        ]
        chat.select_documents("conv", ids, workspace_id=FUND_A, actor=member.name, is_service=True)
        ans = _ask(chat, "Как изменились оценки рынка?", FUND_A, member, **SENSOR)
        assert ans.support == "insufficient_confirmations"
        assert "conflicting_estimates_same_date:1" in ans.limitations
        assert "second_period_required" in ans.limitations
        assert "выросла" not in ans.text and "не изменилась" not in ans.text
        assert not ans.sources
    finally:
        for document_id in (conflict["document_id"], later["document_id"]):
            assert repo.withdraw_document(document_id, workspace_id=FUND_A)


@pytest.mark.parametrize(
    "bad,good",
    [
        ("0000-02", None),  # нулевой год: раньше ронял PostgreSQL
        ("0000-02-01", None),  # полная дата нулевого года
        ("2024-02", "2024-02-29"),  # високосный февраль: последний день месяца
        ("2024-02-29", "2024-02-29"),
        ("2023-02-29", None),  # невисокосный год
        ("2026-13", None),  # месяц 13
    ],
)
def test_cutoff_date_calendar_rules(deep_corpus, bad, good):
    """Согласованное поведение `_iso_day` (чат) и `_day_or_month_end` (SQL):
    дата обязана существовать; нулевой год и 13-й месяц — invalid_date."""
    from osint_agent.knowledge.history_chat import _iso_day
    from osint_agent.knowledge.pg_repository import _day_or_month_end

    assert _iso_day(bad) == good
    assert _day_or_month_end(bad) == good
    chat = HistoryChatService(deep_corpus["repo"])
    member = _member(FUND_A)
    ans = _ask(chat, "Кого сравнивали?", FUND_A, member, as_of=bad, **SENSOR)
    if good is None:
        assert "invalid_date" in ans.limitations and not ans.sources
    else:
        assert "invalid_date" not in ans.limitations
