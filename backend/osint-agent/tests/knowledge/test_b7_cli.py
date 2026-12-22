"""Команда приёма deep-1 (scripts/import_deep_research.py): пробный прогон без
базы, отказ без прав и без строки подключения, одна запись в учебной базе,
привязка к сделке. Данные вымышленные."""

from __future__ import annotations

import json
import os
import socket
import subprocess
import sys
import uuid
from pathlib import Path

import pytest

from osint_agent.knowledge.deep_research import CONTEXT, DUPLICATE, PAGE_CONFIRMATION, SEARCH_HINT
from osint_agent.knowledge.pg_repository import KnowledgePgRepository

BACKEND = Path(__file__).resolve().parents[2]
CLI = BACKEND / "scripts" / "import_deep_research.py"
DSN = os.environ.get("KNOWLEDGE_DATABASE_URL", "")
REPORT_ID = "ab0123456789abcdef0123456789abee"
QUOTE = "The global training sensors market was valued at USD 1,200 million in 2025."
ACTOR = ("--actor", "import-account")


def _card(ref, kind, status, url, quote, **extra):
    host = url.split("/")[2]
    return {
        "ref": ref,
        "kind": kind,
        "title": f"Страница {ref}",
        "host": host,
        "url": url,
        "quote": quote,
        "status": status,
        "date": None,
        "region": "global",
        "round": 1,
        "provider": "synthetic",
        **extra,
    }


def _report(*, quote=QUOTE):
    return {
        "id": REPORT_ID,
        "created_at": "2026-04-01T10:00:00+03:00",
        "cutoff": "2026-03-31",
        "ru": "учебные датчики",
        "en": "training sensors",
        "deep": {
            "version": "deep-1",
            "company": "Учебная компания",
            "domain": "sample.example",
            "sources": [
                _card(
                    "S1",
                    "profile",
                    "matched",
                    "https://sample.example/device",
                    "Учебная компания выпускает учебные датчики для проверки стендов.",
                    region="RU",
                ),
                _card(
                    "S2",
                    "market",
                    "matched",
                    "https://market.example/report-2025",
                    quote,
                    estimate=True,
                    scope="training sensors",
                ),
                _card(
                    "S4",
                    "competitor",
                    "lead",
                    "https://gamma.example/catalog",
                    "Gamma: аналоги учебных датчиков для лабораторий.",
                ),
            ],
            "gaps": ["competitors_ru", "demand"],
            # Необязательные поля сборщика: установленными фактами не считаются.
            "identity": {"inn": "0000000000"},
        },
        "workspace_id": "fund-from-file",
    }


def _write(folder: Path, report: dict, name: str = "report.json") -> Path:
    path = folder / name
    path.write_text(json.dumps(report, ensure_ascii=False), encoding="utf-8")
    return path


def _run(*args, env=None):
    """По умолчанию — окружение без строки подключения: пробный прогон должен
    работать без базы."""
    if env is None:
        env = {k: v for k, v in os.environ.items() if k != "KNOWLEDGE_DATABASE_URL"}
    return subprocess.run(
        [sys.executable, str(CLI), *args],
        cwd=BACKEND,
        env=env,
        capture_output=True,
        text=True,
        timeout=120,
        check=False,
    )


def _closed_port() -> int:
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        return probe.getsockname()[1]


def _repo():
    if not DSN:
        pytest.skip("KNOWLEDGE_DATABASE_URL is not set")
    repo = KnowledgePgRepository(DSN, application_name="b7-cli-test")
    try:
        repo.connect()
        repo._conn.execute("SELECT 1 FROM analysis_versions_k LIMIT 1")
    except Exception as exc:  # noqa: BLE001
        pytest.skip(f"knowledge PG unavailable or migrations missing: {exc}")
    return repo


