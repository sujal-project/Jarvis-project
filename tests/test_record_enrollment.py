"""The live enrollment recorder, tested with fake audio (no microphone, no keyboard, no waiting)."""
import os
import sys
import tempfile
import wave

import numpy as np

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "laptop-agent"))
import record_enrollment as re_   # noqa: E402


def _speech(noise=100, seconds=6.0, sr=16000, speech=(1.0, 3.5), amp=6000, seed=2):
    rng = np.random.default_rng(seed)
    audio = rng.normal(0, noise, int(seconds * sr))
    a, b = int(speech[0] * sr), int(speech[1] * sr)
    t = np.arange(b - a) / sr
    audio[a:b] += amp * np.sin(2 * np.pi * 220 * t) * (0.6 + 0.4 * np.sin(2 * np.pi * 3 * t))
    return audio.astype(np.int16)


def _run(record_fn, sentences, outdir):
    said = []
    saved = re_.record_clips(record_fn, sentences, outdir, say=said.append, ask=lambda prompt: "", pause=lambda s: None)
    return saved, said


def test_good_recordings_are_trimmed_and_saved_as_valid_wavs():
    with tempfile.TemporaryDirectory() as d:
        saved, _ = _run(lambda: _speech(), ["Hey Jarvis, what time is it?", "Jarvis, open Chrome."], d)
        assert [os.path.basename(p) for p in saved] == ["live01.wav", "live02.wav"]
        with wave.open(saved[0]) as wf:
            assert wf.getnchannels() == 1 and wf.getframerate() == 16000 and wf.getsampwidth() == 2
            assert 1.5 <= wf.getnframes() / 16000 < 5.0          # trimmed: less than the 6 s window, more than the 1.5 s minimum


def test_silence_is_retried_and_then_skipped_without_crashing():
    with tempfile.TemporaryDirectory() as d:
        silence = lambda: np.zeros(96000, dtype=np.int16)        # noqa: E731
        saved, said = _run(silence, ["Jarvis, test."], d)
        assert saved == [] and any("barely heard" in m for m in said) and any("Skipping" in m for m in said)


def test_a_bad_take_is_retried_and_the_next_good_one_is_kept():
    takes = iter([np.zeros(96000, dtype=np.int16), _speech()])
    with tempfile.TemporaryDirectory() as d:
        saved, said = _run(lambda: next(takes), ["Jarvis, test."], d)
        assert len(saved) == 1 and any("barely heard" in m for m in said)


def test_a_noisy_room_is_flagged_but_not_refused():
    with tempfile.TemporaryDirectory() as d:
        saved, said = _run(lambda: _speech(noise=450), ["Jarvis, test."], d)
        assert len(saved) == 1 and any("noisy" in m for m in said)


def test_the_sentence_list_fits_the_servers_twelve_clip_limit_and_includes_short_commands():
    assert len(re_.SENTENCES) == 12
    assert sum(1 for s in re_.SENTENCES if len(s.split()) <= 5) >= 3
    assert all("jarvis" in s.lower() for s in re_.SENTENCES)
