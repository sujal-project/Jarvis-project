"""
Keeps Jarvis inside Groq's FREE daily allowance.

Groq's free plan limits how many tokens each model may use per day. As of Nov 2026 each of the three free chat models
(gpt-oss-120b, gpt-oss-20b, Qwen 27B) gets about 200,000 tokens a day, 1,000 requests a day, 30 requests a minute and
8,000 tokens a minute — check your Groq console, limits change; override with GROQ_DAILY_TOKEN_LIMITS='{"model-name": 123456}'.
Every model has its OWN daily allowance, so spreading work over several models stretches the day.
This module counts the tokens every call really used (Groq reports them in each answer, thinking tokens included), and:
  * before a model is 85% used, we move to the next model in the chain (GROQ_FALLBACK_MODEL may list several, comma-separated);
  * when Groq says "limit reached" (HTTP 429) we remember it and use the next model;
  * when all are used up the caller gets QuotaExhausted, and Jarvis says so in plain words (device commands keep working).
Counts reset every day at 00:00 UTC, like Groq's own.
"""
import os
import json
import time
import datetime

import settings_store

DEFAULT_LIMITS = {"openai/gpt-oss-120b": 200_000, "openai/gpt-oss-20b": 200_000, "qwen/qwen3.8-27b": 200_000}
UNKNOWN_LIMIT = 100_000      # a model we don't know: assume a smaller allowance, to be safe
SWITCH_AT = 0.85             # use the fallback model from here
STOP_AT = 0.97               # treat as used up from here


class QuotaExhausted(Exception):
    """Every model's free daily allowance is used up (or Groq refused with 'limit reached')."""


def limits() -> dict:
    out = dict(DEFAULT_LIMITS)
    try:
        out.update({k: int(v) for k, v in json.loads(os.getenv("GROQ_DAILY_TOKEN_LIMITS", "{}")).items()})
    except (ValueError, TypeError):
        pass
    return out


def limit_for(model: str) -> int:
    return limits().get(model, UNKNOWN_LIMIT)


def _today() -> str:
    return datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%d")


def _state() -> dict:
    rec = settings_store.get("groq_usage", None)
    if isinstance(rec, dict) and rec.get("day") == _today():
        return rec
    return {"day": _today(), "tokens": {}, "requests": {}, "blocked": {}}


def note(model: str, tokens: int):
    st = _state()
    st["tokens"][model] = st["tokens"].get(model, 0) + int(tokens)
    st["requests"][model] = st["requests"].get(model, 0) + 1
    settings_store.set("groq_usage", st)


def used(model: str) -> int:
    return int(_state()["tokens"].get(model, 0))


def fraction(model: str) -> float:
    return used(model) / max(1, limit_for(model))


def mark_blocked(model: str, seconds: float):
    st = _state()
    st["blocked"][model] = time.time() + seconds
    settings_store.set("groq_usage", st)


def is_blocked(model: str) -> bool:
    return _state()["blocked"].get(model, 0) > time.time()


def available(model: str) -> bool:
    return not is_blocked(model) and fraction(model) < STOP_AT


def _chain(wanted: str, fallback) -> list[str]:
    """[wanted, fallback1, fallback2, ...] without repeats. `fallback` may be None, one name, a comma-separated string or a list."""
    if isinstance(fallback, str):
        fallback = [f.strip() for f in fallback.split(",")]
    out = []
    for m in [wanted] + list(fallback or []):
        if m and m not in out:
            out.append(m)
    return out


def choose(wanted: str, fallback=None):
    """The model to use now, or None if nothing is left.
    First choice: the first model in the chain that is under 85% used. Otherwise: the first one that still has any room."""
    chain = _chain(wanted, fallback)
    for m in chain:
        if available(m) and fraction(m) < SWITCH_AT:
            return m
    for m in chain:
        if available(m):
            return m
    return None


def seconds_to_utc_midnight() -> int:
    now = datetime.datetime.now(datetime.timezone.utc)
    tomorrow = (now + datetime.timedelta(days=1)).replace(hour=0, minute=0, second=5, microsecond=0)
    return int((tomorrow - now).total_seconds())


def status() -> list[dict]:
    st = _state()
    models = sorted(set(limits()) | set(st["tokens"]))
    return [{"model": m, "used": int(st["tokens"].get(m, 0)), "limit": limit_for(m), "percent": round(100 * fraction(m)),
             "requests": int(st["requests"].get(m, 0))} for m in models]
