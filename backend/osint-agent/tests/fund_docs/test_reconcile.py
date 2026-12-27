"""Reconcile synthetic materials. No network, customer files or model credentials."""

from decimal import Decimal
from types import SimpleNamespace

import pytest
from openpyxl import Workbook

from osint_agent.fund_docs import reconcile as r

from .test_quarter import URL, content, upload
from .test_sample_forms import path
from .test_sample_forms import web as _web

web = _web


def workbook(value=1234):
    book = Workbook()
    ws = book.active
    ws.title = "Модель"
    ws.append([None, None, "Факт", "Прогноз"])
    ws.append(["Статья", "Ед. изм.", 2022, 2023])
    ws.append(["Выручка", "тыс. руб.", value, 3000])
    ws.append(["Чистая прибыль", "тыс. руб.", -20, "=1+1"])
    ws.append(["Рентабельность по EBITDA", "%", 42, 33])
    other = book.create_sheet("Сценарий")
    other.append(["Проект «Ветер»"])
    other.append([None, None, "Факт", "Прогноз"])
    other.append(["Показатель", "Ед.", 2022, 2023])
    other.append(["Выручка", "тыс. руб.", 12345678, 3123])
    return content(book)


def test_budget_dates_and_units():
    items = []
    r.deck(
        [
            "Выручка (2025П) 1 800 млн руб.",
            "Выручка (2024 факт) 11,2 млн руб.",
            "Клиенты с выручкой от 10 млн руб.",
            "EBITDA (2025П) 15 %",
            "Выручка (2026П) 21 млн долларов",
        ],
        2,
        items,
    )
    assert [(i["period"], i["status"], i["rubles"]) for i in items] == [
        ("2025", "forecast", "1800000000.00"),
        ("2024", "actual", "11200000.00"),
    ]
    assert r.dates("за январь - сентябрь 2023 г.", False) == ["9 мес. 2023"]
    assert r.dates("на 31 декабря 2023", True) == ["31.12.2023"]
    assert r.amount("(2 000)", "тыс. руб.")[0] == -2000000


def test_excel_no_formula_execution():
    alerts = []
    items, _ = r.excel(workbook(), [], "Север", alerts)
    assert [a["place"] for a in alerts] == ["Сценарий!A1"]
    assert len(items) == 3 and items[2]["rubles"] == "-20000.00"
    assert items[0]["place"] == "Модель!C3"
    assert items[0]["rubles"] == "1234000.00"
    assert items[1]["status"] == "forecast"


def test_incompatible_periods_and_forecasts():
    def item(file, s, t, val, step):
        return dict(
            metric="revenue",
            file=file,
            status=s,
            period=t,
            rubles=val,
            step=step,
            place="x",
            role="model",
        )

    items = [
        item(0, "actual", "2022", 1000000, 1000000),
        item(1, "actual", "2022", 1234550, 1),
        item(0, "forecast", "2022", 500000, 1),
        item(2, "actual", "9 мес. 2022", 200000, 1),
        item(3, "budget", "2022", 3200000, 1),
    ]
    assert [g["result"] for g in r.group(items)] == ["match", "single", "single", "single"]
    items[1]["rubles"] = 1700000
    assert r.group(items)[0]["result"] == "conflict"
    items[1]["file"] = 0
    assert r.group(items)[0]["result"] == "internal"
    items = [item(0, "forecast", "2025", 1500000, 1000), item(1, "estimate", "2025", 1455500, 1000)]
    diff = r.group(items)[0]
    assert diff["result"] == "versions" and Decimal(diff["gap"]) == 44500


