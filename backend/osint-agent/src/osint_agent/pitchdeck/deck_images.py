"""Extract visible, embedded text offline. Keep OCR separate from the primary text."""

import hashlib
import io
import os
import re
import time

from . import documents, ocr

RULE = 2
WEB = re.compile(
    r"(?<![\w.-])(?:www\.)?([a-z0-9][a-z0-9-]{2,45}\.(?:ru|com|net|org|io|ai|tech|co|pro|рф))(?![\w-])",
    re.I,
)


def png(pic):
    stream = io.BytesIO()
    pic.save(stream, format="PNG")
    return stream.getvalue()


def blocks(path, stop):
    """Render the visible crop, not hidden PDF layers or off-page images."""
    import pypdfium2 as pdf
    from PIL import Image

    seen = set()
    with documents.PDF_LOCK, pdf.PdfDocument(path) as book:
        for index in range(min(100, len(book))):
            if time.monotonic() > stop:
                break
            page = book[index]
            try:
                w, h = page.get_size()
                if min(w, h) < 20 or page.get_rotation():
                    continue
                boxes = []
                for item in page.get_objects(filter=[3], max_depth=3):
                    a, b, c, d = item.get_bounds()
                    a, b, c, d = max(0, a), max(0, b), min(w, c), min(h, d)
                    if c - a >= w * 0.20 and d - b >= h * 0.085:
                        boxes.append((a, b, c, d))
                    if len(boxes) >= 16:
                        break
                for a, b, c, d in sorted(
                    boxes, key=lambda box: -(box[2] - box[0]) * (box[3] - box[1])
                )[:5]:
                    scale = min(3, 2050 / max(w, h))
                    bitmap = page.render(scale=scale, crop=(a, b, w - c, h - d))
                    try:
                        pic = bitmap.to_pil().convert("RGB").copy()
                    finally:
                        bitmap.close()
                    if min(pic.size) < 52:
                        continue
                    digest = hashlib.sha256(
                        pic.resize((48, 32), Image.Resampling.BILINEAR).tobytes()
                    ).digest()
                    if digest in seen:
                        continue
                    seen.add(digest)
                    yield index + 1, pic
            finally:
                page.close()


def extract(path, seconds=100):
    from PIL import ImageOps

    stop = time.monotonic() + seconds
    results = {}
    for n, pic in blocks(path, stop):
        if time.monotonic() > stop:
            break
        gray = ImageOps.grayscale(pic)
        area = gray.width * gray.height
        light = sum(gray.histogram()[220:]) / area
        row = results.setdefault(str(n), dict(text=[], domains=[]))
        texts = []
        if n == 1 or light > 0.39:
            texts.append(ocr.recognize(png(gray), layout=6))
        if light < 0.55 and gray.width >= 480 and time.monotonic() < stop:
            # Fine white type on photos frequently disappears in full-slide OCR.
            footer = gray.crop((0, int(gray.height * 0.79), gray.width, gray.height))
            binary = footer.point(lambda p: 0 if p >= 182 else 255)
            ink = binary.histogram()[0] / (binary.width * binary.height)
            if 0.0006 < ink < 0.22:
                if binary.width < 1550:
                    binary = binary.resize((binary.width * 2, binary.height * 2))
                texts.append(ocr.recognize(png(binary), english=True, layout=6))
        for text in texts:
            row["domains"].extend(m[1].lower() for m in WEB.finditer(text))
            if text and (light > 0.39 or n == 1) and len(row["text"]) < 3:
                row["text"].append(text[:3000])
    return {k: x for k, x in results.items() if any(x.values())}


def read(folder):
    path = folder / "deck.pdf"
    if not os.getenv("MMA_LOCAL_TOOLS") or not path.is_file():
        return {}
    with path.open("rb") as stream:
        if stream.read(5) != b"%PDF-":
            return {}
    stamp = hashlib.sha256(path.read_bytes()).hexdigest()
    dest = folder / "image-text.json"
    saved = documents.load(dest, {})
    if saved.get("version") == RULE and saved.get("sha") == stamp:
        return saved["pages"]
    pages = extract(str(path))
    if pages:
        documents.store(dest, dict(sha=stamp, version=RULE, pages=pages))
    return pages
