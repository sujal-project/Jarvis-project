"""
The pure, testable pieces of the laptop wake-word listener: no microphone, no speech model, no network in here.

  match_wake()     does this sentence start with the wake word?  (forgiving about how the speech model spells "Jarvis")
  trim_to_speech() cut the room noise off both ends of a recording before it is sent to the voice check
  ChunkFeeder      records continuously in the background, so no speech is lost while the previous piece is transcribed
"""
import difflib
import queue
import re
import threading
import time
from collections import namedtuple

import numpy as np

# Words people say in front of the name ("hey Jarvis", "okay Jarvis").
FILLERS = ("hey", "hay", "hi", "hello", "okay", "ok")

# How the small speech model really spelled "Jarvis" in real tests on the owner's laptop and microphone.
JARVIS_VARIANTS = {
    "jarvis", "jarvus", "jarvi", "jervis", "jervi", "jervous", "jarius", "jairus", "jairuis", "jarewis", "jarewist",
    "jaruis", "jaruiz", "jairuiz", "javi", "jaru", "jairu's", "jairus's",
}

SIMILARITY = 0.72      # "jervis" (0.83) passes; the name "travis" (0.67) and ordinary words like "service" (0.46) do not

_FIRST_WORD = re.compile(r"^\W*(?:(?:" + "|".join(FILLERS) + r")\W+)?([a-z0-9][a-z0-9']*)")


def _clean(rest: str) -> str:
    """What is left after the wake word, without leading commas/dots. '' when nothing sayable is left."""
    rest = rest.strip().lstrip(" ,.:;!?-\u2014'\"").strip()
    return rest if re.search(r"[a-z0-9]", rest) else ""


def _similar(word: str, target: str) -> bool:
    word = word.strip("'")
    if target == "jarvis" and word in JARVIS_VARIANTS:
        return True
    if len(target) < 5:                      # short custom wake words must match exactly: fuzzy would trigger on anything
        return word == target
    return difflib.SequenceMatcher(None, word, target).ratio() >= SIMILARITY


def match_wake(transcript: str, phrases) -> "str | None":
    """None  -> the sentence does not start with a wake word.
       ''    -> it does, but nothing was said after it.
       text  -> the command that followed the wake word."""
    text = (transcript or "").strip().lower()
    if not text:
        return None
    for phrase in phrases:                   # exact first: also covers a renamed assistant ("Friday")
        if text.startswith(phrase):
            return _clean(text[len(phrase):])
    m = _FIRST_WORD.match(text)
    if not m:
        return None
    for phrase in phrases:
        if _similar(m.group(1), phrase.split()[-1]):
            return _clean(text[m.end():])
    return None


def trim_to_speech(audio: np.ndarray, sample_rate: int = 16000, frame_ms: int = 30, pad_ms: int = 300,
                   min_seconds: float = 1.6) -> np.ndarray:
    """A recording is 4-12 s but the command is ~2 s; the rest is room noise, and noise drags the voice match down
    (your enrollment clips were speech only). Keep the loud part plus a small margin; never return less than min_seconds."""
    frame = max(1, int(sample_rate * frame_ms / 1000))
    if audio.size < frame * 4:
        return audio
    usable = audio.size // frame * frame
    rms = np.sqrt((audio[:usable].astype(np.float64).reshape(-1, frame) ** 2).mean(axis=1))
    noise = float(np.percentile(rms, 20))
    threshold = max(noise * 2.5, float(rms.max()) * 0.12)
    loud = np.flatnonzero(rms > threshold)
    if loud.size == 0 or rms.max() <= noise * 2.5:
        return audio                          # nothing clearly louder than the room: leave it alone
    pad = int(round(pad_ms / frame_ms))
    start = max(0, int(loud[0]) - pad) * frame
    end = min(rms.size, int(loud[-1]) + 1 + pad) * frame
    min_samples = int(min_seconds * sample_rate)
    if end - start < min_samples:             # very short command ("are you there?"): widen evenly, inside the recording
        grow = (min_samples - (end - start) + 1) // 2
        start, end = max(0, start - grow), min(audio.size, end + grow)
    return audio[start:end]


Chunk = namedtuple("Chunk", "audio start end")      # start/end = time.time() when the recording began/finished


class ChunkFeeder:
    """Runs record_fn() over and over in a background thread. The listener takes pieces with get().
    While the listener is busy (transcribing, waiting for the server) the newest pieces wait in a short queue,
    and the OLDEST are dropped if it is too far behind, so the listener never works on stale audio."""

    def __init__(self, record_fn, max_waiting: int = 3):
        self._record = record_fn
        self._queue = queue.Queue(maxsize=max_waiting)
        self._stop = threading.Event()
        self._thread = threading.Thread(target=self._run, daemon=True)

    def start(self):
        self._thread.start()
        return self

    def stop(self):
        self._stop.set()

    def get(self, timeout=None) -> Chunk:
        return self._queue.get(timeout=timeout)       # raises queue.Empty on timeout

    def _run(self):
        while not self._stop.is_set():
            began = time.time()
            try:
                audio = self._record()
            except Exception as e:  # noqa: BLE001  (a microphone hiccup must not kill the listener)
                print("microphone problem:", e)
                time.sleep(1)
                continue
            item = Chunk(audio, began, time.time())
            while not self._stop.is_set():
                try:
                    self._queue.put_nowait(item)
                    break
                except queue.Full:
                    try:
                        self._queue.get_nowait()      # drop the oldest
                    except queue.Empty:
                        pass
