"""Form vocabulary and local, evidence-only selection. Never use a template as a source."""

import re
from decimal import Decimal
from hashlib import sha256
from pathlib import Path

from ..pitchdeck import documents, ocr
from . import form_answers, form_excel, quarter

CACHE_SCHEMA = 3

# Only exact names and explicit aliases are equivalent. Do not equate sales forecasts and actuals.
LABELS = {
    "project": "Название проекта|Наименование проекта|Проект|Компания|"
    "Название компании|Наименование компании|Название актива",
    "stage": "Стадия проекта|Стадия|Этап проекта",
    "goal": "Цель модели|Цель финансовой модели|Цель оценки|Назначение модели|"
    "Цель построения модели",
    "updated": "Дата обновления модели|Дата последнего обновления модели|Дата обновления|"
    "Модель обновлена|Дата актуализации модели",
    "version": "Версия документа|Дата создания, версия",
    "partner": "Якорный научный партнер|Научный партнер",
    "problem": "Решаемая проблема|Проблема|Потребности клиентов",
    "product": "Продукт|Описание продукта|Описание инновационного продукта",
    "technology": "Технология|Описание технологии|Предлагаемое решение|Технологическое решение",
    "market": "Целевой рынок|Рынок|Описание целевого сегмента",
    "partners": "Контрагенты и смежники|Партнеры проекта|Ключевые партнеры",
    "competition": "Конкуренты|Конкуренция",
    "comparison": "Сравнение с конкурентами|Сравнительный анализ",
    "risk": "Риски технологии / проекта|Риски проекта|Риски",
    "team": "Команда проекта|Команда",
    "business": "Бизнес-модель|Бизнес модель|Модель продаж",
    "tests": "Пройденные испытания|Испытания|Результаты испытаний",
    "assets": "Существенные активы|Активы проекта",
    "ip": "Интеллектуальная собственность|Права на результаты разработок",
    "focus": "Соответствие проекта инвестиционному фокусу фонда|Соответствие фокусу фонда",
    "science": "Научная обоснованность и технологическая реализуемость|Научная обоснованность",
    "techrisk": "Оценка научно-технологических рисков по проекту|Технологические риски",
    "questions": "Потенциальные риски, требующие дополнительного анализа|Дополнительные риски",
    "innovation": "Инновационность проекта|Инновационность",
    "comments": "Дополнительные комментарии эксперта|Дополнительные комментарии",
    "tax": "Ставка налога на прибыль|Налог на прибыль, %",
    "period": "Период|Отчетный период|Квартал",
    "plan": "План выручки|Выручка план|План",
    "actual": "Факт выручки|Выручка факт|Фактическая выручка|Выручка|Факт",
    "note": "Комментарий|Пояснение",
    "inn": "ИНН|ИНН компании",
    "staff": "Текущая штатная численность|Численность команды|Численность сотрудников",
    "revenue": "Факт и план продаж|Продажи по годам",
    "gross_profit": "Валовая прибыль",
    "net_profit": "Чистая прибыль",
    "ebitda": "EBITDA",
    "funding": "Запрашиваемые инвестиции|Сумма инвестиций|Объем инвестиций",
}


def trim(s):
    return re.sub(r"^\s*\d+[.)]\s*(?:[а-яa-z][.)]\s*)?", "", s.strip(), flags=re.I).strip(" .:\t\n")


def norm(s):
    return " ".join(re.findall(r"[a-zа-я0-9]+", s.lower().replace("ё", "е")))


ALIASES = {norm(v): k for k, variants in LABELS.items() for v in [k, *variants.split("|")]}


def key(label):
    label = trim(label)
    name = norm(label)
    if name.startswith("название компании актива для"):
        return "project"
    if name.startswith("краткое описание цели модели"):
        return "goal"
    if name.startswith("якорный научный партнер"):
        return "partner"
    if name.startswith("описание инновационного продукта"):
        return "product"
    if name.startswith("описание технологии "):
        return "technology"
    return ALIASES.get(name, name)


def human(k, fallback):
    return LABELS[k].split("|")[0] if k in LABELS else trim(fallback)[:175]


def kind(k):
    if k in ("actual", "plan", "funding", "gross_profit", "net_profit", "ebitda"):
        return "rub"
    if k == "tax":
        return "percent"
    if k == "staff":
        return "number"
    return "text"


