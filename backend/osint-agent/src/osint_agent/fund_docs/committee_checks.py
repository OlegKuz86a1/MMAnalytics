"""Text-only comparison of selected DOCX versions. No network or model calls."""

import re
from collections import defaultdict
from datetime import datetime
from difflib import SequenceMatcher
from io import BytesIO
from zipfile import ZipFile

from lxml import etree

MONTHS = "января февраля марта апреля мая июня июля августа сентября октября ноября декабря".split()
DATE = re.compile(r"\b(\d{1,2})[ .](\d{1,2}|" + "|".join(MONTHS) + r")[ .](20\d{2})\b", re.I)
TIME = re.compile(r"\b([01]?\d|2[0-3])[:.](\d\d)(?![\d.])\b")
NUMBER = re.compile(r"(?:\bИК|инвестиционного\s+комитета|заседани[ея])\s*№\s*(\d+)\b", re.I)
MONEY = re.compile(
    r"(?<![\d.,])(?:\d{1,3}(?: \d{3}){1,5}|\d{1,16})"
    r"(?=\s*(?:\([^)]{1,185}\)\s*)?(?:руб(?:л\w*|\.)?(?!\w)|₽))",
    re.I,
)
ROLES = dict(
    notice="Уведомление",
    ballot="Бюллетень",
    minutes="Проект протокола",
    contract="Договор",
    memo="Записка",
    mail="Письмо",
    shift="Перенос",
    other="Материал",
)
CORE = {"notice", "minutes", "ballot", "mail", "shift"}


def read_docx(blob):
    with ZipFile(BytesIO(blob)) as z:
        if sum(x.file_size for x in z.infolist()) > 96 * 1024**2:
            raise ValueError("Большой файл")
        root = etree.fromstring(
            z.read("word/document.xml"), etree.XMLParser(resolve_entities=False, no_network=True)
        )
        edits = (
            any(root.find(f".//{{*}}{t}") is not None for t in ("ins", "del", "moveTo", "moveFrom"))
            or "word/comments.xml" in z.namelist()
        )
    lines = []
    size = 0
    for p in root.iterfind(".//{*}p"):
        line = " ".join("".join(t.text or "" for t in p.iterfind(".//{*}t")).split())
        if line:
            size += len(line)
            if size > 1000000 or len(lines) >= 6000:
                raise ValueError("Слишком большой текст")
            lines.append(line)
    if not lines:
        raise ValueError("Пустой документ")
    return lines, edits


def deadline(line):
    if not re.search("бюллетен|при[её]м.*голос|срок.*голос|окончани.*голос|голос.*до ", line, re.I):
        return None
    clock = TIME.search(line)
    dates = list(DATE.finditer(line))
    if not clock or not dates:
        return None
    day, month, year = dates[-1].groups()
    m = int(month) if month.isdigit() else MONTHS.index(month.lower()) + 1
    try:
        return datetime(int(year), m, int(day), int(clock[1]), int(clock[2])).isoformat(
            timespec="minutes"
        )
    except ValueError:
        return None


def normalize(text):
    return re.sub(r"^\d+[.)]\s*", "", text.strip()).rstrip(" .;").casefold().replace("ё", "е")


def extract(lines):
    out = {"numbers": [], "deadlines": [], "agenda": []}
    for i, line in enumerate(lines):
        if i < 32 and (m := NUMBER.search(line)):
            if not any(n["value"] == m[1] for n in out["numbers"]):
                out["numbers"].append(dict(value=m[1], at=i + 1))
        if dt := deadline(line):
            out["deadlines"].append(dict(value=dt, at=i + 1))
        if not out["agenda"] and i < 48 and re.search(r"повестк.*дня.*:$", line, re.I):
            for j, text in enumerate(lines[i + 1 : i + 21], i + 2):
                if not re.match(r"^(?:\d+[.)]\s*)?(?:О |Об |Обо |[А-ЯЁ].*?;[ ]*$|\d+[.)] )", text):
                    break
                out["agenda"].append(dict(value=text[:1600], at=j))
    return out


def amounts(txt):
    return {m.group().replace(" ", "") for m in MONEY.finditer(txt)}


def snippet(text, start):
    a = max(0, start - 105)
    return ("…" if a else "") + text[a : start + 200] + ("…" if len(text) > start + 200 else "")


