"""Synthetic projects only. No local or remote model calls."""

import asyncio
import sqlite3
from unittest.mock import AsyncMock

import pytest

from osint_agent.pitchdeck import (
    checkpoints,
    discovery,
    identity_probe,
    identity_review,
    identity_search,
    investment,
    investment_case,
)

INN = "7707083893"
OGRN = "1027700132195"


def deck():
    return dict(
        slides=[
            dict(number=1, text="Проект: Автоматические станции «Звезда»"),
            dict(number=2, text="О компании. ООО «Альфа®» выпускает станции."),
            dict(
                number=3,
                text="Команда проекта. ООО «Альфа®» Иванов Иван Иванович Генеральный директор",
            ),
            dict(number=4, text="Контакты. info@alpha-industrial.ru"),
            dict(number=5, text="Источник: https://www.publisher.ru/item"),
        ]
    )


def official():
    return dict(
        ИНН=INN,
        ОГРН=OGRN,
        НаимСокр='ООО "Альфа"',
        Статус=dict(Код="001"),
        Контакты=dict(Емэйл=["INFO@alpha-industrial.ru"]),
        Руковод=[dict(ФИО="ИВАНОВ ИВАН ИВАНОВИЧ")],
    )


def test_model_applicant_id_and_exact_brand_take_priority():
    data = identity_search.facts(deck(), dict(brand="Звезда", applicant=1))
    assert data["brand"] == "Звезда"
    assert data["applicant"] == {"ооо альфа": {2, 3}}
    assert data["sites"] == {"alpha-industrial.ru": {4}}
    assert identity_search.applicant_mailboxes(data) == {"info@alpha-industrial.ru": 4}
    for v in [True, -1, 0, "1", 500]:
        assert not identity_search.facts(deck(), dict(applicant=v))["applicant"]
    wrong = deck()
    wrong["slides"][3]["text"] = "Контакты. user1@alpha-industrial.ru"
    assert not identity_search.applicant_mailboxes(identity_search.facts(wrong, dict(applicant=1)))


@pytest.mark.asyncio
async def test_exact_registry_contact_requires_current_registry_and_domain(monkeypatch):
    f = identity_search.facts(deck(), dict(brand="Звезда", applicant=1))
    data = official()
    hits = {INN: dict(inn=INN, ogrn=OGRN, name=data["НаимСокр"])}
    search = AsyncMock(return_value=(hits, False))
    monkeypatch.setattr(identity_search.team_search, "search_pages", search)
    monkeypatch.setattr(
        identity_search.russian, "registry", AsyncMock(return_value=dict(data=data))
    )
    result = await identity_search.contact_record(None, "", f)
    assert result[0] == INN and result[2] == [2, 3, 4]
    data["Контакты"]["ВебСайт"] = "unrelated.ru"
    assert not await identity_search.contact_record(None, "", f)
    data["Контакты"].pop("ВебСайт")
    data["Контакты"]["Емэйл"] = ["other@alpha-industrial.ru"]
    assert not await identity_search.contact_record(None, "", f)
    search.return_value = hits, True
    assert not await identity_search.contact_record(None, "", f)


@pytest.mark.asyncio
async def test_registration_mark_mail_domain_requires_exact_officer(monkeypatch):
    data = official()
    selection = dict(
        organizations=[1, 2],
        director="Иванов Иван Иванович",
        title="Генеральный директор",
        director_slide=3,
    )
    found = identity_probe.validate(deck(), identity_probe.snippets(deck()), selection)
    assert found["query"] == "Альфа"
    hits = {INN: dict(inn=INN, ogrn=OGRN, name=data["НаимСокр"])}
    monkeypatch.setattr(
        identity_search.team_search, "search_pages", AsyncMock(return_value=(hits, False))
    )
    monkeypatch.setattr(
        identity_search.russian, "registry", AsyncMock(return_value=dict(data=data))
    )
    binding = await identity_probe.resolve(deck(), found, "test")
    assert binding.identity["inn"] == INN and not binding.identity["domain"]
    data["Руковод"][0]["ФИО"] = "Иванов Тимур Иванович"
    assert not await identity_probe.resolve(deck(), found, "test")
    data["Руковод"][0]["ФИО"] = "Иванов Иван Иванович"
    data["Контакты"]["ВебСайт"] = "other.ru"
    assert not await identity_probe.resolve(deck(), found, "test")


