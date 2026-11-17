const assert = require("node:assert/strict");
const fs = require("node:fs");
const vm = require("node:vm");
let Processor;
const messages = [];
const context = vm.createContext({
  AudioWorkletProcessor: class { constructor() { this.port = { postMessage: (message) => messages.push(message) }; } },
  registerProcessor: (_name, cls) => { Processor = cls; }, currentFrame: 0,
});
vm.runInContext(fs.readFileSync("prototypes/assets/capture-worklet.js", "utf8"), context);
const processor = new Processor();
processor.port.onmessage({ data: "start" });
for (let i = 0; i < 4; i++) {
  context.currentFrame = i * 128;
  processor.process([[new Float32Array(128).fill(i === 0 ? -2 : 2)]]);
}
assert.equal(messages.length, 1);
assert.equal(messages[0].buffer.byteLength, 640);
assert.equal(messages[0].startFrame, 0);
assert.equal(new DataView(messages[0].buffer).getInt16(0, true), -32768);
assert.equal(new DataView(messages[0].buffer).getInt16(256, true), 32767);
processor.port.onmessage({ data: "stop" });
assert.equal(messages[1].startFrame, 320);
assert.equal(new DataView(messages[1].buffer).getInt16(500, true), 0);
assert.equal(messages[2].type, "stopped");
processor.process([[new Float32Array(128)]]);
assert.equal(messages.length, 3);
console.log("PASS: 20 ms PCM frames, clipping, clock, partial flush and mute");
