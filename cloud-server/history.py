"""
Short-term conversation thread. The chat AI used to see only the 5 closest
long-term memories, so "explain that again", "this" or "the last one" had
nothing to point at. This keeps the last few exchanges per device.
"""
import time
from collections import deque

_MAX_TURNS = 8
_MAX_AGE_S = 30 * 60
_threads: dict[str, deque] = {}


def _key(source: str) -> str:
    s = (source or "").lower()
    if s.startswith("laptop"):
        return "laptop"
    if s.startswith("phone"):
        return "phone"
    return s or "web"


def add(source: str, user_text: str, reply: str):
    _threads.setdefault(_key(source), deque(maxlen=_MAX_TURNS)).append((time.time(), user_text, reply))


def recent(source: str, n: int = 6) -> list[tuple[str, str]]:
    cutoff = time.time() - _MAX_AGE_S
    thread = _threads.get(_key(source), [])
    return [(u, r) for ts, u, r in list(thread)[-n:] if ts >= cutoff]


def last_reply(source: str) -> str | None:
    items = recent(source, 1)
    return items[-1][1] if items else None


def last_user_text(source: str) -> str | None:
    items = recent(source, 1)
    return items[-1][0] if items else None
