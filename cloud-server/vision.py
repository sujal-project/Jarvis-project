"""
Vision — lets Jarvis look at a photo (webcam capture, screenshot, or any
image sent in) and describe what's in it, using Groq's vision model.

Groq retired the old Llama 4 Scout vision model in July 2026. The default is now Qwen 27B (a Groq Preview model, so
Groq may rename or remove it — confirm GROQ_VISION_MODEL in your Groq console). Its calls are counted against the free
daily allowance like every other call, and it is asked not to think, so little is wasted.
"""
import os
import requests

import groq_budget

GROQ_API_KEY = os.getenv("GROQ_API_KEY")
VISION_MODEL = os.getenv("GROQ_VISION_MODEL", "qwen/qwen3.8-27b")
GROQ_URL = "https://api.groq.com/openai/v1/chat/completions"


def describe_image(image_base64: str, question: str = "What do you see in this image?") -> str:
    if not GROQ_API_KEY:
        return "Vision isn't set up — no Groq API key found."
    if not groq_budget.available(VISION_MODEL):
        return "I've used up today's free vision allowance, sir. It resets at midnight UTC."
    body = {
        "model": VISION_MODEL,
        "messages": [
            {
                "role": "user",
                "content": [
                    {"type": "text", "text": question},
                    {"type": "image_url", "image_url": {"url": f"data:image/jpeg;base64,{image_base64}"}},
                ],
            }
        ],
        "max_tokens": 300,
    }
    if "qwen3" in VISION_MODEL.lower():
        body["reasoning_effort"] = "none"          # no hidden thinking: nothing wasted, nothing cut off
    elif "gpt-oss" in VISION_MODEL.lower():
        body["reasoning_effort"] = "low"
        body["max_tokens"] = 300 + 400
    try:
        resp = requests.post(
            GROQ_URL,
            headers={"Authorization": f"Bearer {GROQ_API_KEY}", "Content-Type": "application/json"},
            json=body,
            timeout=20,
        )
        if getattr(resp, "status_code", 200) == 429:
            groq_budget.mark_blocked(VISION_MODEL, groq_budget.seconds_to_utc_midnight()
                                     if "per day" in (resp.text or "").lower() else 60)
            return "The vision service is at its free limit right now, sir. Try again in a minute."
        resp.raise_for_status()
        data = resp.json()
        tokens = (data.get("usage") or {}).get("total_tokens")
        if tokens:
            groq_budget.note(VISION_MODEL, tokens)
        return data["choices"][0]["message"]["content"]
    except Exception:
        return "Couldn't look at that image, sir — the vision service might be down."
