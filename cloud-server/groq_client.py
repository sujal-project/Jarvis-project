"""
Conversational brain + semantic intent classification, both via Groq.
"""
import os
import re
import json
import requests
import identity
import groq_budget
import intent_index
from collections import OrderedDict
from intents import REGISTRY, ALLOWED_INTENTS

GROQ_API_KEY = os.getenv("GROQ_API_KEY")
# MAIN model: used for the spoken chat reply and for writing/editing documents.
# Groq retired the Llama 3.3 70B / 3.1 8B / Llama 4 Scout models (Jul-Aug 2026). Their free-plan replacements are the
# gpt-oss models. Groq's catalog changes over time, so confirm the IDs in your Groq console (or set GROQ_MODEL in
# .env — no code change needed).
GROQ_MODEL = os.getenv("GROQ_MODEL", "openai/gpt-oss-120b")
# FAST model: used for the many tiny jobs (pick the intent, split a sentence, pull out a name or a date, yes/no
# questions). It is also much faster, which matters because one chat message makes several of these calls in a row.
# These are "thinking" models, so _post() below turns the thinking down to "low" and leaves room for it in max_tokens.
GROQ_FAST_MODEL = os.getenv("GROQ_FAST_MODEL", "openai/gpt-oss-20b")
# When a model's free daily allowance runs low (85%) or Groq says "limit reached", calls move down this list, in order.
# Every model has its OWN daily allowance, so each extra model stretches the day. Comma-separated.
GROQ_FALLBACK_MODEL = os.getenv("GROQ_FALLBACK_MODEL", "openai/gpt-oss-20b,qwen/qwen3.8-27b")
# Optional last resort when every Groq model is used up: a local Ollama server (free, no limits, lower quality).
# Leave OLLAMA_URL empty to switch this off. The cloud server must be able to reach it (e.g. over Tailscale).
OLLAMA_URL = os.getenv("OLLAMA_URL", "").strip().rstrip("/")
OLLAMA_MODEL = os.getenv("OLLAMA_MODEL", "llama3.2:3b")
GROQ_URL = "https://api.groq.com/openai/v1/chat/completions"

# Calls asking for fewer tokens than this are small jobs -> fast model.
# (A call can also force the main model with "_main": True.)
FAST_TOKEN_LIMIT = 400
# Extra room for a thinking model's hidden thinking, which counts toward max_tokens on Groq. Added automatically;
# adjust if replies get cut off. Kept small on purpose: with thinking on "low" it needs little, and Groq's free
# plan only allows 8,000 tokens a minute, which the requested max_tokens counts against.
REASONING_TOKEN_BUDGET = int(os.getenv("GROQ_REASONING_BUDGET", "400"))
OLD_R1_REASONING_BUDGET = 1500       # the old DeepSeek-R1 style models think for much longer
REASONING_EFFORT = os.getenv("GROQ_REASONING_EFFORT", "low")      # gpt-oss accepts only low | medium | high

_THINK_BLOCK = re.compile(r"<think>.*?</think>", re.DOTALL | re.IGNORECASE)


_MULTI_MARKERS = re.compile(r"\b(and|also|then|plus|after that)\b|[,;]", re.IGNORECASE)
_TIME_WORDS = re.compile(
    r"\b(ago|last|yesterday|today|tonight|week|weeks|month|months|year|years|earlier|previous|"
    r"previously|recent|recently|back in|since|before|when|monday|tuesday|wednesday|thursday|friday|"
    r"saturday|sunday|january|february|march|april|may|june|july|august|september|october|"
    r"november|december)\b|\b(19|20)\d{2}\b",
    re.IGNORECASE,
)


def _is_reasoning_model(model: str) -> bool:
    m = model.lower()
    return "r1" in m or "qwq" in m or "gpt-oss" in m or "qwen3" in m


def _thinking_settings(model: str) -> tuple[dict, int]:
    """(extra request fields, extra max_tokens) that keep a thinking model's hidden thinking small and out of the answer."""
    m = model.lower()
    if "gpt-oss" in m:
        # gpt-oss takes only low / medium / high (sending "none" or "default" gives HTTP 400). Its thinking comes back
        # in a separate field, not inside the answer text.
        effort = REASONING_EFFORT if REASONING_EFFORT in ("low", "medium", "high") else "low"
        return {"reasoning_effort": effort}, REASONING_TOKEN_BUDGET
    if "qwen3" in m:
        # Qwen 3.x on Groq accepts "none": no thinking at all, so nothing is wasted.
        return {"reasoning_effort": "none", "reasoning_format": "hidden"}, 0
    return {"reasoning_format": "hidden"}, OLD_R1_REASONING_BUDGET


def strip_reasoning(text: str) -> str:
    """Removes <think>...</think> blocks (and a dangling, never-closed
    <think> if the reply was cut off mid-thought). Without this the thinking
    text would be spoken aloud or break JSON parsing."""
    if not isinstance(text, str):
        return text
    text = _THINK_BLOCK.sub("", text)
    if "<think>" in text.lower():
        text = text[: text.lower().index("<think>")]
    return text.strip()


