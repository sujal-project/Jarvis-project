"""
Handlers for everything the brain answers by itself (no device needed) plus
the smart-home actions. Each handler returns the sentence Jarvis says.
`ctx` is supplied by app.py (see make_ctx there) so this file has no Flask
dependency and can be tested on its own.
"""
import os
import re
import time
import socket
from datetime import datetime, timedelta
from concurrent.futures import ThreadPoolExecutor

import numwords
import settings_store as settings
import history
import memory
import ledger
import sysstats
import telemetry
import location_state
import integrations
import smart_home
import ui_payloads
import routines
import calendar_todo
import groq_client

_last_doc = {"title": "", "text": ""}


# ------------------------------------------------------------------ small helpers
def _fmt(ts, fmt="%d %b, %-I:%M %p"):
    return datetime.fromtimestamp(ts).strftime(fmt)


def _ago(ts):
    s = int(time.time() - ts)
    if s < 90:
        return "just now"
    if s < 5400:
        return f"{s // 60} minutes ago"
    if s < 172800:
        return f"{s // 3600} hours ago"
    return f"{s // 86400} days ago"


def _ok_text(res, default=""):
    """Sentence from a device result."""
    if not res:
        return "The device didn't answer in time, sir."
    if res.get("offline"):
        return res.get("error") or "That device isn't connected, sir."
    return res.get("speak") or (default if res.get("ok") else (res.get("error") or "That didn't work, sir."))


def period(text: str):
    """-> (start_ts, end_ts, label). Understands 'today', 'this week', 'this month',
    'last month', 'last/past N days', 'last hour'."""
    t = text.lower()
    now = datetime.now()
    midnight = now.replace(hour=0, minute=0, second=0, microsecond=0)
    n = numwords.extract_number(t)
    if "last hour" in t or "past hour" in t:
        return time.time() - 3600, time.time(), "the last hour"
    if "today" in t:
        return midnight.timestamp(), time.time(), "today"
    if re.search(r"last month", t):
        first_this = midnight.replace(day=1)
        first_last = (first_this - timedelta(days=1)).replace(day=1)
        return first_last.timestamp(), first_this.timestamp(), "last month"
    if re.search(r"(this|calendar) month", t):
        return midnight.replace(day=1).timestamp(), time.time(), "this month"
    if re.search(r"(this|past|last) week", t):
        return time.time() - 7 * 86400, time.time(), "the past week"
    m = re.search(r"(last|past|over the last|over the past)\s+([\w\- ]+?)\s+(days?|weeks?|months?)", t)
    if m:
        num = numwords.extract_number(m.group(2), 30) or 30
        unit = {"day": 1, "week": 7, "month": 30}[m.group(3).rstrip("s")]
        return time.time() - num * unit * 86400, time.time(), f"the last {num * unit} days"
    if "year" in t:
        return time.time() - 365 * 86400, time.time(), "this year"
    return time.time() - 30 * 86400, time.time(), "the last 30 days"


_TOPIC_NOISE = set("how many times often did i do you my the this that month week today past last year day days calendar "
                   "track study studied work worked working on about mention mentioned talk talked discuss discussed with have has "
                   "me to for in of and a an over jarvis sir hey is it at by or if as be so no we us up what when first time "
                   "learning language was were are am been being will would can could should may might must shall get got make made".split())
_SHORT_TECH = {"go", "c", "r", "ai", "ml", "js", "ts", "c#", "c++"}


def topic_words(text: str) -> list[str]:
    t = text.lower()
    t = re.sub(r"(this|calendar|last|past|over the last|over the past)\s+[\w\- ]*?(days?|weeks?|months?|year|hour)\b", " ", t)
    out = []
    for w in re.findall(r"[a-z][a-z+#.\-]*", t):
        if w in _TOPIC_NOISE:
            continue
        if len(w) < 3 and w not in _SHORT_TECH:
            continue
        if w.endswith("s") and len(w) > 4:
            w = w[:-1]
        if w not in out and w not in _TOPIC_NOISE:
            out.append(w)
    return out[:3]


def _parallel(fns):
    with ThreadPoolExecutor(max_workers=max(1, len(fns))) as pool:
        return list(pool.map(lambda f: f(), fns))


def _ui(ctx, source, payload, spoken):
    """Panels render only in the web portal; elsewhere give the spoken summary."""
    if source == "web-portal":
        ctx.set_ui(payload)
        return spoken
    return spoken + " (The full panel is on the web portal, sir.)"


# ------------------------------------------------------------------ server / cloud
def h_server(ctx, text, p, source, part="all"):
    return sysstats.spoken(part)


def h_ws_stats(ctx, text, p, source):
    c = sysstats.counters()
    devs = ctx.devices()
    return (f"Right now {len(devs)} device{'s are' if len(devs) != 1 else ' is'} connected ({', '.join(devs) or 'none'}). "
            f"Since the server started {sysstats.uptime_text()} ago: {c['connects']} connections, {c['disconnects']} disconnects, "
            f"{c['commands']} commands handled, {c['actions']} actions sent to devices and {c['results']} results received, sir.")


def h_connection_report(ctx, text, p, source):
    drops = sysstats.disconnects_since(24)
    devs = ctx.devices()
    if not drops:
        return f"No connection drops in the last 24 hours, sir. Online now: {', '.join(devs) or 'nothing'}."
    by = {}
    for ts, _k, room in drops:
        by[room] = by.get(room, 0) + 1
    last = max(d[0] for d in drops)
    return (f"{len(drops)} disconnection{'s' if len(drops) != 1 else ''} in the last 24 hours — " + ", ".join(f"{r}: {n}" for r, n in by.items())
            + f". The latest was {_ago(last)}. Online now: {', '.join(devs) or 'nothing'}, sir. (Only drops since the server last restarted are counted.)")


def h_cloud_logs(ctx, text, p, source):
    lines = sysstats.recent_logs(40, only_problems=False)
    if not lines:
        return "The server hasn't logged anything yet, sir."
    probs = [l for l in lines if l[1] in ("WARNING", "ERROR", "CRITICAL")]
    _last_doc.update(title="Server log", text="\n".join(f"{datetime.fromtimestamp(t):%H:%M:%S} {lv} {m}" for t, lv, m in lines))
    if probs:
        return f"{len(probs)} warnings or errors lately. Most recent: {probs[-1][2][:120]}"
    return "No warnings or errors in the recent log, sir. Latest line: " + lines[-1][2][:120]


def h_restart_server(ctx, text, p, source):
    ctx.schedule_exit()
    return "Restarting the brain now, sir. I'll be back in about a minute."


