# Pre-deployment review (what was fixed, what still needs a real run)

## Fixed in this copy
1. Server refused to start inside Docker (Flask-SocketIO needs `allow_unsafe_werkzeug=True` when there is no terminal).
2. Added `simple-websocket` so phones/laptops can use real websockets, not slow polling.
3. A wrong/unreachable Neon database crashed the server at start-up, and had no timeout. Now it only prints a warning.
4. Docker clock was UTC, so reminders/calendar events were 5.5 hours off in India. Now `TZ` follows `TIMEZONE`.
5. Downloaded AI models (voice recognition, Whisper, Kokoro) were lost on every rebuild. Now kept in volumes.
6. CPU-only torch in the Dockerfile (saves about 2 GB), `cmake` added for Japanese voice libraries, `.env` kept out of the image.
7. Laptop agent died if the server/Wi-Fi was not ready at login (and Windows never restarted it). Now retries forever.
8. Render proxy build had no `go.sum`. Build command is now `go mod tidy && go build -o app .`.

## Round 2 (hostile-input testing) - also fixed
9. A body that was not a JSON object (a list, a string, null) crashed `/command` and 6 other routes. Now answered with a clean JSON error.
10. Damaged base64 audio, a number where text/audio/source should be, or a list as `source` crashed `/command`. Fixed.
11. Every error is now answered in JSON (the phone and laptop could not read the HTML error page Flask sent before). Bodies over 40 MB are refused.
12. Broken data from a connected device (6 socket events) is now logged and ignored instead of raising errors.
13. Laptop agent: ignores broken orders, and only opens http/https links.
Also tested and clean: 1,527 random/attack-style sentences (no crash, slowest 0.04 s), every network call has a timeout, no shell is run with spoken text.

## Gateway (Vercel route, Render proxy, hidden terminal) - also tested and fixed
14. The "panel opened" ping was not awaited, so Vercel could freeze the function and lose it (it also wakes Render). Now awaited (max 8 s).
15. The main request had no timeout of its own, so a slow Render could end in Vercel's HTML error page. Now a clean "took too long" message after 55 s.
16. A trailing "/" or space in RENDER_PROXY_URL broke every call (`//relay`). Now cleaned.
17. Browser: the microphone stayed open if nothing was said. Now released.
Tested by running the real route code under Node with a fake network: `bash web-gateway/tests/run-route-tests.sh` (Node 22.6+). The three parts agree on route names (/relay, /event -> /command, /portal_event).
Not runnable here: the Go proxy (no Go compiler) and the Next.js build. Both get their first real test on Render / Vercel.

## Python on the laptop
- The tested list (laptop-agent/requirements.txt) works on Python 3.9 to 3.12 (all tests ran on 3.12).
- On Python 3.13 or newer (for example 3.14) jarvis_setup.py now picks laptop-agent/requirements-newpython.txt by itself:
  newer library versions, never the next major version. numpy 1.26.4 has no downloads for 3.13+, which is why the old list cannot be used there.
- UNTESTED on 3.14 (no internet here). Run `python jarvis_setup.py` on the laptop, watch step 3 (each library shows a tick or a cross),
  press Ctrl+C at the "Server address" question, and send me any library that shows a cross.
- No file imports a module that Python 3.13 removed. The server always runs Python 3.11 inside Docker (torch 2.3.1 needs 3.12 or older), so it is not affected.

## Cannot be proven without running it for real
- `docker compose up --build` on EC2 (needs at least 4 GB RAM and 20+ GB disk).
- The Android APK build (GitHub Actions) and the app on a real phone.
- Real voice enrollment/verification, real Groq/Neon/Tavily/Google calls.
- Whether `qwen/qwen3.8-27b` is a valid vision model on your Groq account (check `GET /openai/v1/models`).
