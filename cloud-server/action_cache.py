"""
Saves the first freshly-generated reply for each common hardware/smart-home
action, then reuses that exact saved reply every time after — so the FIRST
time you ever ask for a given action, it's generated like normal (a real AI
call, a few seconds), and every time after that, it's instant, since
there's nothing left to generate.

Scoped only to phone-hardware and smart-home intents (see app.py) — laptop
commands and general chat still generate a fresh reply every single time,
since those benefit more from variety than raw speed.

Saved to a JSON file (not just kept in memory) so it survives server
restarts too — you don't lose the speed-up every time you redeploy.
"""
import os
import json

CACHE_FILE = os.path.join(os.getenv("CHROMA_PERSIST_DIR", "/data/chroma"), "action_reply_cache.json")


def _load() -> dict:
    if not os.path.exists(CACHE_FILE):
        return {}
    with open(CACHE_FILE) as f:
        return json.load(f)


def _save(cache: dict):
    os.makedirs(os.path.dirname(CACHE_FILE), exist_ok=True)
    with open(CACHE_FILE, "w") as f:
        json.dump(cache, f)


def get_cached(intent: str) -> str | None:
    return _load().get(intent)


def save(intent: str, text: str):
    cache = _load()
    cache[intent] = text
    _save(cache)


def all_cached() -> list[str]:
    """Every reply saved so far — used to warm the voice cache at startup,
    so the *audio* is instant on the first ask after a restart too, not
    just the text."""
    return list(_load().values())
