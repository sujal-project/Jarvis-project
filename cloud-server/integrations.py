"""Outside-world lookups. All free, no key needed unless noted."""
import os
import re
import time
import datetime as dt
import requests

UA = {"User-Agent": "JarvisAssistant/1.0"}
HOME_TZ = os.getenv("TIMEZONE", "Asia/Kolkata")
GITHUB_USER = os.getenv("GITHUB_USER", "sujal-project")
PORTFOLIO_URL = os.getenv("PORTFOLIO_URL", "https://portfolio-resume-nu-nine.vercel.app/")
RENDER_PROXY_URL = os.getenv("RENDER_PROXY_URL", "")
USUAL_FROM = os.getenv("USUAL_ROUTE_FROM", "")
USUAL_TO = os.getenv("USUAL_ROUTE_TO", "")
TOMTOM_KEY = os.getenv("TOMTOM_API_KEY", "")

WMO = {0: "clear skies", 1: "mostly clear", 2: "partly cloudy", 3: "overcast", 45: "fog", 48: "freezing fog", 51: "light drizzle",
       53: "drizzle", 55: "heavy drizzle", 61: "light rain", 63: "moderate rain", 65: "heavy rain", 71: "light snow", 73: "snow",
       75: "heavy snow", 80: "rain showers", 81: "rain showers", 82: "violent rain showers", 95: "thunderstorms", 96: "thunderstorms with hail", 99: "thunderstorms with hail"}


def _get(url, **kw):
    kw.setdefault("timeout", 10)
    kw.setdefault("headers", UA)
    return requests.get(url, **kw)


def geocode(place: str) -> dict | None:
    """Open-Meteo geocoder: {name, country, lat, lon, tz}."""
    place = (place or "").strip()
    if not place:
        return None
    try:
        r = _get("https://geocoding-api.open-meteo.com/v1/search", params={"name": place, "count": 1})
        res = (r.json().get("results") or [None])[0]
        if not res:
            return None
        return {"name": res["name"], "country": res.get("country", ""), "lat": res["latitude"], "lon": res["longitude"], "tz": res.get("timezone", "UTC")}
    except Exception:  # noqa: BLE001
        return None


def world_time(place: str = "") -> str:
    from zoneinfo import ZoneInfo
    if not place:
        now = dt.datetime.now(ZoneInfo(HOME_TZ))
        return f"It's {now:%-I:%M %p} on {now:%A, %-d %B}, sir."
    g = geocode(place)
    if not g:
        return f"I couldn't find a place called {place}, sir."
    try:
        now = dt.datetime.now(ZoneInfo(g["tz"]))
    except Exception:  # noqa: BLE001
        return f"I found {g['name']} but not its time zone, sir."
    home = dt.datetime.now(ZoneInfo(HOME_TZ))
    diff = (now.utcoffset() - home.utcoffset()).total_seconds() / 3600
    rel = "the same time as you" if diff == 0 else f"{abs(diff):g} hour{'s' if abs(diff) != 1 else ''} {'ahead of' if diff > 0 else 'behind'} you"
    return f"It's {now:%-I:%M %p} on {now:%A, %-d %B} in {g['name']}, {g['country']}, sir — {rel}."


def forecast(place: str = "", hours: int = 3, lat=None, lon=None) -> tuple[str, dict]:
    """(spoken text, data) — current conditions plus the next `hours` hours of rain chance."""
    label = "your area"
    if place:
        g = geocode(place)
        if not g:
            return f"I couldn't find a place called {place}, sir.", {}
        lat, lon, label = g["lat"], g["lon"], g["name"]
    else:
        import weather
        lat, lon = lat or weather.DEFAULT_LAT, lon or weather.DEFAULT_LON
    try:
        r = _get("https://api.open-meteo.com/v1/forecast", params={
            "latitude": lat, "longitude": lon, "timezone": "auto", "forecast_days": 2,
            "current": "temperature_2m,weather_code,relative_humidity_2m,precipitation",
            "hourly": "precipitation_probability,precipitation,temperature_2m"})
        j = r.json()
        cur = j["current"]
        cond = WMO.get(cur["weather_code"], "unusual conditions")
        now_iso = cur["time"]
        times = j["hourly"]["time"]
        start = max(0, next((i for i, t in enumerate(times) if t >= now_iso[:13]), 0))
        probs = j["hourly"]["precipitation_probability"][start:start + hours]
        mm = j["hourly"]["precipitation"][start:start + hours]
        peak = max(probs) if probs else 0
        text = f"In {label}: {cur['temperature_2m']}°C and {cond}, humidity {cur['relative_humidity_2m']} percent. "
        if peak >= 60:
            text += f"Yes, rain is likely in the next {hours} hours — up to {peak} percent chance."
        elif peak >= 30:
            text += f"A shower is possible in the next {hours} hours — about {peak} percent chance."
        else:
            text += f"It should stay dry for the next {hours} hours — rain chance is {peak} percent at most."
        return text, {"place": label, "temp": cur["temperature_2m"], "condition": cond, "peak_rain": peak, "hourly_prob": probs, "hourly_mm": mm}
    except Exception:  # noqa: BLE001
        return "I couldn't reach the weather service, sir.", {}