def _cleanup(repo, fund):
    with repo._conn.cursor() as cur:
        for table in ("chunks", "evidence", "source_snapshots"):
            cur.execute(
                f"DELETE FROM {table} WHERE document_id IN"
                " (SELECT id FROM documents WHERE workspace_id=%s)",
                (fund,),
            )
        for table in ("documents", "outbox", "analysis_versions_k", "retrieval_runs"):
            cur.execute(f"DELETE FROM {table} WHERE workspace_id=%s", (fund,))
        cur.execute(
            "DELETE FROM deal_stages WHERE deal_id IN (SELECT id FROM deals WHERE workspace_id=%s)",
            (fund,),
        )
        cur.execute(
            "DELETE FROM deal_entities WHERE deal_id IN"
            " (SELECT id FROM deals WHERE workspace_id=%s)",
            (fund,),
        )
        cur.execute("DELETE FROM deals WHERE workspace_id=%s", (fund,))
    repo._conn.commit()


def _count(repo, sql: str, fund: str) -> int:
    # Курсор репозитория отдаёт строки-словари: значение берём по псевдониму.
    return repo._conn.execute(f"SELECT COUNT(*) AS n FROM {sql}", (fund,)).fetchone()["n"]


def _counts(repo, fund) -> dict[str, int]:
    owned = "WHERE workspace_id=%s"
    return {
        "versions": _count(repo, f"analysis_versions_k {owned}", fund),
        "documents": _count(repo, f"documents {owned}", fund),
        "evidence": _count(
            repo,
            "evidence WHERE document_id IN (SELECT id FROM documents WHERE workspace_id=%s)",
            fund,
        ),
        "outbox_open": _count(repo, "outbox WHERE workspace_id=%s AND status<>'done'", fund),
    }


def test_dry_run_needs_no_database_and_prints_no_quotes(tmp_path):
    path = _write(tmp_path, _report())
    proc = _run(str(path))
    assert proc.returncode == 0 and proc.stderr == ""
    out = json.loads(proc.stdout)
    assert out["status"] == "dry_run" and out["written"] is False
    assert out["report_id"] == REPORT_ID and out["cutoff"] == "2026-03-31"
    assert out["product"] == {"ru": "учебные датчики", "en": "training sensors"}
    assert [card["level"] for card in out["cards"]] == [
        PAGE_CONFIRMATION,
        PAGE_CONFIRMATION,
        SEARCH_HINT,
    ]
    # Фонд из файла и реквизиты — в игнорируемых полях, цитат в выводе нет.
    assert {"workspace_id", "deep.identity"} <= set(out["ignored_fields"])
    assert "comparison" in out["gaps"]  # пробелы — после проверки сборщика
    assert QUOTE not in proc.stdout and "fund-from-file" not in proc.stdout
    assert "0000000000" not in proc.stdout


def test_dry_run_loads_neither_app_settings_nor_db_driver(tmp_path):
    """Пробный прогон не подгружает настройки приложения (в том числе ключи из
    .env, если бы файл был) и не импортирует драйвер базы."""
    path = _write(tmp_path, _report())
    probe = (
        "import importlib.util, sys\n"
        "spec = importlib.util.spec_from_file_location('cli', sys.argv[1])\n"
        "cli = importlib.util.module_from_spec(spec)\n"
        "spec.loader.exec_module(cli)\n"
        "code = cli.main([sys.argv[2]])\n"
        "print('PROBE', code, 'osint_agent.config' in sys.modules, 'psycopg' in sys.modules)\n"
    )
    proc = subprocess.run(
        [sys.executable, "-c", probe, str(CLI), str(path)],
        cwd=BACKEND,
        env={k: v for k, v in os.environ.items() if k != "KNOWLEDGE_DATABASE_URL"},
        capture_output=True,
        text=True,
        timeout=120,
        check=False,
    )
    assert proc.returncode == 0, proc.stderr
    assert proc.stdout.strip().splitlines()[-1] == "PROBE 0 False False"


@pytest.mark.parametrize(
    ("content", "code"),
    [
        ('{"id": ', "invalid_json"),
        ("[]", "report_not_an_object"),
        ('{"id": "x"}', "id_invalid"),
    ],
)
def test_bad_file_is_reported_by_code_without_its_content(tmp_path, content, code):
    path = tmp_path / "report.json"
    path.write_text(content, encoding="utf-8")
    proc = _run(str(path))
    assert proc.returncode == 2
    assert json.loads(proc.stdout)["code"] == code


