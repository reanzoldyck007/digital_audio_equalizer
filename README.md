# EQ Studio

![EQ Studio with the More bass sound on](docs/screenshot.png)

A three-band equalizer that runs in the browser. Open an audio file or record from an ESP32 microphone, shape the sound by dragging the response curve, and export a WAV.

## Run it

Browsers only load the page from a web server, not by double-clicking the file:

```bash
python -m http.server 8000
```

Then open http://localhost:8000. `python ui.py` also serves it, at http://localhost:8765.

## Deploy it

Live at https://eq-studio.vercel.app (Vercel project `eq-studio`).

Upload `index.html` and `signal.js` to any static host. Nothing else is needed. The host must use HTTPS, or the browser will not allow the ESP32 connection.

Do not upload the songs in this folder unless you have the rights to distribute them.

## Use it

- Press play to hear the built-in demo beat, or use **Open audio** (or drop a file on the page) for your own. Files stay on the visitor's computer.
- Tap a sound (**More bass**, **Clear voice**, **Old radio** and so on) and the faders move to it. **Flat** sets every band back to zero.
- **Drag a point** up to boost, down to cut, sideways to change its frequency. Double-click it to reset it. The faders and the numbers beside them do the same.
- **Hear original** switches the EQ off to compare.
- The meters beside the faders show the level of each side. Red means it is within 3 dB of the maximum.
- **Export WAV** saves your track with the current sound applied. It appears once you open a file or make a recording.
- Space plays and pauses.

### ESP32 microphone

Needs Chrome or Edge on a computer. Flash `esp32_firmware/esp32_firmware.ino`, wire a MAX9814 to GPIO34, then press **Connect ESP32** and **Record**. Recordings are kept without EQ, so you can keep adjusting afterwards.

## How it works

| Band | Default | Range | Q |
|------|---------|-------|---|
| Bass | 100 Hz | 40-250 Hz | 0.8 |
| Mid | 700 Hz | 250-2000 Hz | 1.0 |
| Treble | 5000 Hz | 2-12 kHz | 0.8 |

Each band is a peaking filter with up to 20 dB of boost or cut. Boosts that would clip are turned down first by just enough to fit. Playback runs up to 9 dB below full volume so that boosts sound louder instead of making everything else quieter; exports are not lowered by this. ESP32 recordings are sampled at 8 kHz, so they hold nothing above 4 kHz and the treble range stops at 3.5 kHz.

The ESP32 streams 16-bit mono at 250,000 baud. Commands: `0x53` start, `0x54` stop, `0x50` ping. Framing: `0xA0` start, `0xA1` stop, `0xA2` escape (next byte XOR `0xFF`).

## Files

- `index.html`: the interface and audio graph
- `signal.js`: ESP32 decoding, WAV writing and headroom
- `test.mjs`: checks for `signal.js` (`node test.mjs`)
- `esp32_firmware/`: microphone firmware
- `app.py`, `ui.py`, `eq_studio_ui.html`: the original Python version. The page no longer uses its audio code.
