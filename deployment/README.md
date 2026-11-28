# Jarvis — Deployment Guide

Deploy order matters: bring up the brain server first, then the proxy, then
the web gateway, so each layer has the URL/secret it needs from the one below it.

## 1. AWS EC2 — Brain Server

1. Launch an Ubuntu 22.04 instance. **Size matters:** the brain loads PyTorch,
   SpeechBrain (voice ID), Kokoro (voice output), Whisper and ChromaDB at once.
   A `t2.micro` (1 GB RAM, Free Tier) will very likely run out of memory or be
   painfully slow. Use at least 4 GB RAM (e.g. `t3.medium`); if you must try a
   small one, add a 4 GB swap file and expect slow replies.
   Open inbound ports **80 and 443** (HTTPS). Do NOT open 8000 — the brain is
   only reachable through the HTTPS front door (Caddy). Your phone and laptop
   connect directly, so 443 has to be reachable from the internet; the secrets
   + HTTPS are what protect it.
   You also need a domain name — use a **free DuckDNS name** (see below).
   HTTPS certificates are issued for a name, not a bare IP.

   **Free domain with DuckDNS (2 minutes):**
   1. Go to `duckdns.org`, sign in with GitHub or Google (free, no card).
   2. Type a name (e.g. `your-name-jarvis`) → *add domain*. Copy the **token** at the top of the page.
   3. In `.env` set `DOMAIN=your-name-jarvis.duckdns.org`, `DUCKDNS_DOMAIN=your-name-jarvis` and `DUCKDNS_TOKEN=<token>`.
      The server itself keeps the name pointed at its address (it checks every 5 minutes), so
      you don't need to do anything if the address changes.
   4. After the first `docker compose up`, wait a minute or two — Caddy fetches the free
      Let's Encrypt certificate as soon as the name points at the server.
2. SSH in, install Docker: `curl -fsSL https://get.docker.com | sh`
3. Copy the `cloud-server/` folder to the instance (`scp -r cloud-server ubuntu@<ip>:~`).
4. `cp .env.example .env` and fill in real values (Groq key, Neon URL, etc.).
   Set `DOMAIN=` to your domain. In `BRAIN_SHARED_SECRET` you can list several
   secrets separated by commas — give the proxy, the laptop and the phone one
   each, so a leaked phone app can be revoked by deleting just its value.
   Also set `GROQ_FAST_MODEL` (see `.env.example`).
5. Enroll your voice once, before exposing the service. **Easiest: put 5 to 10
   recordings of yourself in `cloud-server/voice_samples/`** (copy them to the server with
   scp — NOT via git; the folder is gitignored and kept out of the Docker image), then
   `docker compose restart jarvis-brain` — it enrolls you at startup and logs "Voice enrolled
   from …". Set `ENROLL_DELETE_AFTER=1` to delete the recordings afterwards. **Or in the
   phone app** — tap **Enroll my voice** (or say "Jarvis, enroll my voice"). It shows
   6 sentences, records each for 5 seconds with the phone's own microphone, uploads
   them and tells you the result. Nothing to convert or copy. (Replacing an existing
   voiceprint first asks for a short confirmation clip that must match your current voice.)
   Alternative from the command line — record 5+ short clips of yourself speaking
   different sentences (2+ seconds each, quiet room, same mic you'll normally use;
   wav, m4a, mp3 or ogg all work), then:
   `python voice_auth.py enroll clip1.m4a clip2.m4a clip3.m4a clip4.m4a clip5.m4a`
   Several samples matter — one clip makes a weak voiceprint. This also
   auto-calculates your match threshold from how consistent your own
   samples sound, rather than using a guessed number.
   Optionally set `VOICE_DATA_KEY` in `.env` first (see that file) to
   encrypt the voiceprint at rest — generate one with the command shown
   there.
6. `docker compose up -d --build` (starts the brain plus Caddy, which fetches
   the HTTPS certificate automatically on first start — give it a minute).
7. Confirm: `curl https://<your-domain>/healthz`
   (For a throwaway local test only, `docker-compose.http.yml` runs plain http
   on port 8000. Never use it on the internet.)
8. Use `https://<your-domain>` as `AWS_BRAIN_URL` (proxy) and as `BRAIN_URL`
   when building the phone APK. The proxy and the APK build both refuse
   `http://` unless you set an explicit override.

