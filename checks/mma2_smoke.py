"""Reproduce the MMA 2.0 check on an isolated local server, without logging document text.

Use the application environment. Read-only unless --upload is given. That explicit mode
requires an empty workspace, processes real PDFs and consumes provider quotas.
"""

import argparse
import hashlib
import json
import time
from collections import Counter
from datetime import datetime
from io import BytesIO
from pathlib import Path
from urllib.parse import urlsplit
from uuid import UUID

import httpx
from docx import Document
from pptx import Presentation


def norm(text):
    return " ".join(text.replace("", " ").split())


def sources(v):
    yield v["registry"]
    yield v.get("binding_url")
    if v.get("product"):
        yield v["product"].get("url")
    for section in ("years", "market", "library", "competitor"):
        for item in v.get(section, []):
            yield item.get("url")


def verify(client, key, expected, original=None):
    page = f"projects/{key}"

    def get(path):
        return client.get(path).raise_for_status().json()

    header = get(page + "/progress")
    assert header["workflow"]["stage"] in ("done", "review"), header["workflow"]
    doc = get("analyses/" + key)
    data = get(page)
    assert not (data["state"] or data["error"] or data["stale"])
    r = data["report"]
    version = r["version"]
    assert doc["brief_version"] == header["brief_version"] == version
    assert doc["status"] == "done" and doc["total_slides"] == doc["done_slides"] > 0
    v = doc["verification"]
    if expected == "unbound":
        assert not v and not header.get("inn") and doc["verification_state"] == "review"
        assert r["intelligence"]["anchor"] and r["intelligence"]["collection"]["read"]
        assert r["intelligence"]["rivals"] and r["intelligence"]["metrics"]
    else:
        assert v and v["automatic"] and v["profile"]["inn"] == expected == header["inn"]
        assert not v.get("from_cache")
        providers = {a["provider"] for a in v["attempts"] if a["status"] == "ok"}
        if not v["profile"]["ru"]:
            providers.update(r["intelligence"]["collection"]["providers"])
        assert {"exa_search", "tavily_search"} <= providers
        assert any("checko.ru" == urlsplit(u).hostname for u in sources(v) if u)
    assert doc["result"]["model"] == "qwen4"
    assert len(data["files"]) == len(r["files"]) == 1
    main = data["files"][0]
    assert r["name"] == main["name"] == doc["filename"]
    original_bytes = (
        client.get(page + "/files/1", params={"sha": main["sha"]})
        .raise_for_status()
        .content
    )
    assert original_bytes.startswith(b"%PDF-")
    assert hashlib.sha256(original_bytes).hexdigest() == main["sha"]
    if original:
        assert original_bytes == original.read_bytes()
    slides = {p["number"]: p for p in doc["result"]["slides"]}
    assert len(slides) == main["parts"] == doc["total_slides"]
    fields = [f for group in r["sections"] for f in group["fields"]]
    assert (
        len(r["sections"]) == 18 and len(fields) == len({f["id"] for f in fields}) == 89
    )
    local, web, links, citations = 0, 0, set(), set()
    allowed = set(sources(v)) if v else set()
    intel = r.get("intelligence")
    if intel and (intel.get("collection") or intel.get("diligence")):
        for item in intel["metrics"] + intel["rivals"]:
            allowed.update(ref["url"] for ref in item["sources"] if ref.get("url"))
            for ref in item.get("study", {}).get("findings", {}).values():
                assert ref["quote"] and urlsplit(ref["url"]).hostname.removeprefix("www.") == item["domain"]
                allowed.add(ref["url"])
                links.add(ref["url"])
    for field in fields:
        for a in field["answers"]:
            if a.get("public"):
                assert a["url"] in allowed and urlsplit(a["url"]).scheme in (
                    "http",
                    "https",
                )
                links.add(a["url"])
                web += 1
            else:
                assert a["file"] == main["name"] and a["quote"]
                assert norm(a["quote"]) in norm(slides[a["part"]]["text"]), (
                    key,
                    field["id"],
                    a["part"],
                )
                citations.add(a["part"])
                local += 1
    assert local and web
    if intel and intel.get("topic"):
        if intel.get("anchor"):
            ref = intel["anchor"]
            assert (
                norm(ref["quote"]).lower() in norm(slides[ref["part"]]["text"]).lower()
            )
            citations.add(ref["part"])
        else:
            assert intel["topic"] == v["profile"]["ru"]
        for item in intel["metrics"] + intel["additional"] + intel["rivals"]:
            assert item["sources"]
            for ref in item["sources"]:
                if ref.get("url"):
                    address = urlsplit(ref["url"])
                    assert address.hostname and address.scheme in ("https", "http")
                    links.add(ref["url"])
                else:
                    assert ref["file"] == main["name"] and ref["part"] in slides
                    citations.add(ref["part"])
        for item in intel["rivals"]:
            if item.get("from_outside"):
                cited = {ref.get("url") for ref in item["sources"]}
                assert item["external"] and item["study"]["findings"]["product"]
                for ref in item["external"]:
                    assert ref["url"] in cited and ref["quote"]
                    host = urlsplit(ref["url"]).hostname.removeprefix("www.")
                    assert host != item["domain"] and not host.endswith("." + item["domain"])
                if item["probable"]:
                    assert set(item["study"]["findings"]) == {
                        "product", "buyers", "region", "business", "deployment"
                    }
            for ref in item.get("external", []):
                links.add(ref["url"])
            for ref in item.get("study", {}).get("findings", {}).values():
                assert ref["quote"] and ref["url"]
                links.add(ref["url"])
            if item["probable"]:
                assert set(item["values"]) == {
                    "product",
                    "buyers",
                    "region",
                    "business",
                }
                if item.get("proof"):
                    assert set(item["proof"]) == set(item["values"])
                    for x in item["proof"].values():
                        assert (
                            x["quote"] and x["url"] in links and x["part"] in citations
                        )
                else:
                    assert (
                        len({urlsplit(s["url"]).hostname for s in item["sources"]}) >= 2
                    )
    profile = (intel or {}).get("technical_profile")
    if profile:
        for card in profile["items"]:
            ref=card["source"]
            if ref.get("url"):
                assert urlsplit(ref["url"]).scheme=="https" and card["scope"]!="project"
                links.add(ref["url"])
            elif ref["file"]==main["name"]:
                citations.add(ref["part"])
    for part in citations:
        assert part in r["page_images"]
        image = client.get(f"analyses/{key}/slides/{part}/image").raise_for_status()
        assert image.content.startswith(b"\x89PNG")
    if not v:
        v = dict(competitor=[], rows=[], alerts=[], market=[], library=[])
    for entry in v["competitor"]:
        fit = entry.get("fit") or {}
        if fit.get("kind") == "direct":
            assert fit.get("audited") and fit.get("reviewed")
            assert len(fit["axes"]) == 4 and all(
                x["state"] == "match" for x in fit["axes"].values()
            )
    download = client.get(
        page + "/docx", params={"version": version}
    ).raise_for_status()
    word = Document(BytesIO(download.content))
    assert sum(len(t.rows) for t in word.tables[:18]) == len(fields)
    urls = {x.target_ref for x in word.part.rels.values() if x.is_external}
    if checks := r.get("claim_check"):
        assert not checks.get("error")
        narrative = norm("\n".join(p.text for p in word.paragraphs))
        assert "Проверка заявлений стартапа" in narrative
        assert set(checks["labels"]) == {"conflict", "confirmed", "partial", "insufficient"}
        for item in checks["items"]:
            assert checks["labels"][item["status"]] == item["label"]
            assert all(norm(item[k]) in narrative for k in ("claim","label","reason","question"))
            assert item["refs"][0]["file"]
            for src in item["refs"]:
                assert norm(src["quote"]) in narrative
                assert (src["url"] in urls if src.get("url") else src["file"] in narrative)
            part = item["refs"][0]["part"]
            if item["refs"][0]["file"] == r["name"] and part in r["page_images"]:
                slide = client.get(f"analyses/{key}/slides/{part}/image").raise_for_status()
                assert slide.content.startswith(b"\x89PNG")
        print("Заявления",dict(Counter(x["status"] for x in checks["items"])))
    if buyer := (intel or {}).get("buyer_review"):
        assert not buyer.get("error")
        narrative = norm("\n".join(p.text for p in word.paragraphs))
        assert "Проверка со стороны покупателя" in narrative
        assert len(buyer["sections"]) == 3
        counts = Counter()
        for block in buyer["sections"]:
            assert norm(block["title"]) in narrative and norm(block["summary"]) in narrative
            for item in block["items"]:
                counts[item["kind"]] += 1
                assert item["refs"] and norm(item["text"]) in narrative
                assert norm(item["title"]) in narrative
                for src in item["refs"]:
                    assert norm(src["quote"]) in narrative
                    assert (src["url"] in urls if src.get("url") else src["file"] in narrative)
        assert [counts[k] for k in ("price","use","why","repeat")] == [
            buyer[k] for k in ("prices","uses","motives","repeats")]
        print("Покупатель", dict(counts), "проверены ссылки и цитаты")
    if matrix := (intel or {}).get("competitor_matrix"):
        assert not matrix.get("error")
        narrative = norm("\n".join(p.text for p in word.paragraphs))
        assert norm("Сравнительная матрица конкурентов") in narrative
        grid = norm("\n".join(c.text for t in word.tables[18:] for row in t.rows for c in row.cells))
        assert matrix["count"] == sum(len(t["rows"]) for t in matrix["tables"])
        if conclusion := matrix.get("conclusion"):
            assert not conclusion.get("error")
            assert "Заключение по конкурентам" in narrative
            items = conclusion["items"]
            assert conclusion["compared"] == sum(x["kind"] != "gap" for x in items)
            assert bool(conclusion["lead"]) == bool(conclusion["compared"])
            if lead := conclusion["lead"]:
                assert norm(lead["meaning"]) in narrative and norm(lead["test"]) in narrative
                assert lead["items"] and all(0 <= j < len(items) for j in lead["items"])
            for item in items:
                assert norm(item["finding"]) in narrative and len(item["refs"]) >= 2
                assert any(all(any(c and c["source"] == ref["source"] and col["title"] == ref["name"]
                                   for row in table["rows"] for col, c in zip(table["columns"],row["cells"]))
                               for ref in item["refs"]) for table in matrix["tables"])
                for ref in item["refs"]:
                    src = ref["source"]
                    assert norm(src["quote"]) in narrative
                    assert (src["url"] in urls if src.get("url") else src["file"] in narrative)
            print("Заключение", conclusion["compared"], "сравнений,", len(items)-conclusion["compared"], "пробелов")
        if info := matrix.get("search"):
            assert "Дополнительный поиск" in narrative
            assert info["after"]["comparable"] == matrix["comparable"]
            assert info["added"] == sum(bool(c and c.get("found")) for t in matrix["tables"] for row in t["rows"] for c in row["cells"])
            assert grid.count("Найдено дополнительно") >= info["added"]
            assert info["after"]["filled"] - info["before"]["filled"] == info["added"] + info["promoted"]
            for panel in matrix["tables"]:
                for more in panel.get("alternatives", []):
                    assert more["source"]["url"] in urls and norm(more["source"]["quote"]) in narrative
        for t in matrix["tables"]:
            for row in t["rows"]:
                assert len(row["cells"]) == len(t["columns"]) and norm(row["title"]) in grid
                assert sum(map(bool, row["cells"])) >= 2
                for cell in filter(None, row["cells"]):
                    src = cell["source"]
                    assert norm(cell["value"]) in grid and norm(src["quote"]) in narrative
                    if src.get("url"):
                        assert src["url"] in urls
                    else:
                        assert src["file"] in narrative
    if profile:
        text="\n".join(p.text for p in word.paragraphs)
        assert "Технический профиль продукта" in text
        for card in profile["items"]:
            assert card["source"]["quote"] in text and card["model"] in text
        if compare:=profile.get("comparison"):
            facts=[q for e in intel["market_contracts"]["entries"] for q in e.get("spec",{}).get("facts",[]) if "profile_check" in q]
            assert compare["checked"]==len(facts)
            assert compare["linked"]==sum(bool(q.get("profile_ref")) for q in facts)
            for q in facts:
                assert all(note in text for note in q.get("profile_notes",[]))
                if q.get("profile_ref"):
                    assert profile["items"][q["profile_ref"]-1]["scope"]!="plan"
    split = (intel or {}).get("classification")
    procurement = (intel or {}).get("procurement") or {}
    if split:
        counts = Counter(x["category"] for x in intel["rivals"])
        text = "\n".join(p.text for p in word.paragraphs)
        assert counts[None] == split["unresolved"]
        assert [x["key"] for x in split["groups"]] == ["direct", "likely", "indirect", "technical"]
        for g in split["groups"]:
            assert g["count"] == counts[g["key"]] and g["title"] in text
        assert sum(g["count"] for g in split["groups"]) + counts[None] == len(intel["rivals"])
        for item in intel["rivals"]:
            if item["category"]:
                assert item["category_label"] + " · " + item["name"] in text
                assert item["category_ref"]["url"] in urls
            if item["category"] == "direct":
                assert item["probable"] and item["study"]["findings"]["deployment"]["quote"]
        assert procurement["message"] in text
        for item in procurement["items"]:
            assert item["url"] in urls and item["reg"] in text
            if item.get("amount"):
                assert item["status"] == "verified" and item["amount"] in text
        assert len({i["reg"] for i in procurement["items"]}) == len(procurement["items"])
        assert procurement["verified"] == sum(i["status"] == "verified" for i in procurement["items"])
        if market := intel.get("market_contracts"):
            assert "Спрос по данным ЕИС" in text
            assert not market.get("error")
            entries = market["entries"]
            primary = [x for x in entries if x["kind"] == "product"]
            assert len(primary) == market["contracts"]
            assert len({x["buyer"] for x in primary}) == market["buyers"]
            assert len(set(x["reg"] for x in entries)) == len(entries)
            assert market["contracts"] + market["related"] == len(entries)
            assert market["hits"] >= market["checked"] >= len(entries)
            for entry in entries:
                assert entry["url"] in urls and entry["reg"] in text
                assert urlsplit(entry["url"]).hostname == "zakupki.gov.ru"
                assert entry["quote"] in text and entry["amount"] in text
                if spec := entry.get("spec"):
                    assert spec["url"] in urls and spec["name"] in text
                    assert urlsplit(spec["url"]).hostname == "zakupki.gov.ru"
                    assert all(f["quote"] in text for f in spec["facts"])
                    assert spec.get("member", "") in text
                    for fact in spec["facts"]:
                        if match := fact.get("fit"):
                            assert match["label"] in text and match.get("question", "") in text
                            if src := match.get("source"):
                                assert src["quote"] in text and src["file"] in text
                                assert src["place"] in text
            if more := intel.get("eis_223"):
                assert not more.get("error")
                assert "Дополнительная проверка по 223-ФЗ" in text
                assert more["prior"] == market["contracts"]
                assert more["combined"] == more["prior"] + sum(e["kind"] == "product" for e in more["entries"])
                assert not {e["reg"] for e in entries} & {e["reg"] for e in more["entries"]}
                for e in more["entries"]:
                    assert e["law"] == "223" and e["url"] in urls and e["quote"] in text
            if comparison := intel.get("product_comparison"):
                assert not comparison.get("error")
                assert "Сравнение с продуктом проекта" in text
                for item in comparison["offers"]:
                    if match := item["match"]:
                        assert match["axis"] in text and match["other"]["url"] in urls
                        assert match["project"] in profile["items"]
                        assert norm(match["project"]["source"]["quote"]) in norm(text)
                    if item["verified"]:
                        assert item["category"] == "direct" and item["match"]["strong"]
                for spec in comparison["specs"]:
                    for field in spec["rows"]:
                        assert field["left"] in text and field["right"] in text
                        assert field["project"] in profile["items"]
                        assert field["other"]["url"] in urls
                        assert norm(field["other"]["quote"]) in norm(text)
                for chain in comparison["links"]:
                    for ref in chain["examples"]:
                        assert ref["url"] in urls and norm(ref["quote"]) in norm(text)
            if makers := intel.get("eis_makers"):
                assert not makers.get("error")
                assert "Производители и разработчики по данным закупок" in text
                assert len(makers["items"]) <= min(makers["total"], 9)
                for group in makers["items"]:
                    assert group["code"] in text
                    for ref in group["refs"]:
                        assert ref["url"] in urls and ref["card"] in urls
                        assert ref["quote"] in text and ref["reg"] in text
                    for link in group.get("catalogues", []):
                        assert link["url"] in urls and link["quote"] in text
                    for lead in group.get("unverified", []):
                        assert lead["url"] in urls and lead["quote"] in text
                    for maker in group["makers"]:
                        assert all(reg in text for reg in maker.get("registration", []))
                        assert maker["name"] in text and maker["proof"]
                        for ref in maker["proof"]:
                            assert ref["url"] in urls and ref["quote"] in text and ref["role"] in text
            if reverse := market.get("reverse"):
                assert "Обратный поиск по техническому профилю" in text
                assert not reverse.get("error")
                added = [row for row in entries if row.get("probe")]
                assert len(added) == reverse["added"]
                assert len(added) <= reverse["checked"] <= reverse["selected"] <= 24
                assert reverse["before"]["contracts"] + sum(row["kind"] == "product" for row in added) == market["contracts"]
                assert reverse["before"]["related"] + sum(row["kind"] == "related" for row in added) == market["related"]
                for row in added:
                    probe = row["probe"]
                    assert row["reg"] not in market["reviewed_regs"]
                    assert probe["phrase"] in text
                    assert profile["items"][probe["ref"] - 1]["scope"] in ("project", "line")
                for item in reverse["catalogue"]:
                    assert item["url"] in urls and item["reference"] in urls
                    assert item["code"] in text and item["source"] in text
                for item in reverse["direct"]:
                    assert item["proof"] in urls and item["url"] in urls
                    assert item["inn"] != expected and item["orders"]
                    assert all(any(e["reg"] == reg and e["inn"] == item["inn"] for e in primary) for reg in item["orders"])
            if fit := market.get("fit"):
                assert "Требования заказчиков и продукт стартапа" in text
                matches = [f["fit"] for entry in entries for f in entry.get("spec", {}).get("facts", []) if "fit" in f]
                assert fit["checked"] == sum(x["status"] != "unchecked" for x in matches)
                assert fit["checked"] <= fit["total"]
                assert all(n == sum(x["status"] == k for x in matches) for k,n in fit["counts"].items())
            if market.get("annual"):
                assert sum(y["contracts"] for y in market["annual"]) == market["total"]
                assert market["start"] in text and market["batches"] <= market["expected"]
            if stats := market.get("specs"):
                assert stats["analyzed"] == sum(bool(r.get("spec", {}).get("facts")) for r in entries)
                assert stats["analyzed"] <= stats["read"] <= stats["attempted"]
            for who in market["suppliers"]:
                assert who["inn"] and who["inn"] != expected and who["url"] in urls
    assert links.issubset(urls)
    for section, table in zip(r["sections"], word.tables):
        for field, row in zip(section["fields"], table.rows, strict=True):
            assert field["question"] in row.cells[0].text
            if not field["answers"]:
                assert "Недостаточно информации" in row.cells[1].text
    for kind in ("presentation", "bulletin", "minutes"):
        options = {"minutes": {}} if kind == "minutes" else {"sections": [0, 2]}
        resp = client.post(
            page + "/materials", json=dict(kind=kind, version=version, **options)
        )
        file = BytesIO(resp.raise_for_status().content)
        if kind == "presentation":
            assert Presentation(file).slides
        else:
            assert Document(file).paragraphs
    assert get(page)["report"] == r
    return dict(
        id=key,
        inn=expected,
        version=version,
        started=header["created_at"],
        saved=r["date"],
        pages=len(slides),
        ocr=main["ocr"],
        filled=sum(bool(f["answers"]) for f in fields),
        local=local,
        web=web,
        urls=len(links),
        preview=len(citations),
        highlights=len(r["highlights"]),
        market_cards=len((intel or {}).get("metrics", [])),
        legacy_probable=[x["name"] for x in (intel or {}).get("rivals", []) if x["probable"]],
        categories={g["key"]: g["count"] for g in (split or {}).get("groups", [])},
        verified_eis=procurement.get("verified"),
        demand=(intel or {}).get("market_contracts", {}).get("contracts"),
        market=len(v["market"]),
        library=len(v["library"]),
        candidates=len(v["competitor"]),
        fit=dict(
            Counter(
                (a.get("fit") or {}).get("kind", "missing") for a in v["competitor"]
            )
        ),
        reviewed=v.get("rival_stats", {}).get("comparison", {}).get("reviewed", 0),
        flags=[row["kind"] for row in v["rows"]],
        alerts=v["alerts"],
        sha=main["sha"][:12],
    )


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--port", type=int, default=15176, choices=(15176, 15177))
    parser.add_argument("--upload", action="store_true")
    parser.add_argument(
        "pairs", nargs="+", help="INN=project-uuid, or INN=path.pdf for --upload"
    )
    args = parser.parse_args()
    base = f"http://127.0.0.1:{args.port}/api/v1/pitchdeck/"
    with httpx.Client(base_url=base, trust_env=False, timeout=220) as client:
        if args.upload:
            assert not client.get("projects").raise_for_status().json(), (
                "Use a clean test workspace"
            )
        for pair in args.pairs:
            inn, ref = pair.split("=", 1)
            assert inn == "unbound" or len(inn) == 10 and inn.isdigit()
            if args.upload:
                path = Path(ref)
                assert path.suffix.lower() == ".pdf"
                with path.open("rb") as stream:
                    res = client.post(
                        "projects",
                        files={"files": (path.name, stream, "application/pdf")},
                    )
                key = res.raise_for_status().json()["id"]
                deadline = time.monotonic() + 3600
                stage = ""
                while time.monotonic() < deadline:
                    progress = (
                        client.get(f"projects/{key}/progress").raise_for_status().json()
                    )
                    if stage != progress["workflow"]["stage"]:
                        stage = progress["workflow"]["stage"]
                        print(datetime.now().isoformat(), key, stage, flush=True)
                    if stage not in ("reading", "checking", "report"):
                        break
                    time.sleep(4)
                else:
                    raise TimeoutError(key)
            else:
                key = str(UUID(ref))
            print(
                json.dumps(
                    verify(client, key, inn, path if args.upload else None),
                    ensure_ascii=False,
                ),
                flush=True,
            )


if __name__ == "__main__":
    main()
