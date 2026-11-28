"""
Nightly maintenance — automatic, safe, and for as long as the server runs.

Every night at a fixed time (default 03:00 in TIMEZONE) Jarvis looks after himself, so he stays fast and nothing quietly
breaks or fills up over the months:

  * backs up your memories (and your voiceprint, only if it is encrypted) and keeps just the latest few backups
  * checks the memory database is healthy
  * deletes stray temporary audio / image files the server left behind (only old ones, only in its own temp folder)
  * checks disk and RAM, trims in-memory caches, warms the voice cache again
  * checks the Groq models in your .env STILL EXIST (Groq retires models — that is what broke the AI in 2026)
  * checks the audit-log database, refreshes DuckDNS
  * asks your laptop (if it is on) to clear its temp files and browser cache
  * optional: restarts the server for a clean slate (NIGHTLY_RESTART=1, only when nobody has used it for 15 minutes)

It NEVER deletes your memories, your recordings, Downloads, the recycle bin, or Docker images/volumes — those stay manual.
Each run writes a report; if something needs attention it also sends an alert to your phone. Ask "how did last night's
maintenance go?" any time.
"""
import datetime
import glob
import json
import os
import shutil
import tempfile
import threading
import time
from zoneinfo import ZoneInfo

import requests

import ledger
import memory
import settings_store
import sysstats
import voice_auth

MAINTENANCE_DIR = os.path.join(memory.CHROMA_DIR, "maintenance")
BACKUP_KEEP = int(os.getenv("MAINTENANCE_BACKUP_KEEP", "7"))
DEFAULT_TIME = os.getenv("MAINTENANCE_TIME", "03:00")
TIMEZONE = os.getenv("TIMEZONE", "Asia/Kolkata")
DISK_WARN_PERCENT = 85
RAM_WARN_PERCENT = 90
TEMP_MAX_AGE_HOURS = 24
HISTORY_KEEP = 30
CATCH_UP_AFTER_HOURS = 26          # server was off at the scheduled time: run once soon after it starts again
RESTART_IDLE_SECONDS = 15 * 60
_TEMP_EXTENSIONS = (".wav", ".m4a", ".mp3", ".ogg", ".opus", ".webm", ".flac", ".aac", ".png", ".jpg", ".jpeg")

# The server fills these in at start-up (the maintenance module does not import the web app).
hooks = {"call_device": None, "alert": None, "idle_seconds": None, "warm_tts": None}
_lock = threading.Lock()
_state_lock = threading.RLock()        # every read-modify-write of state.json goes through _update_state()
_scheduler = None
JOB_ID = "nightly_maintenance"


def configure(call_device=None, alert=None, idle_seconds=None, warm_tts=None):
    hooks.update(call_device=call_device, alert=alert, idle_seconds=idle_seconds, warm_tts=warm_tts)


# ----------------------------------------------------------------------------------------------- settings / state
def _state_path():
    return os.path.join(MAINTENANCE_DIR, "state.json")


def _load(name, default):
    try:
        with open(os.path.join(MAINTENANCE_DIR, name), encoding="utf-8") as f:
            return json.load(f)
    except (OSError, ValueError):
        return default


def _save(name, data):
    os.makedirs(MAINTENANCE_DIR, exist_ok=True)
    tmp = os.path.join(MAINTENANCE_DIR, name + ".tmp")
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False)
    os.replace(tmp, os.path.join(MAINTENANCE_DIR, name))


def _update_state(fn):
    """Load state.json, let `fn` change it, save it — all under one lock, so a night run, a connecting laptop and a morning briefing never overwrite each other."""
    with _state_lock:
        st = _load("state.json", {})
        fn(st)
        _save("state.json", st)
        return st


def parse_time(value: str):
    """"03:00" / "3:30" -> (3, 0) / (3, 30); None if it is not a valid time of day."""
    try:
        h, m = str(value).strip().split(":")
        h, m = int(h), int(m)
    except ValueError:
        return None
    return (h, m) if 0 <= h <= 23 and 0 <= m <= 59 else None


def configured_time() -> tuple[int, int]:
    return parse_time(settings_store.get("maintenance_time", DEFAULT_TIME)) or parse_time(DEFAULT_TIME) or (3, 0)


