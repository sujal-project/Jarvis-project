"""
Devices — every phone and laptop has a NAME, an ID and its OWN secret.

Before this, a laptop only said "I'm a laptop" and a phone "I'm a phone", all sharing one secret. With several of each, an order meant for
"the laptop" went to every laptop, the count was always "2", and one lost phone could not be cut off without changing the secret everywhere.

Now:
  * you pair a device with a one-time CODE (said by Jarvis, valid 10 minutes, works once). The device gets a device id and a long random secret,
    and the server keeps only a HASH of that secret.
  * a device proves itself with  X-Device-Id + X-Brain-Secret.  A revoked device is refused even if it still knows the old shared secret.
  * orders go to ONE device: the one you are speaking on, or the one you name ("lock the office laptop").
  * "how many devices do I have" lists each by name and says which are online.
  * the same sentence heard by two devices at the same moment is acted on once.

Old devices that have not been paired keep working exactly as before (shared secret, no name) until you pair them.
The registry lives in the data volume (devices.json) so it survives restarts.
"""
import hashlib
import hmac
import json
import os
import re
import secrets
import threading
import time

import memory

DEVICES_PATH = os.path.join(memory.CHROMA_DIR, "devices.json")
KINDS = ("phone", "laptop")
CODE_ALPHABET = "ABCDEFGHJKMNPQRSTUVWXYZ23456789"        # no 0/O, 1/I/L — easy to read aloud
CODE_LENGTH = 8
CODE_TTL_SECONDS = 10 * 60
MAX_OPEN_CODES = 5
PAIR_FAIL_LIMIT = 8                                       # wrong codes allowed ...
PAIR_FAIL_WINDOW = 10 * 60                                # ... per this many seconds, then pairing is locked for the same time
RECENT_WINDOW = 3.0                                       # the same sentence from two devices inside this many seconds counts once
KIND_WORDS = {"laptop", "computer", "pc", "mac", "notebook", "macbook", "phone", "mobile", "smartphone", "cellphone", "handset", "device"}
FILLER_WORDS = {"the", "my", "a", "an", "this", "that", "new", "old", "named", "called", "please", "jarvis", "to", "on", "of", "from", "for", "and"}
# These orders are meant for EVERY device of the kind (you are looking for a phone / sounding an alarm), unless you name one.
ALL_DEVICES_INTENTS = {"ring_phone", "panic_beacon"}

_lock = threading.RLock()
_recent: dict[str, tuple[float, str]] = {}                # normalised sentence -> (time, device key)
_pair_fails: list[float] = []


# --------------------------------------------------------------------------------------------------------- storage
def _load() -> dict:
    try:
        with open(DEVICES_PATH, encoding="utf-8") as f:
            data = json.load(f)
    except (OSError, ValueError):
        data = {}
    data.setdefault("devices", {})
    data.setdefault("codes", {})
    return data


def _save(data: dict):
    os.makedirs(os.path.dirname(DEVICES_PATH), exist_ok=True)
    tmp = DEVICES_PATH + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(data, f)
    os.replace(tmp, DEVICES_PATH)
    try:
        os.chmod(DEVICES_PATH, 0o600)
    except OSError:
        pass


def _hash(secret: str, salt: str) -> str:
    return hashlib.sha256((salt + ":" + secret).encode("utf-8")).hexdigest()


def _norm_code(code: str) -> str:
    return re.sub(r"[^A-Z0-9]", "", str(code or "").upper())


def _code_key(code: str) -> str:
    return hashlib.sha256(("jarvis-pair:" + _norm_code(code)).encode("utf-8")).hexdigest()


def _clean_name(name: str) -> str:
    """Letters, digits, spaces, apostrophes, dashes; at most 40 characters. A name that arrives all-lowercase (spoken names do) gets a first capital."""
    name = re.sub(r"\s+", " ", re.sub(r"[^A-Za-z0-9 '\-]", " ", str(name or ""))).strip()[:40]
    return name[0].upper() + name[1:] if name and name == name.lower() else name


