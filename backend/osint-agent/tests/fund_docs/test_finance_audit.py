"""Synthetic workbooks only. No customer data or model endpoint."""

import pytest
from openpyxl import Workbook
from openpyxl.workbook.defined_name import DefinedName

from osint_agent.fund_docs import finance_audit as audit
from osint_agent.fund_docs import form_answers

from .test_quarter import URL, content, upload
from .test_reconcile import workbook
from .test_sample_forms import path
from .test_sample_forms import web as _web

web = _web


def state():
    return dict(files=[dict(name="secret.xlsx")], alerts=[], items=[], groups=[])


def test_scoped_names_and_cache():
    w = Workbook()
    w.defined_names.add(DefinedName("Local", attr_text="#REF!"))
    ws = w.active
    ws.defined_names.add(DefinedName("Local", attr_text="'[1]Source'!$C$4"))
    ws.append(["=Local", "=#REF!", "='Missing'!A1", '="#REF!"', "=SUM(B1:C1)"])
    ws.append(["Срок окупаемости", "#DIV/0!"])
    w.create_sheet("Other")["A1"] = "=Local"
    data = content(w)
    result = audit.calculate(state(), [(0, data)])
    stats = result["books"][0]
    assert stats["totals"] == dict(cells=8, formulas=6, broken=3, uncached=3, external=1, error=1)
    assert [result["refs"][i]["place"] for i in stats["samples"]["broken"]] == [
        "Sheet!B1",
        "Sheet!C1",
        "Other!A1",
    ]
    assert audit.findings(state(), result)[0]["code"] == "payback"
    assert "secret" not in audit.opinion_request(audit.findings(state(), result))[0]
    assert audit.calculate(state(), [(0, b"not a workbook")])["warnings"] == [0]


def test_balances_units_and_periods():
    w = Workbook()
    w.remove(w.active)
    for name, rows in [
        ("BS", [("Итого активы", 22), ("Итого пассивы", 21), ("Денежные средства", 5)]),
        ("PL", [("Чистая прибыль", 10)]),
        (
            "CFS",
            [
                ("Чистая прибыль", 10000),
                ("Остаток денежных средств на начало периода", 2000),
                ("Остаток денежных средств на конец периода", 5000),
                ("Чистый денежный поток", 3000),
                ("Операционный денежный поток", 4000),
                ("Инвестиционный денежный поток", -1500),
                ("Финансовый денежный поток", 500),
            ],
        ),
    ]:
        sheet = w.create_sheet(name)
        sheet.append(["Статья", "Ед. изм.", "2024 факт", "2025 прогноз"])
        for label, n in rows:
            sheet.append([label, "руб." if name == "CFS" else "тыс. руб.", n, n])
    w["PL"]["D1"] = "2025 факт"
    result = audit.calculate(state(), [(0, content(w))])
    checks = {g["rule"]: g["checks"] for g in result["checks"]}
    assert len(checks["income"]) == 1
    assert checks["balance"][0]["gap"] == "1000.00"
    assert all(t["level"] == "ok" for k, v in checks.items() for t in v if k != "balance")
    assert len(checks["flows"]) == 2 and len(checks["closing"]) == 2
    w["BS"].append(["Денежные средства", "тыс. руб.", 123, 123])
    result = audit.calculate(state(), [(0, content(w))])
    assert not next(g for g in result["checks"] if g["rule"] == "closing")["checks"]


def test_forecast_signals_and_response_validation():
    items = [
        dict(
            role="model",
            file=0,
            sheet="secret",
            metric=metric,
            period=year,
            rubles=str(n),
            status=status,
        )
        for metric, year, n, status in [
            ("revenue", "2024", 100, "actual"),
            ("revenue", "2025", 150, "forecast"),
            ("ebitda", "2025", 60, "forecast"),
            ("revenue", "2026", 400, "actual"),
        ]
    ]
    data = dict(state(), items=items)
    result = audit.calculate(data, [])
    assert [(x["code"], x["percent"]) for x in result["signals"]] == [
        ("growth", "50.0"),
        ("margin", "40.0"),
    ]
    prompt, schema = audit.opinion_request(audit.findings(data, result))
    assert "secret" not in prompt
    assert "point0" in schema["required"]
    for bad in [
        "Предположим сумму 800.",
        "Это выше среднего по отрасли.",
        "Прогноз завышен.",
        "За 2023 год сумма выросла.",
    ]:
        with pytest.raises(ValueError):
            audit.validate_note(dict(impact=bad, question="Какой план продаж?"), "2025 год.")


async def test_retry_only_without_valid_opinion():
    good = dict(impact="Сверьте суммы до округления.", question="Какие цены учтены за 2025 год?")

    class Fake:
        calls = 0

        async def health(self):
            return {"model_installed": True}

        async def chat_json(self, prompt, *, schema, max_tokens):
            self.calls += 1
            if self.calls == 1:
                return dict(point0=good, point1={"impact": "Без проверки", "question": "Где 123?"})
            assert "Первый" not in prompt and "Второй" in prompt
            return dict(point0=good)

    rows = [dict(title=t, fact="2025 год.") for t in ("Первый", "Второй")]
    model = Fake()
    assert await audit.opinion(model, rows) == [good, good]
    assert model.calls == 2


async def test_report_resume_and_scope(web, monkeypatch):
    class Stub:
        calls = 0

        async def health(self):
            return {"model_installed": True}

        async def chat_json(self, prompt, *, schema, max_tokens):
            self.calls += 1
            if self.calls == 1:
                raise TimeoutError
            assert "Закрыто" not in prompt
            return {
                k: dict(impact="Сверьте значения после пересчёта.", question="Какие цены учтены?")
                for k in schema["required"]
            }

        async def aclose(self):
            pass

    stub = Stub()
    monkeypatch.setattr(form_answers, "client", lambda: stub)
    a = await upload(
        web, (await web.post(URL, json={"name": "Север"})).json(), [("Закрыто.xlsx", workbook())]
    )
    b = (await web.post(URL, json={"name": "Восток"})).json()
    uri = path(a) + "/finance"
    payload = dict(files=[a["files"][0]["id"]], revision=a["revision"])
    report = (await web.post(uri, json=payload)).json()
    uid = "/" + report["id"]
    link = uri + uid
    assert (await web.post(link + "/audit")).status_code == 200
    failed = (await web.get(link)).json()["audit"]
    assert failed["status"] == "failed" and failed["books"] and "opinion" not in failed
    monkeypatch.setattr(audit, "calculate", lambda *a: pytest.fail("re-read"))
    await web.post(link + "/audit")
    refreshed = (await web.get(link)).json()
    assert refreshed["audit"]["opinion"] and refreshed["items"] == report["items"]
    assert (await web.post(link + "/audit")).json()["status"] == "done"
    assert stub.calls == 2
    source = "/audit/source/0"
    assert "=1+1" in (await web.get(link + source)).text
    assert (await web.get(link + "/audit/source/-1")).status_code == 404
    assert (await web.get(path(b) + "/finance" + uid + source)).status_code == 404
    await web.delete(
        URL + "/" + a["id"] + "/files/" + payload["files"][0], params=dict(revision=a["revision"])
    )
    assert (await web.get(link + source)).status_code == 404
