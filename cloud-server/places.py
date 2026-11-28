"""
Real map features — finding your location, finding nearby places, and
getting routes/directions — all using free, keyless OpenStreetMap services
(Nominatim for search, Overpass for nearby places, OSRM for routes)
instead of Google Maps, to keep this at zero cost as asked.

Honest trade-off: these are free public community servers, not paid
infrastructure. They're rate-limited (fine for one person's personal use,
not for heavy traffic) and place data (small local shops especially) can be
thinner than Google's in some areas. If that ever becomes a real problem,
Google Places has a generous free monthly credit, but it needs a card on
file — which is why I didn't default to it.
"""
import math
import requests

HEADERS = {"User-Agent": "JarvisPersonalAssistant/1.0 (personal hobby project)"}

CATEGORY_TAGS = {
    "convenience store": "shop=convenience",
    "combini": "shop=convenience",
    "supermarket": "shop=supermarket",
    "grocery": "shop=supermarket",
    "restaurant": "amenity=restaurant",
    "cafe": "amenity=cafe",
    "coffee": "amenity=cafe",
    "gas station": "amenity=fuel",
    "petrol station": "amenity=fuel",
    "pharmacy": "amenity=pharmacy",
    "chemist": "amenity=pharmacy",
    "atm": "amenity=atm",
    "bank": "amenity=bank",
    "hospital": "amenity=hospital",
    "train station": "railway=station",
}


def geocode(place: str):
    """Turns a place name/address into (lat, lon, display_name), or None."""
    try:
        resp = requests.get(
            "https://nominatim.openstreetmap.org/search",
            params={"q": place, "format": "json", "limit": 1},
            headers=HEADERS,
            timeout=10,
        )
        resp.raise_for_status()
        results = resp.json()
        if not results:
            return None
        r = results[0]
        return float(r["lat"]), float(r["lon"]), r["display_name"]
    except Exception:
        return None


def find_nearby(lat: float, lon: float, category: str, radius_m: int = 1500) -> list[dict]:
    """Nearest-first list of real places matching category, using live OSM data."""
    tag = CATEGORY_TAGS.get(category.lower().strip(), "shop=convenience")
    key, value = tag.split("=")
    query = f"""
    [out:json][timeout:10];
    node["{key}"="{value}"](around:{radius_m},{lat},{lon});
    out body 15;
    """
    try:
        resp = requests.post("https://overpass-api.de/api/interpreter", data=query, timeout=15)
        resp.raise_for_status()
        elements = resp.json().get("elements", [])
        results = []
        for el in elements:
            name = el.get("tags", {}).get("name", "Unnamed")
            dist = _haversine_m(lat, lon, el["lat"], el["lon"])
            results.append({"name": name, "lat": el["lat"], "lon": el["lon"], "distance_m": dist})
        results.sort(key=lambda r: r["distance_m"])
        return results[:5]
    except Exception:
        return []


def get_route(lat1: float, lon1: float, lat2: float, lon2: float) -> dict | None:
    """{"distance_km": .., "duration_min": ..} via the free OSRM demo server."""
    try:
        url = f"https://router.project-osrm.org/route/v1/driving/{lon1},{lat1};{lon2},{lat2}"
        resp = requests.get(url, params={"overview": "false"}, timeout=15)
        resp.raise_for_status()
        route = resp.json()["routes"][0]
        return {"distance_km": route["distance"] / 1000, "duration_min": route["duration"] / 60}
    except Exception:
        return None


def map_link(lat: float, lon: float) -> str:
    """A real, clickable map link — pushed to the phone to open in a browser."""
    return f"https://www.openstreetmap.org/?mlat={lat}&mlon={lon}#map=17/{lat}/{lon}"


def _haversine_m(lat1: float, lon1: float, lat2: float, lon2: float) -> float:
    R = 6371000
    p1, p2 = math.radians(lat1), math.radians(lat2)
    dp = math.radians(lat2 - lat1)
    dl = math.radians(lon2 - lon1)
    a = math.sin(dp / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(dl / 2) ** 2
    return R * 2 * math.asin(math.sqrt(a))
