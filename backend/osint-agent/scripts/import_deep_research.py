"""Приём одной проверенной версии глубокого исследования (формат deep-1), задача Б B7.

По умолчанию — пробный прогон (dry-run): файл проверяется по описанию формата,
соединение с базой не открывается, ничего не записывается. Запуск из
backend/osint-agent:

    ./.venv/bin/python scripts/import_deep_research.py report.json
    ./.venv/bin/python scripts/import_deep_research.py report.json --apply \\
        --workspace fund-a --actor import-account [--index] [--deal DEAL-1 --stage review]

Правила команды:
    * пространство доступа задаётся только аргументами --workspace, --deal и --stage.
      Фонд из файла отчёта или из браузера основанием доступа не считается;
    * строка подключения берётся только из переменной окружения
      KNOWLEDGE_DATABASE_URL: в аргументах её нет, в историю оболочки она не
      попадает, настройки приложения (.env) источником для команды не служат.
      Пробный прогон не загружает ни настройки приложения, ни драйвер базы;
    * отправитель — обычный участник с правами ровно на указанные пространство,
      сделку и этапы. Неограниченной (служебной) роли у команды нет: запись
      возможна только в свой фонд и не в карантин;
    * в выводе — счётчики, идентификаторы и уровни карточек, без цитат и реквизитов.

Коды выхода: 0 — пробный прогон или запись выполнена (в том числе повтор без
изменений), 2 — ошибка ввода или прав, 3 — конфликт содержимого при том же
идентификаторе. Работать только с учебной или тестовой базой; на рабочей
не запускать.
"""

from __future__ import annotations

import argparse
import json
import os
import re
import sys
from pathlib import Path
from typing import Any

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from osint_agent.knowledge.deep_research import (  # noqa: E402
    DeepFormatError,
    bind_version_to_deal,
    evidence_level,
    import_deep_report,
    presented,
    process_deep_version,
    validate_report,
)

DSN_KEY = "KNOWLEDGE_DATABASE_URL"
MAX_FILE_BYTES = 2_000_000  # отчёт — небольшой файл; больший не читается
ACTOR_LABEL = re.compile(r"[A-Za-z0-9._@-]{1,64}")
EXIT_OK, EXIT_ERROR, EXIT_CONFLICT = 0, 2, 3
RESULT_KEYS = (
    "outcome",
    "reason",
    "version_id",
    "report_id",
    "workspace_id",
    "product",
    "cutoff",
    "sources",
)


def emit(payload: dict) -> None:
    print(json.dumps(payload, ensure_ascii=False, sort_keys=True))


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Приём версии глубокого исследования (deep-1); без --apply — проверка."
    )
    parser.add_argument("report", help="локальный JSON-файл отчёта")
    parser.add_argument(
        "--apply", action="store_true", help="записать версию (без флага — только проверка)"
    )
    parser.add_argument(
        "--workspace", help="пространство доступа отправителя; обязательно с --apply"
    )
    parser.add_argument(
        "--actor",
        help="метка учётной записи отправителя для журнала приёма; обязательна с --apply",
    )
    parser.add_argument(
        "--deal",
        help="идентификатор сделки фонда для привязки; требует --stage и влечёт индексацию",
    )
    parser.add_argument(
        "--stage",
        action="append",
        default=[],
        help="этап сделки, на который есть права; при нескольких — повторяется",
    )
    parser.add_argument(
        "--index", action="store_true", help="индексировать принятую версию (повтор безопасен)"
    )
    return parser.parse_args(argv)


def load_report(path: str) -> tuple[dict | None, dict | None]:
    """Читает файл; возвращает (отчёт, ошибка). Содержимое в текст ошибки не попадает."""
    file = Path(path)
    try:
        size = file.stat().st_size
    except OSError:
        return None, {"status": "error", "code": "file_unavailable"}
    if size > MAX_FILE_BYTES:
        return None, {"status": "error", "code": "file_too_large", "limit_bytes": MAX_FILE_BYTES}
    try:
        return json.loads(file.read_text(encoding="utf-8")), None
    except OSError:
        return None, {"status": "error", "code": "file_unavailable"}
    except (UnicodeDecodeError, ValueError):
        return None, {"status": "error", "code": "invalid_json"}


