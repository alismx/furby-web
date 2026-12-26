# 🔧 Troubleshooting - Wake Word Detection

## Problem: The detector is not picking up the word

If the detector starts but does not detect when you speak, follow this guide:

### ✅ Step 1: Check the Logs

After clicking "▶ Start", check the **Log** section in the interface. You should see:

```
[wake-word] starting detector...
[wake-word] creating Porcupine instance for word: 'blueberry'
[wake-word] Porcupine created successfully
[wake-word] Sample rate: 16000 Hz
[wake-word] Frame length: 512
[wake-word] available audio devices:
[wake-word]   [0] MacBook Pro Microphone (channels: 1)
[wake-word] opening audio stream...
[wake-word] ✓ DETECTOR ACTIVE - Listening for 'blueberry'
[wake-word] 🎤 capturing audio... (average volume: 150)
```

#### 🎤 Volume Indicator

Every ~1.5 seconds you should see:
```
[wake-word] 🎤 capturing audio... (average volume: XXX)
```

**Interpreting volume values:**
- `0-50`: Silence or microphone very low ⚠️
- `50-200`: Low volume (may not work) ⚠️
- `200-1000`: Adequate volume ✅
- `1000+`: Good/high volume ✅

### ✅ Step 2: Test the Microphone

#### On macOS:

1. **Check permissions:**
   - Open **System Settings** → **Security & Privacy** → **Privacy**
   - Click **Microphone** in the sidebar
   - Make sure **Terminal** or **Python** is checked
   - If it is not in the list, you need to grant permission when prompted

2. **Test the microphone:**
   - Open **QuickTime Player** → **File** → **New Audio Recording**
   - Click the record button and speak
   - If it does not record, the problem is the system, not the app

3. **Adjust the volume:**
   - System Settings → Sound → Input
   - Select the correct microphone
   - Adjust "Input volume" (recommended: 70-80%)
   - Speak and see if the bars move

### ✅ Step 3: Test the Wake Word

Some tips to improve detection:

#### For "blueberry":
- ✅ Correct pronunciation: **"BLU-ber-ee"** (American English)
- ✅ Speak clearly and slowly
- ✅ Normal conversational volume
- ✅ Distance from the microphone: 30-50cm
- ❌ Do not shout (may distort)
- ❌ Do not whisper (volume too low)

#### Test with other words:

If "blueberry" does not work, test with easier words:

```env
# In .env, try:
PORCUPINE_KEYWORD=porcupine
```

The word "porcupine" usually has a better detection rate.

**Detection difficulty ranking:**
1. ⭐⭐⭐ `porcupine` (easiest)
2. ⭐⭐⭐ `picovoice`
3. ⭐⭐ `jarvis`
4. ⭐⭐ `computer`
5. ⭐ `blueberry` (hardest for non-native speakers)

### ✅ Step 4: Check the Access Key

If the log shows an error creating Porcupine:

```
[wake-word] ❌ detector error: ...
```

1. Check that `PORCUPINE_ACCESS_KEY` is correct
2. Generate a new key at: https://console.picovoice.ai/
3. Copy it WITHOUT extra spaces
4. Paste it in `.env` exactly as it is

### ✅ Step 5: Restart Everything

Sometimes a restart fixes it:

1. **Stop the detector** (click "⏸ Stop")
2. **Close the browser**
3. **Stop the server** (Ctrl+C in the terminal)
4. **Restart the server:**
   ```bash
   uvicorn app:app --reload
   ```
5. **Open the browser again**
6. **Connect to the Furby**
7. **Start the detector**

### ✅ Step 6: Permissions Test (macOS)

Run this command in the terminal:

```bash
python3 -c "import pyaudio; p = pyaudio.PyAudio(); print('Devices:', p.get_device_count()); p.terminate()"
```

**Expected result:**
```
Devices: 2 (or more)
```

**If a permission error appears:**
- macOS should ask for microphone permission
- Click "OK" to allow it
- Restart the server

### ✅ Step 7: Manual Porcupine Test

Create a test file `test_porcupine.py`:

```python
import pvporcupine
import pyaudio
import struct

# Replace with your key
ACCESS_KEY = "your_key_here"
KEYWORD = "blueberry"

porcupine = pvporcupine.create(
    access_key=ACCESS_KEY,
    keywords=[KEYWORD]
)

pa = pyaudio.PyAudio()
audio_stream = pa.open(
    rate=porcupine.sample_rate,
    channels=1,
    format=pyaudio.paInt16,
    input=True,
    frames_per_buffer=porcupine.frame_length
)

print(f"Listening for '{KEYWORD}'... (Ctrl+C to stop)")

try:
    while True:
        pcm = audio_stream.read(porcupine.frame_length, exception_on_overflow=False)
        pcm = struct.unpack_from("h" * porcupine.frame_length, pcm)
        
        keyword_index = porcupine.process(pcm)
        if keyword_index >= 0:
            print(f"✓ DETECTED: {KEYWORD}")
            
except KeyboardInterrupt:
    print("\nStopping...")
finally:
    audio_stream.close()
    porcupine.delete()
    pa.terminate()
```

Run:
```bash
python3 test_porcupine.py
```

If it works here but not in the application, there is a problem with the integration.

### ✅ Step 8: Common Problems

#### "Average volume: 0" or very low
- **Cause:** Microphone off or volume very low
- **Solution:** Adjust the volume in System Settings

#### "[wake-word] 🎤 capturing audio..." does not appear
- **Cause:** Detector did not start correctly
- **Solution:** Check error logs, restart

#### "Error opening audio stream"
- **Cause:** Microphone permissions denied
- **Solution:** Go to System Settings → Privacy → Microphone

#### Word detected in silence (false positives)
- **Cause:** Background noise or high sensitivity
- **Solution:** Reduce ambient noise, speak more clearly

### 🆘 Still Not Working?

1. **Share the logs:** copy the last 20 log lines from the Log section
2. **Report the system:** macOS version X.X
3. **Audio device:** which microphone are you using?
4. **Volume value:** what number appears?

### 💡 Extra Tips

- **Quiet environment:** test in a place without background noise
- **Quality microphone:** bad microphones have a low detection rate
- **Accent:** English words are trained with American pronunciation
- **Speed:** speak slowly, without rushing
- **Repetition:** try saying it 3-4 times in a row

### ✅ Success Test

When it is working, you will see:

```
[wake-word] 🎤 capturing audio... (average volume: 450)
[wake-word] ✓✓✓ WORD DETECTED: 'blueberry'! ✓✓✓
[random] 🎲 Random action: input=1, index=15, subindex=2, specific=5
```

And the Furby will perform a random action! 🎉

---

## Final Checklist

- [ ] Microphone permissions granted
- [ ] Microphone volume adequate (70-80%)
- [ ] PORCUPINE_ACCESS_KEY configured correctly
- [ ] Wake word tested (try "porcupine" first)
- [ ] Logs show "capturing audio" with volume > 200
- [ ] Quiet environment
- [ ] Clear, unhurried pronunciation
- [ ] Detector is active (green status)

If every item is ✅ and it still does not work, it may be a hardware/system compatibility problem.