def h_neon(ctx, text, p, source, alerts=False):
    d = ledger.db_status()
    if not d.get("configured"):
        return "The Neon database isn't configured on the server, sir."
    errs = d.get("recent_errors", [])
    if not d.get("ok"):
        return f"Neon is not reachable, sir: {d.get('error', 'unknown error')}."
    if alerts:
        if not errs:
            return f"No database connection errors in the last 24 hours, sir. Neon answered in {d['ms']:.0f} milliseconds."
        return f"{len(errs)} database error{'s' if len(errs) != 1 else ''} in the last 24 hours. Latest: {errs[-1][1][:100]}."
    slow = " That's slow." if d["ms"] > 800 else ""
    return f"Neon is up, answering in {d['ms']:.0f} milliseconds with {d['connections']} active connections and {d['rows']} log rows.{slow}"


def h_ping_devices(ctx, text, p, source):
    rooms = ctx.devices()
    out = []

    def one(room):
        t0 = time.time()
        r = ctx.call_device(room, "ping", "ping", {}, timeout=8)
        return room, ((time.time() - t0) * 1000) if r and r.get("ok") else None
    for room, ms in _parallel([lambda r=r: one(r) for r in rooms]) if rooms else []:
        out.append(f"{room} {ms:.0f} ms" if ms is not None else f"{room} did not answer")
    d = ledger.db_status()
    if d.get("configured") and d.get("ok"):
        out.append(f"database {d['ms']:.0f} ms")
    if not out:
        return "No devices are connected, sir."
    return "Round-trip times: " + ", ".join(out) + "."


def h_cloud_latency(ctx, text, p, source):
    parts = [h_ping_devices(ctx, text, p, source)]
    if integrations.RENDER_PROXY_URL:
        parts.append(integrations.proxy_status())
    return " ".join(parts)


def h_ecosystem(ctx, text, p, source, tree=False):
    devs = ctx.devices()
    d = ledger.db_status()
    snap = sysstats.snapshot()
    neon = "not configured" if not d.get("configured") else ("up, %.0f ms" % d["ms"] if d.get("ok") else "unreachable")
    hub = "online" if smart_home.hub_online() else ("offline" if smart_home.configured() else "not set up")
    summary = (f"Laptop {'online' if 'laptop' in devs else 'offline'}, phone {'online' if 'phone' in devs else 'offline'}; "
               f"server CPU {snap.get('cpu', 0):.0f}%, RAM {snap.get('ram_percent', 0):.0f}%; database {neon}; smart home hub {hub}. "
               "The web portal has no live connection to listen on — it only talks when you use it, sir.")
    if tree:
        payload = ui_payloads.diagnostic_tree(devs, d, "")
        lines = ["Web portal → Render proxy → AWS brain", f"├─ laptop agent: {'online' if 'laptop' in devs else 'offline'}",
                 f"├─ phone app: {'online' if 'phone' in devs else 'offline'}", f"├─ Neon database: {neon}", f"└─ smart home hub: {hub}"]
        _last_doc.update(title="Diagnostic tree", text="\n".join(lines))
        return _ui(ctx, source, payload, "Diagnostic tree is on screen, sir. " + summary) if source == "web-portal" else summary
    return summary


def h_device_online(ctx, text, p, source):
    room = p.get("device", "laptop")
    d = ctx.find_device(text, room)                     # a paired device named in the sentence ("is the office laptop connected")
    if d:
        return f"Yes, {d['name']} is connected, sir." if d["online"] else f"No, {d['name']} isn't connected right now, sir — last seen {d['ago']}."
    online = room in ctx.devices()
    name = "Your laptop" if room == "laptop" else "Your phone"
    return f"Yes, {name.lower()} is connected, sir." if online else f"No, {name.lower()} isn't connected right now, sir."


def h_device_count(ctx, text, p, source):
    return ctx.describe_devices()


def h_refresh_socket_map(ctx, text, p, source):
    for room in ("laptop", "phone"):
        ctx.emit(room, "reregister", {})
    time.sleep(1.2)
    return "Socket map refreshed, sir. " + h_device_count(ctx, text, p, source)


def h_reset_link(ctx, text, p, source):
    if "laptop" not in ctx.devices():
        return "The laptop isn't connected, sir, so there's no link to reset."
    ctx.emit("laptop", "reconnect_link", {})
    return "Resetting the laptop's link to the hub, sir. It should be back in a few seconds."


def h_phone_near_laptop(ctx, text, p, source):
    ips = ctx.device_ips()
    if "phone" not in ips or "laptop" not in ips:
        return "I need both devices online to compare them, sir."
    if ips["phone"] == ips["laptop"]:
        return "Yes, sir — both are connecting from the same network address, so the phone is almost certainly at the same place as the laptop."
    return "No, sir — the phone and laptop are connecting from different network addresses, so the phone is likely elsewhere (or on mobile data)."


# ------------------------------------------------------------------ phone location
def _fresh_location(ctx):
    r = ctx.call_device("phone", "get_location", "where is my phone", {}, timeout=15)
    if r and r.get("ok") and r.get("lat") is not None:
        location_state.save(r["lat"], r["lon"])
        return r["lat"], r["lon"], True
    last = location_state.get()
    return (last["lat"], last["lon"], False, last["timestamp"]) if last else None


def h_phone_where(ctx, text, p, source):
    loc = _fresh_location(ctx)
    if not loc:
        return "I don't have a location for the phone yet, sir, and it isn't answering."
    lat, lon, fresh = loc[0], loc[1], loc[2]
    place = integrations.reverse_geocode(lat, lon)
    when = "right now" if fresh else f"as of {_ago(loc[3])}"
    return f"Your phone is {when} near {place or f'{lat:.4f}, {lon:.4f}'}. Coordinates {lat:.4f}, {lon:.4f}."


def h_laptop_where(ctx, text, p, source):
    """The laptop's location. Windows Location gives a precise fix; if it is switched off the laptop falls back to an
    estimate from its internet connection, which is only city-level, and we SAY so instead of pretending to be exact."""
    r = ctx.call_device("laptop", "laptop_location", "where is my laptop", {}, timeout=25)
    if not r or not r.get("ok") or r.get("lat") is None:
        return _ok_text(r, "I couldn't work out where the laptop is, sir.")
    lat, lon = r["lat"], r["lon"]
    if r.get("method") == "ip":
        place = r.get("place") or integrations.reverse_geocode(lat, lon)
        return (f"Your laptop appears to be in {place or f'{lat:.2f}, {lon:.2f}'}, sir. That is only an estimate from its internet "
                "connection, so it can be several kilometres off. Turn on Windows location for an exact answer.")
    place = integrations.reverse_geocode(lat, lon)
    return f"Your laptop is right now near {place or f'{lat:.4f}, {lon:.4f}'}. Coordinates {lat:.4f}, {lon:.4f}."


