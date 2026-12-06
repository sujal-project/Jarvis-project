"""
Security building blocks for the voice gate. Kept in its own module (no
Flask, no ML libraries) so the rules can be unit-tested on their own.

What this does NOT protect against, stated plainly: a real-time voice clone
or a very good live impersonation of you. Voice biometrics can be raised
in difficulty, never made unbreakable. Everything here is about making
cheap attacks (replayed recordings, guessed secrets, spam, leaked files)
fail.
"""
import difflib
import hmac
import os
import random
import re
import threading
import time

# ---------------------------------------------------------------------------
# Who is calling — client-supplied "source" strings are collapsed into a
# fixed set, so an attacker can't dodge lockouts by inventing new names.
# ---------------------------------------------------------------------------
KNOWN_SOURCES = {"web-portal", "phone", "phone_background", "laptop", "laptop_hotkey"}


def normalize_source(source) -> str:
    return source if isinstance(source, str) and source in KNOWN_SOURCES else "other"   # a list/dict from a broken client must not crash the set lookup


def secrets_match(provided, expected) -> bool:
    """Constant-time comparison that FAILS CLOSED. The old check was
    `header == secret`, which is True when both are None — i.e. wide open
    if the environment variable was never set.

    `expected` may hold SEVERAL secrets separated by commas, e.g.
    BRAIN_SHARED_SECRET=proxysecret,laptopsecret,phonesecret
    so each device can have its own. If the phone APK ever leaks, delete
    just the phone's value and the others keep working. Every candidate is
    always compared (no early exit), so timing doesn't reveal which matched."""
    if not expected or not provided:
        return False
    candidates = [c.strip() for c in str(expected).split(",") if c.strip()]
    if not candidates:
        return False
    provided_bytes = str(provided).encode()
    matched = False
    for candidate in candidates:
        if hmac.compare_digest(provided_bytes, candidate.encode()):
            matched = True
    return matched


# ---------------------------------------------------------------------------
# What a request WITHOUT any voice audio may do. There is no voice to check,
# so there is no identity — only a short, explicit allowlist per source.
# ---------------------------------------------------------------------------
def _env_intents(name: str, default: str = "") -> set:
    """A comma-separated list of intent names from an environment variable (empty = none)."""
    return {x.strip() for x in os.getenv(name, default).split(",") if x.strip()}


TEXT_ONLY_ALLOWED = {
    # A physical keypress on your unlocked laptop.
    "laptop_hotkey": {"lock_phone", "mute_volume"},
    # The phone's background listener now records every command itself and sends the audio, so each command is
    # voice-checked like any other. A request with NO audio from it can do nothing by default. To let a few harmless
    # commands through unchecked (not recommended), set e.g. PHONE_BG_TEXT_ONLY=check_weather,light_on,light_off
    "phone_background": _env_intents("PHONE_BG_TEXT_ONLY"),
}

# Things no guest can ever run, whatever the owner tries to grant — a hard
# backstop on top of the guest's own allowlist.
GUEST_FORBIDDEN_INTENTS = {
    # granting / auditing access
    "start_guest_enrollment", "list_guests", "revoke_guest_access",
    "who_logged_in", "verify_session", "purge_access_logs", "device_count",
    "hardware_ids", "terminate_sessions",
    # infrastructure
    "redeploy_render", "reboot_laptop", "sleep_agent",
    # sensors / surveillance
    "capture_webcam", "capture_screen", "secure_perimeter", "describe_webcam",
    "describe_screen", "describe_phone_screen", "panic_beacon", "camera_led",
    "get_location", "phone_where", "laptop_where", "laptop_location", "lock_phone", "find_nearest_place", "get_directions",
    # private data
    "check_email", "send_email", "check_calendar", "add_calendar_event",
    "add_reminder", "list_reminders", "add_todo", "complete_todo",
    "describe_habits", "read_sms", "read_notifications",
    "create_document", "edit_document",
    "edit_existing_file_laptop", "edit_existing_file_phone",
    "remember_forever", "check_lifetime_storage",
    "start_translation_mode", "stop_translation_mode",
    "change_wake_word",
    # shaping Jarvis's long-term behavior
    "note_correction",
}

# Actions worth a fresh spoken challenge even when the owner's voice matched:
# the ones that would hurt most if someone replayed a recording of you.
STEP_UP_INTENTS = {
    "start_guest_enrollment", "revoke_guest_access", "send_email",
    "purge_access_logs", "redeploy_render", "reboot_laptop", "terminate_sessions",
    "change_wake_word", "shutdown_laptop", "logout_laptop", "kill_frozen_process",
    "clear_access_logs", "restart_server",
    # destructive: stops everything / deletes files or history. These (and only these) ask for the random words.
    "docker_down", "docker_stop_all", "docker_prune_images", "docker_prune_network",
    "memory_purge_now", "empty_recycle_bin", "delete_temp_downloads", "clean_drive",
    # who may connect: making a pairing code gives someone a way in; revoking cuts a device off — both need the random words
    "pair_new_device", "device_revoke",
}


