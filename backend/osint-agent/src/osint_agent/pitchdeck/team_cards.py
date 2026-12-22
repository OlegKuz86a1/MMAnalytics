"""Reconstruct short name/role captions in a gallery without joining neighbouring people."""

import re

from .intro import name_key
from .layout import _lines
from .team_profiles import HEADER, ROLE

NAME = re.compile(r"^[А-ЯЁ][а-яё-]{1,34}(?:\s+[А-ЯЁ][а-яё-]{1,34}){1,2}$")
HOLDER = re.compile(
    r"мажоритарн\w* акционер|контролирующ\w* акционер|владелец контрольного пакета", re.I
)
CHIEF = re.compile(r"генеральн\w* директор|гендиректор|\bCEO\b", re.I)


def clusters(line):
    groups = []
    for word in line:
        if not groups or word["x0"] - groups[-1][-1]["x1"] > 15:
            groups.append([])
        groups[-1].append(word)
    for group in groups:
        text = " ".join(x["text"] for x in group)
        yield (
            (group[0]["x0"] + group[-1]["x1"]) / 2,
            re.sub(r"(?<=[а-яё])(?=[А-ЯЁ][а-яё])", " ", text),
        )


def cards(words, width):
    lines = _lines(words)
    for upper, lower in zip(lines, lines[1:]):
        if not -3 <= lower[0]["top"] - upper[0]["bottom"] < 14:
            continue
        names = list(clusters(upper))
        roles = list(clusters(lower))
        if not 2 <= len(names) <= 7 or len(names) != len(roles):
            continue
        if any(b[0] - a[0] < width * 0.09 for a, b in zip(names, names[1:])):
            continue
        pairs = []
        for (center, heading), (middle, job) in zip(names, roles, strict=True):
            if abs(center - middle) > width * 0.033:
                break
            pair = heading.split()
            if len(pair) == 3 and not re.search(r"(?:вич|вна|ична|ич),?$", pair[-1]):
                job = pair.pop() + " " + job
            name = " ".join(pair).strip(" ,")
            if (
                not NAME.fullmatch(name)
                or ROLE.search(name)
                or not (ROLE.search(job) or HOLDER.search(job))
                or len(job) > 60
            ):
                break
            pairs.append((name, job))
        if len(pairs) == len(names):
            yield from pairs


def read(path, doc):
    import pdfplumber

    if not path.is_file() or path.suffix.lower() != ".pdf":
        return []
    pages = [
        p["number"]
        for p in doc["pages"][:100]
        if HEADER.search(p["text"][:150]) and not p.get("ocr")
    ]
    if not pages:
        return []
    out = []
    with pdfplumber.open(str(path), pages=pages[:5]) as deck:
        for page in deck.pages:
            if len(page.chars) > 12000 or page.rotation:
                continue
            entries = list(cards(page.extract_words(), page.width))
            if len({n for n, _ in entries}) != len(entries):
                continue
            n = page.page_number
            for name, role in entries:
                out.append(
                    dict(
                        name=name,
                        role=role,
                        source=dict(
                            file=doc["name"], part=n, place=f"Слайд {n}", quote=f"{name} · {role}"
                        ),
                    )
                )
    return out


def misattributed(text, entries):
    """Do not promote adjacent labels in extracted text to ownership of equity."""
    for phrase in (HOLDER, CHIEF):
        correct = [x["name"] for x in entries if phrase.search(x["role"])]
        if len(correct) != 1:
            continue
        for sentence in re.split(r"[.;\n]", text):
            if not phrase.search(sentence):
                continue
            snippet = " " + name_key(sentence) + " "
            mentions = {x["name"] for x in entries if " " + name_key(x["name"]) + " " in snippet}
            if len(mentions) == 1 and correct[0] not in mentions:
                return True
    return False


def roster(entries, year):
    when = f" в {year} году" if year else " на дату презентации"
    lines = [x["name"] + " — " + x["role"].lower() + "." for x in entries]
    if any(HOLDER.search(x["role"]) for x in entries):
        lines.append("Для оценки долей нужна актуальная структура владения.")
    return dict(
        title="Состав команды" + when + " по данным проекта",
        text=" ".join(lines),
        sources=[x["source"] for x in entries],
    )
