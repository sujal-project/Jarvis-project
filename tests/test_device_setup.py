"""Easy setup on any phone / laptop: the setup check (what works here, what to do about the rest), the phone Setup screen,
and the one-command laptop installer for Windows, macOS and Linux."""
import os
import sys
import tempfile
from unittest import mock

import device_setup
import router
from test_locked_phone import _setup, _post

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "laptop-agent"))
import jarvis_setup as js          # noqa: E402
import setup_report                # noqa: E402

H = {"X-Brain-Secret": os.environ["BRAIN_SHARED_SECRET"]}


def _phone(**over):
    base = {"sdk": 34, "release": "14", "manufacturer": "samsung", "model": "SM-S911B",
            "permissions": {k: True for k in ("record_audio", "post_notifications", "location", "camera", "contacts", "sms", "call_log", "phone_state")},
            "special": {k: True for k in ("dnd", "write_settings", "overlay", "battery_exempt", "device_admin", "notification_listener", "all_files")},
            "speech": {"google_recognizer": True, "vosk_model": True}, "paired": True, "device_name": "Vivo phone"}
    for k, v in over.items():
        if isinstance(v, dict) and isinstance(base.get(k), dict):
            base[k] = {**base[k], **v}
        else:
            base[k] = v
    return base


def _laptop(**over):
    base = {"os": "Windows", "os_release": "11", "python": "3.11.4", "machine": "AMD64", "session": "", "is_root": False, "mic": True, "display": True,
            "paired": True, "device_name": "Office laptop",
            "tools": {k: True for k in ("docker", "code", "git", "npm", "ffmpeg", "amixer", "loginctl", "systemctl", "osascript")},
            "libs": {k: True for k in setup_report.LIBS}}
    for k, v in over.items():
        if isinstance(v, dict) and isinstance(base.get(k), dict):
            base[k] = {**base[k], **v}
        else:
            base[k] = v
    return base


def _by(result):
    return {a["key"]: a for a in result["areas"]}


# ------------------------------------------------------------------------------------------ phone evaluation
def test_a_fully_set_up_phone_is_all_ready(app_module):
    r = device_setup.evaluate("phone", _phone())
    assert r["needs"] == [] and r["ready"] == r["total"] == 13
    assert "is ready: all 13 areas work" in r["summary"] and "Samsung SM-S911B (Android 14)" in r["summary"]


def test_a_fresh_phone_lists_what_to_switch_on_most_important_first(app_module):
    fresh = _phone(manufacturer="vivo", permissions={k: False for k in ("record_audio", "post_notifications", "location", "camera", "contacts", "sms", "call_log", "phone_state")},
                   special={k: False for k in ("dnd", "write_settings", "overlay", "battery_exempt", "device_admin", "notification_listener", "all_files")})
    r = device_setup.evaluate("phone", fresh)
    a = _by(r)
    assert a["microphone"]["status"] == "needs_setup" and a["microphone"]["fix_key"] == "permissions"
    assert a["always_listening"]["status"] == "needs_setup" and "Auto-start" in a["always_listening"]["fix"] and "Vivo" in a["always_listening"]["fix"]
    assert a["dnd"]["fix_key"] == "dnd" and a["write_settings"]["fix_key"] == "write_settings" and a["device_admin"]["fix_key"] == "device_admin"
    assert a["overlay"]["optional"] and a["all_files"]["optional"] and a["messages"]["optional"]
    first_three = [x for x in r["summary"].split("Needs attention: ")[1].split("; ")][:3]
    assert "microphone" in first_three[0].lower() and not any("Files" in x or "notifications aloud" in x for x in first_three)    # optional ones are not read out first
    assert r["ready"] < r["total"] and "more" in r["summary"]