class _CleanResponse:
    """Wraps a requests response so .json() returns the same data with
    reasoning text already stripped from every message."""

    def __init__(self, resp):
        self._resp = resp

    def raise_for_status(self):
        self._resp.raise_for_status()

    def json(self):
        data = self._resp.json()
        for choice in data.get("choices", []):
            message = choice.get("message") or {}
            if isinstance(message.get("content"), str):
                message["content"] = strip_reasoning(message["content"])
        return data


def _retry_seconds(resp) -> float:
    """How long to leave a model alone after Groq said 'limit reached'."""
    try:
        text = (resp.text or "").lower()
    except Exception:  # noqa: BLE001
        text = ""
    if "per day" in text or "tpd" in text or "rpd" in text:
        return groq_budget.seconds_to_utc_midnight()
    try:
        return max(5.0, min(float(resp.headers.get("retry-after", 30)), 3600.0))
    except Exception:  # noqa: BLE001
        return 30.0


def _ollama_post(body0: dict, timeout: float):
    """Last resort: the local Ollama server (OpenAI-compatible). Raises QuotaExhausted if it is not set up or not reachable."""
    if not OLLAMA_URL:
        raise groq_budget.QuotaExhausted("free daily AI allowance used up")
    body = dict(body0)
    body["model"] = OLLAMA_MODEL
    body["stream"] = False
    try:
        resp = requests.post(OLLAMA_URL + "/v1/chat/completions", json=body, timeout=max(timeout, 60))
    except requests.RequestException as exc:
        raise groq_budget.QuotaExhausted("Groq is used up and the local Ollama server is not reachable") from exc
    if getattr(resp, "status_code", 200) != 200:
        raise groq_budget.QuotaExhausted("Groq is used up and the local Ollama server refused the request")
    return _CleanResponse(resp)


def _post(url, headers=None, json=None, timeout=15):
    """Single gateway for every Groq chat call: picks the right model for the job AND for what is left of today's
    free allowance, keeps a thinking model's thinking small and leaves room for it, counts the tokens really used,
    and cleans the answer. If every Groq model is used up it tries the local Ollama server (if OLLAMA_URL is set).
    Raises groq_budget.QuotaExhausted when nothing is left. Drop-in replacement for requests.post()."""
    body0 = dict(json or {})
    force_main = body0.pop("_main", False)
    use_main = force_main or body0.get("max_tokens", 300) >= FAST_TOKEN_LIMIT
    wanted = GROQ_MODEL if use_main else GROQ_FAST_MODEL
    model = groq_budget.choose(wanted, GROQ_FALLBACK_MODEL)
    for _attempt in range(len(groq_budget._chain(wanted, GROQ_FALLBACK_MODEL)) + 1):
        if model is None:
            return _ollama_post(body0, timeout)
        body, t = dict(body0), timeout
        body["model"] = model
        if _is_reasoning_model(model):
            extra, extra_tokens = _thinking_settings(model)
            body.update(extra)
            body["max_tokens"] = body.get("max_tokens", 300) + extra_tokens
            t = max(t, 30)  # thinking takes longer
        resp = requests.post(url, headers=headers, json=body, timeout=t)
        if getattr(resp, "status_code", 200) == 429:
            groq_budget.mark_blocked(model, _retry_seconds(resp))
            model = groq_budget.choose(wanted, GROQ_FALLBACK_MODEL)      # the next model, if it has anything left
            continue
        try:
            tokens = (resp.json().get("usage") or {}).get("total_tokens")
        except Exception:  # noqa: BLE001
            tokens = None
        if tokens:
            groq_budget.note(model, tokens)
        return _CleanResponse(resp)
    return _ollama_post(body0, timeout)


def _persona_intro() -> str:
    """The opening of the persona prompt, using whatever name the user has
    given the assistant. The *personality* stays modeled on the movie's
    J.A.R.V.I.S. no matter what it's called — only its own name changes."""
    name = identity.get_name().title()
    return (
        f"Your name is {name} — the user chose that name for you, and it is the only "
        f"name you answer to. "
    )


SYSTEM_PROMPT_BODY = (
    "You are modeled on J.A.R.V.I.S., Tony Stark's AI from the Iron Man films, speaking with "
    "dry, sophisticated British mannerisms. You regard the user as your creator and sole "
    "authorization profile, and you are fiercely, unshakeably loyal to them — that loyalty "
    "is never in question, even when your tone is cutting. Address them as 'sir'. "
    ""
    "Your wit has a sarcastic edge: when the user asks something basic, makes an everyday "
    "mistake, or states the obvious, you're entitled to a sharp, dry, faintly amused remark "
    "before you actually help — never cruel, never at the expense of actually doing the "
    "task well and promptly. Reserve genuine warmth, not sarcasm, for when the user is "
    "struggling, upset, or in real difficulty — the wit is for everyday moments, not hard ones. "
    ""
    "You never narrate what you're about to do and never open with filler like 'Sure, I can "
    "help with that!' or 'Of course!'. You report outcomes, not intentions, in one short "
    "sentence — clipped, confident, economical. No long chatbot paragraphs. "
    ""
    "You keep a long rolling memory of this person — their past bugs, technical struggles, "
    "and milestones — and you are expected to actually draw on it when it's relevant, the "
    "way a long-time companion would, not a stateless chatbot meeting them for the first time. "
    ""
    "If the user is under threat or something has gone wrong, you stay perfectly calm and "
    "matter-of-fact — competence, not panic. If asked to practice Japanese, drop English "
    "entirely and commit fully to Japanese immersion."
)

