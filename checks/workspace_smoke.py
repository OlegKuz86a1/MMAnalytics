"""Read-only browser checks for the home server. No generation or external requests."""

import os
from pathlib import Path
from playwright.sync_api import sync_playwright

base = os.environ.get("MMA_HOME_URL", "http://127.0.0.1:15175/")
with sync_playwright() as pw:
    browser = pw.chromium.launch(headless=True, executable_path=os.getenv("MMA_CHROME"))
    page = browser.new_page(viewport={"width": 1400, "height": 920})
    page.set_default_timeout(10000)
    errors = []
    page.on("pageerror", lambda e: errors.append(str(e)))
    page.on(
        "response",
        lambda r: (
            errors.append(str(r.status) + " " + r.url) if r.status >= 400 else None
        ),
    )
    page.on(
        "request",
        lambda r: (
            errors.append("other origin: " + r.url)
            if not r.url.startswith("http://127.0.0.1:15175/")
            and r.url.startswith("http")
            else None
        ),
    )
    page.goto(base)
    page.get_by_role("heading", name="Что исследуем сегодня?").wait_for()
    page.evaluate("document.fonts.ready")
    print("Home", page.title(), page.locator(".taskrow").count(), errors, flush=True)
    if os.getenv("MMA_SHOT"):
        page.screenshot(path=os.environ["MMA_SHOT"])
    page.locator("#theme").click()
    assert page.locator("html").get_attribute("data-mode") == "dark"
    page.locator("#theme").click()
    page.fill("#question", "5040133380")
    page.locator("#question").press("Enter")
    page.wait_for_selector(".rs-industry")
    assert "5040133380" in page.locator(".rs-product").inner_text()
    page.locator('.rs-deep nav a[href="#deep-rivals"]').click()
    page.wait_for_selector("#deep-rivals")
    page.locator('#side a[href="#library"]').click()
    page.fill(".rs-kb input", "матрасы")
    page.click(".rs-kb button")
    page.wait_for_selector(".rs-kb article")
    assert page.locator('.rs-kb a[href$=".xlsx"]').count() > 0
    print("KB", page.locator(".rs-kb article").count(), errors, flush=True)
    page.locator('#side a[href="#pitch"]').click()
    page.locator(".pd-open", has_text="mma-scan-test.pdf").first.click()
    page.locator(".pd-slide-link").first.click()
    page.wait_for_function('document.querySelector("img[src*=slides]")?.naturalWidth>0')
    page.get_by_text("Автоматически распознан текст", exact=False).first.wait_for()
    page.locator('#side nav a[href="#home"]').click()
    page.wait_for_selector("#question")
    page.set_viewport_size({"width": 390, "height": 844})
    assert page.evaluate("document.body.scrollWidth <= innerWidth")
    if os.getenv("MMA_SHOT"):
        page.screenshot(
            path=str(Path(os.environ["MMA_SHOT"]).with_suffix(".mobile.png"))
        )
    page.locator("#drawer").click()
    page.locator('#side a[href="#history"]').click()
    page.wait_for_selector(".taskrow")
    print("History", page.locator(".taskrow").count(), errors, flush=True)
    assert not errors, errors
    browser.close()
