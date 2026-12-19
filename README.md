# Jarvis: Voice-Controlled AI Personal Assistant

A self-hosted, voice-controlled assistant inspired by Iron Man's J.A.R.V.I.S. You speak to it from a hidden terminal on a portfolio website, from a laptop, or from an Android phone. It checks that the voice is really yours, understands the request, and runs it on the right device.

**Demo video:** `ADD LINK HERE` &nbsp;|&nbsp; **Portfolio:** https://portfolio-resume-nu-nine.vercel.app/ &nbsp;|&nbsp; **Author:** [Sujal Gaikwad](https://www.linkedin.com/in/sujal-gaikwad-8b2362410)

---

## Highlights

- **317 voice-command intents** across laptop control, phone control, reminders, web search, weather, maps, email, calendar, documents and chat.
- **Two-layer command routing.** A fast rule-based router handles common phrases with no API call. When no rule matches, an LLM on Groq picks the intent. One sentence with several requests is split and run in order.
- **Voice biometrics.** Every spoken command is matched to the enrolled owner's voiceprint (SpeechBrain ECAPA-TDNN). The match threshold is calibrated from the owner's own recordings. Strangers are refused.
- **Replay-attack defense.** The server runs its own speech-to-text and compares it with the claimed text. Risky actions ask for three random spoken words, so an old recording cannot trigger them.
- **Multi-device control.** Several laptops and phones can be paired. Each has its own name and its own secret, and each can be revoked on its own.
- **Spoken replies in English and Japanese** using Kokoro-82M, a local text-to-speech model.
- **Free-plan budget tracking.** The server counts Groq tokens per model and per day and switches to a fallback model before a free limit runs out.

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
    B[Brain server<br/>Flask + Socket.IO<br/>AWS EC2 + Docker + Caddy]
    B -->|orders over Socket.IO| L
    B -->|orders over Socket.IO| M
    B --- G[Groq<br/>gpt-oss models]
    B --- V[SpeechBrain<br/>voice check]
    B --- C[(ChromaDB<br/>memory)]
    B --- N[(Neon PostgreSQL<br/>audit log)]
