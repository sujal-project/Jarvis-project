"""
Jarvis Brain Server — runs on AWS EC2 inside Docker.

Routing works in two layers:
  1. A fast local keyword check for the handful of highest-frequency phrases
     (near-zero latency, no API call).
  2. A Groq-based semantic intent classifier (groq_client.classify_intent)
     for everything else — this is what gives you the "understands meaning,
     not exact phrases" behavior your doc describes, since it's an actual
     LLM call rather than substring matching.

Endpoints:
    POST /command   Main entry point (web portal via proxy, laptop, phone).
    POST /enroll     One-time voice enrollment helper (call locally).
    GET  /healthz    Liveness check.
"""
import os
import re
import time
import base64
import threading
import subprocess
from concurrent.futures import ThreadPoolExecutor
import uuid
from types import SimpleNamespace
from flask import Flask, request, jsonify, g, has_request_context
from flask_socketio import SocketIO, emit, join_room
from dotenv import load_dotenv
from apscheduler.schedulers.background import BackgroundScheduler
import datetime

import device_setup
import devices
import maintenance
import memory
import groq_client
import smart_home
import ledger
import voice_auth
import render_deploy
import action_cache
import tts
import weather
import vision
import calendar_todo
import habits
import gmail
import contacts
import reminders
import web_search
import duckdns
import maps
import security
import stt
import location_state
import app_search
import tone
import documents
import lifetime_memory
import identity
import phone_results
from intents import REGISTRY
import router
import settings_store
import history
import sysstats
import telemetry
import local_handlers
import groq_budget

load_dotenv()

BRAIN_SHARED_SECRET = os.getenv("BRAIN_SHARED_SECRET")
# Lab mode = a hands-free work / study session: the devices stop requiring the wake word while it is on. Your voice is still
# matched on every single utterance. Without a length it ends after this much silence (every command restarts the clock);
# with a length ("for one hour") it ends exactly then. Either way it can never run longer than the maximum.
LAB_MODE_TIMEOUT_SECONDS = int(os.getenv("LAB_MODE_IDLE_SECONDS", 30 * 60))
LAB_MODE_MAX_SECONDS = int(os.getenv("LAB_MODE_MAX_SECONDS", 4 * 3600))

app = Flask(__name__)
app.config["MAX_CONTENT_LENGTH"] = 40 * 1024 * 1024   # refuse absurdly large bodies (documents / audio stay well under this)


def _json_body():
    """The request body as a dict. Broken JSON, a list, a string or null all become {} instead of crashing the route."""
    data = request.get_json(force=True, silent=True)
    return data if isinstance(data, dict) else {}


@app.errorhandler(Exception)
def _json_errors(e):
    """Every failure answers in JSON (the phone and laptop expect JSON, never an HTML error page)."""
    from werkzeug.exceptions import HTTPException
    if isinstance(e, HTTPException):
        return jsonify({"reply": e.name}), e.code
    app.logger.exception("Unhandled error")
    return jsonify({"reply": "Something went wrong on my side, sir."}), 500


@app.before_request
def _start_timer():
    g._t0 = time.time()


@app.after_request
def _log_command_time(resp):
    """One line per command: how long the whole thing took on the server (shows what is slow: voice check, search, speech)."""
    try:
        if request.path == "/command" and hasattr(g, "_t0"):
            print(f"command: HTTP {resp.status_code} in {time.time() - g._t0:.1f}s", flush=True)
    except Exception:  # noqa: BLE001
        pass
    return resp


@app.after_request
def _attach_heard(resp):
    """When the server transcribed a recording itself, tell the screen what it understood ('heard': ...)."""
    import json
    try:
        heard = getattr(g, "heard", None)
        if heard and request.path == "/command" and resp.status_code == 200 and resp.is_json:
            data = resp.get_json(silent=True)
            if isinstance(data, dict) and "heard" not in data:
                data["heard"] = heard
                resp.set_data(json.dumps(data))
    except Exception:  # noqa: BLE001  (an extra field must never break a command)
        app.logger.exception("could not attach what was heard")
    return resp


def _timed(label, fn):
    """Prints how long a slow step took ('timing: think 6.1s'), so we can see WHERE a slow command spent its time."""
    import functools

    @functools.wraps(fn)
    def wrapper(*a, **k):
        t0 = time.time()
        try:
            return fn(*a, **k)
        finally:
            print(f"timing: {label} {time.time() - t0:.1f}s", flush=True)
    return wrapper



def _cors_origins():
    """Browsers are not supposed to open this socket at all (only your own
    laptop agent and phone app do, and native clients send no Origin header,
    so they are not affected by CORS). Default = same-origin only. If you
    ever need a browser page to connect, list it in SOCKETIO_CORS_ORIGINS
    (comma separated)."""
    raw = os.getenv("SOCKETIO_CORS_ORIGINS", "").strip()
    return [o.strip() for o in raw.split(",") if o.strip()] or None


# A few seconds of voice is well under 1 MB; refuse anything absurdly large
# before it is decoded (stops memory-exhaustion by huge uploads).
app.config["MAX_CONTENT_LENGTH"] = int(os.getenv("MAX_REQUEST_MB", "25")) * 1024 * 1024

socketio = SocketIO(app, cors_allowed_origins=_cors_origins(), async_mode="threading",
                    max_http_buffer_size=50 * 1024 * 1024)   # photos / files between devices

ledger.init_schema()
memory.start_purge_scheduler()
sysstats.install_log_capture()
sysstats.start_sampler()
duckdns.start()
ledger.start_auto_purge_scheduler(int(os.getenv("LEDGER_RETENTION_DAYS", "365")))

reminder_scheduler = BackgroundScheduler()
reminder_scheduler.start()


def _push_reminder(reminder: dict):
    """Instant delivery for whoever's connected right now. Even if this
    push reaches nobody (nothing connected, or a socket drop), the
    reminder isn't lost — pull_due() below still returns it to the next
    phone/laptop poll, so it just arrives a little later instead."""
    text = f"Reminder, sir: {reminder['text']}."
    payload = {"action": "reminder_alert", "raw_text": text, "audio_base64": tts.synthesize_base64_cached(text)}
    for room in ("phone", "laptop"):
        if any(r == room for r in connected_devices.values()):
            socketio.emit("jarvis_action", payload, room=room)


def _schedule_reminder(reminder: dict):
    run_at = datetime.datetime.fromisoformat(reminder["when_iso"])
    if run_at <= datetime.datetime.now():
        return  # already due — the next poll will pick it straight up
    reminder_scheduler.add_job(_push_reminder, "date", run_date=run_at, args=[reminder], id=reminder["id"])


# Re-arm push jobs for anything still pending after a server restart —
# APScheduler's in-memory jobs don't survive a restart, but reminders.json does.
for _r in reminders.get_all_pending():
    _schedule_reminder(_r)

# Speed: pre-make the audio for every already-learned fast reply now, at
# startup, instead of the first time each one is actually needed after a
# restart. Scoped to just phone-hardware and smart-home lines
# (action_cache.py) plus the automatic security messages — these are the
# commands used constantly, so keeping them instant is worth it. Laptop
# commands and everything else still get a freshly written reply every
# time (see generate_action_reply/generate_reply in groq_client.py) —
# there's nothing fixed to pre-cache for those.
_fixed_lines = action_cache.all_cached() + [
    "Voice not recognized. Access denied.",
    "Unverified voice attempt via phone.",
    "Unverified voice attempt via laptop.",
    "Unverified voice attempt via web-portal.",
]
groq_client.generate_reply = _timed("think", groq_client.generate_reply)
tts.synthesize_base64_cached = _timed("speak", tts.synthesize_base64_cached)
tts.preload_common_replies(_fixed_lines)

# --- In-memory runtime state ---------------------------------------------
connected_devices: dict[str, str] = {}   # sid -> room name ("laptop" / "phone")
_last_command_ts = time.time()
lab_mode = {"active": False, "timer": None, "until": 0.0, "hard": False, "started": 0.0}
TRANSLATION_MODE_TIMEOUT_SECONDS = 5 * 60
# Global, not per-source, same reasoning as lab_mode — one person, one
# live conversation at a time. my_language = what you hear things
# translated into; their_language = the other person's language.
translation_mode = {"active": False, "timer": None, "my_language": "English", "their_language": None}
# When active, the NEXT voice message received (from anyone) is treated as
# a guest's enrollment sample instead of a normal command — see the
# "start_guest_enrollment" handling in the /command route. Collects several
# samples (voice_auth.GUEST_SAMPLES_REQUIRED) before actually enrolling.
pending_enrollment = {"active": False, "expires_at": 0.0, "embeddings": [], "guest_name": None}

# Failed-attempt lockout: too many wrong voice checks in a short window
# locks out ALL commands for a cooldown, not just repeats the per-attempt
# security alert. This is what makes repeatedly trying different
# recordings against the checker actually costly instead of free.
VOICE_FAILURE_LIMIT = 3
_lockout_tracker = security.LockoutTracker(max_failures=VOICE_FAILURE_LIMIT, window_s=600, lock_s=300)


def _register_voice_failure(source: str):
    """Per-source, not global — a stranger failing repeatedly on your phone
    doesn't also lock out your laptop, which never did anything wrong."""
    just_locked = _lockout_tracker.record_failure(source)
    if just_locked:
        # This is worth a real alert beyond the normal per-attempt one —
        # several wrong voices in a row is a much stronger signal than one.
        socketio.emit(
            "jarvis_action",
            {"action": "show_alert", "raw_text": f"Repeated failed voice attempts from {source} — locked out for 5 minutes."},
            room="phone",
        )
        ledger.log_event(source, "voice_lockout_triggered", "", False, f"{VOICE_FAILURE_LIMIT} failures in window")


# Superseded by security.STEP_UP_INTENTS + the live spoken-challenge flow
# below (a fresh, unpredictable 3-word challenge is a stronger defense
# against a replayed recording than a fixed score threshold, since a
# replayed clip can't answer a challenge it's never heard). Kept here as a
# one-line historical note rather than silently vanishing from the diff.
_challenge_manager = security.ChallengeManager()
_state_lock = threading.Lock()

FAST_KEYWORDS = {
    "open vs code": "open_vscode",
    "webcam": "capture_webcam",
    "screenshot": "capture_screen",
    "vibrat": "vibrate",
    "bedroom light": None,   # handled by smart_home resolver below
    "living room light": None,
}


# Old devices (and the web proxy) that were never paired authenticate with the shared secret. Set ALLOW_SHARED_SECRET=0 once every device is
# paired, and a revoked / unpaired device can no longer get in at all.
ALLOW_SHARED_SECRET = os.getenv("ALLOW_SHARED_SECRET", "1") != "0"
_sid_device: dict[str, str] = {}         # socket id -> paired device id (devices that never paired are simply absent)


def authorized(req) -> bool:
    """A device proves itself with X-Device-Id + its OWN secret. A device that names an id is judged ONLY on that: a revoked or wrong
    device is refused even if it also happens to know the shared secret. Without an id, the shared secret works (old devices, the web proxy)
    unless ALLOW_SHARED_SECRET=0. Constant-time comparisons; fails closed if no secret was ever set."""
    provided = req.headers.get("X-Brain-Secret")
    device_id = (req.headers.get("X-Device-Id") or "").strip()
    if device_id:
        ok = bool(devices.verify(device_id, provided))
        g.device_id = device_id if ok else None
        return ok
    ok = ALLOW_SHARED_SECRET and security.secrets_match(provided, BRAIN_SHARED_SECRET)
    g.device_id = None
    return ok


def _online_device_ids() -> set:
    return {_sid_device[sid] for sid in connected_devices if sid in _sid_device}


