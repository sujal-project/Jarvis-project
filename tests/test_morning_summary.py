"""The good-morning summary: the first command after a new overnight maintenance report starts with the night's result — once, owner only."""
import datetime
import os
import time
from contextlib import ExitStack
from unittest import mock

import maintenance
import router
import settings_store
from test_locked_phone import _setup, _post, _voice
from test_maintenance import _env


def _state():
    old = (settings_store.get("morning_summary_enabled"), settings_store.get("maintenance_enabled"))
    settings_store.set("morning_summary_enabled", True)
    settings_store.set("maintenance_enabled", True)
    return old


def _restore(old):
    settings_store.set("morning_summary_enabled", True if old[0] is None else old[0])
    settings_store.set("maintenance_enabled", True if old[1] is None else old[1])


def _at(hour):
    return datetime.datetime(2026, 11, 15, hour, 5, tzinfo=datetime.timezone.utc)


def test_the_summary_wording_for_a_good_night_and_a_bad_one(app_module):
    ok = {"checks": [{"status": "ok"}] * 9, "freed_bytes": 12 * 2 ** 20, "attention": []}
    assert maintenance.morning_text(ok, _at(7)) == "Good morning, sir. Overnight maintenance went smoothly — 9 checks passed, 12.0 MB freed."
    assert maintenance.morning_text({**ok, "freed_bytes": 500}, _at(7)) == "Good morning, sir. Overnight maintenance went smoothly — 9 checks passed."
    assert maintenance.morning_text(ok, _at(14)).startswith("Good afternoon, sir.") and maintenance.morning_text(ok, _at(20)).startswith("Good evening, sir.")
    bad = {"checks": [], "freed_bytes": 0, "attention": ["Groq models: Groq no longer lists: qwen/qwen3.8-27b — update .env", "Disk and RAM: disk is 92% full"]}
    text = maintenance.morning_text(bad, _at(7))
    assert "found 2 things needing attention" in text and "qwen/qwen3.8-27b" in text and "and 1 more" in text and "maintenance report" in text
    long = {"checks": [], "freed_bytes": 0, "attention": ["x" * 300]}
    assert len(maintenance.morning_text(long, _at(7))) < 260                                    # always short enough to listen to


def test_each_report_is_announced_once_and_manual_or_stale_ones_never(app_module):
    old = _state()
    try:
        with ExitStack() as st:
            _env(st)
            assert maintenance.claim_morning_summary() is None                                  # no report yet
            maintenance.run("schedule")
            first = maintenance.claim_morning_summary(_at(7))
            assert first and first.startswith("Good morning, sir.")
            assert maintenance.claim_morning_summary(_at(7)) is None                            # once only
            time.sleep(0.01)
            maintenance.run("catch-up")
            assert maintenance.claim_morning_summary(_at(7))                                    # a NEW report is announced again
            time.sleep(0.01)
            maintenance.run("manual")                                                           # you asked for it yourself: no greeting
            assert maintenance.claim_morning_summary(_at(7)) is None and maintenance.claim_morning_summary(_at(7)) is None
            maintenance.run("schedule")                                                         # a stale report (the server was off for days)
            rep = maintenance.last_report(); rep["ts"] -= 40 * 3600; maintenance._save("last_report.json", rep)
            assert maintenance.claim_morning_summary(_at(7)) is None
    finally:
        _restore(old)


def test_both_switches_are_respected(app_module):
    old = _state()
    try:
        with ExitStack() as st:
            _env(st)
            maintenance.run("schedule")
            maintenance.set_morning_enabled(False)
            assert maintenance.claim_morning_summary() is None
            maintenance.set_morning_enabled(True); maintenance.set_enabled(False)
            assert maintenance.claim_morning_summary() is None
            maintenance.set_enabled(True)
            assert maintenance.claim_morning_summary()                                          # nothing was lost while it was switched off
    finally:
        _restore(old)


def test_the_first_command_of_the_day_starts_with_the_summary_and_the_second_does_not(app_module):
    app = app_module
    old = _state()
    try:
        with ExitStack() as st:
            _env(st)
            c = _setup(app)
            st.enter_context(mock.patch.object(app, "_dispatch", lambda intent, text, source, urgent=False, params=None: f"RAN {intent}"))
            maintenance.run("schedule")
            _voice(app, "owner", "what time is it in tokyo")
            first = _post(app, {"text": "what time is it in tokyo", "source": "phone", "audio_base64": "AAAA"}).get_json()["reply"]
            assert first.startswith("Good ") and "Overnight maintenance" in first and first.endswith("RAN world_time"), first
            second = _post(app, {"text": "what time is it in tokyo", "source": "phone", "audio_base64": "AAAA"}).get_json()["reply"]
            assert second == "RAN world_time"
    finally:
        _restore(old)


def test_nobody_but_the_verified_owner_hears_it_and_a_denied_command_does_not_use_it_up(app_module):
    app = app_module
    old = _state()
    try:
        with ExitStack() as st:
            _env(st)
            c = _setup(app)
            st.enter_context(mock.patch.object(app, "_dispatch", lambda intent, text, source, urgent=False, params=None: f"RAN {intent}"))
            maintenance.run("schedule")
            _voice(app, "stranger", "what time is it in tokyo")                                 # a stranger is refused: no summary, report still unannounced
            body = _post(app, {"text": "what time is it in tokyo", "source": "phone", "audio_base64": "AAAA"}).get_data(as_text=True)
            assert "Overnight maintenance" not in body
            _voice(app, "owner", "what time is it in tokyo")
            assert "Overnight maintenance" in _post(app, {"text": "what time is it in tokyo", "source": "phone", "audio_base64": "AAAA"}).get_json()["reply"]
    finally:
        _restore(old)


def test_asking_about_maintenance_yourself_does_not_repeat_it_as_a_greeting(app_module):
    app = app_module
    old = _state()
    try:
        with ExitStack() as st:
            _env(st)
            c = _setup(app)
            maintenance.run("schedule")
            _voice(app, "owner", "how did last night's maintenance go")
            reply = _post(app, {"text": "how did last night's maintenance go", "source": "phone", "audio_base64": "AAAA"}).get_json()["reply"]
            assert "checks passed" in reply and not reply.startswith("Good ")
            assert maintenance.claim_morning_summary() is None                                  # it counted as the briefing
    finally:
        _restore(old)


def test_voice_commands_for_the_morning_summary(app_module):
    def go(text):
        r = router.route(text, "phone")
        return (r.intent, r.params) if r else (None, {})
    assert go("turn off the morning summary") == ("morning_summary_enable", {"enabled": False})
    assert go("turn on the morning summary") == ("morning_summary_enable", {"enabled": True})
    assert go("stop the morning summary") == ("morning_summary_enable", {"enabled": False})
    assert go("read my morning brief")[0] == "morning_brief"                                   # your daily brief is a different thing
    assert go("repeat the morning summary")[0] == "maintenance_report" and go("read me the overnight summary")[0] == "maintenance_report"
    old = _state()
    try:
        with ExitStack() as st:
            _env(st)
            assert "off" in app_module._dispatch("morning_summary_enable", "x", "phone", params={"enabled": False}) and not maintenance.morning_enabled()
            assert "on" in app_module._dispatch("morning_summary_enable", "x", "phone", params={"enabled": True}) and maintenance.morning_enabled()
    finally:
        _restore(old)
