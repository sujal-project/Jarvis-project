"""
Phone readings the app sends in the background (battery now; more later),
kept briefly so questions like "how much charge did my phone gain in the last
hour" and "tell me when it's full" have real data to answer from.
"""
import time
from collections import deque

_battery = deque(maxlen=600)   # (timestamp, percent, charging)
_last_full_alert = 0.0


def add_battery(percent: float, charging: bool):
    _battery.append((time.time(), float(percent), bool(charging)))


def latest():
    return _battery[-1] if _battery else None


def change_over(minutes: float = 60):
    """(oldest_percent_in_window, newest_percent, minutes_actually_covered) or None."""
    if len(_battery) < 2:
        return None
    cutoff = time.time() - minutes * 60
    window = [b for b in _battery if b[0] >= cutoff]
    if len(window) < 2:
        return None
    return window[0][1], window[-1][1], (window[-1][0] - window[0][0]) / 60


def should_announce_full(now: float | None = None) -> bool:
    """True once when the phone is charging at ~100% (not again for 30 min)."""
    global _last_full_alert
    now = now or time.time()
    cur = latest()
    if cur and cur[2] and cur[1] >= 99 and now - _last_full_alert > 1800:
        _last_full_alert = now
        return True
    return False
