/*
 * ESP32 Voice Recorder — MAX9814
 * Python app controls start/stop via serial commands.
 * Streams 16-bit signed PCM at 8 kHz over Serial (250000 baud).
 
 * Wiring:
 *   MAX9814 VDD  → 3.3V
 *   MAX9814 GND  → GND
 *   MAX9814 OUT  → GPIO34
 *   MAX9814 GAIN → float (40 dB default)
 
 Protocol 
 *  HOST → ESP32  (commands):
 *    0x53 ('S')  = START recording
 *    0x54 ('T')  = STOP  recording
 *    0x50 ('P')  = PING  
 
 *  ESP32 → HOST  (framed audio stream):
 *    0xA0          = START marker  (sent once on start)
 *    0xA1          = STOP  marker  (sent once on stop)
 *    0xA2 (b^0xFF) = ESCAPE sequence — any data byte that equals
 *                    0xA0, 0xA1, or 0xA2 is sent as two bytes:
 *                    0xA2 followed by (byte XOR 0xFF)
 *    Audio data    = 16-bit big-endian signed PCM, escape-encoded
 * 
 */

#define MIC_PIN     34        // GPIO34 — ADC1_CH6 (input-only, ADC-capable)

// Timing
#define SAMPLE_RATE  8000
#define BAUD_RATE    250000
const unsigned long SAMPLE_US = 1000000UL / SAMPLE_RATE;  

//  Protocol bytes 
#define CMD_START    0x53     // 'S' — host sends to begin streaming
#define CMD_STOP     0x54     // 'T' — host sends to halt streaming
#define CMD_PING     0x50     // 'P' — host sends to check connectivity
#define REPLY_OK     0x4F     // 'O' — ESP32 ping reply

#define MARKER_START 0xA0     // framing: stream started
#define MARKER_STOP  0xA1     // framing: stream stopped
#define MARKER_ESC   0xA2     // framing: escape prefix

// ADC 
// ESP32 ADC is 12-bit (0–4095); mid-rail ≈ 2048
const int ADC_CENTER = 2048;

// State 
bool          recording      = false;
unsigned long lastSampleTime = 0;

void setup() {
  Serial.begin(BAUD_RATE);
  // No pinMode needed for GPIO34
}

// Escape-encode one byte and send 
inline void sendByte(byte b) {
  if (b == MARKER_START || b == MARKER_STOP || b == MARKER_ESC) {
    Serial.write(MARKER_ESC);
    Serial.write(b ^ 0xFF);
  } else {
    Serial.write(b);
  }
}

// Handle an incoming command from the host
void handleCommand(byte cmd) {
  switch (cmd) {

    case CMD_START:
      if (!recording) {
        recording      = true;
        lastSampleTime = micros();
        Serial.write(MARKER_START);   // acknowledge: stream is starting
      }
      break;

    case CMD_STOP:
      if (recording) {
        recording = false;
        Serial.write(MARKER_STOP);    // acknowledge: stream has stopped
      }
      break;

    case CMD_PING:
      Serial.write(REPLY_OK);
      break;

    default:
      // Unknown command
      break;
  }
}

void loop() {

  // Check for incoming host commands
  if (Serial.available() > 0) {
    byte cmd = (byte)Serial.read();
    handleCommand(cmd);
  }

  // Audio sampling (runs only while recording)
  if (recording && (micros() - lastSampleTime >= SAMPLE_US)) {
    lastSampleTime += SAMPLE_US;      // avoids drift over time

    int raw = analogRead(MIC_PIN);

    // 12-bit (0–4095) → signed 16-bit (–32768..32767)
    int16_t sample16 = (int16_t)((raw - ADC_CENTER) * 16);

    sendByte((sample16 >> 8) & 0xFF); // high byte
    sendByte(sample16 & 0xFF);        // low byte
  }
}