```

**How one command flows**

1. A device records your voice and sends the audio and text to the brain server.
2. The server checks the lockout state, then matches the voice to the owner or to an enrolled guest. Guests get fewer permissions.
3. It compares the claimed text with its own Faster-Whisper transcript.
4. High-risk intents ask for a spoken challenge of three random words.
5. The router picks the intent. If no rule matches, the LLM classifier decides.
6. The server sends the order to the chosen laptop or phone, or answers it itself.
7. The reply is turned into speech and sent back.

## Tech stack

| Layer | Technology | Purpose |
|---|---|---|
| Web portal | Next.js 14, React 18, TypeScript (Vercel) | Portfolio site and hidden voice terminal |
| Relay | Go 1.22, Gin (Render) | Hides the real server address |
| Brain server | Python 3.11, Flask, Flask-SocketIO, Gunicorn | Command API and live device connections |
| Hosting | AWS EC2, Docker Compose, Caddy, DuckDNS | Server with automatic HTTPS and a free domain name |
| LLM | Groq API: `openai/gpt-oss-120b` (chat, documents), `openai/gpt-oss-20b` (intent picking, sentence splitting), Qwen 27B (fallback, image description). Optional local Ollama as a last resort. | Understanding requests and answering |
| Speech in | Faster-Whisper (`tiny.en` for English, `base` for Japanese) | Speech-to-text on the server and the laptop |
| Speech out | Kokoro-82M with espeak-ng (British male voice, Japanese voice) | Text-to-speech |
| Voice security | SpeechBrain (ECAPA-TDNN), PyTorch (CPU), Cryptography (Fernet) | Speaker verification and encrypted voiceprints |
| Data | ChromaDB, Neon PostgreSQL (psycopg2) | Long-term memory, audit log |
| Scheduling | APScheduler | Nightly maintenance and reminders |
| Web search | Tavily (monthly cap) | Internet search |
| Other services | Open-Meteo (weather), OpenStreetMap Nominatim, Overpass and OSRM (maps), TomTom (traffic, optional), Google Calendar and Gmail APIs, Home Assistant (smart home, needs your own entity IDs) | Weather, places, routes, calendar, email, lights |
| Documents | python-docx, fpdf2, openpyxl, pypdf | Create and edit Word, PDF and Excel files by voice |
| Laptop agent | Python, python-socketio, PyAutoGUI, OpenCV, Pillow, psutil, pycaw, screen-brightness-control, keyboard | Keyboard, mouse, screenshots, webcam, volume, brightness, system info |
| Phone app | React Native 0.74, TypeScript, Kotlin, Vosk, OkHttp, socket.io-client | Phone control and offline wake-word listening |
| Build | GitHub Actions (Node 18, Java 17, Android NDK 26) | Cloud APK builds |
| Tests | pytest, Node tests | Routing, security, devices, web route |

## Repository layout

```
cloud-server/        Flask brain server, router, intents, security, voice, memory, maintenance
laptop-agent/        Agent, wake-word listener, hotkey listener, setup installer
mobile-app/          React Native app and Android native modules (Kotlin)
web-gateway/         Next.js portfolio and hidden terminal (Vercel)
proxy-service/       Go + Gin relay (Render)
deployment/          Step-by-step deployment guide and where each secret goes
tests/               Automated tests and command evaluation sets
SETUP.md             Full setup guide
CHANGES.md           Change log
UPGRADE_GUIDE.md     Upgrade notes
REVIEW_BEFORE_DEPLOY.md   Checklist to read before deploying
```

## Documentation

| File | What it covers |
|---|---|
| [`SETUP.md`](SETUP.md) | Full setup from start to finish |
| [`deployment/README.md`](deployment/README.md) | AWS, Neon, Render and Vercel deployment |
| [`mobile-app/BUILD_APK.md`](mobile-app/BUILD_APK.md) | Building the Android APK |
| [`REVIEW_BEFORE_DEPLOY.md`](REVIEW_BEFORE_DEPLOY.md) | Checklist before going live |
| [`UPGRADE_GUIDE.md`](UPGRADE_GUIDE.md) | Upgrading an existing install |
| [`CHANGES.md`](CHANGES.md) | Change log |

## Security model

Voice biometrics can be made harder to fool, but never unbreakable. This project is built to make cheap attacks fail:

- **Fail closed.** A missing secret, an unreadable voiceprint file or a bad request is refused. It is never allowed.
- **Encrypted voiceprints.** The voiceprint is stored on disk encrypted with Fernet. A tampered file makes the check fail.
- **Per-device identity.** A device pairs with a one-time code (8 characters, valid for 10 minutes, single use). The server keeps only hashes, and revoking a device cuts it off at once.
- **Spoken challenge.** Destructive actions and pairing or revoking devices ask for three random words within 45 seconds. Every word must appear in the server's own transcript.
- **Lockout.** Three failed voice checks within 10 minutes lock that source out for 5 minutes. A security alert is also raised.
- **Rate and size limits** on the public web route: 10 requests per minute per IP, text up to 500 characters, audio up to about 2 MB.
- **Text-only requests** (no voice to check) are limited to a small allowlist of harmless commands.
- **Audit log.** Commands and failed checks are recorded in PostgreSQL.
- **Secrets stay server-side.** The browser never sees the relay address or the gateway secret.

Known limit: a real-time voice clone or a very good live impersonation of the owner could still pass the voice check.

## Getting started

Full steps are in [`SETUP.md`](SETUP.md) and [`deployment/README.md`](deployment/README.md). A short version:

### Requirements
- A Linux server with Docker and at least 4 GB of RAM. The brain loads PyTorch, so a 1 GB server will be slow or run out of memory.
- Free accounts: Groq, Neon, Vercel, Render and DuckDNS. Tavily is optional.
- A recent Python 3 on the laptop. Node.js 18 or newer for the web gateway and the phone build.

### 1. Brain server
```bash
cd cloud-server
cp .env.example .env        # fill in the values
docker compose up -d --build
```
Main settings in `.env`: `BRAIN_SHARED_SECRET`, `GROQ_API_KEY`, `NEON_DATABASE_URL`, `VOICE_DATA_KEY`, `DOMAIN`, `DUCKDNS_DOMAIN`, `DUCKDNS_TOKEN`, `TAVILY_API_KEY`, `TIMEZONE`.
Generate `VOICE_DATA_KEY` with:
```bash
python -c "from cryptography.fernet import Fernet; print(Fernet.generate_key().decode())"
```

### 2. Enroll your voice
Put 5 to 10 short recordings of your voice (3 to 6 seconds each, real commands starting with the wake word) in `cloud-server/voice_samples/` on the server, then restart:
```bash
docker compose restart jarvis-brain
```
With no voiceprint yet, the server enrolls you from that folder at startup. You can also run `python voice_auth.py enroll-folder`.

### 3. Relay (Render) and web gateway (Vercel)
Render: `AWS_BRAIN_URL`, `GATEWAY_SHARED_SECRET`, `BRAIN_SHARED_SECRET`.
Vercel (server-side only, no `NEXT_PUBLIC_` prefix): `RENDER_PROXY_URL`, `GATEWAY_SHARED_SECRET`.

### 4. Laptop agent
```bash
cd laptop-agent
python jarvis_setup.py          # creates .venv, installs libraries, tests the connection
python jarvis_setup.py --pair   # pair this laptop with a one-time code
```
`jarvis_setup.py` can also register start-at-login tasks. If Windows refuses (administrator rights), put a small script in `shell:startup` that runs `agent.py` and `wake_listener.py` with `pythonw.exe`.

### 5. Phone app
Follow `mobile-app/BUILD_APK.md`. Set the `BRAIN_URL` and `BRAIN_SECRET` secrets in a **private** GitHub repository and run the `build-apk` workflow. Install the APK, then pair it by saying "Jarvis, pair a new phone".

## Example commands

- "Jarvis, how many devices are connected?"
- "Jarvis, open VS Code on my laptop."
- "Jarvis, set the laptop volume to 30 percent."
- "Jarvis, take a screenshot."
- "Jarvis, ring my phone."
- "Jarvis, pair a new phone." (asks for three random words first)

## Testing

```bash
pip install pytest
pytest tests/
```
There are 186 automated tests. They cover routing, security rules, device pairing, voice enrollment, lab mode, maintenance and more. A fuzz test sends 1,500 random and hostile sentences to the router, and a labelled evaluation set checks that real commands reach the right action. The tests use stand-ins for real phones, laptops and live services.

## Project status

| Part | Status |
|---|---|
| Brain server, web terminal | Working and deployed |
| Laptop agent | Working, starts at login |
| Phone app | Built and paired. The always-on connection is still being stabilised |

**Limitations**
- Native Android and Kotlin code has not been tested on many devices.
- Some phone makers stop background apps unless battery and auto-start settings are changed.
- The native Whisper bridge for the phone is built but switched off.
- The Home Assistant wrapper uses placeholder entity IDs until you add your own.

## Roadmap
- Keep the phone connection inside the always-listening background service.
- A silent mode that turns off spoken replies on the phone.
- Measure and publish typical response times.

## License

Released under the [MIT License](LICENSE).

## Author

**Sujal Gaikwad** · BSc Information Technology
[GitHub](https://github.com/sujal-project) · [LinkedIn](https://www.linkedin.com/in/sujal-gaikwad-8b2362410) · [Portfolio](https://portfolio-resume-nu-nine.vercel.app/)