def numeric(raw, typ):
    if typ == "text":
        return raw.strip()
    if typ == "rub":
        m = re.fullmatch(rf"({quarter.AMOUNT})\s*{quarter.UNIT}\.?", raw.strip(), re.I)
        if m:
            return quarter.amount(m[1], m[2])
    if typ == "percent":
        raw = raw.strip().removesuffix("%").strip()
    if not re.fullmatch(quarter.AMOUNT, raw) or len(raw) > 24:
        raise ValueError("Проверьте число и единицу измерения.")
    n = Decimal("".join(raw.split()).replace(",", "."))
    if abs(n) >= 10**13 or len(n.normalize().as_tuple().digits) > 15:
        raise ValueError("Значение выходит за пределы точности Excel.")
    return format(n, "f")


def facts(file, doc, project):
    """Only labelled text, adjacent table values and labelled quarterly rows."""
    warnings = []
    found = []
    owners = set()
    periods = set()
    headers = {}
    pending = None

    grids = {}

    def add(label, value, at, quote, **meta):
        k = key(label)
        value = value.strip()
        if not k or not value or len(value) > 4000 or len(label) > 260:
            return
        if k == "project":
            owners.add(norm(value))
        if k == "period":
            periods.add(norm(value))
        uid = sha256(repr((file["id"], k, value, at)).encode()).hexdigest()[:24]
        found.append(
            dict(
                id=uid,
                key=k,
                **meta,
                raw=value,
                place=at,
                file_id=file["id"],
                quote=quote[:600],
                page=n if at.startswith("Страница ") else None,
            )
        )

    if file.get("analysis"):
        rows = (
            ("Страница", p["number"], [line.strip()])
            for p in doc["pages"]
            for line in p["text"].splitlines()
        )
    else:
        rows = quarter.rows(file, doc, warnings)
    office = not file.get("analysis") and file["name"].lower().endswith((".docx", ".xlsx"))
    snippets = []
    if not file.get("analysis") and file["name"].lower().endswith(".docx"):
        grids = form_excel.word_tables(file["data"])
    for section, n, cells in rows:
        filled = [(i, c) for i, c in enumerate(cells) if c]
        if not filled:
            continue
        excel = file["name"].lower().endswith(".xlsx") and not file.get("analysis")

        def loc(idx):
            if excel:
                return f"{section} · {quarter.get_column_letter(idx + 1)}{n}"
            return f"{section} {n}"

        quote = " | ".join(c for _, c in filled)
        if office:
            snippets.extend(form_answers.split_text(quote, loc(filled[0][0]), n))
        if excel or section in grids:
            grid = grids.setdefault(section, form_excel.Grid())
            metrics = grid.scan(filled)
            if metrics:
                for i, name, raw, stamp, year in metrics:
                    place = loc(i)
                    if not excel:
                        place += f", столбец {i + 1}"
                    if stamp:
                        place += " · " + stamp
                    citation = " | ".join(x for x in (filled[0][1], stamp, raw) if x)
                    add(
                        name,
                        raw,
                        place,
                        citation,
                        year=year,
                        period_label=stamp,
                        scenario=form_excel.scenario(stamp),
                    )
                if len(found) > 1500:
                    raise ValueError("Слишком много строк. Выберите более короткий источник.")
                pending = None
                continue
        cols = [norm(c) for c in cells]
        if "показатель" in cols and ("план" in cols or "факт" in cols):
            headers[section] = {v: i for i, v in enumerate(cols) if v}
            continue
        header = headers.get(section)
        if (
            header
            and len(cells) > max(header.values())
            and cols[header["показатель"]] in ("выручка", "выручка за квартал")
        ):
            units = next(
                (cells[i] for k, i in header.items() if k in ("единица", "ед", "ед изм")), ""
            )
            for tag in ("план", "факт"):
                if tag in header and cells[header[tag]] and units:
                    add(tag, cells[header[tag]] + " " + units, loc(header[tag]), quote)
        elif len(filled) == 2:
            add(filled[0][1], filled[1][1], loc(filled[1][0]), quote)
        elif len(filled) == 1:
            i, line = filled[0]
            m = re.fullmatch(r"([^:\n]{1,250}?)(?:\s*:\s*|\s+[—–]\s+)(.+)", line, re.S)
            if m:
                add(m[1], m[2], loc(i), quote)
                pending = None
            elif m := quarter.LINE.fullmatch(line):
                add(
                    "план" if "план" in (m[1] or m[2] or "").lower() else "факт",
                    m[3] + " " + (m[4] or "") + " руб.",
                    loc(i),
                    quote,
                )
                pending = None
            elif key(line) in LABELS or line.endswith(":"):
                pending = (line, section)
            elif pending and pending[1] == section:
                add(pending[0], line, loc(i), pending[0] + " " + line)
                pending = None
        if len(found) > 1500:
            raise ValueError("Слишком много строк. Выберите более короткий источник.")
    if owners and owners != {norm(project)}:
        raise ValueError("Название проекта в источнике отличается от сделки.")
    if len(periods) > 1:
        raise ValueError("В источнике несколько периодов. Выберите один.")
    if not owners:
        warnings.append("Проект в источнике не указан. Сверьте принадлежность данных.")
    return dict(
        schema=CACHE_SCHEMA,
        items=found,
        fragments=snippets if office else form_answers.fragments(doc),
        warnings=warnings,
        period=next(iter(periods), ""),
        owner=bool(owners),
        parts=len(doc["pages"]),
        chars=sum(len(p["text"]) for p in doc["pages"]),
    )


