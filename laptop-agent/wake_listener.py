"""
Laptop wake-word listener — Section 19 Step 1's "silent background script"
that listens locally, using the actual Faster-Whisper model your doc names
(this one's genuinely feasible on a laptop CPU, unlike a phone build).

Run this alongside agent.py as a second, always-on process — agent.py
*receives* dispatched actions over Socket.IO; this script is what lets you
*initiate* a command by speaking near the laptop mic, same as the phone does.

    python wake_listener.py

Model note: "tiny.en" downloads once (~75MB) on first run and needs internet
that first time; after that it runs fully offline for transcription itself
(sending the resulting text/audio to your brain server still needs network).
"""
import io
import os
import queue
import time
import base64
import sys
import tempfile
import wave

import numpy as np
import requests
import sounddevice as sd
from dotenv import load_dotenv
from faster_whisper import WhisperModel

load_dotenv()
import device_auth      # this laptop's own name / id / secret (paired), or the shared secret (old setups)
import wake_logic       # wake-word matching, silence trimming and the background recorder (tested separately)

BRAIN_URL = os.getenv("BRAIN_URL")
BRAIN_SHARED_SECRET = device_auth.secret()
# The assistant's name is changeable by voice ("from today your name is
# Friday"), stored server-side. This starts at the default and gets
# replaced with whatever the server says, at startup and every minute —
# so a rename takes effect here within about a minute with no restart.
WAKE_PHRASES = ["hey jarvis", "jarvis"]

SAMPLE_RATE = 16000
CHUNK_SECONDS = 4
# If you are still talking when a 4-second chunk ends, keep recording and
# join the next chunk on (up to MAX_EXTRA_CHUNKS more) so a command is not
# cut in half. "Still talking" = the last half second is louder than this
# level (int16 RMS). The value is a starting guess — raise it if the mic is
# noisy and it keeps recording too long, lower it if it still cuts you off.
SPEECH_RMS_THRESHOLD = float(os.getenv("SPEECH_RMS_THRESHOLD", "400"))
MAX_EXTRA_CHUNKS = 2
# Set WAKE_DEBUG=1 to print EVERYTHING the listener hears, not only commands that start with the wake word.
# (Handy to see whether the microphone works and how the speech model spells "Jarvis".)
WAKE_DEBUG = os.getenv("WAKE_DEBUG", "0") == "1"

# "base.en" hears much better than "tiny.en" (the first run downloads ~140 MB). Set WAKE_MODEL=tiny.en if it is too slow.
WAKE_MODEL = os.getenv("WAKE_MODEL", "base.en")
# A short hint of the words you really say. It makes the speech model spell "Jarvis" right far more often.
WAKE_PROMPT = os.getenv("WAKE_PROMPT", "Hey Jarvis. Jarvis, open Chrome. Jarvis, take a screenshot. Jarvis, set a reminder.")
_model = WhisperModel(WAKE_MODEL, device="cpu", compute_type="int8")

# Live translation mode: once the server confirms this is active, every
# recognized chunk gets sent straight through with no wake word needed —
# tracked purely from the server's own response, same reasoning as the
# phone's VoicePipeline.ts, so it can never drift out of sync.
in_translation_mode = False

# Lab mode (hands-free work / study session): the server says "lab mode is on for N more seconds" in every answer. While that
# clock runs, anything heard goes to the brain WITHOUT the wake word — the brain still matches YOUR voice on each sentence and
# silently ignores everyone else. Like translation mode, this is tracked only from the server's own answers.
lab_until = 0.0
MIN_LAB_WORDS = 2     # one-word murmurs ("yes", "hmm") are not sent in lab mode


def _lab_active() -> bool:
    return time.time() < lab_until


def _record_once() -> np.ndarray:
    audio = sd.rec(int(CHUNK_SECONDS * SAMPLE_RATE), samplerate=SAMPLE_RATE, channels=1, dtype="int16")
    sd.wait()
    return audio.flatten()


