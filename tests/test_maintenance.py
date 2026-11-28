"""Nightly maintenance: safe, automatic, forever — backups, cleanup, health checks, a report, an alert when something needs you."""
import json
import os
import tempfile
import time
from contextlib import ExitStack
from unittest import mock

import maintenance
import router
import settings_store


def _env(stack, **over):
    """A throw-away maintenance folder and stand-ins for everything heavy (the real database, disk stats, Groq, the laptop)."""
    tmp = tempfile.mkdtemp()
    stack.enter_context(mock.patch.object(maintenance, "MAINTENANCE_DIR", os.path.join(tmp, "maintenance")))
    def fake_backup(folder):
        os.makedirs(folder, exist_ok=True)
        path = os.path.join(folder, f"memory_backup_{time.time_ns()}.json")
        open(path, "w").write(json.dumps([{"id": "1", "text": "hello"}]))
        return path
    stack.enter_context(mock.patch.object(maintenance.memory, "backup", fake_backup))
    stack.enter_context(mock.patch.object(maintenance.memory, "integrity", lambda: {"records": 42, "missing_timestamp": 0, "future_timestamp": 0, "empty_text": 0, "ok": True}))
    stack.enter_context(mock.patch.object(maintenance.voice_auth, "owner_status", lambda: None))
    stack.enter_context(mock.patch.object(maintenance.sysstats, "snapshot", over.get("snapshot", lambda: {
        "available": True, "disk_percent": 40.0, "disk_free": 10 * 2 ** 30, "ram_percent": 50.0})))
    stack.enter_context(mock.patch.object(maintenance.ledger, "db_status", lambda: {"configured": False}))
    stack.enter_context(mock.patch.dict(os.environ, {"GROQ_API_KEY": ""}, clear=False))
    stack.enter_context(mock.patch.dict(maintenance.hooks, {"call_device": over.get("call", lambda room, action: {"ok": True, "freed": 2048}),
                                                            "alert": over.get("alert"), "idle_seconds": over.get("idle"), "warm_tts": None}))
    tempdir = os.path.join(tmp, "tmp")
    os.makedirs(tempdir)
    stack.enter_context(mock.patch.object(tempfile, "tempdir", tempdir))
    import duckdns
    stack.enter_context(mock.patch.object(duckdns, "subdomain", lambda: ""))
    return tmp, tempdir


def test_a_normal_night_everything_passes_and_a_report_is_saved(app_module):
    with ExitStack() as st:
        tmp, _ = _env(st)
        rep = maintenance.run("schedule")
        names = {c["name"]: c["status"] for c in rep["checks"]}
        assert names["Memory backup"] == "ok" and names["Memory health"] == "ok" and names["Disk and RAM"] == "ok"
        assert names["Voiceprint backup"] == "skipped" and names["Groq models"] == "skipped" and names["Audit-log database"] == "skipped"
        assert names["Laptop temp files"] == "ok" and names["Laptop browser cache"] == "ok" and rep["freed_bytes"] >= 4096
        assert rep["attention"] == []
        assert maintenance.last_report()["ts"] == rep["ts"]
        assert os.path.exists(os.path.join(maintenance.MAINTENANCE_DIR, "history.json"))
        text = maintenance.spoken_report()
        assert "checks passed" in text and "Nothing needs your attention" in text and "next run" in text.lower()


def test_problems_are_reported_and_alert_the_phone(app_module):
    alerts = []
    with ExitStack() as st:
        _env(st, snapshot=lambda: {"available": True, "disk_percent": 92.0, "disk_free": 2 ** 30, "ram_percent": 50.0}, alert=alerts.append)
        rep = maintenance.run("schedule")
        assert any("disk is 92% full" in a for a in rep["attention"])
        assert alerts and "needs attention" in alerts[0] and "disk" in alerts[0]
        assert "Needs your attention" in maintenance.spoken_report()


def test_it_notices_when_groq_retires_a_configured_model(app_module):
    import groq_client, vision
    alerts = []
    class Resp:
        def raise_for_status(self): pass
        def json(self): return {"data": [{"id": groq_client.GROQ_MODEL}, {"id": groq_client.GROQ_FAST_MODEL}]}   # the vision model is gone
    with ExitStack() as st:
        _env(st, alert=alerts.append)
        st.enter_context(mock.patch.dict(os.environ, {"GROQ_API_KEY": "k"}))
        st.enter_context(mock.patch.object(maintenance.requests, "get", lambda *a, **k: Resp()))
        rep = maintenance.run("schedule")
        groq = next(c for c in rep["checks"] if c["name"] == "Groq models")
        assert groq["status"] == "fail" and vision.VISION_MODEL in groq["detail"] and ".env" in groq["detail"]
        assert alerts and "Groq" in alerts[0]