def _anonymous_counts() -> dict:
    out = {}
    for sid, room in connected_devices.items():
        if sid not in _sid_device:
            out[room] = out.get(room, 0) + 1
    return out


@app.route("/healthz")
def healthz():
    return jsonify({"status": "ok", "connected_devices": len(connected_devices)})


@app.route("/identity", methods=["GET"])
def get_identity():
    """
    Clients (laptop wake listener, phone app, phone background service)
    poll this to learn the current wake word. Behind the shared secret like
    everything else — the assistant's name isn't something a stranger
    needs to be able to look up.
    """
    if not authorized(request):
        return jsonify({"error": "unauthorized"}), 401
    return jsonify({"name": identity.get_name(), "wake_phrases": identity.get_wake_phrases()})


@app.route("/reminders/due", methods=["GET"])
def reminders_due():
    """
    Polled every ~60 seconds by the phone's background service and the
    laptop's wake listener — this is the "catch-up" path so a reminder
    still gets spoken even if nothing was connected the exact moment it
    fired. Each reminder is marked delivered the first time it's pulled
    here, so it's only spoken once even if both devices poll around the
    same time.
    """
    if not authorized(request):
        return jsonify({"reminders": []}), 401
    due = reminders.pull_due()
    out = []
    for r in due:
        text = f"Reminder, sir: {r['text']}."
        out.append({"text": text, "audio_base64": tts.synthesize_base64_cached(text)})
    return jsonify({"reminders": out})


@app.route("/command", methods=["POST"])
def command():
    global _last_command_ts
    _last_command_ts = time.time()          # the nightly maintenance only restarts the server when nobody has used it for a while
    if not authorized(request):
        return jsonify({"reply": "unauthorized"}), 401

    g.ui = None
    payload = request.get_json(force=True, silent=True)
    if not isinstance(payload, dict):
        return jsonify({"reply": "Bad request."}), 400
    text = payload.get("text") or ""
    if not isinstance(text, str):
        return jsonify({"reply": "Bad request."}), 400
    text = text.strip()
    # Collapse whatever the client claims into a fixed set of names, so the
    # failed-voice lockout can't be dodged by sending a new made-up source
    # name with every attempt.
    source = security.normalize_source(payload.get("source", "unknown"))
    client_ip_hash = str(payload.get("client_ip_hash", ""))[:64]
    audio_b64 = payload.get("audio_base64")
    if audio_b64 is not None and not isinstance(audio_b64, str):
        return jsonify({"reply": "Bad request."}), 400

    # Lockout: too many failed voice checks recently blocks ALL commands —
    # even a correctly-matched one — until the cooldown passes. This is
    # what actually raises the cost of someone repeatedly trying different
    # recordings/clones against the checker, rather than letting unlimited
    # free attempts happen back to back.
    locked_seconds = _lockout_tracker.seconds_locked(source)
    if locked_seconds > 0:
        remaining_min = max(1, round(locked_seconds / 60))
        reply = f"Locked out after repeated failed voice checks, sir. Try again in about {remaining_min} minute(s)."
        return jsonify({"reply": reply, "audio_base64": tts.synthesize_base64_cached(reply)}), 403

    # Guest-enrollment window: opened only by a command the OWNER's voice
    # already passed (see start_guest_enrollment). This check has to come
    # BEFORE the normal voice check below — the new person isn't enrolled
    # yet, so the normal check would reject them as a stranger and trigger
    # the intrusion alert before enrollment ever got a chance to happen.
    # Collects voice_auth.GUEST_SAMPLES_REQUIRED separate phrases, not just
    # one — a single short sample makes a weak, easily-confused voiceprint.
    if pending_enrollment["active"]:
        if time.time() > pending_enrollment["expires_at"]:
            pending_enrollment.update({"active": False, "embeddings": [], "guest_name": None})
            reply = "That took too long, sir — ask me again when they're ready."
            return jsonify({"reply": reply, "audio_base64": tts.synthesize_base64_cached(reply)})
        if not audio_b64:
            reply = "I need to actually hear their voice, sir — that came through as text only."
            return jsonify({"reply": reply, "audio_base64": tts.synthesize_base64_cached(reply)})

        wav_path = _audio_to_wav_tempfile(audio_b64)
        if wav_path is None:
            reply = "Couldn't make sense of that audio, sir — have them try again."
            return jsonify({"reply": reply, "audio_base64": tts.synthesize_base64_cached(reply)})
        try:
            try:
                who = voice_auth.identify(wav_path)
            except RuntimeError:
                who = {"role": None}

            if who["role"] == "owner":
                # Your own voice — don't save it as a guest. Window stays open.
                reply = "That was your voice, sir — I need the guest to speak, not you."
            elif who["role"] == "guest":
                pending_enrollment.update({"active": False, "embeddings": [], "guest_name": None})
                reply = f"{who['name']} already has access, sir."
            else:
                if pending_enrollment["guest_name"] is None:
                    name = groq_client.extract_person_name(text)
                    if not name:
                        reply = "Could you have them clearly say their name first, please?"
                        return jsonify({"reply": reply, "audio_base64": tts.synthesize_base64_cached(reply)})
                    pending_enrollment["guest_name"] = name

                pending_enrollment["embeddings"].append(voice_auth.embed(wav_path).tolist())
                pending_enrollment["expires_at"] = time.time() + 60  # extend window for the next phrase
                collected = len(pending_enrollment["embeddings"])
                name = pending_enrollment["guest_name"]

                if collected < voice_auth.GUEST_SAMPLES_REQUIRED:
                    still_needed = voice_auth.GUEST_SAMPLES_REQUIRED - collected
                    reply = f"Got it, {name}. Say {still_needed} more short phrase(s), please."
                else:
                    embeddings = pending_enrollment["embeddings"]
                    pending_enrollment.update({"active": False, "embeddings": [], "guest_name": None})
                    if voice_auth.guest_count() >= voice_auth.MAX_GUESTS:
                        reply = f"Sorry, sir — already at the {voice_auth.MAX_GUESTS}-guest limit. Revoke someone first."
                    else:
                        ok, reason = voice_auth.enroll_guest(name, embeddings)
                        reply = (
                            f"Done, sir. {name} now has standard guest access — lights, weather, basic chat, nothing sensitive."
                            if ok else f"Couldn't enroll {name}, sir — {reason}."
                        )
        finally:
            os.unlink(wav_path)
        return jsonify({"reply": reply, "audio_base64": tts.synthesize_base64_cached(reply)})

    # Live translation mode: once active, ANY voice is accepted without the
    # normal owner/guest check — the entire point is translating for
    # someone who was never enrolled at all. A stop phrase is checked first
    # with simple keyword matching (not a full classification call) so
    # ending the session doesn't itself get translated into the other
    # language instead of actually stopping. Only reachable once the owner
    # has already authenticated to start the session in the first place.
    STOP_TRANSLATION_PHRASES = ("stop translation", "translation mode off", "end translation", "stop translating")
    if translation_mode["active"] and not any(p in text.lower() for p in STOP_TRANSLATION_PHRASES):
        # No server-side audio processing needed here at all — translation
        # works off the text the client already transcribed, so there's no
        # wav file to convert or clean up on this path.
        _touch_translation_mode()
        translated = groq_client.translate_live(text, translation_mode["my_language"], translation_mode["their_language"])
        ledger.log_event(source, "live_translation", client_ip_hash, True, text[:150])
        return jsonify({
            "reply": translated,
            "audio_base64": tts.synthesize_base64_cached(translated),
            "translation_mode_active": True,
            **_lab_fields(),
        })

    # No audio at all (e.g. the laptop hotkey listener, or the phone's
    # background listener, which can't hand over raw audio). There's no
    # voice to check, so there's no real identity — NOT owner-level trust.
    # Bounded to a tiny, explicit, hard-coded allowlist per source instead —
    # if the shared secret ever leaked, the damage a text-only request
    # could do stays small, instead of granting full owner access.
    role, guest_name, allowed_intents, score = "device", None, None, None
    wav_path = None
    pre_transcript = pre_command = None
    wake_free = bool(payload.get("wake_free"))        # lab mode: an utterance heard WITHOUT the wake word
    if wake_free and (not audio_b64 or not lab_mode["active"]):
        return jsonify({"reply": "", "audio_base64": None, "ignored": True, **_lab_fields()})   # no audio to check, or lab mode already over
    if audio_b64:
        wav_path = _audio_to_wav_tempfile(audio_b64)
        # The phone's background listener sends one clip: wake word + command, said in one breath. Check the wake word
        # FIRST — the on-phone detector sometimes fires on a TV or a stranger, and that must be ignored quietly, not
        # counted as a failed voice check or an intruder. Then the voice is matched on the whole clip as usual.
        if wav_path and payload.get("wake_in_audio") and not text.strip():
            gain0 = float(settings_store.get("mic_gain", 1.0))
            pre_transcript = stt.transcribe(wav_path, gain=gain0)
            heard_wake, pre_command = identity.strip_wake_phrase(pre_transcript)
            if not heard_wake or not pre_command.strip():
                os.unlink(wav_path)
                ledger.log_event(source, "wake_not_confirmed", client_ip_hash, True, pre_transcript[:120])
                return jsonify({"reply": "", "audio_base64": None, "ignored": True})
        voice_result = (
            {"role": None, "name": None, "allowed_intents": None, "score": 0.0}
            if wav_path is None else _identify_from_wav(wav_path)
        )
        role, guest_name, allowed_intents, score = (
            voice_result["role"], voice_result["name"], voice_result["allowed_intents"], voice_result["score"]
        )
        if wake_free and role != "owner":
            # Ambient speech (a visitor, a TV, a guest) with no wake word is NOT an attempt to command Jarvis: ignore it
            # quietly — no failed-voice count, no intrusion alert, and it is not even transcribed.
            os.unlink(wav_path)
            return jsonify({"reply": "", "audio_base64": None, "ignored": True, **_lab_fields()})
        ledger.log_event(source, "voice_check", client_ip_hash, role is not None, f"role={role} score={score:.3f} geo={str(payload.get('geo', ''))[:40]}")
        if role is None:
            _register_voice_failure(source)
            _trigger_intrusion_response(source)
            if wav_path:
                os.unlink(wav_path)
            reply = "Voice not recognized. Access denied."
            return jsonify({"reply": reply, "audio_base64": tts.synthesize_base64_cached(reply)}), 403
        _lockout_tracker.reset(source)  # a genuine match clears this source's failure streak
    else:
        allowed_intents = list(security.TEXT_ONLY_ALLOWED.get(source, set()))
        # Text only = no voice to check. The phone's background listener records every command, so a text-only request
        # from it is refused (unless the owner listed harmless commands in PHONE_BG_TEXT_ONLY). No random words here:
        # those are only for risky commands, and only after the voice itself has matched.
        if source in security.VOICE_UPGRADE_SOURCES and text:
            guess, _guess_params = _resolve(text, source)
            if guess not in allowed_intents:
                ledger.log_event(source, "voice_required", client_ip_hash, False, text[:150])
                reply = "I need to hear your voice for that, sir. Say Hey Jarvis, wait for the beep, then say your command."
                return jsonify({"reply": reply, "audio_base64": tts.synthesize_base64_cached(reply)}), 403

    if audio_b64 and wav_path and role == "guest" and not text.strip() and source.startswith("phone"):
        text = (pre_command if pre_command is not None else stt.transcribe(wav_path)).strip()   # a guest's recording-only command: the server's transcript is the command

    # Every owner command WITH audio gets its transcript checked against
    # the text the client claims was said — without this, a stolen
    # recording of you saying something harmless could be replayed
    # alongside ANY malicious command text, since a client's claimed text
    # is otherwise just trusted at face value. Cheap enough to run always,
    # not just for high-security actions.
    if audio_b64 and wav_path and role == "owner":
        ja_mode = bool(settings_store.get("japanese_mode", False))
        gain = float(settings_store.get("mic_gain", 1.0)) if source.startswith("phone") else 1.0
        transcript = pre_transcript if pre_transcript is not None else stt.transcribe(wav_path, multilingual=ja_mode, gain=gain)
        if pre_command is not None:
            text = pre_command   # one-breath "Jarvis, <command>": the wake word was cut off above; the rest IS the command
        elif wake_free:
            # Lab mode: no wake word. The server's own transcript is the command (the wake word is cut off if you said it anyway).
            # One-word murmurs ("yes", "um") are ignored — except in Japanese practice, where short answers are the point.
            found, rest = identity.strip_wake_phrase(transcript)
            text = (rest if found and rest.strip() else transcript).strip()
            if not text or (not ja_mode and len(text.split()) < 2):
                os.unlink(wav_path)
                return jsonify({"reply": "", "audio_base64": None, "ignored": True, **_lab_fields()})
        elif not text.strip() and source.startswith("phone") and transcript.strip():
            text = transcript   # the phone sent only the recording (wake word, beep, command): the server's own transcript IS the command
            g.heard = text      # sent back so the screen can show what was understood
        elif not text.strip() and source == "web-portal" and transcript.strip():
            # The web terminal on a PHONE cannot use the browser's speech-to-text (the phone lets only one thing hold the
            # microphone), so it sends only the recording. As with the phone app, the server's own transcript IS the command
            # (so a stolen recording can only replay what you actually said). A spoken "Jarvis" in front is dropped.
            found, rest = identity.strip_wake_phrase(transcript)
            text = (rest if found and rest.strip() else transcript).strip()
            g.heard = text      # sent back so the terminal shows your words, not just "voice command"
        elif ja_mode and transcript.strip():
            text = transcript   # Japanese practice: the phone/browser recognizers are English-only, so trust the server's own transcript
        elif not security.text_matches_audio(text, transcript):
            os.unlink(wav_path)
            ledger.log_event(source, "text_audio_mismatch", client_ip_hash, False, text[:200])
            reply = "What you said doesn't match what I actually heard, sir — rejected as a precaution."
            return jsonify({"reply": reply, "audio_base64": tts.synthesize_base64_cached(reply)}), 403

        # Answering an open challenge? This request's job is to prove you're
        # live right now (not a replayed recording), not to run a new
        # command — the ORIGINAL pending action runs if the challenge words
        # are heard in this audio, whatever the newly-spoken text says.
        pending_challenge = _challenge_manager.pop(source)
        if pending_challenge is not None:
            if _challenge_manager.expired(pending_challenge):
                os.unlink(wav_path)
                reply = "That challenge expired, sir — go ahead and ask again."
                return jsonify({"reply": reply, "audio_base64": tts.synthesize_base64_cached(reply)}), 403
            os.unlink(wav_path)
            if not security.challenge_passed(pending_challenge["words"], transcript):
                ledger.log_event(source, "challenge_failed", client_ip_hash, False, transcript[:200])
                reply = "That didn't match the security phrase, sir — rejected."
                return jsonify({"reply": reply, "audio_base64": tts.synthesize_base64_cached(reply)}), 403
            # Passed — run the action that was actually requested originally.
            text = pending_challenge["text"]
            urgent = tone.detect_urgency(audio_b64)
            intent, params = _resolve(text, source)
            habits.log_command(intent, source)
            reply = _dispatch(intent, text, source, urgent=urgent, params=params)
            return jsonify({"reply": reply, "audio_base64": _audio_for(reply, source), "ui": getattr(g, "ui", None)})

        # A high-value action, matched as owner, no challenge open yet —
        # issue one instead of acting immediately. A replayed old recording
        # of you can't answer a challenge it's never heard.
        likely_intent, _likely_params = _resolve(text, source)
        if likely_intent in security.STEP_UP_INTENTS:
            words = _challenge_manager.issue(source, text)
            os.unlink(wav_path)
            reply = f"For a security action like this, sir, please say: {', '.join(words)}."
            return jsonify({"reply": reply, "audio_base64": tts.synthesize_base64_cached(reply)})

    if wav_path:
        os.unlink(wav_path)

    if not text:
        return jsonify({"reply": "Empty command."}), 400

    # Two of your devices in one room can both hear one sentence: only the first to arrive is acted on (a device repeating itself is fine).
    device_id = getattr(g, "device_id", None)
    if device_id:
        devices.touch(device_id, active=True)        # "the device you spoke on last" is where unnamed orders go when you speak from the other kind
        if not devices.claim_command(text, device_id):
            return jsonify({"reply": "", "audio_base64": None, "ignored": True, "duplicate": True, **_lab_fields()})

    urgent = tone.detect_urgency(audio_b64) if audio_b64 else False

    ledger.log_event(source, "command", client_ip_hash, True, text)
    _touch_lab_mode()

    # Multiple requests in one sentence ("find the nearest combini AND
    # maximize brightness AND turn off the bathroom light") get split into
    # separate commands and run one after another — not just the first one
    # picked and the rest silently dropped, which is what happened before.
    sysstats.note("commands")
    sub_commands = groq_client.split_commands(text)
    if len(sub_commands) > 1:
        replies, denied, asked_maintenance = [], False, False
        for sub_text in sub_commands:
            sub_intent, sub_params = _resolve(sub_text, source)
            denial = security.check_permission(sub_intent, role, allowed_intents)
            denied = denied or bool(denial)
            asked_maintenance = asked_maintenance or sub_intent.startswith("maintenance_")
            habits.log_command(sub_intent, source)
            replies.append(denial or _dispatch(sub_intent, sub_text, source, urgent=urgent, params=sub_params))
        reply = " ".join(replies)
    else:
        intent, params = _resolve(text, source)
        denial = security.check_permission(intent, role, allowed_intents)
        denied, asked_maintenance = bool(denial), intent.startswith("maintenance_")
        habits.log_command(intent, source)
        reply = denial or _dispatch(intent, text, source, urgent=urgent, params=params)

    # The first command after a new overnight maintenance report: say the night's result first (once, to the verified owner only).
    if asked_maintenance:
        maintenance.mark_briefed()
    elif role == "owner" and not denied:
        morning = maintenance.claim_morning_summary()
        if morning:
            reply = f"{morning} {reply}"

    return jsonify({
        "reply": reply,
        "audio_base64": _audio_for(reply, source),
        "translation_mode_active": translation_mode["active"],
        **_lab_fields(),
        "ui": getattr(g, "ui", None),
    })