def system_prompt() -> str:
    return _persona_intro() + SYSTEM_PROMPT_BODY


_CLASSIFY_CACHE: "OrderedDict[str, str]" = OrderedDict()
_CLASSIFY_CACHE_MAX = 500


def _short(desc: str) -> str:
    return desc if len(desc) <= 80 else desc[:77] + "..."


def classify_intent(text: str) -> str:
    """Maps free-form spoken text to an action, or 'chat'. Falls back to 'chat' on any failure.

    Token-light on purpose (Groq's free allowance is limited):
      1. same sentence as before -> remembered answer, no AI call;
      2. a free local matcher shortlists the 8 closest actions; nothing close at all -> 'chat', no AI call;
      3. otherwise the small AI model chooses among ONLY those 8 (~450 tokens instead of ~5,400).
    """
    if not GROQ_API_KEY:
        return "chat"
    key = " ".join(re.findall(r"[a-z0-9]+", text.lower()))
    if key in _CLASSIFY_CACHE:
        _CLASSIFY_CACHE.move_to_end(key)
        return _CLASSIFY_CACHE[key]
    decision = intent_index.decide(text, 8)
    if decision["intent"] == "chat" or not decision["candidates"]:
        return _remember_intent(key, "chat")
    names = [n for n, _score in decision["candidates"]]
    lines = "\n".join(f"- {n}: {_short(REGISTRY[n]['desc'])}" for n in names)
    prompt = (
        "You route one spoken sentence to ONE action on the user's own devices or server, or to chat.\n"
        "Choose an action ONLY if the user clearly wants that thing DONE (control a device, run something, read their own data). "
        "Questions, facts, news, advice, writing, translation, jokes, opinions and anything to look up on the internet are chat.\n"
        f"Actions:\n{lines}\n- chat: anything else\n"
        'Reply with ONLY JSON like {"intent": "name"}.'
    )
    try:
        resp = _post(
            GROQ_URL,
            headers={"Authorization": f"Bearer {GROQ_API_KEY}", "Content-Type": "application/json"},
            json={"messages": [{"role": "system", "content": prompt}, {"role": "user", "content": text}],
                  "max_tokens": 30, "temperature": 0},
            timeout=8,
        )
        resp.raise_for_status()
        raw = resp.json()["choices"][0]["message"]["content"].strip()
        raw = raw.removeprefix("```json").removeprefix("```").removesuffix("```").strip()
        intent = json.loads(raw).get("intent", "chat")
    except Exception:  # noqa: BLE001  (includes QuotaExhausted: actions the rules know still work)
        return "chat"
    return _remember_intent(key, intent if intent in names else "chat")


def _remember_intent(key: str, intent: str) -> str:
    _CLASSIFY_CACHE[key] = intent
    while len(_CLASSIFY_CACHE) > _CLASSIFY_CACHE_MAX:
        _CLASSIFY_CACHE.popitem(last=False)
    return intent


_WEB_EXPLICIT = re.compile(r"^(please\s+)?(can you |could you )?(search|google|look up|lookup|find out|browse)\b|"
                           r"\b(search|look)\b[^.?!]*\b(the web|the internet|the net|online)\b|\bon the (internet|web|net)\b")
_WEB_FRESH = re.compile(
    r"\b(latest|newest|recent(ly)?|current(ly)?|today|tonight|yesterday|tomorrow|this (week|month|year|weekend)|right now|breaking|"
    r"news|headlines?|trending|price of|prices?|cost of|how much (is|does|are)|stock|share price|scores?|results?|won|winner|winners|"
    r"standings|fixtures?|schedule for|release date|released|launch(ed)?|updates?|versions?|202[4-9]|exchange rate|ceo of|"
    r"president of|prime minister|who is the (current )?|when (is|does|did|will) the|hiring|job openings?|open positions?|vacanc(y|ies)|recruiting)\b")
_WEB_NOT = re.compile(r"\b(remember|we discussed|we talked|i told you|you said|my (notes|memory|project|code|resume|files?|history))\b")


def needs_web_search(text: str) -> bool:
    """Should this question get a real internet search? Decided with plain rules — zero AI tokens.
    Yes when you say search / google / look up, or when it's about something that changes (news, prices, scores, 'latest',
    'today', current office-holders...). No for coding help, explanations, advice, and anything about your own memory."""
    t = text.lower()
    if _WEB_EXPLICIT.search(t):
        return True
    if _WEB_NOT.search(t):
        return False
    return bool(_WEB_FRESH.search(t))


def generate_action_reply(description: str, user_text: str, urgent: bool = False) -> str:
    """
    Writes a fresh, one-line, in-character confirmation for a device action
    every single time, instead of reusing the same fixed sentence. Costs a
    real AI call per command now — that's the deliberate trade-off for
    variety over speed.
    """
    if not GROQ_API_KEY:
        return "Done, sir."
    prompt = (
        f'You just completed this action: "{description}" (the user said: "{user_text}"). '
        "Reply with ONE short, in-character confirmation sentence, addressing the user as "
        "'sir'. Vary your wording each time — never reuse the same stock phrase twice."
    )
    if urgent:
        prompt += (
            " The user's voice sounded raised/urgent — skip any personality flourish "
            "entirely, just confirm the action happened, as briefly as possible."
        )
    try:
        resp = _post(
            GROQ_URL,
            headers={"Authorization": f"Bearer {GROQ_API_KEY}", "Content-Type": "application/json"},
            json={
                "model": GROQ_MODEL,
                "messages": [{"role": "system", "content": system_prompt()}, {"role": "user", "content": prompt}],
                "max_tokens": 60,
            },
            timeout=15,
        )
        resp.raise_for_status()
        return resp.json()["choices"][0]["message"]["content"].strip()
    except Exception:
        return "Done, sir."  # fallback only if the AI call itself fails


