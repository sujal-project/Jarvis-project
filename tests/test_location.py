"""'Where am I?' answers for the device you are speaking on; naming a device ('where is my laptop') wins.
Before this, 'where am I' and every laptop-location phrase went to nothing, and only the phone had a location command."""
import os
import sys
import types

import conftest
import integrations
import local_handlers
import router
import security


def _go(text, source="laptop"):
    r = router.route(text, source)
    return r.intent if r else None


def test_where_am_i_follows_the_device_you_speak_on():
    for phrase in ("where am i", "where am i right now", "what is my current location", "what's my location",
                   "where are we", "what city am i in", "tell me my current location", "where exactly am i"):
        assert _go(phrase, "laptop") == "laptop_where", phrase
        assert _go(phrase, "phone") == "phone_where", phrase
        assert _go(phrase, "phone_background") == "phone_where", phrase
        assert _go(phrase, "laptop_hotkey") == "laptop_where", phrase


def test_naming_a_device_wins_over_the_device_you_speak_on():
    for phrase in ("where is my laptop", "where is my laptop right now", "my laptop location", "what is my laptop's location",
                   "location of my laptop", "locate my laptop", "find my lost laptop", "where's my computer"):
        assert _go(phrase, "phone") == "laptop_where", phrase
        assert _go(phrase, "laptop") == "laptop_where", phrase
    for phrase in ("where is my phone", "what is my phone location", "where is my mobile"):
        assert _go(phrase, "laptop") == "phone_where", phrase
        assert _go(phrase, "phone") == "phone_where", phrase


def test_other_questions_are_not_hijacked():
    assert _go("what is the weather at my current location", "laptop") == "check_weather"
    assert _go("where is my project folder on my laptop", "laptop") != "laptop_where"
    assert _go("how much battery does my laptop have", "laptop") == "laptop_battery"
    assert _go("where is my phone", "laptop") == "phone_where"           # the old command still works


class _Ctx:
    def __init__(self, result):
        self.result, self.calls = result, []

    def call_device(self, room, action, text, params, timeout=0):
        self.calls.append((room, action))
        return self.result


def _where(result, geocode="Panvel, Raigad, Maharashtra"):
    old = integrations.reverse_geocode
    integrations.reverse_geocode = lambda lat, lon: geocode
    try:
        ctx = _Ctx(result)
        return local_handlers.h_laptop_where(ctx, "where is my laptop", {}, "laptop"), ctx
    finally:
        integrations.reverse_geocode = old


def test_a_precise_laptop_fix_is_spoken_as_exact():
    said, ctx = _where({"ok": True, "lat": 18.9012, "lon": 73.1234, "method": "windows", "accuracy": 35})
    assert ctx.calls == [("laptop", "laptop_location")]
    assert "right now near Panvel" in said and "18.9012" in said and "estimate" not in said


def test_an_internet_based_fix_says_it_is_only_an_estimate():
    said, _ = _where({"ok": True, "lat": 19.07, "lon": 72.87, "method": "ip", "place": "Mumbai, Maharashtra, India"})
    assert "appears to be in Mumbai" in said and "only an estimate" in said and "Windows location" in said
    said, _ = _where({"ok": True, "lat": 19.07, "lon": 72.87, "method": "ip"}, geocode="Mumbai")
    assert "Mumbai" in said and "estimate" in said


def test_a_laptop_that_does_not_answer_gets_an_honest_message():
    assert "didn't answer" in _where(None)[0]
    assert "isn't connected" in _where({"ok": False, "offline": True, "error": "That device isn't connected, sir."})[0]
    assert "couldn't work out" in _where({"ok": False, "error": "I couldn't work out where this laptop is, sir."})[0]


def test_guests_can_never_ask_where_your_devices_are():
    for intent in ("phone_where", "laptop_where", "laptop_location", "get_location"):
        assert intent in security.GUEST_FORBIDDEN_INTENTS, intent


# ---------------------------------------------------------------- the laptop side
def _agent():
    sys.path.insert(0, os.path.join(conftest.ROOT, "laptop-agent"))
    import laptop_extras as le
    out = []
    ctx = types.SimpleNamespace(result=lambda action, ok, **kw: out.append((action, ok, kw)),
                                sio=types.SimpleNamespace(emit=lambda *a, **k: out.append(a)),
                                PROJECT_DIR="", DOWNLOADS_DIR="", BRAIN_URL="https://x", SECRET="s")
    return le, le.build(ctx), out


def _result(out):
    return [o for o in out if isinstance(o, tuple) and o and o[0] == "laptop_location"][-1]


