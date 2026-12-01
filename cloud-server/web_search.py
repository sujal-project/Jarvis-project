"""
Real internet search — Tavily (https://tavily.com).

FREE: the free plan gives 1,000 credits a month with no credit card, and a basic search costs 1 credit.
Without any key at all Tavily also offers a free, rate-limited "keyless" mode, so search works out of the box;
put your free key in TAVILY_API_KEY (sign up at app.tavily.com) for the full 1,000 a month.

To make sure you can never be charged:
  * we always ask for a "basic" search (1 credit) and switch Tavily's auto-upgrade off;
  * we stop ourselves at TAVILY_MONTHLY_CAP (default 900) searches a month;
  * never turn on "pay as you go" in your Tavily account.
When search isn't possible Jarvis says so instead of quietly answering from old knowledge.
"""
import os
import time
import datetime

import requests

import settings_store

TAVILY_API_KEY = os.getenv("TAVILY_API_KEY", "").strip()
SEARCH_URL = "https://api.tavily.com/search"
MONTHLY_CAP = int(os.getenv("TAVILY_MONTHLY_CAP", "900"))

_blocked_until = 0.0     # after a "limit reached" answer, don't hammer the service for a while


def _month() -> str:
    return datetime.date.today().strftime("%Y-%m")


def usage() -> tuple[int, int]:
    """(searches used this month with your key, the cap we stop at)."""
    rec = settings_store.get("search_usage", None)
    if isinstance(rec, dict) and rec.get("month") == _month():
        return int(rec.get("count", 0)), MONTHLY_CAP
    return 0, MONTHLY_CAP


def _bump():
    used, _ = usage()
    settings_store.set("search_usage", {"month": _month(), "count": used + 1})


def search_ex(query: str, count: int = 5) -> tuple[list[dict], str]:
    """-> (results, status). status: ok | none | limit | bad_key | unavailable."""
    global _blocked_until
    if time.time() < _blocked_until:
        return [], "limit"
    headers = {"Content-Type": "application/json"}
    keyed = bool(TAVILY_API_KEY)
    if keyed:
        used, cap = usage()
        if used >= cap:
            return [], "limit"
        headers["Authorization"] = f"Bearer {TAVILY_API_KEY}"
    else:
        headers["X-Tavily-Access-Mode"] = "keyless"          # free, no account, rate-limited
    body = {"query": query[:400], "search_depth": "basic", "max_results": count,
            "include_answer": False, "auto_parameters": False}   # explicit => always the 1-credit search
    try:
        resp = requests.post(SEARCH_URL, headers=headers, json=body, timeout=12)
    except requests.RequestException:
        return [], "unavailable"
    if resp.status_code in (429, 432, 433):
        _blocked_until = time.time() + 600
        return [], "limit"
    if resp.status_code == 401:
        return [], "bad_key"
    if resp.status_code != 200:
        return [], "unavailable"
    if keyed:
        _bump()
    try:
        results = resp.json().get("results", [])
    except ValueError:
        return [], "unavailable"
    out = [{"title": r.get("title", ""), "snippet": (r.get("content") or "")[:300], "url": r.get("url", "")} for r in results]
    return out, ("ok" if out else "none")


def search(query: str, count: int = 5) -> list[dict]:
    """Just the results — empty if search isn't possible right now."""
    return search_ex(query, count)[0]


def format_for_prompt(results: list[dict]) -> str:
    """Turns results into a short text block the AI answers from — this is what lets Jarvis know
    current things instead of guessing from old training data."""
    if not results:
        return ""
    lines = [f"- {r['title']}: {r['snippet']} ({r['url']})" for r in results]
    return "Live search results:\n" + "\n".join(lines)


_UNAVAILABLE = {
    "limit": "Live web search is NOT available right now because the free search allowance is used up. If the question needs current "
             "information, say plainly that you can't check it at the moment — do not guess.",
    "unavailable": "Live web search is NOT available right now (offline or the service is down). If the question needs current "
                   "information, say plainly that you can't check it at the moment — do not guess.",
    "bad_key": "Live web search is NOT available: the Tavily key in the settings is invalid. If the question needs current information, "
               "say you can't check it and that the search key needs fixing.",
    "none": "Live web search ran but found nothing useful for this question. If the answer depends on current events or recent facts "
            "(who holds an office now, prices, scores, news), say plainly that you couldn't find it — do not guess from memory, your "
            "training data is out of date. A question that does not depend on anything recent can be answered normally.",
}


def context_for(query: str) -> str:
    """What to put in front of the AI for this question: the results, or an honest note that search is down."""
    results, status = search_ex(query)
    print(f"web search: status={status} results={len(results or [])}", flush=True)   # numbers only: shows WHY an answer was or wasn't grounded
    if results:
        return format_for_prompt(results)
    return _UNAVAILABLE.get(status, "")