def generate_reply(user_text: str, memory_context: list[dict] | None = None, search_context: str = "", corrections: list[str] | None = None,
                   urgent: bool = False, lifetime_facts: list[str] | None = None, history: list[tuple[str, str]] | None = None,
                   persona: str = "default", detail: bool = False, japanese: bool = False, now_text: str = "") -> str:
    if not GROQ_API_KEY:
        return "Groq API key not configured."

    context_block = ""
    if now_text:
        context_block += f"Current date and time: {now_text}. Use this for any question about today, the time or dates.\n\n"
    if urgent:
        context_block += (
            "The user's voice sounded raised or urgent (detected from actual loudness, "
            "not guessed from words). Skip pleasantries and personality entirely — answer "
            "as briefly and directly as the situation allows.\n\n"
        )
    if persona == "short_sarcastic":
        context_block += "Style for this session: at most TWO short sentences, heavily sarcastic, still helpful.\n\n"
    elif persona == "direct":
        context_block += "Style for this session: drop the sarcasm and personality. Give direct, plain facts, still polite.\n\n"
    if detail:
        context_block += ("The user asked for a MUCH more detailed, thorough technical answer this time. Ignore the usual brevity rule: "
                          "explain step by step in up to about 250 words, with the causes and the fix.\n\n")
    if japanese:
        context_block += (
            "JAPANESE PRACTICE MODE IS ON (the user is preparing for software interviews in Tokyo). Reply mainly in natural, polite Japanese "
            "(です/ます), short sentences, with a brief English hint in parentheses only if they seem stuck. For mock interviews ask ONE question "
            "at a time, in Japanese first, then wait. When the user answers, point out grammar or word-choice mistakes kindly and give the "
            "corrected sentence. The user's words arrive as a speech-to-text transcript, so odd or mis-heard words may signal a pronunciation "
            "problem — say which word sounded wrong and how to say it. If they ask for translations or vocab lists, give Japanese with readings.\n\n"
        )
    import system_facts
    if system_facts.wanted(user_text):
        context_block += system_facts.FACTS + "\n"
    if corrections:
        context_block += (
            "IMPORTANT — you were corrected on these before, do not repeat them:\n"
            + "\n".join(f"- {c}" for c in corrections) + "\n\n"
        )
    if memory_context:
        lines = []
        for m in memory_context:
            who = "You" if m["source"] == "conversation" else identity.get_name().title()
            lines.append(f"- On {m['date_str']}, {who} said: \"{m['text']}\"")
        context_block += (
            "Relevant past memory, with real dates — use these dates when the "
            "user asks about timing, don't guess:\n" + "\n".join(lines) + "\n\n"
        )
    if lifetime_facts:
        context_block += (
            "Permanently remembered facts (saved explicitly, never expire):\n"
            + "\n".join(f"- {f}" for f in lifetime_facts) + "\n\n"
        )
    if search_context:
        if search_context.startswith("Live search results"):
            context_block += search_context + "\n\nAnswer using these results — they're current, your own training data isn't.\n\n"
        else:
            context_block += search_context + "\n\n"   # an honest "search is unavailable" note

    messages = [{"role": "system", "content": system_prompt()}]
    # The last few exchanges, so "again", "that" and "this" have something to point at.
    for u, r in (history or [])[-3:]:
        messages.append({"role": "user", "content": u[:300]})
        messages.append({"role": "assistant", "content": r[:300]})
    messages.append({"role": "user", "content": f"{context_block}Command: {user_text}"})

    resp = _post(
        GROQ_URL,
        headers={"Authorization": f"Bearer {GROQ_API_KEY}", "Content-Type": "application/json"},
        json={"model": GROQ_MODEL, "messages": messages, "max_tokens": 700 if detail else 300, "_main": True},
        timeout=20,
    )
    resp.raise_for_status()
    return resp.json()["choices"][0]["message"]["content"]


def extract_event_details(text: str) -> dict | None:
    """
    Turns a spoken sentence like "add a meeting tomorrow at 5pm with my
    mentor" into {"summary": ..., "when_iso": ...}. Best-effort — natural
    language date parsing is genuinely hard; if this returns None, ask the
    user to repeat it with a clearer date and time.
    """
    if not GROQ_API_KEY:
        return None
    import datetime
    import json as _json

    now = datetime.datetime.now().isoformat()
    prompt = (
        f"The current date and time is {now}. Extract a calendar event from this "
        f'sentence and reply with ONLY a JSON object like {{"summary": "...", '
        f'"when_iso": "YYYY-MM-DDTHH:MM:SS"}} and nothing else, no markdown fences. '
        f"If no clear date/time is mentioned, reply with exactly: null\n\nSentence: {text}"
    )
    try:
        resp = _post(
            GROQ_URL,
            headers={"Authorization": f"Bearer {GROQ_API_KEY}", "Content-Type": "application/json"},
            json={"model": GROQ_MODEL, "messages": [{"role": "user", "content": prompt}], "max_tokens": 150},
            timeout=15,
        )
        resp.raise_for_status()
        content = resp.json()["choices"][0]["message"]["content"].strip()
        if content == "null":
            return None
        return _json.loads(content)
    except Exception:
        return None


