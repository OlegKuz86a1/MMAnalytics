"""Offline regression tests. All numbers, names and companies here are fictional."""

import json
from types import SimpleNamespace

import httpx
import pytest

from . import __main__ as cli
from . import packs, providers, score
from .packs import digest, encoded, inputs, schema, synthetic, write
from .privacy import Projection, inspect


@pytest.fixture(autouse=True)
def offline(monkeypatch, tmp_path):
    def offline_only(*args, **kwargs):
        pytest.fail("Запрещено реальное обращение из теста")

    monkeypatch.setattr(httpx.HTTPTransport, "handle_request", offline_only)
    monkeypatch.setattr(providers.subprocess, "run", offline_only)
    for module in (cli, score, packs):
        monkeypatch.setattr(module, "OUTPUT", tmp_path)
    monkeypatch.setattr(cli, "APPROVAL", tmp_path / "reviewed.json")


def example():
    return {
        "card": "",
        "role": "uncertain",
        "why": "Сведений мало",
        "ids": ["S1"],
        "recipient": "",
        "conflicts": [],
        "thesis": "Есть только план.",
        "s": "S1",
        "quote": "три изделия",
        "risk": "S2. Нет договора.",
        "next": "Нужен договор.",
        "decision": "Проверить при наличии договора.",
    }


def test_names_and_contacts():
    packet = Projection({})
    result = packet.render(
        "Фёдор Сказочных П.Н. Екатерина Петрова Ivan Brown (директор) "
        "Сказочных К. А. Петрова ИНН физлица 123456789012"
    )
    for v in (
        "федор",
        "сказочных",
        "екатерина",
        "петрова",
        "ivan",
        "brown",
        "123456789012",
    ):
        assert v not in result.casefold()
    assert packet.render("Сказочных") == packet.render("СКАЗОЧНЫХ")


@pytest.mark.parametrize(
    "line",
    [
        "тел. +7 (999) 100-20-30",
        "8 999 111 22 33",
        "999-111-22-33",
        "СНИЛС 123-456-789 01",
        "Пример@почта.рф",
        "user [at] example.org",
        "Иванов И. П. @username",
        "https://t.me/fakeperson",
        "http://example.org/staff/abc?tel=12345678",
        "паспорт 00 00 123456",
        "ул. Лесная, д. 55, кв. 21",
        "ИНН 123456789012",
        "Группа 1234 1234 1234 1234",
    ],
)
def test_contact_types(line):
    out = Projection({}).render(line)
    assert not inspect({"S1": out})
    assert "@" not in out
    assert "example" not in out
    assert not any(c.isdigit() for c in out.replace("T1", "").replace("T2", ""))


def test_surname_same_as_common_noun():
    p = Projection({"S1": "Мороз И. Н."})
    assert p.render("Мороз").startswith("T")
    assert "мороз" not in p.render("И.Н. Мороз")


def test_money_dates_control_and_aliases():
    sample = {
        "S1": "Мой тест. ул. Примерная 23 ИНН: 9123456789",
        "R1": "ООО Пример | 9123456789 | 2023-10-12 | demo.test.ru | рук. P1",
        "S2": "P1 demo.test.ru 314 тонн 172 тонн 50,1 млн ₽ 2021 год 0,232%",
    }
    p = Projection(sample)
    renamed = {k: p.render(v) for k, v in sample.items()}
    assert "R1" in renamed["S1"] and "R1" in renamed["R1"]
    assert "2023-10-12" in renamed["R1"]
    assert not inspect(renamed)
    assert "9123456789" not in str(renamed)
    for word in ("P1", "D1"):
        assert word in renamed["S2"] and word in renamed["R1"]
    for number in ("314", "172", "50,1 млн", "2021", "0,232%"):
        assert number in renamed["S2"]
    assert "6 500" in packs.chart_rows("Объём рынка, млн руб\n6 100\n6 250\n6 500\n")
    assert not packs.chart_rows("Телефон\n123 456\n111 222\n111 222\n")


def test_env(tmp_path):
    k = tmp_path / "cloudru.env"
    write(k, "CLOUDRU_API_KEY=test-key==\n")
    assert providers.secret(k) == "test-key=="
    k.chmod(0o644)
    with pytest.raises(ValueError):
        providers.secret(k)
    link = tmp_path / "key.env"
    k.chmod(0o600)
    link.symlink_to(k)
    with pytest.raises(ValueError):
        providers.secret(link)
    write(k, "CLOUDRU_API_KEY=\n")
    with pytest.raises(ValueError):
        providers.secret(k)


@pytest.mark.parametrize("model", ["giga708", "giga37", "qwen"])
def test_clients(monkeypatch, model):
    def handler(request):
        data = json.loads(request.content)
        assert data["messages"] == [{"role": "user", "content": synthetic()["prompt"]}]
        assert data["response_format"]["json_schema"]["strict"]
        assert data["model"] == providers.MODELS[model]
        if model == "qwen":
            assert "authorization" not in request.headers
            assert str(request.url) == providers.LOCAL
        else:
            assert request.headers["authorization"] == "Bearer test-key"
            assert str(request.url) == providers.URL
        message = {"content": json.dumps(example()), "reasoning_content": "internal"}
        return httpx.Response(
            200,
            json={
                "usage": {"completion_tokens": 9, "debug": "no"},
                "choices": [{"finish_reason": "stop", "message": message}],
            },
        )

    monkeypatch.setattr(providers, "secret", lambda: "test-key")
    result, usage = providers.call(
        model, synthetic(), transport=httpx.MockTransport(handler)
    )
    assert result == example() and usage == {"completion_tokens": 9}


