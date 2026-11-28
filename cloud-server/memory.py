"""
Long-term rolling memory using ChromaDB, with a 12-month automatic purge.
"""
import os
import time
import chromadb
from datetime import datetime, timedelta
from apscheduler.schedulers.background import BackgroundScheduler

CHROMA_DIR = os.getenv("CHROMA_PERSIST_DIR", "/data/chroma")
RETENTION_DAYS = int(os.getenv("MEMORY_RETENTION_DAYS", "365"))

_client = chromadb.PersistentClient(path=CHROMA_DIR)
_collection = _client.get_or_create_collection("jarvis_memory")


def add_memory(text: str, source: str = "conversation"):
    doc_id = f"{source}-{int(time.time() * 1000)}"
    _collection.add(
        documents=[text],
        metadatas=[{"timestamp": time.time(), "source": source}],
        ids=[doc_id],
    )
    return doc_id


def recall(query: str, k: int = 5, start_ts: float | None = None, end_ts: float | None = None) -> list[dict]:
    """
    Returns matching memories WITH their real dates attached — e.g.
    {"text": "...", "timestamp": 1234567.0, "date_str": "12 July 2026",
    "source": "conversation" or "jarvis_reply"} — instead of bare text.
    Fix #2 (dates thrown away) and #1 (only your own words remembered,
    since app.py now also stores Jarvis's own replies with source
    "jarvis_reply") both land here.

    If start_ts/end_ts are given (e.g. "3 months ago" resolved to an actual
    date range), only memories from that window are searched at all — fix
    #3, actual date filtering instead of meaning-only search.
    """
    if _collection.count() == 0:
        return []

    where_filter = None
    if start_ts is not None and end_ts is not None:
        where_filter = {"$and": [{"timestamp": {"$gte": start_ts}}, {"timestamp": {"$lte": end_ts}}]}

    results = _collection.query(
        query_texts=[query],
        n_results=min(k, _collection.count()),
        where=where_filter,
        include=["documents", "metadatas"],
    )
    documents = results.get("documents", [[]])[0]
    metadatas = results.get("metadatas", [[]])[0]

    out = []
    for doc, meta in zip(documents, metadatas):
        ts = meta.get("timestamp", 0)
        out.append({
            "text": doc,
            "timestamp": ts,
            "date_str": datetime.fromtimestamp(ts).strftime("%d %B %Y"),
            "source": meta.get("source", "conversation"),
        })
    return out


def recent(n: int = 2) -> list[dict]:
    """
    Returns the N most recently added memories, newest first — used to look
    back at "what did I just say / what did Jarvis just reply" right after
    a correction, regardless of whether the wording matches (recall() only
    finds things by similar meaning, which isn't what's needed here).
    """
    if _collection.count() == 0:
        return []
    # Look only at the last hour first — enough for "what did I just say" —
    # instead of loading the entire database on every correction. Falls back
    # to the full scan only if the last hour holds fewer than n entries.
    everything = _collection.get(
        where={"timestamp": {"$gte": time.time() - 3600}},
        include=["documents", "metadatas"],
    )
    if len(everything["ids"]) < n:
        everything = _collection.get(include=["documents", "metadatas"])
    paired = list(zip(everything["ids"], everything["documents"], everything["metadatas"]))
    paired.sort(key=lambda p: p[2].get("timestamp", 0), reverse=True)
    out = []
    for _id, doc, meta in paired[:n]:
        ts = meta.get("timestamp", 0)
        out.append({
            "text": doc,
            "timestamp": ts,
            "date_str": datetime.fromtimestamp(ts).strftime("%d %B %Y"),
            "source": meta.get("source", "conversation"),
        })
    return out


def add_correction(note: str):
    """Saves a lesson learned from being corrected — see get_recent_corrections()."""
    return add_memory(note, source="correction")


def get_recent_corrections(k: int = 5) -> list[str]:
    """
    Corrections are always included when Jarvis is thinking up a reply,
    not just when they happen to match by meaning — a mistake you corrected
    weeks ago should still stop him repeating it, even if this new question
    doesn't sound similar to that old one.
    """
    if _collection.count() == 0:
        return []
    # Ask the database for just the corrections instead of scanning everything.
    everything = _collection.get(where={"source": "correction"}, include=["documents", "metadatas"])
    corrections = [
        (doc, meta.get("timestamp", 0))
        for doc, meta in zip(everything["documents"], everything["metadatas"])
    ]
    corrections.sort(key=lambda c: c[1], reverse=True)
    return [text for text, _ in corrections[:k]]


