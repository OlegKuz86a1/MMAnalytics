"""Режим без финансового лимита сохраняет историю и точный учёт расходов."""
import json

import pytest

from radar.ledger import Ledger, LimitReached


def test_unlimited_calls_keep_balances_and_record_actual_cost(tmp_path, monkeypatch):
    monkeypatch.setenv("RADAR_BUDGET_UNLIMITED", "1")
    ledger = Ledger(tmp_path / "ledger.json")
    ledger.authorize("old-cap", 0.1, 1, "прежний лимит")
    first = ledger.reserve(10, "search", "поиск без лимита")
    ledger.settle(first, 2.5)
    second = ledger.reserve(20, "llm", "модель без лимита")
    ledger.settle(second, 3)
    ledger.settle(second, 3)
    assert Ledger(ledger.path).remaining() == {
        "search": 0.1, "llm": 1, "spent": {"search": 2.5, "llm": 3}}
    data = json.loads(ledger.path.read_text())
    assert data["authorizations"][0]["limits"] == {"search": 0.1, "llm": 1}
    assert all(call["unlimited"] and call["status"] == "settled" for call in data["calls"])


def test_unknown_cost_keeps_full_reservation_without_negative_balance(tmp_path, monkeypatch):
    monkeypatch.setenv("RADAR_BUDGET_UNLIMITED", "1")
    ledger = Ledger(tmp_path / "ledger.json")
    reservation = ledger.reserve(4, "search", "обрыв соединения")
    ledger.settle(reservation, None)
    assert ledger.remaining() == {"search": 0, "llm": 0, "spent": {"search": 4, "llm": 0}}
    assert json.loads(ledger.path.read_text())["calls"][0]["status"] == "unknown"


@pytest.mark.parametrize("started_unlimited", [False, True])
def test_mode_change_does_not_change_reservation_accounting(tmp_path, monkeypatch, started_unlimited):
    monkeypatch.setenv("RADAR_BUDGET_UNLIMITED", str(int(started_unlimited)))
    ledger = Ledger(tmp_path / "ledger.json")
    ledger.authorize("old", 10, 1, "тест")
    reservation = ledger.reserve(5, "search")
    monkeypatch.setenv("RADAR_BUDGET_UNLIMITED", str(int(not started_unlimited)))
    ledger.settle(reservation, 2)
    assert ledger.remaining()["search"] == (10 if started_unlimited else 8)
    assert ledger.remaining()["spent"]["search"] == 2


def test_default_mode_still_enforces_budget(tmp_path, monkeypatch):
    monkeypatch.delenv("RADAR_BUDGET_UNLIMITED", raising=False)
    with pytest.raises(LimitReached):
        Ledger(tmp_path / "ledger.json").reserve(0.488, "search")


def test_unlimited_rejects_invalid_amounts(tmp_path, monkeypatch):
    monkeypatch.setenv("RADAR_BUDGET_UNLIMITED", "1")
    ledger = Ledger(tmp_path / "ledger.json")
    for amount in (-1, float("nan"), float("inf")):
        with pytest.raises(ValueError):
            ledger.reserve(amount, "llm")
