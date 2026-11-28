"""
Persistent assistant name / wake-word store.

The name is stored in a small JSON file next to the other persistent data,
so it survives server restarts. Every client (laptop wake listener, phone
pipeline, and the background listener service) polls /identity on startup
and on a slow background schedule, so a name change you say once
propagates everywhere within a minute or two without needing to restart
anything.

Default is "jarvis". The stored name is always lowercased, and the wake
phrases become both "hey <name>" and bare "<name>" so you can say either.
"""
import os
import json

IDENTITY_FILE = os.path.join(
    os.getenv("CHROMA_PERSIST_DIR", "/data/chroma"), "identity.json"
)
DEFAULT_NAME = "jarvis"


def _load() -> dict:
    if not os.path.exists(IDENTITY_FILE):
        return {"name": DEFAULT_NAME}
    try:
        with open(IDENTITY_FILE) as f:
            return json.load(f)
    except Exception:
        return {"name": DEFAULT_NAME}


def _save(data: dict):
    os.makedirs(os.path.dirname(IDENTITY_FILE), exist_ok=True)
    with open(IDENTITY_FILE, "w") as f:
        json.dump(data, f)


def get_name() -> str:
    return _load().get("name", DEFAULT_NAME)


def set_name(new_name: str) -> str:
    clean = new_name.strip().lower()
    if not clean or len(clean) > 32:
        return get_name()
    _save({"name": clean})
    return clean


def get_wake_phrases() -> list[str]:
    name = get_name()
    return [f"hey {name}", name]


def strip_wake_phrase(spoken: str, max_leading_words: int = 1) -> tuple[bool, str]:
    """(heard_the_wake_word, the_rest). Looks for the wake phrase ("hey jarvis" / "jarvis") at the START of what was
    transcribed — at most `max_leading_words` word in, so "okay jarvis open chrome" counts but "I told jarvis to wait" does not.
    Case and punctuation do not matter. The rest keeps its original wording."""
    import re
    phrases = sorted(get_wake_phrases(), key=len, reverse=True)           # "hey jarvis" before "jarvis"
    alt = "|".join(re.escape(p).replace(r"\ ", r"\s+") for p in phrases)
    m = re.match(r"^\W*(?:\w+\W+){0," + str(max_leading_words) + r"}?(?:" + alt + r")\b[\s,.:;!?\-]*", spoken or "", re.IGNORECASE)
    if not m:
        return False, ""
    return True, (spoken or "")[m.end():].strip()
