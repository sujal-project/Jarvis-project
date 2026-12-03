"""
Voice biometrics — strict by design: only the enrolled owner or an enrolled
guest can ever pass. Anyone else is rejected outright.

Owner enrollment (once, on the server, with 5+ recordings of YOU speaking
different sentences, each at least ~2 seconds, in the room you normally
talk in):
    python voice_auth.py enroll s1.wav s2.wav s3.wav s4.wav s5.wav

Several samples matter: one short clip makes a weak, noisy voiceprint. With
several, the system measures how consistent YOUR voice is and calibrates
its own match threshold from that, instead of trusting a guessed number.

Guests are enrolled live by voice (see app.py), from three short phrases.

Voiceprints are biometric data. If VOICE_DATA_KEY is set they are encrypted
on disk (Fernet); a tampered or unreadable file makes the check FAIL CLOSED.
Generate a key with:
    python -c "from cryptography.fernet import Fernet; print(Fernet.generate_key().decode())"

Honest limit: the numeric thresholds below are sensible starting values
based on how speaker-embedding scores usually behave. I could not test them
against real voices here — treat them as tunable, not proven.
"""
import os
import sys
import json
import time
import wave
import numpy as np

DATA_DIR = os.getenv("VOICE_DATA_DIR", os.getenv("CHROMA_PERSIST_DIR", "/data/chroma"))
OWNER_PATH = os.path.join(DATA_DIR, "owner_voice.json")
GUESTS_PATH = os.path.join(DATA_DIR, "guests.json")

MAX_GUESTS = 3
GUEST_SAMPLES_REQUIRED = 3
MIN_OWNER_SAMPLES = 3

MIN_SECONDS = float(os.getenv("VOICE_MIN_SECONDS", "1.2"))      # shorter clips give unreliable voiceprints
MIN_ENROLL_SECONDS = 1.5

THRESHOLD_FLOOR = 0.50      # never accept a match weaker than this, however calibration comes out
THRESHOLD_CEIL = 0.75       # never demand more than this (a head cold shouldn't lock you out)
LOO_MARGIN = 0.08           # threshold sits this far below your own worst self-match
OWNER_MIN_CONSISTENCY = 0.55   # samples this inconsistent = bad recordings, refuse to enroll
GUEST_MIN_CONSISTENCY = 0.50
GUEST_FLOOR = 0.55
SAME_SPEAKER_MIN = 0.50     # guest enrollment samples must all sound like one person
AMBIGUITY_MARGIN = 0.05     # owner vs guest scores this close -> treat as the GUEST (lower privilege)

# What a guest can do unless the owner grants more — nothing private, nothing
# security-related. (security.GUEST_FORBIDDEN_INTENTS is a hard backstop.)
DEFAULT_GUEST_INTENTS = [
    "chat", "check_weather",
    "light_on", "light_off", "light_dim", "fan_on", "fan_off", "ac_on", "plug_toggle", "check_sensor",
]

_classifier = None


# --- encrypted storage ------------------------------------------------------

def _fernet():
    key = os.getenv("VOICE_DATA_KEY")
    if not key:
        return None
    from cryptography.fernet import Fernet
    return Fernet(key.encode())


def storage_encrypted() -> bool:
    return bool(os.getenv("VOICE_DATA_KEY"))


def _read(path):
    if not os.path.exists(path):
        return None
    with open(path, "rb") as fh:
        raw = fh.read()
    f = _fernet()
    if f is not None:
        try:
            raw = f.decrypt(raw)
        except Exception as e:
            # Key is set but the file won't decrypt: wrong key, corruption, or
            # someone swapped in a plaintext file. Never accept it.
            raise RuntimeError("voice data unreadable or tampered with") from e
    return json.loads(raw)


def _write(path, obj):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    raw = json.dumps(obj).encode()
    f = _fernet()
    if f is not None:
        raw = f.encrypt(raw)
    with open(path, "wb") as fh:
        fh.write(raw)
    try:
        os.chmod(path, 0o600)
    except OSError:
        pass


# --- embeddings -------------------------------------------------------------

def _get_classifier():
    global _classifier
    if _classifier is None:
        from speechbrain.inference.speaker import EncoderClassifier
        _classifier = EncoderClassifier.from_hparams(
            source="speechbrain/spkrec-ecapa-voxceleb",
            savedir="pretrained_models/spkrec-ecapa-voxceleb",
        )
    return _classifier