@app.route("/enroll", methods=["POST"])
def enroll():
    if not authorized(request):
        return jsonify({"reply": "unauthorized"}), 401
    payload = _json_body()
    # voice_auth.enroll() needs a LIST of recordings (at least 3). The old
    # code passed one string, which Python then looped over letter by letter.
    paths = payload.get("audio_paths")
    if paths is None and payload.get("audio_path"):
        paths = [payload["audio_path"]]
    if not isinstance(paths, list) or not paths:
        return jsonify({"reply": "Send 'audio_paths': a list of at least 3 recording paths."}), 400
    try:
        voice_auth.enroll(paths)
    except (ValueError, OSError) as e:
        return jsonify({"reply": f"Enrollment refused: {e}"}), 400
    return jsonify({"reply": "enrolled"})


@app.route("/pair", methods=["POST"])
def pair():
    """A NEW device turns a one-time pairing code (said by Jarvis, valid 10 minutes, works once) into its own device id + secret. No secret is
    needed to call this — the code is the proof — so wrong codes are rate-limited and locked out. The secret is shown ONCE."""
    payload = _json_body()
    try:
        dev = devices.redeem_pairing_code(payload.get("code"), payload.get("kind", ""), payload.get("name", ""))
    except PermissionError as e:
        ledger.log_event("pairing", "pair_locked", "", False, "too many wrong codes")
        return jsonify({"ok": False, "reply": str(e)}), 429
    except ValueError as e:
        ledger.log_event("pairing", "pair_failed", "", False, "invalid code")
        return jsonify({"ok": False, "reply": str(e)}), 400
    ledger.log_event(dev["kind"], "device_paired", "", True, dev["name"])
    try:
        _announce(f"{dev['name']} is now paired, sir.")
    except Exception:  # noqa: BLE001
        pass
    return jsonify({"ok": True, **dev})


@app.route("/devices")
def devices_list():
    """Your devices by name — no secrets. For the setup screens."""
    if not authorized(request):
        return jsonify({"reply": "unauthorized"}), 401
    online = _online_device_ids()
    return jsonify({"devices": [{"id": d["id"], "name": d["name"], "kind": d["kind"], "online": d["id"] in online, "last_seen": d.get("last_seen")}
                                for d in devices.all_devices()], "unpaired_connections": _anonymous_counts()})


@app.route("/setup/report", methods=["POST"])
def setup_report():
    """
    A phone (Setup screen) or a laptop (jarvis_setup.py / "check my setup") posts a small report about itself — Android version,
    which permissions and special switches are on; operating system, which tools and libraries exist — and gets back, in plain
    words, what works, what is limited, and exactly what to do about the rest. Read-only: it changes nothing.
    """
    if not authorized(request):
        return jsonify({"reply": "unauthorized"}), 401
    payload = _json_body()
    kind = payload.get("platform")
    if kind not in ("phone", "laptop") or not isinstance(payload.get("report"), dict):
        return jsonify({"reply": "Send {'platform': 'phone' or 'laptop', 'report': {...}}."}), 400
    result = device_setup.evaluate(kind, payload["report"])
    ledger.log_event(kind, "setup_check", "", not result["needs"], f"{result['ready']}/{result['total']} areas ready")
    return jsonify(result)


@app.route("/enroll/prompts")
def enroll_prompts():
    if not authorized(request):
        return jsonify({"reply": "unauthorized"}), 401
    return jsonify({"prompts": voice_auth.ENROLL_PROMPTS, "minimum": voice_auth.MIN_OWNER_SAMPLES})


@app.route("/enroll/status")
def enroll_status():
    if not authorized(request):
        return jsonify({"reply": "unauthorized"}), 401
    st = voice_auth.owner_status()
    return jsonify({"enrolled": st is not None, **(st or {})})