def test_one_broken_check_never_stops_the_others(app_module):
    with ExitStack() as st:
        _env(st)
        st.enter_context(mock.patch.object(maintenance.memory, "integrity", lambda: (_ for _ in ()).throw(RuntimeError("boom"))))
        rep = maintenance.run("schedule")
        status = {c["name"]: c["status"] for c in rep["checks"]}
        assert status["Memory backup"] == "ok" and status["Disk and RAM"] == "ok" and status["Laptop temp files"] == "ok"
        assert any(c["status"] == "warn" and "crashed" in c["detail"] for c in rep["checks"])


def test_only_old_stray_media_files_are_deleted_from_temp(app_module):
    with ExitStack() as st:
        tmp, tempdir = _env(st)
        old, new = time.time() - 3 * 86400, time.time()
        keep = {}
        for name, mtime in (("old.wav", old), ("old.png", old), ("new.wav", new), ("old.txt", old), ("old.db", old)):
            p = os.path.join(tempdir, name)
            open(p, "w").write("x")
            os.utime(p, (mtime, mtime))
        os.makedirs(os.path.join(tempdir, "old_folder.wav"))
        maintenance.check_temp_files()
        left = set(os.listdir(tempdir))
        assert left == {"new.wav", "old.txt", "old.db", "old_folder.wav"}      # only OLD audio/image FILES went; nothing else was touched


def test_backups_are_rotated_and_the_voiceprint_is_only_copied_when_encrypted(app_module):
    with ExitStack() as st:
        tmp, _ = _env(st)
        for _ in range(10):
            maintenance.check_memory_backup()
        files = [f for f in os.listdir(os.path.join(maintenance.MAINTENANCE_DIR, "backups")) if f.startswith("memory_backup_")]
        assert len(files) == maintenance.BACKUP_KEEP
        owner = os.path.join(tmp, "owner_voice.json")
        open(owner, "w").write("{}")
        st.enter_context(mock.patch.object(maintenance.voice_auth, "owner_status", lambda: {"samples": 6}))
        st.enter_context(mock.patch.object(maintenance.voice_auth, "OWNER_PATH", owner))
        st.enter_context(mock.patch.object(maintenance.voice_auth, "storage_encrypted", lambda: False))
        c = maintenance.check_voiceprint_backup()
        assert c["status"] == "warn" and "VOICE_DATA_KEY" in c["detail"]
        assert not [f for f in os.listdir(os.path.join(maintenance.MAINTENANCE_DIR, "backups")) if f.startswith("owner_voice_")]
        st.enter_context(mock.patch.object(maintenance.voice_auth, "storage_encrypted", lambda: True))
        assert maintenance.check_voiceprint_backup()["status"] == "ok"
        assert [f for f in os.listdir(os.path.join(maintenance.MAINTENANCE_DIR, "backups")) if f.startswith("owner_voice_")]


def test_a_laptop_that_was_off_is_cleaned_when_it_connects(app_module):
    timers = []
    class FakeTimer:
        def __init__(self, delay, fn): self.fn = fn; timers.append(self)
        def start(self): self.fn()
        daemon = True
    asked = []
    with ExitStack() as st:
        _env(st, call=lambda room, action: {"offline": True, "ok": False})
        rep = maintenance.run("schedule")
        assert next(c for c in rep["checks"] if c["name"] == "Laptop temp files")["status"] == "skipped"
        assert maintenance._load("state.json", {}).get("laptop_pending") is True
        maintenance.hooks["call_device"] = lambda room, action: (asked.append(action), {"ok": True, "freed": 10})[1]
        st.enter_context(mock.patch.object(maintenance.threading, "Timer", FakeTimer))
        maintenance.on_device_connected("phone")
        assert asked == []                                                   # only the laptop counts
        maintenance.on_device_connected("laptop")
        assert asked == ["clear_temp", "clear_browser_cache"]                # and ONLY safe caches, never Downloads / recycle bin / Docker
        assert not maintenance._load("state.json", {}).get("laptop_pending")


