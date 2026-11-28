"""
REST wrapper around a local Home Assistant hub. Extend ENTITY_MAP with your
own real entity IDs once you've set up Home Assistant — these are placeholders.
"""
import os
import re
import requests

HUB_URL = os.getenv("SMART_HOME_HUB_URL")
HUB_TOKEN = os.getenv("SMART_HOME_HUB_TOKEN")

# Spoken-friendly names -> your real Home Assistant entity IDs.
# Each entry is (regex, entity_id). Regexes are matched as WHOLE WORDS, so
# "ac" can no longer match inside "backup", "practice" or "track" (the old
# plain substring test did, and could switch the air conditioning on for
# unrelated commands). Replace the entity IDs with your own.
ENTITY_ALIASES = [
    (r"bed ?room (smart )?lights?", "light.bedroom"),
    (r"living ?room (smart )?lights?", "light.living_room"),
    (r"(desk|studio|workspace|work ?space|table) (lamp|lights?)|desk lamp lamp|my desk lamp", "light.desk_studio"),
    (r"bath ?room (smart )?lights?", "light.bathroom"),
    (r"kitchen (smart )?lights?", "light.kitchen"),
    (r"(hall ?way|entry|entrance|passage|walk ?way|entry passage)( passage| walkway)? (smart )?lights?|walkway lights?", "light.hallway"),
    (r"garage lights?", "light.garage"),
    (r"perimeter lights?", "light.perimeter"),
    (r"(main room |living room |cooling |ceiling |the )?fans?( system)?", "fan.living_room"),
    (r"\bac\b|air ?condition(er|ing)", "climate.bedroom_ac"),
    (r"(secondary )?(computer )?monitor (plug|switch|socket)|monitor plug", "switch.monitor_plug"),
    (r"charging station|charger (plug|relay|switch)", "switch.charging_station"),
    (r"(workspace |work space )?router (plug|switch|socket)|plug.*\brouter\b|smart plug.*router", "switch.router_plug"),
    (r"(home )?(testing )?lab (equipment|power|plug|switch)|testing lab", "switch.lab_equipment"),
    (r"media console|media (center|centre)|tv (plug|switch)", "switch.media_console"),
    (r"master (power )?(system )?relay|master switch|master power", "switch.master_relay"),
    (r"smart plug|smart switch|plug\b", "switch.smart_plug_1"),
]
# "the lamp in the bedroom", "the light in the kitchen" (the room AFTER the word) — same devices as the rows above.
_ROOMS_AFTER = [(r"bed ?room", "light.bedroom"), (r"living ?room", "light.living_room"), (r"bath ?room", "light.bathroom"), (r"kitchen", "light.kitchen"),
                (r"(hall ?way|entrance|passage)", "light.hallway"), (r"garage", "light.garage"), (r"(studio|workspace|study|office)", "light.desk_studio")]
ENTITY_ALIASES = ENTITY_ALIASES[:-9] + [(rf"(smart )?(lamp|lights?)\s+(in|of|at|inside)\s+(the |my )?{room}", eid) for room, eid in _ROOMS_AFTER] + ENTITY_ALIASES[-9:]
_COMPILED = [(re.compile(rf"\b(?:{pat})\b" if not pat.startswith("\\b") else pat), eid) for pat, eid in ENTITY_ALIASES]

# Kept for older code that reads ENTITY_MAP.values()
ENTITY_MAP = {}
for _pat, _eid in ENTITY_ALIASES:
    ENTITY_MAP.setdefault(_eid, _eid)
ENTITY_MAP = {eid: eid for eid in ENTITY_MAP}

SENSOR_MAP = {
    "temperature": "sensor.home_temperature",
    "door": "binary_sensor.lab_door",
    "uptime": "sensor.home_assistant_uptime",
}


