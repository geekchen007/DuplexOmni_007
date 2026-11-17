"""Check scenario examples offline: python tests/check_scenario_examples.py.

Requires Playwright and an installed Microsoft Edge browser.
"""

import json
from pathlib import Path
from urllib.parse import urlsplit

from playwright.sync_api import Route, expect, sync_playwright


def main() -> None:
    """Verify all examples, template switching and responsive layout."""
    root = Path(__file__).resolve().parents[1] / "prototypes"
    catalog = json.loads((root / "assets/scenarios.json").read_text(encoding="utf-8"))
    writes: list[dict] = []

    def serve(route: Route) -> None:
        path = urlsplit(route.request.url).path
        if route.request.method != "GET":
            assert path == "/api/tasks"
            writes.append(route.request.post_data_json)
            route.fulfill(json={"id": "task_guided_chat"})
        elif path == "/api/tasks":
            route.fulfill(json=[{"scenario": "existing task prompt"}])
        elif path == "/api/health":
            route.fulfill(json={"models": {"chat_model": "offline"}})
        elif path == "/recording-room.html":
            route.fulfill(body="<html><body>Recording entry</body></html>")
        else:
            file = root / path.lstrip("/")
            if file.is_file() and file.resolve().is_relative_to(root):
                route.fulfill(path=str(file))
            else:
                route.fulfill(status=404, body="Not found")

    with sync_playwright() as playwright:
        browser = playwright.chromium.launch(channel="msedge")
        page = browser.new_page()
        errors: list[str] = []
        page.on("pageerror", lambda error: errors.append(str(error)))
        page.route("http://examples.local/**", serve)
        page.goto("http://examples.local/task-console.html")
        scenario = page.locator("#scenario")
        template = page.locator("#template")
        expect(template).to_be_enabled()
        assert template.locator("option").count() == 20
        assert template.locator("optgroup").count() == 5
        assert scenario.input_value() == catalog[0]["examples"][0]["text"]
        template.select_option("hotel-booking@1")
        assert scenario.input_value() == catalog[2]["examples"][0]["text"]
        scenario.fill("custom prompt")
        for item in catalog:
            previous = scenario.input_value()
            template.select_option(item["id"])
            assert scenario.input_value() == previous
            group = page.locator("[data-scenario-examples]")
            assert group.get_attribute("data-scenario-examples") == item["id"]
            assert page.locator("[data-scenario-examples]:visible").count() == 1
            assert page.locator("[data-template-version]").inner_text() == item["id"]
            assert page.locator("[data-user-role]").inner_text() == item["user_role"]
            assert page.locator("[data-assistant-role]").inner_text() == item["assistant_role"]
            assert page.locator("#behavior-profile").input_value() == {
                "backchannel@1": "backchannel", "pause-hold@1": "pause"
            }.get(item["id"], "rich")
            examples = group.locator(".scenario-example")
            assert examples.count() == 3
            for example in examples.all():
                text = example.locator("p").inner_text()
                example.locator("button").click()
                assert scenario.input_value() == text
                assert scenario.get_attribute("data-edited") == "true"
                assert scenario.evaluate("node => node === document.activeElement")
        scenario.fill("custom prompt")
        page.locator("#template").select_option("route-correction@3")
        assert scenario.input_value() == "custom prompt"
        for width in (1440, 390, 320):
            page.set_viewport_size({"width": width, "height": 900})
            assert page.evaluate(
                "document.documentElement.scrollWidth <= window.innerWidth"
            )
        assert not writes, writes
        template.select_option("guided-chat@1")
        page.locator("[data-use-scenario]").first.click()
        page.locator("[data-create-batch]").first.click()
        page.wait_for_url("http://examples.local/recording-room.html?task=task_guided_chat")
        assert len(writes) == 1
        assert writes[0]["title"] == catalog[-1]["name"]
        assert writes[0]["template_version"] == "guided-chat@1"
        assert writes[0]["behavior_profile"] == "rich"
        assert writes[0]["scenario"] == catalog[-1]["examples"][0]["text"]
        page.goto("http://examples.local/guide.html")
        for width in (1440, 390, 320):
            page.set_viewport_size({"width": width, "height": 900})
            assert page.evaluate(
                "document.documentElement.scrollWidth <= window.innerWidth"
            ), width
        page.route(
            "**/assets/scenarios.json",
            lambda route: route.fulfill(status=503, json={"detail": "catalog unavailable"}),
        )
        page.goto("http://examples.local/task-console.html")
        expect(page.locator(".toast")).to_contain_text("catalog unavailable")
        expect(template).to_be_disabled()
        for button in page.locator("[data-create-batch]").all():
            expect(button).to_be_disabled()
        assert not errors, errors
        browser.close()
    print("PASS: 20 templates, 60 examples, roles, task payload, load errors, 3 widths")


if __name__ == "__main__":
    main()
