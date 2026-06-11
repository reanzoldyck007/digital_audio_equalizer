# EQ Studio 🎛️

A real-time digital audio equalizer with ESP32 hardware integration, featuring a modern web-based control interface and professional 3-band parametric EQ processing.

![EQ Studio UI](docs/screenshot.png)

## Features

- **3-Band Parametric EQ** — Independently control Bass (50–250 Hz), Mid (250 Hz–1.5 kHz), and Treble (1.5–3.5 kHz) with ±20 dB gain
- **Real-time Visualization** — Live frequency response curve and waveform display
- **ESP32 Integration** — Stream audio from ESP32 + MAX9814 microphone via serial protocol
- **Web-Based UI** — Modern cyberpunk-inspired interface served locally via Flask
- **Audio Pipeline** — Record, playback, and save WAV files with EQ processing
- **File Support** — Open and resample WAV/MP3 files for playback and EQ adjustment

## Architecture

```
┌─────────────┐      Serial (250k baud)      ┌─────────────┐
│   ESP32     │ ◄────────────────────────────► │  Python     │
│  + MAX9814  │   Custom framing protocol      │   Backend   │
└─────────────┘                                │  (Flask)    │
                                               └──────┬──────┘
                                                      │
                                               ┌──────┴──────┐
                                               │  Web UI     │
                                               │  (HTML5/JS) │
                                               └─────────────┘
```

## Tech Stack

| Component | Technology |
|-----------|------------|
| DSP Engine | Python + SciPy SOS filters |
| Web Server | Flask + Flask-CORS |
| UI | Vanilla HTML5 Canvas + Web Audio API |
| Hardware Protocol | Custom byte-framing over serial |
| Audio I/O | PyAudio + SoundFile |

## Quick Start

### Prerequisites

- Python 3.8+
- ESP32 with MAX9814 microphone (optional — file mode works without hardware)
- USB serial port

### Installation

```bash
# Clone the repository
git clone https://github.com/yourusername/eq-studio.git
cd eq-studio

# Install dependencies
pip install numpy scipy pyaudio soundfile flask flask-cors pyserial

# Launch the application
python ui.py
```

The web interface will automatically open at `http://localhost:8765`.

### ESP32 Firmware

Upload the companion firmware to your ESP32. The device should:
- Sample audio at **8 kHz**, 16-bit mono
- Stream via serial at **250,000 baud**
- Respond to command bytes: `0x53` (start), `0x54` (stop), `0x50` (ping)

Serial protocol uses byte-stuffing: markers `0xA0` (start), `0xA1` (stop), `0xA2` (escape prefix).

## Usage

1. **Connect** — Select your ESP32 COM port and click ⟳ to connect
2. **Record** — Click ⏺ Start Rec to capture audio from the microphone
3. **Adjust EQ** — Drag the vertical sliders to shape your sound
4. **Playback** — Click ▶ Play to hear the EQ'd audio
5. **Save** — Click 💾 Save to export as WAV

### Without Hardware

Click 📁 Open to load any WAV or MP3 file. The audio is automatically resampled to 8 kHz and you can apply EQ and export the result.

## DSP Details

EQ filters are implemented as **2nd-order peaking IIR filters** (SOS format) using the standard audio EQ cookbook:

- **Bass**: Center ~112 Hz, Q = 0.8
- **Mid**: Center ~612 Hz, Q = 1.0  
- **Treble**: Center ~2291 Hz, Q = 0.8

All processing uses double-precision floating-point with proper clipping to prevent inter-sample overs.

## Project Structure

```
eq-studio/
├── eq_studio_ui.html   # Web interface (self-contained)
├── ui.py               # Flask API server + hardware bridge
├── app.py              # DSP engine, serial protocol, audio I/O
├── audio_files/        # Saved recordings
└── README.md
```

## License

MIT License — see [LICENSE](LICENSE) for details.

## Acknowledgments

- Audio EQ Cookbook by Robert Bristow-Johnson
- ESP32 audio streaming inspired by the MAX9814 analog MEMS microphone
