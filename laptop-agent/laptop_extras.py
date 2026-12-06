"""
Laptop actions added after the command audit. Every handler reports a
`speak` sentence with the REAL outcome (counts, sizes, container names,
errors), which the brain reads back to you — before, most laptop actions
only said "done" and failures were silent.

Windows is the primary target (your Acer); each action has a sensible
Linux/macOS fallback where one exists. build(ctx) returns {action: handler}.
"""
import os
import re
import io
import sys
import json
import time
import glob
import socket
import base64
import shutil
import hashlib
import zipfile
import platform
import tempfile
import subprocess
import webbrowser
from datetime import datetime

IS_WIN = platform.system() == "Windows"
IS_MAC = platform.system() == "Darwin"
HOME = os.path.expanduser("~")
CTX = None  # set by build()


# ----------------------------------------------------------------- tiny helpers
def _ok(action, text, **extra):
    CTX.result(action, True, speak=text, **extra)


def _fail(action, text, **extra):
    CTX.result(action, False, error=text, speak=text, **extra)


def _run(cmd, timeout=30, shell=False, cwd=None):
    """-> (returncode, stdout+stderr). Never raises."""
    try:
        p = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout, shell=shell, cwd=cwd)
        return p.returncode, ((p.stdout or "") + (p.stderr or "")).strip()
    except FileNotFoundError:
        return 127, "command not found"
    except subprocess.TimeoutExpired:
        return 124, "timed out"
    except Exception as e:  # noqa: BLE001
        return 1, str(e)


def _ps(script, timeout=20):
    return _run(["powershell", "-NoProfile", "-NonInteractive", "-Command", script], timeout=timeout)


def _open_path(target):
    """Open a file/folder/URL with the OS default handler."""
    if IS_WIN:
        os.startfile(target)  # noqa: S606
    elif IS_MAC:
        subprocess.Popen(["open", target])
    else:
        subprocess.Popen(["xdg-open", target])


def _human(n):
    for unit in ("B", "KB", "MB", "GB", "TB"):
        if n < 1024 or unit == "TB":
            return f"{n:.0f} {unit}" if unit == "B" else f"{n:.1f} {unit}"
        n /= 1024


def _press(*keys):
    import pyautogui
    if len(keys) == 1:
        pyautogui.press(keys[0])
    else:
        pyautogui.hotkey(*keys)


def _dirs():
    return {
        "downloads": CTX.DOWNLOADS_DIR,
        "documents": os.path.join(HOME, "Documents"),
        "desktop": os.path.join(HOME, "Desktop"),
        "pictures": os.path.join(HOME, "Pictures"),
        "music": os.path.join(HOME, "Music"),
        "videos": os.path.join(HOME, "Videos"),
        "project": CTX.PROJECT_DIR,
    }


def _transfer_dir():
    d = os.path.join(CTX.DOWNLOADS_DIR, "JarvisTransfer")
    os.makedirs(d, exist_ok=True)
    return d


def _walk_files(roots, limit_s=15, max_files=60000):
    t0, n = time.time(), 0
    skip = {"node_modules", ".git", "venv", ".venv", "__pycache__", "AppData", "$Recycle.Bin", "Library"}
    for root in roots:
        if not os.path.isdir(root):
            continue
        for dp, dns, fns in os.walk(root):
            dns[:] = [d for d in dns if d not in skip and not d.startswith(".")]
            for fn in fns:
                n += 1
                if n > max_files or time.time() - t0 > limit_s:
                    return
                yield os.path.join(dp, fn)


def _scan_roots():
    d = _dirs()
    return [d["downloads"], d["documents"], d["desktop"], d["pictures"], os.path.join(HOME, "Videos"), d["project"]]


def _dir_size(path):
    total = 0
    for dp, _dn, fns in os.walk(path):
        for fn in fns:
            try:
                total += os.path.getsize(os.path.join(dp, fn))
            except OSError:
                pass
    return total


def _clear_dir(path):
    """Deletes the CONTENTS of a folder. Returns bytes freed."""
    freed = 0
    if not os.path.isdir(path):
        return 0
    for name in os.listdir(path):
        p = os.path.join(path, name)
        try:
            if os.path.isdir(p) and not os.path.islink(p):
                freed += _dir_size(p)
                shutil.rmtree(p, ignore_errors=True)
            else:
                freed += os.path.getsize(p)
                os.remove(p)
        except OSError:
            pass
    return freed


# ----------------------------------------------------------------- audio / playback
def play_audio_b64(b64):
    try:
        raw = base64.b64decode(b64)
        fd, path = tempfile.mkstemp(suffix=".wav")
        os.close(fd)
        with open(path, "wb") as f:
            f.write(raw)
        if IS_WIN:
            import winsound
            winsound.PlaySound(path, winsound.SND_FILENAME)
        else:
            from playsound import playsound
            playsound(path)
        os.remove(path)
    except Exception as e:  # noqa: BLE001
        print("could not play audio:", e)


# ----------------------------------------------------------------- volume / brightness
def _volume_iface():
    from ctypes import cast, POINTER
    from comtypes import CLSCTX_ALL
    from pycaw.pycaw import AudioUtilities, IAudioEndpointVolume
    dev = AudioUtilities.GetSpeakers()
    try:
        return dev.EndpointVolume  # newer pycaw
    except AttributeError:
        iface = dev.Activate(IAudioEndpointVolume._iid_, CLSCTX_ALL, None)
        return cast(iface, POINTER(IAudioEndpointVolume))


def get_volume():
    """0-100 or None."""
    try:
        if IS_WIN:
            return round(_volume_iface().GetMasterVolumeLevelScalar() * 100)
        if IS_MAC:
            rc, out = _run(["osascript", "-e", "output volume of (get volume settings)"])
            return int(out) if rc == 0 else None
        rc, out = _run("amixer get Master | grep -o '[0-9]*%' | head -1", shell=True)
        return int(out.strip("%")) if rc == 0 and out else None
    except Exception:  # noqa: BLE001
        return None