def _unique_name(data: dict, wanted: str, kind: str) -> str:
    base = _clean_name(wanted) or f"New {kind}"
    taken = {d["name"].lower() for d in data["devices"].values() if not d.get("revoked")}
    name, n = base, 2
    while name.lower() in taken:
        name, n = f"{base} {n}", n + 1
    return name


# --------------------------------------------------------------------------------------------------------- pairing
def create_pairing_code(kind: str = "", name: str = "") -> dict:
    """-> {"code": "K7M4-Q9XP", "expires_in": 600, "kind", "name"}.  The code is shown ONCE; only a hash is kept."""
    kind = kind if kind in KINDS else ""
    with _lock:
        data = _load()
        now = time.time()
        data["codes"] = {k: v for k, v in data["codes"].items() if v["expires"] > now and not v.get("used")}
        if len(data["codes"]) >= MAX_OPEN_CODES:
            raise ValueError("There are already several unused pairing codes. Use or wait for them to expire first.")
        code = "".join(secrets.choice(CODE_ALPHABET) for _ in range(CODE_LENGTH))
        data["codes"][_code_key(code)] = {"kind": kind, "name": _clean_name(name), "expires": now + CODE_TTL_SECONDS, "used": False}
        _save(data)
    return {"code": f"{code[:4]}-{code[4:]}", "expires_in": CODE_TTL_SECONDS, "kind": kind, "name": _clean_name(name)}


def pairing_locked() -> bool:
    now = time.time()
    with _lock:
        _pair_fails[:] = [t for t in _pair_fails if now - t < PAIR_FAIL_WINDOW]
        return len(_pair_fails) >= PAIR_FAIL_LIMIT


def redeem_pairing_code(code: str, kind: str = "", name: str = "") -> dict:
    """A new device turns a valid code into its identity. -> {"device_id", "secret", "name", "kind"} (the secret is shown ONCE).
    Raises ValueError with a plain reason (the caller never reveals whether a code once existed)."""
    if pairing_locked():
        raise PermissionError("Too many wrong codes. Pairing is locked for a few minutes.")
    with _lock:
        data = _load()
        rec = data["codes"].get(_code_key(code))
        now = time.time()
        if not rec or rec.get("used") or rec["expires"] < now:
            _pair_fails.append(now)
            raise ValueError("That pairing code is not valid (it may have expired or been used). Ask Jarvis for a new one.")
        use_kind = rec["kind"] or (kind if kind in KINDS else "")
        if use_kind not in KINDS:
            raise ValueError("Tell me whether this is a phone or a laptop.")
        if rec["kind"] and kind in KINDS and kind != rec["kind"]:
            raise ValueError(f"That code was made for a {rec['kind']}, not a {kind}.")
        rec["used"] = True
        device_id = "d-" + secrets.token_hex(6)
        secret = secrets.token_urlsafe(32)
        salt = secrets.token_hex(8)
        wanted = rec["name"] or name
        data["devices"][device_id] = {"id": device_id, "name": _unique_name(data, wanted, use_kind), "kind": use_kind, "salt": salt,
                                      "secret_hash": _hash(secret, salt), "created": now, "last_seen": now, "last_active": 0.0, "revoked": False}
        data["codes"] = {k: v for k, v in data["codes"].items() if not v.get("used") and v["expires"] > now}
        _save(data)
        return {"device_id": device_id, "secret": secret, "name": data["devices"][device_id]["name"], "kind": use_kind}


# --------------------------------------------------------------------------------------------------------- identity
def verify(device_id: str, provided_secret: str):
    """The device record if (id, secret) is right and the device is not revoked, else None. Constant-time on the secret."""
    if not device_id or not provided_secret:
        return None
    with _lock:
        d = _load()["devices"].get(str(device_id))
    if not d or d.get("revoked"):
        hmac.compare_digest(_hash(str(provided_secret), "x"), _hash("y", "x"))      # similar work either way
        return None
    return d if hmac.compare_digest(_hash(str(provided_secret), d["salt"]), d["secret_hash"]) else None


