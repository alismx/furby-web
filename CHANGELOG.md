# Changelog

## [New Feature] Wake Word Detection & Random Actions

### 🎉 What was added:

#### 1. **Wake Word Detection (Porcupine)**
- ✅ Full integration with `pvporcupine`
- ✅ Support for built-in wake words (alexa, jarvis, computer, etc)
- ✅ Support for custom models (.ppn)
- ✅ Runs in a separate thread (does not block the application)
- ✅ Microphone access via PyAudio

#### 2. **Random Actions System**
- ✅ `random_action()` method on the Controller
- ✅ Curated list of ~90 fun Furby actions
- ✅ Categories: pets, tickles, hugs, farts/burps, conversation, singing, dancing, etc
- ✅ Picks randomly from the list of known actions
- ✅ Works in both simulated and real modes
- ✅ Focus on action variations without changing antenna color

#### 3. **API Endpoints**
New endpoints added:
- `POST /api/random-action` - Fires a random action
- `POST /api/wake-word/start` - Starts the wake word detector
- `POST /api/wake-word/stop` - Stops the wake word detector
- `GET /api/wake-word/status` - Returns detector status

#### 4. **Web Interface**
- ✅ New section "5) Random Action & Wake Word"
- ✅ "🎲 Random Action" button for manual testing
- ✅ Controls to start/stop the detector
- ✅ Real-time status indicator
- ✅ Automatic status refresh every 3 seconds

#### 5. **Configuration via Environment Variables**
New variables in `.env`:
```env
PORCUPINE_ENABLED=false          # Enable/disable the detector
PORCUPINE_ACCESS_KEY=            # Picovoice access key
PORCUPINE_KEYWORD=alexa          # Wake word to detect
```

#### 6. **Documentation**
- ✅ `WAKE_WORD_SETUP.md` - Complete setup guide
- ✅ README updated with usage instructions
- ✅ Configuration examples

### 📦 New Dependencies

```txt
pvporcupine>=3.0.0   # Wake word detection
pyaudio>=0.2.13      # Microphone audio capture
```

### 🔧 Modified Files

1. **requirements.txt**
   - Added `pvporcupine` and `pyaudio`

2. **app.py**
   - Imports: `random`, `threading`
   - New class: `WakeWordDetector`
   - New method: `Controller.random_action()`
   - 4 new API endpoints
   - Web interface updated with the new section
   - 4 new JavaScript functions

3. **README.md**
   - Section on Wake Word Detection
   - Updated feature list
   - Main components updated

### 🎯 How to Use

#### Mode 1: Test a Random Action (no wake word)
1. Open http://localhost:8000
2. Connect to the Furby
3. Click "🎲 Random Action"

#### Mode 2: Use Wake Word Detection
1. Set `PORCUPINE_ACCESS_KEY` in `.env`
2. Set `PORCUPINE_ENABLED=true`
3. Restart the server
4. Click "▶ Start" in the Wake Word section
5. Say the configured wake word!

### 🐛 Error Handling

- ✅ Checks that libraries are installed
- ✅ Validates the access key before starting
- ✅ Clear error messages in the log
- ✅ Graceful degradation (keeps working without wake word)
- ✅ Automatic resource cleanup (audio stream, porcupine)

### 🔒 Privacy

- All processing is **local** (on-device)
- No audio is sent to external servers
- The access key is used only to initialize the local model

### 📊 Compatibility

Tested on:
- ✅ macOS (ARM64)
- ⚠️ Linux (requires portaudio installation)
- ⚠️ Windows (requires a special PyAudio installation)

### 🚀 Next Steps (Suggestions)

- [ ] Support for multiple wake words
- [ ] Sensitivity configuration
- [ ] Random action history
- [ ] Customizable random action presets
- [ ] Integration with other voice commands

### 📝 Technical Notes

**Threading:**
- The detector runs in a separate daemon thread
- Uses `asyncio.new_event_loop()` to run async actions from the thread

**Performance:**
- The detector has minimal overhead
- Does not affect web application performance
- Audio processing optimized by Porcupine

**Limitations:**
- The Picovoice free plan has usage limits (generous)
- Custom words require training in the console
- PyAudio can have installation problems on some systems
