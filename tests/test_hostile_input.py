"""Hostile / broken input must never crash the server (no 500, always JSON)."""
import json
import os

SECRET = os.environ["BRAIN_SHARED_SECRET"]


def _setup(app):
    from test_commands import _install_fakes
    _install_fakes(app)
    app.connected_devices.clear()
    app.connected_devices.update({"sid-p": "phone", "sid-l": "laptop"})
    app.speak_to = lambda room, text: None


def _send(app, body, headers=None, ctype="application/json"):
    h = {"X-Brain-Secret": SECRET} if headers is None else headers
    raw = body if isinstance(body, (bytes, str)) else json.dumps(body)
    return app.app.test_client().post("/command", data=raw, headers=h, content_type=ctype)


def _ok(r, label):
    assert r.status_code < 500, f"{label}: server error {r.status_code}"
    assert r.is_json, f"{label}: reply is not JSON (status {r.status_code})"


BAD_BODIES = {
    "list": [], "string": "hello", "null": None, "number": 123,
    "text-number": {"text": 123}, "text-null": {"text": None}, "text-list": {"text": ["a"]},
    "text-dict": {"text": {"a": 1}}, "huge-text": {"text": "x" * 200_000},
    "source-number": {"text": "hello", "source": 123}, "source-list": {"text": "hello", "source": ["a"]},
    "audio-number": {"text": "hello", "audio_base64": 123},
    "audio-garbage": {"text": "hello", "audio_base64": "!!!not base64!!!"},
    "audio-huge-garbage": {"text": "hello", "audio_base64": "A" * 3_000_001},
    "lone-surrogate": {"text": "hello \ud800 world"},
    "nul-bytes": {"text": "hello\x00world"},
    "emoji-rtl": {"text": "مرحبا 🚀 こんにちは"},
    "empty-object": {}, "only-spaces": {"text": "     "},
    "ip-hash-number": {"text": "hello", "client_ip_hash": 5},
}


def test_broken_and_hostile_bodies_never_crash(app_module):
    _setup(app_module)
    problems = []
    for label, body in BAD_BODIES.items():
        try:
            _ok(_send(app_module, body), label)
        except Exception as e:      # noqa: BLE001
            problems.append(f"{label}: {type(e).__name__}: {str(e)[:100]}")
    assert not problems, "\n  " + "\n  ".join(problems)


def test_malformed_json_and_empty_body(app_module):
    _setup(app_module)
    _ok(_send(app_module, "{bad json"), "bad-json")
    _ok(_send(app_module, ""), "empty-body")
    _ok(_send(app_module, b"\xff\xfe\x00"), "binary-body")
    _ok(_send(app_module, '{"text":"hello"}', ctype="text/plain"), "wrong-content-type")


def test_wrong_secrets_are_refused_cleanly(app_module):
    _setup(app_module)
    for label, h in {"missing": {}, "wrong": {"X-Brain-Secret": "nope"},
                     "empty": {"X-Brain-Secret": ""}, "very-long": {"X-Brain-Secret": "a" * 10_000},
                     "unicode": {"X-Brain-Secret": "pässwörd-é"}}.items():
        r = _send(app_module, {"text": "hello"}, headers=h)
        assert r.status_code in (400, 401, 403), f"{label}: got {r.status_code}"


def test_laptop_agent_ignores_broken_orders_and_unsafe_links():
    src = open(os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "laptop-agent", "agent.py"), encoding="utf-8").read()
    assert "if not isinstance(data, dict):" in src.split("def on_action(data):")[1][:200]
    assert 'startswith(("http://", "https://"))' in src


def test_server_logs_how_long_each_command_took(app_module):
    import contextlib
    import io
    _setup(app_module)
    buf = io.StringIO()
    with contextlib.redirect_stdout(buf):
        _send(app_module, {"text": "hello"})
    assert "command: HTTP" in buf.getvalue(), buf.getvalue()


def test_slow_steps_are_timed_in_the_log(app_module):
    src = open(os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "cloud-server", "app.py"), encoding="utf-8").read()
    assert '_timed("think", groq_client.generate_reply)' in src and '_timed("speak", tts.synthesize_base64_cached)' in src