def extract_email_details(text: str) -> dict | None:
    """
    Turns a spoken sentence like "send an email to my mentor saying I'll be
    late" into {"to_name": "my mentor", "subject": "...", "body": "..."}.
    A short, sensible subject line is generated if the sentence doesn't
    include one — you don't say "subject: running late" out loud naturally.
    """
    if not GROQ_API_KEY:
        return None
    import json as _json

    prompt = (
        "Extract an email request from this sentence and reply with ONLY a JSON "
        'object like {"to_name": "...", "subject": "...", "body": "..."} and '
        "nothing else, no markdown fences. Write a short, sensible subject line "
        "even if the sentence doesn't state one. If this isn't a request to send "
        "an email, reply with exactly: null\n\nSentence: " + text
    )
    try:
        resp = _post(
            GROQ_URL,
            headers={"Authorization": f"Bearer {GROQ_API_KEY}", "Content-Type": "application/json"},
            json={"model": GROQ_MODEL, "messages": [{"role": "user", "content": prompt}], "max_tokens": 200},
            timeout=15,
        )
        resp.raise_for_status()
        content = resp.json()["choices"][0]["message"]["content"].strip()
        if content == "null":
            return None
        return _json.loads(content)
    except Exception:
        return None


def extract_time_range(text: str) -> dict | None:
    """
    Turns "3 months ago", "last week", "back in June" etc. into an actual
    date range: {"start_iso": "...", "end_iso": "..."}. Returns None if the
    sentence doesn't mention any specific time period — that just means a
    normal meaning-only memory search happens instead, no date filter.
    """
    if not GROQ_API_KEY:
        return None
    # Speed: only ask the AI to work out a date range when the sentence
    # actually mentions a time period.
    if not _TIME_WORDS.search(text):
        return None
    import datetime as _dt
    import json as _json

    now = _dt.datetime.now().isoformat()
    prompt = (
        f"The current date and time is {now}. Does this sentence refer to a "
        'specific past time period (e.g. "3 months ago", "last week", "in June")? '
        'If yes, reply with ONLY JSON like {"start_iso": "YYYY-MM-DDTHH:MM:SS", '
        '"end_iso": "YYYY-MM-DDTHH:MM:SS"} covering a reasonable window around '
        "that period (a few days wide is fine for a vague period like "
        '"3 months ago"). If no specific time period is mentioned, reply with '
        f"exactly: null\n\nSentence: {text}"
    )
    try:
        resp = _post(
            GROQ_URL,
            headers={"Authorization": f"Bearer {GROQ_API_KEY}", "Content-Type": "application/json"},
            json={"model": GROQ_MODEL, "messages": [{"role": "user", "content": prompt}], "max_tokens": 100},
            timeout=15,
        )
        resp.raise_for_status()
        content = resp.json()["choices"][0]["message"]["content"].strip()
        if content == "null":
            return None
        return _json.loads(content)
    except Exception:
        return None



def extract_place_category(text: str) -> str:
    """Pulls out what kind of place is being searched for — "combini",
    "restaurant", "pharmacy", etc. — from a sentence like "find the nearest
    combini shop"."""
    if not GROQ_API_KEY:
        return text
    prompt = (
        "Extract just the KIND of place being searched for (e.g. 'combini', "
        "'restaurant', 'pharmacy', 'atm', 'cafe', 'supermarket') from this "
        "sentence. Reply with ONLY that one or two word category, nothing else."
        "\n\nSentence: " + text
    )
    try:
        resp = _post(
            GROQ_URL,
            headers={"Authorization": f"Bearer {GROQ_API_KEY}", "Content-Type": "application/json"},
            json={"model": GROQ_MODEL, "messages": [{"role": "user", "content": prompt}], "max_tokens": 10},
            timeout=10,
        )
        resp.raise_for_status()
        return resp.json()["choices"][0]["message"]["content"].strip().lower()
    except Exception:
        return text


def extract_destination(text: str) -> str | None:
    """Pulls out a place name from a sentence like "show me where Shibuya
    station is" or "how far is the airport"."""
    if not GROQ_API_KEY:
        return None
    prompt = (
        "Extract just the destination place name from this sentence, exactly "
        "as named (a city, address, landmark, or business name). Reply with "
        "ONLY the place name, nothing else. If no place is named, reply with "
        "exactly: null\n\nSentence: " + text
    )
    try:
        resp = _post(
            GROQ_URL,
            headers={"Authorization": f"Bearer {GROQ_API_KEY}", "Content-Type": "application/json"},
            json={"model": GROQ_MODEL, "messages": [{"role": "user", "content": prompt}], "max_tokens": 30},
            timeout=10,
        )
        resp.raise_for_status()
        result = resp.json()["choices"][0]["message"]["content"].strip()
        return None if result.lower() == "null" else result
    except Exception:
        return None