def differences(before, after):
    matcher = SequenceMatcher(None, before, after, autojunk=False)
    for op, a, b, c, d in matcher.get_opcodes():
        if op == "equal":
            continue
        for offset in range(max(b - a, d - c)):
            x = before[a + offset] if a + offset < b else ""
            y = after[c + offset] if c + offset < d else ""
            i = next((k for k, (p, q) in enumerate(zip(x, y)) if p != q), min(len(x), len(y)))
            tags = []
            old, new = amounts(x), amounts(y)
            if old != new:
                tags.append("Сумма")
            if len(re.findall(r"\bне\b", x, re.I)) != len(re.findall(r"\bне\b", y, re.I)):
                tags.append("Отрицание")
            if NUMBER.findall(x) != NUMBER.findall(y):
                tags.append("Номер")
            if DATE.findall(x) != DATE.findall(y):
                tags.append("Дата")
            yield dict(
                old_at=a + offset + 1 if x else None,
                new_at=c + offset + 1 if y else None,
                old=snippet(x, i),
                new=snippet(y, i),
                tags=tags or ["Добавлено" if not x else "Удалено" if not y else "Текст"],
                removed=sorted(old - new)[:10],
                added=sorted(new - old)[:10],
            )


def compare(previous, current, texts):
    changes = []
    hints = []
    for role, label in ROLES.items():
        old = [f for f in previous if f["role"] == role]
        new = [f for f in current if f["role"] == role]
        left = [f for f in old if f["id"] not in {g["id"] for g in new}]
        right = [f for f in new if f["id"] not in {g["id"] for g in old}]
        if not left and not right:
            continue
        pair = len(left) == len(right) == 1 and len(old) == len(new) == 1 and role != "other"
        if not pair:
            for files, action in [(left, "Исключён"), (right, "Добавлен")]:
                for f in files:
                    changes.append(dict(action=action, role=label, single=f["id"]))
            if left and right:
                hints.append(
                    "Для группы «" + label + "» нет однозначной пары. Сопоставьте файлы вручную."
                )
            continue
        x, y = left[0]["id"], right[0]["id"]
        if x not in texts or y not in texts:
            hints.append("Сравнение недоступно для пары «" + label + "».")
            continue
        items = list(differences(texts[x], texts[y]))
        items.sort(key=lambda i: i["tags"][0] in ("Добавлено", "Удалено", "Текст"))
        for item in items[:25]:
            item["check"] = []
            for value in item["removed"]:
                for f in current:
                    if f["id"] == y:
                        continue
                    for idx, t in enumerate(texts.get(f["id"], []), 1):
                        if value in amounts(t):
                            item["check"].append(dict(id=f["id"], at=idx, value=value))
                            break
        changes.append(
            dict(
                action="Сопоставлены",
                role=label,
                before=x,
                after=y,
                count=len(items),
                items=items[:25],
            )
        )
    return changes, hints


def review(data, files, previous, blobs):
    texts = {}
    notes = []
    conflicts = []
    evidence = {}
    for f in [*files, *previous]:
        uid = f["id"]
        if uid in texts:
            continue
        if not f["name"].lower().endswith(".docx"):
            notes.append(f["name"] + " — только в описи. Автосверка доступна для Word.")
            continue
        try:
            texts[uid], edits = read_docx(blobs[uid])
        except Exception:
            notes.append(f["name"] + " — не удалось разобрать текст.")
            continue
        if edits:
            notes.append(f["name"] + " — есть правки или комментарии. Проверьте оригинал.")
    dates = defaultdict(list)
    agenda = data["agenda"]
    for f in sorted(files, key=lambda x: x["role"] != "notice"):
        uid = f["id"]
        if f["role"] not in CORE or uid not in texts:
            continue
        ev = extract(texts[uid])
        evidence[uid] = ev
        if not ev["numbers"]:
            notes.append(f["name"] + " — номер в тексте не найден.")
        for n in ev["numbers"]:
            if n["value"] != data["number"]:
                conflicts.append(
                    f"{f['name']}, абзац {n['at']}. "
                    f"В тексте № {n['value']}, в карточке № {data['number']}."
                )
        for d in ev["deadlines"]:
            dates[d["value"]].append(uid)
        lines = [a["value"] for a in ev["agenda"]]
        if not agenda and lines:
            agenda = lines
        elif lines and list(map(normalize, lines)) != list(map(normalize, agenda)):
            conflicts.append(f["name"] + " — повестка отличается от выбранной. Сверьте вопросы.")
    selected = data["deadline"]
    if not selected and len(dates) == 1:
        selected = next(iter(dates))
    if len(dates) > 1 or (selected and dates and selected not in dates):
        conflicts.append(
            "Сроки приёма голосов расходятся. Уточните действующий срок и состав материалов."
        )
    if not selected:
        notes.append("Укажите подтверждённый срок с часовым поясом.")
    if not agenda:
        notes.append("Подтвердите повестку заседания.")
    if not evidence:
        notes.append("Для сверки добавьте уведомление, бюллетень, письмо или протокол Word.")
    changes, extra = compare(previous, files, texts) if previous else ([], [])
    return dict(
        agenda=agenda,
        deadline=selected,
        evidence=evidence,
        conflicts=conflicts,
        notes=list(dict.fromkeys(notes + extra)),
        changes=changes,
    )
