"""Locked-phone behaviour: ask to unlock then run, deferred display, and the spoken voice check."""
import os
import re
import time
import types

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SECRET = os.environ["BRAIN_SHARED_SECRET"]


def _setup(app):
    from test_commands import _install_fakes
    _install_fakes(app)
    app.connected_devices.clear()
    app.connected_devices.update({"sid-p": "phone", "sid-l": "laptop"})
    app._unlock_queue.clear()
    app._phone_locked = None
    spoken = []
    app.speak_to = lambda room, text: spoken.append((room, text))
    return spoken


def _wait(cond, secs=4.0):
    end = time.time() + secs
    while time.time() < end:
        if cond():
            return True
        time.sleep(0.05)
    return cond()


def _phone_event(app, payload):
    old = app.request
    app.request = types.SimpleNamespace(sid="sid-p", headers={}, remote_addr="1.1.1.1")
    try:
        app.on_phone_event(payload)
    finally:
        app.request = old


def _dispatch(app, intent, text, source="laptop"):
    with app.app.test_request_context("/command", method="POST", json={}):
        app.g.ui = None
        return app._dispatch(intent, text, source)


def test_locked_phone_asks_to_unlock_then_does_it(app_module):
    app = app_module
    spoken = _setup(app)
    calls = []

    def fake(room, intent, text, params=None, timeout=10, origin="laptop", action=None):
        calls.append(intent)
        if len(calls) == 1:
            return {"ok": False, "needs_unlock": True, "speak": "Your phone is locked, sir."}
        return {"ok": True, "speak": "Maps is open, sir."}
    app.call_device = fake
    reply = _dispatch(app, "open_maps_search", "open maps for a pharmacy")
    assert "unlock it and I'll do that straight away" in reply
    assert len(app._unlock_queue) == 1                       # held, not dropped
    _phone_event(app, {"type": "unlocked"})                  # the user unlocks the phone
    assert _wait(lambda: spoken), "nothing was spoken after the unlock"
    assert spoken[-1][1] == "Thanks, sir. Maps is open, sir."
    assert calls == ["open_maps_search", "open_maps_search"]  # same request re-sent after the unlock
    assert not app._unlock_queue and app._phone_locked is False


def test_unlock_request_expires_if_you_never_unlock(app_module):
    app = app_module
    spoken = _setup(app)
    app.UNLOCK_WAIT_SECONDS = 0.3
    app.call_device = lambda *a, **k: {"ok": False, "needs_unlock": True}
    _dispatch(app, "open_maps_search", "open maps for a pharmacy")
    assert _wait(lambda: spoken, 3), "no expiry message"
    assert "dropped that request" in spoken[-1][1] and not app._unlock_queue
    app.UNLOCK_WAIT_SECONDS = 180


def test_same_request_twice_keeps_only_one_and_cap_is_three(app_module):
    app = app_module
    _setup(app)
    app.call_device = lambda *a, **k: {"ok": False, "needs_unlock": True}
    for intent in ("open_maps_search", "open_maps_search", "open_app_phone", "dark_mode", "location_settings"):
        _dispatch(app, intent, "x")
    assert len(app._unlock_queue) == 3 and len({q["intent"] for q in app._unlock_queue}) == 3


def test_permission_request_needs_unlock_and_does_not_loop(app_module):
    app = app_module
    spoken = _setup(app)
    app.call_device = lambda *a, **k: {"ok": False, "needs_unlock": True, "permission": True}
    reply = _dispatch(app, "dnd_on", "do not disturb on")
    assert "permission" in reply and "unlocked" in reply
    _phone_event(app, {"type": "unlocked"})
    assert _wait(lambda: spoken)
    assert "opened the permission page" in spoken[-1][1]     # told once; not retried forever
    assert not app._unlock_queue