def get(device_id: str):
    return _load()["devices"].get(str(device_id)) if device_id else None


def all_devices(include_revoked: bool = False) -> list:
    devs = list(_load()["devices"].values())
    return [d for d in devs if include_revoked or not d.get("revoked")]


def touch(device_id: str, active: bool = False):
    """Remember when a device was last connected / last spoken on (used to pick the 'most recent' device)."""
    if not device_id:
        return
    with _lock:
        data = _load()
        d = data["devices"].get(device_id)
        if d and not d.get("revoked"):
            d["last_seen"] = time.time()
            if active:
                d["last_active"] = time.time()
            _save(data)


def revoke(device_id: str) -> bool:
    with _lock:
        data = _load()
        d = data["devices"].get(device_id)
        if not d or d.get("revoked"):
            return False
        d["revoked"], d["secret_hash"], d["revoked_at"] = True, "", time.time()
        _save(data)
        return True


def rename(device_id: str, new_name: str) -> str:
    with _lock:
        data = _load()
        d = data["devices"].get(device_id)
        if not d:
            raise ValueError("No such device.")
        others = {k: v for k, v in data["devices"].items() if k != device_id}
        d["name"] = _unique_name({"devices": others}, new_name, d["kind"])
        _save(data)
        return d["name"]


# --------------------------------------------------------------------------------------------------------- naming
# Everyday words people use for their devices. A name made ONLY of these is matched only when you also say "laptop" / "phone"
# ("lock the office laptop"), so "open my work notes" never means "the Work laptop".
COMMON_NAME_WORDS = {"home", "work", "office", "main", "personal", "old", "spare", "school", "kitchen", "bedroom", "living", "room", "desk", "study",
                     "guest", "family", "daily", "backup", "second", "first", "other", "mine", "default", "my"}


def _name_tokens(name: str) -> set:
    """The words that identify a device: its letters-only words (not 'laptop' / 'phone'). Model numbers like 'V2250' are optional extras."""
    return {t for t in re.findall(r"[a-z0-9]+", name.lower()) if t not in KIND_WORDS and t not in FILLER_WORDS and not any(c.isdigit() for c in t)}


def match_by_name(text: str, kind: str | None = None, include_revoked: bool = False):
    """The ONE device whose name is in the sentence ("lock the office laptop", "ring my vivo"), else None.
    A name matches when all its identifying words are said (model numbers are optional). Two devices that fit equally well = ambiguous = None."""
    words = set(re.findall(r"[a-z0-9]+", (text or "").lower()))
    says_kind = bool(words & KIND_WORDS)
    hits = []
    for d in all_devices(include_revoked):
        if kind and d["kind"] != kind:
            continue
        tokens = _name_tokens(d["name"])
        if not tokens or not tokens <= words:
            continue
        if tokens <= COMMON_NAME_WORDS and not says_kind:
            continue
        hits.append((len(tokens), d))
    if not hits:
        return None
    hits.sort(key=lambda h: h[0], reverse=True)
    if len(hits) > 1 and hits[0][0] == hits[1][0]:
        return None
    return hits[0][1]


def kind_hint(text: str):
    """"phone" / "laptop" if a device name in the sentence tells which kind is meant ("lock the office one" -> laptop), else None."""
    d = match_by_name(text)
    return d["kind"] if d else None