def enabled() -> bool:
    return bool(settings_store.get("maintenance_enabled", True))


def time_text(hm=None) -> str:
    h, m = hm or configured_time()
    return datetime.time(h, m).strftime("%I:%M %p").lstrip("0")


# ----------------------------------------------------------------------------------------------- the checks
def _check(name, status, detail, freed=0):
    return {"name": name, "status": status, "detail": detail, "freed": int(freed)}


def _human(n):
    for unit in ("B", "KB", "MB", "GB"):
        if n < 1024 or unit == "GB":
            return f"{n:.0f} {unit}" if unit == "B" else f"{n:.1f} {unit}"
        n /= 1024


def _rotate(folder: str, pattern: str, keep: int) -> int:
    files = sorted(glob.glob(os.path.join(folder, pattern)))
    old = files[:-keep] if keep > 0 else files
    for f in old:
        try:
            os.unlink(f)
        except OSError:
            pass
    return len(old)


def check_memory_backup():
    folder = os.path.join(MAINTENANCE_DIR, "backups")
    path = memory.backup(folder)
    removed = _rotate(folder, "memory_backup_*.json", BACKUP_KEEP)
    return _check("Memory backup", "ok", f"saved {_human(os.path.getsize(path))}, keeping the latest {BACKUP_KEEP}" + (f" (removed {removed} old)" if removed else ""))


def check_memory_integrity():
    info = memory.integrity()
    if info.get("ok"):
        return _check("Memory health", "ok", f"{info['records']} memories, all records sound")
    return _check("Memory health", "warn", f"{info['records']} memories, but {info['missing_timestamp']} without a date, {info['future_timestamp']} dated in the future, {info['empty_text']} empty")


def check_voiceprint_backup():
    if voice_auth.owner_status() is None:
        return _check("Voiceprint backup", "skipped", "no voiceprint enrolled yet")
    if not voice_auth.storage_encrypted():
        return _check("Voiceprint backup", "warn", "not backed up, because the voiceprint file is not encrypted — set VOICE_DATA_KEY first (a plain copy of your biometric would be unsafe)")
    folder = os.path.join(MAINTENANCE_DIR, "backups")
    os.makedirs(folder, exist_ok=True)
    dest = os.path.join(folder, f"owner_voice_{datetime.datetime.now():%Y%m%d}.json")
    shutil.copy2(voice_auth.OWNER_PATH, dest)
    _rotate(folder, "owner_voice_*.json", BACKUP_KEEP)
    return _check("Voiceprint backup", "ok", "encrypted voiceprint copied")


def check_temp_files():
    folder = tempfile.gettempdir()
    cutoff = time.time() - TEMP_MAX_AGE_HOURS * 3600
    n, freed = 0, 0
    for name in os.listdir(folder):
        path = os.path.join(folder, name)
        try:
            if os.path.isfile(path) and name.lower().endswith(_TEMP_EXTENSIONS) and os.path.getmtime(path) < cutoff:
                size = os.path.getsize(path)
                os.unlink(path)
                n, freed = n + 1, freed + size
        except OSError:
            pass
    return _check("Server temp files", "ok", f"removed {n} stray audio/image file(s), {_human(freed)}" if n else "nothing stray to remove", freed)


def check_disk_and_ram():
    snap = sysstats.snapshot()
    if not snap.get("available"):
        return _check("Disk and RAM", "skipped", "system stats are not available here")
    problems = []
    if snap["disk_percent"] >= DISK_WARN_PERCENT:
        problems.append(f"disk is {snap['disk_percent']:.0f}% full")
    if snap["ram_percent"] >= RAM_WARN_PERCENT:
        problems.append(f"RAM is {snap['ram_percent']:.0f}% used")
    detail = f"disk {snap['disk_percent']:.0f}% full ({_human(snap['disk_free'])} free), RAM {snap['ram_percent']:.0f}% used"
    return _check("Disk and RAM", "warn" if problems else "ok", ("; ".join(problems) + " — " if problems else "") + detail)


