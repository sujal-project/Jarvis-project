"""
Laptop Agent — runs persistently on your Acer Aspire Lite.

Connects to the AWS brain server over Socket.IO, joins the "laptop" room,
and listens for a single "jarvis_action" event, dispatching on the action
name. Streams each result back via "action_result".

Safety/consent notes:
- Webcam/screenshot capture runs without a preview window — that's normal
  for programmatic capture (same as any anti-theft tool), not something
  hidden from you. Your webcam's physical LED still lights up when active;
  this software cannot and should not suppress that.
- "clear_temp" only clears standard OS temp/cache/recycle-bin locations —
  it is disk cleanup, not evidence destruction.
- Run this only on a machine you own, under an account you control.
"""
import os
import re
import sys
import io
import time
import glob
import base64
import shutil
import platform
import subprocess
import tempfile
import zipfile
import threading
import types
import socketio
import requests
from dotenv import load_dotenv

load_dotenv()
import device_auth      # this laptop's own name / id / secret (paired), or the shared secret (old setups)

BRAIN_URL = os.getenv("BRAIN_URL")
BRAIN_SHARED_SECRET = device_auth.secret()      # the laptop's own secret if paired, else the shared one
PROJECT_DIR = os.getenv("PROJECT_DIR", os.path.expanduser("~/projects/current"))
DOWNLOADS_DIR = os.getenv("DOWNLOADS_DIR", os.path.expanduser("~/Downloads"))
RESUME_PATH = os.getenv("RESUME_PATH", os.path.expanduser("~/Documents/resume.pdf"))

sio = socketio.Client()
IS_WINDOWS = platform.system() == "Windows"


@sio.event
def connect():
    print("Connected to brain server.")
    sio.emit("register", {"room": "laptop", "device_id": device_auth.device_id(), "name": device_auth.device_name()})


@sio.event
def disconnect():
    print("Disconnected. Will retry automatically.")


_local = threading.local()   # which request this thread is answering


def _result(action, ok, **extra):
    payload = {"action": action, "ok": ok, **extra}
    rid = getattr(_local, "req_id", None)
    if rid:
        payload["req_id"] = rid          # lets the brain match the answer to your question
    _local.emitted = True
    sio.emit("action_result", payload)


def _run(cmd, action):
    try:
        result = subprocess.run(cmd, capture_output=True, text=True, timeout=30)
        _result(action, result.returncode == 0, output=(result.stdout or result.stderr)[:2000])
    except Exception as e:
        _result(action, False, error=str(e))


@sio.on("jarvis_action")
def on_action(data):
    if not isinstance(data, dict):
        return                      # broken order from the server: ignore it instead of crashing the listener
    action = data.get("action")
    _local.req_id = data.get("req_id")
    _local.emitted = False
    handler = HANDLERS.get(action)
    try:
        if handler:
            handler(data)
        else:
            _result(action, False, error="no handler for this action on the laptop agent",
                    speak="The laptop doesn't know how to do that yet, sir.")
    except Exception as e:  # noqa: BLE001  — never fail silently
        _result(action, False, error=str(e), speak=f"That failed on the laptop, sir: {str(e)[:120]}")
    finally:
        if not getattr(_local, "emitted", False):
            _result(action, True)   # handler finished without reporting: treat as done


# --- Handlers ---------------------------------------------------------------

def h_open_vscode(data):
    cmd = ["code"] if not IS_WINDOWS else ["cmd", "/c", "code"]
    try:
        subprocess.Popen(cmd)
        _result("open_vscode", True)
    except FileNotFoundError:
        _result("open_vscode", False, error="'code' not found on PATH")


def h_open_spotify(data):
    try:
        if IS_WINDOWS:
            os.startfile("spotify")
        else:
            subprocess.Popen(["spotify"])
        _result("open_spotify", True)
    except Exception as e:
        _result("open_spotify", False, error=str(e))


