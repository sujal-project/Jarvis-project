"""
Keeps a free DuckDNS name (e.g. yourname.duckdns.org) pointed at this server.
DuckDNS is free (up to 5 names per account); the server calls its update URL every few minutes, and an empty
`ip=` makes DuckDNS use the address the request came from — i.e. this server's own public address.
Caddy then gets a free HTTPS certificate for that name from Let's Encrypt.
Does nothing unless DUCKDNS_DOMAIN and DUCKDNS_TOKEN are set.
"""
import os
import time
import threading

import requests

DOMAIN = os.getenv("DUCKDNS_DOMAIN", "").strip()
TOKEN = os.getenv("DUCKDNS_TOKEN", "").strip()
INTERVAL = max(60, int(os.getenv("DUCKDNS_INTERVAL_SECONDS", "300")))
UPDATE_URL = "https://www.duckdns.org/update"
last = {"ok": None, "when": 0.0, "message": "not started"}


def subdomain() -> str:
    d = DOMAIN.lower()
    return d[: -len(".duckdns.org")] if d.endswith(".duckdns.org") else d


def update_once() -> bool:
    if not (subdomain() and TOKEN):
        return False
    try:
        r = requests.get(UPDATE_URL, params={"domains": subdomain(), "token": TOKEN, "ip": ""}, timeout=10)
        ok = r.text.strip().startswith("OK")
        last.update(ok=ok, when=time.time(), message="OK" if ok else "DuckDNS refused the update (check the token and name)")
    except requests.RequestException as e:
        # Only the error TYPE is kept: the full message can contain the URL, and the URL contains your token.
        ok = False
        last.update(ok=False, when=time.time(), message=f"could not reach DuckDNS ({type(e).__name__})")
    print("DuckDNS update:", last["message"])
    return ok


def start():
    """Starts the background updater; returns the thread, or None when DuckDNS isn't configured."""
    if not (subdomain() and TOKEN):
        return None

    def loop():
        while True:
            update_once()
            time.sleep(INTERVAL)
    t = threading.Thread(target=loop, daemon=True, name="duckdns")
    t.start()
    return t
