"""
Data for the hidden web terminal's panels. The browser renders these (see
web-gateway/components/panels). They're only ever returned to a request that
passed the voice check, so private data never reaches an unverified visitor.
"""
import time
from datetime import datetime

import ledger
import memory
import sysstats
import smart_home


def _fmt_ts(ts):
    return datetime.fromtimestamp(ts).strftime("%d %b %H:%M:%S")


def dashboard(devices: list[str]) -> dict:
    snap = sysstats.snapshot()
    conv = memory.daily_counts(7)
    ev = ledger.events_since(24, 6)
    cards = [
        {"label": "Devices online", "value": str(len(devices)), "sub": ", ".join(devices) or "none"},
        {"label": "Server CPU", "value": f"{snap.get('cpu', 0):.0f}%", "sub": "now"},
        {"label": "Server RAM", "value": f"{snap.get('ram_percent', 0):.0f}%", "sub": sysstats.human(snap.get("ram_used", 0))},
        {"label": "Disk used", "value": f"{snap.get('disk_percent', 0):.0f}%", "sub": sysstats.human(snap.get("disk_free", 0)) + " free"},
        {"label": "Memories", "value": str(memory.total_count()), "sub": f"{memory.protected_count()} protected"},
        {"label": "Uptime", "value": sysstats.uptime_text(snap.get("uptime_s")), "sub": ""},
    ]
    return {"type": "dashboard", "title": "Project metrics", "cards": cards,
            "chart": {"title": "Conversations, last 7 days", "labels": [d[5:] for d, _ in conv], "values": [c for _, c in conv]},
            "events": [[f"{t:%H:%M}", s, e, "ok" if v else "denied"] for t, s, e, v, *_ in ev]}


def audit_logs(limit: int = 40) -> dict:
    rows = ledger.events_since(24 * 7, limit)
    return {"type": "logs", "title": "Audit log — last 7 days",
            "columns": ["Time", "Source", "Event", "Result", "Detail"],
            "rows": [[f"{t:%d %b %H:%M:%S}", s, e, "ok" if v else "denied", d or ""] for t, s, e, v, d in rows]}


def conversations_chart(days: int = 7) -> dict:
    conv = memory.daily_counts(days)
    return {"type": "bar_chart", "title": f"Conversation volume — last {days} days",
            "labels": [d[5:] for d, _ in conv], "values": [c for _, c in conv]}


def cloud_graphs() -> dict:
    snap = sysstats.snapshot()
    s = sysstats.samples()
    return {"type": "gauges", "title": "Cloud server resources",
            "gauges": [{"label": "CPU", "value": snap.get("cpu", 0), "unit": "%"},
                       {"label": "RAM", "value": snap.get("ram_percent", 0), "unit": "%"},
                       {"label": "Disk", "value": snap.get("disk_percent", 0), "unit": "%"}],
            "series": {"times": [f"{datetime.fromtimestamp(t):%H:%M}" for t, *_ in s],
                       "cpu": [c for _, c, _r, _d in s], "ram": [r for _, _c, r, _d in s]}}


def file_viewer(title: str, text: str) -> dict:
    return {"type": "file", "title": title, "text": text[:20000]}


def transfer_timeline() -> dict:
    items = sysstats.transfers(20)
    return {"type": "timeline", "title": "Device file transfers",
            "items": [{"time": _fmt_ts(t), "label": f"{f} → {to}", "sub": f"from {frm}, {sysstats.human(sz)}"} for t, frm, to, f, sz in items]}


def smart_home_states() -> dict:
    return {"type": "switches", "title": "Smart home",
            "items": [{"name": n, "state": st or "unknown"} for n, st in smart_home.states_summary()]}


def diagnostic_tree(devices: list[str], neon: dict, proxy: str) -> dict:
    snap = sysstats.snapshot()
    nodes = [
        {"name": "Web portal (Vercel)", "children": [{"name": "Go proxy (Render)", "children": [{"name": "Brain server (AWS)", "status": "up"}]}]},
        {"name": "Laptop agent", "status": "online" if "laptop" in devices else "offline"},
        {"name": "Phone app", "status": "online" if "phone" in devices else "offline"},
        {"name": "Neon database", "status": ("ok, %.0f ms" % neon.get("ms", 0)) if neon.get("ok") else "unreachable" if neon.get("configured") else "not configured"},
        {"name": "Home Assistant hub", "status": "online" if smart_home.hub_online() else "offline / not configured"},
        {"name": "Server vitals", "status": f"CPU {snap.get('cpu', 0):.0f}%  RAM {snap.get('ram_percent', 0):.0f}%  disk {snap.get('disk_percent', 0):.0f}%"},
    ]
    return {"type": "tree", "title": "System diagnostic tree", "nodes": nodes, "note": proxy}