def test_lock_state_is_tracked_from_phone_events(app_module):
    app = app_module
    _setup(app)
    _phone_event(app, {"type": "locked"}); assert app._phone_locked is True
    _phone_event(app, {"type": "lock_state", "locked": False}); assert app._phone_locked is False
    _phone_event(app, {"type": "battery_report", "percent": 50, "charging": False, "locked": True}); assert app._phone_locked is True


def test_only_screen_opening_actions_need_an_unlocked_phone():
    src = open(os.path.join(ROOT, "mobile-app", "src", "PhoneExtras.ts")).read()
    block = re.search(r"NEEDS_UNLOCK = new Set\(\[(.*?)\]\)", src, re.S).group(1)
    needs = set(re.findall(r"'([a-z_]+)'", block))
    assert {"open_app_phone", "open_maps_search", "open_maps_directions", "search_in_app_phone"} <= needs
    # these must keep working on a locked phone
    for ok_locked in ("get_battery", "ring_phone", "panic_beacon", "get_location", "read_sms", "read_notifications", "missed_calls",
                      "volume_set", "mute_volume", "flashlight_on", "vibrate", "lock_phone", "record_phone_audio", "phone_storage", "check_wifi"):
        assert ok_locked not in needs, ok_locked


# ------------------------------------------------------------------ spoken voice check for the phone's background listener
def _post(app, payload):
    return app.app.test_client().post("/command", json=payload, headers={"X-Brain-Secret": SECRET})


def _voice(app, who="owner", heard=""):
    """Pretend the server heard `heard` and matched the voice to `who` (or to nobody)."""
    import stt
    app._audio_to_wav_tempfile = lambda b64: (open("/tmp/jarvis_test.wav", "wb").write(b"RIFF"), "/tmp/jarvis_test.wav")[1]
    if who == "owner":
        app._identify_from_wav = lambda p: {"role": "owner", "name": None, "allowed_intents": None, "score": 0.95}
    else:
        app._identify_from_wav = lambda p: {"role": None, "name": None, "allowed_intents": None, "score": 0.1}
    stt.transcribe = lambda *a, **k: heard


def test_background_listener_has_no_unchecked_commands_by_default(app_module):
    app = app_module
    import security
    _setup(app)
    app.call_device = lambda *a, **k: {"ok": True, "speak": "SHOULD NOT RUN"}
    assert security.TEXT_ONLY_ALLOWED["phone_background"] == set()
    for text in ("what's the weather", "turn on the bedroom light", "mute my phone", "check my phone battery"):
        r = _post(app, {"text": text, "source": "phone_background"})
        body = r.get_json()
        assert r.status_code == 403 and "hear your voice" in body["reply"], (text, body)
        assert not body.get("await_voice") and "challenge_words" not in body        # no random words for this
        assert "SHOULD NOT RUN" not in r.get_data(as_text=True)


def test_background_command_is_recorded_voice_matched_then_run_without_random_words(app_module):
    app = app_module
    import security
    _setup(app)
    app.call_device = lambda *a, **k: {"ok": True, "speak": "Battery is at 56 percent and charging, sir."}
    app._challenge_manager = security.ChallengeManager()
    _voice(app, "owner", "check my phone battery")
    # the app sends ONLY the recording (no text): the server's own transcript is the command
    r = _post(app, {"text": "", "source": "phone_background", "audio_base64": "AAAA"}).get_json()
    assert "Battery is at 56 percent" in r["reply"] and not r.get("await_voice"), r
    assert app._challenge_manager.pop("phone_background") is None                   # no random words were asked


def test_background_command_from_the_wrong_voice_is_denied(app_module):
    app = app_module
    _setup(app)
    app.call_device = lambda *a, **k: {"ok": True, "speak": "SHOULD NOT RUN"}
    _voice(app, "stranger", "check my phone battery")
    r = _post(app, {"text": "", "source": "phone_background", "audio_base64": "AAAA"})
    assert r.status_code == 403 and "Access denied" in r.get_data(as_text=True)
    assert "SHOULD NOT RUN" not in r.get_data(as_text=True)


