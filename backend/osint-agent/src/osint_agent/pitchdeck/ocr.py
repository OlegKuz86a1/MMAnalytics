"""Opt-in local text recognition. No document paths, networking or shell."""

import os
import subprocess
from contextlib import nullcontext
from pathlib import Path


def recognize(png: bytes, *, layout=6, english=False) -> str:
    root = os.getenv("MMA_LOCAL_TOOLS")
    if not root or not Path(root).is_absolute():
        return ""
    binary = Path(root) / "usr/bin/tesseract"
    env = {
        "PATH": "/usr/bin:/bin",
        "LANG": "C.UTF-8",
        "OMP_THREAD_LIMIT": "2",
        "LD_LIBRARY_PATH": str(Path(root) / "usr/lib/x86_64-linux-gnu"),
        "TESSDATA_PREFIX": str(Path(root) / "usr/share/tesseract-ocr/5/tessdata"),
    }
    if not Path(env["TESSDATA_PREFIX"]).is_dir():
        env["TESSDATA_PREFIX"] = str(Path(root) / "usr/share/tesseract-ocr/4.00/tessdata")
    try:
        from osint_agent import event_log
    except ImportError:
        measure = nullcontext()
    else:
        measure = event_log.observe("model.call", "ocr.recognize", model="tesseract")
    try:
        with measure:
            result = subprocess.run(
                [
                    "/usr/bin/prlimit",
                    "--cpu=12",
                    "--as=805306368",
                    "--",
                    str(binary),
                    "stdin",
                    "stdout",
                    "-l",
                    "eng" if english else "rus+eng",
                    "--psm",
                    str(layout),
                ],
                input=png,
                stdout=subprocess.PIPE,
                stderr=subprocess.DEVNULL,
                env=env,
                timeout=16,
                check=True,
            )
        return result.stdout[:100000].decode("utf-8", "replace").strip()
    except (OSError, subprocess.SubprocessError):
        return ""
