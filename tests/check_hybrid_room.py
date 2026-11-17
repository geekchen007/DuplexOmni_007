"""Exercise continuous browser audio with a fake mic and native stream."""

import base64
import json
import struct
from functools import partial
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from threading import Thread
from urllib.parse import urlsplit

from playwright.sync_api import Route, WebSocketRoute, expect, sync_playwright


def main() -> None:
    """Check immediate playback, concurrent input, interrupt, mute and save."""
    root = Path(__file__).resolve().parents[1] / "prototypes"
    server = ThreadingHTTPServer(("127.0.0.1", 19877), partial(SimpleHTTPRequestHandler, directory=str(root)))
    Thread(target=server.serve_forever, daemon=True).start()
    origin = "http://127.0.0.1:19877"
    frames = []
    controls = []
    errors = []
    connections = []
    fail_status = False
    task = {"id": "task_stream", "title": "Streaming chat", "mode": "混合生产",
            "scenario": "Natural continuous conversation"}
    audio = base64.b64encode(b"\x20\x00" * 48_000).decode()

    def serve(route: Route) -> None:
        path = urlsplit(route.request.url).path
        assert route.request.method == "GET", "No per-turn HTTP requests allowed"
        if path == "/api/tasks/task_stream":
            route.fulfill(json=task)
        elif path == "/api/hybrid/status":
            if fail_status:
                route.fulfill(status=503, json={"detail": "Connection unavailable"})
            else:
                route.fulfill(json={"configured": True, "model": "1.2.6.1"})
        elif path == "/api/health":
            route.fulfill(json={"models": {}})
        elif path == "/qa-workbench.html":
            route.fulfill(body="<html><body>Saved stream</body></html>")
        else:
            file = root / path.lstrip("/")
            if file.is_file() and file.resolve().is_relative_to(root):
                route.fulfill(path=str(file))
            else:
                route.fulfill(status=404)

    def connect(ws: WebSocketRoute) -> None:
        connections.append(ws)

        def message(data: str | bytes) -> None:
            if isinstance(data, bytes):
                assert len(data) == 648
                frames.append(struct.unpack_from("<d", data)[0])
                if len(frames) == 40:
                    ws.send(json.dumps({"type": "interrupt", "generation": 1}))
                    ws.send(json.dumps({"type": "transcript", "actor": "user",
                                        "text": "等等，换个话题", "key": "u1", "final": True}))
                    ws.send(json.dumps({"type": "audio", "id": 2, "generation": 1, "audio": audio}))
                return
            event = json.loads(data)
            controls.append(event)
            if event["type"] == "finish":
                ws.send(json.dumps({"type": "saved", "session_id": "session_stream", "status": "in_review"}))

        ws.on_message(message)
        ws.send(json.dumps({"type": "ready", "session_id": "session_stream"}))
        # No audio.done event: playback must start immediately.
        ws.send(json.dumps({"type": "audio", "id": 1, "generation": 0, "audio": audio}))

    with sync_playwright() as p:
        browser = p.chromium.launch(channel="msedge", headless=True, args=[
            "--use-fake-device-for-media-stream", "--use-fake-ui-for-media-stream",
            "--autoplay-policy=no-user-gesture-required", "--mute-audio",
        ])
        context = browser.new_context(permissions=["microphone"])
        page = context.new_page()
        page.on("pageerror", lambda error: errors.append(str(error)))
        page.route("**/api/**", serve)
        page.route("**/qa-workbench.html*", serve)
        # Simulate a browser retaining the old, unversioned capture script.
        page.route("**/assets/hybrid.js", lambda route: route.fulfill(
            body="throw new Error('Stale cached capture script');",
            content_type="application/javascript",
        ))
        page.route_web_socket("**/api/hybrid/stream/*", connect)
        page.goto(origin + "/hybrid-room.html?task=task_stream")
        page.set_viewport_size({"width": 390, "height": 844})
        assert page.evaluate("document.documentElement.scrollWidth <= innerWidth + 1")
        page.set_viewport_size({"width": 1440, "height": 1000})
        expect(page.locator("[data-hybrid-start]")).to_be_enabled()
        assert page.locator("[data-hybrid-kind]").count() == 0
        page.locator("[data-hybrid-start]").click()
        expect(page.locator("[data-hybrid-playing]")).to_have_text("豆包正在流式播放")
        page.wait_for_timeout(1250)
        assert len(frames) >= 40, page.locator("[data-hybrid-status]").inner_text()
        assert "换个话题" in page.locator("[data-hybrid-transcript]").inner_text()
        page.locator("[data-hybrid-mute]").click()
        expect(page.locator("[data-hybrid-mute]")).to_have_text("恢复麦克风")
        paused = len(frames)
        page.wait_for_timeout(350)
        assert len(frames) == paused
        page.locator("[data-hybrid-mute]").click()
        page.wait_for_timeout(350)
        assert len(frames) > paused
        assert len(connections) == 1
        page.locator("[data-hybrid-finish]").click()
        page.wait_for_url("**/qa-workbench.html?session=session_stream")
        assert not errors, errors
        assert all(b >= a + 19 for a, b in zip(frames, frames[1:]))
        records = [record for event in controls if event["type"] == "playback" for record in event["records"]]
        first = next(record for record in records if record["id"] == 1)
        assert first["reason"] == "provider_interrupt"
        assert 0 < first["played_samples"] < 48_000
        assert any(event["type"] == "mute" for event in controls)
        assert any(event["type"] == "unmute" for event in controls)
        assert controls[-1] == {"type": "finish", "last_received_chunk": 2}
        page.goto(origin + "/hybrid-room.html")
        expect(page.locator("[data-hybrid-provider]")).to_have_text("页面初始化失败")
        expect(page.locator("[data-hybrid-start]")).to_be_disabled()
        fail_status = True
        page.goto(origin + "/hybrid-room.html?task=task_stream")
        expect(page.locator("[data-hybrid-provider]")).to_have_text("页面初始化失败")
        expect(page.locator("[data-hybrid-status]")).to_contain_text("Connection unavailable")
        page.add_init_script("""
            const timeout = AbortSignal.timeout.bind(AbortSignal);
            AbortSignal.timeout = () => timeout(250);
            const originalFetch = window.fetch.bind(window);
            window.fetch = (url, options) => url === '/api/hybrid/status'
                ? new Promise((resolve, reject) => options.signal.addEventListener(
                    'abort', () => reject(options.signal.reason), { once: true }))
                : originalFetch(url, options);
        """)
        page.goto(origin + "/hybrid-room.html?task=task_stream")
        expect(page.locator("[data-hybrid-provider]")).to_have_text("页面初始化失败")
        expect(page.locator("[data-hybrid-status]")).to_contain_text("连接检查超时")
        browser.close()
    server.shutdown()
    server.server_close()
    print("PASS: continuous microphone during playback, immediate chunks, interrupt, mute/resume and save")


if __name__ == "__main__":
    main()