def check_caches():
    trimmed = []
    try:
        import groq_client
        cache = getattr(groq_client, "_CLASSIFY_CACHE", None)
        if cache is not None and len(cache) > 2000:
            trimmed.append(f"{len(cache)} remembered sentences")
            cache.clear()
    except Exception:  # noqa: BLE001
        pass
    warm = hooks.get("warm_tts")
    if warm:
        try:
            warm()
            trimmed.append("voice cache warmed")
        except Exception as e:  # noqa: BLE001
            return _check("Caches", "warn", f"could not warm the voice cache ({type(e).__name__})")
    return _check("Caches", "ok", ", ".join(trimmed) if trimmed else "nothing to trim")


def check_groq_models():
    key = os.getenv("GROQ_API_KEY")
    if not key:
        return _check("Groq models", "skipped", "no GROQ_API_KEY")
    import groq_client
    import vision
    wanted = [groq_client.GROQ_MODEL, groq_client.GROQ_FAST_MODEL, vision.VISION_MODEL] + [m.strip() for m in groq_client.GROQ_FALLBACK_MODEL.split(",")]
    wanted = [m for i, m in enumerate(wanted) if m and m not in wanted[:i]]
    try:
        r = requests.get("https://api.groq.com/openai/v1/models", headers={"Authorization": f"Bearer {key}"}, timeout=20)
        r.raise_for_status()
        available = {m["id"] for m in r.json().get("data", [])}
    except Exception as e:  # noqa: BLE001
        return _check("Groq models", "warn", f"could not reach Groq to check the models ({type(e).__name__})")
    missing = [m for m in wanted if m not in available]
    if missing:
        return _check("Groq models", "fail", "Groq no longer lists: " + ", ".join(missing) + " — update GROQ_MODEL / GROQ_FAST_MODEL / GROQ_FALLBACK_MODEL / GROQ_VISION_MODEL in .env")
    return _check("Groq models", "ok", f"all {len(wanted)} configured models still exist")


def check_database():
    try:
        st = ledger.db_status()
    except Exception as e:  # noqa: BLE001
        return _check("Audit-log database", "warn", f"could not check it ({type(e).__name__})")
    if not st.get("configured", True):
        return _check("Audit-log database", "skipped", "no database configured")
    if st.get("ok"):
        return _check("Audit-log database", "ok", f"reachable in {st.get('ms', 0):.0f} ms, {st.get('rows', '?')} log rows")
    return _check("Audit-log database", "warn", str(st.get("error") or "not reachable"))


def check_duckdns():
    import duckdns
    if not (duckdns.subdomain() and getattr(duckdns, "TOKEN", None)):
        return _check("DuckDNS address", "skipped", "not configured")
    return _check("DuckDNS address", "ok" if duckdns.update_once() else "warn", "address refreshed" if duckdns.last.get("ok") else str(duckdns.last.get("message")))


LAPTOP_TASKS = (("clear_temp", "Laptop temp files"), ("clear_browser_cache", "Laptop browser cache"))   # caches only — never Downloads / recycle bin / Docker


def check_laptop(also_mark_pending=True):
    call = hooks.get("call_device")
    if not call:
        return [_check("Laptop cleanup", "skipped", "no device link")]
    out = []
    for action, label in LAPTOP_TASKS:
        try:
            res = call("laptop", action)
        except Exception as e:  # noqa: BLE001
            out.append(_check(label, "warn", f"failed ({type(e).__name__})"))
            continue
        if res and res.get("offline"):
            out.append(_check(label, "skipped", "laptop was off — it will be cleaned when it next connects"))
            if also_mark_pending:
                _update_state(lambda st: st.__setitem__("laptop_pending", True))
            return out
        if res is None:
            out.append(_check(label, "warn", "the laptop did not answer in time"))
        elif res.get("ok", True):
            out.append(_check(label, "ok", f"freed {_human(int(res.get('freed') or 0))}", int(res.get("freed") or 0)))
            _update_state(lambda st: st.pop("laptop_pending", None))
        else:
            out.append(_check(label, "warn", str(res.get("speak") or res.get("error") or "the laptop could not do it")))
    return out


SERVER_CHECKS = (check_memory_backup, check_memory_integrity, check_voiceprint_backup, check_temp_files, check_disk_and_ram,
                 check_caches, check_groq_models, check_database, check_duckdns)


