"""
Real reminders — saved to a small JSON file (so they survive server
restarts), and actually delivered at the right time in two ways:

1. Instant push (if a phone/laptop is connected right when it's due) — see
   app.py's APScheduler job.
2. Poll-and-catch-up (works even if nothing was connected at the exact
   moment) — phone and laptop both check in every ~60 seconds for
   "anything due I haven't heard yet", so a reminder never just vanishes
   because the app was closed at the wrong second.
"""
import os
import json
import uuid
import datetime

REMINDERS_FILE = os.path.join(os.getenv("CHROMA_PERSIST_DIR", "/data/chroma"), "reminders.json")


def _load() -> list:
    if not os.path.exists(REMINDERS_FILE):
        return []
    with open(REMINDERS_FILE) as f:
        return json.load(f)


def _save(reminders: list):
    os.makedirs(os.path.dirname(REMINDERS_FILE), exist_ok=True)
    with open(REMINDERS_FILE, "w") as f:
        json.dump(reminders, f)


def add_reminder(text: str, when_iso: str) -> dict:
    reminders = _load()
    reminder = {
        "id": str(uuid.uuid4()),
        "text": text,
        "when_iso": when_iso,
        "delivered": False,
    }
    reminders.append(reminder)
    _save(reminders)
    return reminder


def list_upcoming() -> list:
    now = datetime.datetime.now().isoformat()
    return sorted(
        (r for r in _load() if not r["delivered"] and r["when_iso"] >= now),
        key=lambda r: r["when_iso"],
    )


def get_all_pending() -> list:
    """Every reminder that hasn't been delivered yet, due or not — used to
    re-schedule push jobs after a server restart."""
    return [r for r in _load() if not r["delivered"]]


def pull_due(mark_delivered: bool = True) -> list:
    """Returns reminders whose time has passed and haven't been delivered
    yet. Used by both the instant-push scheduler and the polling clients —
    whichever gets there first marks it delivered so it's only spoken once."""
    now = datetime.datetime.now().isoformat()
    reminders = _load()
    due = [r for r in reminders if not r["delivered"] and r["when_iso"] <= now]
    if mark_delivered and due:
        due_ids = {r["id"] for r in due}
        for r in reminders:
            if r["id"] in due_ids:
                r["delivered"] = True
        _save(reminders)
    return due