def test_phone_limits_are_explained_not_hidden(app_module):
    a = _by(device_setup.evaluate("phone", _phone(speech={"vosk_model": False})))
    assert a["always_listening"]["status"] == "limited" and "wait for the beep" in a["always_listening"]["detail"] and "lab mode" in a["always_listening"]["detail"]
    a = _by(device_setup.evaluate("phone", _phone(speech={"vosk_model": False, "google_recognizer": False})))
    assert a["always_listening"]["status"] == "needs_setup" and "no speech service" in a["always_listening"]["detail"]
    a = _by(device_setup.evaluate("phone", _phone(sdk=28, release="9")))
    assert a["screenshots"]["status"] == "limited" and "Android 10" in a["screenshots"]["detail"]
    a = _by(device_setup.evaluate("phone", _phone(permissions={"post_notifications": False})))
    assert a["always_listening"]["status"] == "needs_setup" and "Notifications" in a["always_listening"]["fix"]
    a = _by(device_setup.evaluate("phone", _phone(sdk=30, release="11", permissions={"post_notifications": False})))
    assert a["always_listening"]["status"] == "ready"                     # Android 11 does not need the notification permission


# ------------------------------------------------------------------------------------------ laptop evaluation
def test_windows_is_fully_supported_and_mac_and_linux_say_exactly_what_is_not(app_module):
    win = device_setup.evaluate("laptop", _laptop())
    assert win["needs"] == [] and "Windows" in win["summary"] and _by(win)["windows_only"]["status"] == "ready"
    mac = device_setup.evaluate("laptop", _laptop(os="Darwin"))
    a = _by(mac)
    assert a["windows_only"]["status"] == "unavailable" and "emptying the recycle bin" in a["windows_only"]["detail"] and "macOS" in mac["summary"]
    assert a["hotkey"]["status"] == "limited" and "Input Monitoring" in a["hotkey"]["detail"] and "Screen Recording" in a["core"]["detail"]
    assert a["volume"]["status"] == "ready"                                # osascript is built into macOS
    lin = device_setup.evaluate("laptop", _laptop(os="Linux", session="wayland"))
    a = _by(lin)
    assert a["core"]["status"] == "limited" and "Wayland" in a["core"]["detail"] and "Xorg" in a["core"]["fix"]
    assert a["hotkey"]["status"] == "limited" and "administrator" in a["hotkey"]["detail"]


def test_missing_tools_and_libraries_come_with_the_exact_fix(app_module):
    lin = device_setup.evaluate("laptop", _laptop(os="Linux", libs={"sounddevice": False}, tools={"docker": False, "code": False, "amixer": False}))
    a = _by(lin)
    assert a["wake_word"]["status"] == "needs_setup" and "libportaudio2" in a["wake_word"]["fix"]
    assert a["docker"]["status"] == "needs_setup" and "Docker Engine" in a["docker"]["fix"]
    assert a["dev"]["status"] == "needs_setup" and "VS Code" in a["dev"]["detail"] and "Install code command" in a["dev"]["fix"]
    assert a["volume"]["status"] == "needs_setup" and "alsa-utils" in a["volume"]["fix"]
    mac = _by(device_setup.evaluate("laptop", _laptop(os="Darwin", libs={"sounddevice": False})))
    assert "brew install portaudio" in mac["wake_word"]["fix"]
    nomic = _by(device_setup.evaluate("laptop", _laptop(mic=False)))
    assert nomic["wake_word"]["status"] == "needs_setup" and "microphone" in nomic["wake_word"]["detail"].lower()
    nodisplay = _by(device_setup.evaluate("laptop", _laptop(os="Linux", display=False)))
    assert nodisplay["core"]["status"] == "needs_setup" and "SSH" in nodisplay["core"]["fix"]
    win_no_audio = _by(device_setup.evaluate("laptop", _laptop(libs={"pycaw": False})))
    assert win_no_audio["volume"]["status"] == "needs_setup"


def test_bad_input_is_handled(app_module):
    try:
        device_setup.evaluate("tablet", {})
        raise AssertionError("should have raised")
    except ValueError:
        pass
    assert device_setup.evaluate("phone", {})["needs"]                     # an empty report just means "nothing is switched on yet"
    assert "unknown system" in device_setup.evaluate("laptop", {})["summary"]


