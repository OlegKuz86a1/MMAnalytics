"""Small synthetic schedules with known calculations, no customer documents."""

from datetime import datetime

import pytest
from openpyxl import Workbook

from osint_agent.fund_docs import calc_bridge
from osint_agent.fund_docs import finance_audit as audit
from osint_agent.fund_docs import finance_scenarios as sc

from .test_finance_audit import state
from .test_quarter import content


def test_last_recovery_and_mixed_periods():
    assert sc.recovery([10, -30, 40], [3, 3, 12]) == 12
    assert sc.recovery([-1, 1, -1, 3], [3, 3, 3, 3]) == 10
    assert sc.recovery([30, -40], [3, 3]) is None
    assert sc.recovery([10, 12], [12, 12]) is None
    assert sc.period_start("2026 Q4")[0] + 3 == sc.period_start("2027")[0]


def test_dated_returns_multiple_roots_and_loss():
    a, b, c, d = [datetime(y, 1, 1) for y in range(2021, 2025)]
    assert sc.xirr([(a, -100), (b, 110)]) == pytest.approx(0.10)
    assert sc.xirr([(a, -100), (b, 80)]) == pytest.approx(-0.20)
    assert sc.xirr([(a, -100), (a, 110)]) is None
    assert sc.xirr([(a, -100), (b, 200), (c, -150), (d, 80)]) is None
    assert sc.xirr([(a, 100), (b, 80)]) is None


def schedule():
    w = Workbook()
    ws = w.active
    ws.title = "Оценка"
    ws.append(["Ед. изм.", None, "2025 прогноз", "2026 прогноз"])
    ws.append(["FCFF", "тыс. руб.", -100, 121])
    ws.append(["EBITDA", "тыс. руб.", 20, 40])
    ws.append(["Выручка", "млн руб.", 0.1, 0.2])
    ws.append(["WACC", "%", 0.10])
    ws.append(["При выходе в конце 2025 года", None, datetime(2025, 2, 1), datetime(2026, 2, 1)])
    ws.append(["Поток инвестора", "млн руб.", -10, 11])
    ws.append(["Ставка дисконтирования", None, "=$B$9+C9", "=$B$9+D9"])
    ws.append(["Изменение", None, -0.1, 0.1])
    return w


@pytest.fixture
def analyze(monkeypatch):
    def offline(*args):
        raise FileNotFoundError

    monkeypatch.setattr(calc_bridge, "evaluate", offline)

    def run(w):
        result = audit.calculate(state(), [(0, content(w))])
        deep = result["books"][0]["deep"]
        assert deep["calc"]["status"] == "unavailable"
        return deep["sections"][0], result["refs"]

    return run


def test_units_scenarios_and_logic(analyze):
    section, refs = analyze(schedule())
    assert [i["code"] for i in section["issues"]] == ["exit", "blank"]
    p = section["projection"]
    base, rev, cost, both = p["cases"]
    assert p["rate"] == 0.1 and p["timing"] == "end"
    assert p["periods"][0]["cash_cost"] == 80000
    assert base["present"] == pytest.approx(9090.91)
    assert base["payback"] == pytest.approx(12 + 12 / 1.1)
    assert rev["deficit"] == 110000 and cost["deficit"] == 108000
    assert both["payback"] is None
    assert both["details"][1]["flow"] == 85000
    f = section["fund"][0]
    assert f["paid"] == 10000000 and f["irr"] == pytest.approx(0.1)
    assert f["multiple"] == 1.1 and f["days"] == 365
    assert [refs[i]["place"] for i in f["refs"][0]] == ["Оценка!C6", "Оценка!C7"]


@pytest.mark.parametrize(
    "coord,change",
    [("C1", "2024 прогноз"), ("C2", None), ("C1", "2025 факт"), ("C5", 3), ("B2", "USD")],
)
def test_gaps_and_mixed_inputs_are_not_guessed(analyze, coord, change):
    w = schedule()
    w.active[coord] = change
    result, _ = analyze(w)
    assert result["projection"] is None


def test_missing_cost_no_stress(analyze):
    w = schedule()
    w.active["D3"] = None
    result, _ = analyze(w)
    assert len(result["projection"]["cases"]) == 1


def test_numeric_compare_and_error_counts(monkeypatch):
    cache = {
        ("Test", "A1"): (4, "n", ""),
        ("Test", "B1"): (None, "e", ""),
        ("Test", "C1"): (0.1, "n", ""),
        ("Test", "D1"): (3, "n", ""),
        ("Test", "E1"): (None, "n", ""),
    }

    def fake(*args):
        return dict(zip(cache, [6, "error", 0.1 + 1e-14, "error", 55], strict=True))

    monkeypatch.setattr(calc_bridge, "evaluate", fake)
    result = sc.recalculate(b"", cache, lambda sheet, place: place)
    assert result["counts"] == dict(match=1, changed=1, repeat=1, new_error=1, fresh=1)
    assert result["samples"][0]["ref"] == "D1"


def test_recalculation_requires_isolation(monkeypatch, tmp_path):
    monkeypatch.setenv("MMA_CALC_HOME", str(tmp_path))
    with pytest.raises(FileNotFoundError):
        calc_bridge.command(tmp_path / "data.xlsx")
    (tmp_path / "program").mkdir()
    (tmp_path / "program/libsclo.so").touch()
    args = calc_bridge.command(tmp_path / "data.xlsx")
    assert "--unshare-all" in args and "--clearenv" in args
    assert args[args.index("/input.xlsx") - 2] == "--ro-bind"
