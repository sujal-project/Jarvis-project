import os
import sys
import time
import types
import socket
import zipfile
import threading

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


# ------------------------------------------------------------------ router golden cases
GOLDEN = [
    # (text, source, expected intent)  — the ones that used to do the WRONG thing
    ("Lock my workstation", "laptop", "lock_laptop"),
    ("Lock my computer immediately", "laptop", "lock_laptop"),
    ("Lock my smartphone screen", "laptop", "lock_phone"),
    ("Shut down my computer", "laptop", "shutdown_laptop"),
    ("Restart my laptop", "laptop", "reboot_laptop"),
    ("Mute my laptop", "laptop", "laptop_mute"),
    ("Mute my smartphone", "laptop", "mute_volume"),
    ("Set laptop volume to fifty percent", "laptop", "laptop_volume_set"),
    ("Set my laptop volume to maximum", "laptop", "laptop_volume_set"),
    ("Turn up the laptop volume", "laptop", "laptop_volume_up"),
    ("Maximize my screen brightness", "laptop", "laptop_brightness_set"),
    ("Maximize my screen brightness", "phone", "max_brightness"),
    ("Set screen brightness to thirty percent", "laptop", "laptop_brightness_set"),
    ("Set my mobile brightness to ten percent", "laptop", "brightness_set"),
    ("Turn off my mobile flashlight", "laptop", "flashlight_off"),
    ("Turn on my mobile flashlight", "laptop", "flashlight_on"),
    ("Unmute my phone", "laptop", "unmute_volume"),
    ("Extinguish the living room lights", "laptop", "light_off"),
    ("Turn on my desk lamp lamp switch", "laptop", "light_on"),
    ("Turn off all the lights in my house", "laptop", "lights_all_off"),
    ("Turn on my entry passage walkway lights", "laptop", "light_on"),
    ("Stop the Redis service", "laptop", "docker_container_stop"),
    ("Spin up my Redis container", "laptop", "docker_container_start"),
    ("Restart my local database container", "laptop", "docker_restart"),
    ("Check my running Docker containers", "laptop", "docker_status"),
    ("Close down my current application window", "laptop", "close_window"),
    ("Check the current weather conditions in downtown Tokyo", "laptop", "rain_forecast"),
    ("Show me what my laptop camera sees", "laptop", "describe_webcam"),
    ("Describe what you see on the webcam", "laptop", "describe_webcam"),
    ("Take a laptop screenshot", "laptop", "capture_screen"),
    ("Empty the recycling bin", "laptop", "empty_recycle_bin"),
    ("Clear my browser cache", "laptop", "clear_browser_cache"),
    ("Is the laptop locked right now?", "laptop", "laptop_lock_state"),
    ("Is my phone connected to Wi-Fi?", "laptop", "check_wifi"),
    ("Find my phone", "laptop", "ring_phone"),
    ("Keep my phone completely quiet during this interview loop", "laptop", "dnd_on"),
    ("Read my last unread SMS text message", "laptop", "read_sms"),
    ("Execute my bedtime security sequence", "laptop", "routine_bedtime"),
    ("Backup my database memory logs", "laptop", "memory_backup"),         # used to hit the "ac" air-conditioner bug
    ("Practice conversational Japanese", "laptop", "japanese_mode_on"),   # same
    ("Track how often I worked on my cloud project this past week", "laptop", "memory_topic_count"),
]


def test_router_golden_cases(app_module):
    import router
    bad = []
    for text, source, want in GOLDEN:
        r = router.route(text, source)
        got = r.intent if r else None
        if got != want:
            bad.append(f"{text!r} [{source}] -> {got} (wanted {want})")
    assert not bad, "\n".join(bad)


def test_router_params(app_module):
    import router
    assert router.route("Set laptop volume to fifty percent", "laptop").params["percent"] == 50
    assert router.route("Set my phone ringer volume alarm to eighty percent", "laptop").params["percent"] == 80
    assert router.route("Check if my development server is listening on port eighty-eighty", "laptop").params["port"] == 8080
    assert router.route("List the five largest files on my Acer laptop", "laptop").params["n"] == 5
    assert router.route("Find files larger than one gigabyte", "laptop").params["size_gb"] == 1
    assert router.route("Vibrate my phone for three seconds", "laptop").params["seconds"] == 3
    assert router.route("Set my phone screen timeout to two minutes", "laptop").params["minutes"] == 2
    assert router.route("Rename my latest screenshot to daily_report", "laptop").params["newname"] == "daily_report"
    assert router.route("Dim my bedroom smart lights to twenty percent power", "laptop").params["percent"] == 20