def set_volume(pct):
    pct = max(0, min(100, int(pct)))
    try:
        if IS_WIN:
            vol = _volume_iface()
            vol.SetMute(0, None)
            vol.SetMasterVolumeLevelScalar(pct / 100.0, None)
            return True
        if IS_MAC:
            return _run(["osascript", "-e", f"set volume output volume {pct}"])[0] == 0
        return _run(["amixer", "-q", "set", "Master", f"{pct}%"])[0] == 0
    except Exception:  # noqa: BLE001
        pass
    try:  # fallback: keyboard keys, 2% per press
        for _ in range(50):
            _press("volumedown")
        for _ in range(pct // 2):
            _press("volumeup")
        return True
    except Exception:  # noqa: BLE001
        return False


def set_mute(on):
    try:
        if IS_WIN:
            _volume_iface().SetMute(1 if on else 0, None)
            return True
        if IS_MAC:
            return _run(["osascript", "-e", f"set volume output muted {'true' if on else 'false'}"])[0] == 0
        return _run(["amixer", "-q", "set", "Master", "mute" if on else "unmute"])[0] == 0
    except Exception:  # noqa: BLE001
        pass
    try:
        _press("volumemute")  # toggles; best effort
        return True
    except Exception:  # noqa: BLE001
        return False


def get_brightness():
    try:
        import screen_brightness_control as sbc
        v = sbc.get_brightness()
        return int(v[0] if isinstance(v, list) else v)
    except Exception:  # noqa: BLE001
        pass
    if IS_WIN:
        rc, out = _ps("(Get-CimInstance -Namespace root/WMI -ClassName WmiMonitorBrightness).CurrentBrightness")
        if rc == 0 and out.strip().isdigit():
            return int(out.strip())
    return None


def set_brightness(pct):
    pct = max(0, min(100, int(pct)))
    try:
        import screen_brightness_control as sbc
        sbc.set_brightness(pct)
        return True
    except Exception:  # noqa: BLE001
        pass
    if IS_WIN:
        rc, _ = _ps(f"(Get-WmiObject -Namespace root/WMI -Class WmiMonitorBrightnessMethods).WmiSetBrightness(1,{pct})")
        return rc == 0
    if not IS_MAC:
        return _run(["brightnessctl", "set", f"{pct}%"])[0] == 0
    return False


# ----------------------------------------------------------------- app launching
APP_ALIASES = {
    "file manager": "explorer.exe", "file explorer": "explorer.exe", "explorer": "explorer.exe", "files": "explorer.exe",
    "task manager": "taskmgr", "taskmgr": "taskmgr",
    "system settings": "ms-settings:", "settings": "ms-settings:", "system setting": "ms-settings:",
    "control panel": "control", "control": "control",
    "calculator": "calc", "calc": "calc",
    "notes": "notepad", "notes app": "notepad", "notepad": "notepad", "note": "notepad",
    "email": "mailto:", "email client": "mailto:", "mail": "mailto:",
    "calendar": "outlookcal:", "my calendar": "outlookcal:",
    "command prompt": "cmd", "powershell": "powershell",
    "chrome": "chrome", "google chrome": "chrome", "edge": "msedge", "microsoft edge": "msedge", "firefox": "firefox",
    "paint": "mspaint", "snipping tool": "snippingtool",
}
DB_MANAGERS = ["dbeaver", "mysql workbench", "pgadmin", "heidisql", "datagrip", "azure data studio", "sql server management"]


def _start_menu_find(name):
    """Finds a Start-Menu shortcut whose name contains `name` (fuzzy)."""
    if not IS_WIN:
        return None
    roots = [os.path.join(os.environ.get("ProgramData", r"C:\ProgramData"), r"Microsoft\Windows\Start Menu\Programs"),
             os.path.join(os.environ.get("APPDATA", ""), r"Microsoft\Windows\Start Menu\Programs")]
    want = re.sub(r"[^a-z0-9]", "", name.lower())
    best = None
    for root in roots:
        for dp, _dn, fns in os.walk(root):
            for fn in fns:
                if not fn.lower().endswith(".lnk"):
                    continue
                stem = re.sub(r"[^a-z0-9]", "", fn[:-4].lower())
                if stem == want:
                    return os.path.join(dp, fn)
                if want and want in stem and (best is None or len(stem) < len(best[0])):
                    best = (stem, os.path.join(dp, fn))
    return best[1] if best else None


def launch_app(name):
    """-> (ok, what_was_opened)"""
    name = (name or "").strip().lower()
    if not name:
        return False, ""
    if not re.fullmatch(r"[\w .+\-]{1,60}", name):
        return False, name
    if name in ("database manager", "database", "db manager", "sql client"):
        for cand in DB_MANAGERS:
            ok, what = launch_app(cand)
            if ok:
                return True, what
        return False, name
    if name == "calendar" or name == "my calendar":
        try:
            _open_path("outlookcal:")
            return True, "your calendar"
        except Exception:  # noqa: BLE001
            webbrowser.open("https://calendar.google.com")
            return True, "Google Calendar"
    target = APP_ALIASES.get(name)
    if target:
        try:
            _open_path(target)
            return True, name
        except Exception:  # noqa: BLE001
            pass
    lnk = _start_menu_find(name)
    if lnk:
        try:
            _open_path(lnk)
            return True, os.path.splitext(os.path.basename(lnk))[0]
        except Exception:  # noqa: BLE001
            pass
    try:
        if IS_WIN:
            os.startfile(name)  # noqa: S606  (App Paths lookup, e.g. 'chrome')
            return True, name
        if IS_MAC:
            return (_run(["open", "-a", name])[0] == 0), name
        exe = shutil.which(name) or shutil.which(name.replace(" ", "-"))
        if exe:
            subprocess.Popen([exe])
            return True, name
    except Exception:  # noqa: BLE001
        pass
    return False, name


# ----------------------------------------------------------------- docker
def _docker(args, timeout=60, cwd=None):
    return _run(["docker"] + args, timeout=timeout, cwd=cwd)


def _compose_dir():
    for name in ("docker-compose.yml", "docker-compose.yaml", "compose.yml", "compose.yaml"):
        if os.path.exists(os.path.join(CTX.PROJECT_DIR, name)):
            return CTX.PROJECT_DIR
    return None


_NAME_HINTS = {
    "database": ["mysql", "postgres", "mariadb", "mongo", "db", "database", "sql"],
    "db": ["mysql", "postgres", "mariadb", "mongo", "db", "database", "sql"],
    "sandbox": ["sandbox", "test", "testing", "db", "mysql", "postgres"],
    "flask": ["flask", "api", "backend", "web", "app"],
    "spring boot": ["spring", "boot", "api", "backend", "java", "app"],
    "spring": ["spring", "boot", "api", "backend", "java", "app"],
    "backend": ["backend", "api", "server", "app", "flask", "spring"],
    "frontend": ["frontend", "web", "ui", "next", "react"],
}


def _find_container(name, include_stopped=True):
    args = ["ps", "--format", "{{.Names}}"]
    if include_stopped:
        args.insert(1, "-a")
    rc, out = _docker(args)
    if rc != 0:
        return None, out
    names = [n for n in out.splitlines() if n.strip()]
    name = (name or "").lower().strip()
    if not name:
        return (names[0] if names else None), ""
    hints = _NAME_HINTS.get(name, [name])
    for h in hints:
        for n in names:
            if h in n.lower():
                return n, ""
    return None, ""


def _docker_missing(action, out):
    if out and ("not found" in out.lower() or "cannot connect" in out.lower() or "error during connect" in out.lower() or "is the docker daemon running" in out.lower()):
        _fail(action, "Docker isn't running or isn't installed, sir. Say 'start Docker' first.")
        return True
    return False


def h_docker_status(d):
    rc, out = _docker(["ps", "--format", "{{.Names}}|{{.Status}}"])
    if _docker_missing("docker_status", out):
        return
    if rc != 0:
        _fail("docker_status", f"Docker returned an error, sir: {out[:120]}")
        return
    rows = [r.split("|", 1) for r in out.splitlines() if "|" in r]
    if not rows:
        _ok("docker_status", "No containers are running, sir.", output=out)
        return
    parts = [f"{n} is {s.lower()}" for n, s in rows[:6]]
    more = f", plus {len(rows) - 6} more" if len(rows) > 6 else ""
    _ok("docker_status", f"{len(rows)} container{'s' if len(rows) != 1 else ''} running: " + "; ".join(parts) + more + ".", output=out)


def h_docker_container_status(d):
    name = d.get("name", "")
    rc, out = _docker(["ps", "-a", "--format", "{{.Names}}|{{.Status}}"])
    if _docker_missing("docker_container_status", out):
        return
    cname, _ = _find_container(name)
    if not cname:
        _fail("docker_container_status", f"I can't find a container matching {name or 'that'}, sir.")
        return
    status = next((r.split("|", 1)[1] for r in out.splitlines() if r.startswith(cname + "|")), "unknown")
    running = status.lower().startswith("up")
    _ok("docker_container_status", f"Yes, {cname} is running — {status.lower()}." if running else f"No, {cname} is not running — {status.lower()}.", output=out)


def h_docker_up(d):
    cd = _compose_dir()
    if not cd:
        _fail("docker_up", f"There's no docker-compose file in {CTX.PROJECT_DIR}, sir.")
        return
    rc, out = _docker(["compose", "up", "-d"], timeout=300, cwd=cd)
    if _docker_missing("docker_up", out):
        return
    if rc != 0:
        _fail("docker_up", f"Compose failed, sir: {out.splitlines()[-1][:140] if out else 'unknown error'}")
        return
    _, ps = _docker(["compose", "ps", "--format", "{{.Name}}|{{.Status}}"], cwd=cd)
    n = len([l for l in ps.splitlines() if "|" in l])
    _ok("docker_up", f"Compose is up, sir — {n} service{'s' if n != 1 else ''} running." if n else "Compose is up, sir.", output=out[-1500:])


def h_docker_down(d):
    cd = _compose_dir()
    if not cd:
        _fail("docker_down", f"There's no docker-compose file in {CTX.PROJECT_DIR}, sir.")
        return
    rc, out = _docker(["compose", "down"], timeout=180, cwd=cd)
    if _docker_missing("docker_down", out):
        return
    _ok("docker_down", "The compose project is down, sir." if rc == 0 else f"Compose down failed, sir: {out[-120:]}") if rc == 0 else _fail("docker_down", f"Compose down failed, sir: {out[-120:]}")


def h_docker_stop_all(d):
    rc, out = _docker(["ps", "-q"])
    if _docker_missing("docker_stop_all", out):
        return
    ids = out.split()
    if not ids:
        _ok("docker_stop_all", "No containers were running, sir.")
        return
    rc, out = _docker(["stop"] + ids, timeout=120)
    _ok("docker_stop_all", f"Stopped {len(ids)} container{'s' if len(ids) != 1 else ''}, sir.") if rc == 0 else _fail("docker_stop_all", f"Couldn't stop them all, sir: {out[-120:]}")


def _container_action(action, verb, past):
    def handler(d):
        name = d.get("name", "")
        if not name:
            _fail(action, "Which container do you mean, sir? Say its name — I won't guess.")
            return
        cname, err = _find_container(name)
        if err and _docker_missing(action, err):
            return
        if not cname:
            _fail(action, f"I can't find a container matching {name or 'that'}, sir. Start your compose project first.")
            return
        rc, out = _docker([verb, cname], timeout=120)
        _ok(action, f"{cname} {past}, sir.") if rc == 0 else _fail(action, f"Couldn't do that to {cname}, sir: {out[-120:]}")
    return handler


def h_docker_logs(d):
    name = d.get("name", "")
    if name:
        cname, err = _find_container(name, include_stopped=True)
        if not cname:
            _fail("docker_logs", f"I can't find a container matching {name}, sir.")
            return
        rc, out = _docker(["logs", "--tail", "15", cname])
    else:
        cd = _compose_dir()
        rc, out = _docker(["compose", "logs", "--tail", "15", "--no-color"], cwd=cd) if cd else (1, "no compose file")
    if _docker_missing("docker_logs", out):
        return
    lines = [l for l in out.splitlines() if l.strip()]
    if not lines:
        _ok("docker_logs", "The logs are empty, sir.", output=out)
        return
    _ok("docker_logs", "Latest log lines. " + " … ".join(l[-110:] for l in lines[-3:]), output=out[-3000:])


def h_docker_prune_images(d):
    rc, out = _docker(["image", "prune", "-af"], timeout=180)
    if _docker_missing("docker_prune_images", out):
        return
    m = re.search(r"reclaimed space:\s*([\d.]+\s*\w+)", out, re.I)
    _ok("docker_prune_images", f"Unused images removed, sir — reclaimed {m.group(1)}." if m else "Unused images removed, sir.") if rc == 0 else _fail("docker_prune_images", f"Prune failed, sir: {out[-100:]}")


def h_docker_prune_network(d):
    rc, out = _docker(["network", "prune", "-f"], timeout=60)
    if _docker_missing("docker_prune_network", out):
        return
    n = len([l for l in out.splitlines() if l.strip() and "Deleted" not in l and "WARNING" not in l and "Networks" not in l])
    _ok("docker_prune_network", f"Unused networks pruned, sir ({n} removed)." if n else "No unused networks to prune, sir.") if rc == 0 else _fail("docker_prune_network", f"Prune failed, sir: {out[-100:]}")


def h_docker_rebuild(d):
    cd = _compose_dir()
    if not cd:
        _fail("docker_rebuild", f"There's no docker-compose file in {CTX.PROJECT_DIR}, sir.")
        return
    service = ""
    name = (d.get("name") or "").lower()
    if name:
        rc, out = _docker(["compose", "config", "--services"], cwd=cd)
        services = out.split()
        for hint in _NAME_HINTS.get(name, [name]):
            service = next((s for s in services if hint in s.lower()), "")
            if service:
                break
    build = ["compose", "build"] + ([service] if service else [])
    rc, out = _docker(build, timeout=900, cwd=cd)
    if _docker_missing("docker_rebuild", out):
        return
    if rc != 0:
        _fail("docker_rebuild", f"The build failed, sir: {out.splitlines()[-1][:140] if out else 'unknown'}")
        return
    _docker(["compose", "up", "-d"] + ([service] if service else []), timeout=300, cwd=cd)
    _ok("docker_rebuild", f"Rebuilt {service or 'the project'} and restarted it, sir.")


def h_docker_stats(d):
    rc, out = _docker(["stats", "--no-stream", "--format", "{{.Name}}|{{.CPUPerc}}|{{.MemUsage}}"], timeout=40)
    if _docker_missing("docker_stats", out):
        return
    rows = [r.split("|") for r in out.splitlines() if r.count("|") == 2]
    if not rows:
        _ok("docker_stats", "No containers are running, sir.")
        return
    _ok("docker_stats", "; ".join(f"{n}: {c} CPU, {m.split('/')[0].strip()} memory" for n, c, m in rows[:5]) + ".", output=out)


def h_docker_start_engine(d):
    rc, out = _docker(["info", "--format", "{{.ServerVersion}}"], timeout=15)
    if rc == 0:
        _ok("docker_start_engine", "Docker is already running, sir.")
        return
    try:
        if IS_WIN:
            for p in (r"C:\Program Files\Docker\Docker\Docker Desktop.exe",
                      os.path.join(os.environ.get("ProgramFiles", ""), r"Docker\Docker\Docker Desktop.exe")):
                if os.path.exists(p):
                    subprocess.Popen([p])
                    _ok("docker_start_engine", "Starting Docker Desktop, sir. Give it a minute.")
                    return
            lnk = _start_menu_find("docker desktop")
            if lnk:
                _open_path(lnk)
                _ok("docker_start_engine", "Starting Docker Desktop, sir. Give it a minute.")
                return
        elif IS_MAC:
            subprocess.Popen(["open", "-a", "Docker"])
            _ok("docker_start_engine", "Starting Docker, sir.")
            return
        else:
            rc, out = _run(["systemctl", "start", "docker"])
            if rc == 0:
                _ok("docker_start_engine", "Docker service started, sir.")
                return
    except Exception as e:  # noqa: BLE001
        _fail("docker_start_engine", f"Couldn't start Docker, sir: {e}")
        return
    _fail("docker_start_engine", "I couldn't find Docker Desktop on this machine, sir.")


# ----------------------------------------------------------------- power / system
def h_lock_laptop(d):
    if IS_WIN:
        rc, out = _run(["rundll32.exe", "user32.dll,LockWorkStation"])
    elif IS_MAC:
        rc, out = _run(["pmset", "displaysleepnow"])
    else:
        rc, out = _run(["loginctl", "lock-session"])
    _ok("lock_laptop", "Workstation locked, sir.") if rc == 0 else _fail("lock_laptop", f"I couldn't lock it, sir: {out[:100]}")


def h_laptop_lock_state(d):
    if not IS_WIN:
        _fail("laptop_lock_state", "I can only read the lock state on Windows, sir.")
        return
    import ctypes
    h = ctypes.windll.user32.OpenInputDesktop(0, False, 0x0100)
    if h:
        ctypes.windll.user32.CloseDesktop(h)
        _ok("laptop_lock_state", "No, the laptop is unlocked, sir.", locked=False)
    else:
        _ok("laptop_lock_state", "Yes, the laptop is locked, sir.", locked=True)


def h_shutdown_laptop(d):
    cmd = ["shutdown", "/s", "/t", "5"] if IS_WIN else ["shutdown", "-h", "now"] if IS_MAC else ["systemctl", "poweroff"]
    rc, out = _run(cmd)
    _ok("shutdown_laptop", "Shutting down in five seconds, sir.") if rc == 0 else _fail("shutdown_laptop", f"Shutdown failed, sir: {out[:100]}")


def h_logout_laptop(d):
    cmd = ["shutdown", "/l"] if IS_WIN else ["pkill", "-KILL", "-u", os.environ.get("USER", "")] if not IS_MAC else ["osascript", "-e", 'tell application "System Events" to log out']
    rc, out = _run(cmd)
    _ok("logout_laptop", "Signing you out, sir.") if rc == 0 else _fail("logout_laptop", f"Couldn't sign out, sir: {out[:100]}")


def h_monitor_off(d):
    try:
        if IS_WIN:
            import ctypes
            ctypes.windll.user32.SendMessageW(0xFFFF, 0x0112, 0xF170, 2)
        elif IS_MAC:
            _run(["pmset", "displaysleepnow"])
        else:
            _run(["xset", "dpms", "force", "off"])
        _ok("monitor_off", "Screen off, sir.")
    except Exception as e:  # noqa: BLE001
        _fail("monitor_off", f"Couldn't switch the screen off, sir: {e}")


def h_laptop_mute(d):
    _ok("laptop_mute", "Laptop muted, sir.") if set_mute(True) else _fail("laptop_mute", "I couldn't reach the audio controls, sir. Install pycaw.")


def h_laptop_unmute(d):
    _ok("laptop_unmute", "Laptop sound is back, sir.") if set_mute(False) else _fail("laptop_unmute", "I couldn't reach the audio controls, sir. Install pycaw.")


def _volume_step(action, delta, word):
    def handler(d):
        cur = get_volume()
        target = max(0, min(100, (cur if cur is not None else 50) + delta))
        _ok(action, f"{word}, sir — volume is {target} percent.") if set_volume(target) else _fail(action, "I couldn't reach the audio controls, sir.")
    return handler


def h_laptop_volume_set(d):
    pct = d.get("percent")
    pct = 100 if pct is None else pct
    _ok("laptop_volume_set", f"Laptop volume is {int(pct)} percent, sir.") if set_volume(pct) else _fail("laptop_volume_set", "I couldn't reach the audio controls, sir.")


def h_laptop_brightness_set(d):
    pct = d.get("percent", 100)
    if set_brightness(pct):
        _ok("laptop_brightness_set", f"Laptop brightness is {int(pct)} percent, sir.")
    else:
        _fail("laptop_brightness_set", "This screen doesn't allow brightness control, sir (desktop monitors often don't). Install screen-brightness-control to try other methods.")


def h_display_reset(d):
    set_brightness(70)
    try:
        _open_path("ms-settings:display" if IS_WIN else HOME)
    except Exception:  # noqa: BLE001
        pass
    _ok("display_reset", "Brightness is back to 70 percent and the display settings are open, sir.")


def h_night_light(d):
    try:
        _open_path("ms-settings:nightlight")
        _ok("night_light", "Windows doesn't let other programs flip Night light, sir, so I've opened its settings page.")
    except Exception:  # noqa: BLE001
        _fail("night_light", "Night light is a Windows setting and I couldn't open it, sir.")


def h_display_contrast(d):
    try:
        _open_path("ms-settings:easeofaccess-highcontrast")
        _ok("display_contrast", "I've opened the contrast settings, sir. Windows doesn't allow changing them from outside.")
    except Exception:  # noqa: BLE001
        _fail("display_contrast", "I couldn't open the contrast settings, sir.")


def _media(action, key, said):
    def handler(d):
        try:
            _press(key)
            _ok(action, said)
        except Exception as e:  # noqa: BLE001
            _fail(action, f"I couldn't send the media key, sir: {e}")
    return handler


def h_now_playing(d):
    if IS_WIN:
        rc, out = _ps("Get-Process | Where-Object { $_.MainWindowTitle -and ($_.ProcessName -match 'spotify|vlc|music|wmplayer') } | Select-Object -First 1 -ExpandProperty MainWindowTitle")
        title = out.strip()
        if rc == 0 and title and title.lower() not in ("spotify", "spotify free", "spotify premium"):
            _ok("now_playing", f"Now playing: {title}.", title=title)
            return
        if rc == 0 and title:
            _ok("now_playing", "Spotify is open but nothing is playing, sir.")
            return
    _fail("now_playing", "I can only read the song from Spotify or VLC's window title, sir, and neither is playing.")


def h_show_desktop(d):
    try:
        _press("win", "d") if IS_WIN else _press("command", "f3") if IS_MAC else _press("ctrl", "alt", "d")
        _ok("show_desktop", "Desktop, sir.")
    except Exception as e:  # noqa: BLE001
        _fail("show_desktop", f"Couldn't do that, sir: {e}")


def h_close_window(d):
    try:
        _press("command", "w") if IS_MAC else _press("alt", "f4")
        _ok("close_window", "Window closed, sir.")
    except Exception as e:  # noqa: BLE001
        _fail("close_window", f"Couldn't do that, sir: {e}")


def h_save_file(d):
    try:
        _press("command", "s") if IS_MAC else _press("ctrl", "s")
        _ok("save_file", "Saved, sir.")
    except Exception as e:  # noqa: BLE001
        _fail("save_file", f"Couldn't do that, sir: {e}")


def h_kill_frozen_process(d):
    if not IS_WIN:
        _fail("kill_frozen_process", "I can only find frozen applications on Windows, sir.")
        return
    rc, out = _run(["tasklist", "/FI", "STATUS eq NOT RESPONDING", "/FO", "CSV", "/NH"])
    rows = [r.strip().strip('"').split('","') for r in out.splitlines() if r.strip().startswith('"')]
    rows = [r for r in rows if len(r) > 1 and r[0].lower() not in ("explorer.exe",)]
    if not rows:
        _ok("kill_frozen_process", "No frozen applications found, sir.")
        return
    killed = []
    for r in rows:
        if _run(["taskkill", "/F", "/PID", r[1]])[0] == 0:
            killed.append(r[0])
    _ok("kill_frozen_process", f"Terminated {', '.join(killed)}, sir." if killed else "I found a frozen process but couldn't end it, sir.")


def h_cpu_usage(d):
    try:
        import psutil
        cpu = psutil.cpu_percent(interval=1)
        _ok("cpu_usage", f"Laptop CPU is at {cpu:.0f} percent, sir.", cpu=cpu)
    except ImportError:
        _fail("cpu_usage", "psutil isn't installed on the laptop agent, sir.")


def h_check_memory(d):
    try:
        import psutil
        m = psutil.virtual_memory()
        _ok("check_memory", f"Laptop memory: {m.percent:.0f} percent used — {_human(m.used)} of {_human(m.total)}.", percent=m.percent)
    except ImportError:
        _fail("check_memory", "psutil isn't installed on the laptop agent, sir.")


def _windows_location():
    """(lat, lon, accuracy_m) from Windows Location Services, or None when it is off / has no fix / is not Windows."""
    if not IS_WIN:
        return None
    script = ("Add-Type -AssemblyName System.Device; $w = New-Object System.Device.Location.GeoCoordinateWatcher('High'); "
              "$w.Start(); $t = 0; while ($w.Status -ne 'Ready' -and $t -lt 100) { Start-Sleep -Milliseconds 100; $t++ }; "
              "$l = $w.Position.Location; if ($l.IsUnknown) { 'none' } else { "
              "[string]::Format([Globalization.CultureInfo]::InvariantCulture, '{0},{1},{2}', $l.Latitude, $l.Longitude, $l.HorizontalAccuracy) }")
    try:
        out = subprocess.run(["powershell", "-NoProfile", "-NonInteractive", "-Command", script],
                             capture_output=True, text=True, timeout=20).stdout.strip().splitlines()[-1:]
        lat, lon, acc = (float(x) for x in out[0].split(","))
        if lat != lat or lon != lon:          # NaN
            return None
        return lat, lon, acc
    except Exception:  # noqa: BLE001
        return None


def _ip_location():
    """Rough, city-level position from the laptop's public internet address, or None. Only used when Windows location is off."""
    try:
        import requests
        j = requests.get("https://ipwho.is/", timeout=6).json()
        if j.get("success") is False or j.get("latitude") is None:
            return None
        place = ", ".join(x for x in (j.get("city"), j.get("region"), j.get("country")) if x)
        return {"lat": float(j["latitude"]), "lon": float(j["longitude"]), "place": place}
    except Exception:  # noqa: BLE001
        return None


def h_laptop_location(d):
    fix = _windows_location()
    if fix:
        _ok("laptop_location", "Got the laptop's location, sir.", lat=fix[0], lon=fix[1], accuracy=fix[2], method="windows")
        return
    ip = _ip_location()
    if ip:
        _ok("laptop_location", "Got a rough location for the laptop, sir.", lat=ip["lat"], lon=ip["lon"], place=ip["place"], method="ip")
        return
    _fail("laptop_location", "I couldn't work out where this laptop is, sir. Windows location is off and the internet lookup failed.")


def h_laptop_battery(d):
    try:
        import psutil
        b = psutil.sensors_battery()
    except Exception:  # noqa: BLE001
        b = None
    if b is None:
        _fail("laptop_battery", "This laptop doesn't report a battery, sir — it may be a desktop.")
        return
    pct = int(round(b.percent))
    if b.power_plugged:
        text = (f"Laptop battery is full at {pct} percent and plugged in, sir." if pct >= 100
                else f"Laptop battery is at {pct} percent and charging, sir.")
    else:
        text = f"Laptop battery is at {pct} percent, sir."
        left = b.secsleft
        if isinstance(left, (int, float)) and left > 0 and left < 24 * 3600:
            hours, minutes = int(left // 3600), int(left % 3600 // 60)
            text = text[:-5] + (f", about {hours} hour{'s' if hours != 1 else ''} {minutes} minutes left, sir." if hours
                                else f", about {minutes} minutes left, sir.")
    _ok("laptop_battery", text, percent=pct, plugged=bool(b.power_plugged))


def h_check_disk(d):
    u = shutil.disk_usage(HOME)
    _ok("check_disk", f"Laptop drive: {_human(u.free)} free of {_human(u.total)} ({u.used * 100 // u.total} percent used).", free=u.free, total=u.total)


def h_tailscale_status(d):
    rc, out = _run(["tailscale", "status"])
    if rc == 127:
        _fail("tailscale_status", "Tailscale isn't installed on this laptop, sir.")
        return
    if rc != 0:
        _fail("tailscale_status", "Tailscale is installed but not connected, sir.")
        return
    peers = len([l for l in out.splitlines() if l.strip()]) - 1
    _ok("tailscale_status", f"Tailscale is connected with {max(peers, 0)} other device{'s' if peers != 1 else ''}. Traffic is end-to-end encrypted with WireGuard.", output=out[:800])


def h_ping_check(d):
    import requests
    times = []
    for _ in range(3):
        t0 = time.time()
        try:
            requests.get(f"{CTX.BRAIN_URL}/healthz", timeout=8, verify=True)
            times.append((time.time() - t0) * 1000)
        except Exception:  # noqa: BLE001
            pass
    if not times:
        _fail("ping_check", "The laptop can't reach the cloud server, sir.")
        return
    avg = sum(times) / len(times)
    _ok("ping_check", f"Laptop to cloud server: about {avg:.0f} milliseconds, {len(times)} of 3 pings answered.", ms=avg)


def h_ping(d):
    _ok("ping", "pong")


def h_check_port(d):
    port = int(d.get("port") or 8080)
    s = socket.socket()
    s.settimeout(1.5)
    try:
        open_ = s.connect_ex(("127.0.0.1", port)) == 0
    finally:
        s.close()
    if not open_:
        _ok("check_port", f"Nothing is listening on port {port}, sir.", port=port, listening=False)
        return
    who = ""
    try:
        import psutil
        for c in psutil.net_connections(kind="tcp"):
            if c.status == "LISTEN" and c.laddr.port == port and c.pid:
                who = f" — {psutil.Process(c.pid).name()}"
                break
    except Exception:  # noqa: BLE001
        pass
    _ok("check_port", f"Yes, something is listening on port {port}{who}.", port=port, listening=True)


# ----------------------------------------------------------------- git / build / tests
def _tail(out, n=1):
    lines = [l for l in out.splitlines() if l.strip()]
    return " ".join(lines[-n:])[:200] if lines else ""


def h_git_log(d):
    rc, out = _run(["git", "log", "--oneline", "-5"], cwd=CTX.PROJECT_DIR)
    if rc != 0:
        _fail("git_log", "I couldn't read the git history, sir — is PROJECT_DIR a repository?")
        return
    lines = [l.split(" ", 1)[1] if " " in l else l for l in out.splitlines()][:3]
    _ok("git_log", "Latest commits: " + "; ".join(lines) + ".", output=out)


def h_git_push(d):
    rc, out = _run(["git", "push"], timeout=90, cwd=CTX.PROJECT_DIR)
    _ok("git_push", "Pushed, sir.", output=out[-500:]) if rc == 0 else _fail("git_push", f"The push failed, sir: {_tail(out)}")


def h_run_tests(d):
    rc, out = _run(["python", "-m", "pytest", "-q"], timeout=600, cwd=CTX.PROJECT_DIR)
    _ok("run_tests", f"Tests passed, sir. {_tail(out)}", output=out[-1500:]) if rc == 0 else _fail("run_tests", f"Tests failed, sir. {_tail(out)}", output=out[-1500:])


def h_run_build(d):
    p = CTX.PROJECT_DIR
    if os.path.exists(os.path.join(p, "package.json")):
        cmd = ["npm", "run", "build"]
    elif os.path.exists(os.path.join(p, "pom.xml")):
        cmd = ["mvn", "-f", p, "package"]
    elif os.path.exists(os.path.join(p, "go.mod")):
        cmd = ["go", "build", "./..."]
    elif os.path.exists(os.path.join(p, "Makefile")):
        cmd = ["make", "-C", p]
    else:
        _fail("run_build", "I found no package.json, pom.xml, go.mod or Makefile in the project, sir.")
        return
    rc, out = _run(cmd, timeout=900, cwd=p, shell=IS_WIN and cmd[0] == "npm")
    _ok("run_build", f"Build succeeded, sir. {_tail(out)}", output=out[-1500:]) if rc == 0 else _fail("run_build", f"The build failed, sir. {_tail(out)}", output=out[-1500:])


# ----------------------------------------------------------------- files
def h_open_folder(d):
    key = (d.get("folder") or "project").lower()
    dirs = _dirs()
    path = dirs.get(key)
    if key == "blueprints":
        path = dirs["project"]
        for dp, dns, _f in os.walk(dirs["project"]):
            hit = next((x for x in dns if "blueprint" in x.lower()), None)
            if hit:
                path = os.path.join(dp, hit)
                break
            if dp.count(os.sep) - dirs["project"].count(os.sep) >= 2:
                dns[:] = []
    if not path or not os.path.isdir(path):
        _fail("open_folder", f"I couldn't find the {key} folder, sir.")
        return
    try:
        _open_path(path)
        _ok("open_folder", f"Opened {os.path.basename(path) or key}, sir.", path=path)
    except Exception as e:  # noqa: BLE001
        _fail("open_folder", f"Couldn't open it, sir: {e}")


def h_open_app_laptop(d):
    name = d.get("app_name") or ""
    ok, what = launch_app(name)
    _ok("open_app_laptop", f"Opening {what}, sir.") if ok else _fail("open_app_laptop", f"I couldn't find an app called {name or 'that'}, sir.")


def h_workspace_path(d):
    p = CTX.PROJECT_DIR
    _ok("workspace_path", f"Your workspace is {p}." if os.path.isdir(p) else f"Your workspace is set to {p}, but that folder doesn't exist yet, sir.", path=p)


def h_show_env_files(d):
    wanted = {".env", ".env.example", ".env.local", "application.properties", "application.yml", "config.yml", "config.yaml", "docker-compose.yml", "settings.py", "config.json"}
    found = []
    for dp, dns, fns in os.walk(CTX.PROJECT_DIR):
        dns[:] = [x for x in dns if x not in {"node_modules", ".git", "venv", ".venv", "__pycache__"}]
        if dp.count(os.sep) - CTX.PROJECT_DIR.count(os.sep) > 2:
            dns[:] = []
        found += [os.path.join(dp, f) for f in fns if f in wanted]
        if len(found) >= 12:
            break
    if not found:
        _fail("show_env_files", "I found no configuration files in the project, sir.")
        return
    if shutil.which("code"):
        subprocess.Popen(["code"] + found[:6], shell=IS_WIN)
    else:
        _open_path(os.path.dirname(found[0]))
    names = ", ".join(sorted({os.path.basename(f) for f in found})[:6])
    _ok("show_env_files", f"Opened your config files: {names}. I won't read their contents aloud, sir.", files=found)


DOCS = {
    "flask": "https://flask.palletsprojects.com/", "spring boot": "https://docs.spring.io/spring-boot/", "spring": "https://docs.spring.io/spring-boot/",
    "gin": "https://gin-gonic.com/docs/", "next": "https://nextjs.org/docs", "next.js": "https://nextjs.org/docs", "nextjs": "https://nextjs.org/docs",
    "react": "https://react.dev/", "django": "https://docs.djangoproject.com/", "express": "https://expressjs.com/", "fastapi": "https://fastapi.tiangolo.com/",
    "vue": "https://vuejs.org/guide/", "docker": "https://docs.docker.com/", "python": "https://docs.python.org/3/", "java": "https://docs.oracle.com/en/java/", "go": "https://go.dev/doc/",
}


def _detect_framework():
    p = CTX.PROJECT_DIR

    def has(fname, *words):
        fp = os.path.join(p, fname)
        try:
            txt = open(fp, encoding="utf-8", errors="ignore").read().lower()
        except OSError:
            return False
        return any(w in txt for w in words)
    if has("requirements.txt", "flask"):
        return "flask"
    if has("requirements.txt", "fastapi"):
        return "fastapi"
    if has("requirements.txt", "django"):
        return "django"
    if has("pom.xml", "spring"):
        return "spring boot"
    if has("go.mod", "gin-gonic"):
        return "gin"
    if has("package.json", '"next"'):
        return "next"
    if has("package.json", '"react"'):
        return "react"
    if has("package.json", "express"):
        return "express"
    return ""


def h_open_docs(d):
    fw = (d.get("framework") or "").lower() or _detect_framework()
    url = DOCS.get(fw)
    if not url:
        _fail("open_docs", "I couldn't tell which framework you mean, sir. Say, for example, 'open the Flask documentation'.")
        return
    webbrowser.open(url)
    _ok("open_docs", f"Opened the {fw} documentation, sir.", url=url)


def h_open_url(d):
    url = d.get("url") or ""
    if not re.match(r"^https?://", url):
        _fail("open_url", "That isn't a web address I can open, sir.")
        return
    webbrowser.open(url)
    _ok("open_url", "Opened, sir.")


def h_clear_temp(d):
    freed = _clear_dir(tempfile.gettempdir())
    _ok("clear_temp", f"Temporary files cleared, sir — freed {_human(freed)}.", freed=freed)


def h_empty_recycle_bin(d):
    try:
        if IS_WIN:
            import ctypes
            r = ctypes.windll.shell32.SHEmptyRecycleBinW(None, None, 0x7)
            if r not in (0, -2147418113):  # S_OK, or "already empty"
                raise OSError(f"shell returned {r}")
        else:
            _clear_dir(os.path.join(HOME, ".local/share/Trash/files"))
        _ok("empty_recycle_bin", "Recycle bin emptied, sir.")
    except Exception as e:  # noqa: BLE001
        _fail("empty_recycle_bin", f"I couldn't empty the recycle bin, sir: {e}")


def _browser_cache_dirs():
    la = os.environ.get("LOCALAPPDATA", "")
    dirs = []
    for sub in (r"Google\Chrome\User Data\Default\Cache", r"Google\Chrome\User Data\Default\Code Cache",
                r"Microsoft\Edge\User Data\Default\Cache", r"Microsoft\Edge\User Data\Default\Code Cache"):
        dirs.append(os.path.join(la, sub))
    dirs += glob.glob(os.path.join(HOME, ".cache", "google-chrome", "*", "Cache")) + glob.glob(os.path.join(HOME, "Library/Caches/Google/Chrome/*/Cache"))
    return [x for x in dirs if os.path.isdir(x)]


def h_clear_browser_cache(d):
    dirs = _browser_cache_dirs()
    if not dirs:
        _fail("clear_browser_cache", "I couldn't find a Chrome or Edge cache on this machine, sir.")
        return
    freed = sum(_clear_dir(x) for x in dirs)
    _ok("clear_browser_cache", f"Browser cache cleared, sir — freed {_human(freed)}. Files in use were skipped.", freed=freed)


def h_clean_drive(d):
    freed = _clear_dir(tempfile.gettempdir())
    freed += sum(_clear_dir(x) for x in _browser_cache_dirs())
    try:
        if IS_WIN:
            import ctypes
            ctypes.windll.shell32.SHEmptyRecycleBinW(None, None, 0x7)
    except Exception:  # noqa: BLE001
        pass
    _ok("clean_drive", f"Drive cleaned, sir — temp files and browser cache freed about {_human(freed)}, and the recycle bin is empty.", freed=freed)


def h_delete_temp_downloads(d):
    pats = ["*.tmp", "*.crdownload", "*.part", "*.partial", "*.download", "~$*", "*.temp"]
    n, freed = 0, 0
    for pat in pats:
        for f in glob.glob(os.path.join(CTX.DOWNLOADS_DIR, pat)):
            try:
                freed += os.path.getsize(f)
                os.remove(f)
                n += 1
            except OSError:
                pass
    _ok("delete_temp_downloads", f"Deleted {n} temporary download file{'s' if n != 1 else ''}, sir — freed {_human(freed)}." if n else "There are no temporary files in your Downloads, sir.", deleted=n)


def h_create_blank_text(d):
    p = os.path.join(CTX.DOWNLOADS_DIR, f"blank_{datetime.now():%Y%m%d_%H%M%S}.txt")
    open(p, "w").close()
    _ok("create_blank_text", "Blank text file created in your Downloads, sir.", path=p)


def h_text_to_file(d):
    content = (d.get("content") or "").strip()
    if not content:
        _fail("text_to_file", "I have no text to save, sir. Say or write something first.")
        return
    p = os.path.join(CTX.DOWNLOADS_DIR, "jarvis_note.txt")
    with open(p, "a", encoding="utf-8") as f:
        f.write(f"[{datetime.now():%Y-%m-%d %H:%M}] {content}\n")
    _ok("text_to_file", "Saved to jarvis_note.txt in your Downloads, sir.", path=p)


def h_list_downloads(d):
    files = sorted(glob.glob(os.path.join(CTX.DOWNLOADS_DIR, "*")), key=os.path.getmtime, reverse=True)
    files = [f for f in files if os.path.isfile(f)][:8]
    if not files:
        _ok("list_downloads", "Your Downloads folder is empty, sir.")
        return
    _ok("list_downloads", f"Newest in Downloads: " + ", ".join(os.path.basename(f) for f in files[:5]) + ".", files=[os.path.basename(f) for f in files])


def _largest(n, min_bytes=0):
    best = []
    for f in _walk_files(_scan_roots()):
        try:
            sz = os.path.getsize(f)
        except OSError:
            continue
        if sz >= min_bytes:
            best.append((sz, f))
    best.sort(reverse=True)
    return best[:n]


def h_find_large_files(d):
    gb = float(d.get("size_gb") or 1)
    found = _largest(10, int(gb * 1024 ** 3))
    if not found:
        _ok("find_large_files", f"I found no files larger than {gb:g} gigabyte in your main folders, sir.")
        return
    _ok("find_large_files", f"{len(found)} file{'s' if len(found) != 1 else ''} over {gb:g} gigabyte. Biggest: " + "; ".join(f"{os.path.basename(f)} at {_human(s)}" for s, f in found[:3]) + ".", files=[f for _s, f in found])


def h_largest_files(d):
    n = int(d.get("n") or 5)
    found = _largest(n)
    if not found:
        _ok("largest_files", "I couldn't find any files to rank, sir.")
        return
    _ok("largest_files", f"Your {len(found)} largest files: " + "; ".join(f"{os.path.basename(f)} {_human(s)}" for s, f in found) + ".", files=[f for _s, f in found])


def h_clutter_files(d):
    found = _largest(5)
    temp = _dir_size(tempfile.gettempdir())
    txt = "Temp folder holds " + _human(temp) + "."
    if found:
        txt += " Biggest files: " + "; ".join(f"{os.path.basename(f)} {_human(s)}" for s, f in found[:3]) + "."
    _ok("clutter_files", txt, files=[f for _s, f in found])


def h_find_duplicates(d):
    by_size = {}
    count = 0
    for f in _walk_files([_dirs()["downloads"], _dirs()["documents"], _dirs()["desktop"], _dirs()["pictures"]], limit_s=20, max_files=8000):
        try:
            sz = os.path.getsize(f)
        except OSError:
            continue
        if sz > 1024:
            by_size.setdefault(sz, []).append(f)
        count += 1
    sets, wasted = [], 0
    for sz, files in by_size.items():
        if len(files) < 2:
            continue
        groups = {}
        for f in files:
            try:
                h = hashlib.md5()
                with open(f, "rb") as fh:
                    h.update(fh.read(1024 * 1024))
                groups.setdefault(h.hexdigest(), []).append(f)
            except OSError:
                pass
        for g in groups.values():
            if len(g) > 1:
                sets.append(g)
                wasted += sz * (len(g) - 1)
    if not sets:
        _ok("find_duplicates", f"No duplicate files found among {count} files on the laptop, sir. The phone isn't scanned.")
        return
    sets.sort(key=lambda g: -os.path.getsize(g[0]))
    ex = "; ".join(f"{os.path.basename(g[0])} ×{len(g)}" for g in sets[:3])
    _ok("find_duplicates", f"{len(sets)} sets of duplicates wasting about {_human(wasted)} on the laptop. For example {ex}. The phone isn't scanned.", sets=[g for g in sets[:10]])


def _screenshots():
    cands = []
    for folder in (os.path.join(HOME, "Pictures", "Screenshots"), os.path.join(HOME, "Pictures", "Jarvis"), _dirs()["desktop"], CTX.DOWNLOADS_DIR):
        for f in glob.glob(os.path.join(folder, "*")):
            low = os.path.basename(f).lower()
            if f.lower().endswith((".png", ".jpg", ".jpeg")) and ("screenshot" in low or "screen" in low or "snip" in low or folder.endswith(("Screenshots", "Jarvis"))):
                cands.append(f)
    return sorted(cands, key=os.path.getmtime, reverse=True)


def h_recent_screenshots(d):
    s = _screenshots()[:5]
    if not s:
        _ok("recent_screenshots", "I found no screenshots, sir.")
        return
    _ok("recent_screenshots", f"{len(s)} recent screenshots: " + ", ".join(os.path.basename(f) for f in s) + ".", files=s)


def h_rename_latest_screenshot(d):
    new = re.sub(r"[^\w\-]", "_", (d.get("newname") or "").strip())
    if not new:
        _fail("rename_latest_screenshot", "Tell me the new name, sir — for example 'rename my latest screenshot to daily report'.")
        return
    s = _screenshots()
    if not s:
        _fail("rename_latest_screenshot", "I found no screenshot to rename, sir.")
        return
    src = s[0]
    dst = os.path.join(os.path.dirname(src), new + os.path.splitext(src)[1])
    if os.path.exists(dst):
        dst = os.path.join(os.path.dirname(src), f"{new}_{datetime.now():%H%M%S}{os.path.splitext(src)[1]}")
    os.rename(src, dst)
    _ok("rename_latest_screenshot", f"Renamed it to {os.path.basename(dst)}, sir.", path=dst)


def h_zip_folder(d):
    name = (d.get("folder") or "logs").lower()
    target = None
    base = CTX.PROJECT_DIR
    for dp, dns, _f in os.walk(base):
        hit = next((x for x in dns if x.lower() == name), None)
        if hit:
            target = os.path.join(dp, hit)
            break
        if dp.count(os.sep) - base.count(os.sep) >= 3:
            dns[:] = []
    if not target:
        _fail("zip_folder", f"I couldn't find a folder called {name} in your project, sir.")
        return
    out = shutil.make_archive(os.path.join(CTX.DOWNLOADS_DIR, f"{name}_{datetime.now():%Y%m%d_%H%M%S}"), "zip", target)
    _ok("zip_folder", f"Zipped the {name} folder to Downloads, sir — {_human(os.path.getsize(out))}.", path=out)


def h_unzip_latest(d):
    zips = sorted(glob.glob(os.path.join(CTX.DOWNLOADS_DIR, "*.zip")), key=os.path.getmtime, reverse=True)
    if not zips:
        _fail("unzip_latest", "There's no zip file in your Downloads, sir.")
        return
    z = zips[0]
    dest = os.path.join(CTX.DOWNLOADS_DIR, os.path.splitext(os.path.basename(z))[0])
    os.makedirs(dest, exist_ok=True)
    with zipfile.ZipFile(z) as zf:
        for m in zf.infolist():
            target = os.path.realpath(os.path.join(dest, m.filename))
            if not target.startswith(os.path.realpath(dest) + os.sep) and target != os.path.realpath(dest):
                continue  # block "zip slip" paths like ../../x
            zf.extract(m, dest)
        n = len(zf.infolist())
    _ok("unzip_latest", f"Extracted {n} items from {os.path.basename(z)}, sir.", path=dest)


def h_clear_transfer_folder(d):
    freed = _clear_dir(_transfer_dir())
    _ok("clear_transfer_folder", f"The transfer folder is empty, sir — freed {_human(freed)}.")


# ----------------------------------------------------------------- capture
def _capture_webcam_bytes():
    import cv2
    cam = cv2.VideoCapture(0)
    ok, frame = cam.read()
    cam.release()
    if not ok:
        return None
    _, buf = cv2.imencode(".jpg", frame)
    return buf.tobytes()


def _capture_screen_bytes():
    import pyautogui
    shot = pyautogui.screenshot()
    b = io.BytesIO()
    shot.save(b, format="PNG")
    return b.getvalue()


def _save_capture(prefix, data, ext):
    folder = os.path.join(HOME, "Pictures", "Jarvis")
    os.makedirs(folder, exist_ok=True)
    p = os.path.join(folder, f"{prefix}_{datetime.now():%Y%m%d_%H%M%S}.{ext}")
    with open(p, "wb") as f:
        f.write(data)
    return p


def _capture_handler(action, grab, prefix, ext, label):
    def handler(d):
        chain = d.get("chain")
        try:
            raw = grab()
        except Exception as e:  # noqa: BLE001
            _fail(action, f"I couldn't take the {label}, sir: {e}")
            return
        if not raw:
            _fail(action, f"The {label} failed — the camera may be in use, sir.")
            return
        extra = {"image_base64": base64.b64encode(raw).decode()}
        if chain:
            extra["chain"] = chain
            CTX.result(action, True, **extra)
            return
        path = _save_capture(prefix, raw, ext)
        _ok(action, f"{label.capitalize()} saved to Pictures, Jarvis, sir, and sent to your phone.", saved_to=path, **extra)
    return handler


# ----------------------------------------------------------------- laptop <-> phone
def _send_file(path, target="phone", filename=None):
    with open(path, "rb") as f:
        b64 = base64.b64encode(f.read()).decode()
    CTX.sio.emit("file_transfer", {"target_room": target, "filename": filename or os.path.basename(path), "file_base64": b64})


def h_send_latest_screenshot_to_phone(d):
    s = _screenshots()
    if not s:
        _fail("send_latest_screenshot_to_phone", "I found no screenshot to send, sir.")
        return
    _send_file(s[0])
    with open(s[0], "rb") as f:
        CTX.sio.emit("show_image_request", {"image_base64": base64.b64encode(f.read()).decode(), "caption": os.path.basename(s[0])})
    _ok("send_latest_screenshot_to_phone", f"Sent {os.path.basename(s[0])} to your phone, sir.")


def h_send_project_file_to_phone(d):
    best = None
    for f in _walk_files([CTX.PROJECT_DIR], limit_s=8, max_files=5000):
        if f.lower().endswith((".txt", ".md", ".py", ".java", ".go", ".ts", ".tsx", ".js")) and os.path.getsize(f) < 3 * 1024 * 1024:
            if best is None or os.path.getmtime(f) > os.path.getmtime(best):
                best = f
    if not best:
        _fail("send_project_file_to_phone", "I found no recent project file to send, sir.")
        return
    _send_file(best)
    _ok("send_project_file_to_phone", f"Sent {os.path.basename(best)} to your phone, sir.")


def h_sync_downloads_to_phone(d):
    files = [f for f in sorted(glob.glob(os.path.join(CTX.DOWNLOADS_DIR, "*")), key=os.path.getmtime, reverse=True)
             if os.path.isfile(f) and os.path.getsize(f) < 5 * 1024 * 1024][:5]
    if not files:
        _fail("sync_downloads_to_phone", "There's nothing small enough to sync in Downloads, sir.")
        return
    for f in files:
        _send_file(f)
    _ok("sync_downloads_to_phone", f"Sent your {len(files)} newest downloads to the phone, sir.")


def h_upload_logs_to_cloud(d):
    import requests
    target = None
    for dp, dns, _f in os.walk(CTX.PROJECT_DIR):
        hit = next((x for x in dns if x.lower() == "logs"), None)
        if hit:
            target = os.path.join(dp, hit)
            break
        if dp.count(os.sep) - CTX.PROJECT_DIR.count(os.sep) >= 3:
            dns[:] = []
    if not target:
        _fail("upload_logs_to_cloud", "I couldn't find a logs folder in your project, sir.")
        return
    z = shutil.make_archive(os.path.join(tempfile.gettempdir(), "jarvis_logs"), "zip", target)
    try:
        with open(z, "rb") as f:
            r = requests.post(f"{CTX.BRAIN_URL}/upload", headers=__import__("device_auth").headers(), files={"file": ("logs.zip", f)}, timeout=60)
        _ok("upload_logs_to_cloud", f"Uploaded your logs folder to the cloud server, sir — {_human(os.path.getsize(z))}.") if r.ok else _fail("upload_logs_to_cloud", f"The server refused the upload, sir ({r.status_code}).")
    except Exception as e:  # noqa: BLE001
        _fail("upload_logs_to_cloud", f"The upload failed, sir: {e}")
    finally:
        try:
            os.remove(z)
        except OSError:
            pass


def h_list_laptop_dirs(d):
    lines = []
    for label, path in _dirs().items():
        if os.path.isdir(path):
            subs = sorted(x for x in os.listdir(path) if os.path.isdir(os.path.join(path, x)) and not x.startswith("."))[:8]
            lines.append(f"{label.upper()}  {path}\n   " + (", ".join(subs) if subs else "(no sub-folders)"))
    CTX.sio.emit("phone_show_text_request", {"title": "Laptop folders", "text": "\n".join(lines)})
    _ok("list_laptop_dirs", "I've sent your laptop folder list to the phone screen, sir.")


def h_laptop_view_to_phone(d):
    try:
        raw = _capture_screen_bytes()
    except Exception as e:  # noqa: BLE001
        _fail("laptop_view_to_phone", f"I couldn't capture the screen, sir: {e}")
        return
    CTX.sio.emit("show_image_request", {"image_base64": base64.b64encode(raw).decode(), "caption": "Laptop screen"})
    _ok("laptop_view_to_phone", "Your laptop screen is on the phone now, sir. It's a snapshot, not a live stream.")


def h_setup_check_laptop(d):
    """"Jarvis, check my setup": look at this laptop and hand the report to the brain, which says what works and what is missing."""
    here = os.path.dirname(os.path.abspath(__file__))
    if here not in sys.path:
        sys.path.insert(0, here)
    from setup_report import collect_setup_report
    _ok("setup_check_laptop", "I've looked over the laptop, sir.", report=collect_setup_report())


def build(ctx):
    global CTX
    CTX = ctx
    H = {
        "setup_check_laptop": h_setup_check_laptop,
        "docker_status": h_docker_status, "docker_container_status": h_docker_container_status,
        "docker_up": h_docker_up, "docker_down": h_docker_down, "docker_stop_all": h_docker_stop_all,
        "docker_container_start": _container_action("docker_container_start", "start", "started"),
        "docker_container_stop": _container_action("docker_container_stop", "stop", "stopped"),
        "docker_restart": _container_action("docker_restart", "restart", "restarted"),
        "docker_logs": h_docker_logs, "docker_prune_images": h_docker_prune_images, "docker_prune_network": h_docker_prune_network,
        "docker_rebuild": h_docker_rebuild, "docker_stats": h_docker_stats, "docker_start_engine": h_docker_start_engine,
        "lock_laptop": h_lock_laptop, "laptop_lock_state": h_laptop_lock_state, "shutdown_laptop": h_shutdown_laptop,
        "logout_laptop": h_logout_laptop, "monitor_off": h_monitor_off,
        "laptop_mute": h_laptop_mute, "laptop_unmute": h_laptop_unmute,
        "laptop_volume_up": _volume_step("laptop_volume_up", 10, "Louder"), "laptop_volume_down": _volume_step("laptop_volume_down", -10, "Quieter"),
        "laptop_volume_set": h_laptop_volume_set, "laptop_brightness_set": h_laptop_brightness_set,
        "display_reset": h_display_reset, "night_light": h_night_light, "display_contrast": h_display_contrast,
        "media_play_pause": _media("media_play_pause", "playpause", "Done, sir."), "media_next": _media("media_next", "nexttrack", "Next track, sir."),
        "media_prev": _media("media_prev", "prevtrack", "Previous track, sir."), "now_playing": h_now_playing,
        "show_desktop": h_show_desktop, "close_window": h_close_window, "save_file": h_save_file,
        "kill_frozen_process": h_kill_frozen_process, "cpu_usage": h_cpu_usage, "check_memory": h_check_memory, "check_disk": h_check_disk, "laptop_battery": h_laptop_battery, "laptop_location": h_laptop_location,
        "tailscale_status": h_tailscale_status, "ping_check": h_ping_check, "ping": h_ping, "check_port": h_check_port,
        "git_log": h_git_log, "git_push": h_git_push, "run_tests": h_run_tests, "run_build": h_run_build,
        "open_folder": h_open_folder, "open_app_laptop": h_open_app_laptop, "workspace_path": h_workspace_path,
        "show_env_files": h_show_env_files, "open_docs": h_open_docs, "open_url": h_open_url,
        "clear_temp": h_clear_temp, "empty_recycle_bin": h_empty_recycle_bin, "clear_browser_cache": h_clear_browser_cache,
        "clean_drive": h_clean_drive, "delete_temp_downloads": h_delete_temp_downloads, "create_blank_text": h_create_blank_text,
        "text_to_file": h_text_to_file, "list_downloads": h_list_downloads, "find_large_files": h_find_large_files,
        "largest_files": h_largest_files, "clutter_files": h_clutter_files, "find_duplicates": h_find_duplicates,
        "recent_screenshots": h_recent_screenshots, "rename_latest_screenshot": h_rename_latest_screenshot,
        "zip_folder": h_zip_folder, "unzip_latest": h_unzip_latest, "clear_transfer_folder": h_clear_transfer_folder,
        "capture_webcam": _capture_handler("capture_webcam", _capture_webcam_bytes, "webcam", "jpg", "webcam photo"),
        "capture_screen": _capture_handler("capture_screen", _capture_screen_bytes, "screenshot", "png", "screenshot"),
        "send_latest_screenshot_to_phone": h_send_latest_screenshot_to_phone, "send_project_file_to_phone": h_send_project_file_to_phone,
        "sync_downloads_to_phone": h_sync_downloads_to_phone, "upload_logs_to_cloud": h_upload_logs_to_cloud,
        "list_laptop_dirs": h_list_laptop_dirs, "laptop_view_to_phone": h_laptop_view_to_phone,
    }
    return H