@app.route("/enroll/owner", methods=["POST"])
def enroll_owner():
    """
    Guided enrollment from the phone app: it records the sentences from /enroll/prompts and uploads them here, so there
    is nothing to convert, copy or run on the server. First time: any authorized request. Replacing an EXISTING
    voiceprint additionally needs `confirm_clip` — a short recording that must match the voiceprint you have now —
    so someone who only has the shared secret cannot swap your voice for theirs.
    """
    if not authorized(request):
        return jsonify({"reply": "unauthorized"}), 401
    payload = _json_body()
    clips = payload.get("clips")
    if not isinstance(clips, list) or not (voice_auth.MIN_OWNER_SAMPLES <= len(clips) <= 12):
        return jsonify({"ok": False, "reply": f"Send {voice_auth.MIN_OWNER_SAMPLES} to 12 recordings in 'clips'."}), 400

    if voice_auth.owner_status() is not None:
        confirm = payload.get("confirm_clip")
        if not confirm:
            return jsonify({"ok": False, "needs_confirm": True,
                            "reply": "You already have a voiceprint. To replace it, first record a confirmation clip so I know it is you."}), 403
        cpath = _audio_to_wav_tempfile(confirm)
        who = _identify_from_wav(cpath) if cpath else {"role": None}
        if cpath:
            os.unlink(cpath)
        if who["role"] != "owner":
            _register_voice_failure("phone")
            ledger.log_event("phone", "owner_reenroll_denied", "", False, "confirmation clip did not match")
            return jsonify({"ok": False, "reply": "That confirmation didn't match your current voice, so I did not change anything."}), 403

    paths, problems = [], []
    try:
        for n, b64 in enumerate(clips, 1):
            p = _audio_to_wav_tempfile(b64)
            if p is None:
                problems.append(f"recording {n} could not be read")
                continue
            paths.append(p)
            secs = voice_auth.audio_seconds(p)
            if secs < voice_auth.MIN_ENROLL_SECONDS:
                problems.append(f"recording {n} is only {secs:.1f} seconds — it needs at least {voice_auth.MIN_ENROLL_SECONDS}")
        if problems:
            return jsonify({"ok": False, "problems": problems, "reply": "Some recordings were too short or unreadable: " + "; ".join(problems) + "."}), 400
        try:
            embeddings = [voice_auth.embed(p) for p in paths]
            worst, threshold = voice_auth.enroll_owner_embeddings(embeddings)
        except ValueError as e:
            return jsonify({"ok": False, "reply": f"Enrollment refused: {e}"}), 400
    finally:
        for p in paths:
            try:
                os.unlink(p)
            except OSError:
                pass
    ledger.log_event("phone", "owner_enrolled", "", True, f"samples={len(clips)} worst={worst:.2f} threshold={threshold:.2f}")
    return jsonify({"ok": True, "samples": len(clips), "worst": round(float(worst), 2), "threshold": round(float(threshold), 2),
                    "encrypted": voice_auth.storage_encrypted(),
                    "reply": "Your voice is enrolled, sir."})


@app.route("/vision/describe", methods=["POST"])
def vision_describe():
    """
    Called directly by the phone's screen-capture service after it grabs a
    frame — bypasses the normal intent-classification pipeline since we
    already know exactly what's needed here: describe this one image.
    """
    if not authorized(request):
        return jsonify({"reply": "unauthorized"}), 401
    payload = _json_body()
    image_b64 = payload.get("image_base64")
    if not image_b64:
        return jsonify({"reply": "No image received."}), 400
    description = vision.describe_image(image_b64)
    ledger.log_event("phone", "phone_screen_vision", "", True, description[:200])
    return jsonify({"reply": description, "audio_base64": tts.synthesize_base64(description)})


@app.route("/documents/edit_existing", methods=["POST"])
def edit_existing_document():
    """
    Real file editing — reads a file a device already has, asks DeepSeek to
    revise its actual content per the instruction, and returns a rebuilt
    file of the same type. Called directly by the laptop agent or the phone
    app, which already have the file; this endpoint never touches disk on
    the server itself.
    """
    if not authorized(request):
        return jsonify({"reply": "unauthorized"}), 401
    payload = _json_body()
    file_b64 = payload.get("file_base64")
    filename = str(payload.get("filename") or "document")
    instruction = str(payload.get("instruction") or "")
    if not file_b64:
        return jsonify({"reply": "No file received."}), 400

    extension = filename.rsplit(".", 1)[-1] if "." in filename else "txt"
    try:
        file_bytes = base64.b64decode(file_b64)
        existing_text = documents.extract_text(file_bytes, extension)
    except Exception as e:
        return jsonify({"reply": f"Couldn't read that file, sir — {e}"}), 400

    new_text = groq_client.edit_document_text(existing_text, instruction)
    doc_type = documents.doc_type_for_extension(extension)
    new_file_bytes, new_filename = documents.build_file(doc_type, filename.rsplit(".", 1)[0], new_text)
    ledger.log_event("documents", "edit_existing_file", "", True, f"{filename}: {instruction[:150]}")
    return jsonify({
        "reply": f"Updated {filename}, sir.",
        "filename": new_filename,
        "file_base64": base64.b64encode(new_file_bytes).decode(),
    })


# --- Intent resolution & dispatch -----------------------------------------

_DESCRIBE_WORDS = ("describe", "what do you see", "what can you see", "look through", "who is", "anyone", "what's happening")


def _resolve_intent(text: str) -> str:
    lower = text.lower()
    # "describe the webcam" must NOT hit the plain "webcam" shortcut (which
    # only takes a photo and never looks at it).
    if "webcam" in lower and any(w in lower for w in _DESCRIBE_WORDS):
        return "describe_webcam"
    for phrase, intent in FAST_KEYWORDS.items():
        if phrase in lower and intent:
            return intent
    if smart_home.resolve_entity(text):
        if "off" in lower or "shut" in lower:
            return "light_off"
        if "dim" in lower or "%" in lower or "percent" in lower:
            return "light_dim"
        return "light_on"
    # Whole word only — plain `"fan" in lower` also matched "fantastic",
    # "fancy", "Fantasy" and switched the fan on.
    if re.search(r"\bfans?\b", lower):
        return "fan_off" if ("off" in lower) else "fan_on"
    if "leaving home" in lower or "power cut" in lower:
        return "leaving_home_scene"
    return groq_client.classify_intent(text)


def _device_room_for_source(source: str) -> str:
    """
    Which socket room a reply/file should go to, based on where the request
    came from. "laptop" and "laptop_hotkey" both mean the laptop; anything
    else (phone, phone_background, web-portal) defaults to the phone, since
    the web portal has no persistent socket connection of its own to push a
    file to — it's just a one-shot HTTP request/response.
    """
    if source.startswith("laptop"):
        return "laptop"
    return "phone"


INTRUSION_COOLDOWN_SECONDS = int(os.getenv("INTRUSION_COOLDOWN_SECONDS", "60"))
_last_intrusion: dict[str, float] = {}


def _trigger_intrusion_response(source: str):
    """
    Proactive security response — Section 20's "he watches your back" behavior.
    Fires automatically the moment a voice check fails; no follow-up questions,
    no waiting for a manual secure_perimeter command.

    Throttled: at most one webcam + screenshot + phone alert per source per
    cooldown. Without this, anyone who could reach the web portal could fire
    unlimited failed attempts and make your laptop photograph you non-stop
    and flood your phone. Every attempt is still written to the audit log.
    """
    now = time.time()
    if now - _last_intrusion.get(source, 0.0) < INTRUSION_COOLDOWN_SECONDS:
        ledger.log_event(source, "intrusion_response_throttled", "", False, "inside cooldown window")
        return
    _last_intrusion[source] = now
    laptop_connected = any(r == "laptop" for r in connected_devices.values())
    if laptop_connected:
        socketio.emit(
            "jarvis_action",
            {"action": "capture_webcam", "raw_text": "", "chain": "intrusion_alert"},
            room="laptop",
        )
        socketio.emit(
            "jarvis_action",
            {"action": "capture_screen", "raw_text": "", "chain": "intrusion_alert"},
            room="laptop",
        )
    socketio.emit(
        "jarvis_action",
        {"action": "show_alert", "raw_text": f"Unverified voice attempt via {source}."},
        room="phone",
    )
    ledger.log_event(source, "intrusion_response", "", False, "webcam+screen capture triggered")


def _fast_action_reply(intent: str, text: str) -> str:
    """
    First time this exact action is ever asked for: generates a real reply
    (a few seconds, like any normal command) and saves it. Every time after
    that: hands back the saved reply instantly, no AI call needed. Only
    used for common phone-hardware and smart-home actions — see
    action_cache.py and personas removal notes for why.
    """
    cached = action_cache.get_cached(intent)
    if cached:
        return cached
    generated = groq_client.generate_action_reply(REGISTRY[intent]["desc"], text)
    action_cache.save(intent, generated)
    return generated


# ======================================================================
# Real-result plumbing: every device action now WAITS for the device's actual
# answer (request id -> result), so Jarvis reports what really happened,
# including failures, instead of confirming before anything ran.
# ======================================================================
_pending: dict[str, dict] = {}
_sid_ip: dict[str, str] = {}
_connect_block_until = 0.0
DEFAULT_TIMEOUT = 10
LONG_TIMEOUT = {
    "docker_up": 35, "docker_down": 35, "docker_rebuild": 40, "docker_prune_images": 30, "docker_start_engine": 20, "run_tests": 40,
    "run_build": 40, "find_large_files": 30, "largest_files": 30, "clutter_files": 30, "find_duplicates": 35, "clean_drive": 25,
    "clear_browser_cache": 20, "unzip_latest": 25, "zip_folder": 25, "upload_logs_to_cloud": 40, "git_push": 35,
    "record_phone_audio": 40, "get_location": 15, "describe_webcam": 25, "describe_screen": 20, "capture_webcam": 20,
    "capture_screen": 15, "secure_perimeter": 20, "sync_downloads_to_phone": 25, "send_recordings_to_laptop": 30,
    "docker_stats": 25, "docker_logs": 20,
}
_RESERVED = {"action", "raw_text", "req_id", "origin"}
_TZ = os.getenv("TIMEZONE", "Asia/Kolkata")


def _expire_pending():
    cutoff = time.time() - 15 * 60
    for rid in [r for r, e in _pending.items() if e["created"] < cutoff]:
        _pending.pop(rid, None)


def _choose_targets(room, intent, text, everyone):
    """-> (target device ids or None for 'everyone of that kind, as before', offline message or None)."""
    if everyone:
        return None, None
    speaker = getattr(g, "device_id", None) if has_request_context() else None
    ids = devices.resolve_targets(room, text or "", speaker, _online_device_ids(), intent)
    if ids is None:
        return None, None
    if ids:
        return ids, None
    if any(r == room for sid, r in connected_devices.items() if sid not in _sid_device):
        return None, None                        # nothing paired is online, but an old unpaired one is: keep working as before
    named = devices.match_by_name(text or "", room)
    who = f"Your {named['name']}" if named else f"None of your paired {room}s"
    return None, f"{who} {'is' if named else 'are'} offline, sir."


def call_device(room, intent, text, params=None, timeout=DEFAULT_TIMEOUT, origin="laptop", action=None, everyone=False):
    """Sends an action to ONE laptop or phone — the one you are speaking on, or the one you named — and waits for its real result.
    Devices that were never paired still get it as a group, as before. `everyone=True` sends to every device of that kind.
    Returns the result dict, {"offline": True, ...} if the device isn't connected,
    or None if it didn't answer in time (a late answer is still spoken to you)."""
    if not any(r == room for r in connected_devices.values()):
        return {"ok": False, "offline": True, "error": f"Dispatched to {room}, but no {room} agent is currently connected, sir."}
    targets, offline_msg = _choose_targets(room, intent, text, everyone)
    if offline_msg:
        return {"ok": False, "offline": True, "error": offline_msg}
    _expire_pending()
    rid = uuid.uuid4().hex[:12]
    speaker = getattr(g, "device_id", None) if has_request_context() else None
    entry = {"event": threading.Event(), "result": None, "waiting": True, "intent": intent, "origin": origin, "created": time.time(),
             "expect": set(targets) if targets else None, "speaker": speaker}
    _pending[rid] = entry
    body = {k: v for k, v in (params or {}).items() if k not in _RESERVED}
    payload = {"action": action or intent, "raw_text": text, "req_id": rid, "origin": origin, **body}
    if targets:
        for device_id in targets:
            socketio.emit("jarvis_action", payload, room="dev:" + device_id)
    else:
        socketio.emit("jarvis_action", payload, room=room)
    sysstats.count("actions")
    if entry["event"].wait(timeout):
        _pending.pop(rid, None)
        return entry["result"]
    entry["waiting"] = False
    return None