def test_unrelated_sentences_never_trigger_devices(app_module):
    import router
    for t in ["That was fantastic", "What is a fan in machine learning", "Explain how backups work", "Tell me a joke",
              "How do I practice recursion", "Translate this technical sentence into Japanese"]:
        r = router.route(t, "laptop")
        assert r is None or r.intent == "chat" or (r.intent in ("memory_backup", "japanese_mode_on") and "backup" in t.lower()), (t, r)


def test_step_up_covers_dangerous_actions(app_module):
    import security
    for i in ("shutdown_laptop", "logout_laptop", "kill_frozen_process", "clear_access_logs", "restart_server", "reboot_laptop", "terminate_sessions"):
        assert i in security.STEP_UP_INTENTS, i


# ------------------------------------------------------------------ real-result plumbing
def _fake_request(sid="sid-l"):
    return types.SimpleNamespace(sid=sid, headers={}, remote_addr="9.9.9.9")


def test_call_device_waits_for_the_real_result(app_module):
    app = app_module
    app.call_device = app._orig_call_device if hasattr(app, "_orig_call_device") else app.call_device
    app.connected_devices.clear(); app.connected_devices["sid-l"] = "laptop"
    app.socketio.emitted.clear()
    old_request = app.request
    app.request = _fake_request()
    try:
        def device():
            time.sleep(0.15)
            ev = [e for e in app.socketio.emitted if e[0] == "jarvis_action"][-1][1]
            app.on_action_result({"action": ev["action"], "req_id": ev["req_id"], "ok": True, "speak": "Real answer."})
        threading.Thread(target=device).start()
        res = app.call_device("laptop", "check_disk", "disk", {"x": 1}, timeout=3)
        assert res and res["speak"] == "Real answer."
        sent = [e for e in app.socketio.emitted if e[0] == "jarvis_action"][-1][1]
        assert sent["x"] == 1 and sent["action"] == "check_disk" and sent["req_id"]
    finally:
        app.request = old_request


def test_late_result_is_spoken_to_the_requesting_device(app_module):
    app = app_module
    app.connected_devices.clear(); app.connected_devices["sid-l"] = "laptop"; app.connected_devices["sid-p"] = "phone"
    app.socketio.emitted.clear()
    spoken = []
    app.speak_to = lambda room, text: spoken.append((room, text))
    old_request = app.request
    app.request = _fake_request("sid-l")
    try:
        res = app.call_device("laptop", "docker_up", "spin up", {}, timeout=0.05, origin="phone")
        assert res is None                                   # gave up waiting
        ev = [e for e in app.socketio.emitted if e[0] == "jarvis_action"][-1][1]
        app.on_action_result({"action": "docker_up", "req_id": ev["req_id"], "ok": True, "speak": "Compose is up, sir."})
        assert spoken == [("phone", "Compose is up, sir.")]   # spoken on the phone that asked
    finally:
        app.request = old_request


def test_unregistered_sockets_cannot_inject_results(app_module):
    app = app_module
    app.connected_devices.clear()
    app.socketio.emitted.clear()
    old = app.request
    app.request = _fake_request("evil")
    try:
        app.on_action_result({"action": "get_battery", "ok": True, "image_base64": "x", "chain": "secure_perimeter"})
        assert not app.socketio.emitted
    finally:
        app.request = old


def test_terminate_sessions_blocks_reconnects(app_module):
    app = app_module
    app.connected_devices.clear(); app.connected_devices["sid-l"] = "laptop"
    app._connect_block_until = 0
    reply = app._handle_local("terminate_sessions", "disconnect all", "laptop")
    assert "30 seconds" in reply and app._connect_block_until > time.time() + 20
    old = app.request
    app.request = types.SimpleNamespace(sid="new", headers={"X-Brain-Secret": os.environ["BRAIN_SHARED_SECRET"]}, remote_addr="1.1.1.1")
    try:
        assert app.on_connect(None) is False                 # right secret, but blocked
        app._connect_block_until = 0
        assert app.on_connect(None) is None                  # allowed again afterwards
        app.request = types.SimpleNamespace(sid="x", headers={}, remote_addr="1.1.1.1")
        assert app.on_connect({"secret": "wrong"}) is False  # wrong secret never allowed
    finally:
        app.request = old
        app._connect_block_until = 0