def test_apply_refuses_without_connection_or_declared_rights(tmp_path):
    path = _write(tmp_path, _report())
    fund = "fund-cli-rights"
    # Строки подключения нет: команда не пытается достать её из другого места.
    proc = _run(str(path), "--apply", "--workspace", fund, *ACTOR)
    assert proc.returncode == 2 and json.loads(proc.stdout)["code"] == "dsn_missing"
    # Права объявлены не полностью — отказ до соединения с базой.
    env = dict(os.environ)
    env["KNOWLEDGE_DATABASE_URL"] = f"postgresql://user:secret@127.0.0.1:{_closed_port()}/none"
    for extra, code in (
        ((*ACTOR,), "workspace_required"),
        (("--workspace", fund, "--actor", "учётная запись с пробелом"), "actor_label_invalid"),
        (("--workspace", fund, *ACTOR, "--deal", "DEAL-1"), "stage_required_for_deal"),
    ):
        proc = _run(str(path), "--apply", *extra, env=env)
        assert proc.returncode == 2, extra
        assert json.loads(proc.stdout)["code"] == code, extra
    # База недоступна: в выводе нет ни строки подключения, ни пароля.
    proc = _run(str(path), "--apply", "--workspace", fund, *ACTOR, env=env)
    assert proc.returncode == 2 and json.loads(proc.stdout)["code"] == "connection_failed"
    assert "secret" not in proc.stdout + proc.stderr
    assert "127.0.0.1" not in proc.stdout + proc.stderr


def test_apply_writes_once_refuses_changed_content_and_binds_deal(tmp_path):
    repo = _repo()
    fund = f"fund-cli-{uuid.uuid4().hex[:8]}"
    deal = repo.create_deal(workspace_id=fund, code="DEEP-CLI", title="Сделка для команды приёма")
    repo.set_deal_stage(deal, "review")
    rights = ("--workspace", fund, *ACTOR)
    original = _write(tmp_path, _report())
    changed = _report(quote="The global training sensors market reached USD 2,500 million in 2025.")
    changed_path = _write(tmp_path, changed, "changed.json")
    env = dict(os.environ)
    written = {"versions": 1, "documents": 1, "evidence": 3, "outbox_open": 0}
    try:
        added = _run(str(original), "--apply", *rights, "--index", env=env)
        assert added.returncode == 0, added.stderr
        result = json.loads(added.stdout)
        assert result["status"] == "imported" and result["outcome"] == "added"
        assert result["workspace_id"] == fund and result["report_id"] == REPORT_ID
        assert result["indexed"]["skipped"] is False and result["indexed"]["document_id"]
        assert result["sources"] == {
            "total": 3,
            PAGE_CONFIRMATION: 2,
            SEARCH_HINT: 1,
            CONTEXT: 0,
            DUPLICATE: 0,
        }
        assert QUOTE not in added.stdout and "0000000000" not in added.stdout
        assert _counts(repo, fund) == written
        document_id = result["indexed"]["document_id"]

        # Тот же файл повторно: ничего не меняется.
        again = _run(str(original), "--apply", *rights, "--index", env=env)
        assert again.returncode == 0 and json.loads(again.stdout)["outcome"] == "existed"
        assert _counts(repo, fund) == written

        # Тот же идентификатор с иным содержимым: конфликт, новая версия не пишется.
        conflict = _run(str(changed_path), "--apply", *rights, env=env)
        assert conflict.returncode == 3
        assert json.loads(conflict.stdout)["outcome"] == "conflict"
        assert "2,500" not in conflict.stdout
        assert _counts(repo, fund) == written

        # Привязка к сделке — явным указанием сделки и этапа.
        bound = _run(
            str(original), "--apply", *rights, "--deal", deal, "--stage", "review", env=env
        )
        assert bound.returncode == 0, bound.stderr
        assert json.loads(bound.stdout)["bound_document_id"] == document_id
        row = repo._conn.execute(
            "SELECT deal_id FROM documents WHERE workspace_id=%s AND id=%s",
            (fund, document_id),
        ).fetchone()
        assert row["deal_id"] == deal
    finally:
        _cleanup(repo, fund)
        repo.close()