# ------------------------------------------------------------------------------------------ server endpoint + voice answer
def test_setup_report_endpoint(app_module):
    app = app_module
    _setup(app)
    c = app.app.test_client()
    assert c.post("/setup/report", json={"platform": "phone", "report": _phone()}).status_code == 401
    assert c.post("/setup/report", json={"platform": "toaster", "report": {}}, headers=H).status_code == 400
    assert c.post("/setup/report", json={"platform": "phone"}, headers=H).status_code == 400
    r = c.post("/setup/report", json={"platform": "phone", "report": _phone(special={"dnd": False})}, headers=H)
    body = r.get_json()
    assert r.status_code == 200 and "dnd" in body["needs"] and body["areas"][0]["key"] == "microphone" and "Do Not Disturb" in body["summary"]
    assert c.post("/setup/report", json={"platform": "laptop", "report": _laptop(os="Darwin")}, headers=H).get_json()["kind"] == "laptop"


def test_the_brain_reads_the_report_back_in_plain_words(app_module):
    app = app_module
    phone = app._compose_device_reply("setup_check_phone", "check my setup", "phone", {"ok": True, "report": _phone(special={"dnd": False})}, {}, False, "phone")
    assert "Do Not Disturb" in phone and "Setup screen" in phone
    laptop = app._compose_device_reply("setup_check_laptop", "check my setup", "laptop", {"ok": True, "report": _laptop(os="Darwin")}, {}, False, "laptop")
    assert "macOS" in laptop and "jarvis_setup.py --check" in laptop


def test_voice_phrases_for_setup(app_module):
    def go(text, src="phone"):
        r = router.route(text, src)
        return r.intent if r else None
    assert go("check my setup", "phone") == "setup_check_phone" and go("check my setup", "laptop") == "setup_check_laptop"
    assert go("what can you do on this phone") == "setup_check_phone" and go("what can you do on my laptop") == "setup_check_laptop"
    assert go("is this laptop ready") == "setup_check_laptop" and go("run the setup check") == "setup_check_phone"
    assert go("set up this phone", "laptop") == "open_setup_wizard" and go("open the setup wizard") == "open_setup_wizard"
    assert go("set up this laptop", "laptop") == "setup_check_laptop"
    assert go("set up a meeting") != "setup_check_phone"


# ------------------------------------------------------------------------------------------ phone app wiring
def test_the_phone_setup_screen_is_wired_up(app_module):
    import conftest
    src = os.path.join(ROOT, "mobile-app", "src")
    wiz = open(os.path.join(src, "SetupWizard.tsx")).read()
    for needle in ("/setup/report", "JarvisSetup.getStatus", "JarvisSetup.open", "AppState.addEventListener", "SETUP_DONE_FILE", "requestMultiple", "Check again", "enroll my voice"):
        assert needle in wiz, needle
    app_tsx = open(os.path.join(src, "App.tsx")).read()
    assert "SetupWizard" in app_tsx and "jarvis_open_setup" in app_tsx and "RNFS.exists(SETUP_DONE_FILE)" in app_tsx and "Set up this phone" in app_tsx
    assert app_tsx.count("import RNFS") == 1                                # the original upload imported it twice, which stops the app from building
    extras = open(os.path.join(src, "PhoneExtras.ts")).read()
    assert "case 'setup_check_phone'" in extras and "case 'open_setup_wizard'" in extras and "JarvisSetup" in extras
    assert "'open_setup_wizard'" in extras.split("NEEDS_UNLOCK")[1].split("]);")[0]
    from intents import REGISTRY
    phone = conftest.phone_actions()
    assert REGISTRY["setup_check_phone"]["room"] == "phone" and "setup_check_phone" in phone and "open_setup_wizard" in phone
    assert REGISTRY["setup_check_laptop"]["room"] == "laptop" and "setup_check_laptop" in conftest.agent_handlers()
    kt = open(os.path.join(ROOT, "mobile-app", "android-native", "SetupModule.kt")).read()
    for needle in ('"JarvisSetup"', "fun getStatus", "fun open(", "isNotificationPolicyAccessGranted", "canWrite", "canDrawOverlays", "isIgnoringBatteryOptimizations",
                   "isAdminActive", "ACTION_MANAGE_ALL_FILES" if False else "ACTION_MANAGE_APP_ALL_FILES_ACCESS_PERMISSION", "autoStartPages"):
        assert needle in kt, needle
    assert kt.count("{") == kt.count("}")
    assert "SetupModule(reactContext)" in open(os.path.join(ROOT, "mobile-app", "android-native", "JarvisPackage.kt")).read()


