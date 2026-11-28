"""
Remembers your phone's last known GPS position, so "find the nearest X" or
"get directions from here" doesn't need to ask your phone for a fresh GPS
fix every time — it can just use whatever was last reported. Saved to disk
so it survives a server restart too.
"""
import os
import json
import time

LOCATION_FILE = os.path.join(os.getenv("CHROMA_PERSIST_DIR", "/data/chroma"), "last_location.json")


HISTORY_FILE = os.path.join(os.getenv("CHROMA_PERSIST_DIR", "/data/chroma"), "location_history.json")


def save(lat: float, lon: float):
    now = time.time()
    with open(LOCATION_FILE, "w") as f:
        json.dump({"lat": lat, "lon": lon, "timestamp": now}, f)
    try:
        hist = json.load(open(HISTORY_FILE)) if os.path.exists(HISTORY_FILE) else []
    except (OSError, ValueError):
        hist = []
    # keep one point per ~10 minutes so the file stays small
    if not hist or now - hist[-1]["timestamp"] > 600:
        hist.append({"lat": lat, "lon": lon, "timestamp": now})
        try:
            json.dump(hist[-300:], open(HISTORY_FILE, "w"))
        except OSError:
            pass


def history(hours: float = 48) -> list[dict]:
    try:
        hist = json.load(open(HISTORY_FILE))
    except (OSError, ValueError):
        return []
    cutoff = time.time() - hours * 3600
    return [h for h in hist if h["timestamp"] >= cutoff]


def get() -> dict | None:
    if not os.path.exists(LOCATION_FILE):
        return None
    with open(LOCATION_FILE) as f:
        return json.load(f)