def test_chart_axis_multiple_labels_rejected():
    def w(label, x, y):
        return dict(text=label, x0=x - 5, x1=x + 5, top=y, bottom=y + 8)

    words = [w("Выручка,", 10, 5), w("млн", 40, 5), w("руб.", 65, 5)]
    for i in range(3):
        words.extend([w(str(2020 + i), 20 + 80 * i, 240), w(str(10 + i), 20 + 80 * i, 100)])
    words.append(w("22", 100, 170))
    out = []
    r.labelled_bars(SimpleNamespace(extract_words=lambda: words), 1, out)
    assert [(a["period"], a["rubles"]) for a in out] == [
        ("2020", "10000000.00"),
        ("2022", "12000000.00"),
    ]


def test_accounting_columns_do_not_shift():
    def w(text, x, y):
        return dict(text=text, x0=x, x1=x + 10, top=y)

    words = [
        w("Код", 150, 42),
        w("За", 205, 33),
        w("Январь", 220, 33),
        w("-", 234, 33),
        w("За", 325, 33),
        w("Январь", 342, 33),
        w("-", 370, 33),
        w("Сентябрь", 200, 44),
        w("2025", 228, 44),
        w("Сентябрь", 325, 44),
        w("2024", 353, 44),
        w("Выручка", 10, 70),
        w("2110", 150, 70),
        w("-", 210, 70),
        w("123", 337, 70),
        w("456", 352, 70),
    ]
    out = []
    text = "Единица измерения: в тыс. рублей Наименование показателя Код результат"
    assert r.statement(SimpleNamespace(extract_words=lambda: words, width=450), text, 1, out)
    assert (
        len(out) == 1 and out[0]["period"] == "9 мес. 2024" and out[0]["rubles"] == "123456000.00"
    )


def test_multiple_entities(monkeypatch):
    monkeypatch.setattr(r, "pdf", lambda data, *args: ([], {data}))
    with pytest.raises(ValueError, match="ИНН"):
        r.compare([(dict(name="file.pdf"), i, []) for i in range(2)], "Север")


async def test_scope_and_repeat(web):
    async def create(name):
        d = (await web.post(URL, json={"name": name})).json()
        return await upload(web, d, [("Один.xlsx", workbook()), ("Два.xlsx", workbook(1534))])

    a = await create("Север")
    b = await create("Запад")
    ids = [f["id"] for f in a["files"]]
    uri = path(a) + "/finance"
    payload = dict(files=ids, revision=a["revision"])
    assert (
        await web.post(uri, json=dict(payload, files=[ids[0], b["files"][0]["id"]]))
    ).status_code == 404
    assert (await web.post(uri, json=dict(payload, files=ids[:1] * 2))).status_code == 422
    result = (await web.post(uri, json=payload)).json()
    assert result == (await web.post(uri, json=dict(payload, files=ids[::-1]))).json()
    diff = next(g for g in result["groups"] if g["result"] == "conflict")
    assert Decimal(diff["gap"]) == 300000
    item = "/" + result["id"] + "/source/" + str(diff["pair"][0])
    response = await web.get(uri + item)
    assert "Модель!C3" in response.text and "no-store" in response.headers["cache-control"]
    assert (await web.get(path(b) + "/finance" + item)).status_code == 404
    assert (await web.get(uri + "/" + result["id"] + "/source/-1")).status_code == 404
    assert (
        await web.delete(
            URL + "/" + a["id"] + "/files/" + ids[0], params=dict(revision=a["revision"])
        )
    ).status_code == 200
    assert (await web.get(uri + item)).status_code == 404
    assert not (await web.get(uri)).json()


def test_table_totals_not_product_lines():
    header = ["Выручка, млн руб.", "2024", "2025П"]
    line = ["Направление", "0,5", "10"]
    total = ["ИТОГО", "1,5", "100"]
    tables = [[header, line, total], [header, total, total], [header, line]]
    rows = []
    r.table_totals(SimpleNamespace(edges=[], extract_tables=lambda: tables), 4, rows)
    assert [(x["rubles"], x["status"]) for x in rows] == [
        ("1500000.00", "budget"),
        ("100000000.00", "forecast"),
    ]