# ------------------------------------------------------------------------------------------ laptop report + installer
def test_the_laptop_report_describes_this_machine(app_module):
    r = setup_report.collect_setup_report()
    assert r["os"] in ("Windows", "Darwin", "Linux") and set(r["libs"]) == set(setup_report.LIBS) and set(setup_report.TOOLS) == set(r["tools"])
    assert isinstance(r["is_root"], bool) and r["mic"] in (True, False, None)
    import json
    json.dumps(r)                                                         # it must be sendable as JSON
    assert setup_report._has("definitely_not_a_real_module_xyz") is False


def test_installer_helpers(app_module):
    assert js.python_ok((3, 9, 0)) and js.python_ok((3, 12, 1)) and not js.python_ok((3, 8, 18))
    assert js.normalise_url("jarvis.example.com/") == "https://jarvis.example.com" and js.normalise_url(" http://10.0.0.5:8000/ ") == "http://10.0.0.5:8000" and js.normalise_url("") == ""
    lines = js.requirement_lines()
    assert any(l.startswith("requests") for l in lines) and any("sys_platform" in l for l in lines)         # the Windows-only libraries carry their marker
    with mock.patch.object(js, "SYSTEM", "Windows"):
        assert js.venv_python().endswith(os.path.join(".venv", "Scripts", "python.exe"))
    with mock.patch.object(js, "SYSTEM", "Linux"):
        assert js.venv_python().endswith(os.path.join(".venv", "bin", "python"))


def test_installer_keeps_your_env_file_and_hides_the_secret(app_module):
    d = tempfile.mkdtemp()
    p = os.path.join(d, ".env")
    open(p, "w").write("# my notes\nBRAIN_URL=http://old\nOTHER=keep-me\n")
    js.write_env(p, {"BRAIN_URL": "https://new", "BRAIN_SHARED_SECRET": "s3cret"})
    text = open(p).read()
    assert "# my notes" in text and "OTHER=keep-me" in text and "BRAIN_URL=https://new" in text and "BRAIN_SHARED_SECRET=s3cret" in text and "http://old" not in text
    assert js.read_env(p)["BRAIN_SHARED_SECRET"] == "s3cret"
    if os.name != "nt":
        assert oct(os.stat(p).st_mode & 0o777) == "0o600"                 # only you can read the secret


def test_installer_tests_the_server_and_explains_each_failure(app_module):
    answers = iter([(0, None)])
    with mock.patch.object(js, "http_json", lambda *a, **k: (0, None)):
        ok, msg = js.test_server("https://x", "s")
        assert not ok and "Couldn't reach" in msg
    seq = {"https://x/healthz": (200, {}), "https://x/setup/report": (401, None)}
    with mock.patch.object(js, "http_json", lambda url, *a, **k: seq[url]):
        ok, msg = js.test_server("https://x", "bad")
        assert not ok and "did not accept that secret" in msg
    seq["https://x/setup/report"] = (404, None)
    with mock.patch.object(js, "http_json", lambda url, *a, **k: seq[url]):
        assert "old version" in js.test_server("https://x", "s")[1]
    seq["https://x/healthz"] = (500, None)
    with mock.patch.object(js, "http_json", lambda url, *a, **k: seq[url]):
        assert "does not look like your Jarvis server" in js.test_server("https://x", "s")[1]
    seq.update({"https://x/healthz": (200, {}), "https://x/setup/report": (200, {})})
    with mock.patch.object(js, "http_json", lambda url, *a, **k: seq[url]):
        assert js.test_server("https://x", "s") == (True, "Connected, and the secret is accepted.")