def _still_speaking(audio: np.ndarray) -> bool:
    tail = audio[-SAMPLE_RATE // 2:].astype(np.float64)
    return tail.size > 0 and float(np.sqrt(np.mean(tail ** 2))) > SPEECH_RMS_THRESHOLD


def _record_chunk() -> np.ndarray:
    audio = _record_once()
    extra = 0
    while extra < MAX_EXTRA_CHUNKS and _still_speaking(audio):
        audio = np.concatenate([audio, _record_once()])
        extra += 1
    return audio


def _to_wav_bytes(audio: np.ndarray) -> bytes:
    buf = io.BytesIO()
    with wave.open(buf, "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(SAMPLE_RATE)
        wf.writeframes(audio.tobytes())
    return buf.getvalue()


def _transcribe(audio: np.ndarray) -> str:
    float_audio = audio.astype(np.float32) / 32768.0
    # vad_filter skips the silent parts, which also stops the "thank you for watching" lines it invents out of room noise.
    segments, _ = _model.transcribe(float_audio, language="en", beam_size=1, vad_filter=True,
                                    initial_prompt=WAKE_PROMPT, condition_on_previous_text=False)
    return " ".join(seg.text for seg in segments).strip().lower()


def _wav_for_server(audio: np.ndarray) -> bytes:
    """What the voice check hears: your speech, without the seconds of room noise around it."""
    return _to_wav_bytes(wake_logic.trim_to_speech(audio, SAMPLE_RATE))


def _send_command(text: str, wav_bytes: bytes, wake_free: bool = False):
    global in_translation_mode, lab_until
    audio_b64 = base64.b64encode(wav_bytes).decode()
    try:
        resp = requests.post(
            f"{BRAIN_URL}/command",
            headers=device_auth.headers({"Content-Type": "application/json"}),
            json={"text": text, "source": "laptop", "audio_base64": audio_b64, "wake_free": wake_free},
            timeout=(10, 120),      # 10 s to connect, up to 120 s for the answer (web search + spoken reply can be slow)
        )
        data = resp.json()
        in_translation_mode = bool(data.get("translation_mode_active"))
        lab_until = time.time() + float(data.get("lab_mode_expires_in") or 0) if data.get("lab_mode_active") else 0.0
        if data.get("ignored"):
            return          # ambient speech / a murmur / lab mode already over: say nothing
        print("Jarvis:", data.get("reply"))
        audio_reply_b64 = data.get("audio_base64")
        if audio_reply_b64:
            _play_reply(audio_reply_b64)
    except requests.RequestException as e:
        print("Could not reach brain server:", e)


_play_window = [0.0, 0.0]      # when the last spoken reply played; recordings made then contain Jarvis's own voice


def _play_reply(audio_b64: str):
    global _play_window
    path = None
    started = time.time()
    try:
        audio_bytes = base64.b64decode(audio_b64)
        # Kokoro-82M outputs WAV, not MP3 (Edge-TTS's format) — updated accordingly.
        with tempfile.NamedTemporaryFile(suffix=".wav", delete=False) as tmp:
            tmp.write(audio_bytes)
            path = tmp.name
        if sys.platform == "win32":
            import winsound      # built into Windows: no extra library, and it lets go of the file when it finishes
            winsound.PlaySound(path, winsound.SND_FILENAME)
        else:
            from playsound import playsound
            playsound(path)
    except Exception as e:
        print("(reply audio playback unavailable:", e, "— reply text was printed above)")
    finally:
        _play_window = [started, time.time() + 0.7]
        if path:
            try:
                os.unlink(path)
            except OSError:
                pass            # a leftover temp file is harmless; never let cleanup break the listener


def _refresh_wake_phrases():
    """Asks the brain server what the assistant's name currently is."""
    global WAKE_PHRASES
    try:
        resp = requests.get(
            f"{BRAIN_URL}/identity",
            headers=device_auth.headers(),
            timeout=10,
        )
        phrases = resp.json().get("wake_phrases")
        if phrases and phrases != WAKE_PHRASES:
            WAKE_PHRASES = phrases
            print("Wake word is now:", phrases[-1])
    except (requests.RequestException, ValueError):
        pass  # keep whatever name we already had


def _check_due_reminders():
    """Polled every ~60 seconds so a reminder still gets spoken through the
    laptop's speakers even if nobody said anything to trigger a check."""
    try:
        resp = requests.get(
            f"{BRAIN_URL}/reminders/due",
            headers=device_auth.headers(),
            timeout=10,
        )
        for reminder in resp.json().get("reminders", []):
            print("Jarvis:", reminder["text"])
            if reminder.get("audio_base64"):
                _play_reply(reminder["audio_base64"])
    except requests.RequestException:
        pass  # just try again next minute


def _overlaps_playback(item) -> bool:
    """True if this recording was made while Jarvis was speaking: it holds Jarvis's own voice, not yours."""
    return item.start < _play_window[1] and item.end > _play_window[0]


def main():
    _refresh_wake_phrases()
    print(f"Wake-word listener active. Say '{WAKE_PHRASES[0].title()}' followed by your command.")
    last_reminder_check = time.time()
    # Records non-stop in the background, so nothing you say is lost while the previous piece is being understood.
    feeder = wake_logic.ChunkFeeder(_record_chunk).start()
    while True:
        try:
            item = feeder.get(timeout=5)
        except queue.Empty:
            item = None
        if item is not None and not _overlaps_playback(item):
            chunk = item.audio
            transcript = _transcribe(chunk)
            if WAKE_DEBUG:
                level = int(np.sqrt(np.mean(chunk.astype(np.float64) ** 2))) if chunk.size else 0
                print(f"(debug) mic level {level}, heard: {transcript!r}")
            if transcript:
                if in_translation_mode:
                    # Continuous conversation mode — no wake word, translate everything heard.
                    print("Heard:", transcript)
                    _send_command(transcript, _wav_for_server(chunk))
                else:
                    command_text = wake_logic.match_wake(transcript, WAKE_PHRASES)
                    if command_text is not None:
                        if command_text:
                            print("Heard:", command_text)
                            _send_command(command_text, _wav_for_server(chunk))
                        else:
                            # Only the name: do NOT send it. A one-word clip cannot pass the voice check, and every failed
                            # check counts toward the lock-out.
                            print("(heard the wake word but no command after it — say both in one go)")
                    elif _lab_active() and len(transcript.split()) >= MIN_LAB_WORDS:
                        # Lab mode: no wake word needed. The brain checks it is really you and ignores everyone else.
                        print("Heard (lab mode):", transcript)
                        _send_command(transcript, _wav_for_server(chunk), wake_free=True)

        if time.time() - last_reminder_check > 60:
            _check_due_reminders()
            _refresh_wake_phrases()
            last_reminder_check = time.time()


if __name__ == "__main__":
    main()
