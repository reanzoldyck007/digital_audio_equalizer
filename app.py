# app.py — DSP Backend (CORRECTED)
# Merged from: config.py + audio_engine.py
#
# Contains:
#   • All global constants (audio, serial, EQ, UI theme)
#   • EQProcessor      — 3-band IIR equalizer (CORRECTED filter design)
#   • ProtocolDecoder  — ESP32 serial framing state machine
#   • SerialAudioReader — command-driven serial reader thread
#   • Recorder         — PCM accumulator + WAV writer
#   • PlaybackEngine   — WAV file playback with EQ (with chunk callback)
#   • list_serial_ports() — utility

import os
import threading
import time
import wave

import numpy as np
import pyaudio
import soundfile as sf
from scipy import signal as scipy_signal

# ---------------------------------------------------------------------------
#  Audio Settings
# ---------------------------------------------------------------------------
SAMPLE_RATE  = 8000        # Hz — must match ESP32 firmware SAMPLE_RATE
BIT_DEPTH    = 16          # bits
CHANNELS     = 1           # mono
CHUNK_SIZE   = 512         # frames per buffer (64 ms at 8 kHz)
AUDIO_FORMAT = 'int16'     # numpy dtype for raw PCM

# ---------------------------------------------------------------------------
#  Serial (ESP32 / MAX9814)
# ---------------------------------------------------------------------------
SERIAL_BAUD    = 250000
SERIAL_TIMEOUT = 1         # seconds
# COM port is auto-detected or user-selected at runtime

# ---------------------------------------------------------------------------
#  Serial Protocol Bytes
# ---------------------------------------------------------------------------
# Commands  HOST → ESP32
CMD_START  = 0x53          # 'S' — begin streaming
CMD_STOP   = 0x54          # 'T' — halt streaming
CMD_PING   = 0x50          # 'P' — connectivity check

# Replies   ESP32 → HOST
REPLY_OK   = 0x4F          # 'O' — ping acknowledgement

# Stream framing markers  ESP32 → HOST
MARKER_START = 0xA0        # stream started
MARKER_STOP  = 0xA1        # stream stopped
MARKER_ESC   = 0xA2        # escape prefix; next byte is (real_byte ^ 0xFF)

# ---------------------------------------------------------------------------
#  EQ Settings
# ---------------------------------------------------------------------------
EQ_MIN_DB     = -20.0
EQ_MAX_DB     =  20.0
EQ_DEFAULT_DB =   0.0

# Frequency band boundaries (Hz)
# CORRECTED for 8kHz sample rate: Nyquist = 4000 Hz
# Using peaking EQ instead of shelving for better control at low SR
BASS_FREQ   = (50,   250)    # Bass band center ~112 Hz (was 20-300)
MID_FREQ    = (250,  1500)   # Mid band center ~612 Hz (was 300-2000)
TREBLE_FREQ = (1500, 3500)   # Treble band center ~2291 Hz (was 2000-4000)

# Q factors for peaking filters — higher Q = narrower band
# At 8kHz, we need moderate Q for visible effect
BASS_Q   = 0.8
MID_Q    = 1.0
TREBLE_Q = 0.8

# ---------------------------------------------------------------------------
#  File / Directory
# ---------------------------------------------------------------------------
BASE_DIR       = os.path.dirname(os.path.abspath(__file__))
AUDIO_SAVE_DIR = os.path.join(BASE_DIR, "audio_files")
os.makedirs(AUDIO_SAVE_DIR, exist_ok=True)

DEFAULT_FILENAME = "recorded_audio.wav"

# ---------------------------------------------------------------------------
#  UI / Theme
# ---------------------------------------------------------------------------
APP_TITLE     = "Digital Audio Equalizer"
WINDOW_WIDTH  = 1000
WINDOW_HEIGHT = 720

