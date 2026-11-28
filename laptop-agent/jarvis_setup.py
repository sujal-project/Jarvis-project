#!/usr/bin/env python3
"""
Jarvis laptop setup — ONE command on Windows, macOS or Linux.

    python jarvis_setup.py            set everything up (asks 2 questions: your server address and secret)
    python jarvis_setup.py --check    only look: what will work on this laptop and what is missing
    python jarvis_setup.py --uninstall   remove the start-at-login entries again
    python jarvis_setup.py --dry-run  show what it WOULD do, change nothing

What it does, in order (and tells you each step):
  1. checks Python is new enough, 2. makes a private .venv next to this file, 3. installs the libraries (one by one, so one failure
  never stops the rest), 4. asks for your server address + secret and TESTS them, saves them to .env,
  5. looks at the laptop and asks your Jarvis server what works here and what is missing (with the exact fix),
  6. (asks first) makes Jarvis start by itself when you log in: Task Scheduler on Windows, launchd on macOS, systemd on Linux.

Nothing is sent anywhere except to YOUR Jarvis server. Run it as your normal user, not as administrator / root.
"""
import argparse
import getpass
import json
import os
import platform
import subprocess
import sys
import urllib.error
import urllib.request

HERE = os.path.dirname(os.path.abspath(__file__))
SYSTEM = platform.system()                 # "Windows" | "Darwin" | "Linux"
MIN_PYTHON = (3, 9)

# (name shown to you, script). The hotkey listener needs administrator rights on Linux and special permission on macOS,
# so it is only started automatically on Windows; you can still run it by hand.
SERVICES = (("Jarvis Agent", "agent.py", "agent"), ("Jarvis Wake Listener", "wake_listener.py", "wake-listener"),
            ("Jarvis Hotkey Listener", "hotkey_listener.py", "hotkey-listener"))


def say(msg=""):
    print(msg, flush=True)


def step(n, total, title):
    say(f"\n[{n}/{total}] {title}")


# ------------------------------------------------------------------------------------------------------ python / venv / libraries
def python_ok(version=None) -> bool:
    return tuple((version or sys.version_info)[:2]) >= MIN_PYTHON


def venv_dir() -> str:
    return os.path.join(HERE, ".venv")


def venv_python() -> str:
    return os.path.join(venv_dir(), "Scripts", "python.exe") if SYSTEM == "Windows" else os.path.join(venv_dir(), "bin", "python")


def requirements_path(version=None) -> str:
    """Python 3.13+ gets requirements-newpython.txt (newer library versions that have downloads for it);
    older Python keeps the tested, pinned requirements.txt."""
    v = tuple((version or sys.version_info)[:2])
    newer = os.path.join(HERE, "requirements-newpython.txt")
    if v >= (3, 13) and os.path.exists(newer):
        return newer
    return os.path.join(HERE, "requirements.txt")


def requirement_lines(path=None) -> list:
    path = path or requirements_path()
    out = []
    with open(path, encoding="utf-8") as f:
        for line in f:
            line = line.split(" #")[0].strip()
            if line and not line.startswith("#"):
                out.append(line)
    return out


def run(cmd, dry=False, quiet=False):
    """-> (ok, output). Never raises."""
    if dry:
        say("   (dry run) " + " ".join(f'"{c}"' if " " in c else c for c in cmd))
        return True, ""
    try:
        p = subprocess.run(cmd, capture_output=True, text=True, timeout=900)
        return p.returncode == 0, ((p.stdout or "") + (p.stderr or "")).strip()
    except Exception as e:  # noqa: BLE001
        return False, str(e)


def ensure_venv(dry=False) -> bool:
    if os.path.exists(venv_python()):
        say("   a private .venv already exists — using it")
        return True
    ok, out = run([sys.executable, "-m", "venv", venv_dir()], dry)
    if not ok:
        hint = "  On Debian/Ubuntu: sudo apt install python3-venv" if SYSTEM == "Linux" else ""
        say(f"   ✗ could not create the .venv: {out[-200:]}{hint}")
    else:
        say("   ✓ created a private .venv")
    return ok