def speak_to(room, text):
    """Say something out loud on one device."""
    audio = tts.synthesize_base64_cached(text)
    if room == "laptop":
        socketio.emit("speak_result", {"text": text, "audio_base64": audio}, room="laptop")
    else:
        socketio.emit("jarvis_action", {"action": "speak_result", "raw_text": text, "audio_base64": audio}, room=room)


def _announce(text):
    for room in sorted(set(connected_devices.values())):
        speak_to(room, text)


def _late_result(entry, data):
    text = data.get("speak") or ("Done, sir." if data.get("ok") else "That failed, sir.")
    if entry.get("speaker"):                       # say it on the device you were speaking on, not on all of them
        audio = tts.synthesize_base64_cached(text)
        rec = devices.get(entry["speaker"]) or {}
        if rec.get("kind") == "laptop":
            socketio.emit("speak_result", {"text": text, "audio_base64": audio}, room="dev:" + entry["speaker"])
        else:
            socketio.emit("jarvis_action", {"action": "speak_result", "raw_text": text, "audio_base64": audio}, room="dev:" + entry["speaker"])
        return
    speak_to(_device_room_for_source(entry["origin"]), text)


def _find_device_status(text, kind=None):
    d = devices.match_by_name(text, kind)
    if not d:
        return None
    return {"name": d["name"], "online": d["id"] in _online_device_ids(), "ago": devices._ago(time.time() - d.get("last_seen", 0))}


def _make_ctx(source):
    return SimpleNamespace(
        devices=lambda: sorted(set(connected_devices.values())),
        describe_devices=lambda: devices.describe(_online_device_ids(), _anonymous_counts()),
        find_device=lambda text, kind=None: _find_device_status(text, kind),
        call_device=lambda room, intent, text, params=None, timeout=DEFAULT_TIMEOUT: call_device(room, intent, text, params, timeout, origin=source),
        emit=lambda room, event, data: socketio.emit(event, data, room=room),
        chat=lambda text, src=None: _chat_reply(text, src or source, False),
        set_ui=lambda payload: setattr(g, "ui", payload),
        run_step=lambda intent, params, text=None, src=None: _dispatch(intent, text or intent.replace("_", " "), src or source, params=params),
        device_ips=lambda: {room: _sid_ip.get(sid) for sid, room in connected_devices.items()},
        schedule_exit=lambda: threading.Timer(2.0, lambda: os._exit(3)).start(),
    )


# ======================================================================
# Locked phone: some actions need the screen unlocked (opening apps / maps / settings). Instead of failing,
# Jarvis asks you to unlock, holds the request, and runs it the moment you unlock.
# ======================================================================
UNLOCK_WAIT_SECONDS = int(os.getenv("UNLOCK_WAIT_SECONDS", "180"))
_phone_locked = None            # True / False / None (unknown) — updated by the phone
_unlock_queue: list[dict] = []


def _set_phone_locked(locked: bool):
    global _phone_locked
    _phone_locked = locked
    if not locked and _unlock_queue:
        threading.Thread(target=_run_unlock_queue, daemon=True).start()


def _queue_for_unlock(intent, text, source, extra, res, action=None):
    permission = bool(res.get("permission"))
    # Same request asked twice -> keep only the newest.
    for old in [q for q in _unlock_queue if q["intent"] == intent]:
        _unlock_queue.remove(old)
    item = {"id": uuid.uuid4().hex[:8], "intent": intent, "text": text, "origin": source, "extra": dict(extra), "action": action,
            "permission": permission, "attempts": 0, "created": time.time()}
    _unlock_queue.append(item)
    del _unlock_queue[:-3]                               # never hold more than three
    timer = threading.Timer(UNLOCK_WAIT_SECONDS, _expire_unlock, args=(item["id"],))
    timer.daemon = True
    timer.start()
    if permission:
        return ("I need a permission for that, sir, and I can only ask for it with your phone unlocked. "
                "Unlock it and I'll open the permission page.")
    return "Your phone is locked, sir — unlock it and I'll do that straight away."


def _expire_unlock(item_id):
    item = next((q for q in _unlock_queue if q["id"] == item_id), None)
    if item:
        _unlock_queue.remove(item)
        speak_to(_device_room_for_source(item["origin"]), "You didn't unlock the phone, sir, so I've dropped that request.")


def _run_unlock_queue():
    time.sleep(1.0)   # let the home screen settle after the unlock
    while _unlock_queue:
        item = _unlock_queue.pop(0)
        item["attempts"] += 1
        res = call_device("phone", item["intent"], item["text"], item["extra"], LONG_TIMEOUT.get(item["intent"], DEFAULT_TIMEOUT),
                          origin=item["origin"], action=item.get("action"))
        if res and res.get("needs_unlock"):
            msg = ("I've opened the permission page, sir — switch it on, then ask me again." if res.get("permission")
                   else "The phone locked again before I could do that, sir — ask me once more when it's unlocked.")
        elif res is None:
            msg = "I sent that to the phone, sir, but it hasn't answered yet."
        else:
            msg = "Thanks, sir. " + _compose_device_reply(item["intent"], item["text"], item["origin"], res, item["extra"], False, "phone")
        speak_to(_device_room_for_source(item["origin"]), msg)


def _resolve(text: str, source: str):
    """-> (intent, params). Rule router first (exact, knows phone vs laptop),
    then the old keyword + AI classifier for whatever the rules don't cover."""
    r = router.route(text, source)
    if r and r.intent in REGISTRY:
        return r.intent, dict(r.params)
    return _resolve_intent(text), {}


def _audio_for(reply: str, source: str):
    """Voice reply audio for the requester, honouring 'switch the speaker to the
    laptop' / 'play on both speakers'."""
    audio = tts.synthesize_base64_cached(reply)
    node = settings_store.get("speaker_node", "origin")
    targets = {"laptop", "phone"} if settings_store.get("dual_speakers", False) else ({node} if node in ("laptop", "phone") else set())
    if not targets or not audio:
        return audio
    origin_room = None if source.startswith(("web", "unknown", "other")) else _device_room_for_source(source)
    pushed = False
    for room in targets:
        if room != origin_room and any(r == room for r in connected_devices.values()):
            speak_to(room, reply)
            pushed = True
    if origin_room in targets or not pushed:
        return audio
    return None


def _confirm_line(intent, text, urgent, room):
    meta = REGISTRY[intent]
    if meta.get("confirm"):
        return meta["confirm"]
    if room == "phone":
        return _fast_action_reply(intent, text)
    return groq_client.generate_action_reply(meta["desc"], text, urgent=urgent)


def _file_content(text: str, source: str) -> str:
    m = re.search(r"(?:saying|that says|containing|with the text|:)\s+(.+)$", text, re.I)
    if m:
        return m.group(1).strip()
    if re.search(r"\b(this|that|it|above)\b", text.lower()):
        prev = history.last_reply(source)
        if prev:
            return prev
    return history.last_user_text(source) or ""


def _compose_device_reply(intent, text, source, res, params, urgent, room):
    if res is None:
        return "That's still running, sir — I'll tell you the moment it finishes."
    if res.get("offline"):
        return res["error"]
    if intent in ("setup_check_phone", "setup_check_laptop") and isinstance(res.get("report"), dict):
        kind = "phone" if intent == "setup_check_phone" else "laptop"
        result = device_setup.evaluate(kind, res["report"])
        ledger.log_event(kind, "setup_check", "", not result["needs"], f"{result['ready']}/{result['total']} areas ready")
        return result["summary"] + (" Open the Jarvis app's Setup screen for the full list and the buttons that fix each one." if kind == "phone"
                                    else " Run python jarvis_setup.py --check on the laptop for the full list.")
    if intent in ("describe_webcam", "describe_screen"):
        if res.get("ok") and res.get("image_base64"):
            what = "webcam" if intent == "describe_webcam" else "screen"
            desc = vision.describe_image(res["image_base64"])
            ledger.log_event("laptop", "vision_description", "", True, f"{what}: {desc[:160]}")
            return desc
        return res.get("speak") or "I couldn't capture a picture to describe, sir."
    if not res.get("ok"):
        return res.get("speak") or (f"That didn't work, sir: {res['error']}" if res.get("error") else "That didn't work, sir.")
    if intent == "read_notifications" and params.get("summarize") and res.get("items"):
        s = groq_client.simple("Summarize these phone notifications in two short spoken sentences, most important first.", "\n".join(res["items"]), 90)
        if s:
            return s
    return res.get("speak") or phone_results.spoken_phone_result(res) or _confirm_line(intent, text, urgent, room)


def _device_intent(intent, text, source, params, urgent):
    room = REGISTRY[intent]["room"]
    extra = dict(params)
    if intent == "open_maps_search":
        extra["query"] = groq_client.extract_place_category(text)
    elif intent == "open_maps_directions":
        extra["destination"] = groq_client.extract_destination(text) or ""
    elif intent in ("open_app_laptop", "open_app_phone"):
        if not extra.get("app_name"):
            extra["app_name"] = groq_client.extract_app_name(text)
    elif intent in ("search_in_app_laptop", "search_in_app_phone"):
        details = groq_client.extract_app_search(text)
        if details:
            extra["url"] = app_search.build_search_url(details["app"], details["query"])
            extra["app_name"] = details["app"]
    elif intent in ("edit_existing_file_laptop", "edit_existing_file_phone"):
        details = groq_client.extract_file_edit_request(text)
        if details:
            extra["filename"] = details["filename"]
            extra["edit_instruction"] = details["instruction"]
    elif intent == "text_to_file":
        extra["content"] = _file_content(text, source)
    action = {"describe_webcam": "capture_webcam", "describe_screen": "capture_screen"}.get(intent, intent)
    res = call_device(room, intent, text, extra, LONG_TIMEOUT.get(intent, DEFAULT_TIMEOUT), origin=source, action=action)
    if res and res.get("needs_unlock"):
        return _queue_for_unlock(intent, text, source, extra, res, action)
    return _compose_device_reply(intent, text, source, res, params, urgent, room)


def _chat_reply(text: str, source: str, urgent: bool = False, force_search: bool = False) -> str:
    memory.add_memory(text, source="conversation")
    ja = bool(settings_store.get("japanese_mode", False))
    # These lookups don't depend on each other, so they run at the same time.
    with ThreadPoolExecutor(max_workers=3) as pool:
        time_future = pool.submit(groq_client.extract_time_range, text)
        search_future = (pool.submit(lambda: True) if force_search else pool.submit(groq_client.needs_web_search, text)) if not ja else None
        lifetime_future = pool.submit(lifetime_memory.recall, text)

        time_range = time_future.result()
        start_ts = end_ts = None
        if time_range:
            start_ts = datetime.datetime.fromisoformat(time_range["start_iso"]).timestamp()
            end_ts = datetime.datetime.fromisoformat(time_range["end_iso"]).timestamp()
        context = memory.recall(text, k=5, start_ts=start_ts, end_ts=end_ts)
        corrections = memory.get_recent_corrections()
        search_context = ""
        if search_future is not None and search_future.result():
            search_context = web_search.context_for(text)
        lifetime_facts = lifetime_future.result()

    detail = bool(settings_store.get("detail_next", False))
    if detail:
        settings_store.set("detail_next", False)
    try:
        from zoneinfo import ZoneInfo
        now_text = datetime.datetime.now(ZoneInfo(_TZ)).strftime("%A %d %B %Y, %I:%M %p (%Z)")
    except Exception:  # noqa: BLE001
        now_text = datetime.datetime.now().strftime("%A %d %B %Y, %I:%M %p")
    try:
        reply = groq_client.generate_reply(
            text, memory_context=context, search_context=search_context, corrections=corrections, urgent=urgent,
            lifetime_facts=lifetime_facts, history=history.recent(source), persona=settings_store.get("persona", "default"),
            detail=detail, japanese=ja, now_text=now_text,
        )
    except groq_budget.QuotaExhausted:
        return ("I've used up today's free AI allowance, sir, so I can't chat or search until it resets (midnight UTC, "
                "about 5:30 in the morning for you). Your device commands still work.")
    except Exception:  # noqa: BLE001  (network trouble, a Groq outage...)
        return "I couldn't reach my AI service just now, sir. Device commands still work; try the question again in a moment."
    memory.add_memory(reply, source="jarvis_reply")
    history.add(source, text, reply)
    return reply


