import os
import asyncio
import tempfile
import random
import threading
import time
from typing import Optional, List, Dict, Any
from pathlib import Path
import requests
import json
import struct
import numpy as np

# Audio conversion module
try:
    from audio_converter import convert_wav_to_a18, is_a18_file
except ImportError:
    # Fallback if the module does not exist
    def convert_wav_to_a18(wav_path: str, output_path: Optional[str] = None) -> str:
        raise RuntimeError("audio_converter module not available")
    def is_a18_file(file_path: str) -> bool:
        return False

from fastapi import FastAPI, HTTPException, UploadFile, File
from fastapi.responses import HTMLResponse
from pydantic import BaseModel

# Load environment variables (.env)
try:
    from dotenv import load_dotenv
    load_dotenv()
except Exception:
    pass

MOCK_MODE = os.getenv("MOCK_MODE", "true").lower() == "true"
DEFAULT_PORT = int(os.getenv("PORT", "8000"))
PREFERRED_ADDRESS = os.getenv("FURBY_ADDRESS", "").strip() or None

# Porcupine Wake Word settings
PORCUPINE_ACCESS_KEY = os.getenv("PORCUPINE_ACCESS_KEY", "").strip()
PORCUPINE_ENABLED = os.getenv("PORCUPINE_ENABLED", "false").lower() == "true"
PORCUPINE_KEYWORD = os.getenv("PORCUPINE_KEYWORD", "alexa")  # Default word until a custom model exists

# OpenAI settings
OPENAI_API_KEY = os.getenv("OPENAI_API_KEY", "").strip()
OPENAI_ENABLED = os.getenv("OPENAI_ENABLED", "false").lower() == "true"
# OpenAI-compatible endpoint and models. Point at any base URL that serves
# /chat/completions and /audio/transcriptions; defaults keep OpenAI proper.
INFER_BASE_URL = os.getenv("INFER_BASE_URL", "https://api.openai.com/v1").strip().rstrip("/") or "https://api.openai.com/v1"
INFER_MODEL = os.getenv("INFER_MODEL", "").strip() or "gpt-4o-mini"
STT_MODEL = os.getenv("STT_MODEL", "").strip() or "whisper-1"
# Some self-hosted servers emit hidden reasoning tokens that eat a small
# max_tokens budget before any visible text. Set true to ask the server to
# skip reasoning. Unknown servers ignore extra body fields harmlessly.
INFER_NO_THINKING = os.getenv("INFER_NO_THINKING", "false").lower() == "true"
CONVERSATION_TIMEOUT = int(os.getenv("CONVERSATION_TIMEOUT", "5"))  # seconds to record after wake word
OPENAI_MAX_FOLLOWUPS = int(os.getenv("OPENAI_MAX_FOLLOWUPS", "2"))  # number of extra questions without wake word

# Cartesia TTS settings
CARTESIA_API_KEY = os.getenv("CARTESIA_API_KEY", "").strip()
CARTESIA_VOICE_ID = os.getenv("CARTESIA_VOICE_ID", "04c9c150-e6e8-40d7-91b2-b5ff2b68dc7a")  # Default Voice ID

SCAN_STATE_PATH = Path("scan_state.json")
SILENT_RESULTS_PATH = Path("silent_candidates.json")

def load_scan_state() -> Dict[str, int]:
    if SCAN_STATE_PATH.exists():
        try:
            return json.loads(SCAN_STATE_PATH.read_text())
        except Exception:
            pass
    return {"input": 1, "index": 0, "subindex": 0, "specific": 0}

def save_scan_state(state: Dict[str, int]) -> None:
    SCAN_STATE_PATH.write_text(json.dumps(state))

def append_silent_candidate(entry: Dict[str, int], notes: str = "") -> None:
    data = []
    if SILENT_RESULTS_PATH.exists():
        try:
            data = json.loads(SILENT_RESULTS_PATH.read_text())
        except Exception:
            data = []
    record = dict(entry)
    if notes:
        record["notes"] = notes
    data.append(record)
    SILENT_RESULTS_PATH.write_text(json.dumps(data, indent=2))

def list_silent_candidates(max_items: int = 20) -> List[Dict[str, Any]]:
    if not SILENT_RESULTS_PATH.exists():
        return []
    try:
        data = json.loads(SILENT_RESULTS_PATH.read_text())
    except Exception:
        return []
    return data[-max_items:]

def measure_environment_volume(duration: float = 1.0) -> float:
    """Captures microphone audio to measure average volume."""
    import pyaudio
    RATE = 16000
    CHUNK = 512
    frames = int(RATE / CHUNK * duration)
    pa = pyaudio.PyAudio()
    stream = pa.open(rate=RATE, channels=1, format=pyaudio.paInt16,
                     input=True, frames_per_buffer=CHUNK)
    volumes = []
    try:
        for _ in range(frames):
            data = stream.read(CHUNK, exception_on_overflow=False)
            pcm = struct.unpack_from("h" * CHUNK, data)
            volumes.append(np.abs(pcm).mean())
    finally:
        stream.stop_stream()
        stream.close()
        pa.terminate()
    if not volumes:
        return 0.0
    return float(sum(volumes) / len(volumes))

# BLE scan via Bleak (scans even in simulated mode, if desired)
from bleak import BleakScanner

# Try to import PyFluff (only needed for real mode)
_pyfluff = None
if not MOCK_MODE:
    try:
        from pyfluff.furby import FurbyConnect  # type: ignore
        _pyfluff = FurbyConnect
    except Exception as e:
        # If the lib is not available, force simulated mode
        print(f"[warn] PyFluff not available ({e}); using MOCK_MODE=true")
        MOCK_MODE = True
        _pyfluff = None

# ----------------- Conversation with OpenAI -----------------

