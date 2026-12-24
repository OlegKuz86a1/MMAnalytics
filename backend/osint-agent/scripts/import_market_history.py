#!/usr/bin/env python3
"""Перенос истории исследований market.sqlite → база знаний (задание Б B1, K3).

Режимы:
  (по умолчанию) --dry-run   пробный разбор без записи в цель
  --apply                    запись в ОТДЕЛЬНУЮ тестовую базу
  --verify                   сверка пакета: формула K3.8 и нулевые дубли

Обязательные параметры: --path (исходная база), --workspace (пространство
назначения), --batch (идентификатор пакета). Строка подключения к цели —
ТОЛЬКО из переменной окружения KNOWLEDGE_DATABASE_URL: неявный выбор
рабочей базы запрещён. Источник открывается в режиме «только чтение»;
новых запросов к поставщикам перенос не выполняет.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import sys
from pathlib import Path
from urllib.parse import parse_qsl, urlsplit

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from osint_agent.knowledge.history import (  # noqa: E402
    OUTCOME_ADDED,
    OUTCOME_CONFLICT,
    OUTCOME_ERROR,
    OUTCOME_EXISTED,
    OUTCOME_QUARANTINE,
    HistoryService,
    PgHistoryBackend,
    apply_import,
    check_accounting,
    independent_inventory,
    quarantine_reason,
    read_market_history,
    row_to_event,
)

MIGRATIONS = ("0005_fund_membership.sql", "0006_import_transfer.sql", "0007_analysis_history.sql")


def source_fingerprint(path: str | Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def preview(rows: list[dict], workspace_id: str, actor: str) -> dict:
    """Пробный разбор без записи: судьба каждой строки по правилам карантина."""
    outcomes = {OUTCOME_ADDED: 0, OUTCOME_EXISTED: 0, OUTCOME_CONFLICT: 0,
                OUTCOME_QUARANTINE: 0, OUTCOME_ERROR: 0}
    reasons: dict[str, int] = {}
    for row in rows:
        event, parse_error = row_to_event(row, workspace_id, actor)
        reason = parse_error or quarantine_reason(event, event.payload)
        if reason:
            outcomes[OUTCOME_QUARANTINE] += 1
            reasons[reason] = reasons.get(reason, 0) + 1
        else:
            outcomes[OUTCOME_ADDED] += 1  # при первом применении; повтор даст existed
    read = len(rows)
    ok = check_accounting(
        read=read,
        added=outcomes[OUTCOME_ADDED],
        existed=outcomes[OUTCOME_EXISTED],
        conflicts=outcomes[OUTCOME_CONFLICT],
        quarantined=outcomes[OUTCOME_QUARANTINE],
        errors=outcomes[OUTCOME_ERROR],
    )
    return {"read": read, "accounting": dict(outcomes), "quarantine_reasons": reasons, "formula_ok": ok}


def _apply_migrations(backend: PgHistoryBackend) -> None:
    """Идемпотентное применение миграций 0005–0007 к одноразовой базе."""
    migrations_dir = Path(__file__).resolve().parents[1] / "migrations"
    for name in MIGRATIONS:
        sql = (migrations_dir / name).read_text(encoding="utf-8")
        backend._conn.execute(sql)
        backend._conn.commit()


PRODUCTION_DB_MARKERS = ("osint", "production", "macromind")


def guard_apply_dsn(dsn: str, *, confirmed: bool) -> str | None:
    """Защита --apply от случайного выбора рабочей базы (замечание Astra к B1).

    Отказ, если строка совпадает с конфигурацией рабочего приложения (.env)
    или содержит признаки рабочего сервера. Обход — только явный флаг
    --confirm-test-target (тогда в вывод помечается осознанное подтверждение).
    """
    if confirmed:
        return None
    # Рабочая база — то, что прописано в .env приложения (не os.environ:
    # иначе любая строка из окружения «совпадала бы» с конфигурацией).
    env_file = Path(__file__).resolve().parents[1] / ".env"
    configured = ""
    if env_file.is_file():
        try:
            from dotenv import dotenv_values

            configured = (dotenv_values(env_file).get("KNOWLEDGE_DATABASE_URL") or "").strip()
        except Exception:  # noqa: BLE001
            configured = ""
    if configured and dsn == configured:
        return "dsn_matches_working_config"
    low = dsn.lower()
    # Нельзя полагаться на фиксированный список адресов рабочих серверов.
    target = urlsplit(dsn)
    overrides = {"host", "hostaddr", "service", "dbname"}
    if (target.hostname not in {"127.0.0.1", "localhost", "::1"}
            or any(k.lower() in overrides for k, _ in parse_qsl(target.query))):
        return "production_host_marker:nonlocal_or_overridden"
    # Имя базы: из DSN берём последний сегмент пути без параметров.
    dbname = low.rsplit("/", 1)[-1].split("?")[0]
    if dbname in PRODUCTION_DB_MARKERS:
        return f"production_db_name:{dbname}"
    return None


def main() -> int:
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--path", required=True, help="путь к копии market.sqlite (только чтение)")
    p.add_argument("--workspace", required=True, help="пространство назначения (id из 0005)")
    p.add_argument("--batch", required=True, help="идентификатор пакета переноса")
    p.add_argument("--actor", default="import-service", help="служебное имя оператора переноса")
    mode = p.add_mutually_exclusive_group()
    mode.add_argument("--dry-run", action="store_true", help="пробный разбор без записи (по умолчанию)")
    mode.add_argument("--apply", action="store_true", help="записать в отдельную тестовую базу")
    mode.add_argument("--verify", action="store_true", help="сверка пакета в базе")
    p.add_argument("--ensure-schema", action="store_true", help="применить миграции 0005–0007 к цели (идемпотентно)")
    p.add_argument("--confirm-test-target", action="store_true",
                   help="явное подтверждение, что цель --apply — отдельная тестовая база (не рабочая)")
    args = p.parse_args()

    src = Path(args.path)
    if not src.is_file():
        print(json.dumps({"error": f"source not found: {src}"}, ensure_ascii=False))
        return 2

    backend: PgHistoryBackend | None = None
    if args.apply or args.verify:
        dsn = os.environ.get("KNOWLEDGE_DATABASE_URL", "").strip()
        if not dsn:
            print(json.dumps({
                "error": "KNOWLEDGE_DATABASE_URL is not set",
                "note": "строка подключения берётся только из окружения; рабочая база не выбирается неявно",
            }, ensure_ascii=False))
            return 2
        if args.apply:
            problem = guard_apply_dsn(dsn, confirmed=args.confirm_test_target)
            if problem:
                print(json.dumps({
                    "error": "apply_refused",
                    "reason": problem,
                    "note": "строка похожа на рабочую базу; --apply только на отдельную тестовую базу",
                    "override": "--confirm-test-target",
                }, ensure_ascii=False))
                return 2
        backend = PgHistoryBackend(dsn, application_name="import_market_history")
        if args.ensure_schema:
            _apply_migrations(backend)

    if not (args.apply or args.verify):  # dry-run по умолчанию
        rows = read_market_history(src)  # режим ro: источник не меняется
        report = preview(rows, args.workspace, args.actor)
        report.update({
            "mode": "dry-run",
            "batch_id": args.batch,
            "workspace_id": args.workspace,
            "source_fingerprint": source_fingerprint(src),
        })
        print(json.dumps(report, ensure_ascii=False, indent=2))
        return 0

    service = HistoryService(backend)
    try:
        if args.verify:
            fingerprint = source_fingerprint(src)
            rows = read_market_history(src)  # независимая опись из исходного файла
            inv = independent_inventory(
                backend, rows,
                batch_id=args.batch, workspace_id=args.workspace, fingerprint=fingerprint,
            )
            read = backend.batch_read_count(args.batch)
            result = service.verify_batch(args.batch, read=read)
            result.update({
                "mode": "verify",
                "batch_id": args.batch,
                "workspace_id": args.workspace,
                "source_fingerprint": fingerprint,
                "inventory": inv,
            })
            print(json.dumps(result, ensure_ascii=False, indent=2))
            ok = (
                result["formula_ok"]
                and result["duplicate_index_events"] == 0
                and not inv["problems"]
                and inv["expected_rows"] == inv["recorded_rows"]
            )
            return 0 if ok else 1

        rows = read_market_history(src)
        report = apply_import(
            service, backend, rows,
            batch_id=args.batch, workspace_id=args.workspace, actor=args.actor,
            source_fingerprint=source_fingerprint(src),
        )
        verify = service.verify_batch(args.batch, read=backend.batch_read_count(args.batch))
        report["verify"] = verify
        report["mode"] = "apply"
        print(json.dumps(report, ensure_ascii=False, indent=2))
        return 0 if verify["formula_ok"] and verify["duplicate_index_events"] == 0 else 1
    finally:
        backend.close()


if __name__ == "__main__":
    raise SystemExit(main())