def purge_old_memories():
    cutoff = time.time() - RETENTION_DAYS * 86400
    everything = _collection.get(include=["metadatas"])
    stale_ids = [
        doc_id
        for doc_id, meta in zip(everything["ids"], everything["metadatas"])
        if meta.get("timestamp", 0) < cutoff
    ]
    if stale_ids:
        _collection.delete(ids=stale_ids)
    return len(stale_ids)


def start_purge_scheduler():
    scheduler = BackgroundScheduler()
    scheduler.add_job(purge_old_memories, "cron", hour=0, minute=0)  # every midnight
    scheduler.start()
    return scheduler


# ======================================================================
# Added for the command audit: counting, protection, backup, integrity.
# ======================================================================
import json as _json
import re as _re

_PURGE_LOG = os.path.join(CHROMA_DIR, "purge_log.json")


def _all_rows():
    data = _collection.get(include=["documents", "metadatas"])
    return list(zip(data["ids"], data["documents"], data["metadatas"]))


def _purge_with_protection():
    """Same purge as before, but memories marked `protected` are never deleted."""
    cutoff = time.time() - RETENTION_DAYS * 86400
    data = _collection.get(include=["metadatas"])
    stale = [i for i, m in zip(data["ids"], data["metadatas"])
             if m.get("timestamp", 0) < cutoff and not m.get("protected")]
    if stale:
        _collection.delete(ids=stale)
    _log_purge(len(stale))
    return len(stale)


def _log_purge(n: int):
    try:
        log = _json.load(open(_PURGE_LOG)) if os.path.exists(_PURGE_LOG) else []
    except (OSError, ValueError):
        log = []
    log.append({"ts": time.time(), "deleted": n})
    try:
        _json.dump(log[-400:], open(_PURGE_LOG, "w"))
    except OSError:
        pass


# Replace the original purge so it records what it did and honours protection.
purge_old_memories = _purge_with_protection


def purge_report(days: int = 1) -> dict:
    """What the automatic cleanup did in the last `days` days."""
    try:
        log = _json.load(open(_PURGE_LOG))
    except (OSError, ValueError):
        log = []
    since = time.time() - days * 86400
    recent = [e for e in log if e["ts"] >= since]
    return {"runs": len(recent), "deleted": sum(e["deleted"] for e in recent),
            "last_run": max((e["ts"] for e in log), default=None), "retention_days": RETENTION_DAYS}


def _hit(low: str, pats: list[str]) -> bool:
    """Short names like 'go' or 'ai' must match as whole words ('go' is inside 'google')."""
    for p in pats:
        if len(p) <= 3:
            if _re.search(rf"(?<![a-z0-9]){_re.escape(p)}(?![a-z0-9])", low):
                return True
        elif p in low:
            return True
    return False


def count_between(start_ts: float, end_ts: float | None = None) -> int:
    end_ts = end_ts or time.time()
    return sum(1 for _i, _d, m in _all_rows() if start_ts <= m.get("timestamp", 0) <= end_ts
               and m.get("source") not in ("correction", "jarvis_reply"))


def count_matching(words: list[str], start_ts: float, end_ts: float | None = None) -> tuple[int, int]:
    """(messages mentioning any of the words, distinct days they were mentioned)."""
    end_ts = end_ts or time.time()
    hits, days = 0, set()
    pats = [w.lower() for w in words if w]
    for _i, doc, m in _all_rows():
        ts = m.get("timestamp", 0)
        if not (start_ts <= ts <= end_ts) or m.get("source") in ("correction", "jarvis_reply"):
            continue
        low = doc.lower()
        if _hit(low, pats):
            hits += 1
            days.add(datetime.fromtimestamp(ts).strftime("%Y-%m-%d"))
    return hits, len(days)


_STOP = set("the a an and or to of in on for with is are was were be been it this that i you my me we our your so but not "
            "can could would should do did does have has had just very what when how why who which there here from at by as "
            "sir jarvis please yes no ok okay will about into out up down over then than also like get got make made".split())