def h_phone_pin(ctx, text, p, source):
    loc = _fresh_location(ctx)
    if not loc:
        return "I don't have a location for the phone, sir."
    import maps
    url = maps.maps_link(loc[0], loc[1])
    r = ctx.call_device("laptop", "open_url", "open pin", {"url": url}, timeout=10)
    return "I've opened your phone's location on the laptop screen, sir." if r and r.get("ok") else _ok_text(r)


def h_location_history(ctx, text, p, source):
    hist = location_state.history(48)
    if not hist:
        return "I have no location history yet, sir. It builds up while the phone app is connected."
    first, last = hist[0], hist[-1]
    place = integrations.reverse_geocode(last["lat"], last["lon"])
    return (f"{len(hist)} location points in the last 48 hours. The first was {_ago(first['timestamp'])}; the latest {_ago(last['timestamp'])}"
            + (f", near {place}" if place else "") + ", sir.")


# ------------------------------------------------------------------ storage
def h_storage_all(ctx, text, p, source, low_only=False):
    def laptop():
        return ctx.call_device("laptop", "check_disk", text, {}, timeout=10)

    def phone():
        return ctx.call_device("phone", "phone_storage", text, {}, timeout=10)
    lr, pr = _parallel([laptop, phone])
    s = sysstats.snapshot()
    parts, low = [], []
    if lr and lr.get("ok"):
        pct = lr["free"] * 100 // max(lr["total"], 1)
        parts.append(lr["speak"])
        if pct < 10:
            low.append("laptop")
    else:
        parts.append("The laptop didn't report storage.")
    if pr and pr.get("ok"):
        parts.append(pr["speak"])
        if pr.get("free_pct", 100) < 10:
            low.append("phone")
    else:
        parts.append("The phone didn't report storage.")
    if s.get("available"):
        parts.append(f"Cloud server: {sysstats.human(s['disk_free'])} free ({100 - s['disk_percent']:.0f}%).")
        if s["disk_percent"] > 90:
            low.append("cloud server")
    if low_only:
        return (f"Yes, sir — {', '.join(low)} {'is' if len(low) == 1 else 'are'} running low. " if low else "No, sir, nothing is running low. ") + " ".join(parts)
    return " ".join(parts)


def h_storage_optimize(ctx, text, p, source):
    n = memory.purge_old_memories()
    up = "/data/uploads"
    freed = 0
    if os.path.isdir(up):
        cutoff = time.time() - 30 * 86400
        for f in os.listdir(up):
            fp = os.path.join(up, f)
            if os.path.isfile(fp) and os.path.getmtime(fp) < cutoff:
                freed += os.path.getsize(fp)
                os.remove(fp)
    return f"Cloud cleanup done, sir: removed {n} expired memories and {sysstats.human(freed)} of old uploads."


# ------------------------------------------------------------------ memory tools
def h_memory_count(ctx, text, p, source):
    start, end, label = period(text)
    n = memory.count_between(start, end)
    return f"You have {n} conversation entries from {label}, sir. Memory holds {memory.total_count()} records in total."


def h_memory_topic_count(ctx, text, p, source):
    start, end, label = period(text)
    words = topic_words(text)
    if not words:
        return "Tell me what topic to count, sir — for example 'how many times did I mention Docker this month'."
    hits, days = memory.count_matching(words, start, end)
    if hits == 0 and len(words) > 1:
        for w in words:
            h2, d2 = memory.count_matching([w], start, end)
            if h2:
                hits, days, words = h2, d2, [w]
                break
    topic = " ".join(words)
    if not hits:
        return f"I found no mention of {topic} in {label}, sir."
    return f"You mentioned {topic} {hits} time{'s' if hits != 1 else ''} across {days} different day{'s' if days != 1 else ''} in {label}, sir."


def h_memory_top_topics(ctx, text, p, source):
    days = int(p.get("days") or 30)
    top = memory.top_topics(days, 6)
    if not top:
        return f"I don't have enough conversation from the last {days} days to rank topics, sir."
    return f"Over the last {days} days you've talked about most: " + ", ".join(f"{w} ({n})" for w, n in top) + "."


def h_memory_timeline(ctx, text, p, source):
    rows = memory.timeline(["milestone", "finished", "completed", "deployed", "launched", "shipped", "released", "started building", "milestone"], 6)
    if not rows:
        return "I found no project milestones in your memory yet, sir. Mention them as you reach them and I'll keep the timeline."
    _last_doc.update(title="Milestone timeline", text="\n".join(f"{r['date_str']}: {r['text']}" for r in rows))
    return "Milestones: " + " ".join(f"{r['date_str']} — {r['text'][:80]}." for r in rows)


def h_milestones_summary(ctx, text, p, source):
    rows = memory.timeline(["milestone", "finished", "completed", "deployed", "launched", "shipped", "released"], 8)
    if not rows:
        return "There are no milestones in memory yet, sir."
    summary = groq_client.simple("Summarize these project milestones in two short spoken sentences.", "\n".join(f"{r['date_str']}: {r['text']}" for r in rows), 90)
    return summary or h_memory_timeline(ctx, text, p, source)


def h_memory_first_mention(ctx, text, p, source):
    words = topic_words(p.get("query") or text)
    hit = memory.first_mention(words)
    if not hit:
        return f"I don't see {' '.join(words) or 'that'} anywhere in memory, sir."
    return f"The first time you mentioned {' '.join(words)} was {hit['date_str']}: “{hit['text'][:100]}”."


def h_memory_protect(ctx, text, p, source):
    midnight = datetime.now().replace(hour=0, minute=0, second=0, microsecond=0).timestamp()
    n = memory.protect_since(midnight)
    return f"Protected {n} of today's conversation entries from the automatic cleanup, sir." if n else "There was nothing new from today to protect, sir."


def h_memory_purge_report(ctx, text, p, source):
    days = 30 if re.search(r"month", text.lower()) else 1
    r = memory.purge_report(days)
    last = f"The last cleanup ran {_ago(r['last_run'])}." if r["last_run"] else "The cleanup hasn't run since I started recording."
    scope = "this month" if days == 30 else "today"
    return (f"{'It deleted ' + str(r['deleted']) + ' old entries' if r['deleted'] else 'It deleted nothing'} {scope}, sir. "
            f"Retention is {r['retention_days']} days, so anything older is removed at midnight (protected entries are kept). {last}")


def h_memory_purge_now(ctx, text, p, source):
    n = memory.purge_old_memories()
    return f"Cleanup finished, sir — {n} entr{'ies' if n != 1 else 'y'} older than {memory.RETENTION_DAYS} days removed."


def h_memory_backup(ctx, text, p, source):
    path = memory.backup()
    return f"Memory backed up to {os.path.basename(path)} on the server, sir ({memory.total_count()} records)."


