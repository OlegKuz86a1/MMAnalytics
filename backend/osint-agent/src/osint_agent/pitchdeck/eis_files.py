"""Read selected EIS attachments. Archive members never become filesystem paths."""

import os
import re
import subprocess
import tempfile
from io import BytesIO
from pathlib import Path
from zipfile import ZipFile

import pypdfium2 as pdfium

from . import documents, ocr
from .eis_client import parse

FORMATS = {".docx", ".xlsx", ".pdf", ".doc", ".xls", ".odt"}
ARCHIVES = {".zip", ".rar", ".7z"}
SPEC = re.compile(
    r"\b(?:тз|ооз)\b|тех(?:ническ\w*|н?)?\W*задан|описание\W+(?:(?:объекта|предмета)\W+)?закуп"
    r"|спецификац|техническ\w*\W+(?:часть|требован)|ведомость\W+постав",
    re.I,
)
MAX = 8_000_000


def priority(name, description=""):
    ext = Path(name).suffix.lower()
    label = (name + " " + description).replace("_", " ")
    if ext not in FORMATS | ARCHIVES:
        return 9
    if SPEC.search(label):
        return 0
    if ext in ARCHIVES and not re.search("обоснован|расчет|расчёт|продлен", label, re.I):
        return 1
    if re.search(r"документаци[яию]|извещение|\bаукцион\b", label, re.I):
        return 2
    return 9


def tool(program, folder, *args, limit=MAX):
    root = Path(os.getenv("MMA_LOCAL_TOOLS", ""))
    if not root.is_absolute():
        raise ValueError("tool unavailable")
    binary = root / "usr/bin" / program
    env = {
        "LANG": "C.UTF-8",
        "PATH": "/usr/bin:/bin",
        "HOME": str(folder),
        "LD_LIBRARY_PATH": str(root / "usr/lib/x86_64-linux-gnu"),
        "ANTIWORDHOME": str(root / "usr/share/antiword"),
    }
    # Bound output on disk as well as parser address space and CPU. No shell or inherited keys.
    with tempfile.TemporaryFile(dir=folder) as out:
        subprocess.run(
            [
                "/usr/bin/prlimit",
                "--as=536870912",
                "--cpu=6",
                f"--fsize={limit}",
                "--",
                str(binary),
                *args,
            ],
            cwd=folder,
            env=env,
            stdin=subprocess.DEVNULL,
            stdout=out,
            stderr=subprocess.DEVNULL,
            timeout=9,
            check=True,
        )
        out.seek(0)
        return out.read(limit)


def safe(name):
    parts = name.replace("\\", "/").split("/")
    return (
        len(name) <= 350
        and not name.startswith(("/", "-", "@"))
        and not any(p in {"", ".", ".."} for p in parts)
        and not re.search(r"[\x00-\x1f:*?\[\]]", name)
    )


def members(raw, ext):
    if ext == ".zip":
        with ZipFile(BytesIO(raw)) as z:
            infos = z.infolist()
            if len(infos) > 200 or sum(i.file_size for i in infos) > 64_000_000:
                raise ValueError("archive size")
            for item in infos:
                if item.flag_bits & 1 or item.file_size > MAX or not safe(item.filename):
                    continue
                name = item.filename
                if not item.flag_bits & 2048 and not name.isascii():
                    name = name.encode("cp437").decode("cp866", errors="replace")
                if priority(name) < 9 and Path(name).suffix.lower() in FORMATS:
                    yield name, lambda item=item: z.read(item)
    else:
        with tempfile.TemporaryDirectory() as folder:
            Path(folder, "archive").write_bytes(raw)
            listing = (
                tool("bsdtar", folder, "-tf", "archive", limit=128000).decode("utf-8").splitlines()
            )
            if len(listing) > 200:
                raise ValueError("too many members")
            for name in listing:
                if safe(name) and priority(name) < 9 and Path(name).suffix.lower() in FORMATS:
                    yield (
                        name,
                        lambda name=name: tool("bsdtar", folder, "-xOf", "archive", "--", name),
                    )