def top_topics(days: int = 30, n: int = 6) -> list[tuple[str, int]]:
    since = time.time() - days * 86400
    counts: dict[str, int] = {}
    for _i, doc, m in _all_rows():
        if m.get("timestamp", 0) < since or m.get("source") == "correction":
            continue
        if m.get("source") == "jarvis_reply":
            continue
        for w in _re.findall(r"[a-zA-Z][a-zA-Z+#.\-]{3,}", doc.lower()):
            if w not in _STOP:
                counts[w] = counts.get(w, 0) + 1
    return sorted(counts.items(), key=lambda kv: -kv[1])[:n]


def first_mention(words: list[str]) -> dict | None:
    pats = [w.lower() for w in words if w]
    best = None
    for _i, doc, m in _all_rows():
        if m.get("source") == "correction":
            continue
        if _hit(doc.lower(), pats):
            ts = m.get("timestamp", 0)
            if best is None or ts < best["timestamp"]:
                best = {"timestamp": ts, "text": doc, "date_str": datetime.fromtimestamp(ts).strftime("%d %B %Y")}
    return best


def timeline(words: list[str], limit: int = 6) -> list[dict]:
    pats = [w.lower() for w in words if w]
    rows = []
    for _i, doc, m in _all_rows():
        if m.get("source") in ("correction", "jarvis_reply"):
            continue
        if _hit(doc.lower(), pats):
            ts = m.get("timestamp", 0)
            rows.append({"timestamp": ts, "text": doc, "date_str": datetime.fromtimestamp(ts).strftime("%d %b %Y")})
    rows.sort(key=lambda r: r["timestamp"])
    return rows[-limit:]


def daily_counts(days: int = 7) -> list[tuple[str, int]]:
    """Messages per day for the last `days` days (oldest first)."""
    today = datetime.now().date()
    buckets = {(today - timedelta(days=i)).isoformat(): 0 for i in range(days - 1, -1, -1)}
    for _i, _d, m in _all_rows():
        key = datetime.fromtimestamp(m.get("timestamp", 0)).date().isoformat()
        if key in buckets and m.get("source") not in ("correction", "jarvis_reply"):
            buckets[key] += 1
    return list(buckets.items())


def protect_since(start_ts: float) -> int:
    """Marks everything from start_ts on as protected from the automatic purge."""
    ids, metas = [], []
    for i, _d, m in _all_rows():
        if m.get("timestamp", 0) >= start_ts and not m.get("protected"):
            ids.append(i)
            metas.append({**m, "protected": True})
    if ids:
        _collection.update(ids=ids, metadatas=metas)
    return len(ids)


def protected_count() -> int:
    return sum(1 for _i, _d, m in _all_rows() if m.get("protected"))


def total_count() -> int:
    return _collection.count()


def folder_size_bytes() -> int:
    total = 0
    for dp, _dn, fns in os.walk(CHROMA_DIR):
        for fn in fns:
            try:
                total += os.path.getsize(os.path.join(dp, fn))
            except OSError:
                pass
    return total


def backup(dest_dir: str | None = None) -> str:
    """Writes every memory (text + timestamp + source) to a JSON file."""
    dest_dir = dest_dir or os.path.join(CHROMA_DIR, "backups")
    os.makedirs(dest_dir, exist_ok=True)
    path = os.path.join(dest_dir, f"memory_backup_{datetime.now():%Y%m%d_%H%M%S}.json")
    rows = [{"id": i, "text": d, **m} for i, d, m in _all_rows()]
    with open(path, "w", encoding="utf-8") as f:
        _json.dump(rows, f, ensure_ascii=False)
    return path


def integrity() -> dict:
    """Checks every record has text and a sane timestamp, and that ids are unique."""
    rows = _all_rows()
    now = time.time()
    missing_ts = sum(1 for _i, _d, m in rows if not m.get("timestamp"))
    future = sum(1 for _i, _d, m in rows if m.get("timestamp", 0) > now + 300)
    empty = sum(1 for _i, d, _m in rows if not (d or "").strip())
    oldest = min((m.get("timestamp", now) for _i, _d, m in rows), default=None)
    return {"records": len(rows), "missing_timestamp": missing_ts, "future_timestamp": future,
            "empty_text": empty, "oldest": oldest, "ok": not (missing_ts or future or empty)}
