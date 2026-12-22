from osint_agent.pitchdeck import claim_check as cc

SRC = dict(file="deck.pdf", part=3, place="Страница 3", ocr=False)
RATIO = "30 млрд ₽. SAM локальный рынок 50,1 млн ₽. SOM Доход первого года (0,232% от SAM)"


def test_units_rounding_and_ambiguous_scans():
    result = cc.ratio(RATIO, SRC)
    assert result["status"] == "conflict" and "0,167%" in result["reason"]
    assert result["refs"][0]["quote"] in RATIO
    assert not cc.ratio(RATIO.replace("0,232", "0,17"), SRC)
    assert not cc.ratio(RATIO.replace("30 млрд", "0 млрд"), SRC)
    assert not cc.ratio(RATIO, dict(SRC, ocr=True))
    assert not cc.ratio("1 млн ₽ SAM " + RATIO, SRC)
    assert not cc.ratio("1 000 млн ₽ SAM 10 млн ₽ SOM 1% от SAM", SRC)


def test_same_name_and_checko_binding():
    code = "1195958036482"
    second = "1125476062029"
    org = dict(company='ООО "Тест"', ogrn=code, registry="https://checko.ru/company/" + code)
    text = f"ООО «Тест» (ОГРН: {code}) ООО «Партнёр» (ОГРН: {second})"
    org["rows"] = [
        dict(
            slides=[3],
            deck=second,
            external="Чужой номер",
            links=[dict(url="https://checko.ru/company/" + second)],
        )
    ]
    assert [i["status"] for i in cc.registry(text, SRC, org)] == ["confirmed"]
    assert [i["status"] for i in cc.registry(text.replace("Партнёр", "Тест"), SRC, org)] == [
        "confirmed",
        "conflict",
    ]
    assert not list(cc.registry(text, dict(SRC, ocr=True), org))
    assert not list(cc.registry(text, SRC, dict(org, registry="https://example.org")))


def test_seller_and_unrelated_integration_never_confirmed():
    q = "Услуга доступна в приложении «Клиент»"
    claim = ("use", dict(SRC, quote=q))
    # A model can select a page describing a generic app.
    vote = (q, dict(quote="Услуга доступна в приложении", own=True))
    assert list(cc.review([claim], {1: vote}, {}, {}, {}))[0]["status"] == "insufficient"
    web = {"pages": [dict(url="https://example.org", pages=["Сделали 150+ проектов"])]}
    assert not cc.matched_scale("50+ проектов", web, "example.org")
    assert not cc.matched_scale("150+ проектов", web, "different.org")
    assert cc.matched_scale("150+ проектов", web, "example.org")


def test_only_project_installation_with_model_and_two_sources():
    q = "Примеры реализованных проектов Линия упаковки молока (QA-75)"
    row = dict(
        project=True,
        kind="use",
        refs=[
            dict(quote="Запустили линию упаковки молока QA75", url="https://x.ru/page"),
            dict(quote="Внедрили линию упаковки молока", url="https://y.ru/"),
        ],
    )
    intel = dict(buyer_review=dict(sections=[dict(items=[row])]))
    assert cc.deployment(q, intel)
    assert not cc.deployment(q.replace("75", "7"), intel)
    row["project"] = False
    assert not cc.deployment(q, intel)
    row["project"] = True
    row["refs"].pop()
    assert not cc.deployment(q, intel)


async def test_no_web_reject_hallucination_preserve_local_checks(monkeypatch):
    async def wrong(*args):
        return {"items": [dict(id=1, kind="sales", quote="Продано 450 тысяч товаров")]}

    monkeypatch.setattr(cc.eis_market, "ask", wrong)
    docs = [
        dict(
            name="deck.pdf",
            pages=[dict(number=3, ocr=False, text=RATIO + " Цена на 35% ниже импортных аналогов")],
        )
    ]
    out = await cc.analyze({}, docs, {}, None, lambda msg: None, web={})
    assert [x["status"] for x in out["items"]] == ["conflict", "insufficient"]
    assert "450" not in str(out)
    assert all(x["refs"][0]["quote"] in docs[0]["pages"][0]["text"] for x in out["items"])


def test_annual_requires_matching_period_entity_and_fact():
    row = dict(
        title="Выручка за 2024 год",
        kind="match",
        slides=[3],
        deck="Заявлено 10 млн ₽",
        external="В отчётности 10 млн ₽",
        links=[dict(url="https://bo.nalog.gov.ru/doc", label="Отчётность")],
    )
    text = "ИНН 1234567890 Выручка за 2024 год 10 млн ₽"
    org = dict(company="Компания", profile=dict(inn="1234567890"))
    assert cc.annual(text, SRC, org, row)["status"] == "confirmed"
    assert cc.annual(text[15:], SRC, org, row)["status"] == "insufficient"
    assert not cc.annual("План " + text, SRC, org, row)
    assert not cc.annual(text, SRC, org, dict(row, kind="plan"))
    assert not cc.annual(text.replace("2024", "2023"), SRC, org, row)


def test_approximation_never_proves_payment():
    row = dict(
        approx=True,
        slide=3,
        title="Контракты",
        stated="20",
        unit="млн ₽",
        rows=[dict(value="9,3"), dict(value="10")],
    )
    text = "Контракты ~20 млн ₽. 9,3 млн ₽ и 10 млн ₽"
    (result,) = cc.contract_totals([(text, SRC)], [row])
    assert result["status"] == "insufficient" and "19,3" in result["reason"]
    assert not list(cc.contract_totals([(text.replace("9,3", "8"), SRC)], [row]))


def test_no_freeform_private_queries():
    assert not cc.claim_sources.queries("example.ru", "ИНН 1234567890")
    assert not cc.claim_sources.queries("example.ru/path", "Платформа")


def test_price_comparison_needs_more_than_vendor_statement():
    q = "Цена на 35% ниже европейских аналогов"
    options = [("price", dict(SRC, quote=q))]
    web = dict(pages=[dict(url="https://example.org", pages=[q])])
    rec = dict(verification=dict(profile=dict(domain="example.org")))
    out = list(cc.review(options, {}, rec, web, {}))
    assert out[0]["status"] == "partial" and len(out[0]["refs"]) == 2
    web["pages"][0]["pages"] = ["Цена на 25% ниже европейских аналогов"]
    assert list(cc.review(options, {}, rec, web, {}))[0]["status"] == "insufficient"


def test_applicant_tax_id_and_savings_are_different_claims():
    v = dict(
        company='ООО "Тест"',
        profile={"inn": "7707083893"},
        ogrn="1027700132195",
        registry="https://checko.ru/company/1027700132195",
        slides=[3],
    )
    text = "ООО «Тест» Регистрация 2021 ИНН 7707083893"
    assert cc.filing(text, SRC, v)["status"] == "confirmed"
    assert not cc.filing(text.replace("Тест", "Другая"), SRC, v)
    assert not cc.filing(text, dict(SRC, part=2), v)
    pool = [("ЭКОНОМИМ ДО 20% НА ПРОЕКТЕ Текущий процесс", SRC)]
    (item,) = cc.review(list(cc.candidates(pool, [], [])), {}, {}, {}, {})
    assert item["status"] == "insufficient" and item["claim"] == "ЭКОНОМИМ ДО 20% НА ПРОЕКТЕ"