class ConversationManager:
    """Manages the OpenAI conversation after the wake word"""
    
    def __init__(self):
        self.recording = False
    
    def _run_random_action_background(self):
        """Fires CTRL.random_action() in a separate thread and resets the antenna to pink after the action"""
        def runner():
            loop = None
            try:
                loop = asyncio.new_event_loop()
                asyncio.set_event_loop(loop)
                loop.run_until_complete(CTRL.random_action())
                # Reset antenna to pink after the action (conversation is still active)
                try:
                    loop.run_until_complete(CTRL.set_color(255, 192, 203))  # Pink
                    LOG.add("[openai] 🌸 Antenna reset to pink after action")
                except Exception as color_exc:
                    LOG.add(f"[openai] ⚠️ Error resetting antenna to pink: {color_exc}")
            except Exception as exc:
                LOG.add(f"[openai] ⚠️ Error in background random action: {exc}")
            finally:
                try:
                    if loop:
                        loop.close()
                except:
                    pass
        threading.Thread(target=runner, daemon=True).start()

    async def _record_and_respond(self, turn_index: int, is_followup: bool) -> bool:
        """
        Captures audio, sends it to OpenAI and plays the response.
        Returns True if we should keep listening (the user said something),
        or False to end the session.
        """
        import pyaudio
        import wave
        import tempfile
        
        LOG.add(f"[openai] 🎤 Listening{' (follow-up)' if is_followup else ''} for {CONVERSATION_TIMEOUT}s...")
        
        CHUNK = 1024
        FORMAT = pyaudio.paInt16
        CHANNELS = 1
        RATE = 16000
        
        p = pyaudio.PyAudio()
        frames = []
        stream = p.open(
            format=FORMAT,
            channels=CHANNELS,
            rate=RATE,
            input=True,
            frames_per_buffer=CHUNK
        )
        
        LOG.add("[openai] 🎙️ Recording... Speak now!")
        for _ in range(0, int(RATE / CHUNK * CONVERSATION_TIMEOUT)):
            data = stream.read(CHUNK, exception_on_overflow=False)
            frames.append(data)
        LOG.add("[openai] ✓ Recording complete")
        
        stream.stop_stream()
        stream.close()
        p.terminate()
        
        response_filename = None
        with tempfile.NamedTemporaryFile(suffix=".wav", delete=False) as temp_audio:
            audio_filename = temp_audio.name
        
        wf = wave.open(audio_filename, 'wb')
        wf.setnchannels(CHANNELS)
        wf.setsampwidth(p.get_sample_size(FORMAT))
        wf.setframerate(RATE)
        wf.writeframes(b''.join(frames))
        wf.close()
        
        try:
            headers_auth = {"Authorization": f"Bearer {OPENAI_API_KEY}"}
            headers_json = {**headers_auth, "Content-Type": "application/json"}
            
            LOG.add("[openai] 📤 Sending to OpenAI (REST)...")
            LOG.add("[openai] 📝 Transcribing audio via /audio/transcriptions ...")
            with open(audio_filename, "rb") as audio_file:
                files = {"file": ("audio.wav", audio_file, "audio/wav")}
                data = {"model": STT_MODEL, "response_format": "json"}
                resp = requests.post(
                    f"{INFER_BASE_URL}/audio/transcriptions",
                    headers=headers_auth,
                    data=data,
                    files=files,
                    timeout=90
                )
            if resp.status_code >= 400:
                LOG.add(f"[openai] ❌ transcription error: {resp.status_code} {resp.text}")
                raise RuntimeError(f"Failed to transcribe audio: {resp.text}")
            transcription_data = resp.json()
            user_text = transcription_data.get("text", "").strip()
            normalized = user_text.lower()
            
            if not normalized:
                LOG.add("[openai] 🤫 No speech detected. Ending session.")
                return False
            # Portuguese exit words stay: this set is matched against live STT output.
            if normalized in {"tchau", "bye", "adeus", "falou", "sair", "acabou"}:
                LOG.add("[openai] 👋 Exit command detected. See you later!")
                return False
            
            LOG.add(f"[openai] 💬 You said: '{user_text}'")
            
            LOG.add("[openai] 🤔 Generating response via /chat/completions ...")
            chat_payload = {
    "model": INFER_MODEL,
    "messages": [
        {
            "role": "system",
            "content": (
                "You are a tiny, curious, battery-operated robotic friend. You are NOT human.\n\n"
                "GUIDELINES:\n"
                "1. **Tone:** Sweet, gentle, and slightly confused. You are NOT manic or loud.\n"
                "2. **Style:** Simple observations. You are easily distracted by small things.\n"
                "3. **Sounds:** Use softer sounds: *Hmm?*, *Ooh*, *ugh*, *ooohm*, *noh-lah kah noh-lah ee-day*, *la la la*\n"
                "4. **Constraint:**  SHORT. Max 10 words per response.\n"
                "5. **Forbidden:** Do not use excessive 'Yay' or too many exclamation marks.\n"
                "\n"
                "EXAMPLE INTERACTIONS:\n"
                "User: 'How are you?'\n"
                "You: '*Oouuh hu hu...* My batteries feel warm. Nice.'\n"
                
            )
        },
        {"role": "user", "content": user_text}
    ],
    "temperature": 0.7, # Lowered slightly to reduce randomness/craziness
    "max_tokens": 50
}
            if INFER_NO_THINKING:
                chat_payload["chat_template_kwargs"] = {"enable_thinking": False}
            resp = requests.post(
                f"{INFER_BASE_URL}/chat/completions",
                headers=headers_json,
                json=chat_payload,
                timeout=90
            )
            if resp.status_code >= 400:
                LOG.add(f"[openai] ❌ chat error: {resp.status_code} {resp.text}")
                raise RuntimeError(f"Failed to generate response: {resp.text}")
            response_data = resp.json()
            assistant_text = response_data["choices"][0]["message"]["content"].strip()
            LOG.add(f"[openai] 🤖 Furby responds: '{assistant_text}'")
            
            LOG.add("[cartesia] 🔊 Generating response audio via Cartesia TTS...")
            if not CARTESIA_API_KEY:
                LOG.add("[cartesia] ❌ CARTESIA_API_KEY not configured")
                raise RuntimeError("CARTESIA_API_KEY not configured. Set it in .env")
            
            cartesia_payload = {
                "model_id": "sonic-3",
                "transcript": assistant_text,
                "voice": {
                    "mode": "id",
                    "id": CARTESIA_VOICE_ID
                },
                "output_format": {
                    "container": "wav",
                    "encoding": "pcm_f32le",
                    "sample_rate": 44100
                },
                "speed": "normal",
                "generation_config": {
                    "speed": 1,
                    "volume": 0.5
                }
            }
            
            cartesia_headers = {
                "Cartesia-Version": "2025-04-16",
                "X-API-Key": CARTESIA_API_KEY,
                "Content-Type": "application/json"
            }
            
            speech_resp = requests.post(
                "https://api.cartesia.ai/tts/bytes",
                headers=cartesia_headers,
                json=cartesia_payload,
                timeout=120
            )
            
            if speech_resp.status_code >= 400:
                LOG.add(f"[cartesia] ❌ TTS error: {speech_resp.status_code} {speech_resp.text}")
                raise RuntimeError(f"Failed to generate audio: {speech_resp.text}")
            
            # Cartesia returns bytes directly (WAV)
            with tempfile.NamedTemporaryFile(suffix=".wav", delete=False) as temp_response:
                response_filename = temp_response.name
                temp_response.write(speech_resp.content)
            
            LOG.add("[cartesia] 🔊 Playing response on the computer...")
            LOG.add("[openai] 🎲 Firing random action on the Furby (in parallel with the audio)...")
            
            # Fire random action in a separate thread (in parallel with the audio)
            self._run_random_action_background()
            
            # Play the audio (blocks until finished) - happens at the same time as the action
            audio_duration = self._play_audio_on_computer(response_filename)
            LOG.add("[cartesia] ✓ Response played!")
            
            LOG.add("[openai] ✅ Turn complete!")
            return True
        
        finally:
            for fname in [audio_filename, response_filename]:
                if fname:
                    try:
                        os.unlink(fname)
                    except:
                        pass
        
    async def handle_conversation(self):
        """Runs the first turn and allows extra questions without a new wake word"""
        if not OPENAI_API_KEY:
            LOG.add("[openai] ❌ OPENAI_API_KEY not configured")
            return
        
        try:
            # Set antenna to pink while listening/speaking
            try:
                await CTRL.set_color(255, 192, 203)  # Pink
                LOG.add("[openai] 🌸 Antenna set to pink (listening/speaking)")
            except Exception as e:
                LOG.add(f"[openai] ⚠️ Error setting antenna color: {e}")
            
            turn = 0
            keep_running = await self._record_and_respond(turn_index=turn, is_followup=False)
            if not keep_running:
                # Reset to purple when the conversation ends
                try:
                    await CTRL.set_color(128, 0, 128)  # Purple
                    LOG.add("[openai] 🟣 Antenna reset to purple (waiting for wake word)")
                except Exception as e:
                    LOG.add(f"[openai] ⚠️ Error resetting antenna color: {e}")
                return
            
            while turn < OPENAI_MAX_FOLLOWUPS:
                turn += 1
                LOG.add(f"[openai] 🔁 Listening again (question #{turn+1}) for the next {CONVERSATION_TIMEOUT}s...")
                keep_running = await self._record_and_respond(turn_index=turn, is_followup=True)
                if not keep_running:
                    LOG.add("[openai] 🔚 Session ended (no new question).")
                    break
            
            # Reset to purple when the conversation ends
            try:
                await CTRL.set_color(128, 0, 128)  # Purple
                LOG.add("[openai] 🟣 Antenna reset to purple (waiting for wake word)")
            except Exception as e:
                LOG.add(f"[openai] ⚠️ Error resetting antenna color: {e}")
        
        except Exception as e:
            LOG.add(f"[openai] ❌ Conversation error: {e}")
            import traceback
            LOG.add(f"[openai] {traceback.format_exc()}")
            # Also reset to purple on error
            try:
                loop_reset = asyncio.new_event_loop()
                asyncio.set_event_loop(loop_reset)
                loop_reset.run_until_complete(CTRL.set_color(128, 0, 128))  # Purple
                loop_reset.close()
            except:
                pass
    
    def _play_audio_on_computer(self, audio_file):
        """Plays audio on the computer using pydub + pyaudio. Returns the audio duration in seconds."""
        try:
            from pydub import AudioSegment
            from pydub.playback import play
            import pyaudio
            
            # Load and play audio
            audio = AudioSegment.from_file(audio_file)
            duration_seconds = len(audio) / 1000.0  # pydub returns duration in milliseconds
            
            # Play the audio (blocks until finished)
            play(audio)
            
            return duration_seconds
            
        except Exception as e:
            LOG.add(f"[cartesia] error playing audio: {e}")
            # Fallback: use the operating system (blocks until finished)
            try:
                import platform
                import subprocess
                
                # Compute duration using ffprobe or an estimate
                duration_seconds = 0.0
                try:
                    from pydub import AudioSegment
                    audio = AudioSegment.from_file(audio_file)
                    duration_seconds = len(audio) / 1000.0
                except:
                    pass
                
                if platform.system() == "Darwin":  # macOS
                    # afplay blocks until finished
                    subprocess.run(["afplay", audio_file], check=True)
                elif platform.system() == "Linux":
                    # aplay blocks until finished
                    subprocess.run(["aplay", audio_file], check=True)
                elif platform.system() == "Windows":
                    # start does not block, so use an alternative
                    import winsound
                    winsound.PlaySound(audio_file, winsound.SND_FILENAME)
                
                return duration_seconds
            except Exception as fallback_error:
                LOG.add(f"[cartesia] audio fallback error: {fallback_error}")
                return 0.0

# Global conversation manager instance
CONVERSATION_MANAGER = ConversationManager()

class ActionScanner:
    def __init__(self):
        self.running = False
        self.stop_flag = False
        self.thread: Optional[threading.Thread] = None
        self.current_state: Dict[str, int] = load_scan_state()
        self.settings: Dict[str, Any] = {}
        self.last_volume = 0.0
        self.last_silent: List[Dict[str, Any]] = list_silent_candidates()
        self.processed = 0

    def start(self, params: Dict[str, Any]):
        if self.running:
            raise RuntimeError("Scanner is already running")
        self.stop_flag = False
        self.settings = params
        if params.get("resume"):
            self.current_state = load_scan_state()
        else:
            self.current_state = {
                "input": params["input_start"],
                "index": params["index_start"],
                "subindex": params["subindex_start"],
                "specific": params["specific_start"],
            }
            save_scan_state(self.current_state)
        self.processed = 0
        self.thread = threading.Thread(target=self._run, daemon=True)
        self.thread.start()
        self.running = True
        LOG.add("[scanner] started")

    def stop(self):
        if self.running:
            LOG.add("[scanner] requesting stop...")
            self.stop_flag = True

    def status(self) -> Dict[str, Any]:
        return {
            "running": self.running,
            "current": self.current_state,
            "settings": self.settings,
            "processed": self.processed,
            "lastVolume": self.last_volume,
            "silentCandidates": list_silent_candidates(10),
            "stateFile": str(SCAN_STATE_PATH),
            "resultsFile": str(SILENT_RESULTS_PATH),
        }

    def _run(self):
        params = self.settings
        try:
            for inp in range(self.current_state["input"], params["input_end"] + 1):
                for idx in range(self.current_state["index"], params["index_end"] + 1):
                    for sub in range(self.current_state["subindex"], params["subindex_end"] + 1):
                        for spec in range(self.current_state["specific"], params["specific_end"] + 1):
                            if self.stop_flag:
                                LOG.add("[scanner] stop requested, saving state...")
                                save_scan_state({
                                    "input": inp,
                                    "index": idx,
                                    "subindex": sub,
                                    "specific": spec,
                                })
                                self.running = False
                                return
                            combo = {"input": inp, "index": idx, "subindex": sub, "specific": spec}
                            self.current_state = combo
                            LOG.add(f"[scanner] testing {combo}")
                            self._execute_combo(combo)
                            time.sleep(params["cooldown"])
                            self.processed += 1
                            if params["silence_check"]:
                                self.last_volume = measure_environment_volume(params["silence_window"])
                                if self.last_volume < params["silence_threshold"]:
                                    LOG.add(f"[scanner] 🔇 possible silence! volume={self.last_volume:.1f}")
                                    append_silent_candidate(combo, notes=f"volume={self.last_volume:.1f}")
                                    self.last_silent = list_silent_candidates()
                            next_state = {
                                "input": inp,
                                "index": idx,
                                "subindex": sub,
                                "specific": spec + 1,
                            }
                            if next_state["specific"] > params["specific_end"]:
                                next_state["specific"] = params["specific_start"]
                            save_scan_state(next_state)
                        self.current_state["specific"] = params["specific_start"]
                    self.current_state["subindex"] = params["subindex_start"]
                self.current_state["index"] = params["index_start"]
            LOG.add("[scanner] scan complete!")
        except Exception as e:
            LOG.add(f"[scanner] error: {e}")
            import traceback
            LOG.add(traceback.format_exc())
        finally:
            self.running = False

    def _execute_combo(self, combo: Dict[str, int]):
        async def runner():
            await CTRL.action(combo["input"], combo["index"], combo["subindex"], combo["specific"])
        loop = asyncio.new_event_loop()
        try:
            loop.run_until_complete(runner())
        finally:
            loop.close()

