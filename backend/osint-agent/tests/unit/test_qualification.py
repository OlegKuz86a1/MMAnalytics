from datetime import date

import pytest

from osint_agent.pitchdeck import qualification_review as qr
from osint_agent.pitchdeck import qualification_search as qs

NOW = date(2026, 6, 1)
PROFILE = {
    "topic": "датчики давления",
    "domain": "device.test",
    "quote": "секрет проекта на слайде",
    "brand": "Device",
}
ISSUERS = {"123": {"name": "Севергаз", "host": "procure.customer.ru"}}
REG = (
    "Реестр допущенных производителей Севергаз. Производитель Волна. "
    "Датчик давления МТ41 допущен к применению. Допуск действует с 01.01.2026 до 31.12.2026."
)
TEST = (
    "Испытания образцов датчиков давления Волна МТ41 на объектах Севергаз "
    "завершились после 140 суток. Оценивали погрешность при нагреве."
)


def row(text, owner="", names=("Волна",)):
    return dict(
        buyer=owner,
        sha="1",
        marks=list(names),
        src=dict(quote=text, url="https://procure.customer.ru/list.pdf", place="стр. 1"),
        origin=None,
    )


def reply(text, **changes):
    return dict(
        dict(
            kind="test",
            brand="Волна",
            code="МТ41",
            other="",
            buyer="Севергаз",
            passage=text[:42],
            fact="Испытания Волна МТ41 на объектах Севергаз продолжались 140 суток.",
        ),
        **changes,
    )


def test_plan_has_three_routes_and_no_private_text():
    plan = qs.plan(PROFILE, {"123": "Севергаз"}, ISSUERS, [])
    assert set(k for k, _, _ in plan) == {"register", "spec", "trial"}
    assert "секрет" not in repr(plan)
    assert "site:procure.customer.ru" in repr(plan)
    assert not qs.plan({"topic": "manager@example.com"}, {}, {}, [])
    assert not qs.plan({"topic": "датчики 7700123456"}, {}, {}, [])


def test_resolve_only_exact_issuer():
    assert qs.owner("https://www.procure.customer.ru/doc", ISSUERS) == "Севергаз"
    assert not qs.owner("https://procure.customer.ru.example.com/doc", ISSUERS)
    assert not qs.owner("https://customer.ru/doc", ISSUERS)


@pytest.mark.parametrize(
    "text",
    [
        REG + " Отозван.",
        REG.replace("2026", "2025"),
        REG.replace("2026", "2027"),
        REG.replace("МТ41", "МТ42"),
        REG.replace("допущен", "не допущен"),
        REG.replace("31.12", "32.10"),
        REG.replace("Севергаз", "Западгаз"),
        REG.replace("31.12.2026", "декабря"),
    ],
)
def test_bad_entry(text):
    assert not qr.admission(text, "Севергаз", "Волна", "МТ41", NOW)


def test_register_requires_owner_and_current_record():
    out = reply(
        REG,
        kind="approval",
        fact="Севергаз включил датчик Волна МТ41 в реестр допущенной продукции.",
    )
    assert qr.assess(row(REG, "Севергаз"), out, NOW)
    assert not qr.assess(row(REG), out, NOW)
    assert not qr.assess(row(REG, "Севергаз"), out, date(2027, 1, 1))


def test_unseen_manufacturer_requires_literal_name_and_model():
    assert not qr.assess(row(TEST, names=[]), reply(TEST), NOW)
    text = TEST + " Производитель Волна."
    assert qr.assess(row(text, names=[]), reply(text), NOW)


def test_sample_does_not_prove_delivery():
    assert qr.assess(row(TEST), reply(TEST), NOW)
    for word in (
        "Компания Волна поставила МТ41 заказчику Севергаз.",
        "Волна МТ41 вошла в реестр Севергаз.",
        "Испытания Волна МТ41 у Севергаз продолжались 141 сутки.",
    ):
        assert not qr.assess(row(TEST), reply(TEST, fact=word), NOW)
    assert not qr.assess(row(TEST), reply(TEST, passage="замена оригинала"), NOW)
    assert not qr.assess(row(TEST), reply(TEST, code="МТ43"), NOW)
    assert not qr.assess(row(TEST), reply(TEST, brand="Чужой бренд"), NOW)


def test_one_program_requires_both_and_a_comparison():
    text = (
        TEST + " Сравнительные испытания Волна и Спектр в одинаковых условиях "
        "показали одинаковую погрешность."
    )
    a = reply(
        text,
        kind="comparison",
        other="Спектр",
        fact="Испытания Волна МТ41 и Спектр показали одинаковую погрешность.",
    )
    assert qr.assess(row(text), a, NOW)
    assert not qr.assess(row(TEST), a, NOW)
    assert not qr.assess(row(TEST + " В другом районе испытали Спектр."), a, NOW)