def test_speaker_routing_and_dual_speakers(app_module):
    app = app_module
    import settings_store as st, tts
    tts.synthesize_base64_cached = lambda *a, **k: "AUDIO"
    pushed = []
    app.speak_to = lambda room, text: pushed.append(room)
    app.connected_devices.clear(); app.connected_devices.update({"a": "laptop", "b": "phone"})
    st.set("speaker_node", "origin"); st.set("dual_speakers", False)
    assert app._audio_for("hi", "laptop") == "AUDIO" and pushed == []
    st.set("speaker_node", "phone")                           # "switch my speaker to the phone"
    assert app._audio_for("hi", "laptop") is None and pushed == ["phone"]   # laptop stays silent
    pushed.clear(); st.set("speaker_node", "origin"); st.set("dual_speakers", True)
    assert app._audio_for("hi", "laptop") == "AUDIO" and pushed == ["phone"]  # both speak
    pushed.clear(); st.set("dual_speakers", False); st.set("speaker_node", "laptop")
    app.connected_devices.pop("a")                           # target offline -> fall back to the requester
    assert app._audio_for("hi", "phone") == "AUDIO"
    st.reset("speaker_node"); st.reset("dual_speakers")


def test_period_parsing(app_module):
    import local_handlers as lh
    for text, label in [("how many logs this month", "this month"), ("what did i do today", "today"), ("over the last 60 days", "the last 60 days"),
                        ("this past week", "the past week"), ("last month", "last month"), ("past thirty days", "the last 30 days")]:
        assert lh.period(text)[2] == label, (text, lh.period(text)[2])


def test_every_command_has_a_spoken_confirmation_or_data(app_module):
    from intents import REGISTRY
    missing = [i for i, m in REGISTRY.items() if m["room"] in ("laptop", "phone") and not m.get("confirm") and i in __import__("intents_extra").EXTRA]
    assert not missing


# ------------------------------------------------------------------ laptop module on a real temp folder
def _laptop(tmp):
    sys.path.insert(0, os.path.join(ROOT, "laptop-agent"))
    import laptop_extras as le
    out = []
    ctx = types.SimpleNamespace(result=lambda action, ok, **kw: out.append((action, ok, kw)), sio=types.SimpleNamespace(emit=lambda *a, **k: out.append(("emit", a))),
                                PROJECT_DIR=str(tmp / "proj"), DOWNLOADS_DIR=str(tmp / "dl"), BRAIN_URL="https://x", SECRET="s")
    os.makedirs(ctx.PROJECT_DIR, exist_ok=True); os.makedirs(ctx.DOWNLOADS_DIR, exist_ok=True)
    H = le.build(ctx)
    return le, H, ctx, out


def test_laptop_file_actions():
    import tempfile, pathlib
    tmp = pathlib.Path(tempfile.mkdtemp())
    le, H, ctx, out = _laptop(tmp)
    le.HOME = str(tmp)
    # zip a logs folder, then unzip it
    logs = tmp / "proj" / "logs"; logs.mkdir(parents=True); (logs / "a.log").write_text("hello")
    H["zip_folder"]({"folder": "logs"}); assert out[-1][1] and "Zipped" in out[-1][2]["speak"]
    H["unzip_latest"]({}); assert out[-1][1] and "Extracted 1" in out[-1][2]["speak"]
    # zip-slip: a malicious archive must not write outside the folder
    evil = tmp / "dl" / "zz_evil.zip"
    with zipfile.ZipFile(evil, "w") as z:
        z.writestr("../../escaped.txt", "x"); z.writestr("ok.txt", "y")
    time.sleep(0.01); os.utime(evil, None)
    H["unzip_latest"]({})
    assert not (tmp / "escaped.txt").exists() and not (tmp.parent / "escaped.txt").exists()
    # duplicates / largest / blank file / note
    for n in ("d1.bin", "d2.bin"):
        (tmp / "dl" / n).write_bytes(b"x" * 5000)
    (tmp / "dl" / "big.bin").write_bytes(b"y" * 90000)
    H["find_duplicates"]({}); assert "duplicates" in out[-1][2]["speak"] and "d1.bin" in out[-1][2]["speak"] or "d2.bin" in out[-1][2]["speak"]
    H["largest_files"]({"n": 1}); assert "big.bin" in out[-1][2]["speak"]
    H["create_blank_text"]({}); assert out[-1][1] and os.path.exists(out[-1][2]["path"])
    H["text_to_file"]({"content": "my thought"}); assert "jarvis_note.txt" in out[-1][2]["speak"]
    H["text_to_file"]({"content": ""}); assert out[-1][1] is False                      # nothing to save -> honest failure
    # temp downloads
    (tmp / "dl" / "x.crdownload").write_text("p"); (tmp / "dl" / "y.tmp").write_text("p")
    H["delete_temp_downloads"]({}); assert "Deleted 2" in out[-1][2]["speak"]
    # screenshots rename
    shots = tmp / "Pictures" / "Screenshots"; shots.mkdir(parents=True); (shots / "Screenshot 1.png").write_bytes(b"png")
    H["recent_screenshots"]({}); assert "Screenshot 1.png" in out[-1][2]["speak"]
    H["rename_latest_screenshot"]({"newname": "daily_report"}); assert (shots / "daily_report.png").exists()
    H["rename_latest_screenshot"]({"newname": ""}); assert out[-1][1] is False
    # workspace path + env files (never reads secrets aloud)
    (tmp / "proj" / ".env").write_text("SECRET=abc")
    le._open_path = lambda p: None
    H["show_env_files"]({}); assert ".env" in out[-1][2]["speak"] and "abc" not in out[-1][2]["speak"]
    H["workspace_path"]({}); assert str(tmp / "proj") in out[-1][2]["speak"]