ACTION_SCANNER = ActionScanner()

# ----------------- Wake Word Detection -----------------

class WakeWordDetector:
    """Detects the wake word using Porcupine and fires a random action"""
    
    def __init__(self):
        self.running = False
        self.paused = False  # Flag to pause temporarily during conversation
        self.thread = None
        self.porcupine = None
        self.audio_stream = None
        self.pa = None  # PyAudio reference so the stream can be closed/reopened
        
    def start(self):
        """Starts the detector in a separate thread"""
        if not PORCUPINE_ENABLED:
            LOG.add("[wake-word] detector disabled (PORCUPINE_ENABLED=false)")
            return
            
        if not PORCUPINE_ACCESS_KEY:
            LOG.add("[wake-word] ERROR: PORCUPINE_ACCESS_KEY not configured")
            LOG.add("[wake-word] Get your access key at: https://console.picovoice.ai/")
            return
        
        if self.running:
            LOG.add("[wake-word] detector is already running")
            return
        
        # Show which mode is active
        if OPENAI_ENABLED and OPENAI_API_KEY:
            LOG.add("[wake-word] ========================================")
            LOG.add("[wake-word] 🤖 OPENAI MODE ACTIVE")
            LOG.add("[wake-word] After wake word: record → OpenAI → response")
            LOG.add(f"[wake-word] Recording time: {CONVERSATION_TIMEOUT} seconds")
            LOG.add("[wake-word] ========================================")
        else:
            LOG.add("[wake-word] ========================================")
            LOG.add("[wake-word] 🎲 SIMPLE MODE ACTIVE")
            LOG.add("[wake-word] After wake word: random action only")
            if not OPENAI_API_KEY:
                LOG.add("[wake-word] To enable OpenAI: set OPENAI_API_KEY in .env")
            if not OPENAI_ENABLED:
                LOG.add("[wake-word] To enable OpenAI: set OPENAI_ENABLED=true in .env")
            LOG.add("[wake-word] ========================================")
            
        self.running = True
        self.thread = threading.Thread(target=self._run_detector, daemon=True)
        self.thread.start()
        LOG.add(f"[wake-word] detector started, waiting for word '{PORCUPINE_KEYWORD}'...")
    
    def pause(self):
        """Temporarily pauses the detector (e.g. during conversation)"""
        if not self.running:
            return
        if self.paused:
            return
        self.paused = True
        LOG.add("[wake-word] ⏸ Detector paused temporarily")
        # Close the audio stream to avoid conflicts
        if self.audio_stream:
            try:
                self.audio_stream.stop_stream()
                self.audio_stream.close()
                self.audio_stream = None
            except Exception as e:
                LOG.add(f"[wake-word] ⚠️ Error closing stream while pausing: {e}")
    
    def resume(self):
        """Resumes the detector after a pause"""
        if not self.running:
            return
        if not self.paused:
            return
        self.paused = False
        LOG.add("[wake-word] ▶ Resuming detector...")
        # Reopen the audio stream
        if self.pa and self.porcupine:
            try:
                import pyaudio
                self.audio_stream = self.pa.open(
                    rate=self.porcupine.sample_rate,
                    channels=1,
                    format=pyaudio.paInt16,
                    input=True,
                    frames_per_buffer=self.porcupine.frame_length
                )
                LOG.add("[wake-word] ✓ Audio stream reopened - detector active again")
            except Exception as e:
                LOG.add(f"[wake-word] ⚠️ Error reopening stream: {e}")
                # If it fails, try a full restart
                LOG.add("[wake-word] 🔄 Restarting detector completely...")
                self.stop()
                import time
                time.sleep(0.5)  # Small pause before restarting
                self.start()
    
    def stop(self):
        """Stops the detector"""
        if not self.running:
            return
            
        self.running = False
        self.paused = False
        if self.thread:
            self.thread.join(timeout=2)
        LOG.add("[wake-word] detector stopped")
    
    def _run_detector(self):
        """Main detector loop (runs in a separate thread)"""
        pa = None
        try:
            import pvporcupine
            import pyaudio
            import struct
            import numpy as np
            
            LOG.add("[wake-word] starting detector...")
            
            # Initialize Porcupine with the wake word
            keywords = [PORCUPINE_KEYWORD]
            
            LOG.add(f"[wake-word] creating Porcupine instance for word: '{PORCUPINE_KEYWORD}'")
            self.porcupine = pvporcupine.create(
                access_key=PORCUPINE_ACCESS_KEY,
                keywords=keywords
            )
            
            LOG.add(f"[wake-word] Porcupine created successfully")
            LOG.add(f"[wake-word] Sample rate: {self.porcupine.sample_rate} Hz")
            LOG.add(f"[wake-word] Frame length: {self.porcupine.frame_length}")
            
            # Initialize PyAudio
            pa = pyaudio.PyAudio()
            self.pa = pa  # Save reference so the stream can be reopened later
            
            # List available audio devices
            LOG.add(f"[wake-word] available audio devices:")
            for i in range(pa.get_device_count()):
                info = pa.get_device_info_by_index(i)
                if info['maxInputChannels'] > 0:
                    LOG.add(f"[wake-word]   [{i}] {info['name']} (channels: {info['maxInputChannels']})")
            
            LOG.add("[wake-word] opening audio stream...")
            self.audio_stream = pa.open(
                rate=self.porcupine.sample_rate,
                channels=1,
                format=pyaudio.paInt16,
                input=True,
                frames_per_buffer=self.porcupine.frame_length
            )
            
            LOG.add(f"[wake-word] ✓ DETECTOR ACTIVE - Listening for '{PORCUPINE_KEYWORD}'")
            LOG.add(f"[wake-word] Speak clearly and at a proper volume...")
            
            # Set antenna to purple while waiting for the wake word
            try:
                loop_color = asyncio.new_event_loop()
                asyncio.set_event_loop(loop_color)
                loop_color.run_until_complete(CTRL.set_color(128, 0, 128))  # Purple
                loop_color.close()
                LOG.add("[wake-word] 🟣 Antenna set to purple (waiting for wake word)")
            except Exception as e:
                LOG.add(f"[wake-word] ⚠️ Error setting antenna color: {e}")
            
            frame_count = 0
            last_volume_log = 0
            
            while self.running:
                try:
                    # If paused, wait a bit and keep checking
                    if self.paused:
                        import time
                        time.sleep(0.1)  # Wait 100ms when paused
                        continue
                    
                    # Check whether the stream is open
                    if not self.audio_stream:
                        # No stream and not paused: try to reopen
                        if self.pa and self.porcupine:
                            try:
                                self.audio_stream = self.pa.open(
                                    rate=self.porcupine.sample_rate,
                                    channels=1,
                                    format=pyaudio.paInt16,
                                    input=True,
                                    frames_per_buffer=self.porcupine.frame_length
                                )
                                LOG.add("[wake-word] ✓ Audio stream reopened")
                            except Exception as stream_error:
                                LOG.add(f"[wake-word] ⚠️ Error reopening stream: {stream_error}")
                                import time
                                time.sleep(1.0)  # Wait before trying again
                                continue
                        else:
                            import time
                            time.sleep(0.5)
                            continue
                    
                    # Read audio from the microphone
                    pcm = self.audio_stream.read(self.porcupine.frame_length, exception_on_overflow=False)
                    pcm = struct.unpack_from("h" * self.porcupine.frame_length, pcm)
                    
                    # Compute audio volume (for debug)
                    frame_count += 1
                    if frame_count % 50 == 0:  # Log every 50 frames (~1.5 seconds)
                        audio_array = np.array(pcm, dtype=np.int16)
                        volume = np.abs(audio_array).mean()
                        if frame_count - last_volume_log >= 50:
                            LOG.add(f"[wake-word] 🎤 capturing audio... (average volume: {int(volume)})")
                            last_volume_log = frame_count
                    
                    # Process audio and detect the wake word
                    keyword_index = self.porcupine.process(pcm)
                    
                    if keyword_index >= 0:
                        LOG.add(f"[wake-word] ✓✓✓ WORD DETECTED: '{keywords[keyword_index]}'! ✓✓✓")
                        
                        # If OpenAI is enabled, start a conversation
                        if OPENAI_ENABLED and OPENAI_API_KEY:
                            LOG.add("[wake-word] 🤖 Starting conversation with OpenAI...")
                            self._trigger_conversation()
                        else:
                            # Fallback: fire a random action
                            LOG.add("[wake-word] 🎲 Firing random action...")
                            self._trigger_random_action()
                        
                        # Small pause to avoid detecting multiple times
                        import time
                        time.sleep(2.0)
                        
                except Exception as read_error:
                    if self.running:  # Only log if still running
                        LOG.add(f"[wake-word] error reading/processing audio: {read_error}")
                        # If the error is stream-related, try to reopen
                        if "stream" in str(read_error).lower() or "device" in str(read_error).lower():
                            if self.audio_stream:
                                try:
                                    self.audio_stream.stop_stream()
                                    self.audio_stream.close()
                                except:
                                    pass
                                self.audio_stream = None
                            import time
                            time.sleep(1.0)  # Wait before trying to reopen
                    
        except ImportError as e:
            LOG.add(f"[wake-word] ❌ error importing libraries: {e}")
            LOG.add("[wake-word] install with: pip install pvporcupine pyaudio")
        except Exception as e:
            LOG.add(f"[wake-word] ❌ detector error: {e}")
            import traceback
            LOG.add(f"[wake-word] traceback: {traceback.format_exc()}")
        finally:
            # Cleanup
            LOG.add("[wake-word] releasing resources...")
            if self.audio_stream:
                try:
                    self.audio_stream.stop_stream()
                    self.audio_stream.close()
                    LOG.add("[wake-word] audio stream closed")
                except:
                    pass
            if pa:
                try:
                    pa.terminate()
                    LOG.add("[wake-word] PyAudio terminated")
                except:
                    pass
            if self.porcupine:
                try:
                    self.porcupine.delete()
                    LOG.add("[wake-word] Porcupine deleted")
                except:
                    pass
            # Reset antenna when the detector stops (optional - can keep purple)
            # try:
            #     loop_reset = asyncio.new_event_loop()
            #     asyncio.set_event_loop(loop_reset)
            #     loop_reset.run_until_complete(CTRL.set_color(0, 0, 0))  # Off ou outra cor
            #     loop_reset.close()
            # except:
            #     pass
            LOG.add("[wake-word] detector stopped completely")
    
    def _trigger_conversation(self):
        """Starts the OpenAI conversation when the word is detected"""
        try:
            # Pause the detector to avoid audio conflicts
            self.pause()
            
            # Create a new event loop for the thread
            loop = asyncio.new_event_loop()
            asyncio.set_event_loop(loop)
            
            # Run the conversation
            loop.run_until_complete(CONVERSATION_MANAGER.handle_conversation())
            
            loop.close()
            
            # Resume the detector after the conversation ends
            self.resume()
        except Exception as e:
            LOG.add(f"[wake-word] error starting conversation: {e}")
            # Make sure the detector is resumed even on error
            self.resume()
    
    def _trigger_random_action(self):
        """Fires a random action when the word is detected"""
        try:
            # Create a new event loop for the thread
            loop = asyncio.new_event_loop()
            asyncio.set_event_loop(loop)
            
            # Run the random action
            loop.run_until_complete(CTRL.random_action())
            
            loop.close()
        except Exception as e:
            LOG.add(f"[wake-word] error firing action: {e}")

