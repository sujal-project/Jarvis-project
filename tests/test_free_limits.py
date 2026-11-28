"""Staying inside Groq's free allowance: small prompts, rule-based web-search decisions, daily token tracking."""
import os
import time
import types

import requests

from eval_sets import POS, NEG


class _R:
    def __init__(self, status=200, data=None, text="", headers=None):
        self.status_code, self._d, self.text, self.headers = status, data or {}, text, headers or {}

    def json(self):
        return self._d

    def raise_for_status(self):
        if self.status_code >= 400:
            raise requests.HTTPError(str(self.status_code))


def _ok(intent, tokens=420):
    return _R(200, {"choices": [{"message": {"content": '{"intent": "%s"}' % intent}}], "usage": {"total_tokens": tokens}})


# ------------------------------------------------------------------ the local shortlist
def test_shortlist_contains_the_right_action(app_module):
    import intent_index as ix
    ix.reset()
    pos = [(t, w) for t, w in POS if w != "chat"]
    hits = sum(1 for t, w in pos if w in [n for n, _s in ix.shortlist(t, 8)])
    assert hits / len(pos) >= 0.95, f"only {hits}/{len(pos)} found in the top 8"


def test_classifier_prompt_is_small_and_only_shows_the_shortlist(app_module, real_groq):
    import groq_client as g
    g._CLASSIFY_CACHE.clear()
    seen = []

    def fake_post(url, headers=None, json=None, timeout=None):
        seen.append(json["messages"][0]["content"])
        return _ok("chat")
    real = g._post
    g._post = fake_post
    try:
        for t, w in POS[:25]:
            real_groq.classify_intent(t)
    finally:
        g._post = real
    assert seen, "the AI was never consulted"
    worst = max(len(p) for p in seen) // 4
    assert worst < 900, f"classifier prompt is ~{worst} tokens (it used to be ~5,400)"
    assert max(p.count("\n- ") for p in seen) <= 9          # 8 closest actions + "chat"


def test_ai_choice_must_come_from_the_shortlist(app_module, real_groq):
    import groq_client as g, intent_index as ix
    sentence = "could you boot up the code editor"
    top = ix.shortlist(sentence, 8)[0][0]
    real = g._post
    try:
        g._CLASSIFY_CACHE.clear(); g._post = lambda *a, **k: _ok(top)
        assert real_groq.classify_intent(sentence) == top
        g._CLASSIFY_CACHE.clear(); g._post = lambda *a, **k: _ok("shutdown_laptop")      # not in the shortlist -> refuse
        assert real_groq.classify_intent(sentence) == "chat"
    finally:
        g._post = real


def test_repeated_sentence_costs_nothing_and_unrelated_noise_skips_the_ai(app_module, real_groq):
    import groq_client as g
    calls = []
    real = g._post

    def fake(*a, **k):
        calls.append(1)
        return _ok("chat")
    g._post = fake
    try:
        g._CLASSIFY_CACHE.clear()
        real_groq.classify_intent("is anything running on docker")
        real_groq.classify_intent("is anything running on docker")
        assert len(calls) == 1                                   # second time answered from memory
        calls.clear()
        assert real_groq.classify_intent("zzzz qqqq xxxx") == "chat" and calls == []   # nothing resembles an action: no AI call
    finally:
        g._post = real


def test_running_out_of_allowance_never_breaks_commands(app_module, real_groq):
    import groq_client as g, groq_budget
    real = g._post

    def boom(*a, **k):
        raise groq_budget.QuotaExhausted("used up")
    g._post = boom
    try:
        g._CLASSIFY_CACHE.clear()
        assert real_groq.classify_intent("could you boot up the code editor") == "chat"   # rule-based commands still run elsewhere
    finally:
        g._post = real


# ------------------------------------------------------------------ web search is decided without the AI
def test_web_search_decision_uses_rules_only(app_module, real_groq):
    f = real_groq.needs_web_search
    yes = ["who won the cricket match yesterday", "latest news about isro launch", "what is the price of bitcoin today",
           "search for python 3.14 release notes", "google the best ramen in tokyo", "look up the new react version",
           "who is the ceo of google", "what's the score of the india match", "what's trending on the internet today",
           "find out when the next iphone is released", "search the web for flights to osaka"]
    no = ["tell me a joke", "explain recursion", "what is the capital of japan", "write a poem about the sea", "what did we discuss about docker",
          "remember my project plan", "translate good morning into japanese", "help me write a cover letter", "how do I cook rice"]
    wrong = [t for t in yes if not f(t)] + [t for t in no if f(t)]
    assert not wrong, wrong


