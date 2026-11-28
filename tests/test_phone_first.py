"""When you speak on the PHONE, apps / next song / Spotify / browser default to the phone; the laptop stays the default
when you speak on the laptop; and naming a device always wins."""
import router


def _go(text, source):
    r = router.route(text, source)
    return (r.intent, r.params) if r else (None, {})


def test_open_an_app_defaults_to_the_device_you_speak_on(app_module):
    assert _go("open WhatsApp", "phone") == ("open_app_phone", {"app_name": "whatsapp"})
    assert _go("open WhatsApp", "laptop")[0] == "open_app_laptop"
    assert _go("open WhatsApp on my laptop", "phone")[0] == "open_app_laptop"      # naming a device always wins
    intent, params = _go("open Chrome on my phone", "laptop")
    assert intent == "open_app_phone" and params["app_name"] == "chrome"            # "on my phone" is not part of the app's name


def test_spotify_and_browser_follow_the_device(app_module):
    assert _go("open Spotify", "phone") == ("open_app_phone", {"app_name": "Spotify"})
    assert _go("open Spotify on my phone", "laptop") == ("open_app_phone", {"app_name": "Spotify"})   # was wrongly the laptop
    assert _go("open Spotify", "laptop")[0] == "open_spotify"
    assert _go("open Spotify on my laptop", "phone")[0] == "open_spotify"
    assert _go("open the browser", "phone") == ("open_app_phone", {"app_name": "Chrome"})
    assert _go("open the browser", "laptop")[0] == "open_browser"


def test_desktop_tools_stay_on_the_laptop_unless_the_phone_is_named(app_module):
    assert _go("open VS Code", "phone")[0] == "open_vscode"
    assert _go("open Terminal", "phone")[0] == "open_terminal"
    assert _go("open Terminal on my phone", "laptop") == ("open_app_phone", {"app_name": "terminal"})   # was wrongly the laptop
    assert _go("open VS Code on my phone", "laptop")[0] == "open_app_phone"


def test_next_and_previous_song_default_to_the_phone_when_speaking_on_it(app_module):
    assert _go("next song", "phone")[0] == "phone_media_next"
    assert _go("previous song", "phone")[0] == "phone_media_prev"
    assert _go("next song", "laptop")[0] == "media_next"
    assert _go("go back to the previous song", "laptop")[0] == "media_prev"
    assert _go("skip this track on my laptop", "phone")[0] == "media_next"


def test_screenshot_follows_the_device_you_speak_on(app_module):
    assert _go("take a screenshot", "phone")[0] == "phone_screenshot"             # speaking on the phone -> the phone's screen
    assert _go("Jarvis take screenshot", "phone")[0] == "phone_screenshot"
    assert _go("take a screenshot of my phone", "laptop")[0] == "phone_screenshot"
    assert _go("take a screenshot", "laptop")[0] == "capture_screen"              # speaking on the laptop -> the laptop's screen
    assert _go("take a screenshot of my laptop", "phone")[0] == "capture_screen"  # naming the laptop always wins
    assert _go("capture my laptop screen", "phone")[0] == "capture_screen"
    assert _go("take a screenshot and send it to my phone", "laptop")[0] == "send_latest_screenshot_to_phone"
    assert _go("show my recent screenshots", "phone")[0] == "recent_screenshots"  # these are files on the laptop


def test_the_new_phone_actions_exist_everywhere_they_are_needed(app_module):
    import os, conftest
    from intents import REGISTRY
    phone = conftest.phone_actions()
    for name in ("phone_media_next", "phone_media_prev", "phone_screenshot"):
        assert name in REGISTRY and REGISTRY[name]["room"] == "phone" and name in phone
    native = os.path.join(conftest.ROOT, "mobile-app", "android-native")
    kt = open(os.path.join(native, "JarvisExtrasModule.kt")).read()
    assert "fun mediaNext" in kt and "fun mediaPrevious" in kt
    cap = open(os.path.join(native, "ScreenCaptureModule.kt")).read()
    assert "fun screenshotScreen" in cap and '"mode", "save"' in cap
    svc = open(os.path.join(native, "ScreenCaptureService.kt")).read()
    assert "fun saveScreenshot" in svc and "Pictures/Jarvis" in svc
    ts = open(os.path.join(conftest.ROOT, "mobile-app", "src", "PhoneExtras.ts")).read()
    assert "'phone_screenshot'" in ts.split("NEEDS_UNLOCK")[1].split("]);")[0]     # needs an unlocked phone (Android's prompt)
