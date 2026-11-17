"""Check capture UX offline with Edge's fake microphone, without hardware or ASR."""

from pathlib import Path
from urllib.parse import urlsplit

from playwright.sync_api import Route, expect, sync_playwright


def main() -> None:
    """Exercise capture, preview, failed uploads, retry and correct session links."""
    root = Path(__file__).resolve().parents[1]
    frontend = root / "prototypes"
    origin = "http://127.0.0.1:19876"
    errors: list[str] = []
    creates: list[dict] = []
    uploads: list[str] = []
    session = {
        "id": "session_capture_test",
        "title": "酒店预订",
        "scenario": "用户更正入住日期。<img src=x> 是文本，不是图片。",
        "language": "zh-CN",
        "tracks": {"tracks": {"assistant": {}}},
    }

    def serve(route: Route) -> None:
        request = route.request
        path = urlsplit(request.url).path
        if path == "/api/health":
            route.fulfill(json={"models": {"asr_model": "offline"}})
        elif path in {"/api/tasks/task_test", "/api/sessions/session_capture_test"}:
            route.fulfill(json=session)
        elif path == "/api/sessions" and request.method == "POST":
            creates.append(request.post_data_json)
            if len(creates) == 1:
                route.fulfill(status=503, json={"detail": "create unavailable"})
            else:
                route.fulfill(json=session)
        elif "/tracks/" in path:
            uploads.append(path)
            if len(uploads) in {1, 3}:
                route.fulfill(status=503, json={"detail": "upload unavailable"})
            else:
                route.fulfill(json=session)
        elif path == "/qa-workbench.html":
            route.fulfill(body="<html><body>Correct session QA</body></html>")
        else:
            file = frontend / path.lstrip("/")
            if file.is_file() and file.resolve().is_relative_to(frontend):
                route.fulfill(path=str(file))
            else:
                route.fulfill(status=404, body="Not found")

    with sync_playwright() as playwright:
        browser = playwright.chromium.launch(
            channel="msedge",
            args=["--use-fake-device-for-media-stream", "--use-fake-ui-for-media-stream"],
        )
        context = browser.new_context(permissions=["microphone"])
        page = context.new_page()
        page.on("pageerror", lambda error: errors.append(str(error)))
        page.route(f"{origin}/**", serve)
        page.goto(f"{origin}/recording-room.html?task=task_test")
        expect(page.locator("[data-recording-scenario]")).to_have_text(session["scenario"])
        assert page.locator("[data-recording-scenario] img").count() == 0
        record = page.locator("[data-live-record]")
        submit = page.locator("[data-submit-live]")
        preview = page.locator("[data-record-preview]")
        status = page.locator("[data-record-status]")
        assistant = page.locator('[data-upload-track="assistant"]')
        review = page.locator("[data-recording-review]")
        expect(submit).to_be_disabled()
        expect(preview).to_be_hidden()
        expect(review).to_be_hidden()
        expect(page.locator("[data-room-timer]")).to_have_text("00:00")

        await_permission = """() => {
          window.originalGetUserMedia = navigator.mediaDevices.getUserMedia.bind(navigator.mediaDevices);
          navigator.mediaDevices.getUserMedia = () => Promise.reject(new Error('permission denied'));
        }"""
        page.evaluate(await_permission)
        record.click()
        expect(status).to_contain_text("permission denied")
        expect(record).to_be_enabled()
        expect(submit).to_be_disabled()
        page.evaluate("() => { navigator.mediaDevices.getUserMedia = window.originalGetUserMedia; }")
        record.click()
        expect(record).to_have_text("停止录音")
        expect(status).to_contain_text("助手不自动播报")
        expect(submit).to_be_disabled()
        expect(assistant).to_be_disabled()
        page.wait_for_timeout(700)
        record.click()
        expect(preview).to_be_visible()
        expect(submit).to_be_enabled()
        expect(record).to_have_text("重录用户轨")
        blob_url = page.locator("[data-record-audio]").get_attribute("src")
        assert blob_url.startswith("blob:")
        assert not creates and not uploads

        page.evaluate(await_permission)
        record.click()
        expect(status).to_contain_text("permission denied")
        expect(preview).to_be_visible()
        assert page.locator("[data-record-audio]").get_attribute("src") == blob_url
        page.evaluate("() => { navigator.mediaDevices.getUserMedia = window.originalGetUserMedia; }")

        page.locator('[data-track-file="assistant"]').set_input_files(
            {"name": "assistant.wav", "mimeType": "audio/wav", "buffer": b"fake wav"}
        )
        assistant.click()
        upload_status = page.locator('[data-track-upload-status="assistant"]')
        expect(upload_status).to_contain_text("create unavailable")
        assistant.click()
        expect(upload_status).to_contain_text("upload unavailable")
        assistant.click()
        expect(upload_status).to_contain_text("上传成功")
        expect(review).to_have_attribute(
            "href", "qa-workbench.html?session=session_capture_test"
        )
        assert len(creates) == 2
        assert creates[-1]["title"] == session["title"]
        expect(submit).to_be_enabled()
        submit.click()
        expect(status).to_contain_text("上传失败")
        expect(preview).to_be_visible()
        expect(submit).to_be_enabled()
        assert page.locator("[data-record-audio]").get_attribute("src") == blob_url

        for width, label in ((1440, "desktop"), (390, "mobile"), (320, "small")):
            page.set_viewport_size({"width": width, "height": 950})
            assert page.evaluate(
                "document.documentElement.scrollWidth <= window.innerWidth"
            ), width
            if label != "small":
                page.screenshot(
                    path=str(frontend / "screens" / f"recording-ux-{label}.png"),
                    full_page=True,
                )
        submit.click()
        page.wait_for_url(f"{origin}/qa-workbench.html?session=session_capture_test")
        assert len(creates) == 2
        page.goto(f"{origin}/recording-room.html?session=session_capture_test")
        expect(review).to_be_visible()
        expect(page.locator("[data-scene-source]")).to_have_text("来自当前会话")
        assert not errors, errors
        browser.close()
    print("PASS: capture, preview, permission errors, retry, import, session links, 3 widths")


if __name__ == "__main__":
    main()