# ----------------------------------------------------------------------------------------------- run + report
def run(trigger: str = "schedule") -> dict:
    """Runs every check (one failing never stops the others), saves the report, alerts the phone if something needs attention."""
    with _lock:
        started = time.time()
        checks = []
        for fn in SERVER_CHECKS:
            try:
                checks.append(fn())
            except Exception as e:  # noqa: BLE001  (a broken check must never stop the rest, or the schedule)
                checks.append(_check(fn.__name__.replace("check_", "").replace("_", " ").capitalize(), "warn", f"check crashed ({type(e).__name__}: {e})"))
        try:
            checks.extend(check_laptop())
        except Exception as e:  # noqa: BLE001
            checks.append(_check("Laptop cleanup", "warn", f"crashed ({type(e).__name__})"))
        attention = [f"{c['name']}: {c['detail']}" for c in checks if c["status"] in ("warn", "fail")]
        report = {"ts": time.time(), "trigger": trigger, "duration_s": round(time.time() - started, 1), "checks": checks,
                  "freed_bytes": sum(c["freed"] for c in checks), "attention": attention}
        _save("last_report.json", report)
        history = _load("history.json", [])
        history.append({"ts": report["ts"], "trigger": trigger, "ok": sum(c["status"] == "ok" for c in checks), "total": len(checks),
                        "attention": len(attention), "freed_bytes": report["freed_bytes"]})
        _save("history.json", history[-HISTORY_KEEP:])
        _update_state(lambda st: st.__setitem__("last_run", report["ts"]))
        try:
            ledger.log_event("maintenance", "maintenance_run", "", not attention, f"{trigger}: {len(checks)} checks, {len(attention)} need attention")
        except Exception:  # noqa: BLE001
            pass
        alert = hooks.get("alert")
        if attention and alert:
            try:
                alert("Overnight maintenance needs attention: " + attention[0] + (f" (+{len(attention) - 1} more)" if len(attention) > 1 else ""))
            except Exception:  # noqa: BLE001
                pass
    return report


def last_report():
    return _load("last_report.json", None)


def next_run_text() -> str:
    if not enabled():
        return "Nightly maintenance is switched off."
    h, m = configured_time()
    now = datetime.datetime.now(ZoneInfo(TIMEZONE))
    nxt = now.replace(hour=h, minute=m, second=0, microsecond=0)
    when = "today" if nxt > now else "tomorrow"
    return f"The next run is {when} at {time_text((h, m))} ({TIMEZONE})."


def spoken_report(report=None) -> str:
    report = report or last_report()
    if not report:
        return f"Maintenance hasn't run yet, sir. {next_run_text()}"
    when = datetime.datetime.fromtimestamp(report["ts"], ZoneInfo(TIMEZONE))
    day = "today" if when.date() == datetime.datetime.now(ZoneInfo(TIMEZONE)).date() else when.strftime("%A")
    ok = sum(c["status"] == "ok" for c in report["checks"])
    skipped = sum(c["status"] == "skipped" for c in report["checks"])
    parts = [f"Maintenance last ran {day} at {when.strftime('%I:%M %p').lstrip('0')}: {ok} of {len(report['checks'])} checks passed"
             + (f", {skipped} skipped" if skipped else "") + "."]
    if report.get("freed_bytes"):
        parts.append(f"It freed about {_human(report['freed_bytes'])}.")
    if report["attention"]:
        parts.append("Needs your attention: " + "; ".join(report["attention"][:3]) + ".")
    else:
        parts.append("Nothing needs your attention.")
    parts.append(next_run_text())
    return " ".join(parts)


# ----------------------------------------------------------------------------------------------- schedule
def _job():
    if not enabled():
        return
    try:
        run("schedule")
    finally:
        maybe_restart()


def maybe_restart():
    """Optional clean restart (NIGHTLY_RESTART=1). Only when nobody has used Jarvis for 15 minutes; Docker's restart policy brings him back."""
    if os.getenv("NIGHTLY_RESTART", "0") != "1":
        return False
    idle = hooks.get("idle_seconds")
    if not idle or idle() < RESTART_IDLE_SECONDS:
        return False
    t = threading.Timer(5.0, lambda: os._exit(0))
    t.daemon = True
    t.start()
    return True