def test_only_risky_commands_ask_for_random_words_after_the_voice_matches(app_module):
    app = app_module
    import security
    _setup(app)
    app.call_device = lambda *a, **k: {"ok": True, "speak": "Done for real, sir."}
    for source in ("phone_background", "phone"):
        app._challenge_manager = security.ChallengeManager()
        # ordinary command: voice matches -> runs at once
        _voice(app, "owner", "check my phone battery")
        r = _post(app, {"text": "check my phone battery" if source == "phone" else "", "source": source, "audio_base64": "AAAA"}).get_json()
        assert "please say" not in r["reply"] and "Done for real" in r["reply"], (source, r)
        # risky command: voice matches, then random words are asked before it runs
        for risky in ("shut down my computer", "stop all my docker containers"):
            _voice(app, "owner", risky)
            r = _post(app, {"text": risky if source == "phone" else "", "source": source, "audio_base64": "AAAA"}).get_json()
            assert "please say" in r["reply"] and "Done for real" not in r["reply"], (source, risky, r)
            words = r["reply"].split("please say:")[1].strip(" .").split(", ")
            _voice(app, "owner", " ".join(words))                                  # answer: right voice + right words
            r2 = _post(app, {"text": " ".join(words), "source": source, "audio_base64": "AAAA"}).get_json()
            assert "Done for real" in r2["reply"], (source, risky, r2)


def test_wrong_words_or_wrong_voice_on_the_challenge_are_refused(app_module):
    app = app_module
    import security
    _setup(app)
    app.call_device = lambda *a, **k: {"ok": True, "speak": "SHOULD NOT RUN"}
    app._challenge_manager = security.ChallengeManager()
    _voice(app, "owner", "shut down my computer")
    r = _post(app, {"text": "", "source": "phone_background", "audio_base64": "AAAA"}).get_json()
    words = r["reply"].split("please say:")[1].strip(" .").split(", ")
    _voice(app, "owner", "completely different words")                              # right voice, wrong words
    r = _post(app, {"text": "completely different words", "source": "phone_background", "audio_base64": "AAAA"})
    assert r.status_code == 403 and "security phrase" in r.get_data(as_text=True) and "SHOULD NOT RUN" not in r.get_data(as_text=True)
    _voice(app, "owner", "shut down my computer")
    r = _post(app, {"text": "", "source": "phone_background", "audio_base64": "AAAA"}).get_json()
    words = r["reply"].split("please say:")[1].strip(" .").split(", ")
    _voice(app, "stranger", " ".join(words))                                          # right words, wrong voice
    r = _post(app, {"text": " ".join(words), "source": "phone_background", "audio_base64": "AAAA"})
    assert r.status_code == 403 and "Access denied" in r.get_data(as_text=True)


def test_phone_text_only_requests_are_refused_and_the_owner_can_opt_in_harmless_ones(app_module):
    app = app_module
    import security
    _setup(app)
    app.call_device = lambda *a, **k: {"ok": True, "speak": "Battery is at 56 percent, sir."}
    r = _post(app, {"text": "check my phone battery", "source": "phone"})                # the phone app always sends audio
    assert r.status_code in (200, 403) and "56 percent" not in r.get_data(as_text=True)
    old = security.TEXT_ONLY_ALLOWED["phone_background"]
    security.TEXT_ONLY_ALLOWED["phone_background"] = {"check_battery", "get_battery"}      # PHONE_BG_TEXT_ONLY opt-in
    try:
        r = _post(app, {"text": "check my phone battery", "source": "phone_background"}).get_json()
        assert "56 percent" in r["reply"]
    finally:
        security.TEXT_ONLY_ALLOWED["phone_background"] = old


def test_new_lock_intent_has_handlers(app_module, phone_actions):
    from intents import REGISTRY
    assert REGISTRY["phone_lock_state"]["room"] == "phone" and "phone_lock_state" in phone_actions