def test_laptop_port_check_and_unsafe_app_names():
    import tempfile, pathlib
    tmp = pathlib.Path(tempfile.mkdtemp())
    le, H, ctx, out = _laptop(tmp)
    s = socket.socket(); s.bind(("127.0.0.1", 0)); s.listen(1); port = s.getsockname()[1]
    H["check_port"]({"port": port}); assert out[-1][2]["listening"] is True and "listening" in out[-1][2]["speak"]
    s.close()
    H["check_port"]({"port": port}); assert out[-1][2]["listening"] is False
    ok, _ = le.launch_app("notepad & del /q C:\\*")
    assert ok is False                                      # shell metacharacters are refused
    H["open_app_laptop"]({"app_name": "x; rm -rf /"}); assert out[-1][1] is False


def test_laptop_docker_reports_real_output():
    import tempfile, pathlib
    tmp = pathlib.Path(tempfile.mkdtemp())
    le, H, ctx, out = _laptop(tmp)
    canned = {}
    def fake_run(cmd, timeout=30, shell=False, cwd=None):
        if "{{.Names}}" in cmd:                                   # names-only listing used to find a container
            return canned.get("names", (127, "command not found"))
        return canned.get(" ".join(cmd[:3]), (127, "command not found"))
    le._run = fake_run
    H["docker_status"]({}); assert "isn't running or isn't installed" in out[-1][2]["speak"]       # docker missing -> says so
    canned["docker ps --format"] = (0, "web|Up 2 hours\nredis|Up 5 minutes")
    H["docker_status"]({}); sp = out[-1][2]["speak"]; assert "2 containers running" in sp and "redis is up 5 minutes" in sp
    canned["docker ps --format"] = (0, "")
    H["docker_status"]({}); assert "No containers are running" in out[-1][2]["speak"]
    canned["docker ps -a"] = (0, "my-mysql-db|Up 1 hour")
    canned["names"] = (0, "my-mysql-db")
    H["docker_container_status"]({"name": "mysql"}); assert "my-mysql-db is running" in out[-1][2]["speak"]
    H["docker_container_status"]({"name": "mongo"}); assert out[-1][1] is False                         # not found -> honest
    canned["docker image prune"] = (0, "Total reclaimed space: 1.2GB")
    H["docker_prune_images"]({}); assert "1.2GB" in out[-1][2]["speak"]


def test_laptop_actions_report_failures_not_silence():
    import tempfile, pathlib
    tmp = pathlib.Path(tempfile.mkdtemp())
    le, H, ctx, out = _laptop(tmp)
    H["zip_folder"]({"folder": "nonexistent"}); assert out[-1][1] is False and "couldn't find" in out[-1][2]["speak"]
    H["unzip_latest"]({}); assert out[-1][1] is False
    H["open_docs"]({"framework": "nope"}); assert out[-1][1] is False
    H["kill_frozen_process"]({}); assert out[-1][1] is False and "Windows" in out[-1][2]["speak"]       # honest on Linux
    H["laptop_lock_state"]({}); assert out[-1][1] is False