## 2. Neon PostgreSQL — Access Ledger

1. Create a free project at neon.tech.
2. Copy the connection string into `cloud-server/.env` as `NEON_DATABASE_URL`.
   The schema is created automatically on first boot (`ledger.init_schema()`).

## 3. Render — Stealth Proxy

1. New Web Service on render.com, pointed at `proxy-service/`.
2. Build command: `go mod tidy && go build -o app .` — Start command: `./app`
3. Set env vars: `AWS_BRAIN_URL` (your EC2 address), `GATEWAY_SHARED_SECRET`,
   `BRAIN_SHARED_SECRET` (must match the EC2 `.env` value).
4. Confirm: `curl https://<your-app>.onrender.com/healthz`

## 4. Vercel — Web Gateway

1. `vercel` from inside `web-gateway/`, or connect the repo in the Vercel dashboard.
2. Project Settings → Environment Variables:
   - `RENDER_PROXY_URL` = your Render URL
   - `GATEWAY_SHARED_SECRET` = must match Render's value
3. Deploy. Copy `components/HiddenTerminal.tsx` into your existing
   `portfolio-resume-nu-nine` project and mount it once in the root layout,
   per the comment at the top of `app/page.tsx`.

## 5. Laptop Agent + Wake-Word Listener (Acer)

