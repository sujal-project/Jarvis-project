"""The last 29 failures from the strict test: each command now reaches the action it names (with its details kept)."""
import router
import integrations


def _go(text, source="laptop"):
    r = router.route(text, source)
    return (r.intent, r.params) if r else (None, {})


def test_camera_app_vs_webcam_photo(app_module):
    assert _go("open Camera on my laptop") == ("open_app_laptop", {"app_name": "camera"})
    assert _go("open the camera on my phone", "phone") == ("open_app_phone", {"app_name": "camera"})
    assert _go("take a photo with the webcam")[0] == "capture_webcam" and _go("snap a picture")[0] == "capture_webcam"


def test_email_requests_reach_the_email_action(app_module):
    for text in ("write an email to my professor", "send an email to John", "draft an email to my manager", "email my professor about the exam"):
        assert _go(text)[0] == "send_email", text
    assert _go("write me a poem")[0] == "chat" and _go("write a function that reverses a string")[0] == "chat"
    assert _go("check my email")[0] != "send_email" and _go("read my latest email")[0] != "send_email"


def test_exchange_rate_questions_with_amounts(app_module):
    for text in ("how many dollars is 100 euros", "how much is 5000 yen in rupees", "convert 5000 yen to rupees", "exchange rate between yen and rupees"):
        assert _go(text)[0] == "fx_rate", text

    class Resp:
        def __init__(self, data): self._d = data
        def json(self): return self._d
    asked = []
    real = integrations._get
    integrations._get = lambda url, *a, **k: (asked.append(url), Resp({"rates": {"USD": 1.1, "INR": 90.0, "JPY": 160.0}}))[1]
    try:
        assert integrations.fx_rate("how many dollars is 100 euros") == "100 euros is 110.00 US dollars right now, sir." \
            or "110.00" in integrations.fx_rate("how many dollars is 100 euros")
        assert asked[-1].endswith("/EUR")                                         # 100 EUROS converted INTO dollars (not the other way round)
        assert "14,400.00" in integrations.fx_rate("convert 90 euros to yen") or "14,400" in integrations.fx_rate("convert 90 euros to yen")
        assert integrations.fx_rate("exchange rate between dollars and rupees").startswith("1 ")   # no amount: rate for 1, as before
    finally:
        integrations._get = real


def test_server_disk_vs_laptop_disk(app_module):
    assert _go("how much disk is the server using")[0] == "server_disk"
    assert _go("how much storage is left on the cloud server")[0] == "server_disk"
    assert _go("how much disk space does my laptop have left")[0] == "check_disk"


def test_phone_flashlight_alarm_and_location_status(app_module):
    assert _go("Pulse my flashlight")[0] == "toggle_flashlight" and _go("turn on the flashlight")[0] == "flashlight_on"
    assert _go("flash my phone's torch")[0] == "flashlight_on"
    assert _go("Panic alarm on my phone") == ("panic_beacon", {"seconds": 60})
    assert _go("trigger an emergency alarm on my phone") == ("ring_phone", {"seconds": 60})
    assert _go("ring my phone") == ("ring_phone", {"seconds": 30}) and _go("find my phone")[0] == "ring_phone"
    assert _go("is my phone's location on")[0] == "location_status" and _go("where is my phone")[0] == "phone_where"
    assert _go("Get my phone's location")[0] == "phone_where"        # speaks the place (get_location alone only returns raw coordinates)


def test_memory_question_about_japanese_is_not_practice_mode(app_module):
    assert _go("how often did I talk about japanese")[0] == "memory_topic_count"
    assert _go("when did I last mention japanese")[0] != "japanese_mode_on"
    assert _go("practice japanese with me")[0] == "japanese_mode_on"


def test_maps_directions_translation_and_phone_health_are_not_app_names(app_module):
    assert _go("Open maps for a pharmacy") == ("open_maps_search", {"query": "pharmacy"})
    assert _go("find the nearest ATM on my phone", "phone") == ("open_maps_search", {"query": "atm"})
    assert _go("Open directions to Pune on my phone") == ("open_maps_directions", {"destination": "pune"})
    assert _go("show me directions to Tokyo Station on google maps", "phone")[0] == "open_maps_directions"
    # plain questions keep their spoken answers (the AI picks get_directions / find_nearest_place from the matcher's shortlist)
    assert _go("directions to Pune")[0] not in ("open_maps_directions", "open_app_laptop")
    assert _go("find the nearest pharmacy")[0] not in ("open_maps_search", "open_app_laptop")
    assert _go("Start translation mode")[0] == "start_translation_mode" and _go("stop translation mode")[0] == "stop_translation_mode"
    assert _go("translate this to japanese")[0] != "start_translation_mode"
    assert _go("Run a phone health check")[0] == "phone_diagnostics"
    assert _go("open Chrome")[0] == "open_app_laptop"


def test_routines_tests_and_editor(app_module):
    assert _go("run my night routine")[0] == "routine_bedtime" and _go("good night")[0] == "routine_bedtime"
    assert _go("turn on the night light")[0] == "night_light"                       # not the bedtime routine
    assert _go("run the unit tests")[0] == "run_tests" and _go("run my tests")[0] == "run_tests"
    assert _go("start the editor")[0] == "open_vscode" and _go("open VS Code")[0] == "open_vscode"
    assert _go("Run the leaving-home power cut")[0] == "leaving_home_scene"
    assert _go("run the leaving home protocol")[0] == "routine_leaving"


def test_hide_terminal_does_not_log_you_out_and_proxy_redeploy_is_not_a_status_check(app_module):
    assert _go("Hide the terminal")[0] == "ui_hide_terminal"
    assert _go("Hide the active terminal interface layer and return to my public resume display")[0] == "portal_close"
    assert _go("log me out of the portal")[0] == "portal_close" and _go("close the portal")[0] == "portal_close"
    assert _go("Redeploy the Render proxy")[0] == "redeploy_render"
    assert _go("is the render proxy up")[0] == "proxy_status"


def test_recording_length_is_kept(app_module):
    for text, secs in (("record 10 seconds from my phone microphone", 10), ("record 5 seconds from my phone microphone", 5),
                       ("record 60 seconds from my phone microphone", 60), ("record 2 minutes from my phone microphone", 120)):
        assert _go(text) == ("record_phone_audio", {"seconds": secs}), text


def test_lamps_named_by_room_and_the_plug_toggle(app_module):
    assert _go("switch the lamp in the bedroom off") == ("light_off", {"entity": "light.bedroom"})
    assert _go("turn on the lamp in the kitchen") == ("light_on", {"entity": "light.kitchen"})
    assert _go("turn on the bedroom light") == ("light_on", {"entity": "light.bedroom"})
    assert _go("Toggle the smart plug") == ("plug_toggle", {"entity": "switch.smart_plug_1"})
    assert _go("turn on the router plug")[0] == "plug_on"
