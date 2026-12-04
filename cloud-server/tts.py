"""
Voice output — Kokoro-82M, per your request (swapped out from Edge-TTS).

Real trade-off worth knowing before you deploy: Edge-TTS just called a
remote Microsoft endpoint, so it cost near-zero CPU on your EC2 box. Kokoro
is a genuine local neural TTS model — it runs inference on your EC2 instance
itself. On a free-tier t2.micro (1 shared vCPU, 1GB RAM), expect each reply
to take noticeably longer to synthesize than Edge-TTS did, and the very
first request after boot will be slow while the model weights download from
Hugging Face and load into memory. If that latency turns out to be a
problem in practice, Edge-TTS is a two-line revert (see the git history of
this file, or just ask).

Requires the `espeak-ng` system package for Kokoro's phonemizer (misaki) to
handle words outside its dictionary — see the Dockerfile, which installs it.
"""
import base64
import io
import os
import re
import threading

import numpy as np
import soundfile as sf

# 'b' = British English — matches your doc's "natural British male voice".
# Kokoro's British-male voice packs are prefixed "bm_"; George is the
# closest match to a Jarvis-style RP British male voice.
LANG_CODE = os.getenv("TTS_LANG_CODE", "b")
VOICE = os.getenv("TTS_VOICE", "bm_george")
SAMPLE_RATE = 24000

_pipelines: dict = {}
_lock = threading.Lock()
JA_VOICE = os.getenv("TTS_JA_VOICE", "jf_alpha")
_JA = re.compile(r"[\u3040-\u30ff\u3400-\u4dbf\u4e00-\u9fff\u3000-\u303f\uff00-\uffef]+")


def _get_pipeline(lang=None):
    lang = lang or LANG_CODE
    if lang not in _pipelines:
        with _lock:
            if lang not in _pipelines:
                from kokoro import KPipeline

                _pipelines[lang] = KPipeline(lang_code=lang)
    return _pipelines[lang]


def _segments(text: str):
    """[(is_japanese, chunk)] — Japanese runs go to the Japanese voice, the rest to the English one."""
    out, pos = [], 0
    for m in _JA.finditer(text):
        if m.start() > pos:
            out.append((False, text[pos:m.start()]))
        out.append((True, m.group(0)))
        pos = m.end()
    if pos < len(text):
        out.append((False, text[pos:]))
    return out


def _synthesize(text: str, speed: float = 1.0) -> bytes:
    chunks = []
    for is_ja, seg in _segments(text):
        if not seg.strip():
            continue
        try:
            pipeline = _get_pipeline("j" if is_ja else LANG_CODE)
            for _, _, audio in pipeline(seg, voice=JA_VOICE if is_ja else VOICE, speed=speed):
                chunks.append(np.asarray(audio))
        except Exception as e:  # noqa: BLE001  (e.g. Japanese support not installed: skip that bit, keep the rest)
            print("TTS segment skipped:", str(e)[:100])
    if not chunks:
        return b""
    full_audio = np.concatenate(chunks)
    buffer = io.BytesIO()
    sf.write(buffer, full_audio, SAMPLE_RATE, format="WAV")
    return buffer.getvalue()


# Speaking is the slow part: on a 2-core server Kokoro needs roughly as long to SAY a reply as the reply takes to hear
# (measured on the real server: "think" 0.6 s, "speak" 3 to 32 s). By default EVERYTHING is spoken (the owner's choice).
# To speak only the first sentences of long answers, set TTS_MAX_CHARS=170 (or any number) in the server's .env.
# The full text is always returned and shown either way.
SPEECH_MAX_CHARS = int(os.getenv("TTS_MAX_CHARS", "0"))
# English punctuation ends a sentence only before a space (so "32.3" survives); Japanese full stops are never followed by one.
_SENTENCE_END = re.compile(r"[.!?;](?=\s|$)|[\u3002\uff01\uff1f]")


def shorten_for_speech(text: str, limit: int | None = None) -> str:
    limit = SPEECH_MAX_CHARS if limit is None else limit
    if limit <= 0 or len(text) <= limit:
        return text
    cut = text[:limit]
    ends = [m.end() for m in _SENTENCE_END.finditer(cut)]
    if ends and ends[-1] >= limit * 0.4:               # end on a full sentence when there is one
        return cut[:ends[-1]].strip()
    return cut.rsplit(" ", 1)[0].rstrip(",;:- ") + "."   # otherwise stop at a word


def synthesize_base64(text: str, speed: float = 1.0) -> str | None:
    """Returns base64-encoded WAV audio, or None if synthesis fails."""
    if not text:
        return None
    try:
        audio_bytes = _synthesize(shorten_for_speech(text), speed)
        return base64.b64encode(audio_bytes).decode() if audio_bytes else None
    except Exception:
        # Never let a TTS hiccup break the text reply — Jarvis still answers,
        # just silently, if the voice synthesis step fails for any reason.
        return None


# --- Speed: cache for fixed replies -----------------------------------------
#
# Most device-command replies ("Lights out, sir.", "Workspace initialized,
# sir.") are the exact same sentence every single time. Re-running the voice
# model on the same sentence over and over is pure wasted time — the biggest
# single delay in every reply, and the main thing standing between you and a
# fast-feeling phone experience. So: build the audio for every one of those
# fixed lines ONCE, when the server starts, and just hand back the saved
# copy after that. Nothing about the voice quality changes — this only skips
# redoing work that gives the same result every time.
_cache: dict[str, str] = {}


def synthesize_base64_cached(text: str, speed: float | None = None) -> str | None:
    """Same output as synthesize_base64, but instant for anything already
    in the cache. Use this everywhere a reply is sent back to a device —
    it falls back to real synthesis automatically for text it hasn't seen
    before (weather reports, email summaries, anything with real data in it
    that's different every time)."""
    if not text:
        return None
    if speed is None:
        try:
            import settings_store
            speed = float(settings_store.get("speech_rate", 1.0))
        except Exception:  # noqa: BLE001
            speed = 1.0
    key = text if abs(speed - 1.0) < 0.01 else f"{text}\x00{speed:.2f}"
    if key in _cache:
        return _cache[key]
    result = synthesize_base64(text, speed)
    if result:
        _cache[key] = result
    return result


def preload_common_replies(lines: list[str]):
    """Call once at server startup with every known fixed reply line (see
    app.py) so the slow part happens before anyone's waiting on it, not
    during someone's first command."""
    for line in lines:
        if line:
            synthesize_base64_cached(line)
    print(f"TTS cache warmed with {len(_cache)} common replies.")
