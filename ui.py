# ui.py — EQ Studio Web UI Bridge
#
# Replaces the old tkinter frontend with the eq_studio_ui.html webapp.
# All audio/DSP logic lives in app.py (unchanged).
# This file:
#   1. Starts a Flask REST API on http://localhost:8765
#   2. Serves index.html (+ signal.js) at http://localhost:8765/
#   3. Opens that URL in the system default browser
#
# REST endpoints consumed by the HTML:
#   GET  /               → serve HTML
#   GET  /ports          → list serial ports
#   POST /connect        → open serial port   { port }
#   POST /disconnect     → close serial port
#   POST /start_rec      → begin recording
#   POST /stop_rec       → stop recording     → { success, duration }
#   GET  /play           → play loaded audio
#   GET  /stop_play      → stop playback
#   GET  /save           → save to audio_files/recorded_audio.wav
#   POST /load_file      → receive WAV samples from browser { name, samples, sampleRate, ... }
#   POST /eq             → update EQ bands    { bass, mid, treble }
#   GET  /waveform       → return latest PCM chunk for waveform display
#
# FIX (2026-06-27):
#   stop_rec no longer destroys _serial_reader — the serial port stays open
#   across multiple record cycles so Start Recording works after the first Stop.
#   start_rec now calls send_start() before open() so the decoder is reset
#   before the read thread begins consuming bytes.
#   SerialAudioReader.open() guards against double-starting the read thread.

import os
import sys
import time
import tempfile
import threading
import webbrowser
import collections

import numpy as np
from flask import Flask, request, jsonify, send_from_directory
from flask_cors import CORS

# All DSP/serial logic
import app as dsp

# ---------------------------------------------------------------------------
#  Patched SerialAudioReader.open() — safe to call multiple times,
#  resets decoder before spawning the read thread.
#  We monkey-patch app.SerialAudioReader so app.py itself stays unmodified.
# ---------------------------------------------------------------------------
_original_SAR_open = dsp.SerialAudioReader.open

def _patched_open(self):
    """Guard against double-start; reset decoder before the thread runs."""
    if self._alive:
        return                          # already reading — do nothing
    self._decoder.reset()
    self._alive  = True
    self._thread = threading.Thread(target=self._read_loop, daemon=True)
    self._thread.start()

dsp.SerialAudioReader.open = _patched_open


# ---------------------------------------------------------------------------
#  Global state
# ---------------------------------------------------------------------------
_recorder      = dsp.Recorder()
_eq            = dsp.EQProcessor()
_playback      = dsp.PlaybackEngine(_eq)
_serial_reader = None
_raw_recorded  = None          # bytes — last complete recording
_loaded_wav    = ""            # path to the file ready to play
_TEMP_WAV      = os.path.join(tempfile.gettempdir(), "eq_studio_preview.wav")

# Small ring-buffer of the latest PCM int16 samples for the /waveform poll
_wave_lock   = threading.Lock()
_wave_ring   = collections.deque(maxlen=2048)   # float32 normalised samples

def _push_waveform(chunk: np.ndarray):
    """Push int16 PCM chunk into the ring buffer (called from audio threads)."""
    floats = chunk.astype(np.float32) / 32768.0
    with _wave_lock:
        _wave_ring.extend(floats.tolist())

def _on_playback_chunk(chunk: np.ndarray):
    _push_waveform(chunk)

def _on_serial_chunk(chunk: np.ndarray):
    processed = _eq.process(chunk)
    _recorder.feed(processed)
    _push_waveform(processed)

_playback.set_chunk_callback(_on_playback_chunk)

# ---------------------------------------------------------------------------
#  Flask app
# ---------------------------------------------------------------------------
HERE  = os.path.dirname(os.path.abspath(__file__))
flask = Flask(__name__, static_folder=HERE)
CORS(flask)   # allow same-machine browser requests


@flask.route("/")
def index():
    return send_from_directory(HERE, "index.html")


@flask.route("/signal.js")
def signal_js():
    # Windows can map .js to text/plain, which browsers refuse for modules.
    return send_from_directory(HERE, "signal.js", mimetype="text/javascript")


@flask.route("/ports")
def ports():
    return jsonify(ports=dsp.list_serial_ports())


@flask.route("/connect", methods=["POST"])
def connect():
    global _serial_reader
    data = request.get_json(force=True, silent=True) or {}
    port = data.get("port", "").strip()
    if not port:
        return jsonify(success=False, error="No port specified")
    try:
        if _serial_reader:
            _serial_reader.close()
            _serial_reader = None
        _serial_reader = dsp.SerialAudioReader(port)
        _serial_reader.set_callbacks(on_chunk=_on_serial_chunk)
        return jsonify(success=True, port=port)
    except Exception as exc:
        _serial_reader = None
        return jsonify(success=False, error=str(exc))


