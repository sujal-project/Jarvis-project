"""
Device setup check — "what will work on THIS phone / laptop, and what do I do about the rest?"

A phone (the Setup screen) or a laptop (jarvis_setup.py, or "Jarvis, check my setup") collects a small report about itself
and posts it to /setup/report. This module is the single place that knows what each part of Jarvis needs, so the phone screen,
the laptop installer and the voice answer all say the same thing. It only READS the report — it never changes anything.

Each area comes back as: {key, title, status, detail, fix, fix_key, optional}
  status  "ready"        works
          "limited"      works, but with a limit you should know about
          "needs_setup"  one or more switches/tools/permissions are missing  (fix = what to do)
          "unavailable"  this part cannot work on this device / operating system (nothing to fix)
  fix_key (phone only) which Settings screen the Setup screen should open for the "Fix" button
"""

# Phone makers whose "battery saver" is known to stop background apps unless Auto-start / unrestricted battery is allowed.
AGGRESSIVE_MAKERS = ("xiaomi", "redmi", "poco", "oppo", "realme", "oneplus", "vivo", "iqoo", "huawei", "honor", "samsung", "tecno", "infinix", "itel", "asus", "meizu")

LAPTOP_WINDOWS_ONLY = ("checking whether the laptop is locked", "resetting the display", "night light", "display contrast", "now playing",
                       "stopping a frozen program", "emptying the recycle bin", "cleaning the drive")


def _area(key, title, status, detail, fix="", fix_key="", optional=False):
    return {"key": key, "title": title, "status": status, "detail": detail, "fix": fix, "fix_key": fix_key, "optional": optional}


def _get(d, *path, default=None):
    for p in path:
        if not isinstance(d, dict) or p not in d:
            return default
        d = d[p]
    return d


