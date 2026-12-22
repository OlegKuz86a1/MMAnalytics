"""Local-only release checks. No external searches, saved projects or generated files."""
import argparse
import hashlib
import io
import json
import urllib.request
from collections import Counter
from zipfile import ZipFile

BASE = "http://127.0.0.1:15176"
PROJECT = "/api/v1/pitchdeck/projects"
RESEARCH = "/api/v2/research"
opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))


def request(path, data=None, binary=False):
    req = urllib.request.Request(
        BASE + path, json.dumps(data).encode() if data is not None else None,
        headers={"Origin": BASE, "Content-Type": "application/json"},
    )
    with opener.open(req, timeout=45) as response:
        return response.read() if binary else json.load(response)


def projects(verify=False):
    rows = request(PROJECT)
    counts, records = Counter(), []
    for row in rows:
        item = request(PROJECT + "/" + row["id"])
        report = item["report"] or {}
        analysis = (report.get("investment") or {}).get("analysis") or {}
        counts["reports"] += bool(report)
        counts["finance_only"] += bool(report.get("finance_only"))
        counts["sections"] += len(analysis.get("sections") or [])
        counts["stale"] += bool(item["stale"])
        counts["files"] += len(item["files"])
        counts["busy"] += bool(item["state"] or row["status"] in ("queued", "running")
                               or row["workflow"]["stage"] in ("reading", "checking", "report"))
        records.append([row["id"], report.get("version"), item["stale"], item["files"]])
        if not verify or item["stale"] or item["state"] or item["error"] or not report:
            continue
        assert "benchmark" not in analysis and "benchmark" not in (report.get("finance") or {})
        path = PROJECT + "/" + row["id"] + "/docx?version=" + str(report["version"])
        with ZipFile(io.BytesIO(request(path, binary=True))) as z:
            assert z.testzip() is None and b"<w:document" in z.read("word/document.xml")
            counts["project_exports"] += 1
        if not analysis.get("sections"):
            continue
        draft = dict(kind="ic1", subject="Проверка формы",
                     reference=dict(id=row["id"], version=report["version"], sections=[0]))
        data = request(PROJECT + "/fund/export", draft, binary=True)
        with ZipFile(io.BytesIO(data)) as z:
            assert z.testzip() is None and "word/document.xml" in z.namelist()
        counts["linked_forms"] += 1
    fingerprint = hashlib.sha256(json.dumps(sorted(records), sort_keys=True).encode()).hexdigest()
    print(len(rows), dict(counts), "snapshot", fingerprint)
    if counts["busy"]:
        raise RuntimeError("Обработка продолжается. Отложите обновление.")


def tools():
    options = request(RESEARCH + "/independent/options")
    print("Providers", {k: options[k] for k in ("enabled", "science", "ops")})
    for tool in ("market", "competitors", "technology", "patents", "radar"):
        archive = request(RESEARCH + "/archive/" + tool)
        topic = {"tool": tool, "ru": "мембранные насосы", "en": "diaphragm pumps"}
        preview = request(RESEARCH + "/independent/preview", topic)
        assert preview["tool"] == tool and preview["queries"] and preview["preview"]
        print(tool, "archive", len(archive["rows"]),
              "preview", len(preview["queries"]), sorted({q["provider"] for q in preview["queries"]}))


def exports():
    test = "Проверка формы"
    forms = request(PROJECT + "/fund/forms")
    print("Forms", len(forms), "deals", len(request(PROJECT + "/deals")))
    for kind, field in (("summary", "intro"), ("ic1", "proposal"), ("ic2", "tasks"),
                        ("presentation", "intro"), ("bulletin", "events"),
                        ("lp", "changes"), ("ballot", "agenda"), ("minutes", "agenda")):
        body = {"kind": kind, "subject": test, "fields": {field: test}, "period": "2026-12-19"}
        if kind == "ballot":
            body["fields"]["person"] = "Участник заседания"
        if kind == "lp":
            body.update(period="2026-Q3", metrics=[dict(name=test, indicator="Продажи",
                        plan=0, actual=20, unit="шт.", source="Проверочный пример")])
        with ZipFile(io.BytesIO(request(PROJECT + "/fund/export", body, binary=True))) as z:
            assert z.testzip() is None
            xml = "ppt/slides/slide1.xml" if kind == "presentation" else "word/document.xml"
            assert test in z.read(xml).decode(), kind
        print(kind, "OK")


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--snapshot", action="store_true")
    args = parser.parse_args()
    projects(verify=not args.snapshot)
    if not args.snapshot:
        exports()
        tools()
