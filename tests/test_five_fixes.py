"""Five bugs found by the strict 1000-command test: fan speed (crash + ignored number), rain ignoring the city,
container names (a single container used to mean 'stop everything'), and folders that were opened as 'apps'."""
import os

import router


def _go(text, source="laptop"):
    r = router.route(text, source)
    return (r.intent, r.params) if r else (None, {})


def test_fan_speed_is_a_speed_command_with_the_number_kept(app_module):
    for text, pct in (("fan speed 50 percent", 50), ("fan speed 10 percent", 10), ("set the fan to 50 percent", 50),
                      ("set the fan to 80 percent", 80), ("put the fan on maximum", 100), ("turn the fan to 30%", 30)):
        intent, params = _go(text)
        assert intent == "fan_speed" and params["percent"] == pct and params["entity"].startswith("fan."), (text, intent, params)
    assert _go("turn on the fan")[0] == "fan_on" and _go("turn off the fan")[0] == "fan_off"
    assert _go("is the fan on")[0] == "home_state"


def test_dimming_something_that_is_not_a_light_asks_instead_of_crashing(app_module):
    app = app_module
    reply = app._dispatch("light_dim", "dim it to 50 percent", "laptop", params={})
    assert "Which light" in reply


def test_rain_forecast_uses_the_city_you_named(app_module):
    for text, place in (("will it rain in Tokyo", "tokyo"), ("will it rain in New York in the next 3 hours", "new york"),
                        ("is it going to rain in San Francisco tomorrow", "san francisco"), ("will it rain in Hong Kong", "hong kong")):
        intent, params = _go(text)
        assert intent == "rain_forecast" and params["place"] == place, (text, params)
    for text in ("will it rain in my current local area within the next three hours", "will it rain in the next 3 hours",
                 "will it rain today", "is it going to rain in the morning"):
        intent, params = _go(text)
        assert intent == "rain_forecast" and params["place"] == "", (text, params)       # no city named = your own area


def test_one_named_container_never_means_stop_or_start_everything(app_module):
    for name in ("web", "api", "caddy", "worker", "frontend", "backend", "jarvis-brain", "rabbitmq", "mongo", "nginx", "redis", "my-app_1"):
        assert _go(f"stop the {name} container") == ("docker_container_stop", {"name": name}), name
        assert _go(f"start the {name} container") == ("docker_container_start", {"name": name}), name
        assert _go(f"restart the {name} container") == ("docker_restart", {"name": name}), name
        assert _go(f"show logs for the {name} container") == ("docker_logs", {"name": name}), name
    assert _go("stop the container called caddy") == ("docker_container_stop", {"name": "caddy"})
    # a container with no name: ask which one — never stop/start everything and never guess the database
    assert _go("stop the container") == ("docker_container_stop", {"name": ""})
    assert _go("start the container") == ("docker_container_start", {"name": ""})
    assert _go("restart the container") == ("docker_restart", {"name": ""})
    # the real "everything" commands still work
    assert _go("stop all my docker containers")[0] == "docker_stop_all"
    assert _go("stop docker")[0] == "docker_down" and _go("start my containers")[0] == "docker_up"
    assert _go("check my docker containers")[0] == "docker_status"


def test_the_laptop_agent_asks_instead_of_guessing_a_container(app_module):
    import conftest
    src = open(os.path.join(conftest.ROOT, "laptop-agent", "laptop_extras.py")).read()
    assert "Which container do you mean, sir? Say its name" in src
    assert '"music": os.path.join(HOME, "Music")' in src and '"videos": os.path.join(HOME, "Videos")' in src


def test_pictures_music_videos_and_projects_open_as_folders_not_apps(app_module):
    for text, folder in (("open my Pictures folder", "pictures"), ("open my Music folder", "music"), ("open my Videos folder", "videos"),
                         ("open my Projects folder", "project"), ("open my Downloads folder", "downloads"),
                         ("show me my documents folder", "documents"), ("open my Desktop folder", "desktop"), ("open my pictures", "pictures")):
        assert _go(text) == ("open_folder", {"folder": folder}), text
    assert _go("open Chrome")[0] == "open_app_laptop" and _go("open Spotify")[0] == "open_spotify"      # real apps are unaffected
