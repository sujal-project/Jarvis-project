"""Lab mode: a hands-free work / study session. No wake word while it is on; your voice is still matched on every sentence;
everyone else is ignored quietly; it ends on time."""
import os
import time

import router
import settings_store
from test_locked_phone import _setup, _post, _voice


def _go(text, source="laptop"):
    r = router.route(text, source)
    return (r.intent, r.params) if r else (None, {})


_REAL_DISPATCH = {}


def _spy(app):
    import security
    _REAL_DISPATCH.setdefault("fn", app._dispatch)
    app._challenge_manager = security.ChallengeManager()
    ran = []
    app._dispatch = lambda intent, text, source, urgent=False, params=None: (ran.append((intent, text)), f"RAN {intent}")[1]
    return ran


def _clean(app):
    """Back to normal: lab mode off, Japanese off, and the real _dispatch restored (some tests replace it with a spy)."""
    app._set_lab_mode(False)
    settings_store.set("japanese_mode", False)
    if "fn" in _REAL_DISPATCH:
        app._dispatch = _REAL_DISPATCH["fn"]


def test_phrases_turn_lab_mode_on_and_off_with_a_length(app_module):
    assert _go("Jarvis I am going to work on a project for one hour now stay active") == ("lab_mode_on", {"seconds": 3600, "japanese": False})
    assert _go("lab mode on") == ("lab_mode_on", {"seconds": 0, "japanese": False})
    assert _go("stay active for half an hour")[1]["seconds"] == 1800
    assert _go("keep listening for two hours")[1]["seconds"] == 7200
    assert _go("I'm going to study for an hour and a half, stay active")[1]["seconds"] == 5400
    assert _go("start japanese practice and stay active for an hour") == ("lab_mode_on", {"seconds": 3600, "japanese": True})
    assert _go("lab mode off")[0] == "lab_mode_off" and _go("turn off lab mode")[0] == "lab_mode_off" and _go("I am done working")[0] == "lab_mode_off"
    assert _go("is lab mode on")[0] != "lab_mode_on"
    assert _go("keep my phone screen awake")[0] == "keep_awake" and _go("practice japanese with me")[0] == "japanese_mode_on"


def test_a_fixed_length_session_ends_on_time_and_an_open_one_restarts_on_each_command(app_module):
    app = app_module
    _clean(app)
    reply = app._dispatch("lab_mode_on", "stay active for one hour", "laptop", params={"seconds": 3600, "japanese": False})
    assert "for 1 hour" in reply and app.lab_mode["active"] and app.lab_mode["hard"]
    left = app._lab_fields()["lab_mode_expires_in"]
    assert 3590 <= left <= 3600
    app._touch_lab_mode()
    assert app._lab_fields()["lab_mode_expires_in"] <= left                    # a fixed session never moves
    reply2 = app._dispatch("lab_mode_on", "stay active", "laptop", params={"seconds": 0, "japanese": False})
    assert not app.lab_mode["hard"] and "quiet minutes" in reply2
    assert 1790 <= app._lab_fields()["lab_mode_expires_in"] <= app.LAB_MODE_TIMEOUT_SECONDS
    app.lab_mode["until"] = time.time() + 10                                   # pretend the silence clock is nearly out...
    app._touch_lab_mode()                                                      # ...a command restarts it
    assert app._lab_fields()["lab_mode_expires_in"] > 1700
    app._dispatch("lab_mode_on", "stay active for a week", "laptop", params={"seconds": 99999999, "japanese": False})
    assert app._lab_fields()["lab_mode_expires_in"] <= app.LAB_MODE_MAX_SECONDS   # can never run longer than the maximum
    assert "off" in app._dispatch("lab_mode_off", "lab mode off", "laptop", params={}) and not app.lab_mode["active"]
    assert app._lab_fields() == {"lab_mode_active": False, "lab_mode_expires_in": 0}
    assert "wasn't on" in app._dispatch("lab_mode_off", "lab mode off", "laptop", params={})
    _clean(app)


def test_japanese_practice_can_be_started_together_with_lab_mode(app_module):
    app = app_module
    _clean(app)
    reply = app._dispatch("lab_mode_on", "japanese practice stay active", "laptop", params={"seconds": 0, "japanese": True})
    assert "Japanese practice is on" in reply and settings_store.get("japanese_mode") is True and app.lab_mode["active"]
    _clean(app)


def test_hands_free_sentences_from_you_run_without_the_wake_word(app_module):
    app = app_module
    c = _setup(app)
    _clean(app)
    ran = _spy(app)
    app._set_lab_mode(True, 3600)
    _voice(app, "owner", "what time is it in tokyo")
    r = _post(app, {"text": "", "source": "phone", "audio_base64": "AAAA", "wake_free": True})
    body = r.get_json()
    assert r.status_code == 200 and "RAN" in body["reply"] and ran[-1][1] == "what time is it in tokyo", body
    assert body["lab_mode_active"] is True and body["lab_mode_expires_in"] > 3000          # the device learns lab mode is still on
    _voice(app, "owner", "Jarvis what time is it")                                         # saying the wake word anyway is fine
    _post(app, {"text": "", "source": "phone", "audio_base64": "AAAA", "wake_free": True})
    assert ran[-1][1] == "what time is it"
    _clean(app)


