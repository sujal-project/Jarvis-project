# Jarvis: Voice-Controlled AI Personal Assistant

A self-hosted, voice-controlled assistant inspired by Iron Man's J.A.R.V.I.S. You speak to it from a hidden terminal on a portfolio website, from a laptop, or from an Android phone. It checks that the voice is really yours, understands the request, and runs it on the right device.

**Demo video:** `ADD LINK HERE` &nbsp;|&nbsp; **Portfolio:** https://portfolio-resume-nu-nine.vercel.app/ &nbsp;|&nbsp; **Author:** [Sujal Gaikwad](https://www.linkedin.com/in/sujal-gaikwad-8b2362410)

---

## Highlights

- **317 voice-command intents** across laptop control, phone control, smart home, reminders, search, email, calendar and chat.
- **Two-layer command routing.** A fast rule-based router handles common phrases with no API call. An LLM classifier (Groq, DeepSeek) handles open-ended sentences. One sentence with several requests is split and run in order.
- **Voice biometrics.** Every spoken command is matched to the enrolled owner's voiceprint (SpeechBrain). Strangers are refused.
- **Replay-attack defense.** The server checks that the transcript matches the audio. Risky actions ask for spoken random words, so an old recording cannot trigger them.
- **Multi-device control.** Several laptops and phones can be paired. Each has its own name and its own secret, and each can be revoked on its own.
- **Spoken replies in English and Japanese** using Kokoro-82M, a local text-to-speech model.
- **Runs on free tiers.** The design aims for no running cost: Vercel, Render, AWS free tier, Neon, Groq and Tavily free plans.

## Architecture

```mermaid
flowchart LR
    U[You] -->|voice| P[Portfolio terminal<br/>Next.js on Vercel]
    P --> R[Relay<br/>Go + Gin on Render]
    R --> B
    U -->|voice| L[Laptop agent<br/>Python]
    U -->|voice| M[Phone app<br/>React Native + Kotlin]
    L --> B
    M --> B
    B[Brain server<br/>Flask + Socket.IO<br/>AWS EC2 + Docker]
    B -->|orders over Socket.IO| L
    B -->|orders over Socket.IO| M
    B --- G[Groq / DeepSeek]
    B --- V[SpeechBrain voice check]
    B --- C[(ChromaDB memory)]
    B --- N[(Neon PostgreSQL<br/>audit log)]
```

**How one command flows**

1. A device records your voice and sends the audio and text to the brain server.
2. The server checks the lockout state, then matches the voice to the owner or an enrolled guest.
3. It compares the claimed text with its own Faster-Whisper transcript.
4. High-risk intents ask for a spoken random-word challenge.
5. The router picks the intent. If no rule matches, the LLM classifier decides.
6. The server sends the order to the chosen laptop or phone, or answers it locally.
7. The reply is turned into speech and sent back.

## Tech stack

| Layer | Technology | Purpose |
|---|---|---|
| Web portal | Next.js 14, React 18, TypeScript (Vercel) | Portfolio site and hidden voice terminal |
| Relay | Go, Gin (Render) | Hides the real server address |
| Brain server | Python 3.11, Flask, Flask-SocketIO | Command API and live device connections |
| Hosting | AWS EC2, Docker, Caddy, DuckDNS | Always-on server with HTTPS and a fixed name |
| AI | Groq API (DeepSeek), rule-based router | Intent classification, chat, command splitting |
| Speech in | Faster-Whisper | Speech-to-text |
| Speech out | Kokoro-82M, espeak-ng | Text-to-speech (English and Japanese) |
| Voice security | SpeechBrain, PyTorch (CPU), Cryptography (Fernet) | Speaker verification, encrypted voiceprints |
| Data | ChromaDB, Neon PostgreSQL | Long-term memory, audit log |
| Scheduling | APScheduler | Nightly maintenance, reminders |
| Search | Tavily | Web search with a monthly cap |
| Laptop agent | Python, python-socketio, PyAutoGUI, OpenCV, Pillow, psutil, pycaw | Keyboard, mouse, screenshots, webcam, volume, system info |
| Phone app | React Native 0.74, TypeScript, Kotlin, Vosk, OkHttp | Phone control and offline wake-word listening |
| Build | GitHub Actions (Node 18, Java 17, Android NDK) | Cloud APK builds |
| Tests | Python test suite, Node tests | Routing, security, devices, web route |

## Repository layout