@flask.route("/disconnect", methods=["POST", "GET"])
def disconnect():
    global _serial_reader
    if _serial_reader:
        _serial_reader.close()
        _serial_reader = None
    return jsonify(success=True)


@flask.route("/start_rec", methods=["POST", "GET"])
def start_rec():
    global _serial_reader
    if not _serial_reader:
        return jsonify(success=False, error="Not connected to ESP32")
    try:
        _recorder.start()
        with _wave_lock:
            _wave_ring.clear()
        # FIX: send_start() (which resets the decoder) before open() starts
        # the read thread, so no bytes are consumed before the decoder is ready.
        _serial_reader.send_start()
        _serial_reader.open()
        return jsonify(success=True)
    except Exception as exc:
        return jsonify(success=False, error=str(exc))


@flask.route("/stop_rec", methods=["POST", "GET"])
def stop_rec():
    global _raw_recorded, _loaded_wav
    # FIX: stop the read thread and tell ESP32 to halt streaming,
    # but keep _serial_reader alive so the next Start Recording works
    # without needing to reconnect.
    if _serial_reader:
        _serial_reader.send_stop()      # tell ESP32 to stop sending
        _serial_reader._alive = False   # signal read thread to exit
        if _serial_reader._thread:
            _serial_reader._thread.join(timeout=2)
        _serial_reader._thread = None

    _raw_recorded = _recorder.stop()
    if not _raw_recorded:
        return jsonify(success=True, duration=0)
    duration = len(_raw_recorded) / (dsp.SAMPLE_RATE * 2)
    _recorder.save(_raw_recorded, _TEMP_WAV)
    _loaded_wav = _TEMP_WAV
    return jsonify(success=True, duration=duration)


@flask.route("/play", methods=["POST", "GET"])
def play():
    global _loaded_wav
    if not _loaded_wav or not os.path.isfile(_loaded_wav):
        return jsonify(success=False, error="No audio file loaded")
    _playback.play(_loaded_wav)
    return jsonify(success=True)


@flask.route("/stop_play", methods=["POST", "GET"])
def stop_play():
    _playback.stop()
    return jsonify(success=True)


@flask.route("/save", methods=["POST", "GET"])
def save():
    global _raw_recorded
    if not _raw_recorded:
        return jsonify(success=False, error="Nothing recorded yet")
    os.makedirs(dsp.AUDIO_SAVE_DIR, exist_ok=True)
    path = os.path.join(dsp.AUDIO_SAVE_DIR, dsp.DEFAULT_FILENAME)
    _recorder.save(_raw_recorded, path)
    return jsonify(success=True, path=path)


@flask.route("/load_file", methods=["POST"])
def load_file():
    """Receive WAV samples uploaded directly from the browser file picker."""
    global _raw_recorded, _loaded_wav
    data = request.get_json(force=True, silent=True) or {}
    samples_list = data.get("samples")
    name         = data.get("name", "uploaded.wav")
    if not samples_list:
        return jsonify(success=False, error="No samples received")
    try:
        samples = np.array(samples_list, dtype=np.int16)
        raw     = samples.tobytes()
        path    = os.path.join(tempfile.gettempdir(), f"eq_studio_{name}")
        _recorder.save(raw, path)
        _loaded_wav   = path
        _raw_recorded = raw
        return jsonify(success=True, name=name, duration=len(samples)/dsp.SAMPLE_RATE)
    except Exception as exc:
        return jsonify(success=False, error=str(exc))


@flask.route("/eq", methods=["POST"])
def set_eq():
    data = request.get_json(force=True, silent=True) or {}
    try:
        bass   = float(data.get("bass",   0))
        mid    = float(data.get("mid",    0))
        treble = float(data.get("treble", 0))
        _eq.set_bass(bass)
        _eq.set_mid(mid)
        _eq.set_treble(treble)
        return jsonify(success=True)
    except Exception as exc:
        return jsonify(success=False, error=str(exc))


@flask.route("/waveform")
def waveform():
    """Return the latest buffered PCM samples as int16 list for the JS waveform."""
    with _wave_lock:
        samples = np.array(_wave_ring, dtype=np.float32)
        _wave_ring.clear()
    # Convert normalised float back to int16 range so JS can reuse its existing path
    int16 = (samples * 32767).astype(np.int16)
    return jsonify(samples=int16.tolist())


# ---------------------------------------------------------------------------
#  Entry Point
# ---------------------------------------------------------------------------
PORT = 8765

def _open_browser():
    time.sleep(0.8)   # give Flask a moment to bind
    webbrowser.open(f"http://localhost:{PORT}/")

if __name__ == "__main__":
    sys.path.insert(0, HERE)
    print(f"[EQ Studio]  Starting API on http://localhost:{PORT}/")
    print( "[EQ Studio]  Opening browser... (Ctrl-C to quit)")
    threading.Thread(target=_open_browser, daemon=True).start()
    flask.run(host="localhost", port=PORT, debug=False, use_reloader=False, threaded=True)
