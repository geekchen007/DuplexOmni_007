"""Check the local document UX with Playwright and installed Microsoft Edge."""

import ast
from pathlib import Path

from playwright.sync_api import sync_playwright


def main() -> None:
    """Check file navigation, code download, disclosure and small screens."""
    root = Path(__file__).resolve().parents[1]
    document = root / "docs" / "doubao_seeduplex_integration_story.html"
    with sync_playwright() as playwright:
        browser = playwright.chromium.launch(channel="msedge")
        page = browser.new_page(accept_downloads=True)
        errors: list[str] = []
        requests: list[str] = []
        page.on("pageerror", lambda error: errors.append(str(error)))
        page.on("request", lambda request: requests.append(request.url))
        page.goto(document.as_uri())
        assert page.locator("#source-code").get_attribute("open") is None
        assert page.locator("#save-code").is_visible()
        for href in page.locator('a[href^="#"]').evaluate_all(
            "nodes => nodes.map(node => node.getAttribute('href'))"
        ):
            assert page.locator(href).count() == 1, href
        for link in page.locator('a[href="full_duplex_data_pipeline_story.html"]').all():
            assert link.is_visible()
        assert (document.parent / "full_duplex_data_pipeline_story.html").is_file()
        with page.expect_download() as download_info:
            page.locator("#save-code").click()
        download = download_info.value
        assert download.suggested_filename == "seed_duplex.py"
        code = Path(download.path()).read_text(encoding="utf-8")
        assert code == page.locator("#python-code").text_content()
        ast.parse(code)
        page.locator("#source-code summary").click()
        assert page.locator("#python-code").is_visible()
        page.locator("#source-code summary").click()
        page.emulate_media(reduced_motion="reduce")
        for width in (1440, 390, 320):
            page.set_viewport_size({"width": width, "height": 900})
            page.locator('.doc-nav a[href="#faq"]').click()
            page.wait_for_function("location.hash === '#faq'")
            page.wait_for_timeout(150)
            assert page.locator("#faq").bounding_box()["y"] >= 60
            assert page.locator(".doc-nav").bounding_box()["y"] == 0
            assert page.evaluate(
                "document.documentElement.scrollWidth <= window.innerWidth"
            ), width
            page.locator('.doc-nav a[href="#start"]').click()
            page.wait_for_timeout(150)
            assert page.locator("#start").bounding_box()["y"] >= 60
        page.set_viewport_size({"width": 1440, "height": 1000})
        page.goto(document.as_uri())
        page.screenshot(path=str(root / "prototypes/screens/seeduplex-ux-desktop.png"))
        page.set_viewport_size({"width": 390, "height": 844})
        page.screenshot(path=str(root / "prototypes/screens/seeduplex-ux-mobile.png"))
        assert not errors, errors
        assert not [url for url in requests if url.startswith("http")], requests
        browser.close()
    print("PASS: offline page, anchors, download, source toggle, sticky nav, 3 widths")


if __name__ == "__main__":
    main()