1. `pip install -r laptop-agent/requirements.txt` (now includes `faster-whisper`,
   `sounddevice`, `edge-tts`'s playback counterpart `playsound`).
2. `cp .env.example .env`, fill in `BRAIN_URL` and `BRAIN_SHARED_SECRET`.
3. Run both processes:
   - `python agent.py` — receives dispatched actions (open apps, Docker, etc.)
   - `python wake_listener.py` — listens for "Hey Jarvis" and *initiates*
     commands, using the real Faster-Whisper model from your Section 18/14
     tech stack (downloads the `tiny.en` model, ~75MB, on first run).
4. For always-on: install both `jarvis-agent.service` and
   `jarvis-wake-listener.service` via systemd (Linux) or two Scheduled Tasks
   at logon (Windows) so they survive reboots.

## 6. Mobile App (Vivo phone)

Needs Android Studio + SDK to actually build an APK — not something this
sandbox can produce. Follow `mobile-app/README.md`; the wake-word/voice
pipeline (`src/VoicePipeline.ts`) is now wired in, along with real audio
capture for biometric verification and TTS playback of replies.

## 7. New features — setup steps

### Vision (Jarvis can look at photos)
No setup beyond your existing `GROQ_API_KEY` — it uses a Groq vision model.
Set `GROQ_VISION_MODEL` in `.env` if Groq's current vision model ID differs
from the default (`qwen/qwen3.8-27b`, a Preview model) by the time you deploy —
check Groq's model list, these names change.

### Always-listening phone (background service)
1. Add the manifest entries and OkHttp dependency described in
   `mobile-app/README.md`'s "Always-listening background service" section.
2. After installing the app, go into your phone's battery settings and
   disable battery optimization for it — Vivo (like most Android makers)
   will otherwise kill the background listener after a while. This is a
   phone setting, not something the app can fully control.

### Calendar and to-do list
1. In Google Cloud Console: create a project, enable the "Google Calendar
   API", create a Service Account, download its JSON key.
2. Share your actual Google Calendar with that service account's email
   address (Calendar Settings -> "Share with specific people").
3. Put the JSON key's path in `.env` as `GOOGLE_CALENDAR_CREDENTIALS_PATH`.
4. To-do list needs nothing — it's a plain JSON file next to your ChromaDB
   data, works immediately.

### Habit learning
Nothing to set up — it starts logging the moment commands start coming in.
It needs a handful of repeats of the same thing at the same hour before it
says anything (`MIN_OCCURRENCES_TO_FLAG` in `habits.py` if you want it to
notice patterns faster or slower).

### Email (Gmail)
1. In Google Cloud Console: enable the "Gmail API", create an OAuth Client
   ID (type **Desktop app**, not Web — this matters), download it as
   `credentials.json` into `cloud-server/`.
2. On your laptop (needs a real browser — the EC2 box doesn't have one):
   `python oauth_setup.py`. Log into Google, approve access.
3. Copy the `token.json` it creates up to your EC2 server's `cloud-server/`
   folder. Set `GMAIL_TOKEN_PATH` in `.env` if you put it somewhere else.
4. Edit `cloud-server/contacts.json` to add real names and email addresses
   — this is what lets you say "email my mentor" instead of reciting an
   address. There's no voice command to add a contact; getting an email
   address exactly right by voice is too failure-prone to trust.

### Real reminders (Jarvis actually speaks up later)
Nothing extra to set up — it reuses your existing Groq key (to work out the
date/time) and Kokoro voice (to speak it). Two things worth knowing:
- It saves reminders to a JSON file next to your ChromaDB data — back that
  up along with everything else if you care about not losing them.
- Delivery has two paths: an instant push if a phone/laptop happens to be
  connected right when it's due, and a "catch-up" check every ~60 seconds
  on both phone and laptop for anything that was missed. So worst case, a
  reminder is up to about a minute late — never lost.

### Real internet search (automatic — no command needed)
1. Go to `app.tavily.com`, make a free account (1,000 searches a month free,
   no credit card needed) and copy the API key.
2. Put it in `.env` as `TAVILY_API_KEY`. (Without a key Jarvis still searches
   using Tavily's free keyless mode, just rate-limited.)
3. **Never turn on "pay as you go" in your Tavily account.** Jarvis also stops
   itself at `TAVILY_MONTHLY_CAP` (900) searches a month, and tells you plainly
   when search is unavailable instead of guessing.

That's it — Jarvis decides on his own whether a question needs a live
search (news, prices, current events, anything that changes often) or can
just be answered normally. You never have to say "search the internet" —
though you still can, and it'll work the same way.

### Maps and location (multi-command support included)
Nothing to sign up for — this uses free OpenStreetMap tools (Nominatim,
Overpass, OSRM), no API key, no card, ever. Two things worth knowing:
- "Find nearest X" and "get directions" need to know where you are first —
  ask "where's my phone" (or similar) at least once so there's a location
  saved to search from. It's remembered after that, even across restarts.
- These are free public servers meant for light personal use, not heavy
  traffic — fine for one person's assistant.

Multi-command sentences ("find the nearest combini and turn off the
bathroom light") now actually run every part, not just the first one
recognized — Jarvis splits them apart himself before acting. Nothing to
set up for this, it works automatically.

### Open any app + search in any app (laptop and phone)
No new account needed — this is all local code, no external service.
- **Laptop:** "open Notepad", "open Discord" — a real generic launcher, not
  a fixed list. Best-effort across Windows/Mac/Linux; if a specific app
  name doesn't match how it registered itself, tell me the exact app and
  I'll add a hardcoded fallback for it.
- **Phone:** needs `QUERY_ALL_PACKAGES` in the manifest (added
  automatically by the build script) — fine for your own sideloaded build, restricted
  for anything published on the Play Store, which doesn't apply here.
- **Search in an app** ("search Mr Beast on YouTube", "look up earbuds on
  Amazon") works the same way on both — Jarvis builds the real search
  link centrally, then just opens it. Known apps (YouTube, Amazon,
  Wikipedia, Spotify, GitHub, Reddit, etc.) get sent straight to their
  real search page; anything else falls back to a plain web search
  combining the app and your query, still useful even for apps not on the
  known list.

### Guest voice access (up to 3 people)
No setup needed beyond your own owner enrollment — this is all built on
the same voice-biometric system. How it works:
1. You say something like "Jarvis, I want to give access to someone."
2. Jarvis listens for **three separate short phrases** from the new
   person, one at a time (asks for the next one after each) — the same
   "several samples make a real voiceprint" reasoning as your own
   enrollment, not just one clip.
3. From then on, their voice can give commands too — but only from a
   deliberately limited, safe list: lights, fan, AC, weather, basic chat.
   No email, no calendar, no security commands, no laptop control, nothing
   that could grant further access to anyone else. This limit is hard-coded
   as a backstop — it can't be widened by a voice command, on purpose.
4. "Jarvis, who has access?" lists current guests. "Revoke [name]'s access"
   removes them.
5. Maximum 3 guests at once, enforced in code, not just a suggestion. A
   voice too close to your own is refused during enrollment — can't tell
   you and a guest apart safely, so it won't try.

### Security hardening — what's real and what isn't

**What's genuinely improved:**
- **Auto-calibrated threshold, not a guess** — set from how consistent
  your own enrollment recordings sound to each other.
- **Encrypted voiceprints at rest** (optional, `VOICE_DATA_KEY`) — a
  tampered or unreadable file fails closed, not open.
- **Ambiguous matches resolve to the lower-privilege identity** — if a
  voice could be you or a guest, it's treated as the guest.
- **Failed-attempt lockout is per-device, not global** — 3 failed voice
  checks within 10 minutes locks out commands from *that* phone/laptop/web
  entry point for 5 minutes, plus a phone alert about the repeated
  attempts. A stranger failing on your phone doesn't also lock out your
  laptop, which did nothing wrong.
- **A live spoken challenge for the highest-value actions** — granting or
  revoking guest access, sending email, and a few other sensitive actions
  don't run immediately even on a correct voice match. Jarvis asks for
  three random words first ("say: amber, harbor, quartz") and only acts if
  those exact words are heard in a fresh recording within 45 seconds. A
  replayed clip of you from yesterday can't answer a challenge it's never
  heard — this is deliberately stronger than just demanding a higher
  match score, which a good enough replay could still clear.
- **What you said is checked against what was actually heard** — every
  owner-verified command gets independently transcribed from the real
  audio, server-side, and compared to the text the app claims you said.
  Without this, a stolen recording of you saying something harmless could
  be sent alongside any command text at all, since the biometric check
  only confirms whose voice it is, not what was said.
- **Owner-only actions are hard-blocked for guests, no exceptions** —
  granting access, revoking it, security commands — a fixed list a guest
  can never reach regardless of what the owner tries to grant them.

**What this cannot fix, honestly, for anyone:** voice biometrics alone has
no defense against a good recording or AI voice-clone of the real owner's
voice being played back — that's an unsolved, industry-wide limit of
voice-only authentication, not a gap specific to this project. The
lockout and stricter high-security threshold raise the cost and reduce
the blast radius of an attempt like that; neither one makes it impossible.
If that risk matters a lot to you, a second factor (e.g. requiring the
secret phrase from the web portal too, not just a voice match) would be
the next real step up — ask if you want that built.

### Create and edit documents on phone AND laptop (works with the laptop off too)
No setup needed — uses your existing Groq key, and the document libraries
are pure Python (no extra system packages). The content-writing and
file-building happens entirely on the cloud server, which is why asking
from your phone works even with the laptop fully shut down.
- "Make me a Word doc about X", "create a PDF of Y", "make an Excel sheet
  tracking Z" — DeepSeek writes the actual content, Jarvis builds the real
  file, and sends it to whichever device you asked from: your phone's
  Downloads folder if you asked from the phone, or your laptop's Downloads
  folder (via the existing laptop agent) if you asked from the laptop.
- "Add a section about..." / "make it shorter" — revises whatever Jarvis
  most recently created for you and resends it to that same device.
- Asking from the **web portal** still delivers to your phone by default —
  the web portal doesn't keep an open connection of its own to push a file
  to directly.
- **Honest scope:** "edit" only works on something Jarvis made itself in
  the current server session (lost on a restart) — it can't open and edit
  a file that's already sitting on your phone from somewhere else. That
  would need the phone to upload the file first, which isn't built.
- Guests can't use this — documents may contain things only you should see.

### Edit a real, already-existing file (not just one Jarvis made)
No setup needed — uses your existing Groq key, plus `pypdf` for reading
PDFs (added to requirements). This is a genuinely different feature from
the "edit what I just made" one above:
- "Edit resume.docx to add my new job" (laptop), or the same from your
  phone — Jarvis finds that real file in your Downloads folder, reads its
  actual content (Word, PDF, or Excel), asks DeepSeek to revise it per
  your instruction, and saves the result.
- **Never overwrites the original** — the edited version is saved
  alongside it with "_edited" added to the name, so nothing you had is
  lost if the edit isn't what you wanted.
- Matches filenames loosely (so "edit the resume" can find
  "Sujal_Resume_2026.docx") — if you have several similarly-named files,
  be specific enough to avoid editing the wrong one.
- Guests can't use this either, same reasoning as document creation.

### Memory now lasts 5 years, plus a separate permanent 1GB vault
- **Rolling memory** (`MEMORY_RETENTION_DAYS`) is now 1825 days (5 years)
  instead of 2 — still auto-purged nightly past that age, just a much
  longer window. No setup needed, already the new default.
- **A completely separate, permanent store** — "remember this forever:
  my locker combination is 4-8-15" saves it where it will NEVER be
  auto-deleted by age, unlike everything else. It's its own vault, not
  part of the regular rolling memory.
- **Capped at 1GB, enforced in code** — once full, new permanent saves are
  refused rather than quietly deleting something old (that would defeat
  the point of "forever"). You get a phone alert the moment it crosses
  90% full, and another the moment it actually fills up completely.
- "How full is my lifetime storage?" gives you a real usage number any time.
- Things saved here are actually used in conversation too — not just
  stored and forgotten, Jarvis draws on them when relevant.
- Guests can't save to this or check it — same reasoning as everything
  else personal.

### Live two-way translation mode
No setup needed — uses your existing Groq key. How it works:
1. Say "start translation" or "translation mode on" — add a language if
   you want ("start translation for Japanese"); if you don't, Jarvis asks.
2. From that point, **no wake word is needed** — both your laptop and
   phone listen continuously and send everything straight through,
   confirmed directly from the server's own response each time (never
   something the app just assumes on its own).
3. **Anyone's voice is accepted during an active session** — the whole
   point is translating for someone who was never enrolled at all. Only
   starting/stopping the session is owner-only; once it's running, the
   normal voice-biometric gate is intentionally bypassed for its duration.
4. Jarvis automatically figures out which of the two languages was just
   spoken and translates it to the other one — you don't have to say
   which direction each time.
5. Say "stop translation" / "translation mode off" to end it — checked as
   plain words first, so ending the session doesn't itself get translated.
6. If nobody says anything for 5 minutes, it turns itself off
   automatically — same safety pattern as lab mode.
- **Not just Japanese** — works for any two languages Groq can translate
  between, which is effectively any language pair worth naming.
- Guests can't start or stop this (though their voice gets translated
  fine once an owner has started a session).

### Rename the assistant / change the wake word
Say "from today your name is Friday" or "I want to change your name to
Max". No setup needed.
- The name is the wake word: "Hey Friday ..." or just "Friday ...". It's
  saved on the server, so it survives restarts.
- **It's treated as a sensitive action**: owner-only, and Jarvis asks for
  the three-random-words spoken challenge first. Reason: renaming is a
  lockout vector — someone who got in could rename the assistant so your
  own wake word stops working.
- **Propagation:** the phone app (if open) switches instantly. The laptop
  wake listener and the phone's background service are separate processes
  with no live connection, so they pick the new name up within about a
  minute from their regular check-in. No restarts needed anywhere.
- The AI's own sense of its name changes too — ask it "what's your name?"
  afterwards and it answers with the new one. Its *personality* stays
  modeled on the movie's J.A.R.V.I.S. regardless of what it's called.
- **Choose the name with the speech recognizer in mind.** The wake word
  only works if the recognizer can reliably transcribe it. Common names and
  words (Friday, Max, Nova) work well; invented or unusual spellings may be
  misheard and simply never trigger. Very common everyday words ("computer")
  can trigger by accident in ordinary conversation. If a new name
  seems unreliable, rename it again.

## What changed in this pass
- **Voice output swapped to Kokoro-82M** (was Edge-TTS): `cloud-server/tts.py`
  now runs a real local neural TTS model. Trade-off worth knowing: this adds
  real CPU inference time per reply on your free-tier EC2 box instead of a
  near-zero-cost remote API call — see the comment at the top of `tts.py`.
  Audio format changed from MP3 to WAV throughout (web terminal, laptop wake
  listener, phone app) to match Kokoro's native output.
- **PyAutoGUI keyboard/mouse control** (Section 18's "simulates keyboard
  strokes and controls mouse movements"): added `type_text` and
  `mouse_control` intents/handlers — mouse control is deliberately limited
  to click/double-click/right-click and coarse screen-position moves, since
  voice isn't a precise pointing device for arbitrary coordinates.
- **Phone file transfer finished:** `send_resume_to_laptop` now actually
  reads a file via `react-native-fs` instead of stubbing out; incoming files
  are saved to the phone's Downloads folder.
- **Phone accelerometer finished:** a live `react-native-sensors`
  subscription now backs `get_accelerometer` instead of a placeholder note.
- Still true, and not changing: no compiled APK, no real whisper.cpp Android
  binary — see `mobile-app/README.md` for exactly why those need their own
  separate Android NDK build project.
- **Model:** the default is now gpt-oss-120b for chat and gpt-oss-20b for small jobs (Groq retired the Llama models in 2026), with an
  automatic switch to the next model in the fallback list when the free daily allowance runs low (see `UPGRADE_GUIDE.md`,
  section 0b). Check Groq's console for the current model IDs, since hosted model names change over time.
- **Voice output (Section 15/19 Step 6/7):** `cloud-server/tts.py` synthesizes
  replies via **Kokoro-82M** (a real local neural TTS model, run on the EC2
  box itself) and every `/command` response now includes `audio_base64` (WAV).
  The web terminal, phone app, and laptop wake listener all play it back.
- **Voice input & wake word (Section 15 Step 1):** the laptop now has a real
  Faster-Whisper wake-word listener (`wake_listener.py`); the phone has a
  wake-word loop too, via `@react-native-voice/voice` (an honest substitute
  for a compiled Faster-Whisper Android binary — see the note at the top of
  `VoicePipeline.ts` for why).
- **Biometric gatekeeper actually enforced (Section 15/17/19 "Gatekeeper"
  step):** previously only the code existed but no client sent real audio.
  Now the web portal records real mic audio via `MediaRecorder`, the phone
  records via `react-native-audio-recorder-player`, and the laptop wake
  listener sends its recorded chunk too — all three now get a genuine
  voiceprint check, not just a text-only bypass.
- **Proactive security response (Section 20, point 2):** a failed voice
  check now automatically triggers a webcam + screen capture on the laptop
  (if connected) and pushes an alert straight to the phone — no manual
  `secure_perimeter` command needed, matching "he doesn't panic or ask
  follow-up questions."
- **In-character replies (Section 20):** device-command confirmations now
  come from `cloud-server/personas.py` (hand-written Jarvis lines) instead
  of a generic templated string, e.g. "Workspace initialized, sir." instead
  of "Right away, sir — open vscode."
- **Low-battery proactive warning (Section 16):** the phone app polls
  battery level every 5 minutes and has Jarvis speak a warning once when it
  first drops below 20%.
- The dispatcher does real semantic intent classification via Groq
  (`groq_client.classify_intent`) instead of literal keyword matching — see
  `cloud-server/intents.py` for the full registry of 65 recognized intents.
- Cross-device file transfer (resume phone↔laptop) is wired end-to-end on
  the laptop side; the phone side needs `react-native-fs` fully wired for
  reading arbitrary files from Android storage (noted inline in `App.tsx`).
- SMS reading, notification reading, and screen-lock need the native Android
  module in `mobile-app/android-native/` — see that folder's README section
  for the manual registration steps (Android doesn't allow those three to be
  fully automated from JS).
- Bluetooth vehicle control (drive/steer/collision-radar from your doc's
  "External Automation" category) is intentionally not implemented —
  actuating a real moving vehicle needs sensor feedback and failsafes this
  project doesn't have, and isn't something to wire up as a voice command.

## Costs

Everything above fits in free tiers (AWS EC2 Free Tier for 12 months, Render
free web service, Vercel Hobby, Neon free tier, Groq's free API quota) as
long as usage stays modest — confirm current limits on each provider's
pricing page since free-tier terms change over time.

## Security checklist before going live
- [ ] Rotate all three secrets (`GATEWAY_SHARED_SECRET`, `BRAIN_SHARED_SECRET`, any hub token) to long random values — never reuse the example strings.
- [ ] Only ports 80/443 open on the EC2 security group (never 8000). Don't restrict 443 to Render's IPs — your phone and laptop connect directly.
- [ ] Give each device its own secret in `BRAIN_SHARED_SECRET` (comma-separated); delete a device's value to cut it off.
- [ ] Phone APK: built with an `https://` `BRAIN_URL` (the build now refuses `http://`).
- [ ] Keep `/enroll` reachable only from your own machine (VPN/SSH tunnel), never public.
- [ ] Rotate secrets again if you ever share this code (e.g. on GitHub) — the `.env.example` files are safe to share, `.env` never is.
