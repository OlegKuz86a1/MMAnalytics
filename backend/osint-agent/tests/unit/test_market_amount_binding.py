from osint_agent.pitchdeck.reader import verified_text


def test_adjacent_chart_numbers_are_not_market_figures():
    source = ("TAM (Россия) Названия заказчиков 68 млрд py6./rog SAM ПИ, млрд руб.* "
              "50 млрд py6./ron Динамика по сегменту 432 88 69 SOM 2023 г 2024 г 2025 г "
              "2,7 млрд руб./год к 2030 г.")
    assert verified_text("TAM 68 млрд, SAM 50 млрд, SOM 2,7 млрд руб./год к 2030 г.",source)
    assert not verified_text("TAM 432 млрд руб., SAM 88 млрд руб.",source)
    assert not verified_text("SAM 68 млрд руб.",source)


def test_reading_order_units_and_ambiguity():
    source="30 млрд ₽. SAM Затраты 100 млрд ₽. TAM Бюджет 50,1 млн ₽. SOM Доход"
    assert verified_text("TAM 100 млрд ₽, SAM 30 млрд ₽, SOM 50,1 млн ₽",source)
    assert not verified_text("TAM 100 млн ₽",source)
    assert not verified_text("TAM 30 млрд ₽","TAM 30 млрд ₽ или 50 млрд ₽")
    assert verified_text("Объём поставок 50 млн ₽","Объём поставок 50 млн ₽")