def h_memory_integrity(ctx, text, p, source):
    r = memory.integrity()
    if r["ok"]:
        oldest = f" Oldest record: {_fmt(r['oldest'], '%d %b %Y')}." if r["oldest"] else ""
        return f"Memory is intact, sir: {r['records']} records, every one with text and a valid timestamp.{oldest}"
    bad = []
    if r["missing_timestamp"]:
        bad.append(f"{r['missing_timestamp']} without a timestamp")
    if r["future_timestamp"]:
        bad.append(f"{r['future_timestamp']} dated in the future")
    if r["empty_text"]:
        bad.append(f"{r['empty_text']} empty")
    return f"Memory has problems, sir: {', '.join(bad)} out of {r['records']} records."


def h_lifetime_storage(ctx, text, p, source):
    import lifetime_memory
    return lifetime_memory.status_summary() + f" The rolling memory folder is {sysstats.human(memory.folder_size_bytes())}."


# ------------------------------------------------------------------ audit ledger
def h_who_logged(ctx, text, p, source):
    rows = ledger.events_since(24, 8)
    if not rows:
        return "No access events in the last 24 hours, sir." if os.getenv("NEON_DATABASE_URL") else "The audit database isn't configured, sir."
    ok = sum(1 for r in rows if r[3])
    bad = len(rows) - ok
    last = rows[0]
    return (f"{len(rows)} recent events today: {ok} verified, {bad} denied. Latest: {last[2]} from {last[1]} at {last[0]:%-I:%M %p}, "
            f"{'verified' if last[3] else 'denied'}.")


def h_ledger_failed(ctx, text, p, source):
    rows = ledger.events_since(24 * 7, 20, only_failed=True)
    if not rows:
        return "No failed entry attempts in the last 7 days, sir."
    web = [r for r in rows if "web" in (r[1] or "")]
    by_src = {}
    for r in rows:
        by_src[r[1]] = by_src.get(r[1], 0) + 1
    return (f"{len(rows)} failed attempts in the last 7 days — " + ", ".join(f"{s}: {n}" for s, n in by_src.items())
            + f". Most recent: {rows[0][0]:%d %b at %-I:%M %p} on {rows[0][1]}, sir.")


def h_ledger_last_login(ctx, text, p, source):
    r = ledger.last_verified()
    if not r:
        return "I have no verified login on record, sir."
    return f"Your last verified access was {r[0]:%A %d %B at %-I:%M %p}, from {r[1]}, sir."


def h_ledger_count(ctx, text, p, source):
    n = ledger.count_verified_today()
    return f"{n} verified access event{'s' if n != 1 else ''} so far today, sir."


def h_ledger_suspicious(ctx, text, p, source):
    rows = ledger.failure_clusters(2, 24 * 7)
    if not rows:
        return "Nothing suspicious, sir — no source has repeated failures in the last 7 days. (I only store hashed addresses, not real IPs.)"
    return (f"{len(rows)} source{'s' if len(rows) != 1 else ''} with repeated failed attempts, sir: "
            + "; ".join(f"{r[0][:8]} on {r[1]} failed {r[2]} times, last {r[3]:%d %b %H:%M}" for r in rows[:3]) + ". Addresses are hashed, so I can't show the real IP.")


def h_ledger_locations(ctx, text, p, source):
    rows = ledger.geo_summary(7)
    if not rows:
        return "I have no login locations yet, sir. The web portal now records the visitor's country and city, so they'll appear from the next visit."
    return "Access locations this week: " + ", ".join(f"{g or 'unknown'} ({n})" for g, n, _t in rows) + "."


def h_ledger_export(ctx, text, p, source):
    txt = ledger.export_text()
    n = max(0, txt.count("\n"))
    _last_doc.update(title="Login ledger", text=txt)
    import base64
    name = f"ledger_export_{datetime.now():%Y%m%d_%H%M}.txt"
    sent = False
    if "laptop" in ctx.devices():
        ctx.emit("laptop", "file_transfer", {"filename": name, "file_base64": base64.b64encode(txt.encode()).decode()})
        sent = True
    if source == "web-portal":
        ctx.set_ui(ui_payloads.file_viewer("Login ledger", txt))
    return f"Exported {n} ledger entries, sir" + (f" — saved as {name} in the laptop's transfer folder" if sent else " — the laptop is offline, so it's only in the viewer") + "."


def h_clear_access_logs(ctx, text, p, source):
    n = ledger.clear_all()
    return f"Cleared {n} entries from the access history, sir. This command itself will appear as the first new entry."


# ------------------------------------------------------------------ calendar / tasks / briefs
def _events_text():
    try:
        return calendar_todo.get_today_events()
    except Exception:  # noqa: BLE001
        return "I couldn't read your calendar, sir."


def h_check_calendar(ctx, text, p, source):
    ev = _events_text()
    flt = (p.get("filter") or "").lower()
    if flt and ev.startswith("Today:"):
        parts = [x for x in ev[len("Today: "):].split("; ") if flt in x.lower()]
        return ("Scheduled: " + "; ".join(parts) + ".") if parts else f"No {flt} entries on today's calendar, sir."
    return ev


def h_today_objectives(ctx, text, p, source):
    todos = calendar_todo.pending_todos()
    objs = calendar_todo.get_today_event_objects()
    part = p.get("part", "today")
    if part == "afternoon":
        objs = [o for o in objs if o[0].hour >= 12]
    bits = []
    if objs:
        bits.append("On the calendar: " + "; ".join(f"{s:%-I:%M %p} {t}" for s, _e, t in objs[:5]) + ".")
    if todos:
        bits.append("To-do: " + "; ".join(todos[:6]) + ".")
    if not bits:
        return "Nothing is scheduled and your to-do list is empty, sir — a clear run."
    return " ".join(bits)


def h_urgent(ctx, text, p, source):
    words = ("urgent", "deadline", "due", "review", "asap", "pr ", "pull request")
    todos = [t for t in calendar_todo.pending_todos() if any(w in t.lower() for w in words)]
    evs = [t for _s, _e, t in calendar_todo.get_today_event_objects() if any(w in t.lower() for w in words)]
    if not todos and not evs:
        return "Nothing urgent or review-related is pending today, sir."
    return "Pending: " + "; ".join(evs + todos) + "."