def test_qualification_cannot_change_commercial_status():
    hit = qr.assess(row(TEST), reply(TEST), NOW)
    ch = dict(
        id="market",
        lines=[],
        alternatives=[
            dict(name=n, category=k, pairs={"product": []})
            for n, k in (("Вектор", "likely"), ("Искра", "technical"), ("Волна", "technical"))
        ],
    )
    qr.insert(ch, dict(own="device", items=[hit]))
    assert [r["name"] for r in ch["alternatives"]] == ["Вектор", "Волна", "Искра"]
    assert ch["alternatives"][1]["category"] == "technical"
    assert ch["lines"][0]["sources"] == hit["sources"]


def test_cross_reference_checks_exact_operator_and_independent_source():
    hit = qr.assess(row(TEST), reply(TEST), NOW)
    case = dict(
        subject="project",
        text="У Севергаз использовали Device",
        sources=[dict(quote="У Севергаз использовали Device", url="https://industry.ru/trial")],
    )
    assert len(list(qr.operator_match(hit, [case], "device"))) == 1
    assert not list(qr.operator_match(hit, [dict(case, text="Севергазстрой")], "device"))
    case["sources"][0]["url"] = hit["sources"][0]["url"]
    assert not list(qr.operator_match(hit, [case], "device"))


async def test_no_search_snippet_as_evidence(monkeypatch):
    async def blocked(url, host):
        return {}

    monkeypatch.setattr(qs.d.industry_reader, "read", blocked)
    bundle = [
        dict(url="https://industry.ru/trial", title="Датчики давления", body=TEST, kinds=["trial"])
    ]
    result = await qs.open_sources(PROFILE, bundle, ISSUERS, [])
    assert not result.get("documents")


def document(body, url="https://procure.customer.ru/list.pdf"):
    return dict(url=url, title="Датчики давления", sha="123", format="pdf", pages={"9": body})


def test_verified_register_reaches_review_without_known_peers():
    pool = qr.shortlist([document(REG)], PROFILE, ISSUERS, [])
    assert pool and pool[0]["group"] == "approval"
    assert pool[0]["src"]["place"].endswith("стр. 9")
    assert pool[0]["buyer"] == "Севергаз"
    assert not qr.shortlist([document(REG, "https://other.ru/list")], PROFILE, ISSUERS, [])


def test_separate_journal_pages_and_exclude_manufacturer_and_references():
    page = document(TEST, "https://journal.ru/article")
    assert list(qr.passages(page, PROFILE, ISSUERS, {"Волна": "device.ru"}))
    assert not list(qr.passages(page, PROFILE, ISSUERS, {"Волна": "journal.ru"}))
    appendix = document("Литература\n" + TEST, "https://journal.ru/article")
    assert not list(qr.passages(appendix, PROFILE, ISSUERS, {"Волна": "device.ru"}))


def test_requirements_do_not_attest_delivery():
    text = (
        "Датчики давления Волна МТ41 должны выдерживать нагрузку "
        "при температуре от минус 30 градусов."
    )
    answer = reply(
        text,
        kind="requirement",
        buyer="",
        fact="Датчики Волна МТ41 должны выдерживать нагрузку при температуре от -30 градусов.",
    )
    proof = qr.assess(row(text), answer, NOW)
    assert proof
    ch = dict(id="market", lines=[])
    qr.insert(ch, dict(own="device", items=[proof]))
    assert ch["lines"][0]["title"] == "Технические условия для сравнения"
    assert not qr.assess(row(text), dict(answer, kind="test"), NOW)


async def test_extraction_needs_verifier(monkeypatch):
    async def veto(client, task, payload, schema):
        return {"p0": reply(TEST)} if task == "scan" else {"p0": {"verdict": "different"}}

    monkeypatch.setattr(qr, "ask", veto)
    assert not await qr.verify(None, [row(TEST)], PROFILE)


def test_question_preserves_two_real_criteria_and_drops_rejected_claim():
    quote = TEST + " Также отдельно изучали стабильность показаний."
    proposed = qr.assess(row(quote), reply(quote), NOW)
    proposed["text"] = "Вывод не прошёл проверку."
    factors = dict(first="погрешность при нагреве", second="стабильность показаний")
    note = qr.comparison_question(proposed, quote, factors)
    assert note["kind"] == "criteria" and proposed["text"] not in str(note)
    assert note["sources"] == proposed["sources"]
    assert (
        qr.comparison_question(proposed, quote, dict(factors, second="долговечность узла")) is None
    )
    assert qr.comparison_question(proposed, quote, dict(factors, second=factors["first"])) is None
    assert qr.comparison_question(proposed, quote + " Примечания", factors) is None


def test_case_endings_for_questions_only():
    quote = "Исследовали рост рабочего давления и зависимость от температуры."
    assert qr.criterion_present("рабочее давление", quote)
    assert not qr.criterion_present("температура давления", quote)
    assert not qr.criterion_present("давление рабочее", quote)
