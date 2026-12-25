// Pure signal code, shared by index.html and test.mjs.

// ESP32 framing: A0 start, A1 stop, A2 escape (next byte ^ FF), 16-bit big-endian PCM; 'O' answers a ping.
export function createDecoder({ onPong, onSamples, onStop }) {
  let streaming = false, escaped = false, hi = -1, dc = null;
  return bytes => {
    let out = [];
    const flush = () => { if (out.length) onSamples(Float32Array.from(out)); out = []; };
    for (let b of bytes) {
      if (b === 0xA0) { flush(); streaming = true; escaped = false; hi = -1; dc = null; continue; }
      if (!streaming) { if (b === 0x4F) onPong(); continue; }
      if (b === 0xA1) { flush(); streaming = false; onStop(); continue; }
      if (b === 0xA2) { escaped = true; continue; }
      if (escaped) { b ^= 0xFF; escaped = false; }
      if (hi < 0) { hi = b; continue; }
      const s = ((hi << 8 | b) << 16 >> 16) / 32768;
      hi = -1;
      // The mic idles near 1.25 V, not the ADC's midpoint, so track and remove that offset (~1 Hz).
      dc = dc === null ? s : dc + (s - dc) * 0.001;
      out.push(s - dc);
    }
    flush();
  };
}

// 16-bit PCM. Turns the audio down if a peak passes full scale, never up.
export function encodeWav(channels, rate) {
  const n = channels.length, len = channels[0].length, v = new DataView(new ArrayBuffer(44 + len * n * 2));
  const text = (at, s) => [...s].forEach((c, i) => v.setUint8(at + i, c.charCodeAt(0)));
  text(0, 'RIFF'); v.setUint32(4, 36 + len * n * 2, true); text(8, 'WAVEfmt ');
  v.setUint32(16, 16, true); v.setUint16(20, 1, true); v.setUint16(22, n, true);
  v.setUint32(24, rate, true); v.setUint32(28, rate * n * 2, true); v.setUint16(32, n * 2, true); v.setUint16(34, 16, true);
  text(36, 'data'); v.setUint32(40, len * n * 2, true);
  let peak = 1;
  for (const c of channels) for (const s of c) if (Math.abs(s) > peak) peak = Math.abs(s);
  for (let i = 0, at = 44; i < len; i++) for (const c of channels) { v.setInt16(at, Math.round(c[i] / peak * 32767), true); at += 2; }
  return v.buffer;
}

// dB to turn down so the loudest boosted peak still fits below full scale.
export const headroom = (boostDb, sourcePeak) => Math.max(0, boostDb + 20 * Math.log10(Math.max(sourcePeak, 1e-6)));
