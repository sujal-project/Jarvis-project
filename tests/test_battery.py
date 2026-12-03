"""'How much battery does my laptop have?' went to the PHONE (only a phone battery command existed). Now each device has its own,
and the device is chosen by the words in the sentence first, then by the device you are speaking on."""
import os
import pathlib
import sys
import tempfile
import types

import conftest
import router


def _go(text, source="laptop"):
    r = router.route(text, source)
    return r.intent if r else None


def test_battery_goes_to_the_device_named_or_else_the_device_you_speak_on(app_module):
    # the exact sentences from the owner's test
    assert _go("how much battery does my laptop have?") == "laptop_battery"
    assert _go("how much battery my laptop does have right now?") == "laptop_battery"
    assert _go("is my laptop charging") == "laptop_battery"
    assert _go("what is my phone battery", "laptop") == "get_battery"           # named phone wins even when speaking on the laptop
    assert _go("how much battery does my phone have", "laptop") == "get_battery"
    assert _go("is my phone charging", "phone") == "get_battery"
    # nothing named: the device you are speaking on
    assert _go("how much battery is left", "laptop") == "laptop_battery"
    assert _go("how much battery is left", "phone") == "get_battery"
    assert _go("what's the battery level", "phone_background") == "get_battery"
    # the two battery commands that were already specific are untouched
    assert _go("tell me when the battery is full", "phone") == "battery_full_alert_on"
    assert _go("let me know when my battery is full", "phone") == "battery_full_alert_on"
    assert _go("alert me when the battery is full", "phone") == "battery_full_alert_on"
    assert _go("how full is the battery", "phone") == "get_battery"                   # a question, not an alert request
    assert _go("how much charge did the battery gain over the last hour", "phone") == "battery_history"


def _fake_psutil(percent, plugged, secsleft):
    return types.SimpleNamespace(sensors_battery=lambda: None if percent is None else
                                 types.SimpleNamespace(percent=percent, power_plugged=plugged, secsleft=secsleft))


def _run_battery(psutil_module):
    sys.path.insert(0, os.path.join(conftest.ROOT, "laptop-agent"))
    import laptop_extras as le
    out = []
    ctx = types.SimpleNamespace(result=lambda action, ok, **kw: out.append((action, ok, kw)),
                                sio=types.SimpleNamespace(emit=lambda *a, **k: out.append(a)),
                                PROJECT_DIR=tempfile.mkdtemp(), DOWNLOADS_DIR=tempfile.mkdtemp(), BRAIN_URL="https://x", SECRET="s")
    handlers = le.build(ctx)
    old = sys.modules.get("psutil")
    sys.modules["psutil"] = psutil_module
    try:
        handlers["laptop_battery"]({})
    finally:
        if old is None:
            sys.modules.pop("psutil", None)
        else:
            sys.modules["psutil"] = old
    return [o for o in out if isinstance(o, tuple) and o and o[0] == "laptop_battery"][-1]


def test_laptop_battery_reports_percent_charging_and_time_left():
    ok = _run_battery(_fake_psutil(64, False, 2 * 3600 + 5 * 60))
    assert ok[1] and "64 percent" in ok[2]["speak"] and "2 hours 5 minutes" in ok[2]["speak"]
    ok = _run_battery(_fake_psutil(40, True, -2))
    assert ok[1] and "40 percent and charging" in ok[2]["speak"]
    ok = _run_battery(_fake_psutil(100, True, -2))
    assert ok[1] and "full" in ok[2]["speak"] and "plugged in" in ok[2]["speak"]
    ok = _run_battery(_fake_psutil(30, False, -1))                 # time left unknown: just the percentage
    assert ok[1] and "30 percent" in ok[2]["speak"] and "left" not in ok[2]["speak"]
    ok = _run_battery(_fake_psutil(55, False, 25 * 60))
    assert ok[1] and "about 25 minutes left" in ok[2]["speak"]


def test_a_desktop_without_a_battery_says_so():
    ok = _run_battery(_fake_psutil(None, None, None))
    assert not ok[1] and "doesn't report a battery" in ok[2]["speak"]


def test_screenshots_need_pillow_and_the_setup_checks_for_it():
    root = conftest.ROOT
    for name in ("requirements.txt", "requirements-newpython.txt"):
        assert "pillow" in pathlib.Path(root, "laptop-agent", name).read_text().lower(), name
    assert '"PIL": "PIL"' in pathlib.Path(root, "laptop-agent", "setup_report.py").read_text()
    assert '"psutil", "PIL")' in pathlib.Path(root, "cloud-server", "device_setup.py").read_text()


def test_sleep_answers_before_the_laptop_goes_to_sleep():
    src = open(os.path.join(conftest.ROOT, "laptop-agent", "agent.py"), encoding="utf-8").read()
    body = src.split("def h_sleep_agent(data):")[1].split("\ndef ")[0]
    assert body.index('_result("sleep_agent"') < body.index("subprocess.Popen(cmd)")      # reply first, sleep after
    assert "threading.Timer(2.0" in body
