"""
Small persistent settings file for things you change by voice and that
must survive a restart: which device speaks, microphone gain, speech speed,
persona mode, Japanese practice mode, alerts you armed...
Values can carry an expiry ("keep answers short for ten minutes").
"""
import os
import json
import time
import threading

_FILE = os.path.join(os.getenv("CHROMA_PERSIST_DIR", "/data/chroma"), "jarvis_settings.json")
_LOCK = threading.Lock()

DEFAULTS = {
    "speaker_node": "origin",      # origin | laptop | phone | both
    "mic_gain": 1.0,               # applied to audio the SERVER hears
    "speech_rate": 1.0,            # 1.0 normal; 0.85 slower
    "persona": "default",          # default | short_sarcastic | direct
    "detail_next": False,          # next answer: long and detailed
    "japanese_mode": False,        # Japanese practice: hear + speak Japanese
    "watch_portal": False,         # alert when the hidden terminal is opened
    "battery_full_alert": False,   # speak when the phone reaches full charge
    "call_announce": False,        # announce who is calling
    "dual_speakers": False,        # play replies on laptop AND phone
}


def _load() -> dict:
    try:
        with open(_FILE) as f:
            return json.load(f)
    except (OSError, ValueError):
        return {}


def _save(data: dict):
    try:
        os.makedirs(os.path.dirname(_FILE), exist_ok=True)
        with open(_FILE, "w") as f:
            json.dump(data, f)
    except OSError:
        pass


def get(key: str, default=None):
    with _LOCK:
        data = _load()
    entry = data.get(key)
    if isinstance(entry, dict) and "__exp" in entry:
        if entry["__exp"] and time.time() > entry["__exp"]:
            return DEFAULTS.get(key, default)
        return entry["v"]
    if entry is None:
        return DEFAULTS.get(key, default)
    return entry


def set(key: str, value, seconds: float | None = None):  # noqa: A001
    with _LOCK:
        data = _load()
        data[key] = {"v": value, "__exp": (time.time() + seconds) if seconds else 0} if seconds else value
        _save(data)


def reset(key: str):
    with _LOCK:
        data = _load()
        data.pop(key, None)
        _save(data)


def all_settings() -> dict:
    return {k: get(k) for k in DEFAULTS}