def embed(audio_path: str) -> np.ndarray:
    classifier = _get_classifier()
    signal = classifier.load_audio(audio_path)
    embedding = classifier.encode_batch(signal.unsqueeze(0))
    return embedding.squeeze().detach().cpu().numpy()


def audio_seconds(wav_path: str) -> float:
    with wave.open(wav_path, "rb") as w:
        return w.getnframes() / float(w.getframerate())


def _cosine(a, b) -> float:
    a, b = np.asarray(a, dtype=float), np.asarray(b, dtype=float)
    return float(np.dot(a, b) / (np.linalg.norm(a) * np.linalg.norm(b)))


def same_speaker(a, b) -> bool:
    return _cosine(a, b) >= SAME_SPEAKER_MIN


def _calibrate(embeddings):
    """Leave-one-out: score each sample against the average of the others.
    Returns (mean_voiceprint, worst_self_match, threshold)."""
    embs = [np.asarray(e, dtype=float) for e in embeddings]
    loo = []
    for i in range(len(embs)):
        rest = np.mean([e for j, e in enumerate(embs) if j != i], axis=0)
        loo.append(_cosine(embs[i], rest))
    mean = np.mean(embs, axis=0)
    worst = min(loo)
    threshold = min(max(worst - LOO_MARGIN, THRESHOLD_FLOOR), THRESHOLD_CEIL)
    override = os.getenv("VOICE_MATCH_THRESHOLD")
    if override:
        threshold = max(float(override), THRESHOLD_FLOOR)
    return mean, worst, threshold


# --- owner ------------------------------------------------------------------

def enroll_owner_embeddings(embeddings):
    if len(embeddings) < MIN_OWNER_SAMPLES:
        raise ValueError(f"need at least {MIN_OWNER_SAMPLES} recordings, got {len(embeddings)}")
    mean, worst, threshold = _calibrate(embeddings)
    if worst < OWNER_MIN_CONSISTENCY:
        raise ValueError(
            f"your recordings don't sound consistent enough (worst self-match {worst:.2f}, "
            f"need {OWNER_MIN_CONSISTENCY}). Re-record in a quiet room, same microphone, "
            "speaking normally."
        )
    _write(OWNER_PATH, {
        "mean": mean.tolist(), "threshold": threshold, "worst_self_match": worst,
        "samples": len(embeddings), "enrolled_at": time.time(),
    })
    return worst, threshold


# The sentences read aloud during guided enrollment (phone app). They are written like real commands, with the wake
# word, because that is what your voice will actually be matched on later.
ENROLL_PROMPTS = [
    "Jarvis, what's the weather like today?",
    "Hey Jarvis, open Chrome on my phone.",
    "Jarvis, set a reminder for tomorrow morning.",
    "Hey Jarvis, what's on my schedule this week?",
    "Jarvis, turn on the bedroom light.",
    "Hey Jarvis, let me know what's new in technology.",
]
RECOMMENDED_SAMPLES = len(ENROLL_PROMPTS)


def owner_status():
    """None if no owner voiceprint exists yet, else a small dict about it (never the voiceprint itself)."""
    owner = _read(OWNER_PATH)
    if owner is None:
        return None
    return {"samples": owner.get("samples"), "worst_self_match": owner.get("worst_self_match"),
            "threshold": owner.get("threshold"), "enrolled_at": owner.get("enrolled_at"), "encrypted": storage_encrypted()}


def set_owner_threshold(value: float) -> float:
    """Change ONLY the pass mark of the existing voiceprint (no re-recording). Always kept between the safe floor and ceiling."""
    owner = _read(OWNER_PATH)
    if owner is None:
        raise ValueError("no owner voiceprint exists yet - enroll first")
    value = min(max(float(value), THRESHOLD_FLOOR), THRESHOLD_CEIL)
    owner["threshold"] = round(value, 4)
    _write(OWNER_PATH, owner)
    return owner["threshold"]


def _as_wav(path: str):
    """(wav_path, is_temp). Accepts m4a / mp3 / ogg / webm / wav — converts anything that is not already a .wav."""
    if path.lower().endswith(".wav"):
        return path, False
    import tempfile
    from pydub import AudioSegment
    seg = AudioSegment.from_file(path)
    tmp = tempfile.NamedTemporaryFile(suffix=".wav", delete=False)
    tmp.close()
    seg.set_channels(1).set_frame_rate(16000).export(tmp.name, format="wav")
    return tmp.name, True


