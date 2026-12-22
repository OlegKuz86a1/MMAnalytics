from osint_agent.api.documents import analyst_report
from osint_agent.pitchdeck import market_lens as ml
from osint_agent.pitchdeck import rival_tables as rt
from osint_agent.pitchdeck import team_profiles as team


def table():
    grid = [
        ["Параметр", "Альфа", "Омега", "Третий", "Наш проект"],
        ["Прибор", "А1", "Бета", "Гамма", "А3"],
        ["Количество каналов", "до 6", "до 12", "до 2", "до 12"],
        ["Стоимость (один канал)", "510", "850", "1200", "410-600"],
        ["Дальность, м", "11", "22", "", "33"],
        ["Цвет", "белый", "синий", "белый", "белый"],
    ]
    t = rt.comparison(grid, {"наш проект"}, {"альфа"})
    t["sources"] = [dict(file="test.pdf", part=12)]
    t["vendors"] = [{} for _ in t["names"]]
    return t


def test_vendor_rows_have_real_cells_and_comparable_intervals():
    t = rt.display(table())
    main, other = t["blocks"]
    assert other["columns"] == ["Участник", "Цвет"]
    assert main["rows"][0]["own"] and main["rows"][0]["values"][1] == "до 12"
    assert main["rows"][-1]["values"][-1] == ""
    assert "Омега" in t["insights"][0]
    assert "Альфа" in t["insights"][1] and "Омега" not in t["insights"][1]
    assert "валюта не указана" in t["note"]


def test_ambiguous_grid_rejected():
    assert not rt.comparison(
        [["Параметры", "X", "X"], ["A", "8", "7"], ["B", "9", "6"]], {"x"}, set()
    )
    assert not rt.comparison([["Параметры", "X", "Y"], ["A", "8"], ["B", "9", "6"]], {"x"}, set())
    assert not rt.comparison(
        [["Параметры", "X", "Y"], ["A", "8", "1"], ["B", "9", "6"]], {"проект"}, set()
    )


def test_source_and_numbers_must_match():
    pool = {
        1: dict(
            kind="deck",
            source=dict(
                quote="В проекте разрабатывается модуль анализа. Анализ испытали в 2024 году."
            ),
        ),
        2: dict(kind="public", source=dict(quote="Другой разработчик купил систему в 2008 году.")),
    }
    proposal = "Возможен выход через продажу доли. Другой разработчик купил систему в 2008 году."
    assert ml.checked(dict(text=proposal, refs=[1, 2]), pool, "exit")
    for ids in ([1], [2], [1, 1], [1, 3], [True, 2]):
        assert ml.checked(dict(text=proposal, refs=ids), pool, "exit") is None
    assert not ml.checked(dict(text=proposal.replace("2008", "2024"), refs=[1, 2]), pool, "exit")
    assert not ml.checked(dict(text=proposal, refs=[1, 2]), pool, "ai")


def test_team_column_assignment_is_spatial():
    words = []
    for y, x, text in [
        (100, 10, "Орлов Пётр Иванович"),
        (101, 320, "Анина Лидия Фёдоровна"),
        (130, 50, "директор"),
        (130, 345, "руководитель разработки"),
        (149, 42, "основатель"),
    ]:
        for w in text.split():
            words.append(dict(text=w, top=y, bottom=y + 12, x0=x, x1=x + len(w) * 6))
            x += len(w) * 6 + 5
    output = list(team.columns(words[::-1], 595, 585))
    assert [(x[0], x[1]) for x in output] == [
        ("Орлов Пётр Иванович", "директор, основатель"),
        ("Анина Лидия Фёдоровна", "руководитель разработки"),
    ]


def test_biographies_require_full_name():
    ref = dict(
        place="Публикация",
        quote="Соавтор Петр Иванович Орлов. Другой автор Игорь Орлов.",
        url="https://example.org/staff",
    )
    assert team.related("Орлов Пётр Иванович", [ref])
    assert not team.related("Орлов Игорь Иванович", [ref])
    assert not team.related("Орлов Пётр Иванович", [dict(ref, url="file:///tmp/bad")])
    assert not team.clean("Команда participated в работах.", [ref])


def test_archive_is_bound_and_drafts_private():
    report = dict(revision="v", files=[], supplier_sources=[], team_sources=[])
    report["market_lens"] = dict(
        binding=ml.binding(report), tables=[table()], items={}, history=["private"]
    )

    def memo():
        return dict(chapters=[dict(id="market", lines=[])])

    chapter = ml.attach(report, memo())["chapters"][0]
    assert [x["topic"] for x in chapter["lines"]] == ["players", "ai", "exit"]
    assert not any(x["sources"] for x in chapter["lines"][1:])
    assert not {"market_lens", "team_sources", "supplier_sources"}.intersection(
        analyst_report(report)
    )
    report["revision"] = "other"
    assert ml.attach(report, memo()) == memo()


def test_team_overrides_job_list_but_distinguishes_registry_and_authorship():
    ref = dict(file="slides.pdf", part=3)
    study = dict(
        url="https://example.org/study",
        place="Журнал",
        quote="Соавторы статьи об измерениях.",
        summary=True,
    )
    crew = [
        dict(name=name, role=role, sources=[ref, study])
        for name, role in [
            ("Орлов Пётр Иванович", "основатель, директор"),
            ("Анина Лидия Фёдоровна", "директор по развитию"),
        ]
    ]
    section = dict(
        id="team",
        score=5,
        lines=[dict(text="Команда на дату презентации. В проекте указаны должности")],
    )
    memo = dict(
        chapters=[section],
        companies=[
            dict(
                company="Пример",
                url="https://example.org/registry",
                people=[dict(name="Другой руководитель", role="Конкурсный управляющий")],
            )
        ],
    )
    team.attach(dict(roster=crew, notes={}), memo)
    text = " ".join(x["title"] + " " + x["text"] for x in section["lines"])
    assert "Команда на дату презентации" not in text
    assert "Пётр Иванович Орлов" in text and "Лидия Фёдоровна Анина" in text
    assert text.count(study["quote"]) == 1
    assert "Другой руководитель" in text and "Если переговоры" in text
    assert any(x["status"] == "Расхождение" for x in section["checks"])


def test_case_of_measurement_units_is_preserved():
    assert rt.short_label("РАБОЧАЯ ТЕМПЕРАТУРА, С") == "Рабочая температура, °C"
    assert rt.short_label("ВРЕМЯ, С") == "Время, с"