def start():
    """Starts the nightly job (call once at server start-up). Survives restarts: if the server was off at the scheduled time
    it catches up shortly after starting."""
    global _scheduler
    from apscheduler.schedulers.background import BackgroundScheduler
    _scheduler = BackgroundScheduler(timezone=TIMEZONE)
    h, m = configured_time()
    _scheduler.add_job(_job, "cron", hour=h, minute=m, id=JOB_ID, misfire_grace_time=3 * 3600, coalesce=True, replace_existing=True)
    _scheduler.start()
    st = _load("state.json", {})
    last = st.get("last_run")
    if enabled() and last and time.time() - last > CATCH_UP_AFTER_HOURS * 3600:
        threading.Timer(120.0, lambda: run("catch-up")).start()          # missed a night while the server was off
    return _scheduler


def set_time(hhmm: str) -> bool:
    hm = parse_time(hhmm)
    if not hm:
        return False
    settings_store.set("maintenance_time", f"{hm[0]:02d}:{hm[1]:02d}")
    if _scheduler:
        _scheduler.reschedule_job(JOB_ID, trigger="cron", hour=hm[0], minute=hm[1])
    return True


def set_enabled(on: bool):
    settings_store.set("maintenance_enabled", bool(on))


def on_device_connected(room: str):
    """The laptop was off at the scheduled time; clean it as soon as it connects (within a day)."""
    if room != "laptop" or not enabled():
        return
    st = _load("state.json", {})
    if not st.get("laptop_pending") or time.time() - st.get("last_run", 0) > 24 * 3600:
        return
    threading.Timer(20.0, lambda: check_laptop(also_mark_pending=False)).start()
    _update_state(lambda st: st.pop("laptop_pending", None))


# ----------------------------------------------------------------------------------------------- the morning summary
MORNING_MAX_AGE_HOURS = 36


def morning_enabled() -> bool:
    return bool(settings_store.get("morning_summary_enabled", True))


def set_morning_enabled(on: bool):
    settings_store.set("morning_summary_enabled", bool(on))


def morning_text(report, now=None) -> str:
    """One short greeting + the night's result, e.g. "Good morning, sir. Overnight maintenance went smoothly — 9 checks passed, 12.0 MB freed." """
    now = now or datetime.datetime.now(ZoneInfo(TIMEZONE))
    greeting = "Good morning" if now.hour < 12 else "Good afternoon" if now.hour < 17 else "Good evening"
    attention = report.get("attention") or []
    if attention:
        first = attention[0] if len(attention[0]) <= 140 else attention[0][:137].rstrip() + "..."
        more = f" and {len(attention) - 1} more" if len(attention) > 1 else ""
        return (f"{greeting}, sir. Overnight maintenance found {len(attention)} thing{'s' if len(attention) != 1 else ''} needing attention: "
                f"{first}{more}. Say 'maintenance report' for details.")
    ok = sum(c["status"] == "ok" for c in report.get("checks", []))
    freed = report.get("freed_bytes") or 0
    return f"{greeting}, sir. Overnight maintenance went smoothly — {ok} checks passed" + (f", {_human(freed)} freed" if freed >= 1 << 20 else "") + "."


def claim_morning_summary(now=None):
    """The summary to say before the answer to the FIRST command after a new maintenance report — or None. Each report is announced once only
    (several devices asking at the same moment cannot both get it); a manual "run maintenance now" is never announced (you were there); a report
    older than 36 hours is stale and skipped; both switches (maintenance, morning summary) are respected."""
    if not (morning_enabled() and enabled()):
        return None
    out = {}

    def claim(st):
        rep = last_report()
        if not rep or rep["ts"] <= st.get("last_briefed_ts", 0):
            return
        if time.time() - rep["ts"] > MORNING_MAX_AGE_HOURS * 3600:
            return
        st["last_briefed_ts"] = rep["ts"]
        if rep.get("trigger") != "manual":
            out["text"] = morning_text(rep, now)
    _update_state(claim)
    return out.get("text")


def mark_briefed():
    """You just asked about maintenance yourself: don't repeat it as a greeting."""
    def mark(st):
        rep = last_report()
        if rep:
            st["last_briefed_ts"] = max(st.get("last_briefed_ts", 0), rep["ts"])
    _update_state(mark)