# ------------------------------------------------------------------------------------------------------------- phone
def evaluate_phone(r: dict) -> list:
    perm = r.get("permissions") or {}
    spec = r.get("special") or {}
    sdk = int(r.get("sdk") or 0)
    maker = str(r.get("manufacturer") or "").lower()
    out = []

    # 1. Microphone — without it nothing else matters
    out.append(_area("microphone", "Hearing you (microphone)",
                     "ready" if perm.get("record_audio") else "needs_setup",
                     "Jarvis can hear you." if perm.get("record_audio") else "Jarvis may not use the microphone yet.",
                     "Allow Microphone for Jarvis." , "permissions"))

    # 1b. Its own name and secret (so you can cut off just this phone)
    paired = bool(r.get("paired"))
    out.append(_area("pairing", "Its own name and secret for this phone", "ready" if paired else "needs_setup",
                     f"Paired as {r.get('device_name') or 'this phone'}: if you lose it, 'revoke my {r.get('device_name') or 'phone'}' cuts off just this phone." if paired
                     else "Still using the shared secret, so this phone has no name and can't be cut off on its own.",
                     "Say 'Jarvis, pair a new phone', then enter the code on this phone.", "pair", optional=True))

    # 2. Always listening (screen off) + lab mode + one-breath commands
    need = []
    if not perm.get("record_audio"):
        need.append(("Allow Microphone", "permissions"))
    if sdk >= 33 and not perm.get("post_notifications"):
        need.append(("Allow Notifications (Android 13+ needs it to keep the listener running)", "permissions"))
    if not spec.get("battery_exempt"):
        need.append(("Set Jarvis to 'Unrestricted' battery use", "battery"))
    note = ""
    if any(m in maker for m in AGGRESSIVE_MAKERS):
        note = (f" Your {str(r.get('manufacturer')).capitalize()} phone is known to stop background apps: also turn on Auto-start for Jarvis"
                " and lock the app in the recent-apps list.")
    vosk = _get(r, "speech", "vosk_model", default=False)
    recog = _get(r, "speech", "google_recognizer", default=False)
    if need:
        out.append(_area("always_listening", "Always listening (screen off)", "needs_setup", "; ".join(n for n, _ in need) + "." + note,
                         "; ".join(n for n, _ in need) + "." + note, need[0][1]))
    elif not vosk and not recog:
        out.append(_area("always_listening", "Always listening (screen off)", "needs_setup",
                         "This phone has no speech service and the offline voice model isn't built into the app.",
                         "Rebuild the app with the Vosk model (see BUILD_APK.md), or install Google's speech service.", ""))
    elif not vosk:
        out.append(_area("always_listening", "Always listening (screen off)", "limited",
                         "Works with the older recogniser: say the wake word, wait for the beep, then your command. "
                         "Saying it all in one breath and lab mode need the offline voice model." + note,
                         "Rebuild the app with the Vosk model (see BUILD_APK.md).", ""))
    else:
        out.append(_area("always_listening", "Always listening (screen off)", "ready",
                         "One-breath commands and lab mode work with the screen off." + note, "", ""))

    # 3. Ringer / Do Not Disturb
    out.append(_area("dnd", "Ringer, vibrate & Do Not Disturb", "ready" if spec.get("dnd") else "needs_setup",
                     "Jarvis can change the ringer and Do Not Disturb." if spec.get("dnd") else "Jarvis can't change Do Not Disturb or silence the ringer yet.",
                     "Turn on Do Not Disturb access for Jarvis.", "dnd"))
    # 4. Brightness / screen timeout
    out.append(_area("write_settings", "Brightness & screen timeout", "ready" if spec.get("write_settings") else "needs_setup",
                     "Jarvis can change brightness and screen timeout." if spec.get("write_settings") else "Jarvis can't change brightness or screen timeout yet.",
                     "Allow 'Modify system settings' for Jarvis.", "write_settings"))
    # 5. Lock by voice
    out.append(_area("device_admin", "Lock the phone by voice", "ready" if spec.get("device_admin") else "needs_setup",
                     "Jarvis can lock the screen." if spec.get("device_admin") else "Jarvis can't lock the screen until it is a device administrator.",
                     "Turn on 'Device admin' for Jarvis (Android asks you to confirm).", "device_admin"))
    # 6. Messages, calls, contacts
    missing = [n for k, n in (("sms", "text messages"), ("call_log", "call history"), ("contacts", "contacts"), ("phone_state", "phone status")) if not perm.get(k)]
    out.append(_area("messages", "Messages, calls & contacts", "ready" if not missing else "needs_setup",
                     "Jarvis can read your texts, calls and contacts." if not missing else "Jarvis can't read your " + ", ".join(missing) + " yet.",
                     "Allow " + ", ".join(missing) + " for Jarvis.", "permissions", optional=True))
    # 7. Location
    out.append(_area("location", "Location (where is my phone)", "ready" if perm.get("location") else "needs_setup",
                     "Jarvis can find your phone." if perm.get("location") else "'Where is my phone' and map answers won't work yet.",
                     "Allow Location for Jarvis, and keep the phone's Location switch on.", "permissions"))
    # 8. Screenshots & screen description
    if sdk and sdk < 29:
        out.append(_area("screenshots", "Screenshots & screen description", "limited",
                         f"Android {r.get('release') or sdk} can't save screenshots to the gallery (needs Android 10 or newer). Describing the screen still works.",
                         "", "", optional=True))
    else:
        out.append(_area("screenshots", "Screenshots & screen description", "ready",
                         "Works. Android always shows its own 'Start now' prompt first — tap it once each time.", "", "", optional=True))
    # 9. Camera
    out.append(_area("camera", "Camera", "ready" if perm.get("camera") else "needs_setup",
                     "Jarvis can use the camera." if perm.get("camera") else "Jarvis may not use the camera yet.", "Allow Camera for Jarvis.", "permissions", optional=True))
    # 10. Pop-ups over other apps
    out.append(_area("overlay", "Alerts over other apps", "ready" if spec.get("overlay") else "needs_setup",
                     "Alerts can pop up over whatever you are doing." if spec.get("overlay") else "Alerts can't pop up over other apps yet.",
                     "Allow 'Display over other apps' for Jarvis.", "overlay", optional=True))
    # 11. Notifications
    out.append(_area("notification_listener", "Reading your notifications aloud", "ready" if spec.get("notification_listener") else "needs_setup",
                     "Jarvis can read your notifications." if spec.get("notification_listener") else "Jarvis can't read your notifications yet.",
                     "Turn on Notification access for Jarvis.", "notification_listener", optional=True))
    # 12. Files
    out.append(_area("all_files", "Files & recordings", "ready" if spec.get("all_files") else "needs_setup",
                     "Jarvis can manage files and recordings." if spec.get("all_files") else "Jarvis can't manage all files yet.",
                     "Allow 'All files access' for Jarvis.", "all_files", optional=True))
    return out


