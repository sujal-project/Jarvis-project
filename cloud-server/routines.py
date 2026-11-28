"""
Saved routines — one phrase runs a chain of actions across your devices.
Each step is (intent, params). The runner calls run_step(intent, params) for
every step (in parallel where they don't depend on each other) and joins the
real results into one spoken report.
"""
from concurrent.futures import ThreadPoolExecutor

ROUTINES = {
    "routine_bedtime": {
        "title": "Bedtime security sequence",
        "steps": [("lock_laptop", {}), ("min_brightness", {}), ("get_battery", {}), ("lights_all_off", {}),
                  ("fan_off", {"entity": "fan.living_room"})],
    },
    "routine_deployment": {
        "title": "Deployment startup",
        "steps": [("server_stats", {}), ("docker_up", {}), ("open_vscode", {}), ("docker_status", {})],
        "sequential": True,   # status must come after the containers start
    },
    "routine_deep_work": {
        "title": "Deep work mode",
        "steps": [("mute_volume", {}), ("dnd_on", {}), ("open_folder", {"folder": "project"}), ("open_spotify", {}), ("media_play_pause", {})],
        "sequential": True,   # music only after Spotify is open
    },
    "routine_leaving": {
        "title": "Leaving home protocol",
        "steps": [("laptop_lock_state", {}), ("capture_webcam", {}), ("tailscale_status", {})],
    },
    "routine_wellness": {
        "title": "Ecosystem wellness check",
        "steps": [("get_battery", {}), ("check_disk", {}), ("server_stats", {}), ("neon_status", {})],
    },
    "routine_workspace": {
        "title": "Workspace ready",
        "steps": [("open_vscode", {}), ("open_terminal", {}), ("open_folder", {"folder": "project"})],
    },
}


def run(name: str, run_step) -> str:
    r = ROUTINES.get(name)
    if not r:
        return "I don't have that routine, sir."
    steps = r["steps"]
    if r.get("sequential"):
        results = [run_step(i, p) for i, p in steps]
    else:
        with ThreadPoolExecutor(max_workers=4) as pool:
            results = list(pool.map(lambda s: run_step(*s), steps))
    parts = [x.strip() for x in results if x and x.strip()]
    if not parts:
        return f"{r['title']} ran, sir, but nothing reported back."
    return f"{r['title']}: " + " ".join(p if p.endswith((".", "!", "?")) else p + "." for p in parts)
