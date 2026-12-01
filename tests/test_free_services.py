"""Free web search (Tavily) and free domain (DuckDNS): behaviour and the rules that keep them free."""
import os
import tempfile
import types

import requests


class _Resp:
    def __init__(self, status=200, data=None):
        self.status_code, self._data, self.text = status, data or {}, "OK"

    def json(self):
        return self._data


def _fresh_search(monkey_post):
    import web_search, settings_store
    settings_store._FILE = os.path.join(tempfile.mkdtemp(), "s.json")
    web_search._blocked_until = 0.0
    web_search.TAVILY_API_KEY = ""
    web_search.MONTHLY_CAP = 900
    web_search.requests.post = monkey_post
    return web_search


def test_search_works_without_a_key_using_keyless_mode(app_module):
    seen = {}

    def post(url, headers=None, json=None, timeout=None):
        seen.update(url=url, headers=headers, body=json)
        return _Resp(200, {"results": [{"title": "T", "content": "C" * 500, "url": "https://x"}]})
    real = requests.post
    try:
        ws = _fresh_search(post)
        out = ws.search_ex("python release")[0]     # (earlier tests stub ws.search, so call search_ex)
        assert out == [{"title": "T", "snippet": "C" * 300, "url": "https://x"}]
        assert seen["url"] == "https://api.tavily.com/search"
        assert seen["headers"]["X-Tavily-Access-Mode"] == "keyless" and "Authorization" not in seen["headers"]
        # the rules that keep it at 1 credit per search:
        assert seen["body"]["search_depth"] == "basic" and seen["body"]["auto_parameters"] is False
    finally:
        requests.post = real


def test_search_with_free_key_counts_usage_and_stops_at_the_cap(app_module):
    calls = []

    def post(url, headers=None, json=None, timeout=None):
        calls.append(headers)
        return _Resp(200, {"results": [{"title": "T", "content": "c", "url": "u"}]})
    real = requests.post
    try:
        ws = _fresh_search(post)
        ws.TAVILY_API_KEY, ws.MONTHLY_CAP = "tvly-secret", 2
        assert ws.search_ex("a")[1] == "ok" and ws.search_ex("b")[1] == "ok"
        assert calls[0]["Authorization"] == "Bearer tvly-secret"
        assert ws.usage() == (2, 2)
        n = len(calls)
        assert ws.search_ex("c") == ([], "limit")                 # stops BEFORE the free allowance runs out
        assert len(calls) == n                                    # ...and makes no request at all
    finally:
        requests.post = real


def test_limit_errors_back_off_and_bad_key_is_reported(app_module):
    seq = [_Resp(432)]
    calls = []

    def post(*a, **k):
        calls.append(1)
        return seq[0]
    real = requests.post
    try:
        ws = _fresh_search(post)
        assert ws.search_ex("a") == ([], "limit")
        assert ws.search_ex("b") == ([], "limit") and len(calls) == 1    # backs off instead of hammering
        ws._blocked_until = 0.0
        seq[0] = _Resp(401)
        assert ws.search_ex("c") == ([], "bad_key")
        seq[0] = _Resp(500)
        assert ws.search_ex("d") == ([], "unavailable")
    finally:
        requests.post = real


def test_network_failure_gives_an_honest_note_not_a_silent_guess(app_module):
    def post(*a, **k):
        raise requests.ConnectionError("boom")
    real = requests.post
    try:
        ws = _fresh_search(post)
        note = ws.context_for("what's the news")
        assert "NOT available" in note and "do not guess" in note
        ws.requests.post = lambda *a, **k: _Resp(200, {"results": []})
        none_note = ws.context_for("zzz")                      # searched fine, found nothing: not an outage ...
        assert "NOT available" not in none_note                # ... so it is NOT reported as one
        assert "found nothing useful" in none_note and "can be answered normally" in none_note   # but recent-facts questions are not guessed
    finally:
        requests.post = real


def test_chat_tells_the_ai_when_search_is_down(app_module):
    app = app_module
    import groq_client, web_search, settings_store
    from test_commands import _install_fakes
    _install_fakes(app)
    settings_store.set("japanese_mode", False)       # an earlier test may have switched Japanese practice on
    got = {}
    real_search_ex = web_search.search_ex
    groq_client.needs_web_search = lambda t: True
    groq_client.generate_reply = lambda text, **k: got.update(k) or "[reply]"
    web_search.search_ex = lambda q, count=5: ([], "limit")
    try:
        with app.app.test_request_context("/command", method="POST", json={}):
            app.g.ui = None
            app._chat_reply("what's the latest python version", "laptop")
    finally:
        web_search.search_ex = real_search_ex
    assert "NOT available" in got["search_context"]


# ------------------------------------------------------------------ DuckDNS
def test_duckdns_updates_and_never_leaks_the_token(app_module):
    import duckdns
    duckdns.DOMAIN, duckdns.TOKEN = "myjarvis.duckdns.org", "tok-123-SECRET"
    assert duckdns.subdomain() == "myjarvis"
    sent = {}
    real = requests.get

    def ok(url, params=None, timeout=None):
        sent.update(url=url, params=params)
        return types.SimpleNamespace(text="OK")
    try:
        requests.get = ok
        assert duckdns.update_once() is True
        assert sent["url"] == "https://www.duckdns.org/update"
        assert sent["params"] == {"domains": "myjarvis", "token": "tok-123-SECRET", "ip": ""}   # empty ip = "use my address"
        requests.get = lambda *a, **k: types.SimpleNamespace(text="KO")
        assert duckdns.update_once() is False and "refused" in duckdns.last["message"]

        def boom(*a, **k):
            raise requests.ConnectionError("HTTPSConnectionPool url=/update?domains=myjarvis&token=tok-123-SECRET")
        requests.get = boom
        assert duckdns.update_once() is False
        assert "tok-123-SECRET" not in duckdns.last["message"]          # only the error type is kept
    finally:
        requests.get = real
        duckdns.DOMAIN = duckdns.TOKEN = ""


def test_duckdns_does_nothing_unless_configured(app_module):
    import duckdns
    duckdns.DOMAIN = duckdns.TOKEN = ""
    assert duckdns.start() is None and duckdns.update_once() is False