def install_requirements(dry=False, use_venv=True) -> list:
    """Installs each line on its own so one stubborn library never stops the others. -> names that failed."""
    failed = []
    py = venv_python() if use_venv else sys.executable
    for line in requirement_lines():
        name = line.split(";")[0].split("==")[0].split(">=")[0].strip()
        ok, out = run([py, "-m", "pip", "install", "--disable-pip-version-check", "-q", line], dry)
        say(f"   {'✓' if ok else '✗'} {name}" + ("" if ok else f"  ({out.strip().splitlines()[-1][:110] if out.strip() else 'failed'})"))
        if not ok:
            failed.append(name)
    if failed and SYSTEM == "Linux":
        say("   hint: sound libraries need PortAudio:  sudo apt install libportaudio2 portaudio19-dev")
    if failed and SYSTEM == "Darwin":
        say("   hint: sound libraries need PortAudio:  brew install portaudio")
    return failed


# ------------------------------------------------------------------------------------------------------ .env + server test
def read_env(path) -> dict:
    out = {}
    if os.path.exists(path):
        with open(path, encoding="utf-8") as f:
            for line in f:
                if "=" in line and not line.lstrip().startswith("#"):
                    k, v = line.rstrip("\n").split("=", 1)
                    out[k.strip()] = v.strip()
    return out


def write_env(path, updates: dict):
    """Updates / adds the given keys and keeps every other line (comments included) exactly as it was."""
    lines, seen = [], set()
    if os.path.exists(path):
        with open(path, encoding="utf-8") as f:
            for line in f:
                key = line.split("=", 1)[0].strip() if "=" in line and not line.lstrip().startswith("#") else None
                if key in updates:
                    lines.append(f"{key}={updates[key]}\n")
                    seen.add(key)
                else:
                    lines.append(line if line.endswith("\n") else line + "\n")
    for k, v in updates.items():
        if k not in seen:
            lines.append(f"{k}={v}\n")
    with open(path, "w", encoding="utf-8") as f:
        f.writelines(lines)
    if SYSTEM != "Windows":
        os.chmod(path, 0o600)           # the secret is for you only


def http_json(url, secret=None, body=None, timeout=20, device_id=None):
    """-> (status_code, parsed_json_or_None). status 0 = could not connect."""
    data = json.dumps(body).encode() if body is not None else None
    req = urllib.request.Request(url, data=data, method="POST" if body is not None else "GET")
    req.add_header("Content-Type", "application/json")
    if secret:
        req.add_header("X-Brain-Secret", secret)
    if device_id:
        req.add_header("X-Device-Id", device_id)
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            return r.status, json.loads(r.read().decode() or "null")
    except urllib.error.HTTPError as e:
        try:
            return e.code, json.loads(e.read().decode() or "null")
        except Exception:  # noqa: BLE001
            return e.code, None
    except Exception:  # noqa: BLE001
        return 0, None


def normalise_url(url: str) -> str:
    url = (url or "").strip().rstrip("/")
    if url and not url.startswith(("http://", "https://")):
        url = "https://" + url
    return url


def pair_device(url: str, code: str, name: str):
    """Turns a one-time pairing code into THIS laptop's own id + secret. -> (ok, {"device_id","secret","name"} or a plain-words message)."""
    status, body = http_json(url + "/pair", None, {"code": code, "kind": "laptop", "name": name})
    if status == 200 and body and body.get("ok"):
        return True, body
    if status == 0:
        return False, f"Couldn't reach {url}."
    if status == 404:
        return False, "That server is an older version without pairing. Deploy the updated server first."
    return False, (body or {}).get("reply") or f"Pairing failed ({status})."


def test_server(url: str, secret: str, device_id: str = None):
    """-> (ok, plain-words message). Checks the address answers AND the secret (this laptop's own, or the shared one) is accepted."""
    code, _ = http_json(url + "/healthz")
    if code == 0:
        return False, f"Couldn't reach {url}. Check the address (and that your server is running)."
    if code != 200:
        return False, f"{url} answered with an error ({code}); that does not look like your Jarvis server."
    code, _ = http_json(url + "/setup/report", secret, {"platform": "laptop", "report": {}}, device_id=device_id)
    if code == 401 and device_id:
        return False, "The server did not accept this laptop's pairing (it may have been revoked). Ask Jarvis for a new code: 'Jarvis, pair a new laptop'."
    if code == 401:
        return False, "The server is there, but it did not accept that secret. Copy BRAIN_SHARED_SECRET from your server's .env."
    if code == 404:
        return False, "The server is there, but it is an old version without the setup check. Deploy the updated server first."
    return (code == 200), ("Connected, and the secret is accepted." if code == 200 else f"Unexpected answer ({code}).")


