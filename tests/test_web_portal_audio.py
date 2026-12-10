"""The hidden web terminal on a PHONE sends only a recording (no browser speech-to-text); the server transcribes it itself."""
import conftest      # noqa: F401
from test_locked_phone import _post, _setup, _voice


def _web(app, heard, **extra):
    _voice(app, "owner", heard)
    return _post(app, {"source": "web-portal", "audio_base64": "AAAA", **extra})


def test_a_recording_only_web_command_is_transcribed_by_the_server_and_run(app_module):
    app = app_module
    _setup(app)
    r = _web(app, "what time is it")
    assert r.status_code == 200, r.get_json()
    assert "doesn't match" not in r.get_json()["reply"] and r.get_json()["reply"]
    assert r.get_json()["heard"] == "what time is it"            # the screen can show the words, not just "voice command"


def test_a_spoken_wake_word_in_front_is_dropped(app_module):
    app = app_module
    _setup(app)
    a = _web(app, "Jarvis, what time is it").get_json()
    b = _web(app, "what time is it").get_json()
    assert a["reply"] == b["reply"] and a["reply"]
    assert a["heard"] == "what time is it"                       # shown without the wake word


def test_the_typed_text_path_still_checks_the_text_against_the_audio(app_module):
    app = app_module
    _setup(app)
    r = _web(app, "what time is it", text="open the camera and lock everything")      # claimed text does not match the recording
    assert r.status_code == 403 and "doesn't match" in r.get_json()["reply"]


def test_other_sources_still_cannot_send_a_recording_without_text(app_module):
    app = app_module
    _setup(app)
    _voice(app, "owner", "what time is it")
    r = _post(app, {"source": "laptop", "audio_base64": "AAAA"})            # not the phone app, not the web terminal
    assert r.status_code in (400, 403), r.get_json()


def test_a_stranger_recording_only_is_still_refused(app_module):
    app = app_module
    _setup(app)
    _voice(app, "stranger", "what time is it")
    r = _post(app, {"source": "web-portal", "audio_base64": "AAAA"})
    assert r.status_code == 403


def test_a_typed_text_command_does_not_carry_a_heard_field(app_module):
    app = app_module
    _setup(app)
    r = _web(app, "what time is it", text="what time is it")      # the browser already knows the words
    assert r.status_code == 200 and "heard" not in r.get_json()