def test_the_schedule_survives_restarts_and_can_be_changed(app_module):
    # NOTE: APScheduler is replaced by a stand-in in this test setup, so this checks WHAT is scheduled (the calls), not that the
    # real library fires at 3 AM — that part runs for real only on your server.
    timers = []
    class FakeTimer:
        def __init__(self, delay, fn): timers.append((delay, fn))
        def start(self): pass
        daemon = True
    with ExitStack() as st:
        tmp, _ = _env(st)
        old_time, old_on = settings_store.get("maintenance_time"), settings_store.get("maintenance_enabled")
        try:
            settings_store.set("maintenance_time", "03:00"); settings_store.set("maintenance_enabled", True)
            st.enter_context(mock.patch.object(maintenance.threading, "Timer", FakeTimer))
            sched = maintenance.start()
            kw = sched.add_job.call_args.kwargs
            assert (kw["hour"], kw["minute"]) == (3, 0) and kw["id"] == maintenance.JOB_ID and kw["coalesce"] is True and kw["misfire_grace_time"] >= 3600
            assert timers == []                                                                         # first ever start: nothing to catch up
            assert maintenance.set_time("02:30") and not maintenance.set_time("25:99")
            sched.reschedule_job.assert_called_with(maintenance.JOB_ID, trigger="cron", hour=2, minute=30)
            assert maintenance.time_text() == "2:30 AM" and "2:30 AM" in maintenance.next_run_text()
            maintenance.set_enabled(False)
            assert "switched off" in maintenance.next_run_text()
            maintenance.set_enabled(True)
            # server was off for two nights: it runs once, shortly after starting again
            maintenance._save("state.json", {"last_run": time.time() - 3 * 86400})
            maintenance.start()
            assert len(timers) == 1 and 60 <= timers[0][0] <= 300
            # a disabled schedule does not catch up
            maintenance.set_enabled(False)
            maintenance.start()
            assert len(timers) == 1
        finally:
            settings_store.set("maintenance_time", old_time or "03:00"); settings_store.set("maintenance_enabled", True if old_on is None else old_on)


def test_nightly_restart_is_opt_in_and_only_when_idle(app_module):
    started = []
    class FakeTimer:
        def __init__(self, delay, fn): started.append(delay)
        def start(self): pass
        daemon = True
    with ExitStack() as st:
        _env(st, idle=lambda: 5)
        st.enter_context(mock.patch.object(maintenance.threading, "Timer", FakeTimer))
        assert maintenance.maybe_restart() is False                                       # off by default
        st.enter_context(mock.patch.dict(os.environ, {"NIGHTLY_RESTART": "1"}))
        assert maintenance.maybe_restart() is False and started == []                     # somebody used Jarvis 5 seconds ago
        maintenance.hooks["idle_seconds"] = lambda: 3600
        assert maintenance.maybe_restart() is True and started == [5.0]


def test_voice_commands_for_maintenance(app_module):
    def go(text):
        r = router.route(text, "phone")
        return (r.intent, r.params) if r else (None, {})
    assert go("how did last night's maintenance go")[0] == "maintenance_report" and go("maintenance report")[0] == "maintenance_report"
    assert go("run maintenance now")[0] == "maintenance_run_now" and go("run the nightly maintenance")[0] == "maintenance_run_now"
    assert go("set maintenance time to 2 am") == ("maintenance_set_time", {"time": "02:00"})
    assert go("change nightly maintenance to 3:30 pm") == ("maintenance_set_time", {"time": "15:30"})
    assert go("set the maintenance time to midnight") == ("maintenance_set_time", {"time": "00:00"})
    assert go("turn off nightly maintenance") == ("maintenance_enable", {"enabled": False})
    assert go("turn on nightly maintenance") == ("maintenance_enable", {"enabled": True})
    assert go("schedule maintenance for my car")[0] != "maintenance_run_now"               # not about Jarvis


def test_the_handlers_answer_in_plain_words(app_module):
    app = app_module
    with ExitStack() as st:
        _env(st)
        old_time, old_on = settings_store.get("maintenance_time"), settings_store.get("maintenance_enabled")
        try:
            maintenance.run("manual")
            assert "checks passed" in app._dispatch("maintenance_report", "how did maintenance go", "phone", params={})
            assert "Which time" in app._dispatch("maintenance_set_time", "set maintenance time", "phone", params={})
            assert "will run at 1:15 AM" in app._dispatch("maintenance_set_time", "x", "phone", params={"time": "01:15"})
            assert "off" in app._dispatch("maintenance_enable", "x", "phone", params={"enabled": False})
            assert "Running maintenance now" in app._dispatch("maintenance_run_now", "run maintenance now", "phone", params={})
        finally:
            settings_store.set("maintenance_time", old_time or "03:00"); settings_store.set("maintenance_enabled", True if old_on is None else old_on)


def test_the_server_starts_the_scheduler_and_connects_the_hooks(app_module):
    import conftest
    src = open(os.path.join(conftest.ROOT, "cloud-server", "app.py")).read()
    for needle in ("maintenance.start()", "maintenance.configure(", "maintenance.on_device_connected(room)", "_last_command_ts = time.time()", "DISABLE_MAINTENANCE"):
        assert needle in src, needle
    from intents import REGISTRY
    for name in ("maintenance_report", "maintenance_run_now", "maintenance_set_time", "maintenance_enable"):
        assert name in REGISTRY and REGISTRY[name]["room"] == "local"
    # the cleanups it may ask the laptop for are caches only: none of them is on the "risky" list, and none of the risky ones is used
    import security
    assert not {a for a, _ in maintenance.LAPTOP_TASKS} & security.STEP_UP_INTENTS