# ------------------------------------------------------------------------------------------------------ the check
def local_report() -> dict:
    """The report, collected by the .venv's Python (so it sees the libraries we just installed)."""
    py = venv_python() if os.path.exists(venv_python()) else sys.executable
    try:
        p = subprocess.run([py, os.path.join(HERE, "setup_report.py")], capture_output=True, text=True, timeout=120)
        return json.loads(p.stdout)
    except Exception:  # noqa: BLE001
        sys.path.insert(0, HERE)
        from setup_report import collect_setup_report
        return collect_setup_report()


SYMBOL = {"ready": "✓", "limited": "~", "needs_setup": "✗", "unavailable": "–"}


def print_areas(result: dict):
    say(f"\n   {result['device']}: {result['ready']} of {result['total']} areas ready\n")
    for a in result["areas"]:
        say(f"   {SYMBOL.get(a['status'], '?')} {a['title']}" + ("  (optional)" if a.get("optional") and a["status"] == "needs_setup" else ""))
        if a["status"] != "ready":
            say(f"       {a['detail']}")
            if a.get("fix") and a["status"] == "needs_setup":
                say(f"       → {a['fix']}")
    say("\n   ✓ works   ~ works with a limit   ✗ needs something from you   – not possible on this system")


def check(url, secret, device_id=None) -> bool:
    code, result = http_json(url + "/setup/report", secret, {"platform": "laptop", "report": local_report()}, device_id=device_id)
    if code != 200 or not result:
        say("   Couldn't get the check from your server (is it deployed with the updated version?).")
        return False
    print_areas(result)
    return True


# ------------------------------------------------------------------------------------------------------ start at login
def autostart_plan(system: str, python: str, folder: str, home: str) -> dict:
    """
    What to write and run so Jarvis starts at login. Pure function (nothing is touched) so it can be shown with --dry-run and tested.
    -> {"files": [(path, content)], "commands": [[...]], "undo_files": [path], "undo_commands": [[...]], "note": str}
    """
    chosen = [s for s in SERVICES if system == "Windows" or s[2] != "hotkey-listener"]
    files, commands, undo_files, undo_commands = [], [], [], []
    if system == "Windows":
        pyw = python.replace("python.exe", "pythonw.exe")               # no console window
        for name, script, slug in chosen:
            launcher = os.path.join(folder, f"run_{slug}.cmd")
            files.append((launcher, f'@echo off\r\ncd /d "{folder}"\r\n"{pyw}" {script}\r\n'))
            commands.append(["schtasks", "/Create", "/F", "/SC", "ONLOGON", "/RL", "LIMITED", "/TN", name, "/TR", f'"{launcher}"'])
            commands.append(["schtasks", "/Run", "/TN", name])
            undo_commands.append(["schtasks", "/Delete", "/F", "/TN", name])
            undo_files.append(launcher)
        note = "Jarvis will start by itself every time you log in (Task Scheduler)."
    elif system == "Darwin":
        for name, script, slug in chosen:
            label = f"com.jarvis.{slug}"
            path = os.path.join(home, "Library", "LaunchAgents", label + ".plist")
            log = os.path.join(home, "Library", "Logs", f"jarvis-{slug}.log")
            files.append((path, f"""<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0"><dict>
  <key>Label</key><string>{label}</string>
  <key>ProgramArguments</key><array><string>{python}</string><string>{os.path.join(folder, script)}</string></array>
  <key>WorkingDirectory</key><string>{folder}</string>
  <key>RunAtLoad</key><true/>
  <key>KeepAlive</key><true/>
  <key>StandardOutPath</key><string>{log}</string>
  <key>StandardErrorPath</key><string>{log}</string>
</dict></plist>
"""))
            commands.append(["launchctl", "load", "-w", path])
            undo_commands.append(["launchctl", "unload", path])
            undo_files.append(path)
        note = "Jarvis will start by itself at login (launchd). macOS will ask you to allow Microphone, Accessibility and Screen Recording the first time — say yes."
    else:
        for name, script, slug in chosen:
            unit = f"jarvis-{slug}.service"
            path = os.path.join(home, ".config", "systemd", "user", unit)
            files.append((path, f"""[Unit]
Description={name}
After=network-online.target

[Service]
WorkingDirectory={folder}
ExecStart={python} {script}
EnvironmentFile={os.path.join(folder, '.env')}
Restart=always
RestartSec=5

[Install]
WantedBy=default.target
"""))
            undo_files.append(path)
            undo_commands.append(["systemctl", "--user", "disable", "--now", unit])
        commands.append(["systemctl", "--user", "daemon-reload"])
        commands.extend(["systemctl", "--user", "enable", "--now", f"jarvis-{s[2]}.service"] for s in chosen)
        undo_commands.append(["systemctl", "--user", "daemon-reload"])
        note = ("Jarvis will start by itself when you log in (systemd user services). To start it before you log in after a reboot: "
                "loginctl enable-linger $USER")
    return {"files": files, "commands": commands, "undo_files": undo_files, "undo_commands": undo_commands, "note": note}


