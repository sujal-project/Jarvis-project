"""
Runs every command from the PDF inventory through the real routing and
dispatch code, with simulated devices and canned look-ups, and checks that
each one gets a real answer. Writes tests/report_after.json for the report.
"""
import json
import os
import re
import types
from unittest.mock import MagicMock

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
CHAT_REPLY = "[chat reply]"


def _install_fakes(app):
    import os as _os
    _os._exit = lambda code=0: None   # the "restart the server" command must not kill the test run
    import groq_client, memory, ledger, calendar_todo, integrations, smart_home, vision, tts, lifetime_memory, web_search
    import datetime as dt

    groq_client.classify_intent = lambda t: "chat"
    groq_client.split_commands = lambda t: [t]
    groq_client.simple = lambda *a, **k: "SUMMARY"
    groq_client.generate_reply = lambda *a, **k: CHAT_REPLY
    groq_client.generate_action_reply = lambda *a, **k: "Done, sir."
    groq_client.needs_web_search = lambda t: False
    groq_client.extract_time_range = lambda t: None
    groq_client.extract_app_name = lambda t: "someapp"
    groq_client.extract_place_category = lambda t: "cafe"
    groq_client.extract_destination = lambda t: "Pune"
    groq_client.extract_app_search = lambda t: None
    groq_client.extract_file_edit_request = lambda t: None
    groq_client.extract_event_details = lambda t: {"summary": "Review models", "when_iso": "2026-11-02T16:00:00", "duration_minutes": 60}
    groq_client.extract_memory_content = lambda t: "this note"
    groq_client.extract_email_details = lambda t: None
    groq_client.extract_document_request = lambda t: None

    memory.add_memory = lambda *a, **k: None
    memory.recall = lambda *a, **k: []
    memory.get_recent_corrections = lambda *a, **k: []
    memory.count_between = lambda *a, **k: 12
    memory.count_matching = lambda *a, **k: (5, 3)
    memory.top_topics = lambda *a, **k: [("docker", 9), ("flask", 5)]
    memory.first_mention = lambda *a, **k: {"timestamp": 1, "text": "I want to learn Go", "date_str": "12 September 2026"}
    memory.timeline = lambda *a, **k: [{"timestamp": 1, "text": "Deployed the brain", "date_str": "12 Sep 2026"}]
    memory.protect_since = lambda *a, **k: 4
    memory.purge_report = lambda days=1: {"runs": 1, "deleted": 0, "last_run": 1.0, "retention_days": 1825}
    memory.purge_old_memories = lambda *a, **k: 0
    memory.backup = lambda *a, **k: "/data/chroma/backups/memory_backup_x.json"
    memory.integrity = lambda: {"records": 100, "missing_timestamp": 0, "future_timestamp": 0, "empty_text": 0, "oldest": 1.0, "ok": True}
    memory.total_count = lambda: 100
    memory.protected_count = lambda: 2
    memory.folder_size_bytes = lambda: 2_000_000
    memory.daily_counts = lambda days=7: [(f"2026-10-{20 + i}", i) for i in range(days)]
    lifetime_memory.recall = lambda *a, **k: []
    lifetime_memory.status_summary = lambda: "Lifetime memory: 1 MB of 1024 MB used, 3 items."
    lifetime_memory.add = lambda t: "ok"
    web_search.search = lambda *a, **k: []

    now = dt.datetime(2026, 11, 1, 10, 0)
    ledger.events_since = lambda *a, **k: [(now, "web-portal", "voice_check", True, "geo=IN/Pune")]
    ledger.last_verified = lambda: (now, "laptop", "voice_check")
    ledger.count_verified_today = lambda: 3
    ledger.failure_clusters = lambda *a, **k: []
    ledger.geo_summary = lambda *a, **k: [("IN/Pune", 4, now)]
    ledger.clear_all = lambda: 17
    ledger.export_text = lambda *a, **k: "time | source\n2026-11-01 | laptop"
    ledger.db_status = lambda: {"configured": True, "ok": True, "ms": 42.0, "connections": 3, "rows": 120, "recent_errors": []}
    ledger.log_event = lambda *a, **k: None
    ledger.recent_events = lambda n: []

    calendar_todo.get_today_events = lambda: "Today: 10:00 AM Mock interview panel; 3:00 PM Standup"
    calendar_todo.get_today_event_objects = lambda: [(now.astimezone(), now.astimezone() + dt.timedelta(hours=1), "Mock interview panel")]
    calendar_todo.pending_todos = lambda: ["Review PR urgent", "Write tests"]
    calendar_todo.clear_done = lambda: 2
    calendar_todo._get_service = lambda: object()
    calendar_todo.list_todos = lambda: "Your to-dos: Review PR; Write tests."
    calendar_todo.add_event = lambda *a, **k: "Added to your calendar, sir."

    def fake_get(url, **kw):
        import requests
        raise requests.RequestException("offline test")
    integrations._get = fake_get

    vision.describe_image = lambda *a, **k: "A desk with a monitor."
    tts.synthesize_base64_cached = lambda *a, **k: None
    app.tts = tts

    # --- smart home hub: pretend it is connected
    smart_home.configured = lambda: True
    smart_home.toggle = lambda e, on: True
    smart_home.dim = lambda e, p: True
    smart_home.fan_speed = lambda e, p: True
    smart_home.all_off = lambda p: True
    smart_home.all_on = lambda p: True
    smart_home.get_state = lambda e: "on"
    smart_home.hub_online = lambda: True
    smart_home.leaving_home_scene = lambda: True
    smart_home.read_sensor = lambda t: "Temperature is 24 degrees."


