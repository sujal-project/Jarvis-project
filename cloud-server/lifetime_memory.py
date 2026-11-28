"""
A separate, permanent memory vault — completely distinct from the normal
rolling memory (now 5 years, auto-purged). Nothing lands here on its own;
only things you explicitly ask Jarvis to remember forever go in, and
nothing in here is ever deleted by age.

Capped at 1GB total, enforced here directly — ChromaDB has no built-in
size limit, so without this cap a vault meant to be "forever" could
quietly grow and eventually threaten your server's free disk space. Once
full, new saves are refused rather than silently evicting old ones —
"forever" should mean forever for what's already in there.
"""
import os
import json
import time
import chromadb

LIFETIME_DIR = os.path.join(os.getenv("CHROMA_PERSIST_DIR", "/data/chroma"), "lifetime")
SIZE_TRACKER_FILE = os.path.join(LIFETIME_DIR, "size_tracker.json")
MAX_BYTES = 1 * 1024 * 1024 * 1024  # 1 GB hard cap
WARNING_FRACTION = 0.9  # warn once at 90% full, separately from the "100% full" case

os.makedirs(LIFETIME_DIR, exist_ok=True)
_client = chromadb.PersistentClient(path=LIFETIME_DIR)
_collection = _client.get_or_create_collection("jarvis_lifetime_memory")


def _load_tracker() -> dict:
    if not os.path.exists(SIZE_TRACKER_FILE):
        return {"total_bytes": 0, "warned_90": False, "warned_full": False}
    with open(SIZE_TRACKER_FILE) as f:
        return json.load(f)


def _save_tracker(tracker: dict):
    with open(SIZE_TRACKER_FILE, "w") as f:
        json.dump(tracker, f)


def usage_bytes() -> int:
    return _load_tracker()["total_bytes"]


def usage_fraction() -> float:
    return usage_bytes() / MAX_BYTES


def add(text: str) -> str:
    """
    Saves one entry. Returns a status string the caller uses to decide what
    to say and whether to push an extra alert:
      "ok"          - saved normally
      "warn_90"     - saved, but just crossed 90% full (first time only)
      "full_first"  - NOT saved, vault just became full (first time only)
      "full"        - NOT saved, vault was already known to be full
    """
    tracker = _load_tracker()
    # Rough per-entry size: the text itself, plus a fixed estimate for the
    # embedding vector and ChromaDB's index overhead. Not exact, but a
    # reasonable, consistently-conservative estimate.
    entry_bytes = len(text.encode("utf-8")) + 2000

    if tracker["total_bytes"] + entry_bytes > MAX_BYTES:
        if not tracker["warned_full"]:
            tracker["warned_full"] = True
            _save_tracker(tracker)
            return "full_first"
        return "full"

    doc_id = f"lifetime-{int(time.time() * 1000)}"
    _collection.add(documents=[text], metadatas=[{"timestamp": time.time()}], ids=[doc_id])
    tracker["total_bytes"] += entry_bytes

    status = "ok"
    if tracker["total_bytes"] / MAX_BYTES >= WARNING_FRACTION and not tracker["warned_90"]:
        tracker["warned_90"] = True
        status = "warn_90"
    _save_tracker(tracker)
    return status


def recall(query: str, k: int = 3) -> list[str]:
    """Used to bring lifetime facts into normal conversation — without
    this, the vault would be write-only with no natural way to use what's
    saved in it."""
    if _collection.count() == 0:
        return []
    results = _collection.query(query_texts=[query], n_results=min(k, _collection.count()))
    return results.get("documents", [[]])[0]


def status_summary() -> str:
    used_mb = usage_bytes() / (1024 * 1024)
    pct = usage_fraction() * 100
    return f"{used_mb:.1f} MB used of 1024 MB ({pct:.1f}% full), {_collection.count()} item(s) saved."