def _dispatch(intent: str, text: str, source: str, urgent: bool = False, params: dict | None = None) -> str:
    params = dict(params or {})
    meta = REGISTRY.get(intent)
    if meta is None:
        intent = "chat"
        meta = REGISTRY["chat"]
    room = meta["room"]

    if room in ("laptop", "phone"):
        return _device_intent(intent, text, source, params, urgent)

    if room == "smart_home":
        if intent == "plug_toggle":
            intent = "plug_off" if re.search(r"\b(off|shut|kill|cut|extinguish)\b", text.lower()) else "plug_on"
        reply = local_handlers.handle_smart(intent, text, params, source, _make_ctx(source))
        return reply if reply is not None else _handle_smart_home(intent, text)

    if room == "local":
        if intent in local_handlers.LOCAL_INTENTS:
            reply = local_handlers.handle(intent, text, params, source, _make_ctx(source))
            if reply is not None:
                return reply
        return _handle_local(intent, text, source, params)

    return _chat_reply(text, source, urgent, force_search=bool(params.get("force_search")))


def _handle_smart_home(intent: str, text: str) -> str:
    entity_id = smart_home.match_entity(text)
    if intent in ("light_on", "fan_on", "ac_on", "light_off", "fan_off", "light_dim", "plug_toggle") and not entity_id:
        return "Which device do you mean, sir? I won't guess and switch the wrong one."
    if intent == "light_on" or intent == "fan_on" or intent == "ac_on":
        ok = smart_home.toggle(entity_id, True)
    elif intent == "light_off" or intent == "fan_off":
        ok = smart_home.toggle(entity_id, False)
    elif intent == "light_dim":
        pct = _extract_percent(text) or 50
        ok = smart_home.dim(entity_id, pct)
    elif intent == "plug_toggle":
        ok = smart_home.toggle(entity_id, not re.search(r"\b(off|shut|kill|cut|extinguish)\b", text.lower()))
    elif intent == "leaving_home_scene":
        ok = smart_home.leaving_home_scene()
    elif intent == "check_sensor":
        state = smart_home.read_sensor(text)
        return f"Reading: {state}" if state is not None else "Sensor not configured or hub offline."
    else:
        ok = False
    if not ok:
        return "Couldn't reach the home hub — check it's online and the hub URL/token are set."
    return _fast_action_reply(intent, text)