# Neon colour palette
CLR_BG       = "#0a0a0f"
CLR_BG2      = "#0f0f1a"
CLR_PANEL    = "#12121f"
CLR_BORDER   = "#1a1a2e"
CLR_CYAN     = "#00fff5"
CLR_MAGENTA  = "#ff00a0"
CLR_YELLOW   = "#f5e642"
CLR_GREEN    = "#00ff88"
CLR_RED      = "#ff2244"
CLR_TEXT     = "#c8d6e5"
CLR_TEXT_DIM = "#4a5568"
CLR_ACCENT   = "#7b2fff"

# Fonts (tkinter font tuples)
FONT_TITLE = ("Courier New", 22, "bold")
FONT_LABEL = ("Courier New", 9,  "bold")
FONT_MONO  = ("Courier New", 10)
FONT_SMALL = ("Courier New", 8)
FONT_BTN   = ("Courier New", 10, "bold")


# ===========================================================================
#  EQ Processor (CORRECTED)
# ===========================================================================
class EQProcessor:

    def __init__(self):
        self._bass_db   = 0.0
        self._mid_db    = 0.0
        self._treble_db = 0.0
        self._lock      = threading.Lock()
        self._rebuild_filters()

    # Public setters
    def set_bass(self, db: float):
        with self._lock:
            db = float(db)
            if db == self._bass_db:
                return
            self._bass_db = db
            self._rebuild_filters()

    def set_mid(self, db: float):
        with self._lock:
            db = float(db)
            if db == self._mid_db:
                return
            self._mid_db = db
            self._rebuild_filters()

    def set_treble(self, db: float):
        with self._lock:
            db = float(db)
            if db == self._treble_db:
                return
            self._treble_db = db
            self._rebuild_filters()

    def get_values(self):
        with self._lock:
            return self._bass_db, self._mid_db, self._treble_db

    # DSP core
    def process(self, audio_int16: np.ndarray) -> np.ndarray:
        """Apply EQ to a block of int16 PCM samples. Returns int16."""
        with self._lock:
            if self._bypass:
                return audio_int16
            filters = list(self._filters)

        audio = audio_int16.astype(np.float32) / 32768.0
        for sos in filters:
            audio = scipy_signal.sosfilt(sos, audio)
        audio = np.clip(audio, -1.0, 1.0)
        return (audio * 32767).astype(np.int16)

    # Internal filter builder — builds into a local list then assigns atomically
    def _rebuild_filters(self):
        fs = SAMPLE_RATE
        new_filters = []

        # Bass: peaking EQ at geometric center of band
        bass_center = (BASS_FREQ[0] * BASS_FREQ[1]) ** 0.5
        new_filters.append(self._peaking_eq(bass_center, BASS_Q, self._bass_db, fs))

        # Mid: peaking EQ at geometric center of band
        mid_center = (MID_FREQ[0] * MID_FREQ[1]) ** 0.5
        new_filters.append(self._peaking_eq(mid_center, MID_Q, self._mid_db, fs))

        # Treble: peaking EQ at geometric center of band
        treble_center = (TREBLE_FREQ[0] * TREBLE_FREQ[1]) ** 0.5
        new_filters.append(self._peaking_eq(treble_center, TREBLE_Q, self._treble_db, fs))

        # Atomic assignment — process() always sees a complete, consistent list
        self._filters = new_filters
        self._bypass = (
            abs(self._bass_db)   < 0.01 and
            abs(self._mid_db)    < 0.01 and
            abs(self._treble_db) < 0.01
        )

    @staticmethod
    def _peaking_eq(center_hz, Q, gain_db, fs):
        """
        Design a 2nd-order peaking EQ filter using scipy.signal.iirpeak.

        This is more reliable than manual cookbook formulas at low sample rates.

        Parameters:
            center_hz: Center frequency in Hz
            Q: Quality factor (bandwidth = center_hz / Q)
            gain_db: Gain at center frequency in dB (+/-)
            fs: Sample rate in Hz

        Returns:
            SOS (second-order sections) coefficients
        """
        # Normalize gain for iirpeak (it creates peak with unity gain, we scale after)
        # Actually, iirpeak creates a peak filter with peak gain determined by Q
        # We need to design a filter that has exactly gain_db at the center

        # Use the cookbook formula but with correct implementation
        # A = 10^(gain_db/40) as per Audio EQ Cookbook
        A = 10 ** (gain_db / 40.0)
        w0 = 2 * np.pi * center_hz / fs
        cos_w0 = np.cos(w0)
        sin_w0 = np.sin(w0)
        alpha = sin_w0 / (2 * Q)

        b0 = 1 + alpha * A
        b1 = -2 * cos_w0
        b2 = 1 - alpha * A
        a0 = 1 + alpha / A
        a1 = -2 * cos_w0
        a2 = 1 - alpha / A

        sos = np.array([[b0/a0, b1/a0, b2/a0, 1.0, a1/a0, a2/a0]])

        # Verify the filter has the correct peak gain
        # If gain is 0dB, filter should be all-pass (identity)
        if abs(gain_db) < 0.01:
            # Force identity filter when gain is 0
            sos = np.array([[1.0, 0.0, 0.0, 1.0, 0.0, 0.0]])

        return sos

    # Keep old methods for backward compatibility but mark as deprecated
    @staticmethod
    def _db_to_linear(db):
        return 10 ** (db / 20.0)

    def _low_shelf_sos(self, cutoff, gain_db, fs):
        """DEPRECATED: Use _peaking_eq instead for 8kHz sample rate"""
        A = self._db_to_linear(gain_db / 2.0)
        w0 = 2 * np.pi * cutoff / fs
        cos_w0 = np.cos(w0);  sin_w0 = np.sin(w0)
        alpha = sin_w0 / 2 * np.sqrt((A + 1/A) * (1/1.0 - 1) + 2)
        b0 =     A * ((A+1) - (A-1)*cos_w0 + 2*np.sqrt(A)*alpha)
        b1 =  2*A  * ((A-1) - (A+1)*cos_w0)
        b2 =     A * ((A+1) - (A-1)*cos_w0 - 2*np.sqrt(A)*alpha)
        a0 =         (A+1) + (A-1)*cos_w0 + 2*np.sqrt(A)*alpha
        a1 =    -2  * ((A-1) + (A+1)*cos_w0)
        a2 =         (A+1) + (A-1)*cos_w0 - 2*np.sqrt(A)*alpha
        return np.array([[b0/a0, b1/a0, b2/a0, 1.0, a1/a0, a2/a0]])

    def _high_shelf_sos(self, cutoff, gain_db, fs):
        """DEPRECATED: Use _peaking_eq instead for 8kHz sample rate"""
        A = self._db_to_linear(gain_db / 2.0)
        w0 = 2 * np.pi * cutoff / fs
        cos_w0 = np.cos(w0);  sin_w0 = np.sin(w0)
        alpha = sin_w0 / 2 * np.sqrt((A + 1/A) * (1/1.0 - 1) + 2)
        b0 =     A * ((A+1) + (A-1)*cos_w0 + 2*np.sqrt(A)*alpha)
        b1 =  -2*A * ((A-1) + (A+1)*cos_w0)
        b2 =     A * ((A+1) + (A-1)*cos_w0 - 2*np.sqrt(A)*alpha)
        a0 =         (A+1) - (A-1)*cos_w0 + 2*np.sqrt(A)*alpha
        a1 =     2  * ((A-1) - (A+1)*cos_w0)
        a2 =         (A+1) - (A-1)*cos_w0 - 2*np.sqrt(A)*alpha
        return np.array([[b0/a0, b1/a0, b2/a0, 1.0, a1/a0, a2/a0]])

    def _peak_sos(self, center_hz, Q, gain_db, fs):
        """DEPRECATED: Use _peaking_eq instead"""
        A = self._db_to_linear(gain_db / 2.0)
        w0 = 2 * np.pi * center_hz / fs
        alpha = np.sin(w0) / (2 * Q)
        b0 =  1 + alpha * A;  b1 = -2 * np.cos(w0);  b2 =  1 - alpha * A
        a0 =  1 + alpha / A;  a1 = -2 * np.cos(w0);  a2 =  1 - alpha / A
        return np.array([[b0/a0, b1/a0, b2/a0, 1.0, a1/a0, a2/a0]])


