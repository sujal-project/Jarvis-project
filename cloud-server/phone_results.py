"""
Turns data a phone command FETCHED into a sentence Jarvis can say aloud.

Why this exists: asking "what's my battery?" used to make Jarvis say a
confirmation ("Checking...") and then nothing — the actual number came
back from the phone and was silently dropped on the server. This builds
the missing second half: the real answer, spoken.

Pure functions, no dependencies, so they're easy to test.
"""

# Actions whose RESULT should be spoken. Anything not listed (vibrate,
# flashlight, brightness...) already confirmed itself and has no data to say.
SPOKEN_ACTIONS = {
    "get_battery", "check_wifi", "check_signal", "get_accelerometer",
    "read_notifications", "phone_diagnostics", "read_sms", "get_location",
}

MAX_ITEM_CHARS = 200
MAX_NOTIFICATIONS = 5


def _clip(value, limit=MAX_ITEM_CHARS) -> str:
    text = " ".join(str(value).split())
    return text if len(text) <= limit else text[: limit - 1].rstrip() + "…"


def spoken_phone_result(data: dict) -> str | None:
    """Returns a sentence to speak, or None if there's nothing to say."""
    action = data.get("action")
    if action not in SPOKEN_ACTIONS:
        return None

    # A failure is worth saying aloud too — otherwise "read my SMS" with no
    # permission would just go silent and look like Jarvis ignored you.
    if data.get("ok") is False:
        reason = data.get("error") or "something went wrong"
        return f"That didn't work, sir — {_clip(reason, 120)}."

    if action == "get_battery":
        pct = data.get("battery_percent")
        return f"Battery is at {pct} percent, sir." if pct is not None else None

    if action == "check_wifi":
        return "You're connected to Wi-Fi, sir." if data.get("connected") else "Wi-Fi isn't connected, sir."

    if action == "check_signal":
        net = data.get("type")
        details = data.get("details") or {}
        if net == "wifi":
            strength = details.get("strength")
            return f"Connected over Wi-Fi, signal strength {strength}, sir." if strength is not None else "Connected over Wi-Fi, sir."
        if net == "cellular":
            gen = details.get("cellularGeneration")
            return f"On mobile data, {gen} connection, sir." if gen else "On mobile data, sir."
        return "No network connection at the moment, sir."

    if action == "get_accelerometer":
        try:
            x, y, z = float(data["x"]), float(data["y"]), float(data["z"])
        except (KeyError, TypeError, ValueError):
            return None
        magnitude = (x * x + y * y + z * z) ** 0.5
        state = "essentially still" if abs(magnitude - 9.8) < 0.8 else "in motion"
        return f"Motion sensor reads {x:.1f}, {y:.1f}, {z:.1f} — the phone is {state}, sir."

    if action == "phone_diagnostics":
        pct, net = data.get("battery_percent"), data.get("network")
        return f"Battery at {pct} percent, network: {net}, sir." if pct is not None else None

    if action == "read_notifications":
        items = data.get("notifications") or []
        if not items:
            return "No notifications, sir."
        shown = [_clip(n) for n in list(items)[:MAX_NOTIFICATIONS]]
        extra = len(items) - len(shown)
        tail = f" Plus {extra} more." if extra > 0 else ""
        return f"You have {len(items)} notification{'s' if len(items) != 1 else ''}. " + " ... ".join(shown) + "." + tail

    if action == "read_sms":
        sms = data.get("sms")
        if not sms:
            return "No messages found, sir."
        if isinstance(sms, dict):
            sender = sms.get("address") or sms.get("from") or "an unknown sender"
            body = sms.get("body") or sms.get("text") or ""
            return f"Latest message from {_clip(sender, 40)}: {_clip(body, 400)}"
        return f"Latest message: {_clip(sms, 400)}"

    if action == "get_location":
        return "Got your location, sir — I can use it for nearby searches now." if data.get("coords") else None

    return None