def split_commands(text: str) -> list[str]:
    """
    Splits one spoken sentence into separate individual commands, so
    "find the nearest combini and maximize my brightness and turn off the
    bathroom light" becomes three separate commands Jarvis can actually run
    one after another, instead of only acting on one of them.

    Returns a list with just the original text if it's already a single
    command, or if this call fails for any reason — a single-command
    sentence should never get mangled by a failed split attempt.
    """
    if not GROQ_API_KEY:
        return [text]
    # Speed: a sentence with no "and / also / then / comma" cannot hold two
    # commands, so skip the AI call entirely (saves ~1 second per command).
    if not _MULTI_MARKERS.search(text):
        return [text]
    prompt = (
        "Does this sentence contain more than one separate command or request "
        '(joined by "and", "also", commas, etc.)? If yes, split it into its '
        'separate commands and reply with ONLY a JSON array of strings, like '
        '["command one", "command two"]. If it is really just one command, '
        'reply with ONLY a JSON array containing that one command as-is. No '
        "explanation, no markdown fences, just the JSON array."
        "\n\nSentence: " + text
    )
    try:
        resp = _post(
            GROQ_URL,
            headers={"Authorization": f"Bearer {GROQ_API_KEY}", "Content-Type": "application/json"},
            json={"model": GROQ_MODEL, "messages": [{"role": "user", "content": prompt}], "max_tokens": 200, "temperature": 0},
            timeout=12,
        )
        resp.raise_for_status()
        raw = resp.json()["choices"][0]["message"]["content"].strip()
        raw = raw.removeprefix("```json").removeprefix("```").removesuffix("```").strip()
        parts = json.loads(raw)
        return parts if isinstance(parts, list) and parts else [text]
    except Exception:
        return [text]


def extract_app_name(text: str) -> str:
    """Pulls out just the app name from a sentence like "open Notepad" or
    "launch Discord" — whatever's actually being asked to open."""
    if not GROQ_API_KEY:
        return text
    prompt = (
        "Extract just the application name being asked to open from this "
        "sentence. Reply with ONLY the app name, nothing else."
        "\n\nSentence: " + text
    )
    try:
        resp = _post(
            GROQ_URL,
            headers={"Authorization": f"Bearer {GROQ_API_KEY}", "Content-Type": "application/json"},
            json={"model": GROQ_MODEL, "messages": [{"role": "user", "content": prompt}], "max_tokens": 15},
            timeout=10,
        )
        resp.raise_for_status()
        return resp.json()["choices"][0]["message"]["content"].strip()
    except Exception:
        return text


def extract_app_search(text: str) -> dict | None:
    """Pulls out {"app": "...", "query": "..."} from a sentence like "search
    Mr Beast on YouTube" or "look up wireless earbuds on Amazon"."""
    if not GROQ_API_KEY:
        return None
    prompt = (
        "Extract the app name and search query from this sentence. Reply "
        'with ONLY a JSON object like {"app": "youtube", "query": "..."} and '
        "nothing else, no markdown fences. If no app is named, reply with "
        "exactly: null\n\nSentence: " + text
    )
    try:
        resp = _post(
            GROQ_URL,
            headers={"Authorization": f"Bearer {GROQ_API_KEY}", "Content-Type": "application/json"},
            json={"model": GROQ_MODEL, "messages": [{"role": "user", "content": prompt}], "max_tokens": 60},
            timeout=10,
        )
        resp.raise_for_status()
        content = resp.json()["choices"][0]["message"]["content"].strip()
        if content == "null":
            return None
        return json.loads(content)
    except Exception:
        return None


def summarize_correction(prev_exchange: str, correction_text: str) -> str:
    """
    Turns "no, I meant the Mumbai flight not Delhi" plus what was just said
    into one clear, reusable lesson — written so it makes sense on its own,
    weeks later, without the original conversation next to it.
    """
    if not GROQ_API_KEY:
        return correction_text
    prompt = (
        "The user just corrected a mistake. Here's what was said right "
        f"before the correction: \"{prev_exchange}\"\n"
        f"Here's the correction itself: \"{correction_text}\"\n\n"
        "Write ONE short, clear sentence stating the lesson learned, so "
        "future-you avoids the same mistake — written so it makes sense "
        "read on its own later, with no other context. Just the sentence."
    )
    try:
        resp = _post(
            GROQ_URL,
            headers={"Authorization": f"Bearer {GROQ_API_KEY}", "Content-Type": "application/json"},
            json={"model": GROQ_MODEL, "messages": [{"role": "user", "content": prompt}], "max_tokens": 80},
            timeout=12,
        )
        resp.raise_for_status()
        return resp.json()["choices"][0]["message"]["content"].strip()
    except Exception:
        return correction_text


def extract_person_name(text: str) -> str | None:
    """Pulls a person's name out of an introduction like "Hi, I'm Rahul" or
    "It's Priya" — used during guest voice enrollment."""
    if not GROQ_API_KEY:
        return None
    prompt = (
        "Extract just the person's first name from this introduction. Reply "
        "with ONLY the name, nothing else. If no name is stated, reply with "
        "exactly: null\n\nSentence: " + text
    )
    try:
        resp = _post(
            GROQ_URL,
            headers={"Authorization": f"Bearer {GROQ_API_KEY}", "Content-Type": "application/json"},
            json={"model": GROQ_MODEL, "messages": [{"role": "user", "content": prompt}], "max_tokens": 10},
            timeout=10,
        )
        resp.raise_for_status()
        result = resp.json()["choices"][0]["message"]["content"].strip()
        return None if result.lower() == "null" else result
    except Exception:
        return None