def large_workbook(ref, project):
    """Only labelled values, with analyst review. Do not feed whole worksheets to the LLM."""
    from tempfile import TemporaryDirectory

    from openpyxl import load_workbook

    with TemporaryDirectory() as tmp:
        path = Path(tmp) / "source.xlsx"
        path.write_bytes(ref["data"])
        documents.inspect_file(path)
        book = load_workbook(path, read_only=True, data_only=True, keep_links=False)
        try:
            if len(book.worksheets) <= 10:
                return None
            visible = [ws for ws in book if ws.sheet_state == "visible"]
            if len(visible) > 50:
                raise ValueError("Для подбора данных оставьте до 50 открытых листов.")
            warnings = [
                "В большой книге проверены подписанные значения в A1:BL200 открытых листов. "
                "Сверьте период и значения перед выпуском."
            ]
            items = []
            for ws in visible:
                grid = form_excel.Grid()
                pending = []
                foreign = False
                for row in ws.iter_rows(max_row=200, max_col=64):
                    cells = [c for c in row if c.value is not None and c.data_type != "e"]
                    if not cells or not isinstance(cells[0].value, str):
                        continue
                    label = cells[0].value.strip()
                    k = key(label)
                    named = re.fullmatch(
                        r'(?:проект|компания)\s*[:№]?\s*["«]([^"»]+)["»]', label, re.I
                    )
                    owner = (
                        named[1]
                        if named
                        else (str(cells[1].value) if k == "project" and len(cells) == 2 else "")
                    )
                    if owner and norm(owner) != norm(project):
                        warnings.append(
                            f"Лист «{ws.title}» пропущен. Название проекта отличается от карточки."
                        )
                        foreign = True
                        break
                    indexed = [(c.column, form_excel.display(c)) for c in cells]
                    for col, name, raw, stamp, year in grid.scan(indexed):
                        if not raw or len(raw) > 600 or len(label) > 260:
                            continue
                        address = quarter.get_column_letter(col) + str(cells[0].row)
                        at = f"{ws.title} · {address}" + (f" · {stamp}" if stamp else "")
                        uid = sha256(repr((ref["id"], name, raw, at)).encode()).hexdigest()[:24]
                        pending.append(
                            dict(
                                id=uid,
                                key=name,
                                raw=raw,
                                place=at,
                                file_id=ref["id"],
                                quote=" | ".join(x for x in (label, stamp, raw) if x),
                                page=None,
                                period_label=stamp,
                                year=year,
                                scenario=form_excel.scenario(stamp),
                            )
                        )
                        if len(items) + len(pending) > 1500:
                            raise ValueError(
                                "В книге слишком много значений. Выберите нужные листы."
                            )
                if not foreign:
                    items.extend(pending)
            if not items:
                raise ValueError(
                    "В открытых листах не нашлись подписанные поля. "
                    "Для расчётов выберите «Сверить показатели»."
                )
            return dict(
                schema=CACHE_SCHEMA,
                items=items,
                fragments=[],
                warnings=warnings,
                period="",
                owner=False,
                parts=len(visible),
                chars=sum(len(i["quote"]) for i in items),
            )
        finally:
            book.close()