# --------------------------------------------------------------------------------------------------------- choosing where an order goes
def resolve_targets(kind: str, text: str, speaker_id, online_ids: set, intent: str = ""):
    """
    Which device(s) should get an order of this kind?
      None       -> nobody is paired for this kind: do what the old version did (send to everyone of that kind)
      [] / [..]  -> exactly these device ids (an empty list = the named / needed device is offline)
    Order of preference: a device you NAMED  >  the device you are speaking on (same kind)  >  every device for 'find / alarm' orders
                         >  the only one online  >  the one you used most recently.
    """
    registered_of_kind = [d for d in all_devices() if d["kind"] == kind]
    if not registered_of_kind:
        return None
    named = match_by_name(text, kind)
    if named:
        return [named["id"]] if named["id"] in online_ids else []
    speaker = get(speaker_id) if speaker_id else None
    online = [d for d in registered_of_kind if d["id"] in online_ids]
    if speaker and speaker["kind"] == kind and speaker["id"] in online_ids and intent not in ALL_DEVICES_INTENTS:
        return [speaker["id"]]
    if not online:
        return []                                  # paired devices of this kind exist, but none is online
    if intent in ALL_DEVICES_INTENTS:
        return [d["id"] for d in online]
    if len(online) == 1:
        return [online[0]["id"]]
    online.sort(key=lambda d: (d.get("last_active", 0), d.get("last_seen", 0)), reverse=True)
    return [online[0]["id"]]


# --------------------------------------------------------------------------------------------------------- same sentence heard twice
def claim_command(text: str, device_key: str, now: float | None = None) -> bool:
    """True if this device should act on the sentence. False if a DIFFERENT device already claimed the same sentence moments ago
    (two devices in one room both heard you). The same device repeating itself is always allowed."""
    key = re.sub(r"[^a-z0-9]+", " ", (text or "").lower()).strip()
    if not key or not device_key:
        return True
    now = time.time() if now is None else now
    with _lock:
        for k in [k for k, (t, _) in _recent.items() if now - t > RECENT_WINDOW]:
            _recent.pop(k, None)
        prev = _recent.get(key)
        if prev and now - prev[0] <= RECENT_WINDOW and prev[1] != device_key:
            return False
        _recent[key] = (now, device_key)
        return True


# --------------------------------------------------------------------------------------------------------- talking about devices
def _ago(seconds: float) -> str:
    if seconds < 90:
        return "just now"
    if seconds < 5400:
        return f"{int(seconds // 60)} minutes ago"
    if seconds < 36 * 3600:
        return f"{int(seconds // 3600)} hours ago"
    return f"{int(seconds // 86400)} days ago"


def _join(names: list) -> str:
    return names[0] if len(names) == 1 else ", ".join(names[:-1]) + " and " + names[-1]


def describe(online_ids: set, anonymous: dict | None = None, now: float | None = None) -> str:
    """Plain-words answer to "how many devices do I have". `anonymous` = {"phone": n, "laptop": n} connections that were never paired."""
    now = time.time() if now is None else now
    anonymous = {k: v for k, v in (anonymous or {}).items() if v}
    devs = all_devices()
    if not devs:
        if not anonymous:
            return "No devices are connected, sir."
        parts = [f"{n} {k}{'s' if n != 1 else ''}" for k, n in anonymous.items()]
        return (f"{_join(parts).capitalize()} {'are' if sum(anonymous.values()) != 1 else 'is'} connected, sir, but none has been paired yet. "
                "Say 'pair a new phone' or 'pair a new laptop' to give each one its own name and secret.")
    online = sorted((d for d in devs if d["id"] in online_ids), key=lambda d: d["name"].lower())
    offline = sorted((d for d in devs if d["id"] not in online_ids), key=lambda d: d["name"].lower())
    text = f"You have {len(devs)} paired device{'s' if len(devs) != 1 else ''}, sir."
    text += f" Online now: {_join([d['name'] for d in online])}." if online else " None are online right now."
    if offline:
        text += " Offline: " + "; ".join(f"{d['name']} (last seen {_ago(now - d.get('last_seen', 0))})" for d in offline) + "."
    if anonymous:
        n = sum(anonymous.values())
        text += f" Also {n} older connection{'s' if n != 1 else ''} that {'have' if n != 1 else 'has'} not been paired."
    return text