CURRENCIES = {"rupee": "INR", "rupees": "INR", "indian": "INR", "inr": "INR", "yen": "JPY", "japanese": "JPY", "jpy": "JPY",
              "dollar": "USD", "dollars": "USD", "usd": "USD", "euro": "EUR", "euros": "EUR", "eur": "EUR", "pound": "GBP",
              "pounds": "GBP", "gbp": "GBP", "yuan": "CNY", "won": "KRW", "dirham": "AED", "franc": "CHF", "aud": "AUD"}
CUR_NAMES = {"INR": "Indian rupee", "JPY": "Japanese yen", "USD": "US dollar", "EUR": "euro", "GBP": "British pound", "CNY": "Chinese yuan",
             "KRW": "South Korean won", "AED": "UAE dirham", "CHF": "Swiss franc", "AUD": "Australian dollar"}


def fx_rate(text: str) -> str:
    """"exchange rate yen to rupees" -> 1 unit; "how many dollars is 100 euros" / "convert 5000 yen to rupees" -> that amount converted."""
    lower = text.lower()
    amount, base, quote = None, None, None
    m = re.search(r"how (?:many|much) ([a-z]+(?: [a-z]+)?) (?:is|are|in|for) (?:the )?(\d[\d,]*\.?\d*)\s*([a-z]+)", lower)
    if m and CURRENCIES.get(m.group(1).split()[-1]) and CURRENCIES.get(m.group(3)):
        quote, amount, base = CURRENCIES[m.group(1).split()[-1]], float(m.group(2).replace(",", "")), CURRENCIES[m.group(3)]
    else:
        m = re.search(r"(?:convert|change)?\s*(\d[\d,]*\.?\d*)\s*([a-z]+)\s+(?:to|into|in)\s+([a-z]+)", lower)
        if m and CURRENCIES.get(m.group(2)) and CURRENCIES.get(m.group(3)):
            amount, base, quote = float(m.group(1).replace(",", "")), CURRENCIES[m.group(2)], CURRENCIES[m.group(3)]
    if base and quote and base != quote:
        try:
            rate = _get(f"https://open.er-api.com/v6/latest/{base}").json()["rates"][quote]
            value = amount * rate
            return (f"{amount:,.10g} {CUR_NAMES.get(base, base)}{'' if amount == 1 else 's'} is {value:,.2f} "
                    f"{CUR_NAMES.get(quote, quote)}s right now, sir.")
        except Exception:  # noqa: BLE001
            return "I couldn't reach the currency service, sir."
    found = []
    for w in re.findall(r"[a-z]+", lower):
        c = CURRENCIES.get(w)
        if c and c not in found:
            found.append(c)
    base, quote = (found + ["INR", "JPY"])[:2] if len(found) >= 2 else ("INR", "JPY") if not found else (found[0], "INR" if found[0] != "INR" else "JPY")
    try:
        j = _get(f"https://open.er-api.com/v6/latest/{base}").json()
        rate = j["rates"][quote]
        return f"1 {CUR_NAMES.get(base, base)} is {rate:.4g} {CUR_NAMES.get(quote, quote)}s right now, sir." if quote != "JPY" else f"1 {CUR_NAMES.get(base, base)} is {rate:.4g} Japanese yen right now, sir."
    except Exception:  # noqa: BLE001
        return "I couldn't reach the currency service, sir."


def tech_news(n: int = 5) -> tuple[str, list[str]]:
    try:
        ids = _get("https://hacker-news.firebaseio.com/v0/topstories.json").json()[:n + 3]
        titles = []
        for i in ids:
            it = _get(f"https://hacker-news.firebaseio.com/v0/item/{i}.json").json()
            if it and it.get("title"):
                titles.append(it["title"][:90])
            if len(titles) >= n:
                break
        return "Top tech headlines: " + "; ".join(titles) + ".", titles
    except Exception:  # noqa: BLE001
        return "I couldn't reach the news service, sir.", []


