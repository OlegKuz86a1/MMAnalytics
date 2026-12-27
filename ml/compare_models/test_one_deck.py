"""Use generated text and PDF only. Never access a real key or the network."""

import subprocess

import httpx
import pytest
from reportlab.pdfgen.canvas import Canvas

from . import one_deck as trial
from .one_deck import dialog
from .packs import digest, write


@pytest.fixture(autouse=True)
def isolate(tmp_path, monkeypatch):
    def blocked(*args, **kwargs):
        pytest.fail("No network, secrets or desktop prompts during tests")

    monkeypatch.setattr(trial, "DATA", tmp_path)
    monkeypatch.setattr(trial, "dialog", blocked)
    monkeypatch.setattr(trial.providers, "secret", blocked)
    monkeypatch.setattr(httpx.HTTPTransport, "handle_request", blocked)


def answer():
    item = {"slide": "S1", "quote": "три изделия", "text": "Есть только план."}
    return {**dict.fromkeys(trial.TOPICS, item), "conflicts": []}


def test_extract_preserves_slide_numbers_and_refuses_known_pdf(tmp_path):
    pdf = tmp_path / "test.pdf"
    canvas = Canvas(str(pdf))
    for line in ("Alpha", "", "Beta"):
        canvas.drawString(40, 100, line)
        canvas.showPage()
    canvas.save()
    assert [s.strip() for s in trial.extract(pdf)] == ["Alpha", "", "Beta"]
    write(tmp_path / "manifest.json", [{"sha256": digest(pdf.read_bytes())}])
    with pytest.raises(ValueError, match="контрольную выборку"):
        trial.extract(pdf.rename(tmp_path / "another.pdf"))


def test_mask_before_review():
    rows = trial.masked(
        [
            "Тестовый проект. Иван Иванов, почта demo@example.org, +7 999 123 45 67.",
            "",
            "Подписан договор на три изделия. ИНН физлица 123456789012",
        ]
    )
    assert list(rows) == ["S1", "S3"]
    assert "три изделия" in rows["S3"]
    for word in ("иван", "demo", "@", "example", "999", "123456789012"):
        assert word not in trial.packet(rows)["prompt"].lower()


def test_offline_preview_and_cancel(monkeypatch, tmp_path, capsys):
    monkeypatch.setattr(trial, "extract", lambda _: ["План на три изделия."])
    trial.run(tmp_path, preview=True)
    assert "три изделия" in capsys.readouterr().out
    monkeypatch.setattr(trial, "dialog", lambda *a, **k: None)
    trial.run(tmp_path)
    assert not (tmp_path / "single").exists()


def test_approved_request_matches_preview_and_only_runs_once(tmp_path, monkeypatch):
    monkeypatch.setattr(trial, "extract", lambda _: ["План на три изделия.", ""])
    screens, requests = [], []

    def show(*options, body):
        screens.append(body)
        if len(screens) == 1:
            assert any(o.startswith("--checkbox=") for o in options)
        return ""

    def call(model, pack):
        assert model == "giga708"
        assert screens[0].endswith(pack["prompt"])
        requests.append(pack)
        return trial.providers.validate(answer(), pack["schema"]), {}

    monkeypatch.setattr(trial, "dialog", show)
    monkeypatch.setattr(trial.providers, "call", call)
    trial.run(tmp_path)
    assert len(requests) == 1
    assert len(screens) == 2
    (dest,) = (tmp_path / "single").glob("*.txt")
    assert dest.read_text() == screens[1]
    assert "Слайд 1" in screens[1] and "страницах 2" in screens[1]
    assert dest.stat().st_mode & 0o077 == 0


def test_bad_sources_hidden():
    a = answer()
    a["product"] = {"text": "Не показывать", "slide": "S1", "quote": "продано"}
    a["conflicts"] = [
        {"a": "S1", "qa": "три изделия", "b": "S2", "qb": "пять", "explain": "Ошибка"}
    ]
    content = trial.report({"S1": "три изделия", "S2": "четыре"}, a)
    assert "Не показывать" not in content and "Ошибка" not in content
    assert "Есть только план." in content


def test_local_number_check_independent_of_model():
    line = "выручка за 2024 год составила 3 млн руб."
    rows = {"S1": line, "S3": line.replace("3 млн", "4 млн")}
    text = trial.report(rows, answer())
    assert "локальной сверке" in text
    assert "Слайд 1" in text and "Слайд 3" in text
    for other in [
        line,
        line.replace("2024", "2025"),
        line.replace("3 млн", "3,0 млн"),
        line.replace("3 млн", "4 тыс"),
        "прогноз " + rows["S3"],
    ]:
        assert not trial.numeric_pair({"S1": line, "S2": other})


def test_quoted_conflict_takes_precedence():
    rows = {"S1": "план 10 штук", "S2": "план 11 штук"}
    a = answer()
    a["conflicts"] = [
        {
            "a": "S1",
            "qa": rows["S1"],
            "b": "S2",
            "qb": rows["S2"],
            "explain": "Планы отличаются.",
        }
    ]
    text = trial.report(rows, a)
    assert "Планы отличаются." in text
    assert "Слайд 1" in text and "Слайд 2" in text


def test_checkbox_cancel_returncode(monkeypatch):
    monkeypatch.setattr(
        subprocess, "run", lambda *a, **k: subprocess.CompletedProcess([], 1)
    )
    assert dialog("--text-info", body="Проба") is None
