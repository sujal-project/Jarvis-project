"""Server vitals, a rolling copy of the server's own log lines, and a record of
device connects/drops — for 'check my cloud server health', 'show the active
logs', 'WebSocket statistics' and 'report any connection interruptions'."""
import time
import logging
import threading
from collections import deque

try:
    import psutil
except ImportError:  # pragma: no cover
    psutil = None

START = time.time()
_logs = deque(maxlen=300)
_events = deque(maxlen=300)         # (ts, kind, room)  kind: connect|disconnect
_counters = {"connects": 0, "disconnects": 0, "actions": 0, "results": 0, "commands": 0, "bytes_in": 0}
_lock = threading.Lock()


class _Ring(logging.Handler):
    def emit(self, record):
        try:
            _logs.append((record.created, record.levelname, record.getMessage()[:240]))
        except Exception:  # noqa: BLE001
            pass


def install_log_capture():
    h = _Ring(level=logging.INFO)
    logging.getLogger().addHandler(h)
    if logging.getLogger().level > logging.INFO or logging.getLogger().level == 0:
        logging.getLogger().setLevel(logging.INFO)
    for name in ("werkzeug", "engineio.server", "socketio.server"):
        logging.getLogger(name).addHandler(h)


def recent_logs(n=15, only_problems=False):
    items = list(_logs)
    if only_problems:
        items = [x for x in items if x[1] in ("WARNING", "ERROR", "CRITICAL")]
    return items[-n:]


def note(kind: str, room: str = ""):
    with _lock:
        if kind in ("connect", "disconnect"):
            _counters[kind + "s"] += 1
            _events.append((time.time(), kind, room))
        elif kind in _counters:
            _counters[kind] += 1


def count(name: str, amount: int = 1):
    with _lock:
        _counters[name] = _counters.get(name, 0) + amount


def counters() -> dict:
    return dict(_counters)


def disconnects_since(hours=24):
    cutoff = time.time() - hours * 3600
    return [e for e in _events if e[0] >= cutoff and e[1] == "disconnect"]


def uptime_text(seconds=None) -> str:
    s = int(seconds if seconds is not None else time.time() - START)
    d, s = divmod(s, 86400)
    h, s = divmod(s, 3600)
    m = s // 60
    return (f"{d} day{'s' if d != 1 else ''} " if d else "") + (f"{h} hour{'s' if h != 1 else ''} " if h or d else "") + f"{m} minute{'s' if m != 1 else ''}"


def human(n):
    for u in ("B", "KB", "MB", "GB", "TB"):
        if n < 1024 or u == "TB":
            return f"{n:.0f} {u}" if u == "B" else f"{n:.1f} {u}"
        n /= 1024


def snapshot() -> dict:
    if psutil is None:
        return {"available": False}
    vm = psutil.virtual_memory()
    du = psutil.disk_usage("/")
    return {
        "available": True,
        "cpu": psutil.cpu_percent(interval=0.4),
        "ram_percent": vm.percent, "ram_used": vm.used, "ram_total": vm.total,
        "disk_percent": du.percent, "disk_free": du.free, "disk_total": du.total,
        "uptime_s": time.time() - START,
        "process_ram": psutil.Process().memory_info().rss,
    }


def spoken(part="all") -> str:
    s = snapshot()
    if not s["available"]:
        return "I can't read server vitals — psutil isn't installed on the server, sir."
    bits = {
        "ram": f"memory is {s['ram_percent']:.0f} percent used, {human(s['ram_used'])} of {human(s['ram_total'])}",
        "cpu": f"CPU is at {s['cpu']:.0f} percent",
        "disk": f"{human(s['disk_free'])} of disk is free out of {human(s['disk_total'])} ({s['disk_percent']:.0f} percent used)",
    }
    if part in bits:
        return "The cloud server " + bits[part] + ", sir." if part != "disk" else "The cloud server has " + bits["disk"] + ", sir."
    verdict = "healthy" if s["ram_percent"] < 85 and s["cpu"] < 85 and s["disk_percent"] < 90 else "under strain"
    return f"The server is {verdict}, sir: {bits['cpu']}, {bits['ram']}, {bits['disk']}; up for {uptime_text(s['uptime_s'])}."


# ---- file-transfer log + resource sampler (for the dashboard timeline / graphs) ----
_transfers = deque(maxlen=200)     # (ts, from_room, to_room, filename, bytes)
_samples = deque(maxlen=120)       # (ts, cpu, ram%, disk%)


def note_transfer(frm: str, to: str, filename: str, size: int):
    _transfers.append((time.time(), frm, to, filename, size))


def transfers(n=15):
    return list(_transfers)[-n:]


def start_sampler(interval: int = 30):
    def loop():
        while True:
            try:
                if psutil:
                    _samples.append((time.time(), psutil.cpu_percent(interval=None), psutil.virtual_memory().percent, psutil.disk_usage("/").percent))
            except Exception:  # noqa: BLE001
                pass
            time.sleep(interval)
    threading.Thread(target=loop, daemon=True).start()


def samples():
    return list(_samples)
