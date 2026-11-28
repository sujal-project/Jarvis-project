"""
Triggers a redeploy of the Render proxy via its Deploy Hook — a plain URL
Render generates per-service (Render dashboard -> your service -> Settings ->
Deploy Hook). No API key needed, just POST to that URL.
"""
import os
import requests

DEPLOY_HOOK_URL = os.getenv("RENDER_DEPLOY_HOOK_URL")


def trigger_redeploy() -> bool:
    if not DEPLOY_HOOK_URL:
        return False
    try:
        resp = requests.post(DEPLOY_HOOK_URL, timeout=10)
        return resp.ok
    except requests.RequestException:
        return False