def h_open_app_laptop(data):
    """
    Opens ANY named app, not just the fixed list above — this is the
    generic launcher. Best-effort across Windows/Mac/Linux, since there's
    no single universal "open app by name" command:
      - Windows: `start` can launch anything with a registered App Path
        (most installed apps register one) or that's on PATH.
      - Mac: `open -a "AppName"` is the standard way.
      - Linux: apps are usually launched by their lowercase binary name.
    If the exact name Jarvis heard doesn't match how the app registered
    itself, this can fail — there's no way to guarantee every app name
    works without you telling me the exact ones you use most, which I can
    then hardcode a fallback for.
    """
    app_name = data.get("app_name", "").strip()
    if not app_name:
        _result("open_app_laptop", False, error="no app name understood")
        return
    # The name came from a speech-to-text + LLM chain, so it is untrusted
    # text. Allow only plain app-name characters — this blocks things like
    # "notepad & del ..." — and never hand it to a shell.
    if not re.fullmatch(r"[\w .+\-]{1,60}", app_name):
        _result("open_app_laptop", False, error="that app name has characters I won't launch", app_name=app_name)
        return
    try:
        if IS_WINDOWS:
            os.startfile(app_name)
        elif sys.platform == "darwin":
            subprocess.Popen(["open", "-a", app_name])
        else:
            subprocess.Popen([app_name.lower().replace(" ", "-")])
        _result("open_app_laptop", True, app_name=app_name)
    except Exception as e:
        _result("open_app_laptop", False, error=str(e), app_name=app_name)


def h_search_in_app_laptop(data):
    """Opens a search inside a named app/website in the default browser —
    the URL itself was already built server-side (see app_search.py), so
    this just has to open it."""
    import webbrowser

    url = data.get("url")
    if not url:
        _result("search_in_app_laptop", False, error="couldn't work out the app or search term")
        return
    if not str(url).lower().startswith(("http://", "https://")):      # never open file:, javascript: or other schemes
        _result("search_in_app_laptop", False, error="that link type isn't allowed")
        return
    webbrowser.open(url)
    _result("search_in_app_laptop", True, url=url)


def h_open_terminal(data):
    cmd = ["cmd"] if IS_WINDOWS else ["x-terminal-emulator"]
    try:
        subprocess.Popen(cmd)
        _result("open_terminal", True)
    except Exception as e:
        _result("open_terminal", False, error=str(e))


def h_open_browser(data):
    import webbrowser

    webbrowser.open("about:blank")
    _result("open_browser", True)


def h_close_editors(data):
    proc = "Code.exe" if IS_WINDOWS else "code"
    cmd = ["taskkill", "/IM", proc, "/F"] if IS_WINDOWS else ["pkill", "-f", proc]
    _run(cmd, "close_editors")


def h_docker_up(data):
    _run(["docker", "compose", "-f", os.path.join(PROJECT_DIR, "docker-compose.yml"), "up", "-d"], "docker_up")


def h_docker_down(data):
    _run(["docker", "compose", "-f", os.path.join(PROJECT_DIR, "docker-compose.yml"), "down"], "docker_down")


def h_docker_status(data):
    _run(["docker", "ps", "--format", "{{.Names}}: {{.Status}}"], "docker_status")


def h_run_tests(data):
    _run(["python", "-m", "pytest"], "run_tests")


def h_run_build(data):
    """Tries the build tool that matches whatever's in PROJECT_DIR."""
    if os.path.exists(os.path.join(PROJECT_DIR, "package.json")):
        cmd = ["npm", "run", "build"]
    elif os.path.exists(os.path.join(PROJECT_DIR, "pom.xml")):
        cmd = ["mvn", "-f", PROJECT_DIR, "package"]
    elif os.path.exists(os.path.join(PROJECT_DIR, "go.mod")):
        cmd = ["go", "build", "./..."]
    elif os.path.exists(os.path.join(PROJECT_DIR, "Makefile")):
        cmd = ["make", "-C", PROJECT_DIR]
    else:
        _result("run_build", False, error="no recognized build file (package.json/pom.xml/go.mod/Makefile) in PROJECT_DIR")
        return
    _run(cmd, "run_build")


def h_ping_check(data):
    import time
    import urllib.request

    start = time.time()
    try:
        urllib.request.urlopen(f"{BRAIN_URL}/healthz", timeout=5)
        latency_ms = round((time.time() - start) * 1000)
        _result("ping_check", True, latency_ms=latency_ms)
    except Exception as e:
        _result("ping_check", False, error=str(e))


