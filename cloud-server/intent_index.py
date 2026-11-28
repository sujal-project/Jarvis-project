"""
A small LOCAL matcher that finds which actions a sentence is closest to — no AI, no internet, no tokens.

Why it exists: the AI used to be sent the whole list of ~300 actions (about 5,400 tokens) for every sentence the
exact-phrase rules didn't catch, which would use up Groq's free daily allowance within a dozen messages.
Now this matcher does the first pass for free:
  * nothing looks like an action  -> straight to chat (any question, any web search: no classifier call at all);
  * one action is a clear winner  -> run it (no AI call);
  * otherwise                     -> the AI only sees the 8 closest actions (about 400 tokens).

How it matches: every action has its description plus real example phrases (intent_examples.json). A sentence and each
of those texts become weighted word / word-pair / letter-trigram vectors (TF-IDF); the closest texts win.
"""
import os
import re
import json
import math
from collections import Counter, defaultdict

_HERE = os.path.dirname(os.path.abspath(__file__))

# Not meant to be triggered by speaking directly (internal helpers used by other actions)
EXCLUDE = {"chat", "open_url", "phone_show_text", "phone_media_toggle", "phone_media_next", "phone_media_prev", "open_voice_enrollment", "maintenance_report", "maintenance_run_now",
           "pair_new_device", "device_revoke", "device_rename", "setup_check_phone", "setup_check_laptop", "open_setup_wizard", "maintenance_set_time", "maintenance_enable", "morning_summary_enable",
           "phone_screenshot", "smart_unknown"}

# A sentence whose best match is below this has essentially nothing in common with any action: it's chat.
CHAT_BELOW = float(os.getenv("INTENT_CHAT_BELOW", "0.12"))

_STOP = set("the a an my me i you your please jarvis sir can could would will to of for in is it this that and does did "
            "just now up with at be so hey ok okay hi there some any".split())
_SYN = [
    (r"\blouder\b", "volume up"), (r"\b(quieter|softer)\b", "volume down"), (r"\bextinguish(ed)?\b", "off"),
    (r"\bswitch off\b|\bpower off\b|\bshut off\b", "off"), (r"\bswitch on\b|\bpower on\b", "on"),
    (r"\b(smartphone|mobile|handset|cellphone|cell phone|vivo)\b", "phone"),
    (r"\b(computer|workstation|desktop|pc|notebook|acer)\b", "laptop"), (r"\b(picture|photo|snapshot|pic)\b", "photo"),
    (r"\b(lamp|bulb|lights)\b", "light"), (r"\b(reminders?)\b", "reminder"), (r"\b(messages?|texts?|sms)\b", "message"),
    (r"\b(e-?mail|mail)\b", "email"), (r"\b(song|music|track|playlist)\b", "music"),
    (r"\bto-?do\b|\bto do\b", "todo"), (r"\b(brighter|brightest|brightness)\b", "brightness"), (r"\btorch\b", "flashlight"),
    (r"\bhow fast is my connection\b|\bconnection speed\b|\binternet speed\b", "latency"), (r"\b(tasks?|chores?)\b", "todo"),
]


def _norm(text: str) -> str:
    t = text.lower()
    for pat, rep in _SYN:
        t = re.sub(pat, rep, t)
    return t


def _stem(w: str) -> str:
    for suf in ("ing", "es", "ed", "s"):
        if len(w) > 4 and w.endswith(suf):
            return w[: -len(suf)]
    return w


def _words(text: str) -> list[str]:
    return [_stem(w) for w in re.findall(r"[a-z0-9]+", _norm(text)) if w not in _STOP]


def _features(text: str) -> Counter:
    words = _words(text)
    f: Counter = Counter()
    for w in words:
        f["w:" + w] += 1.0
        if len(w) >= 4:
            for i in range(len(w) - 2):
                f["c:" + w[i:i + 3]] += 0.2
    for a, b in zip(words, words[1:]):
        f["b:" + a + "_" + b] += 1.0
    return f


class _Index:
    def __init__(self, registry: dict, examples: dict):
        docs: list[tuple[str, str, float]] = []        # (intent, text, weight)
        for name, meta in registry.items():
            if name in EXCLUDE:
                continue
            docs.append((name, name.replace("_", " ") + " " + meta.get("desc", ""), 0.85))
            for phrase in examples.get(name, []):
                docs.append((name, phrase, 1.0))
        feats = [_features(t) for _i, t, _w in docs]
        df: Counter = Counter()
        for f in feats:
            df.update(f.keys())
        n = len(docs)
        self.idf = {k: math.log((n + 1) / (c + 1)) + 1.0 for k, c in df.items()}
        self.intent = [i for i, _t, _w in docs]
        self.weight = [w for _i, _t, w in docs]
        self.inverted: dict[str, list[tuple[int, float]]] = defaultdict(list)
        for idx, f in enumerate(feats):
            vec = {k: v * self.idf[k] for k, v in f.items()}
            norm = math.sqrt(sum(v * v for v in vec.values())) or 1.0
            for k, v in vec.items():
                self.inverted[k].append((idx, v / norm))

    def scores(self, text: str) -> list[tuple[str, float]]:
        q = _features(text)
        vec = {k: v * self.idf[k] for k, v in q.items() if k in self.idf}
        if not vec:
            return []
        norm = math.sqrt(sum(v * v for v in vec.values())) or 1.0
        acc: dict[int, float] = defaultdict(float)
        for k, v in vec.items():
            for idx, w in self.inverted[k]:
                acc[idx] += (v / norm) * w
        best: dict[str, float] = {}
        for idx, s in acc.items():
            s *= self.weight[idx]
            name = self.intent[idx]
            if s > best.get(name, 0.0):
                best[name] = s
        return sorted(best.items(), key=lambda kv: -kv[1])


_index: _Index | None = None


def _get() -> _Index:
    global _index
    if _index is None:
        from intents import REGISTRY
        try:
            examples = json.load(open(os.path.join(_HERE, "intent_examples.json"), encoding="utf-8"))
        except (OSError, ValueError):
            examples = {}
        _index = _Index(REGISTRY, examples)
    return _index


def reset():
    """Rebuild after the action list changes (used by tests)."""
    global _index
    _index = None


def shortlist(text: str, k: int = 8) -> list[tuple[str, float]]:
    """The k closest actions with their similarity (0..1), best first."""
    return _get().scores(text)[:k]


def decide(text: str, k: int = 8) -> dict:
    """-> {"intent": "chat" | None, "candidates": [(name, score)...], "top": score}.
    "chat" = nothing looks like an action (no AI call needed). None = let the AI pick among `candidates`.
    There is deliberately no "run the best match without asking": in testing it picked a wrong action 1-4 times in 84."""
    cands = shortlist(text, k)
    top = cands[0][1] if cands else 0.0
    return {"intent": "chat" if top < CHAT_BELOW else None, "candidates": cands, "top": top}
