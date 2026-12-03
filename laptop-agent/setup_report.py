"""
A small report about THIS laptop for the Jarvis setup check: operating system, which tools and Python libraries exist, whether a
microphone and a screen are visible. It only looks — it changes nothing and sends nothing by itself.

Used by:  jarvis_setup.py (the installer)   and   the "setup_check_laptop" action ("Jarvis, check my setup").
Run it on its own to see the raw report:  python setup_report.py
"""
import importlib
import importlib.util
import json
import os
import platform
import shutil

# report name -> importable module name
LIBS = {
    "socketio": "socketio", "requests": "requests", "dotenv": "dotenv", "psutil": "psutil", "numpy": "numpy",
    "pyautogui": "pyautogui", "sounddevice": "sounddevice", "faster_whisper": "faster_whisper", "keyboard": "keyboard",
    "pycaw": "pycaw", "screen_brightness_control": "screen_brightness_control", "cv2": "cv2", "playsound": "playsound", "PIL": "PIL",
}
TOOLS = ("docker", "code", "git", "npm", "ffmpeg", "amixer", "loginctl", "systemctl", "osascript")
_REALLY_IMPORT = {"sounddevice", "pyautogui"}      # these can be installed yet unusable (no PortAudio / no display), so try them for real


def _has(module: str) -> bool:
    try:
        if module in _REALLY_IMPORT:
            importlib.import_module(module)
            return True
        return importlib.util.find_spec(module) is not None
    except Exception:  # noqa: BLE001
        return False


def _mic_present():
    """True / False, or None if it could not be checked."""
    try:
        import sounddevice
        return any(d.get("max_input_channels", 0) > 0 for d in sounddevice.query_devices())
    except Exception:  # noqa: BLE001
        return None


def _display_present(system: str):
    if system in ("Windows", "Darwin"):
        return True
    return bool(os.environ.get("DISPLAY") or os.environ.get("WAYLAND_DISPLAY"))


def collect_setup_report() -> dict:
    system = platform.system()
    return {
        "os": system,
        "os_release": platform.release(),
        "python": platform.python_version(),
        "machine": platform.machine(),
        "session": os.environ.get("XDG_SESSION_TYPE", ""),
        "is_root": bool(hasattr(os, "geteuid") and os.geteuid() == 0),
        "tools": {name: bool(shutil.which(name)) for name in TOOLS},
        "libs": {name: _has(mod) for name, mod in LIBS.items()},
        "paired": bool(os.environ.get("DEVICE_ID") and os.environ.get("DEVICE_SECRET")),
        "device_name": os.environ.get("DEVICE_NAME", ""),
        "mic": _mic_present(),
        "display": _display_present(system),
    }


if __name__ == "__main__":
    print(json.dumps(collect_setup_report(), indent=2))
