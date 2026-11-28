"""
Global hotkey listener — Section 16's "Hardware Remote Override": instant
laptop-to-phone control from a keypress, not routed through voice at all.

    python hotkey_listener.py

Default bindings (edit HOTKEYS below to change them):
    Ctrl+Alt+L  -> lock the phone
    Ctrl+Alt+S  -> put the phone in silent mode (mute)

Security note worth being direct about: these bypass the voice-biometric
check entirely, because a keypress has no voice to verify. That's an
accepted trade-off, not an oversight — triggering a hotkey already requires
physical access to your unlocked laptop, which is a different (and in this
case reasonable) trust boundary than a stranger finding the web portal.
"""
import os
import requests
from dotenv import load_dotenv
import keyboard  # pip install keyboard — needs to run as root on Linux (raw input access)

load_dotenv()
import device_auth      # this laptop's own name / id / secret (paired), or the shared secret (old setups)

BRAIN_URL = os.getenv("BRAIN_URL")
BRAIN_SHARED_SECRET = device_auth.secret()

HOTKEYS = {
    "ctrl+alt+l": "lock the phone",
    "ctrl+alt+s": "put the phone in silent mode",
}


def _send(text: str):
    try:
        resp = requests.post(
            f"{BRAIN_URL}/command",
            headers=device_auth.headers({"Content-Type": "application/json"}),
            json={"text": text, "source": "laptop_hotkey"},
            timeout=60,
        )
        print("Jarvis:", resp.json().get("reply"))
    except requests.RequestException as e:
        print("Could not reach brain server:", e)


def main():
    for combo, phrase in HOTKEYS.items():
        keyboard.add_hotkey(combo, lambda p=phrase: _send(p))
    print("Hotkey listener active:", ", ".join(f"{k} -> {v}" for k, v in HOTKEYS.items()))
    keyboard.wait()  # blocks forever, listening


if __name__ == "__main__":
    main()