```
web-gateway/     Next.js portfolio and hidden terminal (Vercel)
proxy-service/   Go + Gin relay (Render)
cloud-server/    Flask brain server, router, intents, security, voice, memory, maintenance
laptop-agent/    Agent, wake-word listener, hotkey listener, setup installer
mobile-app/      React Native app and Android native modules (Kotlin)
tests/           Automated tests, including a 1,000-sentence routing set
```

## Security model

Voice biometrics can be made harder to fool, but never unbreakable. This project is built to make cheap attacks fail:

- **Fail closed.** A missing secret, an unreadable voiceprint file or a bad request is refused. It is never allowed.
- **Per-device identity.** Each device pairs with a one-time code (8 characters, 10 minutes, single use). The server stores only hashes, and revoking a device cuts it off at once.
- **Lockout and intrusion response.** Repeated failed voice checks lock the source out and raise an alert.
- **Rate limits** on the public web route, with size limits on the text and audio.
- **Text-only requests** are limited to a small allowlist of harmless commands.
- **Audit log.** Commands and failed checks are recorded in PostgreSQL.
- **Secrets stay server-side.** The browser never sees the relay address or the gateway secret.

Known limit: a real-time voice clone or a very good live impersonation of the owner could still pass the voice check.

## Getting started

### Requirements
- An AWS EC2 instance (or any Linux server) with Docker
- Accounts: Groq, Neon, Vercel, Render (all have free plans). Tavily is optional.
- Python 3.9 or newer on the laptop. Node.js 18 or newer for the web gateway and the phone build.

### 1. Brain server
```bash
cd cloud-server
cp .env.example .env        # then fill in the values below
docker compose up -d --build
```
Main settings: `BRAIN_SHARED_SECRET`, `NEON_DATABASE_URL`, `VOICE_DATA_KEY`, `TAVILY_API_KEY`, `TIMEZONE`.
Generate `VOICE_DATA_KEY` with:
```bash
python -c "from cryptography.fernet import Fernet; print(Fernet.generate_key().decode())"
```

### 2. Enroll your voice
Put 5 to 10 recordings of your voice in `cloud-server/voice_samples/` and restart the server. It enrolls you at startup. You can also run `python voice_auth.py enroll-folder`.

### 3. Web gateway (Vercel) and relay (Render)
Set these on Vercel (server-side only, do not use the `NEXT_PUBLIC_` prefix):
```
RENDER_PROXY_URL=https://your-render-proxy.onrender.com
GATEWAY_SHARED_SECRET=a-long-random-string
```

### 4. Laptop agent
```bash
cd laptop-agent
python jarvis_setup.py          # creates .venv, installs libraries, tests the connection
python jarvis_setup.py --pair   # pair this laptop with a one-time code
```
To start at login on Windows without administrator rights, put a small script in `shell:startup` that runs `agent.py` and `wake_listener.py` with `pythonw.exe`.

### 5. Phone app
Follow `mobile-app/BUILD_APK.md`. Set the `BRAIN_URL` and `BRAIN_SECRET` secrets in a **private** GitHub repository and run the `build-apk` workflow. Install the APK, then pair it by saying "Jarvis, pair a new phone".

## Example commands

- "Jarvis, how many devices are connected?"
- "Jarvis, open VS Code on my laptop."
- "Jarvis, set the laptop volume to 30 percent."
- "Jarvis, take a screenshot."
- "Jarvis, ring my phone."
- "Jarvis, I'm going to work for one hour, stay active." (lab mode, no wake word needed)
- "Jarvis, pair a new phone." (asks for spoken random words first)

## Testing

```bash
pip install pytest
pytest tests/
```
The suite covers routing, security rules, device pairing, voice enrollment, maintenance and more. It also includes a 1,000-sentence routing test. The tests use stand-ins for real phones, laptops and live services.

## Project status

| Part | Status |
|---|---|
| Brain server, web terminal | Working and deployed |
| Laptop agent | Working, starts at login |
| Phone app | Built and paired. Always-on connection is still being stabilised |

**Limitations**
- Native Android and Kotlin code has not been tested on many devices.
- Some phone makers stop background apps unless battery and auto-start settings are changed.
- The native Whisper bridge for the phone is built but switched off.

## Roadmap
- Keep the phone connection inside the always-listening background service.
- A silent mode that turns off spoken replies on the phone.
- Measure and publish typical response times.

## License

Released under the [MIT License](LICENSE).

## Author

**Sujal Gaikwad** · BSc Information Technology
[GitHub](https://github.com/sujal-project) · [LinkedIn](https://www.linkedin.com/in/sujal-gaikwad-8b2362410) · [Portfolio](https://portfolio-resume-nu-nine.vercel.app/)
