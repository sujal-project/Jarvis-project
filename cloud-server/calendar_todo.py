"""
Calendar (Google Calendar) + a simple to-do list.

Calendar setup needed on your end (one-time, in Google Cloud Console):
  1. Create a project, enable the "Google Calendar API".
  2. Create a Service Account, download its JSON key.
  3. Share your Google Calendar with that service account's email
     (Settings -> Share with specific people).
  4. Put the JSON key file's path in GOOGLE_CALENDAR_CREDENTIALS_PATH below.

The to-do list needs no setup at all — it's stored in ChromaDB's SQLite
file alongside your memory, so it survives restarts for free.
"""
import os
import datetime
import json

from google.oauth2 import service_account
from googleapiclient.discovery import build

CREDENTIALS_PATH = os.getenv("GOOGLE_CALENDAR_CREDENTIALS_PATH")
CALENDAR_ID = os.getenv("GOOGLE_CALENDAR_ID", "primary")
TODO_FILE = os.path.join(os.getenv("CHROMA_PERSIST_DIR", "/data/chroma"), "todos.json")

SCOPES = ["https://www.googleapis.com/auth/calendar"]


def _get_service():
    if not CREDENTIALS_PATH or not os.path.exists(CREDENTIALS_PATH):
        return None
    creds = service_account.Credentials.from_service_account_file(CREDENTIALS_PATH, scopes=SCOPES)
    return build("calendar", "v3", credentials=creds)


def get_today_events() -> str:
    service = _get_service()
    if not service:
        return "Calendar isn't set up yet, sir — no credentials configured."
    now = datetime.datetime.utcnow()
    start = now.replace(hour=0, minute=0, second=0).isoformat() + "Z"
    end = now.replace(hour=23, minute=59, second=59).isoformat() + "Z"
    events = service.events().list(
        calendarId=CALENDAR_ID, timeMin=start, timeMax=end, singleEvents=True, orderBy="startTime"
    ).execute().get("items", [])
    if not events:
        return "Nothing on your calendar today, sir."
    lines = [f"{e['start'].get('dateTime', e['start'].get('date'))} — {e['summary']}" for e in events]
    return "Today: " + "; ".join(lines)


def add_event(summary: str, when_iso: str, duration_minutes: int = 60) -> str:
    service = _get_service()
    if not service:
        return "Calendar isn't set up yet, sir."
    start = datetime.datetime.fromisoformat(when_iso)
    end = start + datetime.timedelta(minutes=duration_minutes)
    event = {
        "summary": summary,
        "start": {"dateTime": start.isoformat()},
        "end": {"dateTime": end.isoformat()},
    }
    service.events().insert(calendarId=CALENDAR_ID, body=event).execute()
    return f"Added '{summary}' to your calendar, sir."


# --- To-do list (simple JSON file, no external account needed) --------------

def _load_todos() -> list:
    if not os.path.exists(TODO_FILE):
        return []
    with open(TODO_FILE) as f:
        return json.load(f)


def _save_todos(todos: list):
    os.makedirs(os.path.dirname(TODO_FILE), exist_ok=True)
    with open(TODO_FILE, "w") as f:
        json.dump(todos, f)


def add_todo(item: str) -> str:
    todos = _load_todos()
    todos.append({"item": item, "done": False})
    _save_todos(todos)
    return f"Added '{item}' to your list, sir."


def list_todos() -> str:
    todos = [t for t in _load_todos() if not t["done"]]
    if not todos:
        return "Your to-do list is empty, sir."
    return "Pending: " + "; ".join(t["item"] for t in todos)


def complete_todo(item_text: str) -> str:
    todos = _load_todos()
    for t in todos:
        if item_text.lower() in t["item"].lower():
            t["done"] = True
            _save_todos(todos)
            return f"Marked '{t['item']}' as done, sir."
    return "Couldn't find that on your list, sir."


def get_today_event_objects() -> list[tuple]:
    """[(start_datetime, end_datetime, summary)] for today, local time. [] if no calendar."""
    service = _get_service()
    if not service:
        return []
    now = datetime.datetime.now().astimezone()
    start = now.replace(hour=0, minute=0, second=0, microsecond=0)
    end = start + datetime.timedelta(days=1)
    items = service.events().list(calendarId=CALENDAR_ID, timeMin=start.isoformat(), timeMax=end.isoformat(),
                                  singleEvents=True, orderBy="startTime").execute().get("items", [])
    out = []
    for e in items:
        s = e["start"].get("dateTime")
        en = e["end"].get("dateTime")
        if not s or not en:
            continue
        out.append((datetime.datetime.fromisoformat(s), datetime.datetime.fromisoformat(en), e.get("summary", "(no title)")))
    return out


def pending_todos() -> list[str]:
    return [t["item"] for t in _load_todos() if not t.get("done")]


def clear_done() -> int:
    todos = _load_todos()
    kept = [t for t in todos if not t.get("done")]
    removed = len(todos) - len(kept)
    if removed:
        _save_todos(kept)
    return removed
