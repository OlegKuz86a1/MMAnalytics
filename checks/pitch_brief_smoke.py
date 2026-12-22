"""Read-only checks on a private home instance. Arguments are saved analysis IDs."""

import os
import sys
from pathlib import Path
from uuid import UUID

from playwright.sync_api import sync_playwright

url = "http://127.0.0.1:15175/"
with sync_playwright() as pw:
    browser = pw.chromium.launch(executable_path=os.getenv("MMA_CHROME"), headless=True)
    page = browser.new_page(viewport={"width": 1500, "height": 1000})
    page.set_default_timeout(10000)
    errors = []
    page.on("pageerror", lambda e: errors.append(str(e)))
    page.on("response", lambda r: errors.append(r.status) if r.status >= 400 else None)
    for i, deck in enumerate(sys.argv[1:]):
        deck = str(UUID(deck))
        r = page.request.get(url + "api/v1/pitchdeck/analyses/" + deck).json()["result"]
        assert r["report_version"] == 2 and r["insights"]
        assert not any(
            e["text"] in ["Russia", "Saint-Petersburg", "БЛИЖНИЙ ВОСТОК"]
            for e in r["entities"]
        )
        assert not any(
            f["verdict"] in ["wrong", "unsure"] and f["id"] in r["highlights"]
            for f in r["facts"]
        )
        assert all(
            f["metric"] != "revenue"
            for f in r["facts"]
            if "подписаны контракты" in f["label"].lower()
        )
        page.set_viewport_size({"width": 1500, "height": 1000})
        page.goto(url + "#pitch/" + deck)
        page.locator(".pd-report h2", has_text=r["filename"]).wait_for()
        assert page.locator(".pd-claim").count() == len(r["insights"])
        assert page.locator(".pd-numbers b").count() == len(r["highlights"])
        assert not page.locator(".pd-raw table").is_visible()
        print(r["filename"], r["summary"]["text"], flush=True)
        print(page.locator(".pd-focus").all_inner_texts(), flush=True)
        if os.getenv("MMA_SHOT"):
            page.screenshot(path=str(Path(os.environ["MMA_SHOT"]) / f"brief-{i}.png"))
        for slide in sorted(
            {s["slide"] for s in r["insights"]} | {c["slide"] for c in r["checks"]} | {n for f in r["red_flags"] for n in f["slides"]}
        ):
            page.locator(f'.pd-report [data-slide="{slide}"]:visible').first.click()
            page.wait_for_function(
                'document.querySelector("#pd-dialog[open] img")?.naturalWidth>0'
            )
            assert f"/slides/{slide}/image" in page.locator(
                "#pd-source img"
            ).get_attribute("src")
            page.keyboard.press("Escape")
        for calc in page.locator(".pd-calc").all():
            calc.locator("summary").click()
            print(calc.locator(".pd-line").last.inner_text())
        page.locator(".pd-raw summary").click()
        assert page.locator(".pd-raw tbody tr").count() == len(r["facts"])
        page.set_viewport_size({"width": 390, "height": 844})
        print("mobile", page.evaluate("document.body.scrollWidth"))
        assert page.evaluate("document.body.scrollWidth <= innerWidth")
        page.locator("#drawer").click()
        page.locator("#theme").click()
        page.keyboard.press("Escape")
        assert (
            page.locator(".pd-flag p").first.evaluate("el=>getComputedStyle(el).color")
            == "rgb(255, 255, 255)"
        )
    print("Browser errors", errors)
    assert not errors
    browser.close()