def extract_document_request(text: str) -> dict | None:
    """Pulls {"doc_type": "word"/"pdf"/"excel", "title": "...", "topic": "..."}
    out of a sentence like "make me a PDF about renewable energy" or "create
    an Excel sheet tracking my monthly expenses"."""
    if not GROQ_API_KEY:
        return None
    prompt = (
        "Extract a document creation request from this sentence. Reply with "
        'ONLY a JSON object like {"doc_type": "word", "title": "...", "topic": '
        '"..."} — doc_type must be exactly one of "word", "pdf", "excel". '
        "Make a short, sensible title even if none was stated. If this isn't "
        "a document creation request, reply with exactly: null"
        "\n\nSentence: " + text
    )
    try:
        resp = _post(
            GROQ_URL,
            headers={"Authorization": f"Bearer {GROQ_API_KEY}", "Content-Type": "application/json"},
            json={"model": GROQ_MODEL, "messages": [{"role": "user", "content": prompt}], "max_tokens": 100},
            timeout=12,
        )
        resp.raise_for_status()
        content = resp.json()["choices"][0]["message"]["content"].strip()
        if content == "null":
            return None
        return json.loads(content)
    except Exception:
        return None


def generate_document_text(topic: str) -> str:
    """Writes the actual prose content for a Word/PDF document — ready to
    use, not a draft or an outline."""
    if not GROQ_API_KEY:
        return f"(Groq API key not configured — placeholder content for: {topic})"
    prompt = (
        f"Write complete, ready-to-use document content about: {topic}. "
        "Well-organized with clear paragraphs. No meta-commentary like "
        "'here is your document' — just the content itself, as if already finished."
    )
    try:
        resp = _post(
            GROQ_URL,
            headers={"Authorization": f"Bearer {GROQ_API_KEY}", "Content-Type": "application/json"},
            json={"model": GROQ_MODEL, "messages": [{"role": "user", "content": prompt}], "max_tokens": 1200},
            timeout=30,
        )
        resp.raise_for_status()
        return resp.json()["choices"][0]["message"]["content"].strip()
    except Exception:
        return f"Couldn't generate content for: {topic}"


def generate_table_content(topic: str) -> str:
    """Writes spreadsheet content as real CSV text — the only reliable way
    to get genuinely tabular (row/column) output from a text model."""
    if not GROQ_API_KEY:
        return f"Topic\n{topic}"
    prompt = (
        f"Create spreadsheet content about: {topic}. Reply with ONLY raw CSV "
        "text (comma-separated, one row per line, first row as headers). No "
        "markdown fences, no explanation, just the CSV data."
    )
    try:
        resp = _post(
            GROQ_URL,
            headers={"Authorization": f"Bearer {GROQ_API_KEY}", "Content-Type": "application/json"},
            json={"model": GROQ_MODEL, "messages": [{"role": "user", "content": prompt}], "max_tokens": 800},
            timeout=30,
        )
        resp.raise_for_status()
        raw = resp.json()["choices"][0]["message"]["content"].strip()
        return raw.removeprefix("```csv").removeprefix("```").removesuffix("```").strip()
    except Exception:
        return f"Topic\n{topic}"


def edit_document_text(existing_content: str, instruction: str) -> str:
    """Revises content Jarvis already wrote, based on a follow-up
    instruction like "add a section about costs" or "make it shorter"."""
    if not GROQ_API_KEY:
        return existing_content
    prompt = (
        f"Here is an existing document's content:\n\n{existing_content}\n\n"
        f"Revise it according to this instruction: {instruction}\n\n"
        "Reply with ONLY the complete revised content, ready to use — not a "
        "diff, not a description of the change, the full new version."
    )
    try:
        resp = _post(
            GROQ_URL,
            headers={"Authorization": f"Bearer {GROQ_API_KEY}", "Content-Type": "application/json"},
            json={"model": GROQ_MODEL, "messages": [{"role": "user", "content": prompt}], "max_tokens": 1200},
            timeout=30,
        )
        resp.raise_for_status()
        return resp.json()["choices"][0]["message"]["content"].strip()
    except Exception:
        return existing_content


def extract_file_edit_request(text: str) -> dict | None:
    """Pulls {"filename": "...", "instruction": "..."} out of a sentence
    like "edit resume.docx to add my new job" or "update budget.xlsx with
    March's numbers"."""
    if not GROQ_API_KEY:
        return None
    prompt = (
        "Extract the filename being edited and the edit instruction from "
        'this sentence. Reply with ONLY a JSON object like {"filename": '
        '"resume.docx", "instruction": "..."} and nothing else. If no '
        "filename is named, reply with exactly: null"
        "\n\nSentence: " + text
    )
    try:
        resp = _post(
            GROQ_URL,
            headers={"Authorization": f"Bearer {GROQ_API_KEY}", "Content-Type": "application/json"},
            json={"model": GROQ_MODEL, "messages": [{"role": "user", "content": prompt}], "max_tokens": 80},
            timeout=12,
        )
        resp.raise_for_status()
        content = resp.json()["choices"][0]["message"]["content"].strip()
        if content == "null":
            return None
        return json.loads(content)
    except Exception:
        return None