def pdf_blocks(path, size):
    pdf = pdfium.PdfDocument(str(path))
    scans = 0
    try:
        for i in range(min(size, 25)):
            page = pdf[i]
            textpage = page.get_textpage()
            text = textpage.get_text_bounded()
            textpage.close()
            place = f"стр. {i + 1}"
            if len(text.strip()) < 35 and scans < 6:
                scans += 1
                buf = BytesIO()
                scale = min(3, 1900 / max(*page.get_size(), 1))
                page.render(scale=scale).to_pil().convert("RGB").save(buf, format="PNG")
                recognized = ocr.recognize(buf.getvalue())
                if len(recognized) > len(text):
                    text = recognized
                    place += " · OCR"
            page.close()
            # Preserve paragraph boundaries. Rejoin wrapped words within sentences.
            text = re.sub(r"(?<=[а-яa-z,])\r?\n(?=[а-яa-z])", " ", text)
            yield place, text
    finally:
        pdf.close()


def blocks(raw, ext):
    if ext == ".odt":
        with ZipFile(BytesIO(raw)) as z:
            if z.getinfo("content.xml").file_size > 12_000_000:
                raise ValueError("large ODT")
            root = parse(z.read("content.xml"))
            for i, n in enumerate(root.findall(".//{*}p"), 1):
                yield f"ODT · абзац {i}", "".join(n.itertext())
        return
    with tempfile.TemporaryDirectory() as folder:
        path = Path(folder) / ("spec" + ext)
        path.write_bytes(raw)
        if ext in {".doc", ".xls"}:
            if not raw.startswith(bytes.fromhex("d0cf11e0a1b11ae1")):
                return
            data = (
                tool("antiword", folder, "-m", "UTF-8.txt", "-w", "0", path.name, limit=1_000_000)
                if ext == ".doc"
                else tool("xls2csv", folder, "-d", "utf-8", path.name, limit=1_000_000)
            )
            for n, line in enumerate(data.decode("utf-8", errors="replace").splitlines(), 1):
                yield f"{ext[1:].upper()} · строка {n}", line
            return
        if ext == ".pdf":
            with documents.PDF_LOCK:
                yield from pdf_blocks(path, documents.inspect_file(path))
            return
        documents.inspect_file(path)
        for block in documents.read_office(path)[:40]:
            place, _, text = block.text.partition("\n")
            yield place, text


def passages(raw, name):
    ext = Path(name).suffix.lower()
    if ext not in FORMATS or len(raw) > MAX:
        return []
    lines = {}
    for place, block in blocks(raw, ext):
        for line in block.splitlines():
            text = " ".join(documents.clean(line).split())
            if len(text) < 12 or "@" in text or not re.search("[а-яА-Яa-zA-Z]{3}", text):
                continue
            lines.setdefault(text[:450], place[:120])
            if len(lines) >= 500:
                break
        if len(lines) >= 500:
            break
    return [[place, text] for text, place in lines.items()]


def read(raw, name, dedicated=False):
    ext = Path(name).suffix.lower()
    if ext not in ARCHIVES:
        lines = passages(raw, name)
        if not dedicated and not SPEC.search(name.replace("_", " ")):
            start = next((i for i, (_, s) in enumerate(lines) if SPEC.search(s)), None)
            if start is None:
                return [], ""
            lines = lines[start : start + 160]
        return lines, ""
    fallback = None
    for i, (member, load) in enumerate(members(raw, ext)):
        if i >= 6:
            break
        try:
            lines, _ = read(load(), member)
        except (ValueError, OSError, subprocess.SubprocessError, KeyError, RuntimeError):
            continue
        if lines:
            if priority(member) == 0:
                return lines, member
            fallback = lines, member
    return fallback or ([], "")
