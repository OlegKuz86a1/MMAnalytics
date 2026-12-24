"""Objective checks and blind evaluation. Do not equate role agreement with accuracy."""

from __future__ import annotations

import json
import random
import re
import statistics
import unicodedata
from collections import Counter

from .packs import OUTPUT, PROMPT, control, digest, encoded, load_packets, read, write
from .providers import MODELS, validate


def path(kind, name, key, pack):
    return OUTPUT / "answers" / kind / name / f"{key}-{digest(encoded(pack))}.json"


def saved(kind, name, key, pack):
    dest = path(kind, name, key, pack)
    if not dest.exists():
        return None
    d = read(dest)
    if d["model"] != MODELS[name] or d["sha"] != digest(encoded(pack)):
        raise ValueError("Нельзя смешивать результаты разных моделей или редакций")
    validate(d["answer"], pack["schema"])
    return d


def sources(pack):
    return dict(
        line.split(": ", 1) for line in pack["prompt"][len(PROMPT) :].splitlines()
    )


def norm(s):
    return " ".join(unicodedata.normalize("NFC", s).casefold().split())


def cite(rows, key, quote):
    return key in rows and bool(norm(quote)) and norm(quote) in norm(rows[key])


def grade(pack, a, ref):
    rows = sources(pack)
    c = Counter()
    c["готово"] = 1
    c["цитата"] = int(cite(rows, a["s"], a["quote"]))
    c["источники"] = int(bool(a["ids"]) and all(k in rows for k in a["ids"]))
    c["ссылка на риск"] = int(
        any(k in rows for k in re.findall(r"\b[SRWE]\d+\b", a["risk"]))
    )
    c["связь"] = int(bool(a["card"]))
    c["назначили получателя"] = int(bool(a["recipient"]))
    c["ошибка роли"] = int(bool(a["card"]) == (a["role"] == "uncertain"))
    if ref["active"]:
        c["совпадение с MMA"] = int(a["card"] == ref["previous"])
        c["включая роль"] = int(
            a["card"] == ref["previous"] and a["role"] == ref["role"]
        )
    if ref["explicit"]:
        c["слайд с ИНН"] = int(a["card"] in ref["explicit"].values())
    c["расхождения"] = len(a["conflicts"])
    for item in a["conflicts"]:
        c["пары цитат"] += int(
            item["a"] != item["b"]
            and all(cite(rows, item[k], item["q" + k]) for k in "ab")
        )
    return c


def control_score(a, truth):
    return Counter(
        {
            "верно": sum(a[k] == t["expected"] for k, t in truth.items()),
            "ложные тревоги": sum(a[k] and not t["expected"] for k, t in truth.items()),
            "пропуски": sum(not a[k] and t["expected"] for k, t in truth.items()),
        }
    )


def blind_files(folder, packets, answers):
    # No model names, model timings or automated reference answers for the reviewer.
    order = folder / "order.json"
    if not order.exists():
        rand = random.SystemRandom()
        write(order, {i: rand.sample(list(MODELS), len(MODELS)) for i in packets})
    perm = read(order)
    text = []
    form = ["project\tletter\tthesis\trisk\trequest\tdecision\tconflict\tnote"]
    for i, pack in packets.items():
        text.append(f"Проект {i}\n" + pack["prompt"][len(PROMPT) :])
        for letter, name in zip("ABCD", perm[i], strict=True):
            a = answers[i, name]["answer"]
            text.append(letter + "\n" + json.dumps(a, ensure_ascii=False, indent=2))
            form.append(f"{i}\t{letter}\t\t\t\t\t\t")
    write(folder / "Пары.txt", "\n\n".join(text))
    if not (folder / "Оценки.tsv").exists():
        write(folder / "Оценки.tsv", "\n".join(form) + "\n")
    return perm


def review_scores(folder, perm, answers, packets):
    marks = {n: Counter() for n in MODELS}
    seen = set()
    lines = (folder / "Оценки.tsv").read_text().splitlines()[1:]
    for row in lines:
        i, letter, *values, conflict, _ = row.split("\t")
        if not any(values) and not conflict:
            continue
        if (
            len(values) != 4
            or any(v not in ("0", "1") for v in values)
            or i not in perm
            or letter not in list("ABCD")
            or (i, letter) in seen
        ):
            raise ValueError("Проверьте строки оценок")
        seen.add((i, letter))
        name = perm[i]["ABCD".index(letter)]
        a = answers[i, name]["answer"]
        if conflict not in (("yes", "no", "?") if a["conflicts"] else ("-",)):
            raise ValueError("Проверьте статус расхождения")
        marks[name]["n"] += 1
        marks[name]["points"] += sum(map(int, values)) + int(
            cite(sources(packets[i]), a["s"], a["quote"])
        )
        marks[name][conflict] += 1
    return marks