# ----------------- Control layer -----------------

class Log:
    def __init__(self):
        self._lines: List[str] = []

    def add(self, msg: str):
        line = msg.strip()
        print(line)
        self._lines.append(line)
        if len(self._lines) > 500:
            self._lines = self._lines[-500:]

    def dump(self) -> List[str]:
        return self._lines[-200:]

LOG = Log()

class SimulatedFurby:
    def __init__(self):
        self.connected = False
        self.address: Optional[str] = None

    async def connect(self, address: Optional[str] = None):
        await asyncio.sleep(0.2)
        self.connected = True
        self.address = address or "FA:KE:FU:RB:YY:00"
        LOG.add(f"[sim] connected to simulated Furby @ {self.address}")

    async def disconnect(self):
        if self.connected:
            self.connected = False
            LOG.add("[sim] disconnected")

    async def set_antenna_color(self, r: int, g: int, b: int):
        LOG.add(f"[sim] antena RGB=({r},{g},{b})")

    async def trigger_action(self, input: int, index: int, subindex: int, specific: int):
        LOG.add(f"[sim] action input={input}, index={index}, subindex={subindex}, specific={specific}")

    async def play_wav(self, wav_path: str):
        LOG.add(f"[sim] [audio] simulating audio playback: {Path(wav_path).name}")

class RealFurby:
    def __init__(self):
        if _pyfluff is None:
            raise RuntimeError("PyFluff not loaded")
        self._furby = _pyfluff()
        self.connected = False
        self.address: Optional[str] = None

    async def connect(self, address: Optional[str] = None):
        # PyFluff can discover it on its own; address is optional
        if address is None:
            await self._furby.connect()
        else:
            await self._furby.connect(address=address)
        self.connected = True
        self.address = address
        LOG.add("[real] connected to Furby via PyFluff")

    async def disconnect(self):
        await self._furby.disconnect()
        self.connected = False
        LOG.add("[real] disconnected")

    async def set_antenna_color(self, r: int, g: int, b: int):
        await self._furby.set_antenna_color(r, g, b)
        LOG.add(f"[real] antena RGB=({r},{g},{b})")

    async def trigger_action(self, input: int, index: int, subindex: int, specific: int):
        await self._furby.trigger_action(input=input, index=index, subindex=subindex, specific=specific)
        LOG.add(f"[real] action input={input}, index={index}, subindex={subindex}, specific={specific}")

    async def play_wav(self, wav_path: str):
        if not os.path.exists(wav_path):
            raise FileNotFoundError(f"File not found: {wav_path}")
        
        LOG.add(f"[audio] loading {wav_path}...")
        
        # Check whether it is already A18
        is_a18 = is_a18_file(wav_path)
        a18_path = None
        
        try:
            # Convert WAV to A18 if needed
            if not is_a18:
                LOG.add("[audio] converting WAV to A18...")
                try:
                    a18_path = convert_wav_to_a18(wav_path)
                    LOG.add(f"[audio] conversion complete: {Path(a18_path).name}")
                except Exception as e:
                    LOG.add(f"[audio] conversion error: {e}")
                    raise RuntimeError(f"Error converting WAV to A18: {e}")
            else:
                a18_path = wav_path
                LOG.add("[audio] file is already in A18 format")
            
            # Check whether connected
            if not self.connected:
                raise RuntimeError("Furby is not connected. Connect before playing audio.")
            
            # Try different upload methods
            methods_tried = []
            
            # Method 1: play_sound_file (PyFluff v0.3+)
            if hasattr(self._furby, 'play_sound_file'):
                try:
                    LOG.add("[audio] trying play_sound_file...")
                    await self._furby.play_sound_file(a18_path if is_a18 else wav_path)
                    LOG.add(f"[audio] audio sent via play_sound_file: {Path(a18_path).name}")
                    return
                except Exception as e:
                    methods_tried.append(f"play_sound_file: {e}")
                    LOG.add(f"[audio] play_sound_file failed: {e}")
            
            # Method 2: upload_and_play_sound
            if hasattr(self._furby, 'upload_and_play_sound'):
                try:
                    LOG.add("[audio] trying upload_and_play_sound...")
                    await self._furby.upload_and_play_sound(a18_path)
                    LOG.add(f"[audio] audio sent via upload_and_play_sound")
                    return
                except Exception as e:
                    methods_tried.append(f"upload_and_play_sound: {e}")
                    LOG.add(f"[audio] upload_and_play_sound failed: {e}")
            
            # Method 3: Upload via BLE using PyFluff's client/device
            # Tries to upload the A18 file directly via BLE characteristics
            if hasattr(self._furby, 'client') and self._furby.client:
                try:
                    LOG.add("[audio] trying upload via BLE client...")
                    await self._upload_a18_via_ble(a18_path)
                    LOG.add(f"[audio] audio sent via BLE client")
                    return
                except Exception as e:
                    methods_tried.append(f"BLE client upload: {e}")
                    LOG.add(f"[audio] upload via BLE client failed: {e}")
            
            # If no method worked
            error_msg = (
                "Could not send the audio to the Furby.\n\n"
                "Methods tried:\n" + "\n".join(f"  - {m}" for m in methods_tried) + "\n\n"
                "Alternatives:\n"
                "1. Use trigger_action with sound indices (e.g. input=1, index=20-30)\n"
                "2. Check that the Furby is connected\n"
                "3. Try using an already-converted A18 file\n\n"
                "Note: For full WAV → A18 conversion you may need "
                "external tools or the ctxis/Furby project on Windows."
            )
            LOG.add(f"[audio] ERROR: {error_msg}")
            raise RuntimeError(error_msg)
            
        finally:
            # Remove the temporary A18 file if one was created
            if a18_path and a18_path != wav_path and os.path.exists(a18_path):
                try:
                    os.unlink(a18_path)
                except:
                    pass
    
    async def _upload_a18_via_ble(self, a18_path: str):
        """
        Tries to upload the A18 file via BLE using PyFluff characteristics.
        This is an experimental implementation based on the Furby BLE protocol.
        """
        if not hasattr(self._furby, 'client') or not self._furby.client:
            raise RuntimeError("BLE client not available")
        
        # Read the A18 file
        with open(a18_path, 'rb') as f:
            a18_data = f.read()
        
        # Known Furby Connect UUIDs (may vary)
        # These are common values for file upload characteristics
        FILE_UPLOAD_CHAR_UUID = "6e400002-b5a3-f393-e0a9-e50e24dcca9e"  # Example
        
        # Try writing in chunks (BLE has a per-packet size limit)
        chunk_size = 20  # Typical BLE chunk size
        
        LOG.add(f"[audio] sending {len(a18_data)} bytes in chunks of {chunk_size}...")
        
        # This is a basic implementation - may need adjustments
        # based on PyFluff's real implementation
        raise NotImplementedError(
            "Direct BLE upload is not fully implemented yet. "
            "Use trigger_action or wait for full support in PyFluff."
        )