def test_router_sends_explicit_searches_to_chat_with_a_forced_search(app_module):
    import router
    for t in ["Search the web for the latest patch notes", "google python 3.14 release notes", "look up the new react version online"]:
        r = router.route(t, "laptop")
        assert r.intent == "chat" and r.params.get("force_search") is True, t
    for t in ["Search YouTube for lo-fi music", "search my memory logs for databases", "search for a pharmacy near me", "google the weather in tokyo"]:
        r = router.route(t, "laptop")
        assert not (r and r.params.get("force_search")), t
    assert router.route("how much of my free AI allowance is left today", "laptop").intent == "ai_budget_status"


# ------------------------------------------------------------------ daily allowance tracking
def _fresh_budget():
    import groq_budget, settings_store
    settings_store.reset("groq_usage")
    return groq_budget


def test_switches_to_the_next_model_before_the_free_limit_ends(app_module):
    b = _fresh_budget()
    big, small, third = "openai/gpt-oss-120b", "openai/gpt-oss-20b", "qwen/qwen3.8-27b"
    assert b.choose(big, small) == big
    b.note(big, 172_000)                                      # 86% of 200,000
    assert b.choose(big, small) == small                      # moves over early so the day never ends early
    b.note(small, 196_000)                                    # second model nearly gone too (98%)
    assert b.choose(big, small) == big                        # big one still has ~14% left: use it rather than nothing
    b.note(big, 24_000)                                       # now 98% as well
    assert b.choose(big, small) is None                       # everything used up
    assert b.choose(big, [small, third]) == third             # a third model in the chain has its own allowance
    assert b.choose(big, f"{small}, {third}") == third        # the .env value is a comma-separated string
    b.mark_blocked(small, 60)
    assert b.is_blocked(small)


def test_allowance_resets_each_day(app_module):
    b = _fresh_budget()
    b.note("openai/gpt-oss-120b", 180_000)
    assert b.fraction("openai/gpt-oss-120b") > 0.85
    real = b._today
    b._today = lambda: "2099-01-01"
    try:
        assert b.used("openai/gpt-oss-120b") == 0
    finally:
        b._today = real


def test_post_counts_tokens_and_falls_back_on_limit_errors(app_module):
    import groq_client as g
    b = _fresh_budget()
    models, real = [], requests.post

    def post(url, headers=None, json=None, timeout=None):
        models.append(json["model"])
        if len(models) == 1:
            return _R(429, {}, text='{"error":{"message":"Rate limit reached ... tokens per day (TPD)"}}')
        return _R(200, {"choices": [{"message": {"content": "hi"}}], "usage": {"total_tokens": 321}})
    requests.post = post
    try:
        resp = g._post(g.GROQ_URL, headers={}, json={"messages": [], "max_tokens": 300, "_main": True})
    finally:
        requests.post = real
    second = g.GROQ_FALLBACK_MODEL.split(",")[0].strip()
    assert models == [g.GROQ_MODEL, second]                    # big model said "daily limit": retried on the next one
    assert b.is_blocked(g.GROQ_MODEL) and b.used(second) == 321
    assert resp.json()["choices"][0]["message"]["content"] == "hi"


def test_post_raises_when_every_model_refuses(app_module):
    import groq_client as g
    b = _fresh_budget()
    real = requests.post
    requests.post = lambda *a, **k: _R(429, {}, text="tokens per day")
    try:
        try:
            g._post(g.GROQ_URL, headers={}, json={"messages": [], "max_tokens": 300, "_main": True})
            raise AssertionError("should have raised")
        except b.QuotaExhausted:
            pass
    finally:
        requests.post = real


def test_chat_says_plainly_when_the_allowance_is_gone(app_module):
    app = app_module
    import groq_client, groq_budget, settings_store
    from test_commands import _install_fakes
    _install_fakes(app)
    settings_store.set("japanese_mode", False)
    groq_client.generate_reply = lambda *a, **k: (_ for _ in ()).throw(groq_budget.QuotaExhausted("x"))
    with app.app.test_request_context("/command", method="POST", json={}):
        app.g.ui = None
        reply = app._chat_reply("tell me something", "laptop")
    assert "used up today's free AI allowance" in reply and "Your device commands still work" in reply
    groq_client.generate_reply = lambda *a, **k: (_ for _ in ()).throw(ConnectionError("down"))
    with app.app.test_request_context("/command", method="POST", json={}):
        app.g.ui = None
        assert "couldn't reach my AI service" in app._chat_reply("tell me something", "laptop")


