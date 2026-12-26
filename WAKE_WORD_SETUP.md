# Wake Word Detection Setup (Porcupine)

This guide explains how to set up the wake word detector to fire random actions on the Furby when you say a wake word.

## 📋 Prerequisites

1. **Picovoice account** (free)
2. **Python 3.7+**
3. **Working microphone**

## 🚀 Step by Step

### 1. Install Dependencies

```bash
pip install -r requirements.txt
```

### 2. Get the Picovoice Access Key

1. Go to: https://console.picovoice.ai/
2. Create a free account (or log in)
3. Go to **"Access Keys"** in the sidebar menu
4. Click **"Create Access Key"**
5. Copy the generated key

### 3. Configure Environment Variables

Create a `.env` file in the project root (if it does not exist yet) and add:

```env
# Enable the wake word detector
PORCUPINE_ENABLED=true

# Your Picovoice access key
PORCUPINE_ACCESS_KEY=your_key_here

# Wake word for detection (default: alexa)
PORCUPINE_KEYWORD=alexa
```

### 4. Available Built-in Wake Words

Porcupine comes with these pre-trained words:

- `alexa`
- `americano`
- `blueberry`
- `bumblebee`
- `computer`
- `grapefruit`
- `grasshopper`
- `hey google`
- `hey siri`
- `jarvis`
- `ok google`
- `picovoice`
- `porcupine`
- `terminator`

**Note:** By default we use `alexa` because "aleatório" requires a custom model.

### 5. Use a Custom Wake Word (Advanced)

To use a custom word such as "aleatório" or any word in another language:

#### Option A: Train a Custom Model (Recommended)

1. Go to: https://console.picovoice.ai/
2. Go to **"Wake Words"** → **"Train Custom Wake Word"**
3. Type your word (e.g. **"aleatório"**) and configure:
   - Language: Portuguese (BR)
   - Platform: macOS / Linux / Windows (match your system)
4. Click **"Train"** and wait
5. Download the generated `.ppn` file
6. Save it in the project folder as `aleatorio.ppn`

7. Modify the code in `app.py`:

```python
# Line ~103, inside _run_detector:
self.porcupine = pvporcupine.create(
    access_key=PORCUPINE_ACCESS_KEY,
    keyword_paths=['aleatorio.ppn']  # Use a custom file instead of keywords
)
```

#### Option B: Use a Built-in Word (Easier)

Simply use one of the built-in words listed above. For example:

```env
PORCUPINE_KEYWORD=jarvis
```

Then say "Jarvis" to fire random actions.

### 6. Start the Detector

Two ways:

#### Via the Web Interface:
1. Run the server: `python app.py` or `uvicorn app:app`
2. Open: http://localhost:8000
3. Go to the **"5) Random Action & Wake Word"** section
4. Click **"▶ Start"**
5. Say the configured wake word!

#### Via API:
```bash
curl -X POST http://localhost:8000/api/wake-word/start
```

## 🎯 How to Use

1. **Connect to the Furby** (section 1 of the interface)
2. **Start the detector** (section 5)
3. **Say the wake word** (e.g. "Alexa")
4. The Furby will perform a random action! 🎲

## 🔧 Troubleshooting

### Error: "pvporcupine not found"
```bash
pip install pvporcupine
```

### Error: "PyAudio not found"
**macOS:**
```bash
brew install portaudio
pip install pyaudio
```

**Linux:**
```bash
sudo apt-get install portaudio19-dev python3-pyaudio
pip install pyaudio
```

**Windows:**
```bash
pip install pipwin
pipwin install pyaudio
```

### Detector does not start
- Check that `PORCUPINE_ENABLED=true`
- Check that `PORCUPINE_ACCESS_KEY` is configured correctly
- Check the system microphone permissions

### Word is not detected
- Speak clearly and at an adequate volume
- Check that the microphone works
- Try a built-in word first (e.g. `alexa`, `jarvis`)
- Raise the microphone volume in the system settings

### Error: "Invalid Access Key"
- Check that you copied the full key
- Generate a new key in the Picovoice console
- Never share your key publicly

## 📝 Notes

- **Free plan:** Picovoice offers free use with reasonable limits
- **Performance:** the detector runs in a separate thread so it does not block the application
- **Privacy:** all processing is local, no audio is sent to servers
- **Multiple words:** you can modify the code to accept several words

## 🎲 What Does the Random Action Do?

When the word is detected, the system:
1. Generates random parameters (input, index, subindex, specific)
2. Fires an action on the Furby
3. Changes the antenna color randomly

Every time you say the word, the Furby will do something different! 🎉

## 🔗 Useful Links

- **Picovoice Console:** https://console.picovoice.ai/
- **Porcupine documentation:** https://picovoice.ai/docs/porcupine/
- **PyAudio docs:** https://people.csail.mit.edu/hubert/pyaudio/

## 📞 Support

If you have problems, check the logs in the web interface (the "Log" section at the bottom of the page).
