#!/usr/bin/env python3
"""
Quick microphone and Porcupine test
Run: python3 test_microphone.py
"""

import os
import sys

print("=" * 70)
print("🎤 MICROPHONE AND WAKE WORD DETECTION TEST")
print("=" * 70)

# 1. Import test
print("\n[1/5] Testing imports...")
try:
    import pyaudio
    print("  ✅ PyAudio imported successfully")
except ImportError as e:
    print(f"  ❌ PyAudio not found: {e}")
    sys.exit(1)

try:
    import pvporcupine
    print("  ✅ Porcupine imported successfully")
except ImportError as e:
    print(f"  ❌ Porcupine not found: {e}")
    sys.exit(1)

try:
    import numpy as np
    print("  ✅ NumPy imported successfully")
except ImportError as e:
    print(f"  ❌ NumPy not found: {e}")
    sys.exit(1)

# 2. Audio device test
print("\n[2/5] Listing audio devices...")
pa = pyaudio.PyAudio()
device_count = pa.get_device_count()
print(f"  Total devices: {device_count}")

input_devices = []
for i in range(device_count):
    info = pa.get_device_info_by_index(i)
    if info['maxInputChannels'] > 0:
        input_devices.append((i, info))
        print(f"  [{i}] {info['name']}")
        print(f"      Channels: {info['maxInputChannels']}")
        print(f"      Sample Rate: {int(info['defaultSampleRate'])} Hz")

if not input_devices:
    print("  ❌ No input device found!")
    sys.exit(1)

# 3. Environment variable test
print("\n[3/5] Checking configuration...")
from dotenv import load_dotenv
load_dotenv()

ACCESS_KEY = os.getenv("PORCUPINE_ACCESS_KEY", "").strip()
KEYWORD = os.getenv("PORCUPINE_KEYWORD", "blueberry").strip()
ENABLED = os.getenv("PORCUPINE_ENABLED", "false").lower() == "true"

print(f"  PORCUPINE_ENABLED: {ENABLED}")
print(f"  PORCUPINE_KEYWORD: '{KEYWORD}'")
print(f"  PORCUPINE_ACCESS_KEY: {'✅ Configured' if ACCESS_KEY else '❌ Not configured'}")

if not ACCESS_KEY:
    print("\n  ⚠️  WARNING: Access key not configured!")
    print("  Set PORCUPINE_ACCESS_KEY in the .env file")
    print("  Get it at: https://console.picovoice.ai/")
    sys.exit(1)

# 4. Porcupine test
print(f"\n[4/5] Initializing Porcupine with word '{KEYWORD}'...")
try:
    porcupine = pvporcupine.create(
        access_key=ACCESS_KEY,
        keywords=[KEYWORD]
    )
    print(f"  ✅ Porcupine initialized successfully")
    print(f"  Sample rate: {porcupine.sample_rate} Hz")
    print(f"  Frame length: {porcupine.frame_length}")
except Exception as e:
    print(f"  ❌ Error initializing Porcupine: {e}")
    print("\n  Possible causes:")
    print("  - Invalid access key")
    print("  - Wake word does not exist")
    print("  - Connection problem (Porcupine validates the key online)")
    sys.exit(1)

# 5. Audio capture test
print(f"\n[5/5] Testing audio capture...")
import struct

try:
    audio_stream = pa.open(
        rate=porcupine.sample_rate,
        channels=1,
        format=pyaudio.paInt16,
        input=True,
        frames_per_buffer=porcupine.frame_length
    )
    print("  ✅ Audio stream opened successfully")
except Exception as e:
    print(f"  ❌ Error opening stream: {e}")
    print("\n  Possible causes:")
    print("  - Microphone permissions denied (macOS)")
    print("  - Microphone in use by another application")
    print("  - Audio driver problem")
    sys.exit(1)

print("\n" + "=" * 70)
print("🎤 STARTING DETECTION TEST")
print("=" * 70)
print(f"\nSay the word: '{KEYWORD.upper()}'")
print("(Press Ctrl+C to stop)")
print("\nMonitoring volume and waiting for detection...")
print("-" * 70)

try:
    frame_count = 0
    while True:
        # Read audio
        pcm = audio_stream.read(porcupine.frame_length, exception_on_overflow=False)
        pcm = struct.unpack_from("h" * porcupine.frame_length, pcm)
        
        # Compute volume
        frame_count += 1
        if frame_count % 25 == 0:  # Every ~0.8 seconds
            audio_array = np.array(pcm, dtype=np.int16)
            volume = int(np.abs(audio_array).mean())
            
            # Visual volume indicator
            bar_length = min(50, volume // 20)
            bar = "█" * bar_length
            
            status = ""
            if volume < 50:
                status = "⚠️  Silence/Very low"
            elif volume < 200:
                status = "⚠️  Low volume"
            elif volume < 1000:
                status = "✅ Good volume"
            else:
                status = "✅ Volume is good"
            
            print(f"\r🎤 Volume: {volume:4d} | {bar:50s} | {status}", end="", flush=True)
        
        # Process detection
        keyword_index = porcupine.process(pcm)
        
        if keyword_index >= 0:
            print(f"\n\n{'=' * 70}")
            print(f"✅✅✅ SUCCESS! Word '{KEYWORD}' DETECTED! ✅✅✅")
            print(f"{'=' * 70}\n")
            print("The detector is working perfectly!")
            print("\nNow you can use it in the web app:")
            print("1. Open http://localhost:8000")
            print("2. Go to the '5) Random Action & Wake Word' section")
            print("3. Click '▶ Start'")
            print(f"4. Say '{KEYWORD}' and the Furby will perform a random action!\n")
            break
            
except KeyboardInterrupt:
    print("\n\n⏸  Test interrupted by the user")
    print("\nResults:")
    print("  - Imports: ✅")
    print("  - Audio devices: ✅")
    print("  - Configuration: ✅")
    print("  - Porcupine: ✅")
    print("  - Audio capture: ✅")
    print(f"  - Detection of '{KEYWORD}': ❌ Not detected (but the system is OK)")
    print("\nTips:")
    print(f"  • Try saying '{KEYWORD}' more clearly")
    print("  • Check the volume is adequate (200-1000)")
    print("  • Try easier words: 'porcupine', 'jarvis', 'computer'")
except Exception as e:
    print(f"\n\n❌ Error during test: {e}")
    import traceback
    traceback.print_exc()
finally:
    # Cleanup
    print("\nReleasing resources...")
    audio_stream.close()
    porcupine.delete()
    pa.terminate()
    print("✅ Test complete\n")
