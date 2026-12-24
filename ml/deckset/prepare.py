"""Private, offline pilot. The only document input is the directory selected by its owner."""

import argparse
import hashlib
import json
import os
import subprocess
from collections import Counter
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path

import pypdfium2 as pdfium
from lxml import etree


def save(path, data):
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
    tmp.replace(path)


def sha(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def read(path):
    return json.loads(path.read_text(encoding="utf-8"))


def register(src, out, old):
    groups = {}
    ignored = Counter()
    for path in sorted(src.rglob("*")):
        if path.is_symlink() or not path.is_file() or path.name.startswith((".", "~")):
            continue
        if path.suffix.lower() not in (".pdf", ".pptx"):
            ignored[path.suffix.lower()] += 1
            continue
        key = sha(path)
        groups.setdefault(key, []).append(str(path.relative_to(src)))
    if not groups:
        raise ValueError("Нет PDF или PPTX")
    buckets = {k: "regression" for k in groups if k in old}
    fresh = sorted(set(groups) - set(old))
    n = round(len(fresh) * 0.2)
    for k in fresh:
        buckets[k] = "validation" if k in fresh[:n] else "train"
    rows = [
        {
            "id": k[:16],
            "sha256": k,
            "files": paths,
            "split": buckets[k],
            "group": k[:16],
            "export_allowed": False,
        }
        for k, paths in groups.items()
    ]
    if len({r["id"] for r in rows}) != len(rows):
        raise ValueError("Идентификаторы повторяются")
    print(
        "files",
        sum(map(len, groups.values())),
        "unique",
        len(rows),
        "split",
        Counter(buckets.values()),
        "other",
        ignored,
    )
    dest = out / "manifest.json"
    if dest.exists():
        existing = read(dest)
        if [(i["sha256"], i["files"]) for i in rows] != [
            (i["sha256"], i["files"]) for i in existing
        ]:
            raise ValueError("Состав изменился. Выберите новый каталог для версии.")
        return existing
    save(dest, rows)
    return rows


def rect(x1, y1, x2, y2, w, h):
    return [
        max(0, min(1000, round(v * 1000 / d)))
        for v, d in [(x1, w), (y1, h), (x2, w), (y2, h)]
    ]


def native(path):
    xml = subprocess.run(
        ["/usr/bin/pdftotext", "-bbox-layout", "-enc", "UTF-8", str(path), "-"],
        check=True,
        timeout=80,
        capture_output=True,
    ).stdout
    root = etree.fromstring(
        xml, etree.XMLParser(recover=True, no_network=True, resolve_entities=False)
    )
    result = []
    for page in root.findall(".//{*}page"):
        w, h = float(page.get("width")), float(page.get("height"))
        words = []
        for i, line in enumerate(page.findall(".//{*}line")):
            for t in line.findall("{*}word"):
                word = " ".join((t.text or "").split())
                if word:
                    words.append(
                        [
                            word,
                            rect(
                                *(
                                    float(t.get(k))
                                    for k in ["xMin", "yMin", "xMax", "yMax"]
                                ),
                                w,
                                h,
                            ),
                            i,
                        ]
                    )
        result.append(words)
    return result


def tess(image, tools, width, height):
    binary = tools / "usr/bin/tesseract"
    if not binary.exists():
        return [], "unavailable"
    root = next((tools / "usr/share/tesseract-ocr").glob("*/tessdata"))
    env = {
        "PATH": "/usr/bin:/bin",
        "OMP_THREAD_LIMIT": "1",
        "LD_LIBRARY_PATH": str(tools / "usr/lib/x86_64-linux-gnu"),
        "TESSDATA_PREFIX": str(root),
    }
    try:
        table = subprocess.run(
            [binary, image, "stdout", "-l", "rus+eng", "--psm", "11", "tsv"],
            capture_output=True,
            check=True,
            timeout=24,
            env=env,
        )
    except (subprocess.SubprocessError, OSError):
        return [], "failed"
    items = []
    for line in table.stdout.decode("utf-8", "replace").splitlines()[1:]:
        c = line.split("\t", 11)
        if len(c) != 12 or not c[-1].strip() or float(c[10]) < 32:
            continue
        x, y, w, h = map(int, c[6:10])
        items.append(
            [c[11].strip(), rect(x, y, x + w, y + h, width, height), "-".join(c[2:5])]
        )
    return items, "ok"


def render(job):
    source, out, row = job
    root = out / "raw" / row["id"]
    root.mkdir(exist_ok=True, parents=True)
    src = source / row["files"][0]
    pdf = (
        src
        if src.suffix.casefold() == ".pdf"
        else out / "converted" / (row["sha256"] + ".pdf")
    )
    if not pdf.exists():
        return row["id"], "needs_conversion"
    if (root / "slides.json").exists():
        return row["id"], len(read(root / "slides.json"))
    if sha(src) != row["sha256"]:
        raise ValueError("Изменился исходник")
    raw = native(pdf)
    doc = pdfium.PdfDocument(pdf)
    if len(raw) != len(doc) or not raw:
        raise ValueError("Page count mismatch")
    slides = []
    for n, words in enumerate(raw, 1):
        pg = doc[n - 1]
        bitmap = pg.render(scale=1600 / max(pg.get_size()))
        img = bitmap.to_pil().convert("RGB")
        image = root / f"{n:03}.jpg"
        img.save(image, quality=92, optimize=True)
        bitmap.close()
        pg.close()
        sparse = sum(len(w[0]) for w in words) < 90
        ocr, status = (
            tess(image, out / "local-tools", *img.size)
            if sparse or n in (1, len(raw))
            else ([], "skipped")
        )
        slides.append(
            {
                "page": n,
                "image": str(image.relative_to(out)),
                "img_sha": sha(image),
                "size": list(img.size),
                "words": words,
                "ocr": ocr,
                "ocr_status": status,
                "sparse": sparse,
            }
        )
    doc.close()
    save(root / "slides.json", slides)
    return row["id"], len(slides)


if __name__ == "__main__":
    os.umask(0o077)
    ap = argparse.ArgumentParser()
    ap.add_argument("source", type=Path)
    ap.add_argument("out", type=Path)
    ap.add_argument("--seen", type=Path)
    a = ap.parse_args()
    a.out.mkdir(exist_ok=True, parents=True)
    if (
        a.source.resolve() == a.out.resolve()
        or a.source.resolve() in a.out.resolve().parents
    ):
        raise ValueError("Сохраните данные отдельно от исходников")
    docs = register(a.source, a.out, read(a.seen) if a.seen else [])
    with ProcessPoolExecutor(4) as pool:
        for index, res in enumerate(
            pool.map(render, [(a.source, a.out, d) for d in docs]), 1
        ):
            print(index, res[1], flush=True)