def h_code_window(ctx, text, p, source):
    evs = calendar_todo.get_today_event_objects()
    if not evs and not calendar_todo._get_service():
        return "I can't see your calendar, sir, so I can't find a free window. Connect Google Calendar and I will."
    now = datetime.now().astimezone()
    day_start = max(now, now.replace(hour=9, minute=0, second=0, microsecond=0))
    day_end = now.replace(hour=21, minute=0, second=0, microsecond=0)
    cursor, best = day_start, None
    for s, e, _t in sorted(evs):
        if s > cursor and (s - cursor) >= timedelta(minutes=45):
            if best is None or (s - cursor) > (best[1] - best[0]):
                best = (cursor, s)
        cursor = max(cursor, e)
    if day_end > cursor and (day_end - cursor) >= timedelta(minutes=45):
        if best is None or (day_end - cursor) > (best[1] - best[0]):
            best = (cursor, day_end)
    if not best:
        return "Your day is packed, sir — no free block of 45 minutes left today."
    mins = int((best[1] - best[0]).total_seconds() // 60)
    return f"Your best window for coding practice is {best[0]:%-I:%M %p} to {best[1]:%-I:%M %p}, sir — {mins // 60} hour{'s' if mins // 60 != 1 else ''} {mins % 60} minutes free."


def h_clear_done(ctx, text, p, source):
    n = calendar_todo.clear_done()
    return f"Cleared {n} finished task{'s' if n != 1 else ''} from your board, sir." if n else "There are no finished tasks to clear, sir."


def h_morning_brief(ctx, text, p, source):
    weather, _ = integrations.forecast("", 6)
    todos = calendar_todo.pending_todos()
    cal = _events_text()
    greet = "Good morning, sir." if datetime.now().hour < 12 else "Here is your brief, sir."
    return f"{greet} {cal} " + (f"{len(todos)} open task{'s' if len(todos) != 1 else ''}: " + "; ".join(todos[:4]) + ". " if todos else "No open tasks. ") + weather


# ------------------------------------------------------------------ outside world
def h_world_time(ctx, text, p, source):
    return integrations.world_time(p.get("place", ""))


def h_rain(ctx, text, p, source):
    t, data = integrations.forecast(p.get("place", ""), int(p.get("hours") or 3))
    return t


def h_github(ctx, text, p, source):
    t, data = integrations.github_activity(7)
    if data.get("per_day") and source == "web-portal":
        days = sorted(data["per_day"].items())
        ctx.set_ui({"type": "bar_chart", "title": "GitHub commits, last 7 days", "labels": [d[5:] for d, _ in days], "values": [n for _, n in days]})
    return t


# ------------------------------------------------------------------ audio / personality / modes
def h_audio_unsupported(ctx, text, p, source):
    if p.get("stop"):
        return "Nothing is streaming, sir — I don't have a live audio link between devices."
    return ("I can't stream live audio between your devices, sir — that needs a dedicated audio link I haven't built, and I won't pretend otherwise. "
            "What I can do: say 'play on both speakers' to hear my replies on laptop and phone, 'switch the speaker to my laptop', "
            "'record from my phone' to save a recording into the laptop's folder, or send audio files across.")


def h_dual(ctx, text, p, source):
    settings.set("dual_speakers", True)
    return "From now on I'll speak through both the laptop and the phone, sir."


def h_speaker_node(ctx, text, p, source):
    node = p.get("node", "laptop")
    settings.set("speaker_node", node)
    settings.set("dual_speakers", False)
    return f"My voice will come out of the {node} from now on, sir." + ("" if node in ctx.devices() else f" (The {node} isn't connected at the moment.)")


def h_mute_all(ctx, text, p, source):
    res = _parallel([lambda: ctx.call_device("laptop", "laptop_mute", text, {}, 10), lambda: ctx.call_device("phone", "mute_volume", text, {}, 10)])
    done = [n for n, r in zip(("laptop", "phone"), res) if r and r.get("ok")]
    miss = [n for n, r in zip(("laptop", "phone"), res) if not (r and r.get("ok"))]
    return f"Muted: {', '.join(done) or 'nothing'}." + (f" I couldn't reach the {', '.join(miss)}." if miss else "") + " (Sir.)"


def h_sync_media(ctx, text, p, source):
    res = _parallel([lambda: ctx.call_device("laptop", "media_play_pause", text, {}, 10), lambda: ctx.call_device("phone", "phone_media_toggle", text, {}, 10)])
    done = [n for n, r in zip(("laptop", "phone"), res) if r and r.get("ok")]
    return f"Toggled playback on: {', '.join(done) or 'nothing — neither device answered'}, sir. I can't read each device's state, so this flips both."


def h_mic_gain(ctx, text, p, source):
    gain = float(p.get("gain") or 2.0)
    if re.search(r"\b(lower|reduce|decrease|quieter)\b", text.lower()):
        gain = 0.7
    settings.set("mic_gain", gain)
    return (f"Microphone boost set to {gain:g} times, sir. Note: this boosts what the server hears for voice recognition and ID — "
            "the phone's own recording gain isn't something I can change from here.")


def h_audio_reset(ctx, text, p, source):
    for k in ("speaker_node", "mic_gain", "speech_rate", "dual_speakers"):
        settings.reset(k)
    _parallel([lambda: ctx.call_device("laptop", "laptop_unmute", text, {}, 8), lambda: ctx.call_device("phone", "unmute_volume", text, {}, 8)])
    return "Audio is back to defaults everywhere, sir: replies come out where you asked, normal mic level, normal speed, laptop and phone unmuted."


def h_persona(ctx, text, p, source):
    mode = p.get("mode", "default")
    mins = int(p.get("minutes") or 10)
    settings.set("persona", mode, seconds=mins * 60)
    if mode == "short_sarcastic":
        return f"Short and sarcastic for the next {mins} minutes, sir. Do try to keep up."
    return f"Very well, sir — straight facts and no sarcasm for the next {mins} minutes."


def h_speech_rate(ctx, text, p, source):
    rate = float(p.get("rate") or 1.0)
    settings.set("speech_rate", rate)
    return "Speaking more slowly now, sir." if rate < 1 else "Speaking a little faster now, sir."


def h_detail(ctx, text, p, source):
    settings.set("detail_next", True)
    return ctx.chat(text, source)


def h_japanese_on(ctx, text, p, source):
    settings.set("japanese_mode", True)
    return ctx.chat(text, source)


def h_japanese_off(ctx, text, p, source):
    settings.set("japanese_mode", False)
    return "Back to English, sir. お疲れ様でした — well done."


def h_review_prompt(ctx, text, p, source):
    intro = groq_client.system_prompt().replace("\n", " ")[:220]
    st = settings.all_settings()
    return (f"My personality prompt starts: “{intro}”. Right now: style {st['persona'].replace('_', ' ')}, speech speed {st['speech_rate']:g}, "
            f"Japanese mode {'on' if st['japanese_mode'] else 'off'}, voice output {st['speaker_node']}"
            + (", on both speakers" if st["dual_speakers"] else "") + f", microphone boost {st['mic_gain']:g}, portal watch {'on' if st['watch_portal'] else 'off'}.")


def h_summarize_chat(ctx, text, p, source):
    items = history.recent(source, 8)
    if not items:
        return "We haven't said anything yet that I can summarize, sir."
    convo = "\n".join(f"You: {u}\nJarvis: {r}" for u, r in items)
    s = groq_client.simple("Summarize this conversation in ONE short phrase (max 15 words).", convo, 40)
    return s or "We covered " + "; ".join(u for u, _ in items[-3:]) + "."


def h_flag(ctx, text, p, source, key, value, said):
    settings.set(key, value)
    return said


def h_ai_budget(ctx, text, p, source):
    import groq_budget, web_search
    parts = []
    for m in groq_budget.status():
        if m["used"] or m["model"] in (groq_client.GROQ_MODEL, groq_client.GROQ_FAST_MODEL):
            parts.append(f"{m['model']}: {m['percent']} percent of today's free allowance used ({m['requests']} calls)")
    used, cap = web_search.usage()
    hot = any(m["percent"] >= 85 for m in groq_budget.status() if m["model"] == groq_client.GROQ_MODEL)
    tail = " The big model is nearly used up, so I'm already using the small one." if hot else ""
    return ("; ".join(parts) or "No AI calls yet today") + f". Web search: {used} of {cap} this month with your free key." + tail + " The AI allowance resets at midnight UTC, sir."


def h_battery_history(ctx, text, p, source):
    c = telemetry.change_over(60)
    if not c:
        return "I don't have enough battery readings yet, sir. The phone app reports every few minutes while it's connected."
    a, b, mins = c
    diff = b - a
    return f"Over the last {mins:.0f} minutes the phone went from {a:.0f} to {b:.0f} percent — {'gained' if diff >= 0 else 'lost'} {abs(diff):.0f} points."


# ------------------------------------------------------------------ UI panels
_last_panel = {"kind": None}


def h_ui(ctx, text, p, source, kind):
    devs = ctx.devices()
    if kind == "refresh":
        if source != "web-portal":
            return "That's a web-portal control, sir — there's nothing to refresh on this device."
        if not _last_panel["kind"]:
            return "There's no panel open to refresh, sir. Ask for the dashboard, the logs or a chart first."
        return "Refreshed, sir. " + h_ui(ctx, text, p, source, _last_panel["kind"])
    if kind not in ("theme_toggle", "hide"):
        _last_panel["kind"] = kind
    if kind == "dashboard":
        pl = ui_payloads.dashboard(devs)
        return _ui(ctx, source, pl, h_ecosystem(ctx, text, p, "x").split(" The web")[0])
    if kind == "audit_logs":
        pl = ui_payloads.audit_logs()
        return _ui(ctx, source, pl, f"Audit log is on screen, sir — {len(pl['rows'])} entries from the last 7 days." if pl["rows"] else "The audit log is empty, sir.")
    if kind == "chart_conversations":
        pl = ui_payloads.conversations_chart()
        return _ui(ctx, source, pl, f"Here's your conversation volume, sir — {sum(pl['values'])} entries over the last 7 days.")
    if kind == "cloud_graphs":
        return _ui(ctx, source, ui_payloads.cloud_graphs(), sysstats.spoken("all"))
    if kind == "file_viewer":
        title, txt = _last_doc["title"], _last_doc["text"]
        if not txt:
            title, txt = "Audit log", ledger.export_text(60)
        return _ui(ctx, source, ui_payloads.file_viewer(title, txt), f"The viewer is open with “{title}”, sir.")
    if kind == "transfer_timeline":
        pl = ui_payloads.transfer_timeline()
        return _ui(ctx, source, pl, f"{len(pl['items'])} file transfers since the server started, sir." if pl["items"] else "No files have moved between devices since I started, sir.")
    if kind == "smart_home":
        if not smart_home.configured():
            return "The smart home hub isn't connected yet, sir."
        pl = ui_payloads.smart_home_states()
        on = [i["name"] for i in pl["items"] if i["state"] == "on"]
        return _ui(ctx, source, pl, f"Switch states are on screen, sir. On now: {', '.join(on) or 'nothing'}.")
    if kind in ("theme_toggle", "refresh", "hide"):
        if source != "web-portal":
            return "That's a web-portal control, sir — there's nothing to change on this device."
        ctx.set_ui({"type": kind})
        return {"theme_toggle": "Theme switched, sir.", "refresh": "Refreshed, sir.", "hide": "Back to the resume, sir."}[kind]
    return "I don't know that panel, sir."


def h_portal_close(ctx, text, p, source):
    if source != "web-portal":
        return "That's a control for the web portal, sir — nothing to close here."
    ctx.set_ui({"type": "close"})
    return "Closing the portal, sir. Your session history on the page is cleared."


def h_portal_open(ctx, text, p, source):
    if source == "web-portal":
        return "You're already inside the terminal, sir."
    return "The stealth terminal opens from your website, sir — type the secret phrase or triple-tap the logo."


# ------------------------------------------------------------------ wake on LAN
def h_wake_laptop(ctx, text, p, source):
    if "laptop" in ctx.devices():
        return "It's already awake and connected, sir."
    mac = os.getenv("LAPTOP_MAC", "").replace("-", ":")
    if not re.fullmatch(r"([0-9A-Fa-f]{2}:){5}[0-9A-Fa-f]{2}", mac):
        return ("The laptop is offline, sir. I can't wake a sleeping laptop remotely unless Wake-on-LAN is set up — "
                "set LAPTOP_MAC on the server and enable it in the laptop's BIOS and network adapter.")
    payload = bytes.fromhex("FF" * 6 + mac.replace(":", "") * 16)
    s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    s.setsockopt(socket.SOL_SOCKET, socket.SO_BROADCAST, 1)
    s.sendto(payload, ("255.255.255.255", 9))
    s.close()
    return "Wake-up signal sent, sir. It only works if the laptop is on the same network as the server, or the router forwards it."


# ------------------------------------------------------------------ smart home
def _no_hub():
    return "The smart home hub isn't connected, sir — set SMART_HOME_HUB_URL and SMART_HOME_HUB_TOKEN on the server."


def _names():
    return ", ".join(sorted({smart_home.pretty(e) for e in smart_home.entities()}))


def handle_smart(intent, text, p, source, ctx):
    if intent == "smart_unknown":
        return f"Which {p.get('word', 'device')} do you mean, sir? I know: {_names()}."
    if not smart_home.configured():
        return _no_hub()
    ent = p.get("entity")
    if intent in ("light_on", "light_off", "fan_on", "fan_off", "ac_on", "plug_on", "plug_off") and not ent:
        ent = smart_home.match_entity(text)
        if not ent:
            return f"Which device do you mean, sir? I know: {_names()}."
    if intent in ("light_on", "fan_on", "plug_on", "ac_on"):
        ok = smart_home.toggle(ent, True)
        return f"{smart_home.pretty(ent).capitalize()} is on, sir." if ok else "The hub didn't accept that, sir."
    if intent in ("light_off", "fan_off", "plug_off"):
        ok = smart_home.toggle(ent, False)
        return f"{smart_home.pretty(ent).capitalize()} is off, sir." if ok else "The hub didn't accept that, sir."
    if intent == "light_dim":
        pct = int(p.get("percent") or numwords.extract_number(text, 50) or 50)
        target = ent or smart_home.match_entity(text)
        if not target or not target.startswith("light."):
            return "Which light do you want me to dim, sir?"
        ok = smart_home.dim(target, pct)
        return f"{smart_home.pretty(target).capitalize()} dimmed to {pct} percent, sir." if ok else "The hub didn't accept that, sir."
    if intent == "fan_speed":
        pct = int(p.get("percent") or 100)
        ok = smart_home.fan_speed(ent or "fan.living_room", pct)
        return f"{smart_home.pretty(ent or 'fan.living_room').capitalize()} is at {pct} percent, sir." if ok else "The hub didn't accept that, sir."
    if intent == "lights_all_off":
        return "Every light is off, sir." if smart_home.all_off(("light.",)) else "Some lights didn't respond, sir."
    if intent == "lights_all_on":
        return "Every light is on, sir." if smart_home.all_on(("light.",)) else "Some lights didn't respond, sir."
    if intent == "home_power_all_off":
        return "Every light, fan, plug and relay is off, sir." if smart_home.all_off(("light.", "fan.", "switch.")) else "Some switches didn't respond, sir."
    if intent == "leaving_home_scene":
        return "Everything is off, sir. Safe travels." if smart_home.leaving_home_scene() else "The hub didn't accept that, sir."
    if intent == "hub_status":
        return "The smart home hub is online and answering, sir." if smart_home.hub_online() else "The smart home hub isn't answering, sir."
    if intent == "home_state":
        if p.get("entity"):
            st = smart_home.get_state(p["entity"])
            return f"{smart_home.pretty(p['entity']).capitalize()} is {st}, sir." if st else "I couldn't read that device, sir."
        word = (p.get("word") or "").lower()
        prefixes = ("light.",) if "light" in word or "lamp" in word else ("fan.",) if "fan" in word else ("switch.",) if word in ("relay", "switch", "plug", "outlet", "socket") else ("light.", "fan.", "switch.", "climate.")
        states = smart_home.states_summary(prefixes)
        if p.get("all"):
            running = [n for n, s in states if s == "on"]
            return ("Left running right now: " + ", ".join(running) + ", sir.") if running else "Nothing is left running, sir."
        return "; ".join(f"{n} is {s or 'unreadable'}" for n, s in states) + ", sir."
    return None


# ------------------------------------------------------------------ routing table
def handle(intent, text, p, source, ctx):
    p = p or {}
    simple = {
        "server_stats": lambda: h_server(ctx, text, p, source, "all"),
        "server_ram": lambda: h_server(ctx, text, p, source, "ram"),
        "server_cpu": lambda: h_server(ctx, text, p, source, "cpu"),
        "server_disk": lambda: h_server(ctx, text, p, source, "disk"),
        "ws_stats": lambda: h_ws_stats(ctx, text, p, source),
        "connection_report": lambda: h_connection_report(ctx, text, p, source),
        "cloud_logs": lambda: h_cloud_logs(ctx, text, p, source),
        "restart_server": lambda: h_restart_server(ctx, text, p, source),
        "neon_status": lambda: h_neon(ctx, text, p, source),
        "neon_alerts": lambda: h_neon(ctx, text, p, source, alerts=True),
        "proxy_status": lambda: integrations.proxy_status(),
        "portfolio_latency": lambda: integrations.portfolio_latency(),
        "ip_exposure": lambda: integrations.ip_exposure(),
        "traffic_info": lambda: integrations.traffic(),
        "world_time": lambda: h_world_time(ctx, text, p, source),
        "rain_forecast": lambda: h_rain(ctx, text, p, source),
        "fx_rate": lambda: integrations.fx_rate(p.get("query") or text),
        "tech_news": lambda: integrations.tech_news(5)[0],
        "github_commits": lambda: h_github(ctx, text, p, source),
        "ping_devices": lambda: h_ping_devices(ctx, text, p, source),
        "cloud_latency": lambda: h_cloud_latency(ctx, text, p, source),
        "ecosystem_status": lambda: h_ecosystem(ctx, text, p, source, tree=bool(p.get("tree"))),
        "device_online": lambda: h_device_online(ctx, text, p, source),
        "device_count": lambda: h_device_count(ctx, text, p, source),
        "refresh_socket_map": lambda: h_refresh_socket_map(ctx, text, p, source),
        "reset_link": lambda: h_reset_link(ctx, text, p, source),
        "phone_near_laptop": lambda: h_phone_near_laptop(ctx, text, p, source),
        "phone_where": lambda: h_phone_where(ctx, text, p, source),
        "laptop_where": lambda: h_laptop_where(ctx, text, p, source),
        "phone_pin_on_laptop": lambda: h_phone_pin(ctx, text, p, source),
        "location_history": lambda: h_location_history(ctx, text, p, source),
        "storage_all_nodes": lambda: h_storage_all(ctx, text, p, source),
        "storage_low_check": lambda: h_storage_all(ctx, text, p, source, low_only=True),
        "storage_optimize": lambda: h_storage_optimize(ctx, text, p, source),
        "memory_count": lambda: h_memory_count(ctx, text, p, source),
        "memory_topic_count": lambda: h_memory_topic_count(ctx, text, p, source),
        "memory_top_topics": lambda: h_memory_top_topics(ctx, text, p, source),
        "memory_timeline": lambda: h_memory_timeline(ctx, text, p, source),
        "milestones_summary": lambda: h_milestones_summary(ctx, text, p, source),
        "memory_first_mention": lambda: h_memory_first_mention(ctx, text, p, source),
        "memory_protect": lambda: h_memory_protect(ctx, text, p, source),
        "memory_purge_report": lambda: h_memory_purge_report(ctx, text, p, source),
        "memory_purge_now": lambda: h_memory_purge_now(ctx, text, p, source),
        "memory_backup": lambda: h_memory_backup(ctx, text, p, source),
        "memory_integrity": lambda: h_memory_integrity(ctx, text, p, source),
        "check_lifetime_storage": lambda: h_lifetime_storage(ctx, text, p, source),
        "who_logged_in": lambda: h_who_logged(ctx, text, p, source),
        "ledger_failed": lambda: h_ledger_failed(ctx, text, p, source),
        "ledger_last_login": lambda: h_ledger_last_login(ctx, text, p, source),
        "ledger_count_today": lambda: h_ledger_count(ctx, text, p, source),
        "ledger_suspicious": lambda: h_ledger_suspicious(ctx, text, p, source),
        "ledger_locations": lambda: h_ledger_locations(ctx, text, p, source),
        "ledger_export": lambda: h_ledger_export(ctx, text, p, source),
        "clear_access_logs": lambda: h_clear_access_logs(ctx, text, p, source),
        "watch_portal_on": lambda: h_flag(ctx, text, p, source, "watch_portal", True, "Done, sir — I'll alert your phone and laptop the moment anyone opens the hidden terminal."),
        "watch_portal_off": lambda: h_flag(ctx, text, p, source, "watch_portal", False, "Portal watch is off, sir."),
        "portal_open": lambda: h_portal_open(ctx, text, p, source),
        "portal_close": lambda: h_portal_close(ctx, text, p, source),
        "check_calendar": lambda: h_check_calendar(ctx, text, p, source),
        "today_objectives": lambda: h_today_objectives(ctx, text, p, source),
        "urgent_deadlines": lambda: h_urgent(ctx, text, p, source),
        "code_window": lambda: h_code_window(ctx, text, p, source),
        "clear_done_todos": lambda: h_clear_done(ctx, text, p, source),
        "morning_brief": lambda: h_morning_brief(ctx, text, p, source),
        "audio_stream_unsupported": lambda: h_audio_unsupported(ctx, text, p, source),
        "dual_speakers": lambda: h_dual(ctx, text, p, source),
        "speaker_node_set": lambda: h_speaker_node(ctx, text, p, source),
        "mute_all_devices": lambda: h_mute_all(ctx, text, p, source),
        "sync_media_all": lambda: h_sync_media(ctx, text, p, source),
        "mic_gain_set": lambda: h_mic_gain(ctx, text, p, source),
        "audio_reset": lambda: h_audio_reset(ctx, text, p, source),
        "persona_set": lambda: h_persona(ctx, text, p, source),
        "speech_rate_set": lambda: h_speech_rate(ctx, text, p, source),
        "detail_next": lambda: h_detail(ctx, text, p, source),
        "japanese_mode_on": lambda: h_japanese_on(ctx, text, p, source),
        "japanese_mode_off": lambda: h_japanese_off(ctx, text, p, source),
        "review_prompt": lambda: h_review_prompt(ctx, text, p, source),
        "summarize_chat": lambda: h_summarize_chat(ctx, text, p, source),
        "battery_full_alert_on": lambda: h_flag(ctx, text, p, source, "battery_full_alert", True, "Understood, sir — I'll tell you out loud when the phone reaches full charge."),
        "call_announce_on": lambda: h_flag(ctx, text, p, source, "call_announce", True, "Caller announcements are on, sir."),
        "call_announce_off": lambda: h_flag(ctx, text, p, source, "call_announce", False, "Caller announcements are off, sir."),
        "battery_history": lambda: h_battery_history(ctx, text, p, source),
        "ai_budget_status": lambda: h_ai_budget(ctx, text, p, source),
        "wake_laptop": lambda: h_wake_laptop(ctx, text, p, source),
        "ui_dashboard": lambda: h_ui(ctx, text, p, source, "dashboard"),
        "ui_audit_logs": lambda: h_ui(ctx, text, p, source, "audit_logs"),
        "ui_chart_conversations": lambda: h_ui(ctx, text, p, source, "chart_conversations"),
        "ui_cloud_graphs": lambda: h_ui(ctx, text, p, source, "cloud_graphs"),
        "ui_file_viewer": lambda: h_ui(ctx, text, p, source, "file_viewer"),
        "ui_hide_terminal": lambda: h_ui(ctx, text, p, source, "hide"),
        "ui_theme_toggle": lambda: h_ui(ctx, text, p, source, "theme_toggle"),
        "ui_refresh": lambda: h_ui(ctx, text, p, source, "refresh"),
        "ui_transfer_timeline": lambda: h_ui(ctx, text, p, source, "transfer_timeline"),
        "ui_smart_home": lambda: h_ui(ctx, text, p, source, "smart_home"),
    }
    if intent in routines.ROUTINES:
        return routines.run(intent, lambda i, pp: ctx.run_step(i, pp, text, source))
    fn = simple.get(intent)
    return fn() if fn else None


LOCAL_INTENTS = {
    "server_stats", "server_ram", "server_cpu", "server_disk", "ws_stats", "connection_report", "cloud_logs", "restart_server",
    "neon_status", "neon_alerts", "proxy_status", "portfolio_latency", "ip_exposure", "traffic_info", "world_time", "rain_forecast",
    "fx_rate", "tech_news", "github_commits", "ping_devices", "cloud_latency", "ecosystem_status", "device_online", "device_count",
    "refresh_socket_map", "reset_link", "phone_near_laptop", "phone_where", "laptop_where", "phone_pin_on_laptop", "location_history",
    "storage_all_nodes", "storage_low_check", "storage_optimize", "memory_count", "memory_topic_count", "memory_top_topics",
    "memory_timeline", "milestones_summary", "memory_first_mention", "memory_protect", "memory_purge_report", "memory_purge_now",
    "memory_backup", "memory_integrity", "check_lifetime_storage", "who_logged_in", "ledger_failed",
    "ledger_last_login", "ledger_count_today", "ledger_suspicious", "ledger_locations", "ledger_export", "clear_access_logs",
    "watch_portal_on", "watch_portal_off", "portal_open", "portal_close", "check_calendar", "today_objectives", "urgent_deadlines",
    "code_window", "clear_done_todos", "morning_brief", "audio_stream_unsupported", "dual_speakers", "speaker_node_set",
    "mute_all_devices", "sync_media_all", "mic_gain_set", "audio_reset", "persona_set", "speech_rate_set", "detail_next",
    "japanese_mode_on", "japanese_mode_off", "review_prompt", "summarize_chat", "battery_full_alert_on", "call_announce_on",
    "call_announce_off", "battery_history", "ai_budget_status", "wake_laptop", "ui_dashboard", "ui_audit_logs", "ui_chart_conversations",
    "ui_cloud_graphs", "ui_file_viewer", "ui_hide_terminal", "ui_theme_toggle", "ui_refresh", "ui_transfer_timeline", "ui_smart_home",
} | set(routines.ROUTINES)

SMART_INTENTS = {"light_on", "light_off", "light_dim", "fan_on", "fan_off", "ac_on", "plug_on", "plug_off", "lights_all_off", "lights_all_on",
                 "home_power_all_off", "leaving_home_scene", "hub_status", "home_state", "fan_speed", "smart_unknown"}
