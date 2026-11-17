/* The browser capture context resamples microphone input to 16 kHz. */
class PcmCapture extends AudioWorkletProcessor {
  constructor() {
    super();
    this.active = false;
    this.frame = new ArrayBuffer(640);
    this.count = 0;
    this.port.onmessage = ({ data }) => {
      if (data === "start") { this.active = true; this.count = 0; }
      if (data === "stop") {
        this.active = false;
        if (this.count) this.emit();
        this.port.postMessage({ type: "stopped" });
      }
    };
  }
  emit() {
    this.port.postMessage({ type: "pcm", startFrame: this.startFrame, buffer: this.frame }, [this.frame]);
    this.frame = new ArrayBuffer(640);
    this.count = 0;
  }
  process(inputs) {
    const input = inputs[0]?.[0];
    if (!this.active || !input) return true;
    for (let i = 0; i < input.length; i++) {
      if (!this.count) this.startFrame = currentFrame + i;
      const value = Math.max(-1, Math.min(1, input[i]));
      new DataView(this.frame).setInt16(this.count * 2, Math.round(value * (value < 0 ? 32768 : 32767)), true);
      if (++this.count === 320) this.emit();
    }
    return true;
  }
}
registerProcessor("pcm-capture", PcmCapture);
