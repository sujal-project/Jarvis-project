"""
Maps and location — built entirely on free OpenStreetMap tools, so there's
no API key, no credit card, and no cost, ever:

- Nominatim: turns a place name into real coordinates ("geocoding")
- Overpass: finds nearby places by category (shops, restaurants, etc.)
- OSRM: works out a real route and travel time between two points

These are shared public servers meant for light, personal use — fine for
one person's assistant, not for a product with lots of users (their usage
policies ask for that, and a real User-Agent header, which is set below).
"""
import os
import requests

USER_AGENT = "JarvisPersonalAssistant/1.0 (personal project)"

# Common spoken words -> the OpenStreetMap tag that actually finds them.
# "combini"/"conbini" is included since that's the Japanese/English-Japanese
# term for a convenience store (7-Eleven, Lawson, FamilyMart, etc.).
CATEGORY_TAGS = {
    "combini": "shop=convenience", "conbini": "shop=convenience",
    "convenience store": "shop=convenience", "convenience": "shop=convenience",
    "restaurant": "amenity=restaurant", "food": "amenity=restaurant",
    "cafe": "amenity=cafe", "coffee": "amenity=cafe",
    "pharmacy": "amenity=pharmacy", "chemist": "amenity=pharmacy",
    "atm": "amenity=atm", "bank": "amenity=bank",
    "hospital": "amenity=hospital", "clinic": "amenity=clinic",
    "petrol": "amenity=fuel", "gas station": "amenity=fuel", "fuel": "amenity=fuel",
    "supermarket": "shop=supermarket", "grocery": "shop=supermarket",
    "train station": "railway=station", "station": "railway=station",
}


def geocode(place_name: str) -> dict | None:
    """Turns a place name into {lat, lon, display_name}, or None if not found."""
    try:
        resp = requests.get(
            "https://nominatim.openstreetmap.org/search",
            params={"q": place_name, "format": "json", "limit": 1},
            headers={"User-Agent": USER_AGENT},
            timeout=10,
        )
        resp.raise_for_status()
        results = resp.json()
        if not results:
            return None
        r = results[0]
        return {"lat": float(r["lat"]), "lon": float(r["lon"]), "display_name": r["display_name"]}
    except Exception:
        return None


def find_nearby(lat: float, lon: float, category_text: str, radius_m: int = 1500) -> list[dict]:
    """Finds real nearby places of a given kind, closest first."""
    tag = CATEGORY_TAGS.get(category_text.lower().strip())
    if not tag:
        # No exact match — fall back to searching the name text itself,
        # still scoped to the area so it's not a random global search.
        tag = None
    key, _, value = tag.partition("=") if tag else (None, None, None)

    if key:
        query_filter = f'["{key}"="{value}"]'
    else:
        query_filter = f'["name"~"{category_text}",i]'

    overpass_query = f"""
    [out:json][timeout:10];
    node{query_filter}(around:{radius_m},{lat},{lon});
    out body 8;
    """
    try:
        resp = requests.post(
            "https://overpass-api.de/api/interpreter",
            data={"data": overpass_query},
            headers={"User-Agent": USER_AGENT},
            timeout=15,
        )
        resp.raise_for_status()
        elements = resp.json().get("elements", [])
        places = []
        for el in elements:
            name = el.get("tags", {}).get("name", "unnamed place")
            places.append({"name": name, "lat": el["lat"], "lon": el["lon"]})
        places.sort(key=lambda p: _distance_m(lat, lon, p["lat"], p["lon"]))
        return places
    except Exception:
        return []


def get_route(from_lat: float, from_lon: float, to_lat: float, to_lon: float, mode: str = "foot") -> dict | None:
    """Real distance and travel time between two points. mode: foot/car/bike."""
    profile = {"foot": "foot", "walk": "foot", "walking": "foot",
               "car": "driving", "drive": "driving", "driving": "driving",
               "bike": "bike", "cycling": "bike"}.get(mode, "foot")
    try:
        resp = requests.get(
            f"http://router.project-osrm.org/route/v1/{profile}/{from_lon},{from_lat};{to_lon},{to_lat}",
            params={"overview": "false"},
            timeout=10,
        )
        resp.raise_for_status()
        route = resp.json()["routes"][0]
        return {"distance_km": round(route["distance"] / 1000, 2), "duration_min": round(route["duration"] / 60)}
    except Exception:
        return None


def maps_link(lat: float, lon: float) -> str:
    """A plain link that opens the point on a map in any browser."""
    return f"https://www.openstreetmap.org/?mlat={lat}&mlon={lon}#map=17/{lat}/{lon}"


def _distance_m(lat1, lon1, lat2, lon2) -> float:
    import math
    R = 6371000
    phi1, phi2 = math.radians(lat1), math.radians(lat2)
    dphi = math.radians(lat2 - lat1)
    dlambda = math.radians(lon2 - lon1)
    a = math.sin(dphi / 2) ** 2 + math.cos(phi1) * math.cos(phi2) * math.sin(dlambda / 2) ** 2
    return 2 * R * math.asin(min(1, math.sqrt(a)))