def test_codex_isolated(monkeypatch):
    def fake(cmd, **opts):
        assert "--no-subagents" in cmd and "--no-read-memories" in cmd
        assert "CLOUDRU_API_KEY" not in opts["env"]
        assert opts["input"].decode() == synthetic()["prompt"]
        item = {
            "type": "item.completed",
            "item": {"type": "agent_message", "text": json.dumps(example())},
        }
        return SimpleNamespace(
            returncode=0, stdout=json.dumps(item) + '\n{"type":"turn.completed"}'
        )

    monkeypatch.setattr(providers.subprocess, "run", fake)
    monkeypatch.setenv("CLOUDRU_API_KEY", "never-in-child")
    assert providers.call("astra", synthetic())[0] == example()


def test_refuse_redirect_or_unlisted_candidate(monkeypatch):
    monkeypatch.setattr(providers, "secret", lambda: "test-key")

    def redirect(request):
        return httpx.Response(302, headers={"Location": "https://example.org/"})

    with pytest.raises(ValueError, match="302"):
        providers.call("giga37", synthetic(), transport=httpx.MockTransport(redirect))
    with pytest.raises(ValueError):
        providers.validate({**example(), "card": "R99"}, synthetic()["schema"])


def test_separate_subject_and_reference():
    item = example()
    item["quote"] = "три  изделия"
    item["conflicts"] = [{"a": "S1", "b": "S2", "qa": "три изделия", "qb": "никогда"}]
    result = score.grade(synthetic(), item, {"active": False, "explicit": {}})
    assert (
        result["цитата"] == 1
        and result["пары цитат"] == 0
        and result["расхождения"] == 1
    )
    assert result["ошибка роли"] == 0


def fake_set(folder):
    manifest = {}
    refs = {}
    for i in range(1, 33):
        n = f"{i:02}"
        rows = {
            "R1": "ооо T1 | R1 | действует",
            "S1": f"три изделия для проекта {i}",
            "S2": "нет договора",
        }
        pack = {"schema": schema(rows), "prompt": inputs(rows)}
        sha = digest(encoded(pack))
        manifest[n] = sha
        write(folder / "packets" / (sha + ".json"), pack)
        write(folder / "review" / (n + ".txt"), pack["prompt"])
        refs[n] = {"active": i <= 20, "previous": "R1", "role": "maker", "explicit": {}}
    version = digest(encoded(manifest))
    write(folder / "manifest.json", manifest)
    write(folder / "local" / (version + ".json"), refs)
    for k in ("checks", "audit"):
        write(
            folder / (k + ".json"),
            {"flags": [] if k == "audit" else {}, "version": version},
        )
    return {
        "version": version,
        "no_personal_data": True,
        "checked": manifest,
        "destinations": [providers.MODELS["giga708"]],
    }


def test_fail_closed_and_changes(tmp_path):
    permit = fake_set(tmp_path)
    for model in ["astra", "giga37", "giga708"]:
        with pytest.raises(ValueError, match="закрыта"):
            cli.jobs("cases", model)
    write(cli.APPROVAL, permit)
    assert len(cli.jobs("cases", "giga708")) == 32
    with pytest.raises(ValueError):
        cli.jobs("cases", "astra")
    write(tmp_path / "review" / "01.txt", "непроверенная запись")
    with pytest.raises(ValueError):
        cli.jobs("cases", "giga708")
    fake_set(tmp_path)
    write(
        tmp_path / "packets" / (permit["checked"]["01"] + ".json"),
        {"prompt": "сырой документ"},
    )
    with pytest.raises(ValueError):
        cli.jobs("cases", "qwen")


def test_control_tamper(tmp_path, monkeypatch):
    monkeypatch.setattr(packs, "OLD", tmp_path)
    write(tmp_path / "control/input/01.txt", "непроверенный текст")
    with pytest.raises(ValueError):
        cli.jobs("controls", "giga708")
    assert cli.jobs("smoke", "giga37") == {"00": synthetic()}


def test_all_128_isolated_no_network(tmp_path, monkeypatch):
    permit = fake_set(tmp_path)
    permit["destinations"] = list(providers.MODELS.values())
    write(cli.APPROVAL, permit)
    monkeypatch.setattr(
        providers, "call", lambda m, p: (providers.validate(example(), p["schema"]), {})
    )
    monkeypatch.setattr(score, "control", lambda: ("пример", {}, {}))
    for model in providers.MODELS:
        assert cli.run("cases", model, 1) == 1
        assert cli.run("cases", model, 32) == 31
        assert cli.run("cases", model, 32) == 0
    assert score.report() == 128
    review = tmp_path / "review-scores" / permit["version"]
    assert len((review / "Оценки.tsv").read_text().splitlines()) == 129
    assert all(
        v not in (review / "Пары.txt").read_text() for v in providers.MODELS.values()
    )
    filled = (
        (review / "Оценки.tsv")
        .read_text()
        .replace("\t\t\t\t\t\t\n", "\t1\t1\t1\t1\t-\t\n")
    )
    write(review / "Оценки.tsv", filled)
    assert score.report() == 128
    assert "160 | 160 | 160 | 160" in (tmp_path / "Сравнение.md").read_text()