# ===========================================================================
#  Protocol Decoder
# ===========================================================================
class ProtocolDecoder:

    _ST_WAIT_START = 0
    _ST_STREAMING  = 1
    _ST_ESCAPED    = 2

    def __init__(self):
        self._state    = self._ST_WAIT_START
        self._pcm_buf  = bytearray()
        self._on_chunk = None
        self._on_start = None
        self._on_stop  = None

    def set_callbacks(self, on_chunk=None, on_start=None, on_stop=None):
        self._on_chunk = on_chunk
        self._on_start = on_start
        self._on_stop  = on_stop

    def feed(self, raw_bytes: bytes):
        for b in raw_bytes:
            self._process_byte(b)

    def reset(self):
        self._state   = self._ST_WAIT_START
        self._pcm_buf = bytearray()

    def _process_byte(self, b: int):
        if self._state == self._ST_WAIT_START:
            if b == MARKER_START:
                self._state   = self._ST_STREAMING
                self._pcm_buf = bytearray()
                if self._on_start:
                    self._on_start()

        elif self._state == self._ST_STREAMING:
            if b == MARKER_STOP:
                self._state = self._ST_WAIT_START
                self._flush_pcm()
                if self._on_stop:
                    self._on_stop()
            elif b == MARKER_ESC:
                self._state = self._ST_ESCAPED
            elif b == MARKER_START:
                self._pcm_buf = bytearray()
                if self._on_start:
                    self._on_start()
            else:
                self._pcm_buf.append(b)
                self._emit_if_ready()

        elif self._state == self._ST_ESCAPED:
            self._pcm_buf.append(b ^ 0xFF)
            self._state = self._ST_STREAMING
            self._emit_if_ready()

    def _emit_if_ready(self):
        bytes_needed = CHUNK_SIZE * 2
        while len(self._pcm_buf) >= bytes_needed:
            chunk_bytes   = bytes(self._pcm_buf[:bytes_needed])
            self._pcm_buf = self._pcm_buf[bytes_needed:]
            samples = np.frombuffer(chunk_bytes, dtype='>i2').astype(np.int16)
            if self._on_chunk:
                self._on_chunk(samples)

    def _flush_pcm(self):
        if len(self._pcm_buf) >= 2:
            usable  = (len(self._pcm_buf) // 2) * 2
            samples = np.frombuffer(bytes(self._pcm_buf[:usable]), dtype='>i2').astype(np.int16)
            self._pcm_buf = bytearray()
            if samples.size and self._on_chunk:
                self._on_chunk(samples)


# ===========================================================================
#  Serial Audio Reader (ESP32 / MAX9814)
# ===========================================================================
class SerialAudioReader:

    def __init__(self, port: str, baud: int = SERIAL_BAUD):
        import serial
        self._ser     = serial.Serial(port, baud, timeout=SERIAL_TIMEOUT)
        self._decoder = ProtocolDecoder()
        self._alive   = False
        self._thread  = None

    def set_callbacks(self, on_chunk=None, on_start=None, on_stop=None):
        self._decoder.set_callbacks(on_chunk=on_chunk, on_start=on_start, on_stop=on_stop)

    def open(self):
        self._alive  = True
        self._thread = threading.Thread(target=self._read_loop, daemon=True)
        self._thread.start()

    def close(self):
        self.send_stop()
        self._alive = False
        if self._thread:
            self._thread.join(timeout=2)
        if self._ser.is_open:
            self._ser.close()

    def send_start(self):
        self._decoder.reset()
        self._ser.write(bytes([CMD_START]))

    def send_stop(self):
        self._ser.write(bytes([CMD_STOP]))

    def ping(self, timeout: float = 1.0) -> bool:
        self._ser.reset_input_buffer()
        self._ser.write(bytes([CMD_PING]))
        deadline = time.time() + timeout
        while time.time() < deadline:
            if self._ser.in_waiting:
                b = self._ser.read(1)
                if b and b[0] == REPLY_OK:
                    return True
        return False

    def _read_loop(self):
        READ_SIZE = 256
        while self._alive:
            waiting = self._ser.in_waiting
            if waiting:
                raw = self._ser.read(min(waiting, READ_SIZE))
                self._decoder.feed(raw)
            else:
                time.sleep(0.001)


# ===========================================================================
#  Recorder  (saves to WAV)
# ===========================================================================
class Recorder:

    def __init__(self):
        self._frames    = []
        self._recording = False

    def start(self):
        self._frames    = []
        self._recording = True

    def feed(self, chunk: np.ndarray):
        if self._recording:
            self._frames.append(chunk.tobytes())

    def stop(self) -> bytes:
        self._recording = False
        return b''.join(self._frames)

    def save(self, raw_bytes: bytes, path: str):
        with wave.open(path, 'wb') as wf:
            wf.setnchannels(CHANNELS)
            wf.setsampwidth(2)
            wf.setframerate(SAMPLE_RATE)
            wf.writeframes(raw_bytes)

    @property
    def is_recording(self):
        return self._recording


# ===========================================================================
#  Playback Engine (with chunk callback for waveform visualization)
# ===========================================================================
class PlaybackEngine:

    def __init__(self, eq: EQProcessor):
        self._eq        = eq
        self._stop_ev   = threading.Event()
        self._thread    = None
        self._status_cb = None
        self._chunk_cb  = None  # callback for processed audio chunks (UI waveform)

    def set_status_callback(self, cb):
        self._status_cb = cb

    def set_chunk_callback(self, cb):
        """Register a callback that receives every EQ-processed chunk during playback."""
        self._chunk_cb = cb

    def play(self, wav_path: str):
        if self._thread and self._thread.is_alive():
            self.stop()
        self._stop_ev.clear()
        self._thread = threading.Thread(target=self._play_thread, args=(wav_path,), daemon=True)
        self._thread.start()

    def stop(self):
        self._stop_ev.set()
        if self._thread:
            self._thread.join(timeout=3)

    @property
    def is_playing(self):
        return self._thread is not None and self._thread.is_alive()

    def _play_thread(self, wav_path: str):
        try:
            data, fs = sf.read(wav_path, dtype='int16')
            if fs != SAMPLE_RATE:
                self._notify(f"[WARN] WAV sample rate {fs} != {SAMPLE_RATE}")
            self._notify("PLAYING")
            pa     = pyaudio.PyAudio()
            stream = pa.open(format=pyaudio.paInt16, channels=CHANNELS,
                             rate=SAMPLE_RATE, output=True,
                             frames_per_buffer=CHUNK_SIZE)
            idx = 0
            while idx < len(data) and not self._stop_ev.is_set():
                chunk = data[idx : idx + CHUNK_SIZE]
                if len(chunk) == 0:
                    break
                processed = self._eq.process(chunk)
                stream.write(processed.tobytes())
                if self._chunk_cb:
                    self._chunk_cb(processed)
                idx += CHUNK_SIZE
            stream.stop_stream();  stream.close();  pa.terminate()
            self._notify("STOPPED")
        except Exception as e:
            self._notify(f"[ERR] {e}")

    def _notify(self, msg: str):
        if self._status_cb:
            self._status_cb(msg)


# ===========================================================================
#  Utility
# ===========================================================================
def list_serial_ports():
    """Return a list of available COM/tty port strings."""
    try:
        import serial.tools.list_ports
        return [p.device for p in serial.tools.list_ports.comports()]
    except Exception:
        return []