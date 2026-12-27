"""One private set of original files per analysis. Text locators never cross projects."""

import hashlib
import json
import re
import tempfile
import threading
import zipfile
from pathlib import Path

import pypdfium2 as pdfium
from lxml import etree
from openpyxl import load_workbook
from openpyxl.utils import get_column_letter

from .ingest import DeckReadError, RawSlide, read_deck

PDF_LOCK = threading.RLock()
MAX_FILES = 6
MAX_BYTES = 60 * 1024**2
MAX_FILE = 25 * 1024**2
MAX_PARTS = 100
MAX_CHARS = 180000
EXTS = {".docx": "word/document.xml", ".xlsx": "xl/workbook.xml", ".pptx": "ppt/presentation.xml"}


def store(path, body):
    with tempfile.NamedTemporaryFile(
        dir=path.parent, mode="w", encoding="utf-8", delete=False
    ) as f:
        json.dump(body, f, ensure_ascii=False, allow_nan=False)
    Path(f.name).replace(path)


def load(path, fallback):
    return json.loads(path.read_text(encoding="utf-8")) if path.exists() else fallback


def clean(text):
    return re.sub(r"[\x00-\x08\x0b\x0c\x0e-\x1f]", "", str(text)).strip()


def inspect_file(path):
    if path.suffix == ".pdf":
        with path.open("rb") as stream:
            head = stream.read(5)
        if head != b"%PDF-":
            raise DeckReadError("Проверьте формат PDF.")
        pdf = pdfium.PdfDocument(str(path))
        try:
            return len(pdf)
        finally:
            pdf.close()
    with zipfile.ZipFile(path) as z:
        infos = z.infolist()
        if len(infos) > 3000 or sum(i.file_size for i in infos) > 96 * 1024**2:
            raise DeckReadError("Слишком большой объём распакованных данных Office.")
        if EXTS.get(path.suffix) not in z.namelist():
            raise DeckReadError("Расширение файла не соответствует формату Office.")
        for item in infos:
            if item.filename.lower().endswith("vbaproject.bin") or (
                item.filename.lower().endswith((".xml", ".rels"))
                and b"<!DOCTYPE" in z.read(item).replace(b"\x00", b"").upper()
            ):
                raise DeckReadError("Документы с макросами или DTD не принимаются.")
        if path.suffix == ".pptx":
            return sum(bool(re.fullmatch(r"ppt/slides/slide\d+.xml", n)) for n in z.namelist())


def blocks(rows, prefix):
    items = []
    for n, line in rows:
        while line:
            if not items or len(items[-1].text) + len(line) > 3200:
                items.append(RawSlide(len(items) + 1, f"{prefix} {n}\n"))
            items[-1].text += line[:3200] + "\n"
            line = line[3200:]
    return items


def word(path):
    with zipfile.ZipFile(path) as z:
        root = etree.fromstring(
            z.read("word/document.xml"), etree.XMLParser(resolve_entities=False, no_network=True)
        )

    def rows():
        for i, node in enumerate(root.find("{*}body"), 1):
            if node.tag.endswith("}tbl"):
                for j, row in enumerate(node.findall("{*}tr"), 1):
                    yield (
                        f"{i}, строка {j}",
                        " | ".join(" ".join(c.itertext()).strip() for c in row.findall("{*}tc")),
                    )
            else:
                text = "".join(t.text or "" for t in node.iterfind(".//{*}t")).strip()
                if text:
                    yield i, text

    return blocks(rows(), "Word · от блока")


def workbook(path):
    book = load_workbook(path, read_only=True, data_only=True, keep_links=False)
    parts = []
    count = 0
    chars = 0
    try:
        if len(book.worksheets) > 10:
            raise DeckReadError("Оставьте до 10 листов в книге Excel.")
        for sheet in book.worksheets:
            if sheet.sheet_state != "visible":
                raise DeckReadError(
                    "В книге есть скрытые листы. Подготовьте копию с нужными открытыми листами."
                )
            sheet.reset_dimensions()
            rows = []
            for n, row in enumerate(sheet.iter_rows(values_only=True), 1):
                if n > 1000 or len(row) > 100:
                    raise DeckReadError("На листе допускается до 1 000 строк и 100 столбцов.")
                cells = [
                    f"{get_column_letter(j)}={clean(x)}"
                    for j, x in enumerate(row, 1)
                    if x is not None
                ]
                count += len(cells)
                if count > 5000:
                    raise DeckReadError("В книге больше 5 000 непустых ячеек.")
                if cells:
                    chars += sum(map(len, cells))
                    if chars > MAX_CHARS:
                        raise DeckReadError("Таблица содержит больше 180 000 знаков.")
                    rows.append((n, f"{n} | " + " | ".join(cells)))
            for part in blocks(rows, f"Excel · {sheet.title} · от строки"):
                part.number = len(parts) + 1
                parts.append(part)
    finally:
        book.close()
    return parts


