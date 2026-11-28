"""
Server-side speech-to-text — used where the transcript must be trustworthy:
checking a spoken security challenge, binding a command's text to its audio,
and (in Japanese practice mode) as the ONLY transcript, because the phone's and
browser's recognizers are set to English.

English mode uses faster-whisper tiny.en (fast). Japanese mode needs a
multilingual model (WHISPER_MULTI_MODEL, default "base") that is loaded only
the first time you switch Japanese mode on.
"""
import threading

import numpy as np

_models = {}
_lock = threading.Lock()


def _model(multilingual: bool):
    key = "multi" if multilingual else "en"
    if key not in _models:
        import os
        from faster_whisper import WhisperModel
        name = os.getenv("WHISPER_MULTI_MODEL", "base") if multilingual else "tiny.en"
        _models[key] = WhisperModel(name, device="cpu", compute_type="int8")
    return _models[key]


def _gain_wav(wav_path: str, gain: float) -> str:
    """Writes a louder copy (clipped) and returns its path."""
    import soundfile as sf
    import tempfile
    data, sr = sf.read(wav_path, dtype="float32")
    data = np.clip(data * gain, -1.0, 1.0)
    out = tempfile.NamedTemporaryFile(suffix=".wav", delete=False).name
    sf.write(out, data, sr)
    return out


def transcribe(wav_path: str, multilingual: bool = False, gain: float = 1.0) -> str:
    path = wav_path
    tmp = None
    if gain and abs(gain - 1.0) > 0.05:
        try:
            tmp = path = _gain_wav(wav_path, gain)
        except Exception:  # noqa: BLE001
            path = wav_path
    try:
        with _lock:
            m = _model(multilingual)
            segments, _ = m.transcribe(path, language=None if multilingual else "en")
            return " ".join(s.text for s in segments).strip()
    finally:
        if tmp:
            import os
            try:
                os.unlink(tmp)
            except OSError:
                pass