def github_activity(days: int = 7) -> tuple[str, dict]:
    try:
        r = _get(f"https://api.github.com/users/{GITHUB_USER}/events/public", params={"per_page": 100})
        if r.status_code == 404:
            return f"I couldn't find the GitHub user {GITHUB_USER}, sir. Set GITHUB_USER.", {}
        ev = r.json()
        since = dt.datetime.now(dt.timezone.utc) - dt.timedelta(days=days)
        per_day, repos, total = {}, {}, 0
        for e in ev:
            if e.get("type") != "PushEvent":
                continue
            when = dt.datetime.fromisoformat(e["created_at"].replace("Z", "+00:00"))
            if when < since:
                continue
            n = len(e["payload"].get("commits", [])) or 1
            total += n
            per_day[when.date().isoformat()] = per_day.get(when.date().isoformat(), 0) + n
            repos[e["repo"]["name"].split("/")[-1]] = repos.get(e["repo"]["name"].split("/")[-1], 0) + n
        if not total:
            return f"No public commits from {GITHUB_USER} in the last {days} days, sir.", {"per_day": {}, "repos": {}}
        top = ", ".join(f"{k} ({v})" for k, v in sorted(repos.items(), key=lambda kv: -kv[1])[:3])
        return f"{total} commit{'s' if total != 1 else ''} in the last {days} days across {len(repos)} repositories. Most active: {top}.", {"per_day": per_day, "repos": repos}
    except Exception:  # noqa: BLE001
        return "I couldn't reach GitHub, sir.", {}


def _timed_get(url, tries=3):
    times, last = [], None
    for _ in range(tries):
        t0 = time.time()
        try:
            r = requests.get(url, timeout=10, headers=UA)
            times.append((time.time() - t0) * 1000)
            last = r.status_code
        except Exception:  # noqa: BLE001
            pass
    return times, last


def portfolio_latency() -> str:
    times, code = _timed_get(PORTFOLIO_URL)
    if not times:
        return "Your portfolio website isn't responding, sir."
    avg, worst = sum(times) / len(times), max(times)
    verdict = "no anomalies" if worst < 1500 and (code or 0) < 400 else "it looks slow or erroring"
    return f"Portfolio answered {len(times)} of 3 times, averaging {avg:.0f} milliseconds (worst {worst:.0f}), status {code}: {verdict}."


def proxy_status() -> str:
    if not RENDER_PROXY_URL:
        return "The Render proxy address isn't set on the server, sir. Add RENDER_PROXY_URL to the environment."
    times, code = _timed_get(RENDER_PROXY_URL.rstrip("/") + "/healthz")
    if not times:
        return "The Render proxy isn't answering, sir — it may be asleep on the free plan."
    return f"The Render proxy is up, answering in about {sum(times) / len(times):.0f} milliseconds (status {code}), sir."


def ip_exposure() -> str:
    try:
        ip = _get("https://api.ipify.org").text.strip()
    except Exception:  # noqa: BLE001
        return "I couldn't check the server's public address, sir."
    return (f"The server's public address is reachable on the internet, sir. The Render proxy hides it from website visitors, "
            f"but your phone and laptop connect to it directly, and the domain points at it — so it isn't untrackable. "
            f"Only ports 80 and 443 should be open, and every request needs your secret.")


def traffic() -> str:
    import maps
    if not (USUAL_FROM and USUAL_TO):
        return "Tell me your usual route first, sir — set USUAL_ROUTE_FROM and USUAL_ROUTE_TO on the server."
    a, b = geocode(USUAL_FROM) or maps.geocode(USUAL_FROM), geocode(USUAL_TO) or maps.geocode(USUAL_TO)
    if not a or not b:
        return "I couldn't locate one end of your usual route, sir."
    a_lat, a_lon = (a["lat"], a["lon"]) if isinstance(a, dict) and "lat" in a else (a[0], a[1])
    b_lat, b_lon = (b["lat"], b["lon"]) if isinstance(b, dict) and "lat" in b else (b[0], b[1])
    if TOMTOM_KEY:
        try:
            j = _get(f"https://api.tomtom.com/routing/1/calculateRoute/{a_lat},{a_lon}:{b_lat},{b_lon}/json",
                     params={"key": TOMTOM_KEY, "traffic": "true"}).json()
            s = j["routes"][0]["summary"]
            return f"Your usual route takes about {s['travelTimeInSeconds'] // 60} minutes right now, with {s.get('trafficDelayInSeconds', 0) // 60} minutes of traffic delay, sir."
        except Exception:  # noqa: BLE001
            pass
    try:
        j = _get(f"https://router.project-osrm.org/route/v1/driving/{a_lon},{a_lat};{b_lon},{b_lat}", params={"overview": "false"}).json()
        mins = j["routes"][0]["duration"] / 60
        return f"Your usual route is about {mins:.0f} minutes without traffic, sir. I can't see live traffic unless you add a TomTom key (TOMTOM_API_KEY)."
    except Exception:  # noqa: BLE001
        return "I couldn't work out the route, sir."


def reverse_geocode(lat: float, lon: float) -> str:
    try:
        j = _get("https://nominatim.openstreetmap.org/reverse", params={"lat": lat, "lon": lon, "format": "json", "zoom": 16}).json()
        return j.get("display_name", "")[:140]
    except Exception:  # noqa: BLE001
        return ""