def enroll(audio_paths):
    """Command-line enrollment. Accepts any audio format your phone's recorder makes (no manual conversion needed)."""
    embeddings = []
    for n, p in enumerate(audio_paths, 1):
        wav, temp = _as_wav(p)
        try:
            secs = audio_seconds(wav)
            if secs < MIN_ENROLL_SECONDS:
                raise ValueError(f"recording {n} ({os.path.basename(p)}) is only {secs:.1f}s — each recording needs at least {MIN_ENROLL_SECONDS}s")
            embeddings.append(embed(wav))
            print(f"  recording {n}: {os.path.basename(p)}  {secs:.1f}s  ok")
        finally:
            if temp:
                os.unlink(wav)
    worst, threshold = enroll_owner_embeddings(embeddings)
    print(f"Enrolled owner from {len(embeddings)} recordings.")
    print(f"  worst self-match: {worst:.2f}   match threshold set to: {threshold:.2f}")
    print(f"  encrypted at rest: {storage_encrypted()}"
          + ("" if storage_encrypted() else "   <-- set VOICE_DATA_KEY to encrypt your voiceprint"))
    return {"samples": len(embeddings), "worst": float(worst), "threshold": float(threshold)}


# ---- Enroll from a folder of recordings sitting on the server ---------------------------------------------------
# Drop 5 to 10 recordings of yourself (any audio format) into SAMPLES_DIR (docker-compose mounts ./voice_samples there)
# and restart the server: with no voiceprint yet, it enrolls itself from the folder at startup.
AUDIO_EXTS = (".wav", ".m4a", ".mp3", ".ogg", ".opus", ".flac", ".aac", ".webm", ".mp4")
SAMPLES_DIR = os.getenv("VOICE_SAMPLES_DIR", "/data/voice_samples")
MAX_FOLDER_SAMPLES = 12          # more than this adds time, not accuracy


def sample_files(folder=None):
    folder = folder or SAMPLES_DIR
    if not os.path.isdir(folder):
        return []
    return sorted(os.path.join(folder, f) for f in os.listdir(folder) if f.lower().endswith(AUDIO_EXTS))


def enroll_from_folder(folder=None, delete_after=False):
    """(Re)build the owner voiceprint from the recordings in the folder. Raises ValueError with a plain reason."""
    files = sample_files(folder)
    if len(files) < MIN_OWNER_SAMPLES:
        raise ValueError(f"found {len(files)} recording(s) in {folder or SAMPLES_DIR}; need at least {MIN_OWNER_SAMPLES} (5 to 10 is best)")
    used = files[:MAX_FOLDER_SAMPLES]
    summary = enroll(used)
    if delete_after:                    # keep biometric recordings off the server once the voiceprint exists
        for f in used:
            try:
                os.unlink(f)
            except OSError:
                pass
    return summary


def auto_enroll_if_needed():
    """Called once at server startup. Enrolls from the folder ONLY when no owner voiceprint exists yet (it never
    overwrites an existing one). Returns a one-line message to print, or None if there was nothing to do."""
    if owner_status() is not None:
        return None
    files = sample_files()
    if not files:
        return None
    try:
        summary = enroll_from_folder(delete_after=os.getenv("ENROLL_DELETE_AFTER", "0") == "1")
    except Exception as e:  # noqa: BLE001  (a bad folder must never stop the server from starting)
        return f"Voice enrollment from {SAMPLES_DIR} did not work: {e}"
    return (f"Voice enrolled from {summary['samples']} recordings in {SAMPLES_DIR} "
            f"(worst self-match {summary['worst']:.2f}, threshold {summary['threshold']:.2f}).")


# --- guests -----------------------------------------------------------------

def _load_guests() -> list:
    data = _read(GUESTS_PATH)
    return data or []


def guest_count() -> int:
    return len(_load_guests())


def enroll_guest(name: str, embeddings, allowed_intents=None):
    """Returns (ok, reason). Refuses the 4th guest, duplicate names, samples
    that are too inconsistent, and voices too close to the owner's."""
    guests = _load_guests()
    if len(guests) >= MAX_GUESTS:
        return False, "guest limit reached"
    if any(g["name"].lower() == name.lower() for g in guests):
        return False, "a guest with that name already exists"
    mean, worst, threshold = _calibrate(embeddings)
    if worst < GUEST_MIN_CONSISTENCY:
        return False, "the samples didn't sound consistent"
    threshold = max(threshold, GUEST_FLOOR)
    owner = _read(OWNER_PATH)
    if owner is not None and _cosine(owner["mean"], mean) >= owner["threshold"]:
        return False, "that voice is too similar to the owner's to tell apart safely"
    guests.append({
        "name": name, "mean": mean.tolist(), "threshold": threshold,
        "allowed_intents": list(allowed_intents or DEFAULT_GUEST_INTENTS),
        "enrolled_at": time.time(),
    })
    _write(GUESTS_PATH, guests)
    return True, "ok"


