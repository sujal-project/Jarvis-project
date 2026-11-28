# Upgrade guide — what you must do once

The code now covers the whole command list. A few things can only be done by you
(passwords, permissions, installs). Do them in this order.

## 0. Free web search and free domain (what we chose)
- **Web search → Tavily (free, no credit card, 1,000 searches a month).** Sign up at `app.tavily.com`, copy the key into
  `TAVILY_API_KEY`. Without a key it still works in Tavily's free "keyless" mode, just rate-limited. Jarvis stops itself at
  900 searches a month (`TAVILY_MONTHLY_CAP`) and says plainly when search isn't available. **Never enable "pay as you go"
  in your Tavily account.** (The old Brave search needed a credit card, so it was removed.)
- **Domain → DuckDNS (free).** Sign in at `duckdns.org`, add a name, copy the token; set `DOMAIN=yourname.duckdns.org`,
  `DUCKDNS_DOMAIN=yourname`, `DUCKDNS_TOKEN=…`. The server updates the name itself every 5 minutes, and Caddy gets a free
  HTTPS certificate from Let's Encrypt. Use `https://yourname.duckdns.org` as the proxy's `AWS_BRAIN_URL` and the phone app's `BRAIN_URL`.
- **Server → stays on AWS.** That is the one part that is *not* permanently free: new AWS accounts get credits for about
  6 months, and a server with 4 GB RAM plus its public IP address costs money after that. Set a billing alarm in AWS
  so the first charge never surprises you.

## 0b. Groq changed its models — and how Jarvis stays inside the free allowance
**Groq shut down the old models** (Llama 4 Scout on 17 Jul 2026; Llama 3.3 70B and Llama 3.1 8B on 16 Aug 2026). Jarvis now uses
the free-plan replacements. Check the names in your Groq console (`GET https://api.groq.com/openai/v1/models`) and fix `.env` if Groq renamed them:
- `GROQ_MODEL=openai/gpt-oss-120b` (chat, documents)
- `GROQ_FAST_MODEL=openai/gpt-oss-20b` (small quick jobs)
- `GROQ_FALLBACK_MODEL=openai/gpt-oss-20b,qwen/qwen3.8-27b` (used in this order when a model is nearly used up)
- `GROQ_VISION_MODEL=qwen/qwen3.8-27b` (a Groq *Preview* model — untested here for images, try one photo; Preview models can be removed any time)
- Optional last resort: `OLLAMA_URL=` (your own Ollama server: free, no limits, lower quality; the cloud server must be able to reach it, e.g. over Tailscale).

**These are "thinking" models.** The code now asks for `reasoning_effort=low` and adds 400 extra `max_tokens` so the hidden thinking never eats the
answer. (gpt-oss accepts only low / medium / high — never "none".) If replies come back empty or cut off, raise `GROQ_REASONING_BUDGET`.

Groq's free plan (late 2026, as read from third-party trackers of Groq's docs — **check your own console**): per model about 30 requests a minute,
1,000 requests a day, **8,000 tokens a minute** and **200,000 tokens a day**. Every model has its own allowance. **Never add a card or the
Developer plan** to your Groq account: on the free plan, going over only gives an error, never a bill.

What Jarvis does so you don't run out:
1. **Exact-phrase rules first** — most commands never touch the AI (0 tokens).
2. **A free local matcher** picks the 8 closest actions; the small AI model chooses among only those. Repeated sentences are remembered (0 tokens).
3. **Web search is decided with plain rules** (words like search / google / look up / latest / news / price / score / today),
   not by asking the AI. Say **"search the web for …"** to force one.
4. **Daily token counter per model**: at 85% of a model's allowance, calls move to the next model in `GROQ_FALLBACK_MODEL`; if Groq says
   "limit reached" he switches too; if all are used up he tries Ollama (if set), otherwise says so in plain words and device commands keep working.