def report():
    version, packets = load_packets()
    refs = read(OUTPUT / "local" / (version + ".json"))
    folder = OUTPUT / "review-scores" / version
    control_prompt, control_schema, truth = control()
    cp = {"prompt": control_prompt, "schema": control_schema}
    answers = {}
    counts = {}
    controls = {}
    for name in MODELS:
        checks = Counter()
        times = []
        for i, p in packets.items():
            r = saved("cases", name, i, p)
            if r:
                answers[i, name] = r
                checks += grade(p, r["answer"], refs[i])
                times.append(r["seconds"])
        checks["time"] = round(statistics.median(times), 1) if times else "—"
        counts[name] = checks
        result = saved("controls", name, "00", cp)
        controls[name] = control_score(result["answer"], truth) if result else None
    rows = [
        "# Сравнение четырёх моделей MMA",
        "",
        "Один и тот же набор из 32 проектов. Файлы, карточки и таблица соответствия остаются локально.",
        "Вместо ИНН модели выбирают коды карточек. Результаты прежнего теста в оценки не входят.",
        "",
        "Прочерк означает отсутствие результата. Цитаты проверяются по сохранённым фрагментам.",
        "",
        "| Показатель | Qwen4 | Astra 6.3 | GigaChat 708B | GigaChat 37B |",
        "|---|---:|---:|---:|---:|",
    ]

    def table(label, func):
        rows.append(
            "| "
            + label
            + " | "
            + " | ".join(str(func(k)) for k in ("qwen", "astra", "giga708", "giga37"))
            + " |"
        )

    table("Получено ответов из 32", lambda n: counts[n]["готово"])
    for code, desc in [
        ("верно", "Контрольные пары из 32"),
        ("ложные тревоги", "Ложные тревоги из 16"),
        ("пропуски", "Пропущенные противоречия из 16"),
    ]:
        table(
            desc,
            lambda n, code=code: controls[n][code] if controls[n] is not None else "—",
        )
    complete = len(answers) == len(packets) * len(MODELS)
    if complete:
        for code, desc in [
            ("слайд с ИНН", "Явный ИНН на слайде из 2"),
            ("совпадение с MMA", "Совпадение с MMA из 20"),
            ("включая роль", "Совпадение ИНН и роли из 20"),
            ("связь", "Выбрали карточку"),
            ("назначили получателя", "Указали получателя"),
            ("ошибка роли", "Несогласованные роли"),
            ("цитата", "Дословная цитата"),
            ("источники", "Существующие ссылки на юрлицо"),
            ("ссылка на риск", "Ссылка у риска"),
            ("расхождения", "Заявленные расхождения"),
            ("пары цитат", "Две дословные цитаты из разных источников"),
            ("time", "Медиана в секундах"),
        ]:
            table(desc, lambda n, code=code: counts[n][code])
        perm = blind_files(folder, packets, answers)
        marks = review_scores(folder, perm, answers, packets)
        if all(m["n"] == 32 for m in marks.values()):
            table("Оценка выводов из 160", lambda n: marks[n]["points"])
            table("Подтверждённые расхождения", lambda n: marks[n]["yes"])
            table("Некорректные сравнения", lambda n: marks[n]["no"])
            table("Неоднозначные сравнения", lambda n: marks[n]["?"])
        else:
            rows.extend(
                ["", "Содержательная оценка появится после проверки всех 128 ответов."]
            )
    else:
        rows.extend(
            ["", "Сравнение проектов начнётся после получения всех 128 ответов."]
        )
    rows.extend(
        [
            "",
            "Совпадение с прошлой версией MMA показывает согласованность. Эталонных ИНН для всех 32 проектов нет.",
            "Наличие цитаты проверяет её текст. Значение утверждения проверяет рецензент.",
            "Контрольные примеры вымышлены. Их результаты считаются отдельно.",
            "",
            f"Версия набора `{version}`.",
        ]
    )
    write(OUTPUT / "Сравнение.md", "\n".join(rows) + "\n")
    return len(answers)
