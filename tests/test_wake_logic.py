"""The wake-word logic, tested with real sentences from the owner's first laptop test (how the speech model spelled things)."""
import os
import sys
import time

import numpy as np

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "laptop-agent"))
import wake_logic as wl       # noqa: E402

PHR = ["hey jarvis", "jarvis"]


def test_real_transcripts_start_with_the_wake_word_and_give_back_the_command():
    cases = {
        "hey jarvis, what is the weather today?": "what is the weather today?",
        "jarvis, what's the weather today?": "what's the weather today?",
        "jervis, make my laptop volume 100%": "make my laptop volume 100%",
        "hey jervis, my laptop volume 100%": "my laptop volume 100%",
        "hey, jarewist. open gamero.": "open gamero.",
        "jairuis, take a screen short.": "take a screen short.",
        "jaruiz mira": "mira",
        "okay jarvis open chrome": "open chrome",
        "jarvis, set a reminder for 3.20 pm": "set a reminder for 3.20 pm",
    }
    for heard, command in cases.items():
        assert wl.match_wake(heard, PHR) == command, heard


def test_only_the_name_is_matched_but_gives_an_empty_command():
    for heard in ("jarvis.", "hey jarvis", "jairuis.", "jervis,"):
        assert wl.match_wake(heard, PHR) == "", heard


def test_ordinary_speech_does_not_wake_it():
    for heard in ("hey guys, open camera", "travis, open the door", "thank you for watching", "george, are you there",
                  "the service is down", "", "hey", "okay"):
        assert wl.match_wake(heard, PHR) is None, heard


def test_a_renamed_assistant_still_works_and_short_names_must_match_exactly():
    assert wl.match_wake("friday, lights on", ["hey friday", "friday"]) == "lights on"
    assert wl.match_wake("fryday, lights on", ["hey friday", "friday"]) == "lights on"      # long name: close spelling ok
    assert wl.match_wake("hey jarvis, lights on", ["hey friday", "friday"]) is None
    assert wl.match_wake("max, lights on", ["max"]) == "lights on"
    assert wl.match_wake("mac, lights on", ["max"]) is None                                 # 3-letter name: exact only


def _speech_in_noise(noise_rms, seconds=4.0, speech=(1.5, 3.0), amp=6000, sr=16000, seed=1):
    rng = np.random.default_rng(seed)
    n = int(seconds * sr)
    audio = rng.normal(0, noise_rms, n)
    a, b = int(speech[0] * sr), int(speech[1] * sr)
    t = np.arange(b - a) / sr
    audio[a:b] += amp * np.sin(2 * np.pi * 220 * t) * (0.6 + 0.4 * np.sin(2 * np.pi * 3 * t))
    return audio.astype(np.int16)


def test_trimming_keeps_the_speech_and_drops_most_of_the_room_noise():
    for noise in (100, 400):                       # a quiet room and the noisy room from the first test
        audio = _speech_in_noise(noise)
        out = wl.trim_to_speech(audio)
        assert 1.6 * 16000 <= out.size < audio.size, noise
        assert out.size < 3.0 * 16000, (noise, out.size / 16000)          # ~1.5 s of speech + margins, not the full 4 s
        sr = 16000
        a, b = int(1.5 * sr), int(3.0 * sr)
        assert out.astype(np.float64).__pow__(2).sum() > 0.9 * audio[a:b].astype(np.float64).__pow__(2).sum()   # speech kept


def test_trimming_never_returns_less_than_a_short_command_needs():
    audio = _speech_in_noise(100, speech=(2.0, 2.4))        # 0.4 s burst ("hi")
    assert wl.trim_to_speech(audio).size >= int(1.6 * 16000) - 1


def test_a_recording_with_no_speech_is_left_alone():
    rng = np.random.default_rng(3)
    audio = rng.normal(0, 150, 64000).astype(np.int16)
    assert wl.trim_to_speech(audio).size == audio.size
    assert wl.trim_to_speech(np.zeros(10, dtype=np.int16)).size == 10


def test_background_recorder_keeps_recording_and_drops_the_oldest_when_the_listener_is_busy():
    counter = {"n": 0}

    def record():
        time.sleep(0.01)
        counter["n"] += 1
        return np.array([counter["n"]], dtype=np.int16)

    feeder = wl.ChunkFeeder(record, max_waiting=3).start()
    time.sleep(0.4)                                   # the "listener" is busy: nothing is taken
    ids = [int(feeder.get(timeout=1).audio[0]) for _ in range(3)]
    feeder.stop()
    assert ids == sorted(ids) and ids[-1] - ids[0] == 2          # three consecutive pieces ...
    assert ids[0] > 5                                            # ... the NEWEST ones, not the first ones


def test_background_recorder_survives_a_microphone_error():
    state = {"calls": 0}

    def record():
        state["calls"] += 1
        if state["calls"] == 1:
            raise OSError("microphone busy")
        time.sleep(0.01)
        return np.array([state["calls"]], dtype=np.int16)

    wl_sleep = time.sleep
    time.sleep = lambda s: wl_sleep(0.01)       # do not wait the full 1 s retry pause in the test
    try:
        feeder = wl.ChunkFeeder(record).start()
        item = feeder.get(timeout=2)
        feeder.stop()
    finally:
        time.sleep = wl_sleep
    assert int(item.audio[0]) >= 2


def test_the_listener_uses_all_of_it():
    src = open(os.path.join(ROOT, "laptop-agent", "wake_listener.py"), encoding="utf-8").read()
    for must in ("wake_logic.ChunkFeeder", "wake_logic.match_wake", "wake_logic.trim_to_speech", "_overlaps_playback",
                 'vad_filter=True', "initial_prompt=WAKE_PROMPT", "timeout=(10, 120)"):
        assert must in src, must
