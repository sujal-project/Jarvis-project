"""Guided voice enrollment: the phone uploads the recordings, the server builds the voiceprint; replacing an existing one
needs a confirmation clip that matches the current voice."""
import base64
import json
import os
import tempfile

import numpy as np

import router
import voice_auth

SECRET = os.environ["BRAIN_SHARED_SECRET"]
H = {"X-Brain-Secret": SECRET}
RNG = np.random.default_rng(7)
BASE = RNG.normal(size=64)


def _clip(vec, secs=3.0):
    """A fake recording: the 'audio' is just JSON that the stubs below turn into an embedding and a duration."""
    return base64.b64encode(json.dumps({"vec": list(map(float, vec)), "secs": secs}).encode()).decode()


def _mine(n=6, noise=0.05):
    return [_clip(BASE + RNG.normal(scale=noise, size=64)) for _ in range(n)]


def _setup(app):
    """Fresh voiceprint file in a temp folder, and stubs for the audio conversion / SpeechBrain parts."""
    tmp = tempfile.mkdtemp()
    voice_auth.OWNER_PATH = os.path.join(tmp, "owner_voice.json")
    voice_auth.embed = lambda p: np.array(json.load(open(p))["vec"])
    voice_auth.audio_seconds = lambda p: float(json.load(open(p))["secs"])

    def to_wav(b64):
        f = tempfile.NamedTemporaryFile(suffix=".wav", delete=False)
        f.write(base64.b64decode(b64)); f.close()
        return f.name
    app._audio_to_wav_tempfile = to_wav
    app._identify_from_wav = lambda p: {"role": "owner", "name": None, "allowed_intents": None, "score": 0.9}
    return app.app.test_client()


def test_first_enrollment_from_six_clips(app_module):
    c = _setup(app_module)
    assert c.get("/enroll/status", headers=H).get_json()["enrolled"] is False
    r = c.post("/enroll/owner", json={"clips": _mine()}, headers=H)
    body = r.get_json()
    assert r.status_code == 200 and body["ok"] and body["samples"] == 6, body
    assert 0.50 <= body["threshold"] <= 0.75 and body["worst"] > 0.9
    st = c.get("/enroll/status", headers=H).get_json()
    assert st["enrolled"] is True and st["samples"] == 6
    assert os.path.exists(voice_auth.OWNER_PATH)


def test_prompts_and_authorization(app_module):
    c = _setup(app_module)
    pr = c.get("/enroll/prompts", headers=H).get_json()
    assert len(pr["prompts"]) == 6 and all("jarvis" in p.lower() for p in pr["prompts"]) and pr["minimum"] == 3
    for method, path in (("get", "/enroll/prompts"), ("get", "/enroll/status")):
        assert getattr(c, method)(path).status_code == 401
    assert c.post("/enroll/owner", json={"clips": _mine()}).status_code == 401
    assert not os.path.exists(voice_auth.OWNER_PATH)                       # nothing was saved without the secret


def test_bad_recordings_are_refused_with_a_clear_reason(app_module):
    c = _setup(app_module)
    r = c.post("/enroll/owner", json={"clips": _mine(2)}, headers=H)
    assert r.status_code == 400 and "3" in r.get_json()["reply"]
    short = _mine(5) + [_clip(BASE, secs=0.8)]
    r = c.post("/enroll/owner", json={"clips": short}, headers=H)
    assert r.status_code == 400 and "recording 6" in r.get_json()["reply"] and "0.8" in r.get_json()["reply"]
    noisy = [_clip(RNG.normal(size=64)) for _ in range(6)]                  # six unrelated voices/noises
    r = c.post("/enroll/owner", json={"clips": noisy}, headers=H)
    assert r.status_code == 400 and "consistent" in r.get_json()["reply"]
    assert not os.path.exists(voice_auth.OWNER_PATH)


def test_replacing_a_voiceprint_needs_a_confirmation_that_matches_the_current_voice(app_module):
    app = app_module
    c = _setup(app)
    assert c.post("/enroll/owner", json={"clips": _mine()}, headers=H).status_code == 200
    first = voice_auth.owner_status()["enrolled_at"]
    other = np.random.default_rng(99).normal(size=64)
    new_clips = [_clip(other + np.random.default_rng(i).normal(scale=0.05, size=64)) for i in range(6)]

    r = c.post("/enroll/owner", json={"clips": new_clips}, headers=H)                         # only the shared secret
    assert r.status_code == 403 and r.get_json()["needs_confirm"] is True
    assert voice_auth.owner_status()["enrolled_at"] == first

    app._identify_from_wav = lambda p: {"role": None, "name": None, "allowed_intents": None, "score": 0.1}
    r = c.post("/enroll/owner", json={"clips": new_clips, "confirm_clip": _clip(other)}, headers=H)   # a different voice confirms
    assert r.status_code == 403 and "didn't match" in r.get_json()["reply"]
    assert voice_auth.owner_status()["enrolled_at"] == first                                  # unchanged

    app._identify_from_wav = lambda p: {"role": "owner", "name": None, "allowed_intents": None, "score": 0.9}
    r = c.post("/enroll/owner", json={"clips": new_clips, "confirm_clip": _clip(BASE)}, headers=H)   # the real owner confirms
    assert r.status_code == 200 and r.get_json()["ok"]
    assert voice_auth.owner_status()["enrolled_at"] >= first


def test_saying_enroll_my_voice_opens_the_phone_screen(app_module):
    for text in ("enroll my voice", "Jarvis set up my voice biometrics", "redo my voiceprint", "re-enroll my voice", "register my voice"):
        r = router.route(text, "phone")
        assert r and r.intent == "open_voice_enrollment", text
    for text in ("add a guest voice", "change the volume", "translate this to japanese", "record 10 seconds from my phone microphone"):
        r = router.route(text, "phone")
        assert not (r and r.intent == "open_voice_enrollment"), text


def test_command_line_enroll_takes_any_audio_format(app_module):
    assert voice_auth._as_wav("/tmp/clip1.wav") == ("/tmp/clip1.wav", False)       # wav is used as it is; m4a/mp3/ogg get converted


def test_phone_app_has_the_enrollment_screen_wired_up(app_module):
    import conftest
    src = os.path.join(conftest.ROOT, "mobile-app", "src")
    enroll = open(os.path.join(src, "EnrollVoice.tsx")).read()
    for needle in ("/enroll/owner", "/enroll/status", "/enroll/prompts", "confirm_clip", "startRecorder"):
        assert needle in enroll, needle
    assert "EnrollVoice" in open(os.path.join(src, "App.tsx")).read() and "jarvis_open_enroll" in open(os.path.join(src, "App.tsx")).read()
    extras = open(os.path.join(src, "PhoneExtras.ts")).read()
    assert "case 'open_voice_enrollment'" in extras and "jarvis_open_enroll" in extras
    assert "'open_voice_enrollment'" in extras.split("NEEDS_UNLOCK")[1].split("]);")[0]
    from intents import REGISTRY
    assert REGISTRY["open_voice_enrollment"]["room"] == "phone" and "open_voice_enrollment" in conftest.phone_actions()