5. Chat history sent with each reply is cut to the last 3 exchanges. Vision calls are counted too.
Rough capacity: **device commands unlimited**, roughly **100–300 AI chat answers a day** (an estimate, not measured: thinking tokens count),
and up to **900 web searches a month** (Tavily's free allowance, stopped at 900). Ask **"How much of my free AI allowance is left?"** any time.
Remember the 8,000-tokens-a-minute limit: several long questions in the same minute can hit a short "limit reached" pause.

## 0c. Enrolling your voice — two easy ways
**Way 1 — recordings in a folder on the server.** Record 5 to 10 short clips of yourself (3 to 6 seconds each, a different sentence each time, real
commands starting with "Jarvis…", any audio format, on the microphone you really use). Copy them onto the server into `cloud-server/voice_samples/`
with scp or WinSCP — **not through git**: that folder is in `.gitignore` and `.dockerignore`, so your recordings never reach GitHub or the Docker image.
Then `docker compose restart jarvis-brain`. With no voiceprint yet, Jarvis enrolls itself at startup and logs a line starting "Voice enrolled from".
It never overwrites an existing voiceprint by itself; to redo it: `docker compose exec jarvis-brain python voice_auth.py enroll-folder`. Set
`ENROLL_DELETE_AFTER=1` in `.env` to delete the recordings as soon as the voiceprint is built (recommended — they are a biometric key).

**Way 2 — in the phone app.**
In the phone app tap **Enroll my voice** (or say *"Jarvis, enroll my voice"* — the screen opens on the phone). Jarvis shows 6 short sentences, one at a
time, each starting with the wake word. Tap, read it aloud (5 seconds are recorded with the phone's own microphone — the same one your
commands are matched against), and after the last one the recordings upload and the server builds your voiceprint. You see the result:
how strict the match is and whether the voiceprint is stored encrypted (set `VOICE_DATA_KEY` on the server for that). Tips: quiet room, hold the phone
the way you normally do, speak naturally. If it says the recordings "don't sound consistent enough", just run it again in a quieter spot.
**Redoing it:** you first record one confirmation sentence that must match your CURRENT voice — so someone who only has the shared secret cannot
replace your voice with theirs. (If you lose your voice match entirely, recover from the server: `python voice_auth.py enroll clip1.m4a ...`.)
Server side: `GET /enroll/prompts`, `GET /enroll/status`, `POST /enroll/owner` (all need the shared secret).

## 0d. Lab mode — work or study without saying "Jarvis" every time
Say *"Jarvis, I'm going to work on a project for one hour, stay active"* (or "lab mode on for one hour", "stay active for 30 minutes",
"start Japanese practice and stay active for an hour"). Until it ends, any sentence of 2+ words that you say is treated as a command — **no wake
word needed** — on the laptop listener, the phone app (screen on) and the phone's always-listening service (the Vosk build).
- **Still voice-checked, every sentence.** The server matches your voice on each one; anyone else (a visitor, the TV, a guest) is ignored quietly — no
  alert, no failed-check count, and their words are not even transcribed. Risky commands still ask for the random words.
- **It ends** at the time you said, when you say "lab mode off" / "I'm done working", or — if you gave no length — after 30 quiet minutes
  (`LAB_MODE_IDLE_SECONDS`; every command restarts that clock). It can never run longer than 4 hours (`LAB_MODE_MAX_SECONDS`).
- **Japanese practice:** the server transcribes your Japanese itself, so short answers like "はい" are kept. (The phone app's screen-on recogniser is English
  only; for Japanese hands-free use the always-listening service with the Vosk model, or the laptop.)
- **Heads-up:** in lab mode everything you say near the device is treated as a command, so say "lab mode off" before a phone call or a chat with someone.
  The always-listening service also uploads every utterance near the phone for the voice check until lab mode ends (battery and data).
- Without the Vosk model the always-listening service falls back to the old recogniser and does not support lab mode.

## 0e. Nightly maintenance — Jarvis looks after himself
Every night at a fixed time (default **03:00** in your `TIMEZONE`, set with `MAINTENANCE_TIME` or by voice: *"set maintenance time to 2 AM"*) the server runs a
safe maintenance round, and keeps doing it every night for as long as it runs:
- **Backs up** your memories (and your voiceprint — only if it is encrypted with `VOICE_DATA_KEY`, never a plain copy), keeping the latest 7 of each.
- **Checks** the memory database, disk space (warns at 85% full), RAM (warns at 90%), the audit-log database, and refreshes DuckDNS.
- **Checks your Groq models still exist.** Groq retires models (that is what broke the AI in 2026). If one in `.env` disappears, you get an alert the same night.
- **Cleans** only stray old audio/image files from the server's own temp folder, trims in-memory caches, and warms the voice cache again.
- **Asks your laptop** (if it is on) to clear its temp files and browser cache. If it was off, it does this as soon as it next connects.
- **Never touches** your memories, recordings, Downloads, the recycle bin, or Docker images/volumes — those stay manual (and risky ones still need the random words).
- **Reports:** a report is saved; if anything needs attention, an alert goes to your phone. Ask *"how did last night's maintenance go?"*, *"run maintenance now"*,
  *"turn off nightly maintenance"* / *"turn on nightly maintenance"*.
- **Good-morning summary:** the first time you speak after a new maintenance report, Jarvis starts his answer with one short line, e.g. *"Good morning, sir.
  Overnight maintenance went smoothly — 9 checks passed, 12.0 MB freed."* — or, if something needs you, *"…found 1 thing needing attention: <what>. Say 'maintenance report'
  for details."* Each report is announced once; only to YOU (voice-verified owner — never a guest or a refused command); a "run maintenance now" you asked for yourself is not
  announced; a report older than 36 hours is skipped. The greeting follows the clock (morning / afternoon / evening). Say *"turn off the morning summary"* / *"turn on the morning summary"*,
  or *"repeat the morning summary"*.
- **Survives restarts:** if the server was off at the scheduled time, it catches up about two minutes after it starts again. Backups live in the `chroma_data` volume.
- Optional: `NIGHTLY_RESTART=1` also restarts the server for a clean slate, only when nobody used Jarvis for 15 minutes (Docker's restart policy brings him back).

## 0f. Setting up a new phone or laptop (see SETUP.md)
- **Phone:** install the same APK on any Android phone. The first launch opens the **Set up this phone** screen: it looks at the phone, asks your server what is missing, and shows a checklist
  with a **Fix** button on each item (a permission pop-up, or the exact Android Settings page for the special switches — Android never lets an app switch those on itself). It refreshes when you come back.
  Say *"Jarvis, set up this phone"* to reopen it, or *"Jarvis, check my setup"* to hear the result.
- **Laptop (Windows, macOS, Linux):** `python jarvis_setup.py` in the `laptop-agent` folder — checks Python, makes a `.venv`, installs libraries one by one, asks for your server address + secret and
  **tests them**, saves `.env` (private), shows what works on this laptop and the exact fix for the rest, and (if you say yes) starts Jarvis at login. `--check`, `--dry-run`, `--uninstall`.
- **One source of truth:** `cloud-server/device_setup.py` knows what each part of Jarvis needs; the phone screen, the installer and the voice answer all use it (`POST /setup/report`).

## 0g. Many phones and laptops — names, own secrets, one device per order
Every device can be **paired**: it gets a name ("Office laptop", "Vivo phone"), an id and its **own secret** (the server keeps only a hash). Unpaired devices keep working exactly as before until you pair them.
- **Pair:** say *"Jarvis, pair a new phone"* / *"pair a new laptop called Home laptop"* (needs the random words, because it lets a device in). Jarvis says a one-time code (also shown on your phones), valid 10 minutes, works once.
  Phone: *Pair this phone* → type the code → close and reopen the app. Laptop: `python jarvis_setup.py --pair` (or answer the pairing question). Wrong guesses are rate-limited and lock pairing for 10 minutes.
- **List:** *"how many devices do I have"* / *"list my devices"* → "You have 3 paired devices. Online now: Office laptop and Vivo phone. Offline: Home laptop (last seen 2 days ago)."
- **Orders go to ONE device:** the one you are speaking on, or the one you name (*"lock the office laptop"*, *"ring my vivo"*). Speaking on a laptop to a phone order → the phone you used last. Only if you
  name nothing and speak from the other kind. *Find / alarm* orders (ring, panic) go to every phone unless you name one. A named device that is off is said to be off, never guessed.
  Answers from other devices are ignored, and a late answer is spoken on the device you were using. Nightly maintenance still cleans every laptop.
- **Same sentence, two devices:** if two devices hear the same words within 3 seconds, only the first one is acted on (a device repeating itself is fine).
- **Cut one off:** *"Jarvis, revoke my Vivo phone"* (needs the random words) — it is disconnected and its secret stops working; every other device is untouched. *"rename the office laptop to work laptop"* renames.
- **Switch the old secret off:** when every device is paired, set `ALLOW_SHARED_SECRET=0` so an unpaired or revoked device can never connect. (Leave it at 1 while the web portal's proxy still uses the shared secret.)
- Setup check and `/devices` show which devices are paired.

## 1. Cloud server (AWS)
1. Copy the new `cloud-server/` over the old one.
2. Open `.env` and add the new lines from `.env.example` (TIMEZONE, GITHUB_USER, PORTFOLIO_URL,
   RENDER_PROXY_URL, USUAL_ROUTE_FROM/TO, LAPTOP_MAC…). Anything you leave empty just makes that one
   command say what is missing.
3. Check these model names exist in your Groq console, and change them in `.env` if not:
   `GROQ_MODEL`, `GROQ_FAST_MODEL`, `GROQ_FALLBACK_MODEL`, `GROQ_VISION_MODEL` (see section 0b).
4. `docker compose up -d --build` (the image now also installs `psutil` and Japanese voice support).
5. Use a server with at least 4 GB RAM. With Japanese mode on, a second speech model is loaded too.

## 2. Laptop
1. `pip install -r requirements.txt` (adds pycaw / comtypes for volume and screen-brightness-control).
2. Run `python agent.py` as before. Nothing else changes.
3. Volume needs Windows. Brightness works on laptop screens; most external desktop monitors don't allow it.

## 3. Phone — rebuild the APK (new Kotlin code + new permissions)
Rebuild with `build_apk.sh` as before, install, then grant these in Android settings (the app asks for some):
- **Notification access** → read your notifications
- **Do Not Disturb access** → Do Not Disturb, silent mode
- **Modify system settings** → brightness, screen timeout
- **Phone, Call log, Contacts** → missed calls, announcing who is calling
- **Microphone, Storage / Media** → recording to the laptop, sending recordings
- **Location (always)** and **Camera** (flashlight)
- **Battery: unrestricted** for Jarvis, so the background reports and call announcer keep running
- **Display over other apps** → lets Jarvis open Maps, other apps and settings while the app is in the background
  (the app asks for both of these once, the first time you open it with the phone unlocked)

## 3b. Using Jarvis while the phone is locked
- **Commands aimed at the phone work on a locked screen**: battery, Wi-Fi, ringing it, volume, flashlight, vibrate, texts,
  notifications, missed calls, location, recordings, storage, locking it, Do Not Disturb, and so on.
- **Things that open another screen need it unlocked** (open an app, Maps search / directions, a search inside an app,
  dark mode, eye protection, location settings, describing the phone screen). Jarvis says
  *"Your phone is locked, sir — unlock it and I'll do that straight away."*, holds the request for 3 minutes
  (`UNLOCK_WAIT_SECONDS`), and runs it the moment you unlock. If you don't, he says he's dropped it.
- **A picture or text sent from the laptop while the phone is locked** appears on the screen when you unlock.
- **Speaking to the phone — screen on or locked — every command is voice-checked.** The app sends the recording with the command and the
  server matches it to your voiceprint each time. **One breath works:** say *"Jarvis, let me know is Rakuten currently hiring new graduate
  software engineers"* with no pause. The app's always-on service owns the microphone and listens for the wake word offline (Vosk — free, no
  internet), keeps the last 1.5 s so the whole wake word is included, records until you stop talking, and sends ONE clip (wake word + command).
  The server (1) confirms the wake word was really said — a TV or a stranger that fooled the phone is ignored quietly, not counted as an intruder —
  (2) matches your voice on the clip, (3) transcribes it itself, cuts off the wake word, and runs the rest. If you say only "Jarvis" and stop,
  it beeps and waits up to ~8 s for the command. **This needs the Vosk model built into the app** (`VOSK_MODEL_DIR`, see `mobile-app/BUILD_APK.md`;
  the GitHub workflow downloads it for you). Without it the app falls back to the old recognizer: say the wake word, wait for the beep, then the
  command (a one-breath command there can't be voice-checked, so Jarvis explains how). **Random words are asked ONLY for risky commands** (send
  email, shut down / reboot / log out the laptop, stop all containers, prune images, purge memory, empty the recycle bin, clean the drive, delete
  temp downloads, clear logs, restart the server, change the wake word, guest access…): after your voice matches, *"please say: amber, falcon,
  bridge"* — your voice AND the words must match in a fresh recording. The list is `STEP_UP_INTENTS` in `security.py`. To let a few harmless
  commands run from the background listener without a recording (not recommended), set `PHONE_BG_TEXT_ONLY=check_weather,light_on,light_off`.
- Ask **"Is my phone locked?"** any time.
- Jarvis **cannot unlock the phone for you** (Android doesn't allow it, and a fingerprint can't be faked). He tells you, you unlock.

## 4. Website (Vercel) and proxy (Render)
Redeploy both. The website now tells the brain when the hidden terminal is opened and where from
(country / city from Vercel), and can show dashboard panels.

## 5. Check it
On any computer with Python: `python tests/run_tests.py` — 53 checks, including all 367 commands, the locked-phone flow, the free-service rules and the free-allowance tracking.

## Things that cannot work, and what Jarvis says instead
- **Live audio streaming between devices** (laptop music to the phone speaker, phone microphone live to the laptop).
  Jarvis explains this plainly and offers what does work: play replies on both devices, move the speaker, record
  from the phone into the laptop, send audio files.
- **Dark mode, eye protection, Night light, contrast, location on/off** — Android and Windows don't let apps change these.
  Jarvis opens the right settings page and says so.
- **Waking a sleeping laptop** needs Wake-on-LAN (set `LAPTOP_MAC`, enable it in the BIOS).
- **Live traffic** needs a free TomTom key; without it Jarvis gives the normal travel time.
- **The server's IP can't be hidden** — your phone and laptop connect to it directly. Jarvis tells you so.
- **Tailscale** is only checked if it is installed on the laptop.
