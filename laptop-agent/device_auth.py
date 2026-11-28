"""
Which identity this laptop uses with the Jarvis server.

PAIRED (recommended): DEVICE_ID + DEVICE_SECRET + DEVICE_NAME in .env — this laptop's OWN secret, which you can revoke by voice
("Jarvis, revoke my office laptop") without touching any other device.
NOT PAIRED (old setups): the shared BRAIN_SHARED_SECRET, exactly as before.

Get paired:  python jarvis_setup.py --pair   (after saying "Jarvis, pair a new laptop" to get a one-time code).
"""
import os


def device_id() -> str:
    return (os.getenv("DEVICE_ID") or "").strip()


def device_name() -> str:
    return (os.getenv("DEVICE_NAME") or "").strip()


def paired() -> bool:
    return bool(device_id() and os.getenv("DEVICE_SECRET"))


def secret() -> str:
    return os.getenv("DEVICE_SECRET") if paired() else (os.getenv("BRAIN_SHARED_SECRET") or "")


def headers(extra=None) -> dict:
    h = {"X-Brain-Secret": secret()}
    if paired():
        h["X-Device-Id"] = device_id()
    h.update(extra or {})
    return h


def socket_auth() -> dict:
    a = {"secret": secret()}
    if paired():
        a["device_id"] = device_id()
    return a
