"""Read the cover and signature page of an image-only public PDF locally."""

import asyncio
import hashlib
import os
import re
import subprocess
from pathlib import Path
from tempfile import TemporaryFile

import httpx

from ..research import industry_reader
from . import ocr


def poppler(binary, data, *args):
    env = {"PATH": "/usr/bin:/bin", "LANG": "C.UTF-8"}
    root = Path(os.environ["MMA_LOCAL_TOOLS"])
    if root.is_absolute() and (root / "usr/bin" / binary).is_file():
        binary = str(root / "usr/bin" / binary)
        env["LD_LIBRARY_PATH"] = str(root / "usr/lib/x86_64-linux-gnu")
    with TemporaryFile() as stream:
        subprocess.run(
            [
                "/usr/bin/prlimit",
                "--as=536870912",
                "--cpu=6",
                "--fsize=12000000",
                "--",
                binary,
                *args,
                "-",
            ],
            input=data,
            stdout=stream,
            stderr=subprocess.DEVNULL,
            timeout=8,
            check=True,
            env=env,
        )
        stream.seek(0)
        return stream.read(12_000_000)


def image_pages(data):
    info = poppler("pdfinfo", data)
    size = re.search(rb"^Pages:\s+(\d+)", info, re.M)
    if not size or not 1 <= int(size[1]) <= 80:
        return []
    result = []
    count = int(size[1])
    for n in sorted({1, count}):
        image = poppler(
            "pdftoppm", data, "-f", str(n), "-l", str(n), "-singlefile", "-scale-to", "1900", "-png"
        )
        if image.startswith(b"\x89PNG"):
            text = ocr.recognize(image, layout=6)
            if text.strip():
                result.append((n, text))
    return result


async def scan(doc, domain):
    if (
        not os.getenv("MMA_LOCAL_TOOLS")
        or doc.get("status") != "needs_ocr"
        or doc.get("format") != "pdf"
    ):
        return []
    try:
        url, data, _ = await asyncio.wait_for(
            industry_reader.download(doc["url"], domain), timeout=10
        )
        if (
            url != doc["url"]
            or not data.startswith(b"%PDF-")
            or hashlib.sha256(data).hexdigest() != doc.get("sha")
        ):
            return []
        return await asyncio.to_thread(image_pages, data)
    except (OSError, ValueError, httpx.HTTPError, subprocess.SubprocessError, asyncio.TimeoutError):
        return []