def owner_worst_self_match() -> float | None:
    """
    The lowest score seen among your OWN enrollment samples when compared
    against each other — i.e. how different your own voice sounded across
    your recordings. Used as a real, self-calibrated bar for high-security
    actions, instead of a guessed absolute number: "this needs to match at
    least as well as your own most-different-sounding enrollment sample
    did" is a meaningful, personal threshold. A fixed number like 0.85
    would either be unreachable or meaningless without knowing your actual
    score distribution, which nothing here can know without live testing.
    """
    owner = _read(OWNER_PATH)
    return owner["worst_self_match"] if owner else None


def list_guests():
    return [{"name": g["name"], "allowed_intents": g["allowed_intents"]} for g in _load_guests()]


def revoke_guest(name: str) -> bool:
    guests = _load_guests()
    remaining = [g for g in guests if g["name"].lower() != name.lower()]
    if len(remaining) == len(guests):
        return False
    _write(GUESTS_PATH, remaining)
    return True


# --- the check --------------------------------------------------------------

def _result(role, name=None, allowed=None, score=0.0, reason=""):
    return {"role": role, "name": name, "allowed_intents": allowed, "score": score, "reason": reason}


def identify(audio_path: str) -> dict:
    """
    Returns {"role": "owner"|"guest"|None, "name", "allowed_intents",
    "score", "reason"}. A None role means reject. reason "too_short" means
    the clip was too brief to judge (not evidence of an impostor).
    Raises RuntimeError if no owner voiceprint exists or the data is tampered.
    """
    if audio_seconds(audio_path) < MIN_SECONDS:
        return _result(None, reason="too_short")

    owner = _read(OWNER_PATH)
    if owner is None:
        raise RuntimeError("no owner voiceprint enrolled")

    candidate = embed(audio_path)
    owner_score = _cosine(owner["mean"], candidate)
    owner_ok = owner_score >= owner["threshold"]

    best_guest, best_any = None, owner_score
    for g in _load_guests():
        score = _cosine(g["mean"], candidate)
        best_any = max(best_any, score)
        if score >= g["threshold"] and (best_guest is None or score > best_guest["score"]):
            best_guest = {"name": g["name"], "allowed": g["allowed_intents"], "score": score}

    if owner_ok and best_guest and (owner_score - best_guest["score"]) < AMBIGUITY_MARGIN:
        # Could be either — resolve toward the LESS privileged identity.
        return _result("guest", best_guest["name"], best_guest["allowed"], best_guest["score"], "ambiguous_downgraded")
    if owner_ok:
        return _result("owner", score=owner_score)
    if best_guest:
        return _result("guest", best_guest["name"], best_guest["allowed"], best_guest["score"])
    return _result(None, score=best_any, reason="no_match")


if __name__ == "__main__":
    usage = ("Usage:\n  python voice_auth.py enroll <clip1> <clip2> <clip3> [more...]   (wav, m4a, mp3, ogg … all fine)\n"
             "  python voice_auth.py enroll-folder [folder]   (default: " + SAMPLES_DIR + ")\n"
             "  python voice_auth.py status                   (samples, worst self-match, pass mark)\n"
             "  python voice_auth.py set-threshold 0.58       (change only the pass mark, between 0.50 and 0.75)")
    if (len(sys.argv) < 2 or sys.argv[1] not in ("enroll", "enroll-folder", "status", "set-threshold")
            or (sys.argv[1] in ("enroll", "set-threshold") and len(sys.argv) < 3)):
        print(usage)
        sys.exit(1)
    try:
        if sys.argv[1] == "status":
            print(owner_status())
        elif sys.argv[1] == "set-threshold":
            print("Pass mark is now", set_owner_threshold(float(sys.argv[2])), "- restart the brain to be sure it is used.")
        elif sys.argv[1] == "enroll-folder":
            enroll_from_folder(sys.argv[2] if len(sys.argv) > 2 else None, delete_after=os.getenv("ENROLL_DELETE_AFTER", "0") == "1")
        else:
            enroll(sys.argv[2:])
    except ValueError as e:
        print("Enrollment refused:", e)
        sys.exit(2)
