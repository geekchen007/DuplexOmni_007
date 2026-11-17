"""Opt-in live Doubao/browser smoke using generated audio and temporary storage.

Run manually: python tests/check_duplex_live.py. Makes a billable model call.
"""

import json
import os
import subprocess
import sys
import time
import wave
from pathlib import Path
from tempfile import TemporaryDirectory
from urllib.request import urlopen

from playwright.sync_api import expect, sync_playwright


def main() -> None:
    """Validate the complete browser/worklet/backend/native streaming path."""
    root = Path(__file__).resolve().parents[1]
    origin = "http://127.0.0.1:19879"
    wav = root / "runtime/smoke_doubao/test_16k.wav"
    if not wav.is_file():
        raise SystemExit("Requires an existing non-personal test WAV")
    with TemporaryDirectory(prefix="duplex-live-") as temporary:
        simulated_mic = Path(temporary) / "microphone.wav"
        with wave.open(str(wav), "rb") as source:
            params = source.getparams()
            pcm = source.readframes(source.getnframes())
        with wave.open(str(simulated_mic), "wb") as output:
            output.setparams(params)
            output.writeframes(bytes(32_000) + pcm + bytes(32_000 * 6))
        environment = {**os.environ, "PIPELINE_RUNTIME_DIR": temporary}
        process = subprocess.Popen(
            [sys.executable, "-m", "uvicorn", "server.main:app", "--host", "127.0.0.1", "--port", "19879"],
            cwd=root, env=environment, stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            creationflags=subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0,
        )
        try:
            for _ in range(60):
                try:
                    with urlopen(origin + "/api/health", timeout=1) as response:
                        if response.status == 200:
                            break
                except OSError:
                    time.sleep(0.1)
            with sync_playwright() as p:
                browser = p.chromium.launch(channel="msedge", headless=True, args=[
                    "--use-fake-device-for-media-stream", "--use-fake-ui-for-media-stream",
                    f"--use-file-for-fake-audio-capture={simulated_mic}",
                    "--autoplay-policy=no-user-gesture-required", "--mute-audio",
                ])
                context = browser.new_context(permissions=["microphone"])
                task_response = context.request.post(origin + "/api/tasks", data={
                    "title": "Temporary live stream verification", "mode": "混合生产",
                    "scenario": "Please converse naturally in Chinese, answer briefly and ask one question.",
                })
                assert task_response.ok, task_response.status
                task = task_response.json()
                page = context.new_page()
                received, sent, errors = [], [], []

                def connected(ws):
                    ws.on("framereceived", lambda event: received.append(json.loads(event)))
                    ws.on("framesent", lambda event: sent.append(event))

                page.on("websocket", connected)
                page.on("pageerror", lambda error: errors.append(str(error)))
                page.goto(origin + f"/hybrid-room.html?task={task['id']}")
                expect(page.locator("[data-hybrid-start]")).to_be_enabled()
                page.locator("[data-hybrid-start]").click()
                expect(page.locator("[data-hybrid-finish]")).to_be_enabled(timeout=25_000)
                for _ in range(48):
                    page.wait_for_timeout(500)
                    if any(e.get("type") == "audio" and e.get("generation", 0) > 0 for e in received) and any(
                        e.get("type") == "transcript" and e.get("actor") == "user" and e.get("final") for e in received
                    ):
                        break
                assert any(e.get("type") == "audio" for e in received), page.locator("[data-hybrid-status]").inner_text()
                assert any(e.get("type") == "interrupt" for e in received)
                assert any(e.get("type") == "audio" and e.get("generation", 0) > 0 for e in received), "No native reply after natural user speech"
                assert any(e.get("type") == "transcript" and e.get("actor") == "user" and e.get("final") for e in received), {"events": [e.get("type") for e in received], "status": page.locator("[data-hybrid-status]").inner_text()}
                first_audio = next(i for i, e in enumerate(received) if e.get("type") == "audio")
                assert not any(e.get("event") == "response.output_audio.done" for e in received[:first_audio])
                assert sum(isinstance(e, bytes) for e in sent) > 100
                assert not errors, errors
                page.locator("[data-hybrid-finish]").click()
                page.wait_for_url("**/qa-workbench.html?session=*", timeout=20_000)
                session_id = page.url.split("session=")[1]
                result = context.request.get(origin + "/api/sessions/" + session_id).json()
                assert result["status"] == "in_review", {"status": result["status"], "error": result.get("error"), "meta": result["model_meta"]}
                assert result["model_meta"]["missing_playback_chunks"] == 0
                assert result["tracks"]["tracks"]["user"]["url"]
                assert result["tracks"]["tracks"]["assistant"]["url"]
                print("PASS: real Doubao + Edge/worklet + local websocket; audio before done; continuous input, natural ASR, interrupt, zero missing playback, saved dual tracks")
                print("COUNTS", {"input_frames": sum(isinstance(e, bytes) for e in sent), "audio_chunks": sum(e.get("type") == "audio" for e in received)})
                browser.close()
        finally:
            process.terminate()
            process.wait(timeout=15)


if __name__ == "__main__":
    main()