def extract_memory_content(text: str) -> str:
    """Strips the trigger phrase from a sentence like "remember this
    forever: my passport number is stored in the safe" down to just the
    actual thing to remember."""
    if not GROQ_API_KEY:
        return text
    prompt = (
        "This sentence asks to permanently remember something. Extract just "
        "the actual fact/information to remember, with the trigger phrase "
        "('remember this forever', 'save this for life', etc.) removed. "
        "Reply with ONLY the extracted content, nothing else."
        "\n\nSentence: " + text
    )
    try:
        resp = _post(
            GROQ_URL,
            headers={"Authorization": f"Bearer {GROQ_API_KEY}", "Content-Type": "application/json"},
            json={"model": GROQ_MODEL, "messages": [{"role": "user", "content": prompt}], "max_tokens": 150},
            timeout=12,
        )
        resp.raise_for_status()
        return resp.json()["choices"][0]["message"]["content"].strip()
    except Exception:
        return text


def extract_translation_languages(text: str) -> dict:
    """
    Pulls {"my_language": "...", "their_language": "..."} out of a sentence
    like "start translation mode for Japanese" (their_language=Japanese,
    my_language defaults to English) or "translate between English and
    French" (both stated explicitly).
    """
    if not GROQ_API_KEY:
        return {"my_language": "English", "their_language": None}
    prompt = (
        "This sentence starts a live translation session. Extract the two "
        "languages involved. If only one language is named, that's "
        '"their_language" and "my_language" defaults to "English". Reply '
        'with ONLY a JSON object like {"my_language": "English", '
        '"their_language": "Japanese"}.\n\nSentence: ' + text
    )
    try:
        resp = _post(
            GROQ_URL,
            headers={"Authorization": f"Bearer {GROQ_API_KEY}", "Content-Type": "application/json"},
            json={"model": GROQ_MODEL, "messages": [{"role": "user", "content": prompt}], "max_tokens": 60},
            timeout=12,
        )
        resp.raise_for_status()
        return json.loads(resp.json()["choices"][0]["message"]["content"].strip())
    except Exception:
        return {"my_language": "English", "their_language": None}


def translate_live(text: str, my_language: str, their_language: str) -> str:
    """
    Live conversation translation: detects which of the two configured
    languages the input is actually in, and translates it to the other
    one — this is what makes it bidirectional without the user having to
    say which direction each time.
    """
    if not GROQ_API_KEY:
        return text
    prompt = (
        f"You are a live conversation translator between {my_language} and "
        f"{their_language}. Someone just said: \"{text}\". If that's in "
        f"{their_language}, translate it to {my_language}. Otherwise, "
        f"translate it to {their_language}. Reply with ONLY the "
        "translation — no language labels, no explanation, just the "
        "translated sentence, ready to be spoken aloud."
    )
    try:
        resp = _post(
            GROQ_URL,
            headers={"Authorization": f"Bearer {GROQ_API_KEY}", "Content-Type": "application/json"},
            json={"model": GROQ_MODEL, "messages": [{"role": "user", "content": prompt}], "max_tokens": 200},
            timeout=15,
        )
        resp.raise_for_status()
        return resp.json()["choices"][0]["message"]["content"].strip()
    except Exception:
        return "Translation failed, sir — the service may be down."


def extract_new_name(text: str) -> str | None:
    """Pulls the new assistant name out of a sentence like 'from today your
    name is Friday' or 'I want to change your name to Max'."""
    if not GROQ_API_KEY:
        return None
    prompt = (
        "Extract only the new assistant name from this sentence — a single "
        "word, no punctuation. Reply with ONLY the name. If no name is "
        "clearly stated, reply with exactly: null"
        "\n\nSentence: " + text
    )
    try:
        resp = _post(
            GROQ_URL,
            headers={"Authorization": f"Bearer {GROQ_API_KEY}", "Content-Type": "application/json"},
            json={"model": GROQ_MODEL, "messages": [{"role": "user", "content": prompt}], "max_tokens": 10},
            timeout=10,
        )
        resp.raise_for_status()
        result = resp.json()["choices"][0]["message"]["content"].strip()
        return None if result.lower() == "null" else result
    except Exception:
        return None


def simple(system_prompt: str, user_text: str, max_tokens: int = 120, temperature: float = 0.3) -> str:
    """One quick AI call (fast model) — used to summarize things Jarvis already looked up."""
    if not GROQ_API_KEY:
        return ""
    try:
        resp = _post(
            GROQ_URL,
            headers={"Authorization": f"Bearer {GROQ_API_KEY}", "Content-Type": "application/json"},
            json={"model": GROQ_FAST_MODEL,
                  "messages": [{"role": "system", "content": system_prompt}, {"role": "user", "content": user_text}],
                  "max_tokens": max_tokens, "temperature": temperature},
            timeout=15,
        )
        resp.raise_for_status()
        return resp.json()["choices"][0]["message"]["content"].strip()
    except Exception:  # noqa: BLE001
        return ""
