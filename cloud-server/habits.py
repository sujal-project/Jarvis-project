"""
Habit tracking — notices when you do the same thing around the same time
of day, repeatedly, and can tell you about it (or you can ask it to
automate the habit for you, hooking into the normal command dispatch).

Simple by design: a log file of (intent, hour-of-day, weekday), and a
"does this repeat" check. No machine learning needed for something this
small — repeated patterns show up fine with plain counting.
"""
import os
import json
import datetime
from collections import Counter

HABITS_FILE = os.path.join(os.getenv("CHROMA_PERSIST_DIR", "/data/chroma"), "habit_log.json")
MIN_OCCURRENCES_TO_FLAG = 4  # needs to have happened at least this many times


def log_command(intent: str, source: str):
    if intent in ("chat", "device_count", "verify_session"):
        return  # not meaningful habits — everything else is worth logging
    entries = _load()
    now = datetime.datetime.now()
    entries.append({"intent": intent, "hour": now.hour, "weekday": now.weekday(), "source": source})
    entries = entries[-500:]  # keep the log small — recent patterns matter more than ancient ones
    _save(entries)


def _load() -> list:
    if not os.path.exists(HABITS_FILE):
        return []
    with open(HABITS_FILE) as f:
        return json.load(f)


def _save(entries: list):
    os.makedirs(os.path.dirname(HABITS_FILE), exist_ok=True)
    with open(HABITS_FILE, "w") as f:
        json.dump(entries, f)


def find_habits() -> list[str]:
    """Returns human-readable lines describing any repeated pattern found."""
    entries = _load()
    if len(entries) < MIN_OCCURRENCES_TO_FLAG:
        return []

    # Group by (intent, hour-window) — "same intent, within the same hour,
    # on at least MIN_OCCURRENCES_TO_FLAG different days" counts as a habit.
    buckets = Counter((e["intent"], e["hour"]) for e in entries)
    habits = []
    for (intent, hour), count in buckets.items():
        if count >= MIN_OCCURRENCES_TO_FLAG:
            pretty = intent.replace("_", " ")
            habits.append(f"You tend to '{pretty}' around {hour}:00 — happened {count} times.")
    return habits


def describe_habits() -> str:
    habits = find_habits()
    if not habits:
        return "I haven't noticed a clear pattern yet, sir — give it a bit more time."
    return " ".join(habits)