def test_group_and_partner_never_inherit_recipient():
    doc = deck()
    doc["slides"][1]["text"] = (
        "Заявитель проекта — группа компаний ООО «Звезда». Участники проекта АО «Банк»"
    )
    facts = identity_search.facts(doc, dict(brand="Звезда", applicant=1))
    assert facts["group"] and "ао банк" not in facts["names"]
    assert not identity_search.applicant_mailboxes(facts)
    assert not identity_review.consistent(doc, dict(group=True))


def test_domain_transliteration_is_only_a_lead():
    doc = dict(
        slides=[
            dict(number=1, text="Промышленная платформа"),
            dict(number=3, text="Контакты. Сайт https://polaris-ab.ru"),
        ]
    )
    f = identity_search.facts(doc, dict(brand="Polaris AB"))
    assert f["alias"] and not f["brand"]
    row = official()
    row["НаимСокр"] = 'ООО "Поларис Эй Би"'
    assert identity_search.relevant({"name": row["НаимСокр"]}, f, {"name"})

    def options():
        ident = identity_search.russian.identify(INN, dict(data=row))
        return identity_search.evidence(f, {INN: (ident, row)}, [])

    assert not options()
    row["Контакты"]["ВебСайт"] = "polaris-ab.ru"
    result = options()
    assert len(result) == 1 and result[0]["slides"] == [3]
    snapshot = dict(group=False, candidates=result, recommendation=INN, incomplete=False)
    assert not identity_review.consistent(doc, snapshot)


@pytest.mark.asyncio
async def test_history_requires_matching_registry_record_and_is_never_an_active_choice(monkeypatch):
    row = official()
    row["Статус"]["Код"] = "000"
    hit = dict(name=row["НаимСокр"], inn=INN, ogrn=OGRN, liquidation_date="2020-04-04")
    monkeypatch.setattr(identity_search.russian, "registry", AsyncMock(return_value=dict(data=row)))
    assert not await identity_search.archive_card(None, "key", hit, [3], "Петров Иван Иванович")
    old = await identity_search.archive_card(None, "key", hit, [3], "Иванов Иван Иванович")
    assert old["via"] == "officer" and old["url"].endswith(OGRN)
    row["Статус"]["Код"] = "001"
    assert not await identity_search.archive_card(None, "key", hit, [3])
    model = AsyncMock()
    review = dict(historical=old, group=False, candidates=[], incomplete=False)
    monkeypatch.setattr(identity_probe, "select", AsyncMock(return_value=None))
    monkeypatch.setattr(identity_search, "research", AsyncMock(return_value=(review, {})))
    monkeypatch.setattr(
        identity_review.automatic,
        "resolve",
        AsyncMock(side_effect=identity_review.automatic.UnresolvedError("Нет")),
    )
    result = await identity_review.select(deck(), dict(CHECKO_API_KEY="test"), model)
    assert "binding" not in result and old["date"] in result["message"]


@pytest.mark.asyncio
async def test_public_read_started_once_and_cancelled_on_exit(monkeypatch):
    profile = dict(ru="станции", en="stations")
    rec = dict(_sector=dict(profile=profile))
    monkeypatch.setenv("MMA_DECK_AUTO", "1")
    keys = dict(EXA_API_KEY="synthetic")
    monkeypatch.setattr(discovery.v, "credentials", lambda: keys)
    read = AsyncMock(return_value=([], [], []))
    monkeypatch.setattr(discovery, "public_material", read)
    async with discovery.early_public_material(rec):
        assert await discovery.materials(rec, profile, keys) == ([], [], [])
        read.assert_awaited_once()
        await discovery.materials(dict(rec), profile, keys)
        await discovery.materials(rec, dict(profile, ru="другая отрасль"), keys)
        await discovery.materials(rec, profile, dict(EXA_API_KEY="another"))
        assert read.await_count == 4
    assert discovery._prepared.get() is None
    started, stopped = asyncio.Event(), asyncio.Event()

    async def hang(*args):
        try:
            started.set()
            await asyncio.sleep(10)
        finally:
            stopped.set()

    monkeypatch.setattr(discovery, "public_material", hang)
    async with discovery.early_public_material(rec):
        await asyncio.wait_for(started.wait(), 1)
    assert stopped.is_set()


