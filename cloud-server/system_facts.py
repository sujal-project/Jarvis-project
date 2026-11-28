"""What Jarvis knows about its own build, so questions about 'my architecture',
'my setup', 'my server' get true answers instead of guesses."""

FACTS = """\
Facts about the user's own Jarvis system (these are TRUE — use them, do not invent others):
- Three entry points: a hidden voice terminal on the user's portfolio website (Next.js on Vercel), a laptop agent (Python, wake-word listener + hotkeys), and an Android phone app (React Native + native Kotlin).
- Website requests go Vercel -> a small Go (Gin) proxy on Render -> the 'brain'. Laptop and phone connect to the brain directly over HTTPS and Socket.IO.
- The brain is a Flask + Socket.IO server on AWS EC2 in Docker, behind Caddy for HTTPS. It verifies the owner's voiceprint (SpeechBrain), picks an action with a rule router plus a Groq LLM, runs it on the laptop, phone, Home Assistant or itself, and speaks the reply with Kokoro TTS.
- Memory: ChromaDB for rolling conversation memory (automatic purge after the retention period), a separate 'remember forever' vault, and a Neon PostgreSQL audit ledger of every access.
- Security: shared secrets per device, a voice check on every spoken command, a spoken 3-word challenge for risky actions, and an alarm (webcam + screenshot + phone alert) on failed voice checks.
- Tailscale is NOT part of the server; it is only used if installed on the laptop.
"""

KEYWORDS = ("architecture", "my setup", "my system", "my stack", "configuration choices", "my server", "my infrastructure",
            "my design", "how do you work", "how are you built", "your design")


def wanted(user_text: str) -> bool:
    low = user_text.lower()
    return any(k in low for k in KEYWORDS)