def test_the_laptop_prefers_windows_location_then_falls_back_to_its_internet_address():
    le, handlers, out = _agent()
    old = (le._windows_location, le._ip_location)
    try:
        le._windows_location = lambda: (18.9012, 73.1234, 35.0)
        le._ip_location = lambda: (_ for _ in ()).throw(AssertionError("must not be asked when Windows has a fix"))
        handlers["laptop_location"]({})
        a = _result(out)
        assert a[1] and a[2]["method"] == "windows" and a[2]["lat"] == 18.9012 and a[2]["accuracy"] == 35.0
        le._windows_location = lambda: None
        le._ip_location = lambda: {"lat": 19.07, "lon": 72.87, "place": "Mumbai, Maharashtra, India"}
        handlers["laptop_location"]({})
        a = _result(out)
        assert a[1] and a[2]["method"] == "ip" and a[2]["place"].startswith("Mumbai")
        le._ip_location = lambda: None
        handlers["laptop_location"]({})
        a = _result(out)
        assert not a[1] and "couldn't work out" in a[2]["speak"]
    finally:
        le._windows_location, le._ip_location = old


def test_windows_location_output_is_parsed_safely():
    le, _, _ = _agent()
    old_run, old_win = le.subprocess.run, le.IS_WIN
    try:
        le.IS_WIN = True
        for stdout, expected in (("18.9012,73.1234,35\n", (18.9012, 73.1234, 35.0)), ("none\n", None), ("NaN,NaN,NaN\n", None),
                                 ("", None), ("garbage text\n", None)):
            le.subprocess.run = lambda *a, _o=stdout, **k: types.SimpleNamespace(stdout=_o)
            assert le._windows_location() == expected, stdout
        le.subprocess.run = lambda *a, **k: (_ for _ in ()).throw(OSError("powershell missing"))
        assert le._windows_location() is None
        le.IS_WIN = False
        assert le._windows_location() is None                       # not Windows: skip straight to the internet lookup
    finally:
        le.subprocess.run, le.IS_WIN = old_run, old_win


def test_the_internet_lookup_is_parsed_and_never_crashes():
    le, _, _ = _agent()
    old = sys.modules.get("requests")
    try:
        sys.modules["requests"] = types.SimpleNamespace(get=lambda *a, **k: types.SimpleNamespace(json=lambda: {
            "success": True, "latitude": 19.07, "longitude": 72.87, "city": "Mumbai", "region": "Maharashtra", "country": "India"}))
        assert le._ip_location() == {"lat": 19.07, "lon": 72.87, "place": "Mumbai, Maharashtra, India"}
        sys.modules["requests"] = types.SimpleNamespace(get=lambda *a, **k: types.SimpleNamespace(json=lambda: {"success": False}))
        assert le._ip_location() is None
        sys.modules["requests"] = types.SimpleNamespace(get=lambda *a, **k: (_ for _ in ()).throw(OSError("offline")))
        assert le._ip_location() is None
    finally:
        if old is None:
            sys.modules.pop("requests", None)
        else:
            sys.modules["requests"] = old


# ---------------------------------------------------------------- the whole chain, through the real /command route
def test_end_to_end_each_device_answers_with_its_own_location(app_module):
    """A voice-verified owner (location is a private command): 'where am I' -> the device spoken on, a named device wins."""
    from test_locked_phone import _post, _setup, _voice
    app = app_module
    _setup(app)
    calls = []

    def locating(room, intent, text, params=None, timeout=10, origin="laptop", action=None):
        name = action or intent
        calls.append((room, name))
        if name == "laptop_location":
            return {"ok": True, "lat": 18.9012, "lon": 73.1234, "method": "windows", "accuracy": 35}
        if name == "get_location":
            return {"ok": True, "lat": 19.0001, "lon": 72.9999}
        return {"ok": True, "speak": "ok"}
    app.call_device = locating
    app._challenge_manager = security.ChallengeManager()
    old_geo = integrations.reverse_geocode
    integrations.reverse_geocode = lambda lat, lon: f"place@{lat:.2f},{lon:.2f}"
    try:
        cases = [
            ("laptop", "where am i", ("laptop", "laptop_location"), "Your laptop is right now near place@18.90,73.12"),
            ("phone", "where am i", ("phone", "get_location"), "Your phone is right now near place@19.00,73.00"),
            ("laptop", "where is my phone", ("phone", "get_location"), "Your phone is right now near place@19.00,73.00"),
            ("phone", "where is my laptop", ("laptop", "laptop_location"), "Your laptop is right now near place@18.90,73.12"),
        ]
        for spoken_on, text, expected_call, expected_reply in cases:
            calls.clear()
            _voice(app, "owner", text)
            reply = _post(app, {"text": text, "source": spoken_on, "audio_base64": "AAAA"}).get_json()["reply"]
            assert expected_call in calls and len(calls) == 1, (spoken_on, text, calls)
            assert expected_reply in reply, (spoken_on, text, reply)
    finally:
        integrations.reverse_geocode = old_geo


def test_end_to_end_a_text_only_request_cannot_get_the_location(app_module):
    """No voice proof = no location. This is the 'That needs voice verification' answer the first version of this test hit."""
    app = app_module
    from test_locked_phone import _setup
    _setup(app)
    calls = []
    app.call_device = lambda room, intent, *a, **k: calls.append((room, intent)) or {"ok": True, "lat": 1.0, "lon": 2.0}
    r = app.app.test_client().post("/command", json={"text": "where am i", "source": "laptop"},
                                   headers={"X-Brain-Secret": os.environ["BRAIN_SHARED_SECRET"]})
    assert "needs voice verification" in r.get_json()["reply"] and calls == []
