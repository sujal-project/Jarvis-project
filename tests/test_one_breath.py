"""'Jarvis, <command>' said in ONE breath on the phone: wake word confirmed, voice matched on the whole clip, then run."""
import os
import identity
import groq_client
from test_locked_phone import _setup, _post, _voice

SENTENCE = "Jarvis let me know is Rakuten currently hiring new graduate software engineers"


def test_wake_phrase_is_cut_off_the_front_only(app_module):
    assert identity.strip_wake_phrase(SENTENCE) == (True, "let me know is Rakuten currently hiring new graduate software engineers")
    assert identity.strip_wake_phrase("Hey Jarvis, open Chrome.") == (True, "open Chrome.")
    assert identity.strip_wake_phrase("okay jarvis what time is it") == (True, "what time is it")
    assert identity.strip_wake_phrase("HEY JARVIS. What time is it?") == (True, "What time is it?")
    assert identity.strip_wake_phrase("Jarvis") == (True, "")
    assert identity.strip_wake_phrase("open Chrome") == (False, "")
    assert identity.strip_wake_phrase("I told jarvis to wait yesterday") == (False, "")      # the name in the middle of a sentence is not a wake word


def test_hiring_questions_get_a_live_web_search(app_module):
    import conftest
    real = conftest._REAL_GROQ.needs_web_search         # other tests swap the module's function for a fake
    assert real(SENTENCE)
    assert real("is Rakuten hiring new graduate software engineers")
    assert real("any job openings at Sony")
    assert not real("explain how a hash map works")


def _spy(app):
    import security
    app._challenge_manager = security.ChallengeManager()      # no leftover "say these words" from an earlier test
    ran = []
    app._dispatch = lambda intent, text, source, urgent=False, params=None: (ran.append((intent, text, source)), f"RAN {intent}")[1]
    return ran


def test_one_breath_command_runs_with_the_wake_word_removed(app_module):
    app = app_module
    _setup(app)
    ran = _spy(app)
    _voice(app, "owner", SENTENCE)
    r = _post(app, {"text": "", "source": "phone_background", "audio_base64": "AAAA", "wake_in_audio": True})
    assert r.status_code == 200 and "RAN" in r.get_json()["reply"], r.get_json()
    assert len(ran) == 1 and ran[0][1] == "let me know is Rakuten currently hiring new graduate software engineers"
    assert ran[0][2] == "phone_background"


def test_one_breath_clip_from_a_wrong_voice_is_denied(app_module):
    app = app_module
    _setup(app)
    ran = _spy(app)
    _voice(app, "stranger", SENTENCE)
    r = _post(app, {"text": "", "source": "phone_background", "audio_base64": "AAAA", "wake_in_audio": True})
    assert r.status_code == 403 and "Access denied" in r.get_data(as_text=True)
    assert ran == []


def test_false_wake_triggers_are_ignored_quietly_not_counted_as_intruders(app_module):
    app = app_module
    _setup(app)
    ran = _spy(app)
    flagged = []
    real_failure, real_intrusion = app._register_voice_failure, app._trigger_intrusion_response
    app._register_voice_failure = lambda *a, **k: flagged.append("failure")
    app._trigger_intrusion_response = lambda *a, **k: flagged.append("intrusion")
    try:
        for heard, voice in (("so anyway we went to the market yesterday", "stranger"),   # TV / a stranger, no wake word
                             ("Jarvis", "stranger"),                                       # only the wake word, no command
                             ("", "stranger")):                                            # silence / noise
            _voice(app, voice, heard)
            r = _post(app, {"text": "", "source": "phone_background", "audio_base64": "AAAA", "wake_in_audio": True})
            body = r.get_json()
            assert r.status_code == 200 and body.get("ignored") is True and not body.get("reply"), (heard, body)
    finally:
        app._register_voice_failure, app._trigger_intrusion_response = real_failure, real_intrusion
    assert ran == [] and flagged == []


def test_android_wake_engine_is_wired_up(app_module):
    import conftest
    kt = open(os.path.join(conftest.ROOT, "mobile-app", "android-native", "JarvisListenerService.kt")).read()
    for needle in ("org.vosk.Recognizer", "PRE_ROLL_FRAMES", "captureCommandAfterWake", "wakeInAudio", '"wake_in_audio"',
                   "assets.list(\"vosk-model\")", "startRecognizerFallback"):
        assert needle in kt, needle
    assert kt.count("{") == kt.count("}")
    patch = open(os.path.join(conftest.ROOT, "mobile-app", "scripts", "patch-android.js")).read()
    assert "vosk-android" in patch and "VOSK_MODEL_DIR" in patch
    _wf_paths = [os.path.join(conftest.ROOT, ".github", "workflows", "build-apk.yml"),
                 os.path.join(conftest.ROOT, "mobile-app", "build-apk.workflow.example.yml")]
    wf = open(next(p for p in _wf_paths if os.path.exists(p))).read()
    assert "vosk-model-small-en-us" in wf