def read_original(path):
    with PDF_LOCK:
        return read_deck(path)


def read_office(path):
    return word(path) if path.suffix == ".docx" else workbook(path)


def locator(filename, number, text):
    if filename.lower().endswith((".xlsx", ".docx")):
        return text.split("\n", 1)[0][:110]
    return ("стр. " if filename.lower().endswith(".pdf") else "слайд ") + str(number)


def primary(repo, rec):
    path = repo.deck_path(rec["id"])
    result = rec.get("result") or {}
    return dict(
        name=rec["filename"],
        size=path.stat().st_size,
        sha=hashlib.sha256(path.read_bytes()).hexdigest(),
        pages=[
            dict(number=s["number"], text=s["text"], ocr=s.get("ocr_used", False))
            for s in result.get("slides", [])
        ],
    )


def documents(repo, rec):
    return [primary(repo, rec), *load(repo.folder(rec["id"]) / "extra.json", [])]


def check_limits(docs):
    if len(docs) > MAX_FILES or sum(d["size"] for d in docs) > MAX_BYTES:
        raise DeckReadError("В одном чате допускается до 6 файлов общим размером до 60 МБ.")
    if (
        sum(len(d["pages"]) for d in docs) > MAX_PARTS
        or sum(len(s["text"]) for d in docs for s in d["pages"]) > MAX_CHARS
    ):
        raise DeckReadError(
            "В чате допускается до 100 страниц или блоков и до 180 000 знаков. Разделите документы."
        )


def prepare(existing, files, *, allow_image_only=False):
    docs = list(existing)
    with tempfile.TemporaryDirectory() as temp:
        for name, content in files:
            try:
                path = Path(temp) / ("file" + Path(name).suffix.lower())
                sha = hashlib.sha256(content).hexdigest()
                if any(d["sha"] == sha or d["name"].casefold() == name.casefold() for d in docs):
                    raise DeckReadError(
                        "Файл или его имя уже встречается в этом чате. Новую версию переименуйте."
                    )
                path.write_bytes(content)
                with PDF_LOCK:
                    count = inspect_file(path)
                if count and count + sum(len(d["pages"]) for d in docs) > MAX_PARTS:
                    raise DeckReadError("Больше 100 страниц или блоков в чате.")
                with PDF_LOCK:
                    raw = (
                        read_office(path) if path.suffix in (".xlsx", ".docx") else read_deck(path)
                    )
                if not allow_image_only and not any(r.text.strip() for r in raw):
                    raise DeckReadError(
                        "Нет читаемого текста. Проверьте скан или сохранённые значения таблиц."
                    )
                docs.append(
                    dict(
                        name=name,
                        size=len(content),
                        sha=sha,
                        pages=[
                            dict(number=r.number, text=clean(r.text), ocr=r.ocr_used) for r in raw
                        ],
                    )
                )
                check_limits(docs)
                if not existing and len(docs) == 1:
                    main_raw = raw
            except DeckReadError as exc:
                raise DeckReadError(f"{name} — {exc}") from exc
            except Exception as exc:
                raise DeckReadError(
                    f"{name} — не удалось прочитать файл. Проверьте его формат и защиту."
                ) from exc
    return docs, None if existing else main_raw


def save_extras(folder, docs, files):
    for d, (_, data) in zip(docs[-len(files) :], files, strict=True):
        (folder / (d["sha"] + Path(d["name"]).suffix.lower())).write_bytes(data)
    store(folder / "extra.json", docs[1:])


def manifest(docs):
    return [
        dict(
            name=d["name"],
            sha=d["sha"],
            size=d["size"],
            parts=len(d["pages"]),
            empty=[p["number"] for p in d["pages"] if not p["text"].strip()],
            ocr=[p["number"] for p in d["pages"] if p["ocr"]],
        )
        for d in docs
    ]