def apply_plan(plan: dict, dry=False, undo=False) -> bool:
    ok_all = True
    if not undo:
        for path, content in plan["files"]:
            if dry:
                say(f"   (dry run) would write {path}")
                continue
            os.makedirs(os.path.dirname(path), exist_ok=True)
            with open(path, "w", encoding="utf-8", newline="") as f:
                f.write(content)
    for cmd in plan["undo_commands" if undo else "commands"]:
        ok, out = run(cmd, dry)
        if not ok:
            ok_all = False
            say(f"   ✗ {' '.join(cmd[:3])} … failed: {out[-160:]}")
    if undo and not dry:
        for path in plan["undo_files"]:
            try:
                os.unlink(path)
            except OSError:
                pass
    return ok_all


def ask_yes(question, default=True, assume_yes=False) -> bool:
    if assume_yes:
        return True
    try:
        answer = input(f"{question} [{'Y/n' if default else 'y/N'}] ").strip().lower()
    except EOFError:
        return default
    return default if not answer else answer.startswith("y")


# ------------------------------------------------------------------------------------------------------ main
def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="Set up Jarvis on this laptop (Windows, macOS or Linux).")
    ap.add_argument("--url", help="your Jarvis server address, e.g. https://jarvis.example.com")
    ap.add_argument("--secret", help="the BRAIN_SHARED_SECRET from your server's .env (the older way; pairing below is better)")
    ap.add_argument("--pair", nargs="?", const="ASK", metavar="CODE",
                    help="pair this laptop with a one-time code (say 'Jarvis, pair a new laptop' to get one): it gets its OWN name and secret")
    ap.add_argument("--name", help="the name for this laptop when pairing, e.g. 'Office laptop'")
    ap.add_argument("--check", action="store_true", help="only check what works on this laptop")
    ap.add_argument("--uninstall", action="store_true", help="remove the start-at-login entries")
    ap.add_argument("--dry-run", action="store_true", help="show what would happen, change nothing")
    ap.add_argument("--yes", action="store_true", help="answer yes to the questions (for scripts)")
    ap.add_argument("--no-venv", action="store_true", help="use the current Python instead of making a .venv")
    ap.add_argument("--no-autostart", action="store_true", help="do not set up start-at-login")
    args = ap.parse_args(argv)

    say("Jarvis laptop setup — " + {"Darwin": "macOS", "Windows": "Windows", "Linux": "Linux"}.get(SYSTEM, SYSTEM))
    if os.name != "nt" and hasattr(os, "geteuid") and os.geteuid() == 0 and not args.dry_run:
        say("Please run this as your normal user, not as root — Jarvis should run as YOU.")
        return 1

    python = venv_python() if not args.no_venv else sys.executable
    plan = autostart_plan(SYSTEM, python, HERE, os.path.expanduser("~"))
    if args.uninstall:
        say("Removing the start-at-login entries…")
        ok = apply_plan(plan, args.dry_run, undo=True)
        say("Done." if ok else "Finished, with some errors above.")
        return 0 if ok else 1

    env_path = os.path.join(HERE, ".env")
    env = read_env(env_path)
    total = 3 if args.check else 6

    if not args.check:
        step(1, total, "Checking Python")
        if not python_ok():
            say(f"   ✗ Python {MIN_PYTHON[0]}.{MIN_PYTHON[1]} or newer is needed (this is {platform.python_version()}). Install it from python.org and run this again.")
            return 1
        say(f"   ✓ Python {platform.python_version()}")
        step(2, total, "Private environment (.venv)")
        if args.no_venv:
            say("   skipped (--no-venv)")
        elif not ensure_venv(args.dry_run):
            return 1
        step(3, total, "Installing libraries (one by one — this can take a few minutes)")
        failed = install_requirements(args.dry_run, use_venv=not args.no_venv)
        if failed:
            say(f"   Could not install: {', '.join(failed)}. Jarvis still works without them; the check below says which features are affected.")
        n = 4
    else:
        n = 1

    step(n, total, "Your Jarvis server")
    url = normalise_url(args.url or os.getenv("BRAIN_URL") or env.get("BRAIN_URL") or "")
    secret = args.secret or os.getenv("BRAIN_SHARED_SECRET") or env.get("BRAIN_SHARED_SECRET") or ""
    device_id = env.get("DEVICE_ID") or ""
    if device_id and env.get("DEVICE_SECRET") and not args.pair:
        secret = env["DEVICE_SECRET"]                     # already paired: use this laptop's own secret
        say(f"   already paired as \"{env.get('DEVICE_NAME') or device_id}\"")
    else:
        device_id = ""
    if args.dry_run:
        say("   (dry run) would ask for your server address, pair this laptop with a one-time code (or use the shared secret), test it, and save it to .env")
    else:
        if not url:
            url = normalise_url(input("   Server address (e.g. https://jarvis.example.com): "))
        code = args.pair if args.pair and args.pair != "ASK" else ""
        if not device_id and not code and (args.pair == "ASK" or (not secret and not args.yes)):
            code = input("   Pairing code (say 'Jarvis, pair a new laptop' to get one) — or press Enter to use the shared secret instead: ").strip()
        if code and not device_id:
            name = args.name or (input(f"   Name for this laptop [{platform.node() or 'My laptop'}]: ").strip() if not args.yes else "") or platform.node() or "My laptop"
            ok, result = pair_device(url, code, name)
            say(("   ✓ " if ok else "   ✗ ") + (f"paired as \"{result['name']}\" — this laptop now has its own secret" if ok else result))
            if not ok:
                return 1
            device_id, secret = result["device_id"], result["secret"]
            if not args.dry_run:
                write_env(env_path, {"BRAIN_URL": url, "DEVICE_ID": device_id, "DEVICE_SECRET": secret, "DEVICE_NAME": result["name"], "BRAIN_SHARED_SECRET": ""})
                say("   ✓ saved to .env (readable only by you); the shared secret is no longer kept on this laptop")
        for attempt in range(3):
            if not secret:
                secret = getpass.getpass("   Secret (BRAIN_SHARED_SECRET from the server's .env; typing is hidden): ").strip()
            good, message = test_server(url, secret, device_id or None)
            say(("   ✓ " if good else "   ✗ ") + message)
            if good:
                break
            if args.yes or attempt == 2 or device_id:
                return 1
            secret = ""
        if not args.check and not args.dry_run and not device_id:
            write_env(env_path, {"BRAIN_URL": url, "BRAIN_SHARED_SECRET": secret})
            say("   ✓ saved to .env (readable only by you)")

    step(n + 1, total, "What will work on this laptop")
    if not args.dry_run:
        check(url, secret, device_id or None)
    else:
        say("   (dry run) would look at this laptop and ask your server what works")
    if args.check:
        return 0

    step(6, total, "Start Jarvis by itself when you log in")
    if args.no_autostart:
        say("   skipped (--no-autostart). Start it by hand with:  " + f'"{python}" agent.py   and   "{python}" wake_listener.py')
    elif ask_yes("   Set that up now?", True, args.yes or args.dry_run):
        ok = apply_plan(plan, args.dry_run)
        say(("   ✓ " if ok else "   ✗ ") + plan["note"])
    else:
        say("   skipped. Run this again any time.")
    say("\nAll done. Say:  \"Jarvis, check my setup\"  to hear what works. To undo the auto-start:  python jarvis_setup.py --uninstall")
    return 0


if __name__ == "__main__":
    sys.exit(main())