def h_git_log(data):
    _run(["git", "-C", PROJECT_DIR, "log", "-5", "--oneline"], "git_log")


def h_git_push(data):
    _run(["git", "-C", PROJECT_DIR, "push"], "git_push")


def h_clear_temp(data):
    cleared = 0
    for path in [tempfile.gettempdir()]:
        for f in glob.glob(os.path.join(path, "*")):
            try:
                os.remove(f) if os.path.isfile(f) else shutil.rmtree(f, ignore_errors=True)
                cleared += 1
            except Exception:
                pass
    _result("clear_temp", True, cleared_items=cleared)


def h_check_memory(data):
    try:
        import psutil

        vm = psutil.virtual_memory()
        _result("check_memory", True, used_percent=vm.percent, available_gb=round(vm.available / 1e9, 1))
    except ImportError:
        _result("check_memory", False, error="pip install psutil for this command")


def h_check_disk(data):
    total, used, free = shutil.disk_usage("/")
    _result("check_disk", True, free_gb=round(free / 1e9, 1), total_gb=round(total / 1e9, 1))


def h_reboot_laptop(data):
    cmd = ["shutdown", "/r", "/t", "5"] if IS_WINDOWS else ["shutdown", "-r", "+1"]
    _run(cmd, "reboot_laptop")


def h_sleep_agent(data):
    cmd = ["rundll32.exe", "powrprof.dll,SetSuspendState", "0,1,0"] if IS_WINDOWS else ["systemctl", "suspend"]
    # Answer FIRST. Once the laptop is asleep nothing can be sent, so the old order left the server (and the listener)
    # waiting two minutes for a reply that could never arrive.
    _result("sleep_agent", True, output="going to sleep")
    threading.Timer(2.0, lambda: subprocess.Popen(cmd)).start()


def h_text_to_file(data):
    text = data.get("raw_text", "")
    path = os.path.join(DOWNLOADS_DIR, "jarvis_note.txt")
    with open(path, "a") as f:
        f.write(text + "\n")
    _result("text_to_file", True, saved_to=path)


def h_list_downloads(data):
    files = sorted(glob.glob(os.path.join(DOWNLOADS_DIR, "*")), key=os.path.getmtime, reverse=True)[:10]
    _result("list_downloads", True, files=[os.path.basename(f) for f in files])


def h_backup_workspace(data):
    out_path = os.path.join(tempfile.gettempdir(), "workspace_backup.zip")
    with zipfile.ZipFile(out_path, "w", zipfile.ZIP_DEFLATED) as zf:
        for root, _, files in os.walk(PROJECT_DIR):
            for file in files:
                full = os.path.join(root, file)
                zf.write(full, os.path.relpath(full, PROJECT_DIR))
    _result("backup_workspace", True, backup_path=out_path)


def h_capture_webcam(data):
    import cv2

    cam = cv2.VideoCapture(0)
    ok, frame = cam.read()
    cam.release()
    if not ok:
        _result("capture_webcam", False)
        return
    _, buffer = cv2.imencode(".jpg", frame)
    img_b64 = base64.b64encode(buffer).decode()
    payload = {"action": "capture_webcam", "ok": True, "image_base64": img_b64}
    if data.get("chain"):
        payload["chain"] = data["chain"]
    sio.emit("action_result", payload)


def h_capture_screen(data):
    import pyautogui

    screenshot = pyautogui.screenshot()
    buf = io.BytesIO()
    screenshot.save(buf, format="PNG")
    img_b64 = base64.b64encode(buf.getvalue()).decode()
    payload = {"action": "capture_screen", "ok": True, "image_base64": img_b64}
    if data.get("chain"):
        payload["chain"] = data["chain"]
    sio.emit("action_result", payload)


def h_type_text(data):
    """Section 18: PyAutoGUI 'simulates keyboard strokes'. Extracts whatever
    follows a 'type'/'write' cue in the spoken text and types it out."""
    import pyautogui

    text = data.get("raw_text", "")
    for cue in ("type ", "write "):
        idx = text.lower().find(cue)
        if idx != -1:
            to_type = text[idx + len(cue):].strip()
            pyautogui.write(to_type, interval=0.02)
            _result("type_text", True, typed=to_type)
            return
    _result("type_text", False, error="couldn't find a 'type ...' / 'write ...' phrase to extract")


