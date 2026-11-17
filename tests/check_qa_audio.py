"""Check that QA preview centers both speakers without changing source tracks."""

from pathlib import Path

from playwright.sync_api import sync_playwright


def main() -> None:
    """Exercise the real preview audio graph with separate source channels."""
    source = (Path(__file__).resolve().parents[1] / "prototypes/assets/live.js").read_text(encoding="utf-8")
    with sync_playwright() as p:
        browser = p.chromium.launch(channel="msedge", headless=True)
        page = browser.new_page()
        page.set_content('<audio data-live-audio controls></audio>')
        page.add_script_tag(content="""
            window.AudioContext = class extends OfflineAudioContext {
                constructor() { super(2, 480, 24000); window.previewContext = this; }
                createMediaElementSource() {
                    const source = this.createBufferSource();
                    const buffer = this.createBuffer(2, 480, 24000);
                    buffer.getChannelData(0).fill(0.4, 0, 160);
                    buffer.getChannelData(1).fill(0.8, 160, 320);
                    buffer.getChannelData(0).fill(0.4, 320);
                    buffer.getChannelData(1).fill(0.8, 320);
                    source.buffer = buffer;
                    source.start();
                    return source;
                }
                resume() { return Promise.resolve(); }
            };
        """)
        page.add_script_tag(content=source)
        result = page.evaluate("""async () => {
            activeSession = { tracks: { duration_ms: 20, tracks: { mix: { url: '/mix.wav' } } } };
            setupAudio();
            document.querySelector('audio').dispatchEvent(new Event('play'));
            const rendered = await previewContext.startRendering();
            const left = rendered.getChannelData(0), right = rendered.getChannelData(1);
            return { left: [left[80], left[240], left[400]],
                     right: [right[80], right[240], right[400]] };
        }""")
        for channel in (result["left"], result["right"]):
            assert all(abs(actual - expected) < 1e-6 for actual, expected in zip(channel, [0.2, 0.4, 0.6])), result
        browser.close()
    print("PASS: both speakers and overlap play identically in both ears")


if __name__ == "__main__":
    main()