def test_allowance_command_reports_usage_in_plain_words(app_module):
    import local_handlers, groq_client
    b = _fresh_budget()
    b.note(groq_client.GROQ_MODEL, 82_000)          # 41% of 200,000
    text = local_handlers.h_ai_budget(types.SimpleNamespace(), "x", {}, "laptop")
    assert "41 percent" in text and "Web search" in text and "midnight UTC" in text


def test_free_tier_friendly_defaults(app_module):
    import groq_client as g, groq_budget
    assert g.GROQ_MODEL == "openai/gpt-oss-120b" and g.GROQ_FAST_MODEL == "openai/gpt-oss-20b"
    for m in (g.GROQ_MODEL, g.GROQ_FAST_MODEL, *[x.strip() for x in g.GROQ_FALLBACK_MODEL.split(",")]):
        assert "llama-3" not in m and "llama-4" not in m       # Groq retired those in Jul-Aug 2026
        assert m in groq_budget.DEFAULT_LIMITS                 # every model we use has a known daily allowance
    import vision
    assert "scout" not in vision.VISION_MODEL.lower()


def test_thinking_models_are_asked_to_think_little_and_get_room_for_it(app_module):
    import groq_client as g
    _fresh_budget()
    seen, real = [], requests.post

    def post(url, headers=None, json=None, timeout=None):
        seen.append(dict(json))
        return _R(200, {"choices": [{"message": {"content": "ok"}}], "usage": {"total_tokens": 50}})
    requests.post = post
    try:
        g._post(g.GROQ_URL, headers={}, json={"messages": [], "max_tokens": 10})                  # tiny job -> fast model
        g._post(g.GROQ_URL, headers={}, json={"messages": [], "max_tokens": 300, "_main": True})   # chat -> main model
    finally:
        requests.post = real
    tiny, chat = seen
    assert tiny["model"] == g.GROQ_FAST_MODEL and chat["model"] == g.GROQ_MODEL
    for body in (tiny, chat):
        assert body["reasoning_effort"] == "low"                 # gpt-oss only accepts low / medium / high — never "none"
        assert "reasoning_format" not in body                    # that field is for other models and can be rejected
        assert "_main" not in body
    assert tiny["max_tokens"] == 10 + g.REASONING_TOKEN_BUDGET   # room for the hidden thinking, or the answer comes back empty
    assert g._thinking_settings("qwen/qwen3.8-27b")[0]["reasoning_effort"] == "none"


def test_local_ollama_is_the_last_resort_only_when_configured(app_module):
    import groq_client as g, groq_budget
    b = _fresh_budget()
    for m in groq_budget.DEFAULT_LIMITS:
        b.note(m, 199_000)                                       # every Groq model used up
    calls, real, real_url = [], requests.post, g.OLLAMA_URL

    def post(url, headers=None, json=None, timeout=None):
        calls.append((url, json["model"]))
        return _R(200, {"choices": [{"message": {"content": "local hello"}}]})
    requests.post = post
    try:
        g.OLLAMA_URL = ""
        try:
            g._post(g.GROQ_URL, headers={}, json={"messages": [], "max_tokens": 300, "_main": True})
            raise AssertionError("should have raised")
        except b.QuotaExhausted:
            pass
        assert calls == []                                       # switched off: nothing was sent anywhere
        g.OLLAMA_URL = "http://127.0.0.1:11434"
        resp = g._post(g.GROQ_URL, headers={}, json={"messages": [], "max_tokens": 300, "_main": True})
    finally:
        requests.post, g.OLLAMA_URL = real, real_url
    assert calls == [("http://127.0.0.1:11434/v1/chat/completions", g.OLLAMA_MODEL)]
    assert resp.json()["choices"][0]["message"]["content"] == "local hello"


def test_vision_counts_against_the_free_allowance_and_stops_when_it_is_gone(app_module):
    import importlib
    import vision
    vision = importlib.reload(vision)        # other tests replace describe_image with a fake; we want the real one
    b = _fresh_budget()
    real, real_key = requests.post, vision.GROQ_API_KEY
    vision.GROQ_API_KEY = "k"
    sent = []

    def post(url, headers=None, json=None, timeout=None):
        sent.append(json)
        return _R(200, {"choices": [{"message": {"content": "a desk"}}], "usage": {"total_tokens": 700}})
    requests.post = post
    try:
        assert vision.describe_image("AAAA") == "a desk"
        assert b.used(vision.VISION_MODEL) == 700 and sent[0]["reasoning_effort"] == "none"
        b.note(vision.VISION_MODEL, 199_000)
        sent.clear()
        assert "used up" in vision.describe_image("AAAA") and sent == []
    finally:
        requests.post, vision.GROQ_API_KEY = real, real_key