def test_start_at_login_is_planned_correctly_for_each_system(app_module):
    win = js.autostart_plan("Windows", r"C:\J\.venv\Scripts\python.exe", r"C:\J", r"C:\Users\me")
    assert len(win["files"]) == 3 and all(path.endswith(".cmd") for path, _ in win["files"])
    assert "pythonw.exe" in win["files"][0][1] and "cd /d" in win["files"][0][1]                       # no console window, right folder
    create = [c for c in win["commands"] if c[1] == "/Create"]
    assert len(create) == 3 and all("ONLOGON" in c and "LIMITED" in c for c in create) and any(c[1] == "/Run" for c in win["commands"])
    assert {c[4] for c in win["undo_commands"]} == {"Jarvis Agent", "Jarvis Wake Listener", "Jarvis Hotkey Listener"}

    mac = js.autostart_plan("Darwin", "/Users/me/J/.venv/bin/python", "/Users/me/J", "/Users/me")
    assert len(mac["files"]) == 2 and all("/Library/LaunchAgents/com.jarvis." in path for path, _ in mac["files"])     # no hotkey listener on a Mac (needs a special permission)
    assert "<key>KeepAlive</key><true/>" in mac["files"][0][1] and "WorkingDirectory" in mac["files"][0][1] and mac["commands"][0][:3] == ["launchctl", "load", "-w"]
    assert "Microphone, Accessibility and Screen Recording" in mac["note"]

    lin = js.autostart_plan("Linux", "/home/me/J/.venv/bin/python", "/home/me/J", "/home/me")
    assert len(lin["files"]) == 2 and all("/.config/systemd/user/jarvis-" in path for path, _ in lin["files"])         # no hotkey listener on Linux (needs root)
    unit = lin["files"][0][1]
    assert "ExecStart=/home/me/J/.venv/bin/python agent.py" in unit and "EnvironmentFile=/home/me/J/.env" in unit and "Restart=always" in unit and "WantedBy=default.target" in unit
    assert ["systemctl", "--user", "daemon-reload"] in lin["commands"] and "enable-linger" in lin["note"]


def test_installing_and_removing_start_at_login_really_writes_and_deletes_files(app_module):
    home = tempfile.mkdtemp()
    plan = js.autostart_plan("Linux", "/p/python", "/p", home)
    ran = []
    with mock.patch.object(js, "run", lambda cmd, dry=False, quiet=False: (ran.append(cmd), (True, ""))[1]):
        assert js.apply_plan(plan, dry=False)
        for path, content in plan["files"]:
            assert open(path).read() == content
        assert js.apply_plan(plan, dry=False, undo=True)
        assert not any(os.path.exists(p) for p in plan["undo_files"])
    assert ["systemctl", "--user", "enable", "--now", "jarvis-agent.service"] in ran and ["systemctl", "--user", "disable", "--now", "jarvis-agent.service"] in ran
    ran.clear()
    with mock.patch.object(js, "run", lambda cmd, dry=False, quiet=False: (ran.append(cmd), (True, ""))[1]):
        js.apply_plan(js.autostart_plan("Linux", "/p/python", "/p", tempfile.mkdtemp()), dry=True)
    assert all(not os.path.exists(path) for path, _ in plan["files"])      # a dry run changes nothing


def test_dry_run_and_uninstall_run_end_to_end_without_touching_anything(app_module):
    before = set(os.listdir(os.path.join(ROOT, "laptop-agent")))
    assert js.main(["--dry-run", "--yes", "--no-venv"]) == 0
    assert js.main(["--uninstall", "--dry-run"]) == 0
    assert set(os.listdir(os.path.join(ROOT, "laptop-agent"))) == before    # no .venv, no .env, no files
