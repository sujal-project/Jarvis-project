"""Measured on the real server: 'think' 0.6 s but 'speak' 3-32 s. Spoken replies are capped; the pass mark can be tuned without re-recording."""
import os
import tempfile

import conftest      # noqa: F401  (sets up the test environment)
import tts
import voice_auth as va


def test_short_replies_are_spoken_in_full():
    assert tts.shorten_for_speech("Timer set for 5 minutes, sir.", 170) == "Timer set for 5 minutes, sir."
    assert tts.shorten_for_speech("x" * 170, 170) == "x" * 170


def test_a_long_reply_is_cut_at_a_sentence_end_within_the_limit():
    text = ("Larry King has died at age eighty seven, sir. He hosted a famous interview show for twenty five years. "
            "He was married eight times and he won many awards for his work in broadcasting over the decades.")
    out = tts.shorten_for_speech(text, 120)
    assert out.endswith(".") and len(out) <= 120
    assert out == "Larry King has died at age eighty seven, sir. He hosted a famous interview show for twenty five years."
    assert text.startswith(out)


def test_decimals_do_not_end_a_sentence_and_japanese_full_stops_do():
    weather = "It is 32.3 degrees and overcast in Panvel, sir, with 35 percent humidity and a light breeze from the west today."
    out = tts.shorten_for_speech(weather, 60)
    assert "32.3" in out                                                # not cut at the decimal point
    ja = "今日は晴れです。" + "明日は雨が降るでしょう。" * 10
    assert tts.shorten_for_speech(ja, 40).endswith("\u3002")


def test_no_sentence_end_stops_at_a_word_and_zero_turns_the_cap_off():
    out = tts.shorten_for_speech("alpha beta gamma delta epsilon zeta eta theta iota kappa lambda", 30)
    assert out.endswith(".") and len(out) <= 31 and not out.rstrip(".").endswith(("lamb", "kapp"))
    long = "word " * 100
    assert tts.shorten_for_speech(long, 0) == long


def test_the_voice_pass_mark_can_be_changed_without_re_recording_and_stays_in_the_safe_range():
    old = va.OWNER_PATH
    with tempfile.TemporaryDirectory() as d:
        va.OWNER_PATH = os.path.join(d, "owner_voice.json")
        try:
            try:
                va.set_owner_threshold(0.6)
                raise AssertionError("must refuse when nobody is enrolled")
            except ValueError:
                pass
            va._write(va.OWNER_PATH, {"threshold": 0.62, "worst_self_match": 0.70, "samples": 12, "embedding": [0.1, 0.2]})
            assert va.set_owner_threshold(0.58) == 0.58
            status = va.owner_status()
            assert status["threshold"] == 0.58 and status["worst_self_match"] == 0.70 and status["samples"] == 12
            assert va.set_owner_threshold(0.10) == va.THRESHOLD_FLOOR       # never below the floor
            assert va.set_owner_threshold(0.99) == va.THRESHOLD_CEIL        # never above the ceiling
            assert va._read(va.OWNER_PATH)["embedding"] == [0.1, 0.2]       # the voiceprint itself is untouched
        finally:
            va.OWNER_PATH = old


def test_by_default_the_whole_reply_is_spoken():
    long = "This is a long answer. " * 40
    assert tts.SPEECH_MAX_CHARS == 0 or os.getenv("TTS_MAX_CHARS")          # unless the owner set a limit in .env
    if not os.getenv("TTS_MAX_CHARS"):
        assert tts.shorten_for_speech(long) == long
