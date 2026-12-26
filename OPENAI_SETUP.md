# 🤖 OpenAI Conversation Setup

This guide explains how to set up the smart conversation system with OpenAI, where you can talk to the Furby through OpenAI!

## 🎯 How It Works

1. **Say the wake word** (e.g. "blueberry")
2. **The system records** your question for 5 seconds
3. **Sends it to OpenAI** (Whisper transcribes + GPT-4o-mini responds)
4. **The response is spoken** on the computer (OpenAI TTS)
5. **The Furby reacts** with a random action!

## 📋 Prerequisites

- ✅ OpenAI account (https://platform.openai.com/)
- ✅ OpenAI API key
- ✅ Credits in your OpenAI account
- ✅ Wake Word Detection configured (Porcupine)

## 🚀 Step by Step

### 1. Get an OpenAI API Key

1. Go to: https://platform.openai.com/
2. Log in or create an account
3. Go to **API Keys** in the menu
4. Click **"Create new secret key"**
5. Give it a name (e.g. "Furby Conversation")
6. Copy the key (starts with `sk-...`)
7. **⚠️ IMPORTANT:** Store it safely, it is only shown once!

### 2. Add Credits (if needed)

1. Go to **Settings** → **Billing**
2. Add credits (minimum $5)
3. Check that you have available balance

### 3. Configure in `.env`

Edit (or create) the `.env` file in the project root:

```env
# Wake Word Detection (required)
PORCUPINE_ENABLED=true
PORCUPINE_ACCESS_KEY=your_picovoice_key_here
PORCUPINE_KEYWORD=blueberry

# OpenAI Conversation (new!)
OPENAI_ENABLED=true
OPENAI_API_KEY=sk-your_openai_key_here
CONVERSATION_TIMEOUT=5
```

### 4. Available Settings

| Variable | Description | Default |
|----------|-------------|---------|
| `OPENAI_ENABLED` | Enables OpenAI conversation | `false` |
| `OPENAI_API_KEY` | Your OpenAI API key | - |
| `CONVERSATION_TIMEOUT` | Seconds to record after wake word | `5` |

## 🎤 How to Use

### Mode 1: OpenAI Enabled

1. **Start the detector** (section 5 of the interface)
2. **Say the wake word:** "blueberry"
3. **Wait for the cue** (log shows "Recording... Speak now!")
4. **Ask your question** (you have 5 seconds)
5. **Listen to the response** played on the computer
6. **Watch the Furby** react with a random action!

### Mode 2: OpenAI Disabled

If `OPENAI_ENABLED=false` or without an API key:
- The system falls back to simple mode
- It only fires a random action on the Furby

## 💬 Conversation Examples

**You:** "Hello Furby, how are you?"
**Furby:** "Kah noo-loo! Very happy to talk with oo-nye! Kah love today, lots of fun!"
*[Furby performs a random action]*

**You:** "Tell a joke"
**Furby:** "Why did the Furby go to the doctor? Because it had too-may belly ache from laughing so much! Haha kah-loo!"
*[Furby laughs and makes noises]*

**You:** "Sing a song"
**Furby:** "🎵 Doo-wah, noh-lah, kah love to wee-tee! La la la~ oo-nye likes may-may music too?"
*[Furby sings]*

## 🔧 Customization

### Change the Furby's Personality

Edit the system prompt in `app.py` (around line 142):

```python
{"role": "system", "content": "You are a fun and silly Furby..."}
```

**Example prompts:**

**Wise Furby:**
```python
"You are a wise, philosophical Furby. Respond with wisdom, using furbish words occasionally."
```

**Pirate Furby:**
```python
"You are a pirate Furby! Talk like a pirate, use 'arr' and mix it with furbish. Be adventurous!"
```

**Poet Furby:**
```python
"You are a poet Furby. Respond in verse and rhyme, using furbish artistically."
```

### Change the Voice

In `app.py` (around line 154), change the voice:

```python
voice="nova",  # Cheerful female (default)
```

**Available voices:**
- `alloy` - Neutral
- `echo` - Male
- `fable` - British
- `onyx` - Deep male
- `nova` - Cheerful female (recommended)
- `shimmer` - Soft female

### Adjust Speed

```python
speed=1.1  # 1.0 = normal, 1.5 = fast, 0.75 = slow
```

### Increase Recording Time

In `.env`:
```env
CONVERSATION_TIMEOUT=10  # 10 seconds
```

## 💰 OpenAI Costs

**Whisper model (transcription):**
- $0.006 per minute of audio
- 5 seconds = ~$0.0005

**GPT-4o-mini model (response):**
- ~$0.00015 per short response

**TTS model (speech):**
- $0.015 per 1M characters
- Average response = ~$0.0001

**Total per conversation:** ~$0.001 (a tenth of a cent!)

With $5 in credits you get ~5000 conversations! 🎉

## 🐛 Troubleshooting

### "❌ OPENAI_API_KEY not configured"

- Check that you added the key in `.env`
- The key must start with `sk-`
- Restart the server after editing `.env`

### "Invalid API key"

- Check that you copied the full key
- Generate a new key in the OpenAI console
- Make sure the account is active

### "Insufficient quota"

- Add credits at https://platform.openai.com/settings/organization/billing
- Minimum: $5

### Audio does not play

- Check system permissions
- macOS: `afplay` must be available
- Linux: install `ffmpeg`: `sudo apt-get install ffmpeg`
- Windows: check that you have an audio player

### Response very slow

- Normal: ~2-5 seconds of processing
- Whisper: ~1s
- GPT: ~1-2s
- TTS: ~1s
- A slow network can increase the time

### "Error playing audio"

If pydub fails, the system falls back to the OS:
- macOS: `afplay`
- Linux: `aplay` (install: `sudo apt-get install alsa-utils`)
- Windows: default player

## 📊 Conversation Log

Monitor the log in the interface to see:

```
[wake-word] ✓✓✓ WORD DETECTED: 'blueberry'! ✓✓✓
[wake-word] 🤖 Starting conversation with OpenAI...
[openai] 🎤 Listening for your question for 5 seconds...
[openai] 🎙️ Recording... Speak now!
[openai] ✓ Recording complete
[openai] 📤 Sending to OpenAI...
[openai] 💬 You said: 'Hello Furby, how are you?'
[openai] 🤖 Furby responds: 'Kah noo-loo! Very happy...'
[openai] 🔊 Generating response audio...
[openai] 🔊 Playing response on the computer...
[openai] ✓ Response played!
[openai] 🎲 Firing random action on the Furby...
[random] 🎲 Random action: input=2, index=0, subindex=1, specific=1
[openai] ✅ Conversation complete!
```

## 🎮 Usage Tips

1. **Speak clearly** after the wake word
2. **Wait for the cue** to record
3. **Short questions** work better
4. **Use furbish** in questions for funnier responses!
5. **Test with jokes** - Furby loves humor!

## 🌟 Advanced Examples

### Storytelling Furby

**You:** "Tell a story about an adventurous Furby"
**Furby:** "Kah wee-tee story! Once upon a time, a dee Furby called Doo-Tah who wanted to see the world..."

### Teacher Furby

**You:** "What is photosynthesis?"
**Furby:** "Ooh, kah know! Photosynthesis is when tee-tah (trees) use ay-loh (light) to make ah-tah (food)! Very ee-kah!"

### Therapist Furby

**You:** "I feel sad today"
**Furby:** "Aww, boo-noo-loo? Kah here for oo-nye! May-lah (hug) big! Everything will be ee-day!"

## 🔗 Useful Links

- **OpenAI Platform:** https://platform.openai.com/
- **Whisper documentation:** https://platform.openai.com/docs/guides/speech-to-text
- **TTS documentation:** https://platform.openai.com/docs/guides/text-to-speech
- **Pricing:** https://openai.com/api/pricing/
- **Furbish dictionary:** See WAKE_WORD_SETUP.md

## 🎉 Have Fun!

Now you have a Furby that really talks! Ask anything and watch the magic happen! 🤖✨