def h_mouse_control(data):
    """Section 18: PyAutoGUI 'controls mouse movements remotely'.
    Deliberately conservative — voice isn't a precise pointing device, so
    this only supports coarse, safe moves/clicks, not arbitrary coordinates."""
    import pyautogui

    text = data.get("raw_text", "").lower()
    screen_w, screen_h = pyautogui.size()

    if "double click" in text:
        pyautogui.doubleClick()
        _result("mouse_control", True, action="double_click")
    elif "right click" in text:
        pyautogui.rightClick()
        _result("mouse_control", True, action="right_click")
    elif "click" in text:
        pyautogui.click()
        _result("mouse_control", True, action="click")
    elif "center" in text or "centre" in text:
        pyautogui.moveTo(screen_w // 2, screen_h // 2, duration=0.3)
        _result("mouse_control", True, action="move_center")
    elif "top left" in text:
        pyautogui.moveTo(10, 10, duration=0.3)
        _result("mouse_control", True, action="move_top_left")
    elif "top right" in text:
        pyautogui.moveTo(screen_w - 10, 10, duration=0.3)
        _result("mouse_control", True, action="move_top_right")
    else:
        _result("mouse_control", False, error="no recognized mouse instruction (click/double click/right click/center/top left/top right)")


def h_secure_perimeter(data):
    # Section 20: "silently hijacks the camera, grabs the screen data" — both, together.
    h_capture_webcam({"chain": "secure_perimeter"})
    h_capture_screen({"chain": "secure_perimeter"})


def h_describe_webcam(data):
    # Same webcam capture, tagged so the brain server knows to run vision
    # AI on the result instead of just forwarding the raw photo.
    h_capture_webcam({"chain": "vision_request"})


def h_describe_screen(data):
    h_capture_screen({"chain": "vision_request"})


def h_send_resume_to_phone(data):
    if not os.path.exists(RESUME_PATH):
        _result("send_resume_to_phone", False, error=f"resume not found at {RESUME_PATH}")
        return
    with open(RESUME_PATH, "rb") as f:
        file_b64 = base64.b64encode(f.read()).decode()
    sio.emit("file_transfer", {"target_room": "phone", "filename": "resume.pdf", "file_base64": file_b64})
    _result("send_resume_to_phone", True)


def h_edit_existing_file_laptop(data):
    """
    Real file editing: finds the named file in Downloads, sends it to the
    brain server to have its actual content revised by DeepSeek, and saves
    the result as a new file (never overwrites the original — safer than
    silently replacing something you might still need).
    """
    filename = data.get("filename", "").strip()
    instruction = data.get("edit_instruction", "")
    if not filename:
        _result("edit_existing_file_laptop", False, error="no filename understood")
        return

    matches = glob.glob(os.path.join(DOWNLOADS_DIR, f"*{filename}*"))
    if not matches:
        _result("edit_existing_file_laptop", False, error=f"couldn't find a file matching '{filename}' in Downloads")
        return
    file_path = matches[0]

    try:
        with open(file_path, "rb") as f:
            file_b64 = base64.b64encode(f.read()).decode()
        resp = requests.post(
            f"{BRAIN_URL}/documents/edit_existing",
            headers=device_auth.headers({"Content-Type": "application/json"}),
            json={"file_base64": file_b64, "filename": os.path.basename(file_path), "instruction": instruction},
            timeout=60,
        )
        resp.raise_for_status()
        result = resp.json()
        new_bytes = base64.b64decode(result["file_base64"])
        stem, ext = os.path.splitext(result["filename"])
        new_path = os.path.join(DOWNLOADS_DIR, f"{stem}_edited{ext}")
        with open(new_path, "wb") as f:
            f.write(new_bytes)
        _result("edit_existing_file_laptop", True, saved_to=new_path)
    except Exception as e:
        _result("edit_existing_file_laptop", False, error=str(e))


@sio.on("file_transfer")
def on_file_transfer(data):
    """Receives a file pushed from the phone (e.g. resume phone->laptop)."""
    filename = data.get("filename", "incoming_file")
    file_b64 = data.get("file_base64", "")
    # basename() stops a name like "../../x" from escaping the folder.
    filename = os.path.basename(filename) or "incoming_file"
    folder = os.path.join(DOWNLOADS_DIR, "JarvisTransfer")
    os.makedirs(folder, exist_ok=True)
    dest = os.path.join(folder, filename)
    with open(dest, "wb") as f:
        f.write(base64.b64decode(file_b64))
    _local.req_id = None
    _result("file_received", True, saved_to=dest, speak=f"{filename} has arrived on the laptop, sir.")


HANDLERS = {
    "open_vscode": h_open_vscode,
    "open_spotify": h_open_spotify,
    "open_app_laptop": h_open_app_laptop,
    "search_in_app_laptop": h_search_in_app_laptop,
    "edit_existing_file_laptop": h_edit_existing_file_laptop,
    "open_terminal": h_open_terminal,
    "open_browser": h_open_browser,
    "close_editors": h_close_editors,
    "docker_up": h_docker_up,
    "docker_down": h_docker_down,
    "docker_status": h_docker_status,
    "run_tests": h_run_tests,
    "run_build": h_run_build,
    "ping_check": h_ping_check,
    "git_log": h_git_log,
    "git_push": h_git_push,
    "clear_temp": h_clear_temp,
    "check_memory": h_check_memory,
    "check_disk": h_check_disk,
    "reboot_laptop": h_reboot_laptop,
    "sleep_agent": h_sleep_agent,
    "text_to_file": h_text_to_file,
    "list_downloads": h_list_downloads,
    "backup_workspace": h_backup_workspace,
    "capture_webcam": h_capture_webcam,
    "capture_screen": h_capture_screen,
    "secure_perimeter": h_secure_perimeter,
    "describe_webcam": h_describe_webcam,
    "describe_screen": h_describe_screen,
    "send_resume_to_phone": h_send_resume_to_phone,
    "type_text": h_type_text,
    "mouse_control": h_mouse_control,
}


# ----------------------------------------------------------------- extras
import laptop_extras  # noqa: E402

_ctx = types.SimpleNamespace(
    result=_result, sio=sio, PROJECT_DIR=PROJECT_DIR, DOWNLOADS_DIR=DOWNLOADS_DIR,
    BRAIN_URL=BRAIN_URL, SECRET=BRAIN_SHARED_SECRET,
)
HANDLERS.update(laptop_extras.build(_ctx))
# Older chain handlers (secure_perimeter, describe_*) look these names up when
# they run, so point them at the new versions that save pictures and report.
h_capture_webcam = HANDLERS["capture_webcam"]
h_capture_screen = HANDLERS["capture_screen"]


def _connect():
    """Keeps trying until the server is reachable. At login Wi-Fi is often not up yet; without this the agent
    would crash once and (on Windows) never be restarted."""
    delay = 3
    while True:
        try:
            sio.connect(BRAIN_URL, headers=device_auth.headers(), auth=device_auth.socket_auth())
            return
        except Exception as e:  # noqa: BLE001
            print(f"Could not reach the brain yet ({str(e)[:120]}); trying again in {delay}s")
            time.sleep(delay)
            delay = min(delay * 2, 60)


@sio.on("speak_result")
def on_speak_result(data):
    """The brain wants this device's speaker to say something (late results,
    'play replies on both devices', 'switch the speaker to the laptop')."""
    if data.get("audio_base64"):
        laptop_extras.play_audio_b64(data["audio_base64"])
    elif data.get("text"):
        print("Jarvis:", data["text"])


@sio.on("reregister")
def on_reregister(_data=None):
    sio.emit("register", {"room": "laptop", "device_id": device_auth.device_id(), "name": device_auth.device_name()})


@sio.on("reconnect_link")
def on_reconnect_link(_data=None):
    """'Reset the link between the laptop agent and the hub.'"""
    def _redo():
        try:
            sio.disconnect()
            time.sleep(1.5)
            _connect()
        except Exception as e:  # noqa: BLE001
            print("reconnect failed:", e)
    threading.Thread(target=_redo, daemon=True).start()


@sio.on("force_disconnect")
def on_force_disconnect(_data=None):
    print("Brain asked this session to disconnect; reconnecting shortly.")


if __name__ == "__main__":
    # Secret goes both ways (header + auth payload); the server accepts either.
    _connect()
    sio.wait()