def collect(ref, project, *, vision=False):
    if ref.get("analysis"):
        doc = ref["analysis"]
    else:
        if ref["name"].lower().endswith(".xlsx"):
            try:
                record = large_workbook(ref, project)
            except (ValueError, documents.DeckReadError):
                raise
            except Exception as exc:
                raise ValueError("Не удалось прочитать книгу Excel.") from exc
            if record is not None:
                return record
        docs, raw = documents.prepare([], [(ref["name"], ref["data"])], allow_image_only=vision)
        if not any(page["text"].strip() for page in docs[0]["pages"]):
            from .form_vision import targets

            if not targets(ref["data"], ref["name"]):
                raise ValueError("Нет читаемого текста или подходящих изображений.")
        doc = docs[0]
        # An office scan can have several columns, headings and text boxes.
        for page, slide in zip(doc["pages"], raw, strict=True):
            if page.get("ocr") and slide.image_png:
                alternative = documents.clean(ocr.recognize(slide.image_png, layout=3))

                def score(text):
                    return len(set(re.findall(r"[а-яёa-z]{4,}", text.lower())))

                if score(alternative) > score(page["text"]):
                    page["text"] = alternative
        documents.check_limits(docs)
    record = facts(ref, doc, project)
    if any(p.get("ocr") for p in doc["pages"]):
        record["warnings"].append("В тексте со скана возможны ошибки. Сверьте его с оригиналом.")
    return record


def _sales_rows(items, target):
    """Use only dated, labelled cells from a single row. Never infer turnover from company age."""
    rows = {}
    for item in items:
        if not item.get("year") or (target and item["year"] != target):
            continue
        if (item["key"], item.get("scenario")) not in {("actual", "факт"), ("plan", "план")}:
            continue
        match = re.fullmatch(r"(.+?, строка \d+), столбец (\d+) · .+", item["place"])
        if not match:
            continue
        try:
            numeric(item["raw"], "rub")
        except ValueError:
            continue
        rows.setdefault(match[1], []).append((match[2], item))
    for place, entries in rows.items():
        labels = [(e["year"], e["scenario"]) for _, e in entries]
        if len(set(labels)) != len(labels) or len(labels) > 18:
            continue
        value = (
            ". ".join(f"{e['year']} ({e['scenario']}) — {e['raw']}".rstrip(".") for _, e in entries)
            + "."
        )
        yield dict(
            id=sha256(repr([e["id"] for _, e in entries]).encode()).hexdigest()[:24],
            file_id=entries[0][1]["file_id"],
            page=None,
            value=value,
            check=True,
            series=True,
            quote="\n".join(e["quote"] for _, e in entries),
            place=place + ", столбцы " + ", ".join(i for i, _ in entries),
        )


def candidates(field, files, records, project, *, year=None):
    if field["key"] == "project":
        return [
            dict(id="deal", value=project, place="Карточка сделки", quote=project, file_id=None)
        ]
    choices = {}
    for file in files:
        if field["source"] != "any" and field["source"] != Path(file["name"]).suffix.lower().strip(
            "."
        ):
            continue
        record = records[file["id"]]
        if (
            field["key"] == "revenue"
            and field["kind"] == "text"
            and file["name"].lower().endswith(".docx")
        ):
            for option in _sales_rows(record["items"], year):
                choices[option["id"]] = option
        for item in record["items"]:
            if field["key"] == "revenue" and field["kind"] == "text":
                # A period-less headline or a total without a year does not belong in this field.
                if not re.search(r"\b(?:19|20)\d{2}\b", item["raw"]) or not re.search(
                    r"\b(?:факт|план|прогноз)\b", item["raw"], re.I
                ):
                    continue
            if item["key"] != field["key"]:
                continue
            if field.get("scenario") and field["scenario"] != item.get("scenario"):
                continue
            target = field.get("year") or year
            if target and item.get("period_label") and item.get("year") != target:
                continue
            if field.get("year") and item.get("year") != target:
                continue
            if field["kind"] == "percent" and "%" not in item["raw"]:
                continue
            if field["kind"] == "rub" and not re.search(r"руб|₽|rub", item["raw"], re.I):
                continue
            try:
                value = numeric(item["raw"], field["kind"])
            except ValueError:
                continue
            choices[item["id"]] = dict(
                item,
                value=value,
                check=not record["owner"]
                or bool(item.get("period_label") and not target)
                or bool(target and field["kind"] in {"rub", "percent"} and not item.get("year"))
                or ("скана" in item["place"] or any("скана" in w for w in record["warnings"])),
            )
    return list(choices.values())