# ------------------------------------------------------------------------------------------------------------- laptop
def evaluate_laptop(r: dict) -> list:
    os_name = str(r.get("os") or "")
    tools = r.get("tools") or {}
    libs = r.get("libs") or {}
    session = str(r.get("session") or "").lower()
    win, mac, lin = os_name == "Windows", os_name == "Darwin", os_name == "Linux"
    out = []

    def missing_libs(*names):
        return [n for n in names if not libs.get(n)]

    # Its own name and secret
    paired = bool(r.get("paired"))
    out.append(_area("pairing", "Its own name and secret for this laptop", "ready" if paired else "needs_setup",
                     f"Paired as {r.get('device_name') or 'this laptop'}." if paired else "Still using the shared secret, so this laptop has no name and can't be cut off on its own.",
                     "Say 'Jarvis, pair a new laptop' for a code, then run: python jarvis_setup.py --pair", optional=True))
    # Core: connect, open apps, screenshots
    miss = missing_libs("socketio", "requests", "pyautogui", "psutil", "PIL")
    if miss:
        out.append(_area("core", "Core (connect, open apps, screenshots)", "needs_setup", "Missing: " + ", ".join(miss) + ".",
                         "Run python jarvis_setup.py again — it installs what is missing."))
    elif lin and session == "wayland":
        out.append(_area("core", "Core (connect, open apps, screenshots)", "limited",
                         "You are on Wayland: screenshots, typing and mouse control can be blocked by the system.",
                         "Log in with an 'X11 / Xorg' session for full control."))
    elif r.get("display") is False:
        out.append(_area("core", "Core (connect, open apps, screenshots)", "needs_setup", "No screen was found for screenshots.",
                         "Run the agent from a normal logged-in desktop session, not over SSH."))
    else:
        out.append(_area("core", "Core (connect, open apps, screenshots)", "ready", "Works." + (" macOS will ask you to allow Screen Recording and Accessibility — say yes." if mac else "")))

    # Hearing you on the laptop
    miss = missing_libs("sounddevice", "faster_whisper", "numpy")
    if miss:
        extra = " On Linux install PortAudio first: sudo apt install libportaudio2." if lin else (" On Mac: brew install portaudio." if mac else "")
        out.append(_area("wake_word", "Hearing you on the laptop (wake word)", "needs_setup", "Missing: " + ", ".join(miss) + "." + extra,
                         "Run python jarvis_setup.py again." + extra))
    elif r.get("mic") is False:
        out.append(_area("wake_word", "Hearing you on the laptop (wake word)", "needs_setup", "No microphone was found.", "Plug in or enable a microphone."))
    else:
        out.append(_area("wake_word", "Hearing you on the laptop (wake word)", "ready", "Works." + (" macOS will ask you to allow the Microphone — say yes." if mac else "")))

    # Hotkey
    if missing_libs("keyboard"):
        out.append(_area("hotkey", "Keyboard shortcut (no voice)", "needs_setup", "The 'keyboard' library is missing.", "Run python jarvis_setup.py again.", optional=True))
    elif lin and not r.get("is_root"):
        out.append(_area("hotkey", "Keyboard shortcut (no voice)", "limited", "On Linux the keyboard library needs administrator rights to see key presses.",
                         "Run the hotkey listener with sudo, or skip it — voice still works.", optional=True))
    elif mac:
        out.append(_area("hotkey", "Keyboard shortcut (no voice)", "limited", "macOS needs Input Monitoring / Accessibility permission for the terminal or Python.",
                         "System Settings → Privacy & Security → allow Python / Terminal.", optional=True))
    else:
        out.append(_area("hotkey", "Keyboard shortcut (no voice)", "ready", "Works.", optional=True))

    # Volume
    if win:
        ok, why = not missing_libs("pycaw"), "The 'pycaw' library is missing."
    elif mac:
        ok, why = bool(tools.get("osascript")), "osascript was not found."
    else:
        ok, why = bool(tools.get("amixer")), "'amixer' was not found."
    out.append(_area("volume", "Volume & mute", "ready" if ok else "needs_setup", "Works." if ok else why,
                     "" if ok else ("Run python jarvis_setup.py again." if win else "Install ALSA utils: sudo apt install alsa-utils." if lin else ""), optional=True))
    # Brightness
    out.append(_area("brightness", "Screen brightness", "ready" if not missing_libs("screen_brightness_control") else "needs_setup",
                     "Works on laptops with software-controllable screens (not every external monitor)." if not missing_libs("screen_brightness_control") else "The brightness library is missing.",
                     "Run python jarvis_setup.py again.", optional=True))
    # Webcam
    out.append(_area("webcam", "Webcam photos", "ready" if not missing_libs("cv2") else "needs_setup",
                     "Works (your webcam's own light turns on when it is used)." if not missing_libs("cv2") else "OpenCV is missing.",
                     "Run python jarvis_setup.py again.", optional=True))
    # Docker
    out.append(_area("docker", "Docker commands", "ready" if tools.get("docker") else "needs_setup",
                     "Docker was found." if tools.get("docker") else "Docker is not installed (or not on the path).",
                     "Install Docker Desktop (Windows / Mac) or Docker Engine (Linux), then open it once.", optional=True))
    # VS Code / git
    miss = [n for n, k in (("VS Code (the 'code' command)", "code"), ("git", "git")) if not tools.get(k)]
    out.append(_area("dev", "VS Code, git & projects", "ready" if not miss else "needs_setup",
                     "Found." if not miss else "Not found: " + ", ".join(miss) + ".",
                     "Install them; in VS Code run 'Shell Command: Install code command in PATH'.", optional=True))
    # Power
    power_ok = win or (mac) or (lin and tools.get("loginctl") and tools.get("systemctl"))
    out.append(_area("power", "Lock, sleep & shutdown", "ready" if power_ok else "needs_setup",
                     "Works." if power_ok else "'loginctl' / 'systemctl' were not found.", "" if power_ok else "Use a systemd-based Linux desktop.", optional=True))
    # Windows-only extras
    if win:
        out.append(_area("windows_only", "Windows-only extras", "ready", "Available: " + ", ".join(LAPTOP_WINDOWS_ONLY) + ".", optional=True))
    else:
        out.append(_area("windows_only", "Windows-only extras", "unavailable",
                         "These only exist on Windows, so they won't work here: " + ", ".join(LAPTOP_WINDOWS_ONLY) + ".", optional=True))
    return out