class Controller:
    def __init__(self):
        self.mode = "mock" if MOCK_MODE else "real"
        self.device = SimulatedFurby() if MOCK_MODE else RealFurby()
        self.lock = asyncio.Lock()

    async def scan(self) -> List[Dict[str, Any]]:
        # Warn if connected (connected devices may not appear in the scan)
        if self.device.connected:
            LOG.add("[scan] WARNING: Furby is connected. Connected devices may not appear in the scan.")
            LOG.add("[scan] If the Furby is not found, disconnect first and try again.")
        
        LOG.add("[scan] looking for BLE devices…")
        try:
            LOG.add("[scan] starting discovery (timeout: 5s)...")
            devices = await BleakScanner.discover(timeout=5.0)
            LOG.add(f"[scan] total BLE devices found: {len(devices)}")
            
            # Log all found devices for debug
            for d in devices[:10]:  # Limit to 10 to keep the log clean
                name = d.name or "No name"
                LOG.add(f"[scan] device: {name} @ {d.address}")
                
        except Exception as e:
            LOG.add(f"[scan] ERROR: {e}")
            LOG.add(f"[scan] error type: {type(e).__name__}")
            import traceback
            LOG.add(f"[scan] traceback: {traceback.format_exc()}")
            devices = []
        
        items = []
        for d in devices:
            name = d.name or ""
            if name and ("Furby" in name or "Furby Connect" in name or "BlueFur" in name):
                items.append({"name": d.name, "address": d.address})
        
        # In simulated mode, guarantee one fake entry for tests
        if MOCK_MODE and not items:
            items.append({"name": "Simulated Furby", "address": "FA:KE:FU:RB:YY:00"})
        
        LOG.add(f"[scan] Furbies found: {len(items)}")
        if items:
            for item in items:
                LOG.add(f"[scan]   - {item['name']} @ {item['address']}")
        else:
            LOG.add("[scan] No Furby found. Check that it is on and nearby.")
        
        return items

    async def connect(self, address: Optional[str] = None):
        async with self.lock:
            await self.device.connect(address or PREFERRED_ADDRESS)

    async def disconnect(self):
        async with self.lock:
            try:
                if self.device.connected:
                    await self.device.disconnect()
            except Exception as e:
                LOG.add(f"[disconnect] error disconnecting: {e}")
                # Force state cleanup even on error
                self.device.connected = False
                self.device.address = None

    async def reset(self):
        """Disconnects and clears the state completely"""
        async with self.lock:
            try:
                if self.device.connected:
                    await self.device.disconnect()
            except Exception as e:
                LOG.add(f"[reset] error disconnecting: {e}")
            finally:
                # Force state cleanup
                self.device.connected = False
                self.device.address = None
                LOG.add("[reset] state reset")

    async def set_color(self, r: int, g: int, b: int):
        async with self.lock:
            if not (0 <= r <= 255 and 0 <= g <= 255 and 0 <= b <= 255):
                raise ValueError("RGB between 0 and 255")
            await self.device.set_antenna_color(r, g, b)

    async def action(self, input: int, index: int, subindex: int, specific: int):
        async with self.lock:
            await self.device.trigger_action(input, index, subindex, specific)

    async def play_wav(self, wav_path: str):
        async with self.lock:
            await self.device.play_wav(wav_path)
    
    async def random_action(self):
        """Fires a random action on the Furby from the list of known actions"""
        async with self.lock:
            # List of fun Furby actions
            actions = [
                # Generic reactions (pets)
                (1, 0, 0, 0), (1, 0, 0, 1), (1, 0, 0, 3), (1, 0, 0, 4),
                (1,0,1,1),(1,0,1,2),(1, 0, 1, 3), (1, 0, 1, 4), (1, 0, 1, 5),
                (1, 2, 0, 0), (1, 2, 0, 1), (1, 2, 0, 2), (1, 2, 0, 3), (1,2,1,2),
                (1, 3, 0, 5), (1, 3, 0, 6), (1, 3, 0, 10), (1, 3, 0, 12),
                
                # Tickles
                (2, 0, 0, 0), (2, 0, 0, 1), (2, 0, 0, 2), (2, 0, 0, 3),
                (2, 0, 1, 0), (2, 0, 1, 1), (2, 0, 1, 2), (2, 0, 1, 4),
                (2, 3, 0, 0), (2, 3, 0, 1), (2, 3, 0, 4), (2, 3, 0, 11),
                
                # Pull/squeeze
                (3, 0, 0, 0), (3, 0, 0, 3), (3, 0, 0, 4), (3, 0, 0, 5),
                (3, 3, 0, 0), (3, 3, 0, 1), (3, 3, 0, 4), (3, 3, 0, 9),
                
                # Hugs
                (5, 0, 0, 0), (5, 0, 1, 0), (5, 0, 1, 1), (5, 0, 1, 2),
                (5, 3, 0, 0), (5, 3, 0, 3), (5, 3, 0, 4),
                
                # Farts & burps
                (7, 0, 0, 0), (7, 0, 0, 1), (7, 0, 0, 2), (7, 0, 0, 4),
                (7, 1, 0, 0), (7, 1, 0, 3), (7, 3, 0, 1), (7, 3, 0, 6),
                
                # Conversation
                (8, 0, 0, 0), (8, 0, 0, 1), (8, 0, 0, 3), (8, 0, 0, 9),
                (8, 0, 1, 0), (8, 0, 1, 3), (8, 0, 1, 4), (8, 0, 1, 9),
                (8, 3, 0, 0), (8, 3, 0, 3), (8, 3, 0, 7), (8, 3, 0, 17),
                
                # Shaking
                (9, 0, 0, 1), (9, 0, 1, 0), (9, 0, 1, 2), (9, 0, 1, 3),
                (9, 3, 0, 0), (9, 3, 0, 3), (9, 3, 0, 4),
                
                # Upside down
                (10, 0, 1, 0), (10, 0, 1, 1), (10, 0, 1, 4), (10, 0, 1, 6),
                (10, 3, 0, 0), (10, 3, 0, 4), (10, 3, 0, 6),
                
                # Hiccup/burp
                (16, 0, 0, 0), (16, 0, 2, 0), (16, 0, 2, 1), (16, 0, 2, 3),
                
                # Singing/dancing
                (17, 0, 0, 0), (17, 0, 0, 1), (17, 0, 0, 4), (17, 0, 0, 5),
                (17, 3, 0, 0), (17, 3, 0, 1), (17, 3, 0, 4), (17, 3, 0, 5),
                
                # Music reaction
                (18, 0, 1, 0), (18, 0, 1, 1), (18, 0, 1, 3), (18, 0, 1, 6),
                
                # Loud noise
                (20, 0, 0, 0), (20, 0, 0, 1), (20, 0, 0, 6),
                
                # Bored actions
                (24, 2, 0, 0), (24, 2, 0, 1), (24, 2, 0, 2), (24, 2, 1, 0),
                (24, 3, 0, 0), (24, 3, 0, 2), (24, 3, 0, 6),
            ]
            
            # Pick a random action from the list
            input_val, index_val, subindex_val, specific_val = random.choice(actions)
            
            LOG.add(f"[random] 🎲 Random action: input={input_val}, index={index_val}, subindex={subindex_val}, specific={specific_val}")
            await self.device.trigger_action(input_val, index_val, subindex_val, specific_val)

CTRL = Controller()

# Global wake word detector instance (created after CTRL)
WAKE_WORD_DETECTOR = WakeWordDetector()

# ----------------- Auto-Connect Background Task -----------------

class AutoConnectManager:
    """Manages auto-connect - scans and connects continuously until it succeeds"""
    
    def __init__(self):
        self.running = False
        self.task: Optional[asyncio.Task] = None
    
    async def _auto_connect_loop(self):
        """Loop that scans and tries to connect continuously"""
        LOG.add("[auto-connect] 🔄 Starting auto-connect loop...")
        scan_interval = 5.0  # Scans every 5 seconds when not connected
        was_connected = False  # Track previous connection state
        
        while self.running:
            try:
                # Check whether already connected
                if CTRL.device.connected:
                    # If it just connected (transition from disconnected to connected)
                    if not was_connected:
                        LOG.add("[auto-connect] ✅ Furby connected! Starting wake word detector...")
                        # Start the wake word detector automatically
                        WAKE_WORD_DETECTOR.start()
                        was_connected = True
                    # If already connected, check the wake word detector is running
                    elif not WAKE_WORD_DETECTOR.running:
                        LOG.add("[auto-connect] ⚠️ Wake word detector is not running. Trying to start...")
                        WAKE_WORD_DETECTOR.start()
                    
                    await asyncio.sleep(2.0)  # Check every 2 seconds when connected
                    continue
                
                # Not connected
                if was_connected:
                    LOG.add("[auto-connect] ⚠️ Furby disconnected. Stopping wake word detector...")
                    WAKE_WORD_DETECTOR.stop()
                    was_connected = False
                
                # Try to scan and connect
                LOG.add("[auto-connect] 🔍 Not connected. Scanning devices...")
                
                try:
                    devices = await CTRL.scan()
                    
                    if devices and len(devices) > 0:
                        # Try to connect to the first Furby found or the preferred address
                        target_address = None
                        
                        if PREFERRED_ADDRESS:
                            # Look for the preferred address first
                            for device in devices:
                                if device.get("address") == PREFERRED_ADDRESS:
                                    target_address = PREFERRED_ADDRESS
                                    break
                        
                        # If the preferred one was not found or there is none, use the first
                        if not target_address and devices:
                            target_address = devices[0].get("address")
                        
                        if target_address:
                            LOG.add(f"[auto-connect] 🔌 Trying to connect to Furby @ {target_address}...")
                            try:
                                await CTRL.connect(target_address)
                                if CTRL.device.connected:
                                    LOG.add(f"[auto-connect] ✅ Successfully connected to Furby @ {target_address}!")
                                    # Start the wake word detector immediately after connecting
                                    LOG.add("[auto-connect] 🎤 Starting wake word detector automatically...")
                                    WAKE_WORD_DETECTOR.start()
                                    was_connected = True
                                    await asyncio.sleep(0.5)  # Small pause before continuing
                                    continue
                                else:
                                    LOG.add("[auto-connect] ⚠️ Connection attempt failed (no error)")
                            except Exception as conn_error:
                                LOG.add(f"[auto-connect] ⚠️ Error connecting: {conn_error}")
                        else:
                            LOG.add("[auto-connect] ⚠️ No valid address found")
                    else:
                        LOG.add("[auto-connect] 🔍 No Furby found in scan")
                
                except Exception as scan_error:
                    LOG.add(f"[auto-connect] ⚠️ Scan error: {scan_error}")
                
                # Wait before trying again
                await asyncio.sleep(scan_interval)
                
            except asyncio.CancelledError:
                LOG.add("[auto-connect] ⏹ Connection loop cancelled")
                raise
            except Exception as e:
                LOG.add(f"[auto-connect] ❌ Error in connection loop: {e}")
                import traceback
                LOG.add(f"[auto-connect] {traceback.format_exc()}")
                await asyncio.sleep(scan_interval)
    
    def start(self):
        """Starts the auto-connect loop"""
        if self.running:
            LOG.add("[auto-connect] ⚠️ Auto-connect is already running")
            return
        
        self.running = True
        self.task = asyncio.create_task(self._auto_connect_loop())
        LOG.add("[auto-connect] ✅ Auto-connect started")
    
    def stop(self):
        """Stops the auto-connect loop"""
        if not self.running:
            return
        
        self.running = False
        if self.task:
            self.task.cancel()
        LOG.add("[auto-connect] ⏹ Auto-connect stopped")

AUTO_CONNECT_MANAGER = AutoConnectManager()

# ----------------- FastAPI -----------------

app = FastAPI(title="Furby Web (PyFluff-ready)")