def check_permission(intent: str, role: str, allowed_intents):
    """Returns a denial message, or None if allowed.
    role: "owner" (voice-verified), "guest" (voice-verified), or "device"
    (no voice — bounded only by its explicit allowlist)."""
    if role == "owner":
        return None
    if role == "guest" and intent in GUEST_FORBIDDEN_INTENTS:
        return "That's not something I can do for a guest, I'm afraid."
    if allowed_intents is None or intent not in allowed_intents:
        if role == "device":
            return "That needs voice verification, sir."
        return "I don't have permission to do that for you — ask the owner."
    return None


# ---------------------------------------------------------------------------
# Lockout after repeated failures, per entry point.
# ---------------------------------------------------------------------------
class LockoutTracker:
    def __init__(self, max_failures=5, window_s=600, lock_s=900, clock=time.time):
        self.max_failures = max_failures
        self.window_s = window_s
        self.lock_s = lock_s
        self._clock = clock
        self._fails = {}
        self._locked_until = {}
        self._mutex = threading.Lock()

    def seconds_locked(self, source: str) -> int:
        with self._mutex:
            remaining = self._locked_until.get(source, 0) - self._clock()
            if remaining <= 0:
                self._locked_until.pop(source, None)
                return 0
            return int(remaining)

    def record_failure(self, source: str) -> bool:
        """Returns True if THIS failure is the one that triggered a lock."""
        with self._mutex:
            now = self._clock()
            recent = [t for t in self._fails.get(source, []) if now - t < self.window_s]
            recent.append(now)
            self._fails[source] = recent
            if len(recent) >= self.max_failures and source not in self._locked_until:
                self._locked_until[source] = now + self.lock_s
                self._fails[source] = []
                return True
            return False

    def reset(self, source: str):
        with self._mutex:
            self._fails.pop(source, None)


# ---------------------------------------------------------------------------
# Spoken challenge ("step-up"): defeats a replayed recording, because the
# attacker can't know which three words will be asked for.
# ---------------------------------------------------------------------------
CHALLENGE_WORDS = [
    "amber", "falcon", "bridge", "copper", "harbor", "violet", "meadow", "anchor",
    "lantern", "marble", "orchid", "pepper", "quartz", "river", "saddle", "timber",
    "velvet", "walnut", "yonder", "zephyr", "beacon", "cobalt", "engine", "glacier",
    "hollow", "indigo", "jasmine", "kettle", "lagoon", "maple", "nectar", "onyx",
]
CHALLENGE_TTL_S = 45


def _words(text: str) -> list:
    return re.findall(r"[a-z0-9']+", (text or "").lower())


def challenge_passed(expected_words, transcript) -> bool:
    """Every challenge word must appear in the SERVER-SIDE transcript
    (tolerating small speech-to-text misspellings). Must never be checked
    against client-supplied text — that would be trivial to fake."""
    heard = _words(transcript)
    if not heard:
        return False
    for word in expected_words:
        if not any(difflib.SequenceMatcher(None, word, h).ratio() >= 0.8 for h in heard):
            return False
    return True


class ChallengeManager:
    def __init__(self, clock=time.time, rng=None):
        self._clock = clock
        self._rng = rng or random.SystemRandom()
        self._pending = {}
        self._mutex = threading.Lock()

    def issue(self, source: str, text: str) -> list:
        words = self._rng.sample(CHALLENGE_WORDS, 3)
        with self._mutex:
            self._pending[source] = {
                "words": words, "text": text, "expires_at": self._clock() + CHALLENGE_TTL_S,
            }
        return words

    def pop(self, source: str):
        """Removes and returns the pending challenge, or None. Any request
        from this source consumes it — one attempt only."""
        with self._mutex:
            return self._pending.pop(source, None)

    def restore(self, source: str, pending: dict):
        pending["expires_at"] = self._clock() + CHALLENGE_TTL_S
        with self._mutex:
            self._pending[source] = pending

    def expired(self, pending: dict) -> bool:
        return self._clock() > pending["expires_at"]


# ---------------------------------------------------------------------------
# Binding the spoken audio to the command text. The text a client sends is
# just a string it claims to have heard; without this check, a stolen
# recording of your voice could be sent alongside ANY text.
# ---------------------------------------------------------------------------
_WAKE_PREFIX = re.compile(r"^(hey\s+)?jarvis[\s,.!]*", re.I)


def text_matches_audio(client_text: str, transcript, min_ratio: float = 0.6) -> bool:
    if not transcript:
        return False
    a = " ".join(_words(client_text))
    b = " ".join(_words(_WAKE_PREFIX.sub("", transcript.strip())))
    if not a or not b:
        return False
    if a in b or b in a:
        return True
    return difflib.SequenceMatcher(None, a, b).ratio() >= min_ratio


# The phone's always-on listener (used when the screen is locked). It now records each command's audio itself
# (wake word, beep, command), so the server can match the voice on EVERY command. A text-only request from this
# source has no voice to check and is refused (see TEXT_ONLY_ALLOWED above).
VOICE_UPGRADE_SOURCES = {"phone_background"}