# ------------------------------------------------------------------------------------------------------------- summary
def evaluate(kind: str, report: dict) -> dict:
    """-> {"kind", "device", "areas", "ready", "total", "needs", "summary"}  (kind = "phone" or "laptop")"""
    report = report or {}
    if kind == "phone":
        areas = evaluate_phone(report)
        device = " ".join(x for x in (str(report.get("manufacturer") or "").capitalize(), str(report.get("model") or "")) if x).strip() or "your phone"
        if report.get("release"):
            device += f" (Android {report['release']})"
    elif kind == "laptop":
        areas = evaluate_laptop(report)
        names = {"Darwin": "macOS", "Windows": "Windows", "Linux": "Linux"}
        device = "your laptop (" + names.get(str(report.get("os")), str(report.get("os") or "unknown system")) + ")"
    else:
        raise ValueError("kind must be 'phone' or 'laptop'")
    good = [a for a in areas if a["status"] in ("ready", "limited")]
    needs = [a for a in areas if a["status"] == "needs_setup"]
    needs.sort(key=lambda a: a["optional"])                              # the important ones first
    if not needs:
        summary = f"{device} is ready: all {len(areas)} areas work" + (", with a couple of limits to know about." if any(a["status"] == "limited" for a in areas) else ".")
    else:
        spoken = "; ".join(f"{a['title']} — {a['fix'] or a['detail']}" for a in needs[:3])
        summary = (f"{device} is ready in {len(good)} of {len(areas)} areas. Needs attention: {spoken}"
                   + (f"; and {len(needs) - 3} more." if len(needs) > 3 else "."))
    return {"kind": kind, "device": device, "areas": areas, "ready": len(good), "total": len(areas),
            "needs": [a["key"] for a in needs], "summary": summary}