def dry_run_summary(package: dict, notes: dict) -> dict:
    """Что было бы принято: без цитат и текстов карточек."""
    deep = package["deep"]
    return {
        "status": "dry_run",
        "report_id": package["id"],
        "created_at": package["created_at"],
        "cutoff": package["cutoff"],
        "product": {"ru": package["ru"], "en": package["en"]},
        "company": deep["company"],
        "domain": deep["domain"],
        # Пробелы — после актуальной проверки сборщика, как при чтении в чате.
        "gaps": list(presented(package)["deep"]["gaps"]),
        "cards": [
            {
                "ref": card["ref"],
                "kind": card["kind"],
                "status": card["status"],
                "level": evidence_level(card),
                "host": card.get("host"),
            }
            for card in deep["sources"]
        ],
        "ignored_fields": notes["ignored_fields"],
        "skipped_sources": notes["skipped_sources"],
        "written": False,
    }


def build_actor(args: argparse.Namespace) -> tuple[Any, dict | None]:
    """Отправитель — участник с правами ровно на указанное; служебной роли нет.

    Модуль прав загружает настройки приложения, поэтому импорт отложен до --apply:
    пробному прогону настройки не нужны."""
    from osint_agent.knowledge.access import Principal

    if not args.workspace:
        return None, {"status": "error", "code": "workspace_required"}
    if not args.actor or not ACTOR_LABEL.fullmatch(args.actor):
        return None, {"status": "error", "code": "actor_label_invalid"}
    if args.deal and not args.stage:
        return None, {"status": "error", "code": "stage_required_for_deal"}
    return (
        Principal(
            name=args.actor,
            allowed_workspaces=frozenset({args.workspace}),
            allowed_deals=frozenset({args.deal}) if args.deal else frozenset(),
            allowed_stages=frozenset(args.stage),
        ),
        None,
    )


def apply_report(raw: dict, args: argparse.Namespace) -> tuple[dict, int]:
    """Запись версии; затем индексация (--index или --deal) и привязка к сделке."""
    from osint_agent.knowledge.history import PgHistoryBackend
    from osint_agent.knowledge.pg_repository import KnowledgePgRepository

    dsn = os.environ.get(DSN_KEY)
    if not dsn:
        return {"status": "error", "code": "dsn_missing", "variable": DSN_KEY}, EXIT_ERROR
    actor, error = build_actor(args)
    if error:
        return error, EXIT_ERROR

    try:
        backend = PgHistoryBackend(dsn, application_name="import-deep-research")
    except Exception as exc:  # noqa: BLE001 — строка подключения в вывод не попадает
        return {
            "status": "error",
            "code": "connection_failed",
            "type": type(exc).__name__,
        }, EXIT_ERROR
    repo = None
    try:
        result = import_deep_report(
            raw, workspace_id=args.workspace, actor=actor, backend=backend, deal_id=args.deal
        )
        payload = {key: result[key] for key in RESULT_KEYS}
        payload["status"] = "imported"
        if result["outcome"] == "conflict":
            payload["status"] = "error"
            return payload, EXIT_CONFLICT
        if (args.index or args.deal) and result["version_id"]:
            repo = KnowledgePgRepository(dsn, application_name="import-deep-research")
            repo.connect()
            indexed = process_deep_version(repo, str(result["version_id"]))
            payload["indexed"] = {
                "document_id": str(indexed["document_id"]),
                "skipped": indexed["skipped"],
                "levels": indexed["levels"],
            }
            if args.deal:
                # Возвращается документ привязанной версии; сделка — в аргументе.
                payload["bound_document_id"] = str(
                    bind_version_to_deal(
                        repo,
                        str(result["report_id"]),
                        workspace_id=args.workspace,
                        deal_id=args.deal,
                    )
                )
        return payload, EXIT_OK
    except DeepFormatError as exc:
        return {"status": "invalid", "code": exc.code, "detail": exc.detail}, EXIT_ERROR
    except PermissionError as exc:
        return {"status": "error", "code": "import_denied", "detail": str(exc)}, EXIT_ERROR
    except ValueError as exc:
        # Коды привязки версии к сделке (version_not_indexed, deal_not_in_workspace, ...).
        return {"status": "error", "code": "deal_binding_failed", "detail": str(exc)}, EXIT_ERROR
    finally:
        backend.close()
        if repo is not None:
            repo.close()


def main(argv: list[str] | None = None) -> int:
    args = parse_args(argv)
    raw, error = load_report(args.report)
    if error:
        emit(error)
        return EXIT_ERROR
    try:
        package, notes = validate_report(raw)
    except DeepFormatError as exc:
        emit({"status": "invalid", "code": exc.code, "detail": exc.detail})
        return EXIT_ERROR
    if not args.apply:
        emit(dry_run_summary(package, notes))
        return EXIT_OK
    payload, code = apply_report(raw, args)
    emit(payload)
    return code


if __name__ == "__main__":
    sys.exit(main())