def _simulate_devices(app, log):
    """Pretend laptop and phone are connected and answer every action."""
    app._orig_call_device = getattr(app, "_orig_call_device", app.call_device)
    app.connected_devices.clear()
    app.connected_devices.update({"sid-l": "laptop", "sid-p": "phone"})
    app._sid_ip.update({"sid-l": "1.2.3.4", "sid-p": "1.2.3.4"})

    def fake_call(room, intent, text, params=None, timeout=10, origin="laptop", action=None):
        log.append((room, action or intent, dict(params or {})))
        res = {"ok": True, "speak": f"<{room} did {action or intent}>"}
        if (action or intent) in ("capture_webcam", "capture_screen"):
            res = {"ok": True, "image_base64": "AAAA", "speak": "saved"}
        if (action or intent) == "get_location":
            res = {"ok": True, "lat": 18.9, "lon": 73.1}
        if (action or intent) == "check_disk":
            res = {"ok": True, "speak": "Laptop drive: 100 GB free of 500 GB (80 percent used).", "free": 100 * 1024**3, "total": 500 * 1024**3}
        if (action or intent) == "phone_storage":
            res = {"ok": True, "speak": "Phone storage: 30 GB free of 128 GB.", "free_pct": 23}
        return res
    app.call_device = fake_call


def test_every_command_gets_a_real_answer(app_module, commands):
    app = app_module
    _install_fakes(app)
    calls = []
    _simulate_devices(app, calls)
    app.app.config["TESTING"] = True
    report, problems = [], []
    for i, c in enumerate(commands, 1):
        text = c["clean"]
        if c["sec"].startswith("3.") and "Tap logo" in c["text"]:
            report.append({"n": i, "command": text, "intent": "(web page)", "reply": "UI action on the website"})
            continue
        calls.clear()
        with app.app.test_request_context("/command", method="POST", json={"text": text}):
            app.g.ui = None
            intent, params = app._resolve(text, "laptop")
            try:
                reply = app._dispatch(intent, text, "web-portal" if i % 2 else "laptop", params=params)
            except Exception as e:  # noqa: BLE001
                problems.append(f"#{i} {text!r} -> {intent}: CRASH {type(e).__name__}: {e}")
                continue
            ui = getattr(app.g, "ui", None)
        report.append({"n": i, "command": text, "intent": intent, "params": params, "reply": reply, "device_calls": [f"{r}:{a}" for r, a, _ in calls],
                       "ui": (ui or {}).get("type") if isinstance(ui, dict) else None})
        if not isinstance(reply, str) or not reply.strip():
            problems.append(f"#{i} {text!r} -> {intent}: empty reply")
        elif reply.strip() == "Acknowledged.":
            problems.append(f"#{i} {text!r} -> {intent}: fell through to 'Acknowledged.'")
        elif intent not in ("chat", "japanese_mode_on", "detail_next") and reply == CHAT_REPLY:
            problems.append(f"#{i} {text!r} -> {intent}: chat reply for a non-chat intent")
    json.dump(report, open(os.path.join(ROOT, "tests", "report_after.json"), "w"), indent=1, default=str)
    assert not problems, "\n".join(problems)
    assert len(report) == 367


def test_offline_device_and_timeout_and_failure_replies(app_module):
    app = app_module
    app.call_device = app._orig_call_device     # the real one (the earlier test replaced it with a simulator)
    app.connected_devices.clear()
    with app.app.test_request_context("/command", method="POST", json={}):
        app.g.ui = None
        r = app._dispatch("lock_laptop", "lock my workstation", "laptop")
        assert "no laptop agent is currently connected" in r
    app.connected_devices.update({"sid-l": "laptop"})
    app.call_device = lambda *a, **k: None   # device never answers
    with app.app.test_request_context("/command", method="POST", json={}):
        app.g.ui = None
        assert "still running" in app._dispatch("docker_up", "spin up my containers", "laptop")
    app.call_device = lambda *a, **k: {"ok": False, "error": "docker down", "speak": "Docker isn't running, sir."}
    with app.app.test_request_context("/command", method="POST", json={}):
        app.g.ui = None
        assert app._dispatch("docker_status", "check my containers", "laptop") == "Docker isn't running, sir."