def _handle_local(intent: str, text: str, source: str, params: dict | None = None) -> str:
    if intent == "device_count":
        return f"{len(connected_devices)} active node(s) online, sir: {', '.join(set(connected_devices.values())) or 'none'}."
    if intent == "hardware_ids":
        return f"Connected session IDs: {', '.join(connected_devices.keys()) or 'none'}."
    if intent == "ec2_health":
        return "This server is up and responding, sir."
    if intent == "who_logged_in":
        rows = ledger.recent_events(10)
        if not rows:
            return "No access-log entries found (or Neon isn't configured)."
        lines = [f"{ts} — {src}/{ev} (verified={v})" for ts, src, ev, v in rows]
        return "Recent access:\n" + "\n".join(lines)
    if intent == "purge_access_logs":
        n = ledger.purge_logs_older_than(90)
        return f"Purged {n} old access-log entries, sir."
    if intent == "terminate_sessions":
        global _connect_block_until
        _connect_block_until = time.time() + 30
        socketio.emit("force_disconnect", {})
        for _sid in list(connected_devices):
            try:
                socketio.server.disconnect(_sid)
            except Exception:  # noqa: BLE001
                pass
        return "Every device session is cut, sir. Nothing can reconnect for the next 30 seconds."
    if intent == "pair_new_device":
        try:
            info = devices.create_pairing_code((params or {}).get("kind", ""), (params or {}).get("name", ""))
        except ValueError as e:
            return str(e)
        ledger.log_event("devices", "pairing_code_created", "", True, f"kind={info['kind'] or 'any'}")
        shown = f"{info['code']}"
        socketio.emit("jarvis_action", {"action": "phone_show_text", "title": "Pairing code", "text": shown}, room="phone")      # also on your phones' screens
        spoken = " ".join("dash" if ch == "-" else ch for ch in info["code"])
        what = f"a new {info['kind']}" if info["kind"] else "a new phone or laptop"
        return (f"Pairing code for {what}{' called ' + info['name'] if info['name'] else ''}: {spoken}. It works once and expires in "
                f"{info['expires_in'] // 60} minutes. Enter it in the new device's setup: on a phone, Set up this phone then Pair; on a laptop, python jarvis_setup.py --pair.")
    if intent == "device_revoke":
        d = devices.match_by_name(text)
        if not d:
            names = ", ".join(x["name"] for x in devices.all_devices()) or "none paired yet"
            return f"Which device, sir? Say its name. You have: {names}."
        devices.revoke(d["id"])
        for sid, did in list(_sid_device.items()):
            if did == d["id"]:
                try:
                    socketio.server.disconnect(sid)
                except Exception:  # noqa: BLE001
                    pass
        ledger.log_event("devices", "device_revoked", "", True, d["name"])
        return f"Done, sir. {d['name']} is cut off: it is disconnected and its secret no longer works. Every other device is untouched."
    if intent == "device_rename":
        d = devices.match_by_name((params or {}).get("old", ""))
        new = (params or {}).get("new", "")
        if not d or not new:
            return "Which device, and what should I call it, sir?"
        old = d["name"]
        return f"Done, sir. {old} is now called {devices.rename(d['id'], new)}."
    if intent == "morning_summary_enable":
        on = bool((params or {}).get("enabled"))
        maintenance.set_morning_enabled(on)
        return ("Morning summary is on, sir. The first time you speak after a night's maintenance, I'll tell you how it went." if on
                else "Morning summary is off, sir. You can still ask for the maintenance report any time.")
    if intent == "maintenance_report":
        return maintenance.spoken_report()
    if intent == "maintenance_run_now":
        threading.Thread(target=lambda: maintenance.run("manual"), daemon=True).start()
        return "Running maintenance now, sir. Ask me how it went in a minute."
    if intent == "maintenance_set_time":
        hhmm = (params or {}).get("time")
        if hhmm and maintenance.set_time(hhmm):
            return f"Done, sir. Nightly maintenance will run at {maintenance.time_text()} ({maintenance.TIMEZONE})."
        return "Which time, sir? Say something like 'set maintenance time to 2 AM'."
    if intent == "maintenance_enable":
        on = bool((params or {}).get("enabled"))
        maintenance.set_enabled(on)
        return (f"Nightly maintenance is on, sir. {maintenance.next_run_text()}" if on
                else "Nightly maintenance is off, sir. Say 'turn on nightly maintenance' to bring it back.")
    if intent == "lab_mode_on":
        seconds = int((params or {}).get("seconds") or 0) or None
        if seconds:
            seconds = max(60, min(seconds, LAB_MODE_MAX_SECONDS))
        _set_lab_mode(True, seconds)
        also = ""
        if (params or {}).get("japanese"):
            settings_store.set("japanese_mode", True)
            also = " Japanese practice is on too — I'll answer in Japanese."
        if seconds:
            h, m = divmod(seconds // 60, 60)
            length = " and ".join(x for x in (f"{h} hour{'s' if h != 1 else ''}" if h else "", f"{m} minute{'s' if m != 1 else ''}" if m else "") if x)
            when = f"for {length}"
        else:
            when = f"until {LAB_MODE_TIMEOUT_SECONDS // 60} quiet minutes pass"
        return (f"Lab mode on {when}, sir. No need to say my name — I'll answer anything I hear in your voice, and ignore everyone else.{also} "
                f"Say 'lab mode off' to stop.")
    if intent == "lab_mode_off":
        was = lab_mode["active"]
        _set_lab_mode(False)
        return "Very well, sir. Lab mode off — I'm back to waiting for my name." if was else "Lab mode wasn't on, sir."
    if intent == "start_translation_mode":
        langs = groq_client.extract_translation_languages(text)
        their_lang = langs.get("their_language")
        if not their_lang:
            return "Which language, sir? Say something like 'start translation for Japanese'."
        my_lang = langs.get("my_language") or "English"
        _set_translation_mode(True, my_lang, their_lang)
        return f"Translation mode on, sir. I'll translate between {my_lang} and {their_lang} until you say stop."
    if intent == "stop_translation_mode":
        was_active = translation_mode["active"]
        _set_translation_mode(False)
        return "Translation mode off, sir." if was_active else "Translation mode wasn't on, sir."
    if intent == "change_wake_word":
        new_name = groq_client.extract_new_name(text)
        if not new_name:
            return "I didn't catch the new name, sir — try 'from today your name is' and then the name."
        old_name = identity.get_name()
        saved = identity.set_name(new_name)
        if saved == old_name:
            return f"That's already my name, sir — or it wasn't usable. I'm still {saved.title()}."
        # The phone app (when open) gets the new name pushed instantly. The
        # laptop wake listener and the phone's background service are
        # separate processes with no socket connection, so they pick the
        # change up from their own ~1 minute poll of /identity instead.
        socketio.emit("jarvis_action", {"action": "wake_word_changed", "name": saved}, room="phone")
        return f"Understood, sir. From now on I answer to {saved.title()}."
    if intent == "reset_session_timer":
        _touch_lab_mode()
        return "Timer reset, sir."
    if intent == "verify_session":
        return (
            f"Session verified, sir. Lab mode {'active' if lab_mode['active'] else 'inactive'}, "
            f"{len(connected_devices)} node(s) connected."
        )
    if intent == "redeploy_render":
        ok = render_deploy.trigger_redeploy()
        return "Redeploy triggered, sir." if ok else "Couldn't trigger redeploy — check RENDER_DEPLOY_HOOK_URL."
    if intent == "check_weather":
        return weather.get_weather_summary()
    if intent == "check_calendar":
        return calendar_todo.get_today_events()
    if intent == "add_calendar_event":
        details = groq_client.extract_event_details(text)
        if not details:
            return "Couldn't work out the date and time, sir — try saying it more plainly, like 'tomorrow at 5pm'."
        return calendar_todo.add_event(details["summary"], details["when_iso"])
    if intent == "add_todo":
        import re
        item = re.sub(r"^(jarvis,?\s*)?(add|put)\s+", "", text, flags=re.I)
        item = re.sub(r"\s+(to my (to-?do )?list|to-?do)\s*$", "", item, flags=re.I)
        return calendar_todo.add_todo(item.strip() or text)
    if intent == "list_todos":
        return calendar_todo.list_todos()
    if intent == "complete_todo":
        import re
        item = re.sub(r"^(jarvis,?\s*)?(mark|complete|finish(ed)?|done with)\s+", "", text, flags=re.I)
        return calendar_todo.complete_todo(item.strip() or text)
    if intent == "note_correction":
        prior = memory.recent(n=2)  # the exchange right before this correction
        prev_exchange = "; ".join(f"[{p['source']}] {p['text']}" for p in reversed(prior))
        lesson = groq_client.summarize_correction(prev_exchange, text)
        memory.add_correction(lesson)
        return "Noted, sir. I'll get that right next time."
    if intent == "start_guest_enrollment":
        if voice_auth.guest_count() >= voice_auth.MAX_GUESTS:
            return f"You're already at the {voice_auth.MAX_GUESTS}-guest limit, sir — revoke someone first if you want to add another."
        # Always start from a clean slate — otherwise a leftover, abandoned
        # sample from a previous incomplete enrollment could get mixed into
        # a completely different person's new voiceprint.
        pending_enrollment.update({"active": True, "expires_at": time.time() + 60, "embeddings": [], "guest_name": None})
        return "Understood, sir. Have them introduce themselves — I'm listening for the next minute."
    if intent == "list_guests":
        guests = voice_auth.list_guests()
        if not guests:
            return "No guests enrolled, sir."
        return "; ".join(f"{g['name']} ({len(g['allowed_intents'])} things allowed)" for g in guests)
    if intent == "revoke_guest_access":
        name = groq_client.extract_person_name(text)
        if not name or not voice_auth.revoke_guest(name):
            return "Couldn't find a guest by that name, sir."
        return f"Done, sir. {name} no longer has access."
    if intent == "create_document":
        details = groq_client.extract_document_request(text)
        if not details:
            return "Couldn't work out what kind of document or what it should cover, sir — try again more plainly."
        doc_type = details.get("doc_type", "word")
        title = details.get("title") or details.get("topic", "Document")
        if doc_type == "excel":
            content = groq_client.generate_table_content(details.get("topic", title))
        else:
            content = groq_client.generate_document_text(details.get("topic", title))
        file_bytes, filename = documents.build_file(doc_type, title, content)
        documents.remember_last(source, doc_type, title, content)
        target_room = _device_room_for_source(source)
        socketio.emit(
            "file_transfer",
            {"filename": filename, "file_base64": base64.b64encode(file_bytes).decode()},
            room=target_room,
        )
        return f"Done, sir — {filename} is on its way to your {target_room} now."
    if intent == "edit_document":
        last = documents.get_last(source)
        if not last:
            return "I haven't created anything yet to edit, sir — ask me to make one first."
        new_content = groq_client.edit_document_text(last["content"], text)
        file_bytes, filename = documents.build_file(last["doc_type"], last["title"], new_content)
        documents.remember_last(source, last["doc_type"], last["title"], new_content)
        target_room = _device_room_for_source(source)
        socketio.emit(
            "file_transfer",
            {"filename": filename, "file_base64": base64.b64encode(file_bytes).decode()},
            room=target_room,
        )
        return f"Updated, sir — sending the new version of {filename} to your {target_room} now."
    if intent == "describe_habits":
        return habits.describe_habits()
    if intent == "find_nearest_place":
        loc = location_state.get()
        if not loc:
            return "I don't know where you are yet, sir — ask me your location once first so I have somewhere to search from."
        category = groq_client.extract_place_category(text)
        places = maps.find_nearby(loc["lat"], loc["lon"], category)
        if not places:
            return f"Couldn't find a {category} nearby, sir — try a wider search or check the area has that mapped."
        nearest = places[0]
        return f"Nearest {category}: {nearest['name']}. Here's the map: {maps.maps_link(nearest['lat'], nearest['lon'])}"
    if intent == "get_directions":
        loc = location_state.get()
        if not loc:
            return "I don't know where you are yet, sir — ask me your location once first."
        destination = groq_client.extract_destination(text)
        if not destination:
            return "Couldn't work out where you want to go, sir — try naming the place more plainly."
        place = maps.geocode(destination)
        if not place:
            return f"Couldn't find '{destination}' on the map, sir."
        route = maps.get_route(loc["lat"], loc["lon"], place["lat"], place["lon"])
        if not route:
            return f"Found {destination}, but couldn't work out a route to it right now."
        return f"{destination} is {route['distance_km']} km away, about {route['duration_min']} minutes, sir."
    if intent == "show_location":
        destination = groq_client.extract_destination(text)
        if not destination:
            return "Couldn't work out which place you meant, sir."
        place = maps.geocode(destination)
        if not place:
            return f"Couldn't find '{destination}' on the map, sir."
        return f"{place['display_name']}. Here's the map: {maps.maps_link(place['lat'], place['lon'])}"
    if intent == "remember_forever":
        content = groq_client.extract_memory_content(text) or ""
        # "archive this note" / "mark my project details as protected" point at what was
        # just said, so use the previous message when the sentence has no content of its own.
        if len(content.split()) < 3 or re.search(r"\b(this|that|it)\b.*\b(note|memory|details?)\b", content.lower()):
            content = history.last_user_text(source) or history.last_reply(source) or content
        if not content.strip():
            return "Tell me what to keep, sir — for example 'remember forever my deployment password policy'."
        status = lifetime_memory.add(content)
        if status == "ok":
            return "Saved to your lifetime memory, sir — that's permanent now."
        if status == "warn_90":
            socketio.emit(
                "jarvis_action",
                {"action": "show_alert", "raw_text": "Your lifetime memory vault just passed 90% full."},
                room="phone",
            )
            return "Saved, sir — but you're now at over 90% of your 1GB lifetime storage. Worth reviewing what's in there."
        if status == "full_first":
            socketio.emit(
                "jarvis_action",
                {"action": "show_alert", "raw_text": "Your 1GB lifetime memory vault is now full — new permanent saves are being refused."},
                room="phone",
            )
            return "Sorry, sir — your lifetime storage is completely full. I couldn't save that one."
        return "Sorry, sir — lifetime storage is still full. Nothing more can be saved there until you free up space."
    if intent == "check_lifetime_storage":
        return lifetime_memory.status_summary()
    if intent == "check_email":
        return gmail.get_latest_email_summary()
    if intent == "send_email":
        details = groq_client.extract_email_details(text)
        if not details:
            return "Couldn't work out what you wanted to send, sir — try again more plainly."
        to_email = contacts.resolve(details["to_name"])
        if not to_email:
            return f"I don't have '{details['to_name']}' in your contacts book, sir — add them to contacts.json first."
        return gmail.send_email(to_email, details["subject"], details["body"])
    if intent == "add_reminder":
        details = groq_client.extract_event_details(text)
        if not details:
            return "Couldn't work out the date and time, sir — try saying it more plainly, like 'on 10 October at 12pm'."
        reminder = reminders.add_reminder(details["summary"], details["when_iso"])
        _schedule_reminder(reminder)
        when = datetime.datetime.fromisoformat(reminder["when_iso"]).strftime("%d %B at %I:%M%p")
        return f"Got it, sir. I'll remind you about '{reminder['text']}' on {when}."
    if intent == "list_reminders":
        upcoming = reminders.list_upcoming()
        if not upcoming:
            return "You've got no reminders coming up, sir."
        lines = [
            f"{datetime.datetime.fromisoformat(r['when_iso']).strftime('%d %b %I:%M%p')} — {r['text']}"
            for r in upcoming
        ]
        return "Upcoming: " + "; ".join(lines)
    return "Acknowledged."


def _extract_percent(text: str) -> int | None:
    import re

    match = re.search(r"(\d{1,3})\s*%?\s*(percent)?", text)
    return int(match.group(1)) if match else None


def _arm_lab_timer(delay: float):
    if lab_mode["timer"]:
        lab_mode["timer"].cancel()
    lab_mode["timer"] = threading.Timer(max(1.0, delay), lambda: _set_lab_mode(False))
    lab_mode["timer"].daemon = True
    lab_mode["timer"].start()
    lab_mode["until"] = time.time() + max(1.0, delay)


def _set_lab_mode(active: bool, seconds: int | None = None):
    """Turn lab mode on / off. `seconds` = a fixed length (hard stop); None = ends after LAB_MODE_TIMEOUT_SECONDS of silence."""
    with _state_lock:
        lab_mode["active"] = active
        if lab_mode["timer"]:
            lab_mode["timer"].cancel()
            lab_mode["timer"] = None
        if not active:
            lab_mode["until"], lab_mode["hard"] = 0.0, False
            return
        lab_mode["started"] = time.time()
        lab_mode["hard"] = bool(seconds)
        _arm_lab_timer(min(seconds or LAB_MODE_TIMEOUT_SECONDS, LAB_MODE_MAX_SECONDS))


def _touch_lab_mode():
    """A command was just heard: an open-ended session restarts its silence clock (never past the maximum); a fixed-length one does not move."""
    with _state_lock:
        if lab_mode["active"] and not lab_mode["hard"]:
            remaining_max = lab_mode["started"] + LAB_MODE_MAX_SECONDS - time.time()
            _arm_lab_timer(min(LAB_MODE_TIMEOUT_SECONDS, remaining_max))


def _lab_fields() -> dict:
    """Added to every /command answer so each device knows whether to keep listening without the wake word, and for how long."""
    left = int(lab_mode["until"] - time.time()) if lab_mode["active"] else 0
    return {"lab_mode_active": bool(lab_mode["active"] and left > 0), "lab_mode_expires_in": max(0, left)}


def _set_translation_mode(active: bool, my_language: str = "English", their_language: str | None = None):
    with _state_lock:
        translation_mode["active"] = active
        if translation_mode["timer"]:
            translation_mode["timer"].cancel()
            translation_mode["timer"] = None
        if active:
            translation_mode["my_language"] = my_language
            translation_mode["their_language"] = their_language
            translation_mode["timer"] = threading.Timer(
                TRANSLATION_MODE_TIMEOUT_SECONDS, lambda: _set_translation_mode(False)
            )
            translation_mode["timer"].daemon = True
            translation_mode["timer"].start()


def _touch_translation_mode():
    if translation_mode["active"]:
        _set_translation_mode(True, translation_mode["my_language"], translation_mode["their_language"])


def _audio_to_wav_tempfile(audio_b64: str) -> str | None:
    """
    Normalizes whatever audio format the client sent (WebM/Opus from the web
    portal, M4A from the phone, WAV from the laptop listener) into a real WAV
    file before handing it to SpeechBrain. Returns a path the CALLER must
    delete when done (delete=False) — needed because both a normal voice
    check and guest enrollment need this same conversion, and enrollment
    needs the file to still exist after this function returns.
    """
    import base64
    import tempfile
    from pydub import AudioSegment

    try:
        audio_bytes = base64.b64decode(audio_b64, validate=False)
    except Exception:
        return None  # damaged base64 — fail closed, not a crash
    if not audio_bytes:
        return None
    with tempfile.NamedTemporaryFile(suffix=".bin") as raw_tmp:
        raw_tmp.write(audio_bytes)
        raw_tmp.flush()
        try:
            audio = AudioSegment.from_file(raw_tmp.name, format=None)
        except Exception:
            return None  # corrupt/unrecognized audio — fail closed, not a crash

        wav_tmp = tempfile.NamedTemporaryFile(suffix=".wav", delete=False)
        audio.set_channels(1).set_frame_rate(16000).export(wav_tmp.name, format="wav")
        return wav_tmp.name


def _identify_from_wav(wav_path: str) -> dict:
    """
    Returns voice_auth.identify()'s result: {"role": "owner"/"guest"/None,
    "name": ..., "allowed_intents": ..., "score": ...}. A None role means
    reject outright — not the owner, not any enrolled guest.

    Takes an already-converted WAV path rather than raw base64, and does
    NOT delete it — the caller keeps the file alive afterward for the
    high-security transcript cross-check further down in /command, then
    deletes it itself once truly done with it.
    """
    try:
        result = voice_auth.identify(wav_path)
    except RuntimeError:
        # No owner voiceprint enrolled yet (voice_auth.enroll() never run).
        result = {"role": None, "name": None, "allowed_intents": None, "score": 0.0}
    _log_voice_check(wav_path, result)
    return result


def _log_voice_check(wav_path: str, result: dict) -> None:
    """One line per voice decision in the server log: how close this voice was to the owner's voiceprint.
    Numbers only (no audio, no text, no secrets). Shows WHY a rejection happened and how to tune it."""
    try:
        status = voice_auth.owner_status() or {}
        print(f"voice check: role={result.get('role')} score={float(result.get('score') or 0):.2f} "
              f"threshold={float(status.get('threshold') or 0):.2f} seconds={voice_auth.audio_seconds(wav_path):.1f} "
              f"reason={result.get('reason') or '-'}", flush=True)
    except Exception:  # noqa: BLE001  (logging must never break a command)
        pass




# --- Socket.IO device channel -------------------------------------------------

ALLOWED_ROOMS = {"laptop", "phone"}


def _safe_event(fn):
    """Broken data from a device must never take the connection down: log it and carry on."""
    import functools

    @functools.wraps(fn)
    def wrapper(*a, **k):
        try:
            return fn(*a, **k)
        except Exception:  # noqa: BLE001
            app.logger.exception("socket event %s failed", fn.__name__)
    return wrapper


@socketio.on("connect")
def on_connect(auth=None):
    """Every socket must prove it knows the shared secret BEFORE it can join
    a room. Before this check existed, anyone who found the server address
    could join as "laptop" or "phone", read every command meant for those
    devices, and inject fake files or results. Returning False rejects the
    connection. The secret can arrive as the X-Brain-Secret header (laptop,
    Node) or in the Socket.IO `auth` payload (phone / browsers, where custom
    headers are not always honored)."""
    provided = request.headers.get("X-Brain-Secret")
    if not provided and isinstance(auth, dict):
        provided = auth.get("secret")
    device_id = (request.headers.get("X-Device-Id") or (auth.get("device_id") if isinstance(auth, dict) else "") or "").strip()
    if device_id:
        if not devices.verify(device_id, provided):
            ledger.log_event("socket", "socket_connect_rejected", "", False, "unknown, revoked or wrong-secret device")
            return False
        _sid_device[request.sid] = device_id
    elif not (ALLOW_SHARED_SECRET and security.secrets_match(provided, BRAIN_SHARED_SECRET)):
        ledger.log_event("socket", "socket_connect_rejected", "", False, "bad or missing secret")
        return False
    if time.time() < _connect_block_until:
        return False   # "terminate sessions" keeps everything out for a short while
    ip = (request.headers.get("X-Forwarded-For") or request.remote_addr or "").split(",")[0].strip()
    _sid_ip[request.sid] = ip


@socketio.on("register")
@_safe_event
def on_register(data):
    room = data.get("room") if isinstance(data, dict) else None
    if not isinstance(room, str) or room not in ALLOWED_ROOMS:
        emit("registered", {"ok": False, "error": "unknown room"})
        return
    device_id = _sid_device.get(request.sid)
    if device_id:
        rec = devices.get(device_id)
        if not rec or rec.get("revoked") or rec["kind"] != room:
            emit("registered", {"ok": False, "error": f"this device is paired as a {rec['kind'] if rec else 'device'}, not a {room}"})
            return
        join_room("dev:" + device_id)                  # orders meant for THIS device only
        devices.touch(device_id)
    join_room(room)
    connected_devices[request.sid] = room
    sysstats.note("connect", room)
    emit("registered", {"ok": True, **({"device_id": device_id, "name": rec["name"]} if device_id else {})})
    maintenance.on_device_connected(room)          # a laptop that was off at maintenance time gets cleaned as soon as it connects


@socketio.on("disconnect")
def on_disconnect():
    room = connected_devices.pop(request.sid, None)
    _sid_ip.pop(request.sid, None)
    _sid_device.pop(request.sid, None)
    if room:
        sysstats.note("disconnect", room)


@socketio.on("file_transfer")
@_safe_event
def on_file_transfer(data):
    """Relays a file pushed by one device to whichever room it's addressed to."""
    if request.sid not in connected_devices:
        return  # only devices that registered properly may push files
    target_room = data.get("target_room")
    if target_room in ALLOWED_ROOMS:
        socketio.emit("file_transfer", data, room=target_room)
        sysstats.note_transfer(connected_devices.get(request.sid, "?"), target_room, str(data.get("filename", "file"))[:80],
                               int(len(data.get("file_base64", "")) * 3 / 4))


@socketio.on("show_image_request")
@_safe_event
def on_show_image_request(data):
    """The laptop wants a picture shown on the phone screen."""
    if request.sid not in connected_devices:
        return
    socketio.emit("jarvis_action", {"action": "show_image", "image_base64": data.get("image_base64"),
                                    "caption": data.get("caption", "")}, room="phone")


@socketio.on("phone_show_text_request")
@_safe_event
def on_phone_show_text_request(data):
    if request.sid not in connected_devices:
        return
    socketio.emit("jarvis_action", {"action": "phone_show_text", "title": data.get("title", ""), "text": data.get("text", "")}, room="phone")


@socketio.on("phone_event")
@_safe_event
def on_phone_event(data):
    """Background reports from the phone app: battery, incoming calls, location."""
    if request.sid not in connected_devices or not isinstance(data, dict):
        return
    kind = data.get("type")
    if kind == "unlocked":
        _set_phone_locked(False)
    elif kind == "locked":
        _set_phone_locked(True)
    elif kind == "lock_state":
        _set_phone_locked(bool(data.get("locked")))
    if kind == "battery_report" and data.get("locked") is not None:
        _set_phone_locked(bool(data["locked"]))
    if kind == "battery_report" and data.get("percent") is not None:
        telemetry.add_battery(data["percent"], bool(data.get("charging")))
        if settings_store.get("battery_full_alert", False) and telemetry.should_announce_full():
            _announce("Your phone is fully charged, sir.")
    elif kind == "incoming_call" and settings_store.get("call_announce", False):
        _announce(f"Incoming call from {str(data.get('caller') or 'an unknown number')[:40]}, sir.")
    elif kind == "location" and data.get("lat") is not None:
        location_state.save(data["lat"], data["lon"])


@app.route("/upload", methods=["POST"])
def upload():
    """Receives a file from the laptop agent (e.g. 'upload my logs to the cloud')."""
    if not authorized(request):
        return jsonify({"reply": "unauthorized"}), 401
    f = request.files.get("file")
    if not f:
        return jsonify({"reply": "no file"}), 400
    os.makedirs("/data/uploads", exist_ok=True)
    name = f"{datetime.datetime.now():%Y%m%d_%H%M%S}_{re.sub(r'[^A-Za-z0-9_.-]', '_', f.filename or 'upload')}"
    path = os.path.join("/data/uploads", name)
    f.save(path)
    sysstats.note_transfer("laptop", "cloud", name, os.path.getsize(path))
    return jsonify({"reply": "stored", "name": name})


@app.route("/portal_event", methods=["POST"])
def portal_event():
    """The website tells us the hidden terminal was opened (which means the
    secret phrase was typed). Logged always; alerts you if 'watch the portal' is on."""
    if not authorized(request):
        return jsonify({"reply": "unauthorized"}), 401
    p = _json_body()
    geo = str(p.get("geo", ""))[:60]
    ledger.log_event("web-portal", "portal_open", str(p.get("client_ip_hash", ""))[:64], False, f"geo={geo}")
    if settings_store.get("watch_portal", False):
        where = f" from {geo.replace('/', ', ')}" if geo else ""
        _announce(f"Someone just opened the hidden terminal{where}, sir.")
        socketio.emit("jarvis_action", {"action": "show_alert", "raw_text": f"Hidden terminal opened{where}."}, room="phone")
    return jsonify({"ok": True})


@socketio.on("action_result")
@_safe_event
def on_action_result(data):
    if request.sid not in connected_devices:
        return  # ignore results from sockets that never registered
    sysstats.count("results")
    action = data.get("action")
    rid = data.get("req_id")
    entry = _pending.get(rid) if rid else None
    if entry and entry.get("expect") and _sid_device.get(request.sid) not in entry["expect"]:
        return          # an order for one particular device: an answer from any other device is ignored

    # Remember the phone's GPS fix so map features have a location to work from.
    if data.get("lat") is not None and data.get("lon") is not None:
        location_state.save(data["lat"], data["lon"])
    elif action == "get_location" and data.get("coords"):
        coords = data["coords"]
        if coords.get("latitude") and coords.get("longitude"):
            location_state.save(coords["latitude"], coords["longitude"])
    if action == "get_battery" and (data.get("percent") is not None or data.get("battery_percent") is not None):
        telemetry.add_battery(data.get("percent", data.get("battery_percent")), bool(data.get("charging")))

    # secure_perimeter (manual) and intrusion_alert (automatic, on failed voice
    # check) both chain a laptop capture straight through to the phone display.
    if data.get("chain") in ("secure_perimeter", "intrusion_alert") and action in ("capture_webcam", "capture_screen"):
        socketio.emit("jarvis_action", {"action": "show_image", "image_base64": data.get("image_base64"), "source_action": action},
                      room="phone")

    # A plain "take a screenshot / webcam photo": show it on the phone as well as saving it.
    if entry and entry["intent"] in ("capture_webcam", "capture_screen") and data.get("image_base64") and not data.get("chain"):
        socketio.emit("jarvis_action", {"action": "show_image", "image_base64": data["image_base64"],
                                        "caption": "Webcam" if entry["intent"] == "capture_webcam" else "Screenshot"}, room="phone")

    if entry:
        first = entry["result"] is None
        if first:
            entry["result"] = data
            entry["event"].set()
            if not entry["waiting"]:        # the request already gave up waiting: speak the answer now
                _late_result(entry, data)
                _pending.pop(rid, None)
    else:
        # Old-style flows with no request id (intrusion alarm, vision chain).
        if data.get("chain") == "vision_request" and data.get("image_base64"):
            description = vision.describe_image(data["image_base64"])
            ledger.log_event("laptop", "vision_description", "", True, description[:200])
            socketio.emit("jarvis_action", {"action": "vision_result", "raw_text": description,
                                            "audio_base64": tts.synthesize_base64_cached(description)}, room="phone")
        spoken = phone_results.spoken_phone_result(data)
        if spoken:
            socketio.emit("jarvis_action", {"action": "speak_result", "raw_text": spoken,
                                            "audio_base64": tts.synthesize_base64_cached(spoken)}, room="phone")

    print("action_result:", {k: (v if k not in ("image_base64", "items", "output") else "…") for k, v in data.items()})


def _maintenance_call(room, action):
    return call_device(room, action, "", {}, 120, origin="maintenance", action=action, everyone=True)   # clean EVERY laptop


def _maintenance_alert(text):
    socketio.emit("jarvis_action", {"action": "show_alert", "raw_text": text}, room="phone")


router.DEVICE_NAME_HOOK = devices.kind_hint          # "lock the office one" -> a laptop; the order then goes to THAT laptop
maintenance.configure(call_device=_maintenance_call, alert=_maintenance_alert,
                      idle_seconds=lambda: time.time() - _last_command_ts,
                      warm_tts=lambda: tts.preload_common_replies(_fixed_lines))
if os.getenv("DISABLE_MAINTENANCE", "0") != "1":
    maintenance.start()          # nightly, at the configured time, for as long as the server runs


if __name__ == "__main__":
    note = voice_auth.auto_enroll_if_needed()      # drop recordings in ./voice_samples and restart: it enrolls you by itself
    if note:
        print(note)
    socketio.run(app, host="0.0.0.0", port=int(os.getenv("PORT", 8000)), allow_unsafe_werkzeug=True)   # no terminal inside Docker: without this flag Flask-SocketIO refuses to start