def test_everyone_else_and_murmurs_are_ignored_quietly(app_module):
    app = app_module
    c = _setup(app)
    _clean(app)
    ran = _spy(app)
    flagged = []
    real_failure, real_intrusion, real_stt = app._register_voice_failure, app._trigger_intrusion_response, __import__("stt").transcribe
    app._register_voice_failure = lambda *a, **k: flagged.append("failure")
    app._trigger_intrusion_response = lambda *a, **k: flagged.append("intrusion")
    transcribed = []
    app._set_lab_mode(True, 3600)
    try:
        _voice(app, "stranger", "turn off all the lights")                                  # a visitor / the TV
        import stt
        stt.transcribe = lambda *a, **k: (transcribed.append(1), "turn off all the lights")[1]
        r = _post(app, {"text": "", "source": "phone", "audio_base64": "AAAA", "wake_free": True})
        assert r.status_code == 200 and r.get_json()["ignored"] is True
        assert transcribed == []                                                            # a stranger's words are not even transcribed
        for murmur in ("yes", "hmm", "okay"):                                               # one word from YOU: ignored too
            _voice(app, "owner", murmur)
            r = _post(app, {"text": "", "source": "phone", "audio_base64": "AAAA", "wake_free": True})
            assert r.get_json()["ignored"] is True, murmur
    finally:
        app._register_voice_failure, app._trigger_intrusion_response = real_failure, real_intrusion
        __import__("stt").transcribe = real_stt
        _clean(app)
    assert ran == [] and flagged == []                                                      # no failed-voice count, no intruder alert


def test_hands_free_requests_do_nothing_when_lab_mode_is_off(app_module):
    app = app_module
    c = _setup(app)
    _clean(app)
    ran = _spy(app)
    _voice(app, "owner", "what time is it in tokyo")
    r = _post(app, {"text": "", "source": "phone", "audio_base64": "AAAA", "wake_free": True})
    body = r.get_json()
    assert body["ignored"] is True and body["lab_mode_active"] is False and ran == []        # this is also how a device learns lab mode ended
    r = _post(app, {"text": "what time is it", "source": "phone", "wake_free": True})        # no audio at all -> nothing to check -> ignored
    assert r.get_json()["ignored"] is True
    _clean(app)


def test_risky_commands_still_need_the_random_words_in_lab_mode(app_module):
    import security
    app = app_module
    c = _setup(app)
    app.call_device = lambda *a, **k: {"ok": True, "speak": "Done for real, sir."}
    app._challenge_manager = security.ChallengeManager()
    _clean(app)
    app._set_lab_mode(True, 3600)
    _voice(app, "owner", "shut down my computer")
    body = _post(app, {"text": "", "source": "phone", "audio_base64": "AAAA", "wake_free": True}).get_json()
    assert "please say" in body["reply"] and "Done for real" not in body["reply"], body
    _clean(app)


def test_japanese_short_answers_are_not_dropped_in_lab_mode(app_module):
    app = app_module
    c = _setup(app)
    _clean(app)
    ran = _spy(app)
    app._set_lab_mode(True, 3600)
    settings_store.set("japanese_mode", True)
    _voice(app, "owner", "はい")
    body = _post(app, {"text": "", "source": "phone", "audio_base64": "AAAA", "wake_free": True}).get_json()
    assert not body.get("ignored") and ran and ran[-1][1] == "はい"
    _clean(app)


def test_laptop_phone_app_and_background_service_all_understand_lab_mode(app_module):
    import conftest
    root = conftest.ROOT
    lap = open(os.path.join(root, "laptop-agent", "wake_listener.py")).read()
    for needle in ("lab_until", "wake_free", "lab_mode_expires_in", "MIN_LAB_WORDS"):
        assert needle in lap, needle
    vp = open(os.path.join(root, "mobile-app", "src", "VoicePipeline.ts")).read()
    for needle in ("labActive()", "lab_mode_expires_in", "wakeFree", "noteServerModes"):
        assert needle in vp, needle
    assert "wake_free: wakeFree" in open(os.path.join(root, "mobile-app", "src", "App.tsx")).read()
    kt = open(os.path.join(root, "mobile-app", "android-native", "JarvisListenerService.kt")).read()
    for needle in ("captureUtterance", "wakeFree", "labUntilMs", '"lab_mode_active"', '"wake_free"'):
        assert needle in kt, needle
    assert kt.count("{") == kt.count("}")
