"""Broken data from a phone/laptop over the live connection must never crash the server."""
import types

WEIRD = [None, [], "text", 123, 1.5, True, {}, {"type": 5}, {"type": None}, {"type": []},
         {"room": 5}, {"room": ["phone"]}, {"to": 7, "file": 1}, {"req_id": [], "ok": "yes"},
         {"type": "battery_report", "percent": "high", "charging": "maybe"},
         {"type": "location", "lat": "x", "lon": None}, {"type": "incoming_call", "number": {}},
         {"type": "lock_state", "locked": "no"}, {"action": 5, "req_id": 5}]
HANDLERS = ["on_register", "on_file_transfer", "on_show_image_request", "on_phone_show_text_request",
            "on_phone_event", "on_action_result"]


def test_every_socket_event_survives_broken_data(app_module):
    app = app_module
    from test_commands import _install_fakes
    _install_fakes(app)
    app.connected_devices.clear()
    app.connected_devices.update({"sid-p": "phone", "sid-l": "laptop"})
    app.speak_to = lambda room, text: None
    old = app.request
    problems = []
    try:
        for sid in ("sid-p", "sid-l", "sid-unknown"):
            app.request = types.SimpleNamespace(sid=sid, headers={}, remote_addr="1.1.1.1")
            for name in HANDLERS:
                fn = getattr(app, name)
                for data in WEIRD:
                    try:
                        fn(data)
                    except Exception as e:      # noqa: BLE001
                        problems.append(f"{name}({data!r}) as {sid}: {type(e).__name__}: {str(e)[:70]}")
    finally:
        app.request = old
    assert not problems, "\n  " + "\n  ".join(problems[:25]) + f"\n  ({len(problems)} total)"