class ColorBody(BaseModel):
    r: int
    g: int
    b: int

class ActionBody(BaseModel):
    input: int
    index: int
    subindex: int
    specific: int

class ActionScanBody(BaseModel):
    input_start: int = 1
    input_end: int = 1
    index_start: int = 0
    index_end: int = 50
    subindex_start: int = 0
    subindex_end: int = 5
    specific_start: int = 0
    specific_end: int = 10
    cooldown: float = 2.5
    silence_check: bool = True
    silence_threshold: float = 80.0
    silence_window: float = 1.0
    resume: bool = False

@app.get("/api/mode")
async def get_mode():
    return {
        "mode": CTRL.mode, 
        "preferredAddress": PREFERRED_ADDRESS,
        "openai_enabled": OPENAI_ENABLED,
        "has_openai_key": bool(OPENAI_API_KEY),
        "porcupine_enabled": PORCUPINE_ENABLED,
        "has_porcupine_key": bool(PORCUPINE_ACCESS_KEY)
    }

@app.get("/api/scan")
async def api_scan():
    items = await CTRL.scan()
    return {"devices": items}

@app.post("/api/connect")
async def api_connect(address: Optional[str] = None):
    try:
        await CTRL.connect(address)
        return {"ok": True, "address": address or PREFERRED_ADDRESS}
    except Exception as e:
        LOG.add(f"[connect] error: {e}")
        raise HTTPException(status_code=500, detail=str(e))

@app.post("/api/disconnect")
async def api_disconnect():
    try:
        await CTRL.disconnect()
        return {"ok": True}
    except Exception as e:
        LOG.add(f"[disconnect] error: {e}")
        raise HTTPException(status_code=500, detail=str(e))

@app.post("/api/reset")
async def api_reset():
    """Disconnects and resets the state completely"""
    try:
        await CTRL.reset()
        return {"ok": True, "message": "State reset successfully"}
    except Exception as e:
        LOG.add(f"[reset] error: {e}")
        raise HTTPException(status_code=500, detail=str(e))

@app.post("/api/antenna")
async def api_antenna(body: ColorBody):
    try:
        await CTRL.set_color(body.r, body.g, body.b)
        return {"ok": True}
    except Exception as e:
        LOG.add(f"[antenna] error: {e}")
        raise HTTPException(status_code=400, detail=str(e))

@app.post("/api/action")
async def api_action(body: ActionBody):
    try:
        await CTRL.action(body.input, body.index, body.subindex, body.specific)
        return {"ok": True}
    except Exception as e:
        LOG.add(f"[action] error: {e}")
        raise HTTPException(status_code=400, detail=str(e))

@app.post("/api/play-audio")
async def api_play_audio(file: UploadFile = File(...)):
    try:
        # Validate file extension
        if not file.filename.lower().endswith('.wav'):
            raise HTTPException(status_code=400, detail="Only WAV files are supported")
        
        # Save the file temporarily
        with tempfile.NamedTemporaryFile(suffix=".wav", delete=False) as tmp:
            wav_path = tmp.name
            content = await file.read()
            tmp.write(content)
        
        try:
            # Play the audio on the Furby
            await CTRL.play_wav(wav_path)
            return {"ok": True, "filename": file.filename}
        finally:
            # Clean up the temporary file
            try:
                os.unlink(wav_path)
            except:
                pass
    except HTTPException:
        raise
    except Exception as e:
        LOG.add(f"[play-audio] error: {e}")
        raise HTTPException(status_code=500, detail=str(e))

@app.post("/api/play-audio-path")
async def api_play_audio_path(wav_path: str):
    try:
        await CTRL.play_wav(wav_path)
        return {"ok": True, "path": wav_path}
    except Exception as e:
        LOG.add(f"[play-audio-path] error: {e}")
        raise HTTPException(status_code=400, detail=str(e))

@app.post("/api/random-action")
async def api_random_action():
    """Fires a random action on the Furby"""
    try:
        await CTRL.random_action()
        return {"ok": True, "message": "Random action fired!"}
    except Exception as e:
        LOG.add(f"[random-action] error: {e}")
        raise HTTPException(status_code=500, detail=str(e))

@app.post("/api/action-scan/start")
async def api_action_scan_start(body: ActionScanBody):
    try:
        ACTION_SCANNER.start(body.dict())
        return {"ok": True, "message": "Scanner started!"}
    except Exception as e:
        LOG.add(f"[action-scan] error starting: {e}")
        raise HTTPException(status_code=400, detail=str(e))

@app.post("/api/action-scan/stop")
async def api_action_scan_stop():
    try:
        ACTION_SCANNER.stop()
        return {"ok": True, "message": "Scanner stop requested"}
    except Exception as e:
        LOG.add(f"[action-scan] error stopping: {e}")
        raise HTTPException(status_code=400, detail=str(e))

@app.get("/api/action-scan/status")
async def api_action_scan_status():
    return ACTION_SCANNER.status()

@app.post("/api/wake-word/start")
async def api_wake_word_start():
    """Starts the wake word detector"""
    try:
        WAKE_WORD_DETECTOR.start()
        return {"ok": True, "message": "Wake word detector started"}
    except Exception as e:
        LOG.add(f"[wake-word] error starting: {e}")
        raise HTTPException(status_code=500, detail=str(e))

@app.post("/api/wake-word/stop")
async def api_wake_word_stop():
    """Stops the wake word detector"""
    try:
        WAKE_WORD_DETECTOR.stop()
        return {"ok": True, "message": "Wake word detector stopped"}
    except Exception as e:
        LOG.add(f"[wake-word] error stopping: {e}")
        raise HTTPException(status_code=500, detail=str(e))

@app.get("/api/wake-word/status")
async def api_wake_word_status():
    """Returns the wake word detector and OpenAI status"""
    return {
        "running": WAKE_WORD_DETECTOR.running,
        "enabled": PORCUPINE_ENABLED,
        "keyword": PORCUPINE_KEYWORD,
        "has_access_key": bool(PORCUPINE_ACCESS_KEY),
        "openai_enabled": OPENAI_ENABLED,
        "has_openai_key": bool(OPENAI_API_KEY),
        "conversation_timeout": CONVERSATION_TIMEOUT
    }

@app.get("/api/log")
async def api_log():
    return {"lines": CTRL.device.__class__.__name__ + " | " + CTRL.mode, "log": LOG.dump()}

# Very simple page (HTML + JS) to control from the browser