def _call_service(domain: str, service: str, entity_id: str, extra: dict | None = None) -> bool:
    if not HUB_URL or not HUB_TOKEN:
        return False
    payload = {"entity_id": entity_id, **(extra or {})}
    try:
        resp = requests.post(
            f"{HUB_URL}/api/services/{domain}/{service}",
            headers={"Authorization": f"Bearer {HUB_TOKEN}", "Content-Type": "application/json"},
            json=payload,
            timeout=5,
        )
        return resp.ok
    except requests.RequestException:
        return False


def match_entity(spoken_text: str) -> str | None:
    """First device named in the sentence (whole-word match), else None."""
    lower = spoken_text.lower()
    for rx, entity_id in _COMPILED:
        if rx.search(lower):
            return entity_id
    return None


# Old name, same behaviour (now whole-word, so no more "ac" inside "backup").
resolve_entity = match_entity


def toggle(entity_id: str, turn_on: bool) -> bool:
    domain = entity_id.split(".")[0]
    service = "turn_on" if turn_on else "turn_off"
    return _call_service(domain, service, entity_id)


def dim(entity_id: str, percent: int) -> bool:
    brightness_pct = max(0, min(100, percent))
    return _call_service("light", "turn_on", entity_id, {"brightness_pct": brightness_pct})


def read_sensor(spoken_text: str):
    if not HUB_URL or not HUB_TOKEN:
        return None
    lower = spoken_text.lower()
    entity_id = next((eid for name, eid in SENSOR_MAP.items() if name in lower), None)
    if not entity_id:
        return None
    try:
        resp = requests.get(
            f"{HUB_URL}/api/states/{entity_id}",
            headers={"Authorization": f"Bearer {HUB_TOKEN}"},
            timeout=5,
        )
        return resp.json().get("state") if resp.ok else None
    except requests.RequestException:
        return None


def leaving_home_scene() -> bool:
    """Turns off every mapped light/fan/plug in one go."""
    ok = True
    for entity_id in ENTITY_MAP.values():
        if entity_id.startswith(("light.", "fan.", "switch.")):
            ok = toggle(entity_id, False) and ok
    return ok


def get_state(entity_id: str) -> str | None:
    if not HUB_URL or not HUB_TOKEN:
        return None
    try:
        resp = requests.get(f"{HUB_URL}/api/states/{entity_id}",
                            headers={"Authorization": f"Bearer {HUB_TOKEN}"}, timeout=5)
        return resp.json().get("state") if resp.ok else None
    except requests.RequestException:
        return None


def hub_online() -> bool:
    if not HUB_URL or not HUB_TOKEN:
        return False
    try:
        return requests.get(f"{HUB_URL}/api/", headers={"Authorization": f"Bearer {HUB_TOKEN}"}, timeout=5).ok
    except requests.RequestException:
        return False


def entities(domain_prefixes=("light.", "fan.", "switch.", "climate.")) -> list[str]:
    return [e for e in ENTITY_MAP.values() if e.startswith(domain_prefixes)]


def pretty(entity_id: str) -> str:
    domain, name = entity_id.split(".", 1)
    name = name.replace("_", " ")
    if domain in ("light", "fan") and not name.endswith(domain):
        name += f" {domain}"        # "living room light" vs "living room fan"
    return name


def states_summary(domain_prefixes=("light.", "fan.", "switch.", "climate.")) -> list[tuple[str, str | None]]:
    return [(pretty(e), get_state(e)) for e in entities(domain_prefixes)]


def all_off(domain_prefixes) -> bool:
    ok = True
    for e in entities(domain_prefixes):
        ok = toggle(e, False) and ok
    return ok


def all_on(domain_prefixes) -> bool:
    ok = True
    for e in entities(domain_prefixes):
        ok = toggle(e, True) and ok
    return ok


def fan_speed(entity_id: str, percent: int) -> bool:
    return _call_service("fan", "set_percentage", entity_id, {"percentage": max(0, min(100, percent))})


def configured() -> bool:
    return bool(HUB_URL and HUB_TOKEN)
