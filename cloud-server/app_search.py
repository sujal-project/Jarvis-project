"""
Builds a real, working search URL for a named app + a query — one place
that both the laptop (opens it in a browser) and the phone (opens it via a
link, which Android will hand off to the real app automatically if it's
installed and registered for that link, same as tapping a shared link) can
use identically. No per-platform app knowledge needed anywhere else.
"""
import urllib.parse

SEARCH_TEMPLATES = {
    "youtube": "https://www.youtube.com/results?search_query={q}",
    "google": "https://www.google.com/search?q={q}",
    "amazon": "https://www.amazon.com/s?k={q}",
    "wikipedia": "https://en.wikipedia.org/w/index.php?search={q}",
    "twitter": "https://twitter.com/search?q={q}",
    "x": "https://twitter.com/search?q={q}",
    "spotify": "https://open.spotify.com/search/{q}",
    "play store": "https://play.google.com/store/search?q={q}",
    "reddit": "https://www.reddit.com/search/?q={q}",
    "github": "https://github.com/search?q={q}",
    "netflix": "https://www.netflix.com/search?q={q}",
}


def build_search_url(app_name: str, query: str) -> str:
    key = app_name.lower().strip()
    query_encoded = urllib.parse.quote(query)
    template = SEARCH_TEMPLATES.get(key)
    if template:
        return template.format(q=query_encoded)
    # App not in the known list — a plain web search combining the app and
    # the query still gets a useful result, just not inside that app itself.
    return f"https://www.google.com/search?q={urllib.parse.quote(app_name + ' ' + query)}"
