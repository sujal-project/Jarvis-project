"""
Shared intent registry. Every voice command Jarvis can act on is declared
here once: what it's called, where it executes (laptop / phone / local to
the brain server), and a one-line description used to build the classifier
prompt. Add a new command by adding one entry here plus its handler.
"""

# room: "laptop" | "phone" | "local" (handled directly in app.py) | "smart_home"
REGISTRY = {
    # --- Laptop workstation automation ---
    "open_vscode":     {"room": "laptop", "desc": "Open VS Code / launch development environment"},
    "close_editors":   {"room": "laptop", "desc": "Close all open editor windows"},
    "open_terminal":   {"room": "laptop", "desc": "Launch a terminal instance"},
    "docker_up":       {"room": "laptop", "desc": "Start / spin up Docker containers"},
    "docker_down":     {"room": "laptop", "desc": "Stop / shut down Docker containers"},
    "docker_status":   {"room": "laptop", "desc": "Check running Docker container status"},
    "run_tests":       {"room": "laptop", "desc": "Run the project's test suite"},
    "run_build":       {"room": "laptop", "desc": "Run the project's compilation/build pipeline"},
    "type_text":       {"room": "laptop", "desc": "Simulate keyboard input, typing out a specific phrase on the laptop"},
    "mouse_control":   {"room": "laptop", "desc": "Simulate mouse actions on the laptop (click, double click, right click, move to a screen corner/center)"},
    "ping_check":      {"room": "laptop", "desc": "Check network latency/ping to the cloud brain server"},
    "git_log":         {"room": "laptop", "desc": "Show latest git commit log"},
    "git_push":        {"room": "laptop", "desc": "Push current branch to GitHub"},
    "open_browser":    {"room": "laptop", "desc": "Open a standard browser window"},
    "clear_temp":      {"room": "laptop", "desc": "Clear temp files / cache / recycle bin on the laptop"},
    "check_memory":    {"room": "laptop", "desc": "Report laptop RAM utilization"},
    "check_disk":      {"room": "laptop", "desc": "Report laptop disk space"},
    "laptop_location": {"room": "laptop", "desc": "Get the LAPTOP's location (Windows Location if it is on, else a rough estimate from its internet connection)"},
    "laptop_battery":  {"room": "laptop", "desc": "Report the LAPTOP's battery percentage and whether it is charging"},
    "reboot_laptop":   {"room": "laptop", "desc": "Reboot the laptop"},
    "sleep_agent":     {"room": "laptop", "desc": "Put the laptop to sleep"},
    "text_to_file":    {"room": "laptop", "desc": "Save spoken/typed text into a .txt file on the laptop"},
    "open_spotify":    {"room": "laptop", "desc": "Open Spotify"},
    "capture_webcam":  {"room": "laptop", "desc": "Take a photo with the laptop webcam"},
    "capture_screen":  {"room": "laptop", "desc": "Take a screenshot of the laptop screen"},
    "secure_perimeter": {"room": "laptop", "desc": "Take a webcam photo of the room and send it to the phone"},
    "backup_workspace": {"room": "laptop", "desc": "Zip and back up the project workspace directory"},
    "list_downloads":  {"room": "laptop", "desc": "List most recently downloaded files"},

    # --- Phone operations ---
    "get_location":    {"room": "phone", "desc": "Get the phone's current GPS location"},
    "panic_beacon":    {"room": "phone", "desc": "Make the phone vibrate and play a loud alert sound to help find it"},
    "camera_led":      {"room": "phone", "desc": "Flash the phone's camera LED / flashlight as a strobe indicator"},
    "vibrate":         {"room": "phone", "desc": "Vibrate the phone briefly"},
    "get_battery":     {"room": "phone", "desc": "Report the phone's battery percentage"},
    "read_notifications": {"room": "phone", "desc": "Read out recent phone notifications"},
    "clear_notifications": {"room": "phone", "desc": "Clear/dismiss active phone notifications"},
    "read_sms":        {"room": "phone", "desc": "Read the latest unread SMS text message"},
    "mute_volume":     {"room": "phone", "desc": "Mute the phone's media volume"},
    "max_volume":      {"room": "phone", "desc": "Set phone media volume to maximum"},
    "max_brightness":  {"room": "phone", "desc": "Set phone screen brightness to maximum"},
    "min_brightness":  {"room": "phone", "desc": "Dim the phone screen brightness"},
    "check_wifi":      {"room": "phone", "desc": "Check whether the phone is connected to WiFi"},
    "check_signal":    {"room": "phone", "desc": "Check the phone's cellular signal strength"},
    "toggle_flashlight": {"room": "phone", "desc": "Toggle the phone's flashlight on or off"},
    "get_accelerometer": {"room": "phone", "desc": "Report phone accelerometer / motion sensor data"},
    "lock_phone":      {"room": "phone", "desc": "Lock the phone's screen immediately"},
    "phone_diagnostics": {"room": "phone", "desc": "Run a background phone health/diagnostics check"},
    "send_resume_to_phone": {"room": "laptop", "desc": "Send the resume file from the laptop to the phone"},

    # --- Cross-device file sync (initiated on phone, delivered to laptop) ---
    "send_resume_to_laptop": {"room": "phone", "desc": "Send the resume file from the phone to the laptop"},

    # --- Smart home (handled locally, calls smart_home.py) ---
    "light_on":        {"room": "smart_home", "desc": "Turn a light on (bedroom, living room, desk/studio)"},
    "light_off":       {"room": "smart_home", "desc": "Turn a light off"},
    "light_dim":       {"room": "smart_home", "desc": "Dim a light to a percentage"},
    "fan_on":          {"room": "smart_home", "desc": "Turn the fan on"},
    "fan_off":         {"room": "smart_home", "desc": "Turn the fan off"},
    "ac_on":           {"room": "smart_home", "desc": "Turn the air conditioning on"},
    "plug_toggle":     {"room": "smart_home", "desc": "Toggle a smart plug"},
    "leaving_home_scene": {"room": "smart_home", "desc": "Run the 'leaving home' power-cut scene"},
    "check_sensor":    {"room": "smart_home", "desc": "Check a home sensor value (temperature, door status, home-hub uptime)"},

    # --- Telemetry / session / audit (handled locally by the brain server) ---
    "device_count":    {"room": "local", "desc": "Report how many devices are currently connected"},
    "hardware_ids":    {"room": "local", "desc": "List authenticated device/node IDs"},
    "ec2_health":      {"room": "local", "desc": "Check the AWS server's own health status"},
    "who_logged_in":   {"room": "local", "desc": "Report recent access-log / login attempts from the audit ledger"},
    "purge_access_logs": {"room": "local", "desc": "Purge old entries from the access audit log"},
    "terminate_sessions": {"room": "local", "desc": "Disconnect all connected devices"},
    "lab_mode_on":     {"room": "local", "desc": "Enter continuous listening / laboratory mode"},
    "lab_mode_off":     {"room": "local", "desc": "Exit laboratory mode, return to standby"},
    "reset_session_timer": {"room": "local", "desc": "Reset the laboratory mode session timer"},
    "verify_session":  {"room": "local", "desc": "Verify the current session's authentication and lab-mode status"},
    "redeploy_render": {"room": "local", "desc": "Trigger a redeploy of the Render proxy service"},
    "check_weather":   {"room": "local", "desc": "Get the current weather conditions"},
    "describe_webcam": {"room": "laptop", "desc": "Look through the webcam and describe what's there (is anyone there, what's happening)"},
    "describe_screen": {"room": "laptop", "desc": "Look at the laptop screen and describe or read what's on it"},
    "check_calendar": {"room": "local", "desc": "Check what's on today's calendar"},
    "add_calendar_event": {"room": "local", "desc": "Add a new event to the calendar"},
    "add_todo": {"room": "local", "desc": "Add an item to the to-do list"},
    "list_todos": {"room": "local", "desc": "List pending to-do items"},
    "complete_todo": {"room": "local", "desc": "Mark a to-do item as done"},
    "describe_habits": {"room": "local", "desc": "Tell the user what patterns/habits Jarvis has noticed in their commands"},
    "find_nearest_place": {"room": "local", "desc": "Find the real nearest place of a kind (combini, restaurant, pharmacy, ATM, etc.) to the user's current location"},
    "get_directions": {"room": "local", "desc": "Get real distance and travel time from the user's current location to a named place"},
    "show_location": {"room": "local", "desc": "Look up and describe where a named place actually is"},
    "open_maps_search": {"room": "phone", "desc": "Open the real Google Maps app on the phone and search for a nearby place category"},
    "open_maps_directions": {"room": "phone", "desc": "Open the real Google Maps app on the phone with directions from current location to a named destination"},
    "describe_phone_screen": {"room": "phone", "desc": "Look at what's currently on the phone's own screen and describe it (needs a one-time on-screen permission tap from Android)"},
    "open_app_laptop": {"room": "laptop", "desc": "Open any named application on the laptop by name (use this unless the phrase clearly mentions the phone)"},
    "open_app_phone": {"room": "phone", "desc": "Open any named application on the phone by name (use this when the phrase mentions the phone or names a typically mobile app)"},
    "search_in_app_laptop": {"room": "laptop", "desc": "Search for something inside a named app/website from the laptop (e.g. search YouTube, Amazon, Wikipedia) — not just opening the app"},
    "search_in_app_phone": {"room": "phone", "desc": "Search for something inside a named app from the phone (e.g. search YouTube, Amazon, Wikipedia) — not just opening the app"},
    "note_correction": {"room": "local", "desc": "The user is correcting a mistake Jarvis just made (e.g. 'no, that's wrong', 'I meant X not Y', 'you misunderstood')"},
    "start_guest_enrollment": {"room": "local", "desc": "Owner wants to give a new person voice access (e.g. 'I want to give access to someone', 'let my friend use you too')"},
    "list_guests": {"room": "local", "desc": "List who currently has guest voice access and what they're allowed to do"},
    "revoke_guest_access": {"room": "local", "desc": "Remove a named guest's voice access entirely"},
    "create_document": {"room": "local", "desc": "Create a new Word, PDF, or Excel document on a topic, written by the AI, delivered to the phone — works even if the laptop is off"},
    "edit_document": {"room": "local", "desc": "Revise the most recently created document (e.g. 'add a section about X', 'make it shorter') and resend it"},
    "edit_existing_file_laptop": {"room": "laptop", "desc": "Edit a real, already-existing file on the laptop by name (e.g. 'edit resume.docx to add my new job') — use when the phrase names an existing file, not something to create"},
    "edit_existing_file_phone": {"room": "phone", "desc": "Edit a real, already-existing file on the phone by name — use when the phrase mentions the phone and names an existing file"},
    "remember_forever": {"room": "local", "desc": "Permanently save something to lifetime memory that's never auto-deleted — triggered by phrases like 'remember this forever', 'save this for life', 'never forget this'"},
    "check_lifetime_storage": {"room": "local", "desc": "Check how full the permanent lifetime memory vault is"},
    "start_translation_mode": {"room": "local", "desc": "Start continuous live two-way translation mode (e.g. 'start translation', 'translation mode on', 'start translation for Japanese')"},
    "stop_translation_mode": {"room": "local", "desc": "Stop continuous live translation mode (e.g. 'translation mode off', 'stop translating')"},
    "change_wake_word": {"room": "local", "desc": "Change the assistant's name / wake word (e.g. 'from today your name is Max', 'I want to change your name to Friday')"},
    "check_email": {"room": "local", "desc": "Read out the latest email"},
    "send_email": {"room": "local", "desc": "Send an email to someone in the contacts book"},
    "add_reminder": {"room": "local", "desc": "Set a reminder for a specific date/time that Jarvis will actually speak up about later"},
    "list_reminders": {"room": "local", "desc": "List upcoming reminders that haven't happened yet"},
    "send_phone_alert": {"room": "phone", "desc": "Push an alert/warning message to the phone"},

    "chat": {"room": "chat", "desc": "Anything else — general conversation, coding help, memory recall, Japanese practice"},
}

from intents_extra import build as _build_extra

REGISTRY.update(_build_extra())

# Better descriptions for a few original intents, so the AI can tell the
# phone apart from the laptop.
REGISTRY["mute_volume"]["desc"] = "Mute the PHONE's volume (use only when the phone is meant)"
REGISTRY["max_volume"]["desc"] = "Set the PHONE volume to maximum / make the phone loud"
REGISTRY["max_brightness"]["desc"] = "Set the PHONE screen brightness to maximum"
REGISTRY["min_brightness"]["desc"] = "Dim the PHONE screen brightness to the minimum"
REGISTRY["lock_phone"]["desc"] = "Lock the PHONE's screen (not the laptop)"
REGISTRY["toggle_flashlight"]["desc"] = "Flash the phone flashlight on for a few seconds"
REGISTRY["panic_beacon"]["desc"] = "Make the phone ring loudly with vibration so it can be found; emergency alarm"
REGISTRY["check_weather"]["desc"] = "Get the current weather for the home location only (named cities go to rain_forecast)"

ALLOWED_INTENTS = list(REGISTRY.keys())
