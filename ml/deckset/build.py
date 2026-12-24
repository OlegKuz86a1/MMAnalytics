"""Bundle the private annotation page. No web server or remote assets."""

import base64
import json
import os
import sys
from pathlib import Path

from prepare import read

HERE = Path(__file__).resolve().parent
PROJECT = HERE.parents[1]


def theme():
    tokens = (PROJECT / "prototype/tokens.css").read_text(encoding="utf-8")
    assets = PROJECT / "front/dist-home/assets"
    for subset in ("latin", "cyrillic"):
        font = next(assets.glob(f"manrope-var-{subset}-*.woff2"), None)
        if not font:
            return tokens.split("@font-face")[0]
        uri = "data:font/woff2;base64," + base64.b64encode(font.read_bytes()).decode()
        tokens = tokens.replace(f"@{subset}@", uri)
    return tokens


def bundle(out):
    data = read(out / "drafts.json")
    cover = {}
    for d in data["docs"]:
        src = read(out / "raw" / d["id"] / "slides.json")
        for p in (p for p in data["slides"] if p["doc"] == d["id"]):
            if p["page"] == 1:
                cover[d["id"]] = min(3, len(p["spans"]))
            if p["method"] == "PDF":
                ocr = src[p["page"] - 1]["ocr"]
                if ocr:
                    p["second"] = " ".join(w[0] for w in ocr)
            for s in p["spans"]:
                for k in ("start", "end"):
                    s[k] = len(p["text"][: s[k]].encode("utf-16-le")) // 2
    data["docs"].sort(key=lambda d: (-cover.get(d["id"], 0), d["id"]))
    content = (
        json.dumps(data, ensure_ascii=False, separators=(",", ":"))
        .replace("<", r"\u003c")
        .replace(">", r"\u003e")
        .replace("&", r"\u0026")
    )
    page = (
        (HERE / "review.html")
        .read_text(encoding="utf-8")
        .replace("/*__TOKENS__*/", theme())
        .replace("__COVER__", data["docs"][0]["id"])
        .replace("__DATA__", content)
    )
    dest = out / "Разметка.html"
    dest.write_text(page, encoding="utf-8")
    dest.chmod(0o600)
    print(
        "Слайдов",
        len(data["slides"]),
        "из них с дополнительным распознаванием",
        sum("second" in p for p in data["slides"]),
    )


if __name__ == "__main__":
    os.umask(0o077)
    bundle(Path(sys.argv[1]))