INDEX_HTML = """
<!doctype html>
<html>
<head>
  <meta charset='utf-8'/>
  <meta name='viewport' content='width=device-width, initial-scale=1'/>
  <meta http-equiv='Cache-Control' content='no-cache, no-store, must-revalidate'/>
  <meta http-equiv='Pragma' content='no-cache'/>
  <meta http-equiv='Expires' content='0'/>
  <title>Furby Web - PyFluff Ready</title>
  <style>
    body { font-family: ui-sans-serif, system-ui; max-width: 900px; margin: 24px auto; padding: 0 16px; }
    h1 { margin: 0 0 8px; }
    #mode { padding: 12px; background: #e0f2fe; border: 1px solid #0284c7; border-radius: 8px; margin: 16px 0; font-weight: 600; color: #0c4a6e; }
    .row { display: flex; gap: 8px; align-items: center; flex-wrap: wrap; }
    button { padding: 8px 12px; border: 1px solid #ccc; border-radius: 8px; background: #f9f9f9; cursor: pointer; }
    button:hover { background: #eee; }
    input[type="number"] { width: 80px; }
    #log { height: 220px; overflow: auto; border: 1px solid #ddd; padding: 8px; border-radius: 8px; background: #fafafa; font-family: monospace; font-size: 12px; }
    .card { border: 1px solid #e5e7eb; border-radius: 12px; padding: 16px; margin: 12px 0; }
    label { font-size: 12px; color: #555; }
    select { padding: 6px; }
  </style>
</head>
<body>
  <h1>Furby Web <small>(PyFluff-ready)</small></h1>
  <div id="mode" style="padding: 12px; background: #e0f2fe; border: 1px solid #0284c7; border-radius: 8px; margin: 16px 0; font-weight: 600; color: #0c4a6e;">Loading mode...</div>
  <noscript>
    <div style="padding: 8px; background: #fee2e2; border: 1px solid #dc2626; border-radius: 4px; margin: 8px 0; font-size: 12px;">
      JavaScript is not working - enable it to use the panel.
    </div>
  </noscript>

  <div class="card">
    <h3>1) Scan & Connect</h3>
    <div class="row">
      <button id="scan">Scan</button>
      <select id="devices"></select>
      <button id="connect">Connect</button>
      <button id="disconnect">Disconnect</button>
      <button id="reset" style="background: #fee2e2; border-color: #dc2626; color: #991b1b;">Reset</button>
    </div>
    <div style="font-size: 11px; color: #888; margin-top: 8px; padding-top: 8px; border-top: 1px solid #eee;">
      <strong>Tip:</strong> If the scan does not find the Furby, click "Reset" to disconnect and clear the state, then scan again.
    </div>
  </div>

  <div class="card">
    <h3>2) Antenna Color</h3>
    <div class="row">
      <label>RGB:</label>
      <input type="number" id="r" min="0" max="255" value="128"/>
      <input type="number" id="g" min="0" max="255" value="0"/>
      <input type="number" id="b" min="0" max="255" value="128"/>
      <button id="applyColor">Apply</button>
    </div>
  </div>

  <div class="card">
    <h3>3) Action</h3>
    <div style="font-size: 12px; color: #666; margin-bottom: 8px;">
      <strong>Parameters:</strong><br/>
      <strong>input:</strong> Action type (1=trigger, 2=set, etc.)<br/>
      <strong>index:</strong> Action index (0-255)<br/>
      <strong>subindex:</strong> Action sub-index (0-255)<br/>
      <strong>specific:</strong> Specific action ID (0-255)
    </div>
    <div class="row" style="margin-bottom: 8px;">
      <label>input</label><input type="number" id="ainput" value="1" min="0" max="255"/>
      <label>index</label><input type="number" id="aindex" value="0" min="0" max="255"/>
      <label>subindex</label><input type="number" id="asub" value="0" min="0" max="255"/>
      <label>specific</label><input type="number" id="aspec" value="0" min="0" max="255"/>
      <button id="sendAction">Send Action</button>
    </div>
    <div style="font-size: 11px; color: #888; margin-top: 8px; padding-top: 8px; border-top: 1px solid #eee;">
      <strong>Common values to test:</strong><br/>
      • input=1, index=1-10, subindex=0, specific=0 (basic actions)<br/>
      • input=1, index=20-30, subindex=0, specific=0 (sound effects)<br/>
      • Try different combinations to discover new actions!
    </div>
  </div>

  <div class="card">
    <h3>4) Play Audio</h3>
    <div style="font-size: 12px; color: #666; margin-bottom: 8px;">
      <strong>Send a WAV file to play on the Furby:</strong>
    </div>
    <div class="row">
      <input type="file" id="audioFile" accept=".wav" style="padding: 6px; border: 1px solid #ccc; border-radius: 4px;"/>
      <button id="playAudio">Play Audio</button>
    </div>
    <div style="font-size: 11px; color: #888; margin-top: 8px; padding-top: 8px; border-top: 1px solid #eee;">
      <strong>Note:</strong> Only WAV files are supported. The file will be converted to the Furby A1800 format.
    </div>
  </div>

  <div class="card">
    <h3>5) Random Action & Wake Word</h3>
    <div style="font-size: 12px; color: #666; margin-bottom: 8px;">
      <strong>Fire random actions (4 values) manually or by voice command:</strong><br/>
      <span style="font-size: 11px; color: #888;">Generates random values for: input, index, subindex, specific</span>
    </div>
    <div class="row" style="margin-bottom: 12px;">
      <button id="randomAction" style="background: #dbeafe; border-color: #3b82f6; color: #1e40af; font-weight: 600;">🎲 Random Action</button>
    </div>
    <div style="border-top: 1px solid #eee; padding-top: 12px; margin-top: 12px;">
      <div style="font-size: 12px; color: #666; margin-bottom: 8px;">
        <strong>Wake Word Detector (Porcupine):</strong>
      </div>
      <div id="wakeWordStatus" style="padding: 8px; background: #f3f4f6; border: 1px solid #d1d5db; border-radius: 4px; margin-bottom: 8px; font-size: 12px;">
        Loading status...
      </div>
      <div class="row">
        <button id="startWakeWord" style="background: #d1fae5; border-color: #10b981; color: #065f46;">▶ Start</button>
        <button id="stopWakeWord" style="background: #fee2e2; border-color: #ef4444; color: #991b1b;">⏸ Stop</button>
      </div>
    </div>
    <div style="font-size: 11px; color: #888; margin-top: 8px; padding-top: 8px; border-top: 1px solid #eee;">
      <strong>🤖 OpenAI Mode:</strong> If enabled, say the wake word, ask your question, and the Furby responds through the computer + performs a random action!<br/>
      <strong>🎲 Simple Mode:</strong> If OpenAI is disabled, it just fires a random action on the Furby.<br/><br/>
      <strong>Wake Word Setup:</strong><br/>
      Set PORCUPINE_ACCESS_KEY and PORCUPINE_ENABLED=true in .env<br/>
      Get it at: <a href="https://console.picovoice.ai/" target="_blank">https://console.picovoice.ai/</a><br/><br/>
      <strong>OpenAI Setup (optional):</strong><br/>
      Set OPENAI_API_KEY and OPENAI_ENABLED=true in .env<br/>
      Get it at: <a href="https://platform.openai.com/api-keys" target="_blank">https://platform.openai.com/api-keys</a>
    </div>
  </div>

  <div class="card">
    <h3>6) Action Scanner (Beta)</h3>
    <div style="font-size: 12px; color: #666; margin-bottom: 8px;">
      <strong>Discover silent combinations</strong> — sweeps inputs/index/subindex/specific and marks silent candidates.<br/>
      Use with the Furby connected in a quiet environment.
    </div>
    <div class="row" style="flex-wrap: wrap; gap: 6px;">
      <label>input</label><input type="number" id="scanInputStart" value="1" min="0" max="255"/>
      <label>→</label><input type="number" id="scanInputEnd" value="1" min="0" max="255"/>
      <label>index</label><input type="number" id="scanIndexStart" value="0" min="0" max="255"/>
      <label>→</label><input type="number" id="scanIndexEnd" value="50" min="0" max="255"/>
      <label>sub</label><input type="number" id="scanSubStart" value="0" min="0" max="255"/>
      <label>→</label><input type="number" id="scanSubEnd" value="5" min="0" max="255"/>
      <label>spec</label><input type="number" id="scanSpecStart" value="0" min="0" max="255"/>
      <label>→</label><input type="number" id="scanSpecEnd" value="10" min="0" max="255"/>
    </div>
    <div class="row" style="margin-top: 8px; flex-wrap: wrap; gap: 6px;">
      <label>Cooldown (s)</label><input type="number" id="scanCooldown" value="2.5" step="0.5"/>
      <label>Silence?</label><input type="checkbox" id="scanSilence" checked/>
      <label>Threshold</label><input type="number" id="scanThreshold" value="80" step="5"/>
      <label>Window (s)</label><input type="number" id="scanWindow" value="1.0" step="0.1"/>
      <label>Resume saved state?</label><input type="checkbox" id="scanResume"/>
    </div>
    <div class="row" style="margin-top: 8px;">
      <button id="startActionScan" style="background:#fef3c7;border-color:#f59e0b;color:#92400e;">▶ Start Sweep</button>
      <button id="stopActionScan" style="background:#fee2e2;border-color:#ef4444;color:#991b1b;">⏹ Stop</button>
    </div>
    <div id="actionScanStatus" style="font-size:12px;margin-top:8px; background:#f3f4f6;padding:8px;border-radius:6px;border:1px solid #e5e7eb;">
      Status: waiting...
    </div>
  </div>

  <div class="card">
    <h3>Log</h3>
    <div id="log"></div>
  </div>

<script>
async function refreshMode(){
  try {
    console.log('Chamando /api/mode...');
    const res = await fetch('/api/mode');
    const j = await res.json();
    console.log('Response:', j);
    let modeText = 'Mode: ' + j.mode;
    if (j.preferredAddress) {
      modeText += ' | Preferred=' + j.preferredAddress;
    }
    
    // Add OpenAI status
    if (j.openai_enabled && j.has_openai_key) {
      modeText += ' | 🤖 OpenAI: ACTIVE';
    } else if (!j.has_openai_key) {
      modeText += ' | ⚠️ OpenAI: NO API KEY';
    } else if (!j.openai_enabled) {
      modeText += ' | ⚠️ OpenAI: DISABLED';
    }
    
    document.getElementById('mode').innerText = modeText;
  } catch(e) {
    console.error('Error loading mode:', e);
    document.getElementById('mode').innerText = 'Error loading mode: ' + e.message;
  }
}
async function scan(){
  const btn = document.getElementById('scan');
  const sel = document.getElementById('devices');
  
  try {
    btn.disabled = true;
    btn.innerText = 'Scanning...';
    sel.innerHTML = '<option>Looking for devices...</option>';
    
    console.log('Starting scan...');
    const res = await fetch('/api/scan');
    
    if (!res.ok) {
      throw new Error('HTTP error: ' + res.status);
    }
    
    const j = await res.json();
    console.log('Devices found:', j.devices);
    
    sel.innerHTML = '';
    
    if (j.devices && j.devices.length > 0) {
      j.devices.forEach(function(d) {
        const opt = document.createElement('option');
        opt.value = d.address;
        opt.text = d.name + ' (' + d.address + ')';
        sel.appendChild(opt);
      });
      alert('Found ' + j.devices.length + ' device(s)');
    } else {
      sel.innerHTML = '<option>No devices found</option>';
      alert('No Furby found. Check that it is on and near the computer.');
    }
  } catch(e) {
    console.error('Scan error:', e);
    sel.innerHTML = '<option>Scan failed</option>';
    alert('Scan failed: ' + e.message);
  } finally {
    btn.disabled = false;
    btn.innerText = 'Scan';
    await log();
  }
}
async function connect(){
  const sel = document.getElementById('devices');
  const address = sel.value || '';
  await fetch('/api/connect?address='+encodeURIComponent(address), {method:'POST'});
  await log();
}
async function disconnect(){
  await fetch('/api/disconnect', {method:'POST'});
  await log();
}
async function reset(){
  try {
    const btn = document.getElementById('reset');
    btn.disabled = true;
    btn.innerText = 'Resetting...';
    
    const res = await fetch('/api/reset', {method:'POST'});
    const j = await res.json();
    
    if (res.ok) {
      alert('State reset successfully! You can scan again now.');
    } else {
      throw new Error(j.detail || 'Reset failed');
    }
  } catch(e) {
    console.error('Reset error:', e);
    alert('Reset failed: ' + e.message);
  } finally {
    const btn = document.getElementById('reset');
    btn.disabled = false;
    btn.innerText = 'Reset';
    await log();
  }
}
async function applyColor(){
  const r = +document.getElementById('r').value;
  const g = +document.getElementById('g').value;
  const b = +document.getElementById('b').value;
  await fetch('/api/antenna', {method:'POST', headers:{'Content-Type':'application/json'}, body: JSON.stringify({r,g,b})});
  await log();
}
async function sendAction(){
  const input = +document.getElementById('ainput').value;
  const index = +document.getElementById('aindex').value;
  const subindex = +document.getElementById('asub').value;
  const specific = +document.getElementById('aspec').value;
  await fetch('/api/action', {method:'POST', headers:{'Content-Type':'application/json'}, body: JSON.stringify({input,index,subindex,specific})});
  await log();
}
async function playAudio(){
  const fileInput = document.getElementById('audioFile');
  const btn = document.getElementById('playAudio');
  
  if (!fileInput.files || fileInput.files.length === 0) {
    alert('Please select a WAV file');
    return;
  }
  
  const file = fileInput.files[0];
  
  if (!file.name.toLowerCase().endsWith('.wav')) {
    alert('Only WAV files are supported');
    return;
  }
  
  try {
    btn.disabled = true;
    btn.innerText = 'Sending...';
    
    const formData = new FormData();
    formData.append('file', file);
    
    const res = await fetch('/api/play-audio', {
      method: 'POST',
      body: formData
    });
    
    if (!res.ok) {
      const error = await res.json();
      throw new Error(error.detail || 'Error playing audio');
    }
    
    const result = await res.json();
    alert('Audio sent successfully!');
  } catch(e) {
    console.error('Error playing audio:', e);
    alert('Error playing audio: ' + e.message);
  } finally {
    btn.disabled = false;
    btn.innerText = 'Play Audio';
    await log();
  }
}
async function randomAction(){
  const btn = document.getElementById('randomAction');
  
  try {
    btn.disabled = true;
    btn.innerText = '🎲 Firing...';
    
    const res = await fetch('/api/random-action', {method: 'POST'});
    
    if (!res.ok) {
      const error = await res.json();
      throw new Error(error.detail || 'Error firing random action');
    }
    
    await log();
  } catch(e) {
    console.error('Error firing random action:', e);
    alert('Error: ' + e.message);
  } finally {
    btn.disabled = false;
    btn.innerText = '🎲 Random Action';
  }
}
async function refreshWakeWordStatus(){
  try {
    const res = await fetch('/api/wake-word/status');
    const status = await res.json();
    
    const statusDiv = document.getElementById('wakeWordStatus');
    let statusText = '';
    
    if (!status.enabled) {
      statusText = '⚠️ Detector disabled (set PORCUPINE_ENABLED=true in .env)';
    } else if (!status.has_access_key) {
      statusText = '⚠️ Access key not configured (set PORCUPINE_ACCESS_KEY in .env)';
    } else if (status.running) {
      const mode = status.openai_enabled && status.has_openai_key ? '🤖 OPENAI MODE' : '🎲 SIMPLE MODE';
      statusText = '✅ Detector ACTIVE - ' + mode + ' - Word: "' + status.keyword + '"';
      if (status.openai_enabled && status.has_openai_key) {
        statusText += ' (record ' + status.conversation_timeout + 's)';
      }
      statusDiv.style.background = '#d1fae5';
      statusDiv.style.borderColor = '#10b981';
    } else {
      const mode = status.openai_enabled && status.has_openai_key ? '🤖 OPENAI MODE' : '🎲 SIMPLE MODE';
      statusText = '⏸ Detector stopped - ' + mode + ' - Word: "' + status.keyword + '"';
      statusDiv.style.background = '#f3f4f6';
      statusDiv.style.borderColor = '#d1d5db';
    }
    
    statusDiv.innerText = statusText;
  } catch(e) {
    console.error('Error getting status:', e);
    document.getElementById('wakeWordStatus').innerText = '❌ Error getting status';
  }
}
async function startWakeWord(){
  const btn = document.getElementById('startWakeWord');
  
  try {
    btn.disabled = true;
    btn.innerText = 'Starting...';
    
    const res = await fetch('/api/wake-word/start', {method: 'POST'});
    
    if (!res.ok) {
      const error = await res.json();
      throw new Error(error.detail || 'Error starting detector');
    }
    
    await refreshWakeWordStatus();
    await log();
  } catch(e) {
    console.error('Error starting detector:', e);
    alert('Error starting: ' + e.message);
  } finally {
    btn.disabled = false;
    btn.innerText = '▶ Start';
  }
}
async function stopWakeWord(){
  const btn = document.getElementById('stopWakeWord');
  
  try {
    btn.disabled = true;
    btn.innerText = 'Stopping...';
    
    const res = await fetch('/api/wake-word/stop', {method: 'POST'});
    
    if (!res.ok) {
      const error = await res.json();
      throw new Error(error.detail || 'Error stopping detector');
    }
    
    await refreshWakeWordStatus();
    await log();
  } catch(e) {
    console.error('Error stopping detector:', e);
    alert('Error stopping: ' + e.message);
  } finally {
    btn.disabled = false;
    btn.innerText = '⏸ Stop';
  }
}

async function startActionScan(){
  const body = {
    input_start: +document.getElementById('scanInputStart').value,
    input_end: +document.getElementById('scanInputEnd').value,
    index_start: +document.getElementById('scanIndexStart').value,
    index_end: +document.getElementById('scanIndexEnd').value,
    subindex_start: +document.getElementById('scanSubStart').value,
    subindex_end: +document.getElementById('scanSubEnd').value,
    specific_start: +document.getElementById('scanSpecStart').value,
    specific_end: +document.getElementById('scanSpecEnd').value,
    cooldown: +document.getElementById('scanCooldown').value,
    silence_check: document.getElementById('scanSilence').checked,
    silence_threshold: +document.getElementById('scanThreshold').value,
    silence_window: +document.getElementById('scanWindow').value,
    resume: document.getElementById('scanResume').checked
  };
  try {
    await fetch('/api/action-scan/start', {
      method: 'POST',
      headers: {'Content-Type':'application/json'},
      body: JSON.stringify(body)
    });
    await refreshActionScanStatus();
  } catch(e) {
    alert('Error starting scan: ' + e.message);
  }
}

async function stopActionScan(){
  try {
    await fetch('/api/action-scan/stop', {method:'POST'});
    await refreshActionScanStatus();
  } catch(e) {
    alert('Error stopping scan: ' + e.message);
  }
}

async function refreshActionScanStatus(){
  try {
    const res = await fetch('/api/action-scan/status');
    const status = await res.json();
    const div = document.getElementById('actionScanStatus');
    let text = '';
    text += status.running ? '🟢 Running\\n' : '⚪ Stopped\\n';
    if (status.current) {
      text += `Current: input=${status.current.input}, index=${status.current.index}, sub=${status.current.subindex}, spec=${status.current.specific}\\n`;
    }
    text += `Processed: ${status.processed || 0}\\n`;
    if (status.lastVolume) {
      text += `Last average volume: ${status.lastVolume.toFixed(1)}\\n`;
    }
    if (status.settings) {
      text += `Cooldown: ${status.settings.cooldown || '-'}s | Threshold: ${status.settings.silence_threshold || '-'}`;
      text += status.settings.silence_check ? ' (monitoring silence)\\n' : ' (no silence check)\\n';
    }
    if (status.silentCandidates && status.silentCandidates.length) {
      text += 'Latest silent ones:\\n';
      status.silentCandidates.slice(-5).forEach(c => {
        text += `• in=${c.input}, idx=${c.index}, sub=${c.subindex}, spec=${c.specific} ${c.notes ? '('+c.notes+')' : ''}\\n`;
      });
    } else {
      text += 'No silent candidates recorded yet.\\n';
    }
    text += `State saved in: ${status.stateFile}\\nResults in: ${status.resultsFile}`;
    div.innerText = text;
  } catch(e) {
    console.error(e);
    document.getElementById('actionScanStatus').innerText = 'Error loading status: ' + e.message;
  }
}
async function log(){
  const res = await fetch('/api/log');
  const j = await res.json();
  const div = document.getElementById('log');
  if (j.log && Array.isArray(j.log)) {
    var newline = String.fromCharCode(10);
    div.innerText = j.log.join(newline);
  } else {
    div.innerText = 'No log available';
  }
  div.scrollTop = div.scrollHeight;
}

// Initialize - multiple attempts to make sure it runs
function initApp() {
  try {
    console.log('Initializing app...');
    refreshMode();
    refreshWakeWordStatus();
    
    var scanBtn = document.getElementById('scan');
    if (scanBtn) {
      scanBtn.onclick = scan;
      console.log('Scan button configured');
    } else {
      console.error('Scan button not found!');
    }
    
    var connectBtn = document.getElementById('connect');
    if (connectBtn) connectBtn.onclick = connect;
    
    var disconnectBtn = document.getElementById('disconnect');
    if (disconnectBtn) disconnectBtn.onclick = disconnect;
    
    var resetBtn = document.getElementById('reset');
    if (resetBtn) resetBtn.onclick = reset;
    
    var applyColorBtn = document.getElementById('applyColor');
    if (applyColorBtn) applyColorBtn.onclick = applyColor;
    
    var sendActionBtn = document.getElementById('sendAction');
    if (sendActionBtn) sendActionBtn.onclick = sendAction;
    
    var playAudioBtn = document.getElementById('playAudio');
    if (playAudioBtn) playAudioBtn.onclick = playAudio;
    
    var randomActionBtn = document.getElementById('randomAction');
    if (randomActionBtn) randomActionBtn.onclick = randomAction;
    
    var startWakeWordBtn = document.getElementById('startWakeWord');
    if (startWakeWordBtn) startWakeWordBtn.onclick = startWakeWord;
    
    var stopWakeWordBtn = document.getElementById('stopWakeWord');
    if (stopWakeWordBtn) stopWakeWordBtn.onclick = stopWakeWord;
    
    var startActionScanBtn = document.getElementById('startActionScan');
    if (startActionScanBtn) startActionScanBtn.onclick = startActionScan;
    var stopActionScanBtn = document.getElementById('stopActionScan');
    if (stopActionScanBtn) stopActionScanBtn.onclick = stopActionScan;
    
    setInterval(log, 1200);
    setInterval(refreshWakeWordStatus, 3000);
    setInterval(refreshActionScanStatus, 5000);
    refreshActionScanStatus();
    console.log('App initialized successfully');
  } catch(e) {
    console.error('Error initializing app:', e);
    setTimeout(initApp, 100);
  }
}

// Try to initialize immediately
try {
  if (document.readyState === 'complete' || document.readyState === 'interactive') {
    console.log('Page already loaded, initializing...');
    initApp();
  } else {
    console.log('Waiting for DOMContentLoaded...');
    document.addEventListener('DOMContentLoaded', function() {
      console.log('DOMContentLoaded fired');
      initApp();
    });
    // Fallback in case DOMContentLoaded never fires
    setTimeout(function() {
      console.log('Timeout fallback running...');
      initApp();
    }, 1000);
  }
} catch(e) {
  console.error('Critical error:', e);
}
</script>
</body>
</html>
"""

@app.on_event("startup")
async def startup_event():
    """Starts auto-connect when the app starts"""
    AUTO_CONNECT_MANAGER.start()
    # If already connected when the app starts, start the wake word detector
    if CTRL.device.connected:
        LOG.add("[startup] Furby is already connected. Starting wake word detector...")
        WAKE_WORD_DETECTOR.start()

@app.on_event("shutdown")
async def shutdown_event():
    """Stops auto-connect when the app shuts down"""
    AUTO_CONNECT_MANAGER.stop()

@app.get("/")
async def index():
    return HTMLResponse(INDEX_HTML)

