"""
Deterministic command router — runs BEFORE the AI classifier.

Why: the AI classifier has to choose one of ~290 actions from a one-line
description each, so unsupported or ambiguous phrases used to land on the
wrong action (e.g. "lock my workstation" -> lock the PHONE). These rules make
the common phrasings exact, decide PHONE vs LAPTOP from the words in the
sentence (and, if none, from which device you spoke on), pull out numbers
("fifty percent") and names ("redis"), and leave only truly open-ended
sentences for the AI.

route(text, source) -> Route(intent, params) | None   (None = let the AI decide)
"""
import re
from collections import namedtuple

import numwords

Route = namedtuple("Route", "intent params")

_PHONE = re.compile(r"\b(phone|mobile|smartphone|vivo|handset|cell ?phone|my cell)\b")
_LAPTOP = re.compile(r"\b(laptop|computer|pc|workstation|desktop|acer|notebook|machine)\b")
_OFF = re.compile(r"\b(off|extinguish|kill|shut ?(?:it |this |that )?(?:off|down)?|disable|cut|isolate|power down|deactivate|stop)\b")
_ON = re.compile(r"\b(on|activate|enable|switch on|light up|illuminate|start|power up)\b")


def _clean(text: str) -> str:
    t = text.lower().strip()
    t = re.sub(r"^(hey\s+|ok\s+|okay\s+)?[a-z]+,\s+", lambda m: "" if m.group(0).split(",")[0].split()[-1] in
               ("jarvis", "friday", "max", "computer") else m.group(0), t)
    t = re.sub(r",?\s*sir[.!?]*$", "", t)
    t = re.sub(r"[“”\"]", "", t)
    t = re.sub(r"\s+", " ", t).strip(" .!?")
    return t


DEVICE_NAME_HOOK = None      # set by the server: text -> "phone" / "laptop" if a paired device's NAME is in it ("lock the office one"), else None


def _device(t: str, source: str) -> str:
    """'phone' or 'laptop'. Words in the sentence win; then the NAME of one of your devices; otherwise the device
    you are speaking on."""
    p, l = _PHONE.search(t), _LAPTOP.search(t)
    if not p and not l and DEVICE_NAME_HOOK:
        hint = DEVICE_NAME_HOOK(t)
        if hint:
            return hint
    if p and not l:
        return "phone"
    if l and not p:
        return "laptop"
    if p and l:
        return "phone" if p.start() < l.start() else "laptop"
    return "phone" if (source or "").startswith("phone") else "laptop"


def _num(t, default=None):
    return numwords.extract_number(t, default)


def _has(t, *phrases):
    return any(p in t for p in phrases)


def _rx(t, pattern):
    return re.search(pattern, t)


def _state(t) -> str:
    return "off" if _OFF.search(t) and not re.search(r"\bturn on\b", t) else "on"


def _app_name(t: str) -> str:
    m = re.search(r"\b(?:open|launch|start|boot up|run|fire up)\s+(.+)", t)
    name = m.group(1) if m else t
    # drop "on my phone" / "on the laptop" so only the app's own name is left (it is matched against installed app names)
    name = re.sub(r"\b(on|in|from|using|with|via)\s+(my |the |your )?(" + _PHONE.pattern[3:-3] + "|" + _LAPTOP.pattern[3:-3] + r")\b", " ", name)
    name = re.sub(r"\b(the|my|app|application|program|please|up|for me)\b", " ", name)
    return re.sub(r"\s+", " ", name).strip()


_NAME_STOPWORDS = {"the", "my", "a", "an", "this", "that", "docker", "running", "all", "every", "each", "any", "one", "new", "old",
                   "whole", "entire", "other", "which", "what", "single", "specific", "same", "first", "second", "last", "stopped"}


def _docker_name(t: str) -> str:
    for key in ("redis", "mysql", "postgres", "mongo", "mariadb", "nginx", "flask", "spring boot", "spring",
                "sandbox", "database", "db", "backend", "frontend"):
        if re.search(rf"\b{key}\b", t):
            return key
    # any other name: "the web container", "the jarvis-brain container", "the container called caddy"
    m = re.search(r"\b(?:container|service)\s+(?:named|called)\s+([a-z0-9][a-z0-9_.\-]*)\b", t)
    if m:
        return m.group(1)
    m = re.search(r"\b([a-z0-9][a-z0-9_.\-]*)\s+(?:docker\s+)?container\b", t)
    if m and m.group(1) not in _NAME_STOPWORDS:
        return m.group(1)
    return ""


def _clock_time(t: str) -> str:
    """"2 am" -> "02:00", "3:30 pm" -> "15:30", "midnight" -> "00:00", "15:45" -> "15:45"; "" if no time of day was said."""
    if re.search(r"\bmidnight\b", t):
        return "00:00"
    if re.search(r"\bnoon\b", t):
        return "12:00"
    words = {"one": 1, "two": 2, "three": 3, "four": 4, "five": 5, "six": 6, "seven": 7, "eight": 8, "nine": 9, "ten": 10, "eleven": 11, "twelve": 12}
    m = re.search(r"\b(\d{1,2})(?:[: .](\d{2}))?\s*(a ?m|p ?m)\b", t) or re.search(r"\b(" + "|".join(words) + r")()\s*(a ?m|p ?m)\b", t)
    if m:
        h = words.get(m.group(1)) or int(m.group(1))
        mins = int(m.group(2)) if m.group(2) else 0
        pm = m.group(3).replace(" ", "") == "pm"
        if not 1 <= h <= 12 or mins > 59:
            return ""
        return f"{(h % 12) + (12 if pm else 0):02d}:{mins:02d}"
    m = re.search(r"\b([01]?\d|2[0-3])[: ]([0-5]\d)\b", t)
    return f"{int(m.group(1)):02d}:{m.group(2)}" if m else ""


def _duration_seconds(t: str) -> int:
    """"for one hour" -> 3600, "30 minutes" -> 1800, "half an hour" -> 1800, "an hour and a half" -> 5400. 0 = no length said."""
    if re.search(r"\bhalf an hour\b|\bhalf hour\b", t):
        return 1800
    if re.search(r"\b(an )?hour and a half\b", t):
        return 5400
    m = re.search(r"\b(hours?|hrs?|minutes?|mins?)\b", t)
    if not m:
        return 0
    n = _num(t, 0)
    if not n and re.search(r"\b(an|a)\s+(hours?|minutes?)\b", t):
        n = 1
    if not n:
        return 0
    return n * 3600 if m.group(1).startswith("h") else n * 60


def _rain_place(t: str) -> str:
    """The city in "will it rain in Tokyo (in the next 3 hours)", or "" for "my area" / no place at all."""
    m = re.search(r"\b(?:in|for|at)\s+(?:downtown\s+)?([a-z][a-z .'\-]*?)(?=\s+(?:in|within|over|during|for|tomorrow|today|tonight|this|next|right now|now|later|soon)\b|\s+\d|,|$)", t)
    place = m.group(1).strip() if m else ""
    if place in ("the", "a", "an") or re.fullmatch(r"(my |the )?(current |local )?(area|location|place|city|home|town|neighbou?rhood)|my current local area", place) \
            or re.match(r"(the )?(next|coming|following|last|few|rest of|upcoming)\b|the (hour|day|morning|afternoon|evening|night|week|weekend)\b", place):
        return ""
    return place


