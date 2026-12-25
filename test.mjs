// Run with: node test.mjs
import assert from 'node:assert/strict';
import { createDecoder, encodeWav, headroom } from './signal.js';

// Encode exactly as the firmware does.
const frame = samples => [0xA0, ...samples.flatMap(s => [s >> 8 & 255, s & 255]).flatMap(b => b >= 0xA0 && b <= 0xA2 ? [0xA2, b ^ 0xFF] : [b]), 0xA1];

function run(bytes, size) {
  const got = [], events = [];
  const feed = createDecoder({ onPong: () => events.push('pong'), onStop: () => events.push('stop'), onSamples: s => got.push(...s) });
  for (let i = 0; i < bytes.length; i += size) feed(Uint8Array.from(bytes.slice(i, i + size)));
  return { got, events };
}

// Marker-valued bytes, both signs, and reads split at every possible place.
const samples = [0, 0xA0, 0x00A1, -24159, -32768, 32767, 0x4F4F];
for (let size = 1; size < 20; size++) {
  const { got, events } = run([0x4F, ...frame(samples)], size);
  assert.deepEqual(events, ['pong', 'stop']);
  assert.equal(got.length, samples.length);
  got.forEach((v, i) => assert.ok(Math.abs(v - samples[i] / 32768) < 0.005, `sample ${i}`));
}
// A constant offset, as the MAX9814 produces, comes out silent.
assert.ok(run(frame(Array(500).fill(-8768)), 64).got.every(v => Math.abs(v) < 1e-6));

const wav = new DataView(encodeWav([Float32Array.of(0, 2), Float32Array.of(-1, 0)], 48000));
assert.equal(wav.byteLength, 52);
assert.equal(wav.getUint32(24, true), 48000);
assert.deepEqual([44, 46, 48, 50].map(i => wav.getInt16(i, true)), [0, -16383, 32767, 0]);

assert.equal(headroom(12, 1), 12);
assert.equal(headroom(6, 0.1), 0);
console.log('ok');
