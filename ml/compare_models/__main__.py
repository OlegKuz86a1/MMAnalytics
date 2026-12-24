"""Offline by default. Explicit commands separate fictional and private test data."""

from __future__ import annotations

import argparse
import json
import os
import stat
import subprocess
import sys
import time

import httpx

from . import providers
from .audit import audit
from .packs import (
    OUTPUT,
    control,
    digest,
    encoded,
    load_packets,
    read,
    stage,
    synthetic,
    write,
)
from .providers import MODELS
from .score import path, report, saved

APPROVAL = OUTPUT / "reviewed.json"


def reviewed(version, packets, model):
    audit_result = read(OUTPUT / "audit.json")
    if audit_result.get("version") != version or audit_result.get("flags") != []:
        raise ValueError("Сначала проведите локальную проверку версии набора")
    if model == "qwen":
        return
    message = "Передача закрыта. Нужна проверка всех пакетов на персональные данные для этой версии."
    if not APPROVAL.is_file() or APPROVAL.is_symlink():
        raise ValueError(message)
    info = APPROVAL.stat()
    if (
        not stat.S_ISREG(info.st_mode)
        or info.st_uid != os.getuid()
        or info.st_mode & 0o077
    ):
        raise ValueError(message)
    r = read(APPROVAL)
    if (
        r.get("version") != version
        or r.get("no_personal_data") is not True
        or not isinstance(r.get("destinations"), list)
        or MODELS[model] not in r["destinations"]
        or r.get("checked") != {k: digest(encoded(v)) for k, v in packets.items()}
    ):
        raise ValueError(message)


def jobs(kind, model):
    if kind == "smoke":
        return {"00": synthetic()}
    if kind == "controls":
        prompt, schema, _ = control()
        return {"00": {"prompt": prompt, "schema": schema}}
    if kind != "cases":
        raise ValueError("Неизвестный режим")
    version, packets = load_packets()
    reviewed(version, packets, model)
    return packets


def run(kind, model, limit):
    packages = jobs(kind, model)
    count = 0
    for i, pack in packages.items():
        if kind != "smoke" and saved(kind, model, i, pack):
            continue
        if count >= limit:
            break
        t = time.monotonic()
        answer, usage = providers.call(model, pack)
        row = {
            "model": MODELS[model],
            "sha": digest(encoded(pack)),
            "answer": answer,
            "seconds": round(time.monotonic() - t, 2),
            "usage": usage,
        }
        write(path(kind, model, i, pack), row)
        print(f"{model} · {kind} · {i} · ответ сохранён", flush=True)
        count += 1
    return count


def main():
    os.umask(0o077)
    parser = argparse.ArgumentParser(
        description="Сравнение моделей отдельно от приложения MMA"
    )
    parser.add_argument(
        "command",
        nargs="?",
        default="status",
        choices=["prepare", "status", "report", "smoke", "controls", "cases"],
    )
    parser.add_argument("--model", choices=MODELS)
    parser.add_argument("--limit", type=int, default=1, choices=range(1, 33))
    args = parser.parse_args()
    if args.command == "prepare":
        version, counts, flags = stage()
        print(f"32 пакета · {version}")
        if flags:
            raise ValueError(
                "Автоматический контроль не пройден. Проверьте checks.json"
            )
        if audit() != counts:
            raise ValueError("Наборы источников различаются")
        print(
            f"Слайды {counts['S']}, сайты {counts['W']}, поиск {counts['E']}, Чеко {counts['R']}"
        )
    elif args.command == "status":
        try:
            providers.secret()
            print("Ключ указан. Доступ по сети не проверялся.")
        except ValueError:
            print("Ключ отсутствует или файл cloudru.env требует проверки.")
        if not (OUTPUT / "manifest.json").exists():
            print("Выполните prepare")
            return
        version, packets = load_packets()
        for name in MODELS:
            try:
                reviewed(version, packets, name)
                print(name, "доступен отдельный запуск после подключения")
            except (OSError, ValueError):
                print(name, "передача материалов закрыта")
        return
    elif args.command != "report":
        if not args.model:
            parser.error("Укажите одну модель через --model")
        n = run(args.command, args.model, args.limit)
        print(f"Новых запросов с ответом — {n}")
        if args.command == "smoke":
            return
    print(f"Ответов по проектам — {report()} из 128")


if __name__ == "__main__":
    try:
        main()
    except (
        OSError,
        subprocess.SubprocessError,
        httpx.HTTPError,
        KeyError,
        IndexError,
        TypeError,
        json.JSONDecodeError,
        UnicodeError,
    ) as error:
        print(
            f"Проверка остановлена. Тип ошибки {type(error).__name__}.", file=sys.stderr
        )
        sys.exit(1)
    except ValueError as error:
        print(str(error), file=sys.stderr)
        sys.exit(1)