@pytest.mark.asyncio
async def test_legacy_summary_only_skipped_for_completed_automatic_memo(tmp_path, monkeypatch):
    old = AsyncMock()
    monkeypatch.setattr(investment, "prepare", old)
    original = dict(final_audit={"verified": True})
    monkeypatch.setattr(investment_case, "valid", lambda doc: doc.get("ok", False))
    for report in [dict(original, ok=True), dict(ok=True), original]:
        await investment.prepare_fallback(tmp_path, report, [], None, None)
    assert old.await_count == 2


def test_phase_timing_does_not_cache_side_effects(tmp_path):
    job = checkpoints.Journal(tmp_path, 1, "r", "model")
    with job.activate():
        with checkpoints.measure("summary"):
            pass
        with pytest.raises(RuntimeError), checkpoints.measure("summary"):
            raise RuntimeError("no")
    with sqlite3.connect(job.path) as db:
        assert db.execute("select outcome from durations order by rowid").fetchall() == [
            ("done",),
            ("interrupted",),
        ]
        assert db.execute("select count(*) from steps").fetchone() == (0,)


@pytest.mark.asyncio
async def test_repeat_draft_matches_exact_inputs_and_always_rechecks(tmp_path, monkeypatch):
    from types import SimpleNamespace

    from osint_agent.pitchdeck import depth_peers as dp

    client = SimpleNamespace(model="qwen4")
    query = AsyncMock(return_value=dict(fact="факт", implication="вывод", refs=[1]))
    monkeypatch.setattr(dp.u, "query", query)
    for version, revision, source in [(1, "a", "a"), (2, "a", "a"), (3, "a", "b"), (4, "b", "b")]:
        job = checkpoints.Journal(tmp_path, version, revision, "qwen4")
        with job.activate():
            await dp.ask(client, "brief.topic", "note", dict(evidence={1: source}), {}, 110)
            await dp.ask(client, "judge.topic", "editor", {}, {}, 100)
        assert job.reused == int(version == 2)
    assert query.await_count == 7
    assert not dp.sourced_draft("note", dict(evidence={2: "quote"}), query.return_value)
    assert not dp.sourced_draft(
        "note", dict(evidence={1: "quote"}), dict(fact="a", implication="b", refs=[True])
    )


@pytest.mark.asyncio
@pytest.mark.parametrize("unchanged", [True, False])
async def test_publication_checks_files_after_early_lookup(monkeypatch, tmp_path, unchanged):
    """Changes during background identity search invalidate the pending report."""
    from types import SimpleNamespace
    from unittest.mock import Mock

    from osint_agent.api import pitchdeck as api

    events = []
    repo = Mock()
    repo.deck_path.return_value = tmp_path / "demo.pdf"
    repo.get.return_value = {"filename": "demo.pdf"}
    repo.folder.return_value = tmp_path
    client = Mock(spec=api.LocalTextClient)
    client.aclose = AsyncMock()

    async def lookup(*args, **kwargs):
        await asyncio.sleep(0)
        events.append("looked_up")

    def check(_):
        events.append("checked")
        return unchanged

    repo.jobs.unchanged.side_effect = check
    schedule = Mock()
    monkeypatch.setattr(api, "auto_enabled", lambda: True)
    monkeypatch.setattr(api.v, "credentials", lambda: {"CHECKO_API_KEY": "fixture"})
    monkeypatch.setattr(api.discovery, "limited", lookup)
    monkeypatch.setattr(api, "schedule_check", schedule)
    result = SimpleNamespace(report_version=2)
    monkeypatch.setattr(api, "analyze_deck", AsyncMock(return_value=result))
    await api.run_analysis("example", repo, client, raws=[])
    assert events == ["looked_up", "checked"]
    client.aclose.assert_awaited_once()
    if unchanged:
        repo.set_done.assert_called_once_with("example", result, verify=True)
        schedule.assert_called_once_with(repo, "example")
        repo.set_failed.assert_not_called()
    else:
        repo.set_done.assert_not_called()
        schedule.assert_not_called()
        repo.set_failed.assert_called_once()
        assert repo.set_failed.call_args.args[1] == "unreadable_deck"