def route(text: str, source: str = "laptop") -> Route | None:  # noqa: C901 (a flat rule list on purpose)
    t = _clean(text)
    if not t:
        return None
    # Teaching / coding / discussion questions are conversation, never device control —
    # "explain how a database lock works" must not lock the laptop, "what is a fan in
    # machine learning" must not switch on the fan.
    if re.match(r"^(please\s+)?(explain|why\b|how (do|does|did|can|could|would|should) (i|you|we|a|an|the|my|this|that|it|they)\b|how to\b|"
                r"what (is|are|was|were) (a|an|the difference|the best|the purpose)\b|what'?s (a|an|the difference|the best)\b|define\b|"
                r"tell me (about|how|why)\b|write\b|help me (write|design|refactor|debug|understand|fix|build|plan|practice)\b|"
                r"review\b|debug\b|refactor\b|compare\b|difference between\b|describe how\b|summari[sz]e (this|the following)\b)", t) \
            and not re.search(r"prompt settings|system prompt|\bmy (daily )?(schedule|calendar|agenda)\b", t) \
            and not re.search(r"\b(write|compose|draft)\b\s+(an?\s+)?e-?mail\s+to\s+\w+", t):
        return Route("chat", {})
    # "Write / send / draft an email to my professor", "email my manager ..." -> the email action (it still asks for the random words).
    if re.search(r"\b(write|compose|draft|send|shoot|fire off)\b\s+(an?\s+)?e-?mail\s+to\s+\w+|\be-?mail\s+(my|the)\s+[a-z]+\b", t) \
            and not re.search(r"\b(check|read|latest|unread|inbox|summari[sz]e)\b", t):
        return Route("send_email", {})
    # "How much of my free AI allowance is left?"
    if re.search(r"\b(ai|groq|chat|search(es)?)\b[^.?!]*\b(allowance|quota|limit|budget|tokens?|credits?)\b|"
                 r"\bhow many (free )?(searches|questions|chats)\b[^.?!]*\bleft\b|\b(allowance|quota)\b[^.?!]*\bleft\b", t):
        return Route("ai_budget_status", {})
    # "Search the web for ...", "google ...", "look up ..." -> a real internet search, then the AI answers from the results.
    # (Searching inside an app, near you, or on your own devices/memory is handled elsewhere.)
    if (re.match(r"^(please\s+)?(can you |could you )?(search|google|look up|lookup|find out|browse)\b", t)
            or re.search(r"\b(search|look)\b[^.?!]*\b(the web|the internet|the net|online)\b", t)) \
            and not re.search(r"\b(youtube|amazon|spotify|flipkart|netflix|maps|github|twitter|reddit|instagram|whatsapp)\b", t) \
            and not re.search(r"\b(near me|nearby|nearest|closest)\b|\bmy\b|\b(weather|forecast|exchange rate|time in)\b", t):
        return Route("chat", {"force_search": True})
    dev = _device(t, source)
    phone_ctx = bool(_PHONE.search(t))
    laptop_ctx = bool(_LAPTOP.search(t))
    R = Route

    # Setup: "check my setup" / "what can you do on this phone" (a spoken check), "set up this phone" (opens the guided Setup screen).
    if re.search(r"\b(set ?up|configure)\s+(my|this|the)\s+(phone|mobile)\b|\bsetup (wizard|screen)\b|\bopen (the )?setup\b", t):
        return R("open_setup_wizard", {})
    if re.search(r"\b(check|test|verify|run)\b.*\b(my |this |the )?set ?up\b|\bsetup check\b|\bis (my|this) (phone|laptop|computer|pc|mac) (ready|set up)\b"
                 r"|\bwhat (can you do|works) on (my|this) (phone|laptop|computer|pc|mac)\b|\b(set ?up|configure)\s+(my|this|the)\s+(laptop|computer|pc|mac)\b", t):
        return R("setup_check_phone" if dev == "phone" else "setup_check_laptop", {})
    # Guided voice enrollment lives in the phone app ("enroll my voice", "set up my voiceprint", "redo my voice biometrics").
    if re.search(r"\b(enrol+|set ?up|register|redo|retrain|re-?do|update|train)\b.*\b(voice ?print|voice id|voice biometrics?|biometrics?|my voice|voice)\b", t) \
            and not re.search(r"\b(guest|translat|japanese|volume|assistant'?s voice)\b", t):
        return R("open_voice_enrollment", {})

    # ------------------------------------------------------------------ session / persona / modes
    if re.search(r"\bspeak\b.*\bslower\b|\bslow(er)? down your (speech|voice)\b|\btalk slower\b", t):
        return R("speech_rate_set", {"rate": 0.8})
    if re.search(r"\bspeak\b.*\bfaster\b|\btalk faster\b", t):
        return R("speech_rate_set", {"rate": 1.2})
    if re.search(r"\b(stop|end|exit|leave)\b.*\bjapanese (mode|practice)\b|\bback to english\b", t):
        return R("japanese_mode_off", {})
    # The good-morning summary of the night's maintenance: on / off, or "read it again".
    if re.search(r"\b(morning|overnight)\s+(maintenance\s+)?summary\b|\bgood morning (maintenance )?summary\b|\bmaintenance summary\b", t):      # NOT "morning brief" (that is your daily brief)
        if re.search(r"\b(turn off|disable|stop|skip|no more|switch off|cancel)\b", t):
            return R("morning_summary_enable", {"enabled": False})
        if re.search(r"\b(turn on|enable|resume|switch on|start)\b", t):
            return R("morning_summary_enable", {"enabled": True})
        if re.search(r"\b(repeat|read|give me|tell me|say|again|what was)\b", t):
            return R("maintenance_report", {})
    # Nightly maintenance (backups, cleanup, health checks, run by himself at a fixed time).
    if re.search(r"\b(nightly|overnight|last night|automatic|auto)\b.*\bmaintenance\b|\bmaintenance\b.*\b(nightly|overnight|last night|report|status|time|now|went|go|run)\b"
                 r"|\b(run|do|start|perform) (the |your )?maintenance\b|\bmaintenance (report|status)\b", t):
        hhmm = _clock_time(t)
        if re.search(r"\b(set|change|move|schedule|reschedule|make)\b", t) and hhmm:
            return R("maintenance_set_time", {"time": hhmm})
        if re.search(r"\b(turn off|disable|stop|pause|cancel|switch off)\b", t):
            return R("maintenance_enable", {"enabled": False})
        if re.search(r"\b(turn on|enable|resume|switch on)\b", t):
            return R("maintenance_enable", {"enabled": True})
        if re.search(r"\b(run|do|start|perform|begin|kick off)\b", t) and not re.search(r"\b(how|did|went|last night|report|status|what)\b", t):
            return R("maintenance_run_now", {})
        return R("maintenance_report", {})
    # Lab mode: a hands-free work / study session — no wake word needed until it ends (voice is still matched on every sentence).
    if re.search(r"\blab(oratory)? mode (off|stop|end)\b|\b(stop|end|exit|leave|turn off|cancel)\b.*\blab(oratory)? mode\b|\bgo back to standby\b"
                 r"|\b(i'?m|i am|we'?re|we are) (done|finished) (working|studying|for now)\b|\bno need to stay (active|listening)\b", t):
        return R("lab_mode_off", {})
    if re.search(r"\blab(oratory)? mode\b|\bstay (active|listening)\b|\bkeep (listening|active)\b|\bhands[- ]?free( mode)?\b"
                 r"|\bwithout (the |a )?wake word\b|\bno need (to say|for) (the |my )?(wake word|jarvis|your name)\b|\bcontinuous(ly)? listening\b", t) \
            and not re.match(r"^(is|are|what|how|why|when)\b", t):
        return R("lab_mode_on", {"seconds": _duration_seconds(t), "japanese": bool(re.search(r"\bjapanese\b", t))})
    if re.search(r"\b(practice|practise|speak|converse|talk)\b.*\bjapanese\b|\bjapanese\b.*\b(practice|practise|mock interview)\b|\bmock (software )?engineer interview\b|\bintroducing myself\b.*\b(tokyo|japanese)\b|\binterview\b.*\bjapanese\b", t) \
            and not re.search(r"\btranslate\b|\bhow (do|would) i say\b|\bhow (many times|often)\b|\bwhen did i\b|\bdid i (talk|mention|speak|say)\b|\btimes (did|have) i\b", t):
        return R("japanese_mode_on", {})
    if re.search(r"\b(evaluate|correct|check)\b.*\b(my )?(japanese|pronunciation)\b|\bpronunciation mistakes\b", t):
        return R("japanese_mode_on", {})
    if re.search(r"\b(keep|make)\b.*\b(answers?|replies|responses?)\b.*\b(short|brief)\b", t) or "highly sarcastic" in t:
        return R("persona_set", {"mode": "short_sarcastic", "minutes": _num(t, 10)})
    if re.search(r"\bdrop\b.*\b(sarcas\w+|attitude)\b|\bno (more )?sarcasm\b|\bdirect facts\b", t):
        return R("persona_set", {"mode": "direct", "minutes": 30})
    if re.search(r"\b(much )?more detailed\b|\bmaximum (depth|detail)\b|\bdetailed (technical )?breakdown\b", t) and not re.search(r"^(give me|explain|how)", t) is None:
        return R("detail_next", {})
    if re.search(r"\b(custom )?prompt settings\b|\bsystem prompt\b|\byour (prompt|personality) settings\b", t):
        return R("review_prompt", {})
    if re.search(r"\bsummari[sz]e\b.*\b(our|this)\b.*\bchat\b|\bsummari[sz]e our (entire )?(chat|conversation)\b", t):
        return R("summarize_chat", {"minutes": _num(t, 10)})

    # ------------------------------------------------------------------ routines / chains
    if re.search(r"\bbed ?time\b|\bgood ?night\b|\b(night|sleep)\s+(routine|sequence|protocol)\b", t) and not re.search(r"\b(light|mode|theme)\b", t):
        return R("routine_bedtime", {})
    if re.search(r"\bdeployment (startup )?routine\b|\bdeployment startup\b", t):
        return R("routine_deployment", {})
    if re.search(r"\bdeep work\b", t):
        return R("routine_deep_work", {})
    if re.search(r"\bpower[ -]cut\b", t) and not re.search(r"\b(protocol|routine|sequence)\b", t):
        return R("leaving_home_scene", {})                       # the smart-home power-cut scene
    if re.search(r"\bleaving[ -]home (protocol|routine)\b|\bleaving[ -]home\b|\bpower cut\b", t) and "light" not in t:
        return R("routine_leaving", {})
    if re.search(r"\becosystem wellness\b|\bwellness check\b|\bcomplete ecosystem\b", t):
        return R("routine_wellness", {})
    if re.search(r"\b(get|set|make)\b.*\bworkspace ready\b|\bdevelopment workspace\b|\bdev(elopment)? environment ready\b", t):
        return R("routine_workspace", {})
    if re.search(r"\bmorning brief\b|\bdaily (technical )?overview\b|\bdaily schedule overview\b", t):
        return R("morning_brief", {})

    # ------------------------------------------------------------------ audio routing (before generic volume)
    if re.search(r"\b(test|measure)\b.*\b(audio|latency|round.trip)\b.*\b(link|latency|device|phone)\b|\bcross.device audio\b|\bround.trip\b.*\bphone\b", t):
        return R("ping_devices", {})

    if re.search(r"\brecord\b.*\b(phone|mobile)\b.*\b(mic|microphone|audio|voice)\b|\brecord\b.*\b(seconds?|minutes?)\b.*\b(mic|microphone)\b", t):
        n = _num(t, 15)
        return R("record_phone_audio", {"seconds": min(300, n * 60 if re.search(r"\bminutes?\b", t) else n)})
    if re.search(r"\bmicrophone\b.*\b(laptop|recording)\b.*\b(recording|director)|\bphone microphone audio\b.*\blaptop\b", t):
        return R("record_phone_audio", {"seconds": _num(t, 15)})
    if re.search(r"\b(stream|route|cast|mirror)\b.*\b(audio|music|playback|microphone|mic)\b|\bstop streaming\b|\bstreaming audio\b|\bcross.device audio\b", t):
        return R("audio_stream_unsupported", {"stop": "stop" in t})
    if re.search(r"\bboth\b.*\bspeakers?\b|\bthrough both\b.*\b(device|speaker)", t):
        return R("dual_speakers", {"on": True})
    if re.search(r"\bswitch\b.*\b(speaker|audio)\b.*\b(node|device)\b|\bswitch my active speaker\b|\bactive speaker node\b", t):
        node = "laptop" if re.search(r"\bto my (acer )?laptop\b|\bto the laptop\b", t) else "phone" if re.search(r"\bto my (vivo )?phone\b", t) else "laptop"
        return R("speaker_node_set", {"node": node})
    if re.search(r"\bmute\b.*\b(entire|every|all|across)\b|\b(entire|all|every)\b.*\bmute\b|\bacross (my|the) (entire )?(active )?(hardware|ecosystem|devices)\b.*\bmute", t):
        return R("mute_all_devices", {})
    if re.search(r"\bsynchroni[sz]e\b.*\bmedia\b|\bsync\b.*\bplayback\b", t):
        return R("sync_media_all", {})
    if re.search(r"\b(amplify|boost|raise|increase)\b.*\b(mic|microphone)\b|\bmic(rophone)? gain\b", t):
        return R("mic_gain_set", {"gain": 2.0})
    if re.search(r"\breset\b.*\b(input|output|audio)\b.*\b(config|hardware|settings)\b|\breset default input\b", t):
        return R("audio_reset", {})
    # ------------------------------------------------------------------ web portal UI panels
    if re.search(r"\b(hide|close)\b.*\bterminal\b", t) and not re.search(r"\blog me out\b|\bsession\b|\bpublic resume\b", t):
        return R("ui_hide_terminal", {})                         # just hide it — no log-out
    if re.search(r"\b(hide|close)\b.*\b(terminal|portal|panel)\b|\bback to my public resume\b|\blog me out of the (portfolio|gateway|portal|web portal|terminal)\b|\bclear my current web session\b", t):
        return R("portal_close", {})
    if re.search(r"\b(open|show)\b.*\b(stealth|hidden)\b.*\b(terminal|portal|panel)\b", t):
        return R("portal_open", {})
    if re.search(r"\btoggle\b.*\b(dashboard|interface|display)\b.*\b(mode|style|theme)\b|\bdark mode to light mode\b|\blight mode to dark mode\b", t) and not phone_ctx:
        return R("ui_theme_toggle", {})
    if re.search(r"\brefresh\b.*\b(dynamic|data|components|window|dashboard)\b", t):
        return R("ui_refresh", {})
    if re.search(r"\btimeline\b.*\b(transfer|file)\b|\b(transfer|file)\b.*\btimeline\b", t):
        return R("ui_transfer_timeline", {})
    if re.search(r"\b(display|show)\b.*\bsmart home\b.*\b(switch|toggle|state)", t):
        return R("ui_smart_home", {})
    if re.search(r"\bfile viewer\b|\bpop up\b.*\bviewer\b", t):
        return R("ui_file_viewer", {})
    if re.search(r"\b(render|draw|chart)\b.*\b(chart|graph)\b.*\b(conversation|history)\b|\bchart\b.*\bconversation\b|\bconversation history volume\b", t):
        return R("ui_chart_conversations", {})
    if re.search(r"\b(graphs?|panel)\b.*\b(cloud|server)\b.*\b(resource|utili[sz]ation)\b|\bcloud server resource\b.*\bgraphs?\b|\bstorage utili[sz]ation charts?\b", t):
        return R("ui_cloud_graphs", {})
    if re.search(r"\b(text layout|clean text)\b.*\b(audit|log)s?\b|\baudit logs?\b.*\bscreen\b", t):
        return R("ui_audit_logs", {})
    if re.search(r"\bmetrics dashboard\b|\bproject metrics\b|\bshow\b.*\bdashboard\b", t):
        return R("ui_dashboard", {})
    if re.search(r"\barchitectural diagnostic tree\b|\bdiagnostic tree\b", t):
        return R("ecosystem_status", {"tree": True})

    # ------------------------------------------------------------------ audit ledger / portal
    if re.search(r"\b(alert|notify|warn) me\b.*\b(secret|cracks?|opens?|portal|terminal)\b", t):
        return R("watch_portal_on", {})
    if re.search(r"\bsuspicious\b.*\b(ip|address|log)", t):
        return R("ledger_suspicious", {})
    if re.search(r"\blogin locations?\b|\blocations?\b.*\blogins?\b", t):
        return R("ledger_locations", {})
    if re.search(r"\bexport\b.*\b(ledger|log)", t):
        return R("ledger_export", {})
    if re.search(r"\b(clear|delete|wipe)\b.*\b(database )?access history\b|\bclear\b.*\baccess (logs?|history)\b", t):
        return R("clear_access_logs", {})
    if re.search(r"\bcount\b.*\bsuccessful logins?\b|\bhow many\b.*\bsuccessful logins?\b", t):
        return R("ledger_count_today", {})
    if re.search(r"\b(timestamp|time|when)\b.*\blast login\b|\blast (successful )?login\b", t):
        return R("ledger_last_login", {})
    if re.search(r"\bfailed\b.*\b(entry|login|attempt)|\bfailed web\b", t):
        return R("ledger_failed", {})
    if re.search(r"\bwho tried to log in\b|\bwho (logged|signed) in\b|\bwebsite access logs?\b|\brecent (website )?access logs?\b|\bwho tried\b", t):
        return R("who_logged_in", {})
    if re.search(r"\bauthenticate\b.*\b(vocal|voice)\b|\bvocal print\b|\bverify (my )?(session|voice)\b", t):
        return R("verify_session", {})

    # ------------------------------------------------------------------ cloud / server / network telemetry
    server_ctx = re.search(r"\b(aws|ec2|cloud|server|brain|instance)\b", t)
    if re.search(r"\b(restart|reboot|reset)\b.*\b(cloud|central|server|framework)\b", t) and not laptop_ctx:
        return R("restart_server", {})
    if re.search(r"\bneon\b", t):
        return R("neon_alerts" if "alert" in t else "neon_status", {})
    if re.search(r"\bredeploy\b.*\b(render|proxy)\b|\b(render|proxy)\b.*\bredeploy\b", t):
        return R("redeploy_render", {})
    if re.search(r"\brender\b.*\bproxy\b|\bproxy\b.*\b(render|mask|routing)\b|\bproxy mask\b", t):
        return R("proxy_status", {})
    if re.search(r"\btailscale\b", t):
        return R("tailscale_status", {})
    if re.search(r"\bserver ip\b.*\b(untrack|hidden|found|lookup)|\buntrackable\b", t):
        return R("ip_exposure", {})
    if re.search(r"\breset\b.*\b(communication )?link\b.*\b(laptop|agent|aws|hub)\b|\breset the communication link\b", t):
        return R("reset_link", {})
    if re.search(r"\b(connection )?interruptions?\b|\bdropped\b.*\b(connection|device)\b", t):
        return R("connection_report", {})
    if re.search(r"\bwebsocket\b.*\b(traffic|stat)", t):
        return R("ws_stats", {})
    if re.search(r"\b(show|read|display)\b.*\b(active )?logs?\b.*\b(cloud|instance|server)\b|\blogs? of my cloud\b", t):
        return R("cloud_logs", {})
    if re.search(r"\bram\b", t) and (server_ctx or not laptop_ctx):
        return R("server_ram", {})
    if re.search(r"\bram\b", t):
        return R("check_memory", {})
    if re.search(r"\bcpu\b", t):
        return R("server_cpu" if server_ctx else "cpu_usage", {})
    if re.search(r"\b(storage|space|drive|disk)\b.*\b(left|remaining|free|using|used|usage|full)\b", t) and server_ctx:
        return R("server_disk", {})
    if re.search(r"\bcloud server health\b|\bserver health\b|\bhealth of my (cloud|server)\b|\bis my docker container running smoothly on aws\b|\bsmoothly on aws\b", t):
        return R("server_stats", {})
    if re.search(r"\bnetwork latency\b|\bcloud network latency\b|\blatency\b.*\b(cloud|aws)\b", t):
        return R("cloud_latency", {})
    if re.search(r"\bare my devices communicating\b|\bdevices.*communicating properly\b", t):
        return R("ping_devices", {})
    if re.search(r"\blaptop commands (reaching|reach)\b|\bcommands reaching my cloud\b", t):
        return R("ping_check", {})
    if re.search(r"\b(measure|check|test)\b.*\b(round.trip|ping)\b|\bround.trip speed\b", t):
        return R("ping_devices", {})
    if re.search(r"\bping my (laptop|phone)\b", t):
        return R("ping_devices", {})
    if re.search(r"\b(all three )?entry points\b.*\blisten", t):
        return R("ecosystem_status", {})
    # Pairing / naming / cutting off your devices.
    if re.search(r"\b(pair|add|connect|register)\b.*\b(new|another|second|extra|more)\b.*\b(phone|laptop|computer|pc|mac|device|mobile)\b|\bpairing code\b"
                 r"|\b(generate|give me|make|create)\b.*\b(pair(ing)?|setup|set up) code\b", t):
        m = re.search(r"\b(?:called|named)\s+(.+)$", t)
        kind = "phone" if re.search(r"\b(phone|mobile)\b", t) else "laptop" if re.search(r"\b(laptop|computer|pc|mac)\b", t) else ""
        return R("pair_new_device", {"kind": kind, "name": m.group(1).strip() if m else ""})
    if re.search(r"\b(revoke|unpair|cut off|forget|remove|block|disconnect|delete)\b", t) and (DEVICE_NAME_HOOK and DEVICE_NAME_HOOK(t)):
        return R("device_revoke", {})
    if re.search(r"\b(revoke|unpair|cut off)\b.*\b(device|phone|laptop|access)\b", t):
        return R("device_revoke", {})
    m = re.search(r"\brename\s+(?:the |my )?(.+?)\s+(?:to|as)\s+(.+)$", t)
    if m and DEVICE_NAME_HOOK and DEVICE_NAME_HOOK(m.group(1)):
        return R("device_rename", {"old": m.group(1).strip(), "new": m.group(2).strip()})
    if re.search(r"\b(how many|number of)\b.*\b(devices?|laptops|phones)\b|\bdevices of access\b|\b(list|show me|show|which|what)\s+(?:are\s+)?(?:all\s+)?(?:of\s+)?(?:my\s+)?(?:paired\s+|connected\s+|active\s+|online\s+)?devices\b", t):
        return R("device_count", {})
    if re.search(r"\blist of (all )?online devices\b|\bonline devices\b|\ball (the )?devices\b.*\bonline\b", t):
        return R("device_count", {})
    if re.search(r"\bis my\b.*\b(laptop|phone|acer|vivo)\b.*\b(connected|online|on the network)\b", t) and not re.search(r"wi.?fi|internet|mobile data", t):
        return R("device_online", {"device": "phone" if re.search(r"phone|vivo", t) else "laptop"})
    if re.search(r"\bmap pin\b.*\bphone\b|\bpin of my phone\b", t):
        return R("phone_pin_on_laptop", {})
    if re.search(r"\bnetwork status\b.*\becosystem\b|\becosystem\b.*\bstatus\b", t):
        return R("ecosystem_status", {})
    if re.search(r"\b(disconnect|terminate|drop|kick)\b.*\b(all|passive)\b.*\b(session|device)", t):
        return R("terminate_sessions", {})
    if re.search(r"\brefresh\b.*\bsocket\b|\bsocket map\b", t):
        return R("refresh_socket_map", {})
    if re.search(r"\bportfolio\b.*\b(latency|slow|loading|anomal)", t):
        return R("portfolio_latency", {})
    if re.search(r"\bgithub\b.*\b(commit|repo|activity)|\bcommit charts?\b", t):
        return R("github_commits", {})

    # ------------------------------------------------------------------ memory tools
    if re.search(r"\b(do not|don't|never)\b.*\b(erase|delete|purge)\b.*\b(logs?|conversation)", t):
        return R("memory_protect", {})
    if re.search(r"\b(did|has)\b.*\brolling memory\b|\bconfirm\b.*\b(older|logs)\b.*\bpurged\b|\bhow many old\b.*\b(deleted|rows)\b|\bwere purged\b", t):
        return R("memory_purge_report", {})
    if re.search(r"\b(manually )?(trigger|run)\b.*\b(cleanup|clean.?up|purge)\b|\bremove old text chunks\b", t):
        return R("memory_purge_now", {})
    if re.search(r"\bback ?up\b.*\b(memory|conversation)\b.*\b(logs?|database)\b|\bbackup my database memory\b", t):
        return R("memory_backup", {})
    if re.search(r"\bintegrity\b.*\b(memory|vault)\b|\bsecurely timestamped\b|\btimestamped\b", t):
        return R("memory_integrity", {})
    if re.search(r"\bhow (large|big)\b.*\b(memory|vault)\b|\bmemory folder\b|\blifetime (storage|memory)\b.*\b(full|space)", t):
        return R("check_lifetime_storage", {})
    if re.search(r"\bwhen was the first time\b|\bfirst time i mentioned\b", t):
        return R("memory_first_mention", {"query": re.sub(r"^.*?(mentioned|about|learning)\s+", "", t)})
    if re.search(r"\btimeline\b.*\b(milestone|project)\b|\bmilestones?\b.*\btimeline\b", t):
        return R("memory_timeline", {})
    if re.search(r"\bmilestones? tracker\b|\bproject milestones\b", t):
        return R("milestones_summary", {})
    if re.search(r"\bwhat topics\b|\btopics have i been focusing\b|\bmost (over|in) the last\b", t):
        return R("memory_top_topics", {"days": _num(t, 30)})
    if re.search(r"\bcount\b.*\b(conversation )?logs?\b|\bhow many\b.*\bconversation\b", t):
        return R("memory_count", {})
    if re.search(r"\bhow (many times|often)\b|\btrack how often\b", t) and re.search(r"\b(did i|i )\b|\bmy\b", t) and not re.search(r"\b(login|battery|device)", t):
        return R("memory_topic_count", {"query": t})
    if re.search(r"\b(archive|protect|mark)\b.*\b(note|memory|details)\b.*\b(permanent|protected|forever)\b|\barchive this\b|\bprotected memory\b", t):
        return R("remember_forever", {})

    # ------------------------------------------------------------------ schedule / external info
    if re.search(r"\bmock interview\b.*\b(panel|calendar)\b|\bcheck my calendar\b|\bwhat'?s on my calendar\b|\bmy calendar for\b", t) and not re.search(r"^open", t):
        return R("check_calendar", {"filter": "interview" if "interview" in t else ""})
    if re.search(r"\b(add|put|schedule)\b.*\b(agenda|calendar|schedule)\b|\badd\b.*\bto my agenda\b", t):
        return R("add_calendar_event", {})
    if re.search(r"\bclear\b.*\b(finished|done|completed)\b.*\btasks?\b", t):
        return R("clear_done_todos", {})
    if re.search(r"\burgent\b.*\b(deadline|review)|\bcode review deadlines?\b", t):
        return R("urgent_deadlines", {})
    if re.search(r"\bbest window\b|\bsuggest\b.*\b(window|time)\b.*\b(coding|practice)", t):
        return R("code_window", {})
    if re.search(r"\b(objectives|priorit\w+ task|task list)\b|\bexecutive brief\b", t):
        return R("today_objectives", {"part": "afternoon" if "afternoon" in t else "today"})
    if re.search(r"\b(time|clock)\b.*\bin\b\s+\w+|\bwhat time is it in\b", t) and not re.search(r"\b(timeline|timeout|timestamp)\b", t):
        m = re.search(r"\bin\s+(?:downtown\s+)?([a-z ]+?)(?:,|\s+right now|\s+now|\s+japan|$)", t)
        return R("world_time", {"place": (m.group(1).strip() if m else "Tokyo")})
    if re.search(r"\bwhat time is it\b|\bcurrent time\b|\bwhat'?s the time\b", t):
        return R("world_time", {"place": ""})
    if re.search(r"\b(exchange|conversion) rate\b|\bhow (many|much)\b.*\b(yen|rupees?|dollars?|euros?|pounds?)\b.*\b(in|per|is|are|for)\b|\brupees?\b.*\byen\b"
                 r"|\bconvert\b.*\b(yen|rupees?|dollars?|euros?|pounds?)\b", t):
        return R("fx_rate", {"query": t})
    if re.search(r"\b(traffic|commute)\b", t):
        return R("traffic_info", {})
    if re.search(r"\bnews headlines?\b|\bsoftware engineering news\b|\btech news\b", t):
        return R("tech_news", {})
    if re.search(r"\b(will it|is it going to) rain\b|\brain\b.*\b(next|within|hours)\b|\bforecast\b", t):
        return R("rain_forecast", {"place": _rain_place(t), "hours": _num(t, 3)})
    if re.search(r"\bweather\b", t):
        m = re.search(r"\b(?:in|for|at)\s+(?:downtown\s+)?([a-z][a-z ]+?)(?:\s+right now|\s+today|\s+now|,|$)", t)
        place = m.group(1).strip() if m else ""
        if re.fullmatch(r"(my )?(current |local )?(area|location|place|city|home|town|neighbou?rhood)", place) or place in ("my area", "my current local area"):
            place = ""
        return R("rain_forecast" if place else "check_weather", {"place": place, "hours": 3})

    # ------------------------------------------------------------------ cross-device files / storage
    if "resume" in t:
        if re.search(r"\bin my phone\b|\bfrom my phone\b|\bfrom phone\b", t) and re.search(r"laptop|here", t):
            return R("send_resume_to_laptop", {})
        if re.search(r"\bin my laptop\b|\bfrom my laptop\b", t):
            return R("send_resume_to_phone", {})
        if re.search(r"\bto (my )?laptop\b", t):
            return R("send_resume_to_laptop", {})
        if re.search(r"\bto (my )?phone\b", t):
            return R("send_resume_to_phone", {})
    if re.search(r"\bscreenshot\b.*\b(laptop )?to (my )?phone\b|\btransfer\b.*\bscreenshot\b", t):
        return R("send_latest_screenshot_to_phone", {})
    if re.search(r"\bproject\b.*\b(text )?file\b.*\b(mobile|phone)\b|\bsend my current project\b", t):
        return R("send_project_file_to_phone", {})
    if re.search(r"\b(recent )?(phone )?audio recordings?\b|\brecordings?\b.*\blaptop\b", t) and not re.search(r"\bmic(rophone)?\b.*\bstream", t):
        return R("send_recordings_to_laptop", {})
    if re.search(r"\bmicrophone\b.*\blaptop\b.*\b(recording|directory)|\bphone microphone audio\b", t):
        return R("record_phone_audio", {"seconds": _num(t, 15)})
    if re.search(r"\bsync\b.*\bdownloads?\b", t):
        return R("sync_downloads_to_phone", {})
    if re.search(r"\bupload\b.*\b(log|project)\b.*\b(cloud|server)\b", t):
        return R("upload_logs_to_cloud", {})
    if re.search(r"\blaptop file directories\b|\bfile directories\b.*\b(mobile|phone)\b", t):
        return R("list_laptop_dirs", {})
    if re.search(r"\b(laptop|desktop)\b.*\b(active )?desktop view\b.*\bphone\b|\bview my laptop\b.*\bphone\b", t):
        return R("laptop_view_to_phone", {})
    if re.search(r"\b(temporary )?transfer (folder|cache)\b", t):
        return R("clear_transfer_folder", {})
    if re.search(r"\bstorage\b.*\b(all|every|across)\b.*\b(nodes?|devices?)\b|\bavailable storage space across\b", t):
        return R("storage_all_nodes", {})
    if re.search(r"\brunning low on storage\b|\blow on (storage|space)\b", t):
        return R("storage_low_check", {})
    if re.search(r"\boptimi[sz]e\b.*\bcloud storage\b", t):
        return R("storage_optimize", {})
    if re.search(r"\bduplicate files?\b", t):
        return R("find_duplicates", {})
    if re.search(r"\b(largest|biggest)\b.*\bfiles?\b", t):
        return R("largest_files", {"n": _num(t, 5)})
    if re.search(r"\bfiles? (larger|bigger|over)\b|\blarger than\b", t):
        return R("find_large_files", {"size_gb": _num(t, 1)})
    if re.search(r"\bcluttering\b|\bclutter\b", t):
        return R("clutter_files", {})

    # ------------------------------------------------------------------ smart home
    import smart_home as sh
    if re.search(r"\b(is|are)\b.*\b(hub|gateway)\b.*\b(online|connected|receiving)\b|\bsmart hub\b.*\bonline\b", t):
        return R("hub_status", {})
    if re.search(r"\bhigh.power\b|\bappliances? (were )?left running\b|\bleft running\b", t):
        return R("home_state", {"all": True})
    if re.search(r"\b(all|every)\b.*\b(electrical )?(domestic )?(switches|relays|plugs|power)\b", t) and re.search(r"\b(isolate|off|cut|shut)\b", t):
        return R("home_power_all_off", {})
    if re.search(r"\b(all|every)\b.*\blights?\b", t) and not phone_ctx:
        return R("lights_all_off" if _state(t) == "off" else "lights_all_on", {})
    smart_target = sh.match_entity(t)
    smart_words = re.search(r"\b(light|lights|lamp|fan|plug|relay|switch|outlet|socket|bulb)\b", t)
    control_verb = re.search(r"\b(turn|switch|set|dim|activate|deactivate|power|shut|cut|extinguish|kill|start|stop|toggle|enable|disable|"
                             r"light up|bring up|isolate|put)\b", t) or re.search(r"\b(on|off)$", t)
    # A fan with a speed / percentage / "maximum" is a speed command ("fan speed 50 percent", "set the fan to 50 percent",
    # "put the fan on maximum"), never an on/off or a light-dim.
    if smart_target and smart_target.startswith("fan.") and not phone_ctx and re.search(r"\b(speed|level|percent|maximum|max|highest)\b|%", t) \
            and not re.search(r"\b(is|are)\b.*\b(on|off|active|running|working|turned)\b|\bcheck if\b", t):
        return R("fan_speed", {"entity": smart_target, "percent": 100 if re.search(r"\b(maximum|max|highest)\b", t) else _num(t, 100)})
    if smart_target and not phone_ctx and not re.search(r"\b(flashlight|torch)\b", t) and (control_verb or re.search(r"\b(is|are)\b.*\b(on|off|active|running)\b|\bcheck if\b", t)):
        if re.search(r"\b(is|are)\b.*\b(on|off|active|running|working|turned)\b", t) or re.search(r"\bcheck if\b", t):
            return R("home_state", {"entity": smart_target})
        if smart_target.startswith("fan.") and re.search(r"\b(speed|maximum|max|highest|level)\b", t):
            return R("fan_speed", {"entity": smart_target, "percent": 100 if re.search(r"maximum|max|highest", t) else _num(t, 100)})
        if re.search(r"\bdim\b|\bpercent\b|%", t) and smart_target.startswith("light."):
            return R("light_dim", {"entity": smart_target, "percent": _num(t, 50)})
        domain = smart_target.split(".")[0]
        if domain == "switch" and re.search(r"\b(toggle|flip)\b", t):
            return R("plug_toggle", {"entity": smart_target})
        state = _state(t)
        if domain == "switch":
            return R("plug_on" if state == "on" else "plug_off", {"entity": smart_target})
        if domain == "fan":
            return R("fan_on" if state == "on" else "fan_off", {"entity": smart_target})
        if domain == "climate":
            return R("ac_on", {"entity": smart_target})
        return R("light_on" if state == "on" else "light_off", {"entity": smart_target})
    if re.search(r"\bnight light\b|\bblue light\b", t):
        return R("night_light", {"state": "off" if re.search(r"\b(off|disable)\b", t) else "on"})
    if smart_words and not phone_ctx and re.search(r"\b(is|are)\b.*\b(on|off|active|running|working|turned|lit)\b", t):
        return R("home_state", {"word": smart_words.group(1)})
    if smart_words and not phone_ctx and re.search(r"\b(turn|switch|set|activate|shut|cut|extinguish|dim|power)\b", t):
        # A device word but no known name: ask instead of guessing a device.
        return R("smart_unknown", {"word": smart_words.group(1)})

    # ------------------------------------------------------------------ docker
    if re.search(r"\bdocker\b|\bcontainers?\b|\bcompose\b", t) or re.search(r"\b(redis|mysql)\b", t):
        name = _docker_name(t)
        if re.search(r"\bstop (all|every)\b.*\b(docker )?containers?\b", t):
            return R("docker_stop_all", {})
        if re.search(r"\b(prune|clean ?up|remove)\b.*\bnetworks?\b|\bprune the docker network\b", t):
            return R("docker_prune_network", {})
        if re.search(r"\b(clean ?up|prune|remove|delete)\b.*\b(unused )?(docker )?images?\b", t):
            return R("docker_prune_images", {})
        if re.search(r"\brebuild\b", t):
            return R("docker_rebuild", {"name": name})
        if re.search(r"\blogs?\b", t):
            return R("docker_logs", {"name": name})
        if re.search(r"\b(resource|stats|usage|cpu|memory)\b", t):
            return R("docker_stats", {})
        single_container = bool(re.search(r"\bcontainer\b", t)) and not re.search(
            r"\b(all|every|everything|whole|entire)\b|\bcontainers\b|\bstack\b|\bcompose\b", t)
        if re.search(r"\brestart\b", t):
            return R("docker_restart", {"name": name or ("" if single_container else "database")})
        if re.search(r"\b(check|is|are)\b.*\b(mysql|redis|postgres|mongo|database|sandbox)\b.*\b(running|up|alive)\b|\bis my\b.*\bcontainer\b.*\brunning\b", t):
            return R("docker_container_status", {"name": name})
        if re.search(r"\b(check|show|list)\b.*\b(running )?(docker )?containers\b|\bwhat containers\b|\brunning docker\b", t):
            return R("docker_status", {})
        if (name or single_container) and re.search(r"\b(stop|shut|kill|halt|take down)\b", t):
            return R("docker_container_stop", {"name": name})      # one container: never "stop everything"
        if re.search(r"\bcontainers\b", t) and name in ("backend", "frontend", "") and re.search(r"\b(spin up|start|run|boot|launch|bring up)\b", t):
            return R("docker_up", {})
        if (name or single_container) and re.search(r"\b(spin up|start|run|boot|launch|bring up)\b", t):
            return R("docker_container_start", {"name": name})
        if re.search(r"^(start|launch|open|run|boot up)( my)? docker( desktop| engine)?$", t):
            return R("docker_start_engine", {})
        if re.search(r"\b(stop|shut ?down|take down)\b", t):
            return R("docker_down", {})
        if re.search(r"\b(spin up|start|run|bring up|launch)\b|\bdocker.compose\b", t):
            return R("docker_up", {})

    # ------------------------------------------------------------------ laptop system power
    if re.search(r"\bis (my|the) (phone|mobile|smartphone|vivo)\b.*\block(ed)?\b|\bphone\b.*\b(locked|unlocked)\b.*\bright now\b", t):
        return R("phone_lock_state", {})
    if re.search(r"\bis (the|my) (laptop|computer|pc|workstation)\b.*\block(ed)?\b|\blocked right now\b", t):
        return R("laptop_lock_state", {})
    if re.search(r"\bwake up\b.*\b(workstation|laptop|computer|pc)\b", t):
        return R("wake_laptop", {})
    if re.search(r"\block\b", t) and not re.search(r"\b(unlock|block|clock)\b", t):
        return R("lock_phone" if dev == "phone" else "lock_laptop", {})
    if re.search(r"\b(sleep|suspend|hibernate)\b", t) and dev == "laptop" and not re.search(r"\bscreen\b", t):
        return R("sleep_agent", {})
    if re.search(r"\b(shut ?down|power off|turn off)\b.*\b(computer|laptop|pc|workstation)\b|\bshut ?down (my |the )?(computer|laptop|pc|workstation)\b|^shut ?down$", t) \
            and not re.search(r"\b(monitor|screen|display|plug|switch|relay)\b", t):
        return R("shutdown_laptop", {})
    if re.search(r"\b(restart|reboot)\b", t) and dev == "laptop":
        return R("reboot_laptop", {})
    if re.search(r"\b(log|sign) (me )?out\b", t) and "gateway" not in t:
        return R("logout_laptop", {})
    if re.search(r"\b(turn off|switch off|blank)\b.*\b(monitor|screen|display)\b", t) and dev == "laptop":
        return R("monitor_off", {})

    # ------------------------------------------------------------------ volume / brightness / display / media
    if re.search(r"\balarm volume\b", t):
        return R("alarm_volume_set", {"percent": _num(t, 80)})
    if re.search(r"\bdo not disturb\b|\bdnd\b|\bcompletely quiet\b", t):
        off = re.search(r"\b(off|disable|end|stop)\b", t) and not re.search(r"\bturn on\b", t)
        return R("dnd_off" if off else "dnd_on", {})
    if re.search(r"\bringer\b.*\bsilent\b|\bsilent mode\b|\bsilent\b.*\bringer\b", t) and not re.search(r"\b(exit|out of|leave)\b", t):
        return R("ringer_silent", {})
    if re.search(r"\bvibrate mode\b|\bon vibrate\b", t):
        return R("ringer_vibrate", {})
    if re.search(r"\b(exit|out of|leave|take)\b.*\bsilent\b|\bmake my phone loud\b|\bring(er)? (back )?on\b", t):
        return R("ringer_normal", {})
    if re.search(r"\bunmute\b", t):
        return R("unmute_volume" if dev == "phone" else "laptop_unmute", {})
    if re.search(r"\bmute\b", t) and not re.search(r"\bunmute\b", t):
        return R("mute_volume" if dev == "phone" else "laptop_mute", {})
    if re.search(r"\bvolume\b", t):
        pct = _num(t)
        if re.search(r"\b(max|maximum|full|highest)\b", t):
            return R("max_volume" if dev == "phone" else "laptop_volume_set", {"percent": 100})
        if pct is not None and re.search(r"\b(set|to|at)\b|%|percent", t):
            return R("volume_set" if dev == "phone" else "laptop_volume_set", {"percent": pct})
        if re.search(r"\b(down|lower|decrease|reduce|quieter|softer)\b", t):
            return R("volume_down" if dev == "phone" else "laptop_volume_down", {})
        if re.search(r"\b(up|raise|increase|louder|higher)\b", t):
            return R("volume_up" if dev == "phone" else "laptop_volume_up", {})
    if re.search(r"\bbrightness\b|\bdim\b.*\b(display|screen|panel)\b|\b(display|screen) panel\b", t) and not re.search(r"\blight\b.*\b(bedroom|living|desk|lamp)", t):
        pct = _num(t)
        is_set = pct is not None and re.search(r"\b(set|to|at)\b|%|percent", t)
        if is_set:
            return R("brightness_set" if dev == "phone" else "laptop_brightness_set", {"percent": pct})
        if re.search(r"\b(max|maxim\w+|brightest|full|raise|increase|up)\b", t):
            return R("max_brightness" if dev == "phone" else "laptop_brightness_set", {"percent": 100})
        if re.search(r"\b(dim|lower|reduce|decrease|down|darker)\b", t):
            return R("min_brightness" if dev == "phone" else "laptop_brightness_set", {"percent": 25})
    if re.search(r"\bnight light\b|\bblue light\b", t):
        return R("night_light", {"state": "off" if re.search(r"\b(off|disable)\b", t) else "on"})
    if re.search(r"\bcontrast\b", t):
        return R("display_contrast", {})
    if re.search(r"\breset\b.*\bdisplay\b", t):
        return R("display_reset", {})
    if re.search(r"\bdark mode\b|\bnight mode\b", t):
        return R("dark_mode", {"state": "off" if re.search(r"\b(off|disable)\b", t) else "on"})
    if re.search(r"\beye (protection|comfort)\b|\breading mode\b", t):
        return R("eye_protection", {})
    if re.search(r"\bscreen timeout\b|\bscreen off time\b", t):
        return R("screen_timeout", {"minutes": _num(t, 2)})
    if re.search(r"\bkeep\b.*\b(screen|display)\b.*\bawake\b|\bscreen\b.*\bstay (on|awake)\b", t):
        return R("keep_awake", {"state": "off" if re.search(r"\b(stop|allow|let)\b", t) else "on"})
    if re.search(r"\bwake (up )?(my )?(phone|mobile)\b.*\bscreen\b|\bwake up my phone\b", t):
        return R("wake_screen", {})
    if re.search(r"\bscreen\b.*\b(turned )?(off|on)\b.*\bright now\b", t) and phone_ctx:
        return R("phone_screen_state", {})

    # media
    if re.search(r"\bwhat song\b|\bwhat'?s playing\b|\bsong is playing\b|\bnow playing\b", t):
        return R("now_playing", {})
    if re.search(r"\b(next|skip)\b.*\b(song|track)\b|\bskip this\b|\bnext track\b", t):
        return R("phone_media_next" if dev == "phone" else "media_next", {})      # on the phone when you speak on the phone
    if re.search(r"\b(previous|last|go back)\b.*\b(song|track)\b", t):
        return R("phone_media_prev" if dev == "phone" else "media_prev", {})
    if re.search(r"\b(pause|resume|play|continue)\b.*\b(music|playback|song|media|track)\b|\bresume playback\b|\bpause the music\b", t):
        return R("media_play_pause", {})

    # ------------------------------------------------------------------ phone sensors / data
    if re.search(r"\bmissed calls?\b", t):
        return R("missed_calls", {})
    if re.search(r"\bnotifications?\b|\bphone alerts?\b|\bsystem alerts?\b", t) and phone_ctx or re.search(r"\b(read|check|summari[sz]e)\b.*\b(notifications?|alerts?)\b", t):
        if re.search(r"\bclear\b|\bdismiss\b", t):
            return R("clear_notifications", {})
        return R("read_notifications", {"app": "whatsapp" if "whatsapp" in t else "", "summarize": bool(re.search(r"summari[sz]e", t))})
    if re.search(r"\b(sms|text messages?)\b|\b(latest|last|new) texts?\b(?! (terms|file|document|phrase))", t) and re.search(r"\b(read|latest|last|who sent|just got|again|unread)\b", t) and "translate" not in t:
        return R("read_sms", {})
    if re.search(r"\b(location|gps)\b.*\b(sensors?|setting|tracking|services?)\b", t):
        if re.search(r"\b(turn off|disable|switch off|stop)\b", t):
            return R("location_settings", {})
        return R("location_status", {})
    if re.search(r"\bbattery\b", t) and re.search(r"\b(full|hits full)\b.*\b(alert|tell|announce)|\balert\b.*\bfull\b"
                                                r"|\b(tell|let me know|notify)\b.*\bwhen\b.*\bfull\b", t):
        return R("battery_full_alert_on", {})
    if re.search(r"\b(charge|battery)\b.*\b(gain|gained|last hour|over the last)\b|\bhow much charge\b", t):
        return R("battery_history", {})
    if re.search(r"\bbattery\b|\bcharging\b|\bcharge level\b", t):
        # Words in the sentence win ("my laptop battery"); otherwise the device you are speaking on.
        return R("get_battery" if dev == "phone" else "laptop_battery", {})
    if re.search(r"\bwi.?fi\b", t) and phone_ctx or re.search(r"\bwi.?fi\b", t) and re.search(r"^is my", t):
        return R("check_wifi", {})
    if re.search(r"\bsignal\b|\bnetwork strength\b", t):
        return R("check_signal", {})
    if re.search(r"\b(internal )?storage\b.*\b(metrics?|usage|left|space)\b", t) and phone_ctx:
        return R("phone_storage", {})
    if re.search(r"\bvibrate\b|\bbuzz\b", t):
        return R("vibrate", {"seconds": _num(t, 1) if re.search(r"second", t) else 0.4})
    if re.search(r"\b(pulse|blink|strobe)\b.*\b(flashlight|torch)\b|\b(flashlight|torch)\b.*\b(pulse|briefly|for a few seconds)\b", t):
        return R("toggle_flashlight", {})
    if re.search(r"\b(flash|strobe|blink)\b.*\b(led|light|camera)\b|\bcamera led\b", t):
        return R("camera_led", {})
    if re.search(r"\b(flashlight|torch)\b", t):
        return R("flashlight_off" if re.search(r"\b(off|disable)\b", t) else "flashlight_on", {})
    if re.search(r"\blocation (tracking )?(setting|sensors?|service)\b", t) or re.search(r"\b(location|gps)\b.*\b(sensor|setting)\b", t):
        if re.search(r"\b(turn off|disable|switch off|stop)\b", t):
            return R("location_settings", {})
        return R("location_status", {})
    if re.search(r"\blocation history\b|\bwhere (have|was) i been\b", t):
        return R("location_history", {})
    if re.search(r"\b(is|check if)\b.*\bphone\b.*\bnear\b.*\blaptop\b|\bphone is near\b", t):
        return R("phone_near_laptop", {})
    if re.search(r"\bpanic\b|\bemergency (beacon|siren)\b", t):
        return R("panic_beacon", {"seconds": 60})
    if re.search(r"\bemergency alarm\b", t):
        return R("ring_phone", {"seconds": 60})
    if re.search(r"\b(is|check if|check whether)\b.*\b(location|gps)\b.*\b(on|off|enabled|disabled|active|working|turned)\b", t):
        return R("location_status", {})
    if re.search(r"\b(find|locate)\s+(my|the)\s+(lost |missing |misplaced )?(phone|mobile|cell ?phone)\b|\bring\b.*\bphone\b|\bphone\b.*\bring out\b", t) \
            or (re.search(r"\b(ring|find|locate)\b", t) and DEVICE_NAME_HOOK and DEVICE_NAME_HOOK(t) == "phone"):      # "ring my vivo" — a device's name is enough
        return R("ring_phone", {"seconds": 30})
    if re.search(r"\bwhere\b.*\b(phone|mobile)\b|\b(phone|mobile)\b.*\b(location|coordinates|gps)\b|\bdictate my (mobile )?location\b|\bgps coordinates\b", t):
        return R("phone_where", {})
    # The LAPTOP's location. Only clear forms, so "where is my project folder on my laptop" is not hijacked.
    if (re.search(r"\bwhere(?: is|'s|s| s) (my|the|this) (laptop|computer|pc|notebook)\b|\b(laptop|computer|pc|notebook)('s)? (location|coordinates|gps|position)\b"
                  r"|\b(location|coordinates|gps|position) of (my|the|this) (laptop|computer|pc|notebook)\b"
                  r"|\b(locate|find) (my|the) (lost |missing )?(laptop|computer|pc|notebook)\b", t)
            and not re.search(r"\b(phone|mobile)\b", t)):
        return R("laptop_where", {})
    # "Where am I?" with no device named: the location of the device you are speaking on (a named device is handled above).
    if re.search(r"\bwhere am i\b|\bwhere are we\b|\bwhere exactly am i\b|\bwhat('?s| is) my (current |exact )?(location|position|address)\b"
                 r"|\bwhat (city|town|area|place) (am i|are we) in\b|\btell me my (current )?location\b", t):
        return R("phone_where" if dev == "phone" else "laptop_where", {})
    if re.search(r"\bmoving\b|\baccelerometer\b|\bmotion\b", t) and phone_ctx:
        return R("get_accelerometer", {})
    if re.search(r"\b(announce|say)\b.*\b(caller|who is calling|incoming call)", t):
        return R("call_announce_off" if re.search(r"\b(stop|don't|no)\b", t) else "call_announce_on", {})
    if re.search(r"\bscreen\b.*\b(turned )?off\b", t) and phone_ctx:
        return R("phone_screen_state", {})

    # ------------------------------------------------------------------ laptop capture / files / apps
    if re.search(r"\b(look through|what (do you|can you) see|describe|who is|anyone)\b.*\b(webcam|camera)\b|\b(what|show me what)\b.*\b(camera|webcam) (sees|see)\b|\bshow me what my\b.*\bcamera\b", t):
        return R("describe_webcam", {})
    if re.search(r"\b(describe|read|what'?s on)\b.*\b(screen)\b", t) and not phone_ctx:
        return R("describe_screen", {})
    if re.search(r"\b(picture|photo|snap)\b.*\broom\b|\bsecure (the )?perimeter\b", t):
        return R("secure_perimeter", {})
    if re.match(r"^(open|launch|start)\b", t) and re.search(r"\bcamera\b", t) and not re.search(r"\b(photo|picture|snap|take|capture|webcam|record)\b", t):
        return R("open_app_phone" if dev == "phone" else "open_app_laptop", {"app_name": "camera"})     # the Camera APP, not a webcam photo
    if re.search(r"\b(webcam|camera|photo|snap)\b", t) and not phone_ctx:
        return R("capture_webcam", {})
    if re.search(r"\bscreenshots?\b|\bcapture\b.*\bscreen\b|\bscreen ?cap", t):
        if re.search(r"\brename\b", t):
            m = re.search(r"\bto\s+([\w\- ]+)$", t)
            return R("rename_latest_screenshot", {"newname": (m.group(1).strip().replace(" ", "_") if m else "")})
        if re.search(r"\b(show|list|recent|my recent)\b", t):
            return R("recent_screenshots", {})
        # Speak on the phone -> a screenshot of the PHONE (saved to its gallery). Say "laptop screenshot" for the laptop.
        return R("phone_screenshot" if dev == "phone" else "capture_screen", {})
    if re.search(r"\brename\b", t):
        return R("rename_latest_screenshot", {"newname": (re.search(r"to\s+([\w\- ]+)$", t).group(1).strip().replace(" ", "_") if re.search(r"to\s+([\w\- ]+)$", t) else "")})
    if re.search(r"\b(empty|clear)\b.*\b(recycl\w*|trash)\b", t):
        return R("empty_recycle_bin", {})
    if re.search(r"\bbrowser cache\b|\bclear\b.*\bcache\b", t):
        return R("clear_browser_cache", {})
    if re.search(r"\bdelete\b.*\b(temp\w*|temporary)\b.*\bdownload", t):
        return R("delete_temp_downloads", {})
    if re.search(r"\b(temp|temporary)\b.*\b(files?|folder)\b|\bclear out temp", t):
        return R("clear_temp", {})
    if re.search(r"\b(clean|tidy|declutter)\b.*\b(laptop |local )?(drive|disk)\b", t):
        return R("clean_drive", {})
    if re.search(r"\b(blank|empty|new)\b.*\b(text )?(document|file)\b", t):
        return R("create_blank_text", {})
    if re.search(r"\b(convert|save|write|put)\b.*\b(text|thoughts?|this|that|note)\b.*\b(into |to )?(a )?(text )?file\b|\bto a (text )?file\b", t):
        return R("text_to_file", {})
    if re.search(r"\b(list|show)\b.*\b(files)\b.*\bdownloads?\b|\bfiles in my downloads\b", t):
        return R("list_downloads", {})
    if re.search(r"\b(compress|zip)\b.*\bfolder\b|\bcompress my\b", t):
        m = re.search(r"\b(?:my|the)\s+([a-z0-9_\-]+)\s+folder\b", t)
        return R("zip_folder", {"folder": m.group(1) if m else "logs"})
    if re.search(r"\bunzip\b|\bextract\b.*\b(download|zip)\b", t):
        return R("unzip_latest", {})
    if re.search(r"\bpath\b.*\b(workspace|project)\b|\bwhere is my (workspace|project)\b", t):
        return R("workspace_path", {})
    if re.search(r"\bconfig(uration)?\b.*\b(files?)\b|\benvironment files?\b|\.env\b", t):
        return R("show_env_files", {})
    if re.search(r"\bdocumentation\b|\bdocs\b", t) and re.search(r"\b(open|show|pull up|launch)\b", t):
        fw = re.search(r"\b(flask|spring boot|spring|gin|next\.?js|react|django|express|fastapi|vue|docker|python|java|go)\b", t)
        return R("open_docs", {"framework": fw.group(1) if fw else ""})
    if re.search(r"\bport\b", t) and re.search(r"\b(listening|open|running|check)\b", t):
        return R("check_port", {"port": numwords.extract_port(t, 8080)})
    if re.search(r"\b(kill|terminate|force close|end)\b.*\b(frozen|unresponsive|not responding|hung|stuck)\b|\bfrozen\b.*\b(process|app)\b", t):
        return R("kill_frozen_process", {})
    if re.search(r"\bshow (my )?desktop\b|\bsee my desktop\b|\bminimi[sz]e (all|everything)\b", t):
        return R("show_desktop", {})
    if re.search(r"\bclose\b.*\b(current|this|down)\b.*\b(window|application|app)\b|\bclose down my current\b", t):
        return R("close_window", {})
    if re.search(r"\bsave\b.*\b(editor|code|changes|file)\b", t) and re.search(r"\b(editor|open)\b", t):
        return R("save_file", {})
    if re.search(r"\bclose\b.*\b(vs ?code|editors?)\b", t):
        return R("close_editors", {})
    _FOLDERS = (("download", "downloads"), ("document", "documents"), ("desktop", "desktop"), ("picture", "pictures"), ("photo", "pictures"),
                ("music", "music"), ("video", "videos"), ("project", "project"), ("blueprint", "blueprints"))
    if re.search(r"\b(open|show|go to|navigate)\b.*\b(downloads?|documents?|desktop|pictures?|photos?|music|videos?|projects?|blueprints?)\b.*\b(folder|directory)\b"
                 r"|\b(open|show) my (downloads|documents|desktop|pictures|photos|music|videos|projects)$", t):
        folder = next((key for word, key in _FOLDERS if word in t), "project")
        return R("open_folder", {"folder": folder})
    if re.search(r"\bgit log\b|\bcommit log\b|\blatest commits?\b|\brecent commits?\b", t) and not re.search(r"\bcloud|server|github\b", t):
        return R("git_log", {})
    if re.search(r"\bgit push\b|\bpush (my )?(code|branch|changes)\b", t):
        return R("git_push", {})
    if re.search(r"\b(run|start|execute|kick off)\s+(the |my |all |our )?(unit |project |full |test )?(tests?|test suite)\b", t):
        return R("run_tests", {})
    if re.search(r"\b(run|start) (the |my )?build\b", t):
        return R("run_build", {})
    if re.search(r"\b(check|show|how much)\b.*\b(disk|storage|drive)\b.*\b(space|left|free)?\b", t) and dev == "laptop" and not phone_ctx:
        return R("check_disk", {})
    if re.search(r"\blaptop\b.*\b(ram|memory)\b", t):
        return R("check_memory", {})
    # Desktop tools stay on the laptop unless you NAME the phone ("open the terminal on my phone").
    if re.search(r"\bterminal\b|\bcommand prompt\b|\bpowershell\b|\bcmd\b", t) and re.search(r"\b(open|launch|start)\b", t):
        return R("open_app_phone", {"app_name": "terminal"}) if phone_ctx else R("open_terminal", {})
    # Spotify and the browser exist on both devices: use the one you are speaking on (or the one you name).
    if re.search(r"\bspotify\b|\bmusic player\b", t) and re.search(r"\b(open|launch|boot|start)\b", t):
        return R("open_app_phone", {"app_name": "Spotify"}) if dev == "phone" else R("open_spotify", {})
    if re.search(r"\bvs ?code\b|\bcode editor\b|\bvisual studio code\b|\b(the|my) editor\b|^(open|start|launch) editor$", t) and re.search(r"\b(open|launch|start|boot)\b", t):
        return R("open_app_phone", {"app_name": "VS Code"}) if phone_ctx else R("open_vscode", {})
    if re.search(r"^(open|launch|start|boot up)( my| the)? (web )?browser( on (my |the )?(phone|mobile))?$", t):
        return R("open_app_phone", {"app_name": "Chrome"}) if dev == "phone" else R("open_browser", {})

    # Phone health check, live translation mode, Google Maps searches / directions — never "app names".
    if re.search(r"\b(run|do|start|perform|check)\b.*\b(phone|mobile)\b.*\b(health|diagnostics?)\b|\b(phone|mobile) (health|diagnostics?)\b", t):
        return R("phone_diagnostics", {})
    if re.search(r"\b(stop|end|exit|turn off|leave)\b.*\btranslat(e|ion|ing|or)( mode)?\b|\btranslation mode off\b", t):
        return R("stop_translation_mode", {})
    if re.search(r"\b(start|begin|enter|activate|turn on|switch to)\b.*\b(live |continuous |two.way )?translat(e|ion|or)( mode)?\b", t) \
            and not re.search(r"\b(this|that|it|what|how)\b", t):
        return R("start_translation_mode", {})
    m = re.search(r"\b(directions?|navigate|navigation|route)\s+(?:me\s+)?to\s+(.+?)(?:\s+(?:on|from|using|in)\s+(?:my\s+|the\s+)?(?:phone|mobile|google maps|maps))?$", t)
    if m and (re.search(r"\b(open|show|start|launch)\b", t) or re.search(r"\b(on|in) (my |the )?(phone|mobile|google maps|maps)\b", t)):
        return R("open_maps_directions", {"destination": m.group(2).strip()})      # plain "directions to X" stays a spoken answer (get_directions)
    m = re.search(r"\bmaps?\s+(?:for|to find)\s+(?:a |an |the |some )?(.+?)(?:\s+(?:nearby|near me|around me|on (?:my )?phone))?$", t) \
        or re.search(r"\b(?:find|show|search for|look for)\s+(?:me\s+)?(?:the\s+)?(?:nearest|nearby|closest)\s+(.+?)\s+on\s+(?:my\s+)?(?:phone|mobile|google maps|maps)$", t)
    if m:
        return R("open_maps_search", {"query": m.group(1).strip()})

    # generic "open <app>"
    m = re.match(r"^(open|launch|start|boot up|run|fire up)\b\s+(.+)$", t)
    if m and not re.search(r"\b(research|recording|conversation|meeting|chat)\b", t):
        app = _app_name(t)
        if app and re.search(r"\b(routine|mode|tests?|check|protocol|sequence|diagnostics?|directions?|maps for|health|power cut|translation)\b", app):
            app = ""            # a request for something else, not an app: let the AI decide rather than launch a wrong app
        if app:
            return R("open_app_phone" if dev == "phone" else "open_app_laptop", {"app_name": app})

    # chat-like requests that should stay with the AI (return None)
    return None
