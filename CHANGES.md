# Update — November 2026: many phones and laptops — names, own secrets, one device per order

Before: a laptop only said "I'm a laptop" and a phone "I'm a phone", all on one shared secret. With several of each, an order for "the laptop" went to EVERY laptop, the count was always "2", the answer came from whichever
device replied first, and one lost phone could only be cut off by changing the secret everywhere. Now:
1. **Names and IDs** (`cloud-server/devices.py`, registry `devices.json` in the data volume): each device registers with a device id and a name. Sockets join a personal room `dev:<id>`. Unpaired devices keep working as before.
2. **Orders go to one device** (`call_device` + `devices.resolve_targets`): a device you NAME ("lock the office laptop", "ring my vivo" — numbers in model names optional; everyday-word names like "Home" need "laptop"/"phone" too; two equal matches = ambiguous = ignored) > the device you are speaking on
   (same kind) > every device for find/alarm orders (`ring_phone`, `panic_beacon`) > the only one online > the one used most recently. A named/needed device that is offline says so. Only the intended device's answer is accepted; late answers are spoken on the device you were using;
   maintenance still cleans every laptop (`everyone=True`). `router.DEVICE_NAME_HOOK` lets a name alone pick the kind.
3. **"How many devices"** lists each by name, online/offline, last seen, and any unpaired connections (`device_count`, `device_online`: "is the office laptop connected").
4. **Own pairing code and secret per device:** "pair a new phone/laptop [called X]" (needs the random words) makes a one-time code (8 chars, 10 min, single use, only a hash stored, max 5 open); `POST /pair` (no secret needed; 8 wrong codes in 10 min lock pairing) returns the device id + a 32-byte secret ONCE; only a hash is stored.
   Devices sign in with `X-Device-Id` + their own secret (HTTP and Socket.IO); a named device is judged ONLY on its own secret (a revoked device is refused even if it knows the shared secret). "revoke my Vivo phone" (needs the random words) disconnects it and kills its secret; "rename the X to Y".
   `ALLOW_SHARED_SECRET=0` switches the shared secret off once everything is paired. `GET /devices` lists devices (no secrets).
5. **Same sentence, two devices:** `devices.claim_command` — a sentence repeated by a DIFFERENT device within 3 seconds is ignored (`ignored`, `duplicate`); the same device may repeat itself.
- **Laptop:** new `device_auth.py` (own secret if paired, else shared) used by the agent, wake listener and hotkey listener; `jarvis_setup.py --pair [CODE] --name` (asks for a code, saves DEVICE_ID / DEVICE_SECRET / DEVICE_NAME, blanks the shared secret in `.env`).
- **Phone:** `Device.ts` + `PairDevice.tsx` (+ pairing row in the Setup screen), native `DeviceCreds.kt` / `DeviceModule.kt` (the always-listening and screen-capture services use the phone's own secret at once; the app needs one restart after pairing). Setup check gained a "Its own name and secret" area.
- Tests: 167 checks (18 new in `tests/test_multi_device.py`; `conftest.py` now keeps the real `call_device`). **Not tested: real phones or laptops, real Socket.IO connections (the tests use a stand-in that records emits), the Android/Kotlin/TypeScript (never compiled), or the real behaviour of two devices hearing one sentence.**
- Known limits: "where is my phone" asks the phone you used most recently (not every phone); the web portal has no device identity, so its orders go to the most recently used device; the 3-second repeat filter ignores the SLOWER of two genuinely different people saying the same words.

---

# Update — November 2026: easy setup on any phone or laptop

- **`cloud-server/device_setup.py` + `POST /setup/report`** (needs the shared secret; read-only): takes a small report from a phone or laptop and returns, in plain words, what is ready, limited,
  missing or impossible on that device, with the exact fix. Phone: 12 areas (microphone, always-listening incl. battery + maker Auto-start + offline voice model, Do Not Disturb, brightness, lock,
  messages, location, screenshots (Android 10+), camera, alerts, notifications, files). Laptop: 10 areas (core, wake word, hotkey, volume, brightness, webcam, Docker, VS Code/git, power,
  Windows-only extras) with per-OS rules (Windows / macOS / Linux incl. Wayland, root, PortAudio).
- **Voice**: "check my setup" / "what can you do on this phone / laptop" (`setup_check_phone`, `setup_check_laptop`: the device sends its report, the brain reads it back), "set up this phone" opens the screen.
- **Phone**: new native module `SetupModule.kt` (`JarvisSetup.getStatus()` + `open(key)` to the exact Settings page, incl. best-effort maker Auto-start pages) and `SetupWizard.tsx`: opens by itself on first launch,
  checklist with Fix buttons, refreshes on return, links to voice enrollment. **Also fixed a build-breaking bug in the original `App.tsx`: `RNFS` was imported twice.**
- **Laptop**: `laptop-agent/jarvis_setup.py` — one command for Windows / macOS / Linux: Python check, `.venv`, libraries installed one by one (one failure never stops the rest), asks for server address + secret and TESTS them
  (address, version, secret), writes `.env` (0600, keeps your other lines), runs the check, and optionally registers start-at-login (Task Scheduler / launchd / systemd user services; the hotkey listener only on Windows).
  `--check`, `--dry-run`, `--uninstall`, `--yes`. `setup_report.py` collects the laptop report (also used by the voice command).
- Docs: new `SETUP.md`; UPGRADE_GUIDE section 0f.
- Tests: 149 checks (17 new in `tests/test_device_setup.py`). **Nothing was run on a real phone, Mac, Linux desktop or Windows laptop: the Kotlin / TypeScript was never compiled, the installer's pip / schtasks / launchctl / systemctl calls were only
  planned and tested with stand-ins (and a dry run), and the maker Auto-start pages are best-effort (makers rename them).**

---

# Update — November 2026: good-morning summary of the night's maintenance

- The first command after a NEW overnight maintenance report now starts with a short spoken result: "Good morning, sir. Overnight maintenance went smoothly — 9 checks passed,
  12.0 MB freed." or "…found N things needing attention: <first one> and N-1 more. Say 'maintenance report' for details." (greeting follows the clock; always short).
- **Once per report, owner only.** `maintenance.claim_morning_summary()` marks the report as announced atomically (all `state.json` changes now go through one lock, so
  several devices speaking at once cannot both get it, and a night run / connecting laptop / briefing cannot overwrite each other). Only a voice-verified owner hears it; a
  refused command does not use it up; a manual "run maintenance now" and a report older than 36 hours are never announced; asking for the maintenance report yourself counts as the briefing.
- **Switch**: "turn off / on the morning summary" (`morning_summary_enable`), "repeat the morning summary" -> the full report. Both this and nightly maintenance must be on.
- `app.py`: the briefing is added to the reply before it is spoken (single and multi-command paths).
- Tests: 132 checks (7 new in `tests/test_morning_summary.py`). Not tested on a real phone or laptop; wording of the spoken line depends on the voice engine.

---

# Update — November 2026: nightly maintenance (automatic, safe, forever)

- **New `cloud-server/maintenance.py`**: every night at a fixed time (default 03:00 in TIMEZONE; `MAINTENANCE_TIME`, or "set maintenance time to 2 AM") it runs, in order and
  isolated from each other (one crashing check never stops the rest): memory backup (rotated, keeps 7), memory integrity, voiceprint backup (ONLY if encrypted), stray old
  audio/image files in the server's temp folder, disk (>=85%) and RAM (>=90%) warnings, in-memory cache trim + voice-cache re-warm, **a check that every configured Groq
  model still exists** (an alert names the missing ones), audit-log database check, DuckDNS refresh, and — if the laptop is connected — `clear_temp` and `clear_browser_cache`
  on it (caches only). A laptop that was off is cleaned when it next connects (within a day). It never touches memories, recordings, Downloads, the recycle bin or Docker.
- **Report + alert**: `last_report.json` and a 30-night history in the `chroma_data` volume; a problem sends a `show_alert` to the phone and writes an audit event.
- **Forever**: APScheduler cron job (misfire grace 3 h, coalesced); if the server was off for more than 26 h it catches up 2 minutes after starting.
  Optional `NIGHTLY_RESTART=1` (off by default) restarts the server only when nobody used it for 15 minutes.
- **Voice**: "how did last night's maintenance go", "run maintenance now", "set maintenance time to 2 AM", "turn off / on nightly maintenance" (4 new local intents, rule-routed).
- `app.py` starts it (`DISABLE_MAINTENANCE=1` to skip) and tracks `_last_command_ts`; the device-register event triggers the pending laptop clean-up.
- Tests: 125 checks (12 new in `tests/test_maintenance.py`). **Not tested: the real APScheduler firing at the set time (it is replaced by a stand-in in the test setup), a real laptop,
  the real Groq model list, or real disk pressure.**

---

# Update — November 2026: lab mode (work / study without the wake word)

The old "lab mode" was only a flag on the server: it said "microphone arrays are locked open" but no device read it, so you still had to say "Jarvis"
every time. Now it is real.
- **Say** "Jarvis, I'm going to work for one hour, stay active" / "lab mode on for one hour" / "stay active for 30 minutes" / "start Japanese practice and
  stay active for an hour"; **end** with "lab mode off" / "I'm done working", when the time is up, or after 30 quiet minutes if you gave no length (max 4 h).
  Router rules + `_duration_seconds()`; `lab_mode_on` / `lab_mode_off` handlers (`app.py`) set a fixed-length or open-ended session.
- **Every /command answer now carries `lab_mode_active` and `lab_mode_expires_in`** (like `translation_mode_active`), so each device knows whether to keep listening.
- **Wake-free requests** (`wake_free: true`): ignored unless lab mode is on; the voice is matched first and a non-owner voice is ignored QUIETLY (200 `ignored`, no
  failed-voice count, no intrusion alert, not transcribed); the server's own transcript is the command (wake word cut off if said); one-word murmurs are dropped
  (not in Japanese practice); risky commands still need the random words.
- **Clients**: laptop `wake_listener.py` (`lab_until`, sends `wake_free`), phone app `VoicePipeline.ts` + `App.tsx` (both the Android-recogniser loop and the native
  Whisper loop), and the always-listening `JarvisListenerService.kt` (`captureUtterance`, `labUntilMs`; ~0.2 s of speech starts a capture, ~1 s of silence ends it).
- `_handle_local()` now receives `params` (it did not before, so local intents could not read details like a duration).
- New settings: `LAB_MODE_IDLE_SECONDS` (default 1800), `LAB_MODE_MAX_SECONDS` (default 14400).
- Tests: 113 checks (9 new in `tests/test_lab_mode.py`). **Not tested on a real laptop or phone, and the Kotlin / TypeScript was never compiled.** Known limits: in lab mode
  everything you say near the device is a command (say "lab mode off" before a call); the phone app's screen-on recogniser is English-only; the always-listening service
  needs the Vosk model for lab mode (the old-recogniser fallback does not support it).

---

# Update — November 2026: the last 29 failures from the strict test

All 98 commands that failed the first strict 1000-command test now reach the right action (re-tested; the 1000 that passed still pass).
- **Camera**: "open Camera on my laptop" opens the Camera app (it used to take a webcam photo); "take a photo / snap a picture" still uses the webcam.
- **Email**: "write / send / draft an email to <person>" and "email my professor …" now reach `send_email` (it still asks for the random words). The
  conversation guard that sent every "write …" to chat now lets this through; "write me a poem", "write a function…" stay chat; "check my email" is unchanged.
- **Exchange rates**: "how many dollars is 100 euros", "convert 5000 yen to rupees" now route to `fx_rate`, and `integrations.fx_rate()` converts the AMOUNT in the
  right direction (before it ignored the number and could answer backwards). "exchange rate between X and Y" is unchanged (the rate for 1).
- **Server disk**: "how much disk is the server using" -> `server_disk` (it used to report the laptop's drive).
- **Phone**: "pulse / blink my flashlight" -> `toggle_flashlight` ("flash my torch" still turns it on); "panic alarm" -> `panic_beacon` ("emergency alarm" still rings
  60 s); "is my phone's location on" -> `location_status`; "record 10 seconds / 2 minutes from my phone microphone" keeps the length; "find the nearest ATM on my phone"
  no longer rings the phone ("find my phone" does).
- **Japanese**: "how often did I talk about Japanese" is a memory question, not practice mode.
- **Not app names any more**: "open maps for a pharmacy" (`open_maps_search`), "open directions to Pune on my phone" (`open_maps_directions`), "start / stop translation
  mode", "run a phone health check" (`phone_diagnostics`), "run my night routine" / "good night" (`routine_bedtime`; "night light" is unchanged), "run the unit tests"
  (`run_tests`), "start the editor" (`open_vscode`). The generic launcher now refuses names like "routine", "tests", "mode", "health" and leaves them to the AI. Plain
  "directions to X" and "find the nearest X" keep their spoken answers (`get_directions`, `find_nearest_place`).
- **Portal / deploy / lights**: "hide the terminal" only hides it (`ui_hide_terminal`, no log-out); "log me out of the portal" closes the portal session; "redeploy the Render proxy"
  -> `redeploy_render` ("is the proxy up" is still a status check); "run the leaving-home power cut" -> `leaving_home_scene` (the protocol/routine wording still runs the
  full routine); "the lamp in the bedroom" (room named after the word) now matches the light; "toggle the smart plug" -> `plug_toggle`.
- One phrase is counted as already correct: "Get my phone's location" -> `phone_where`, which speaks the place (the raw `get_location` action returns only coordinates).
- Tests: 104 checks (11 new in `tests/test_remaining_fixes.py`). Routing and handler logic only — nothing was run on a real laptop, phone, Home Assistant or live services.

---

# Update — November 2026: five bugs fixed (found by the strict 1000-command test)

1. **Fan speed crashed** — "fan speed 50 percent" had no verb, so it fell through to a light-dim rule and the server errored. `router.py` now treats any fan +
   speed / percent / maximum as `fan_speed`. `local_handlers.py`: dimming something that is not a light now asks "Which light do you want me to dim, sir?"
   instead of crashing.
2. **Fan percentage ignored** — "set the fan to 50 percent" only turned the fan on. Fixed by the same rule (the number is kept; "maximum" = 100).
3. **Containers** — only a few hard-coded names worked. "stop / start the web container" (or api, caddy, worker, jarvis-brain …) fell through to
   `docker_down` / `docker_up` = stop or start EVERYTHING, and "show logs for the X container" showed the whole stack. `_docker_name()` now reads any name
   before the word "container" (or after "called"); a single container can never mean "stop / start everything"; and a container with no name asks
   "Which container do you mean, sir?" (laptop agent) instead of guessing. "restart the X container" no longer silently defaults to the database.
   "stop all my docker containers" / "stop docker" / "start my containers" still do what they say (stop-everything also needs the random-words check).
4. **Rain forecast ignored the city** — "will it rain in Tokyo" answered for your home area. `_rain_place()` reads the city ("in New York in the next 3 hours",
   "in San Francisco tomorrow"); "my area", "the next 3 hours", "today" still mean your own location.
5. **Folders** — "open my Pictures / Music / Videos / Projects folder" was treated as an app name. Added them to the folder rule; the laptop agent now knows
   Music and Videos too.
- Tests: 93 checks (6 new in `tests/test_five_fixes.py`). Of the 98 failures the strict test listed, 69 are now fixed (these five plus the earlier phone-routing
  fixes); 29 are unrelated and remain (e.g. "how many dollars is 100 euros", "record 10 seconds from my phone microphone", "open maps for a pharmacy").
  The laptop-agent change (`laptop_extras.py`) was not run on a real laptop.

---

# Update — November 2026: enroll from a folder of recordings on the server

- **Drop 5 to 10 recordings in `cloud-server/voice_samples/` and restart** — with no voiceprint yet, the server enrolls you itself at startup
  (`voice_auth.auto_enroll_if_needed()` called from `app.py`'s main block). Any audio format; wav/m4a/mp3/ogg are converted automatically.
  It never overwrites an existing voiceprint on its own; `python voice_auth.py enroll-folder [folder]` redoes it on purpose.
  `ENROLL_DELETE_AFTER=1` deletes the audio files once the voiceprint exists. A folder that is empty, missing, too small or inconsistent just
  prints a plain reason; it can never stop the server from starting.
- **Privacy**: the folder is mounted by docker-compose from the host (`./voice_samples:/data/voice_samples`), listed in a new root `.gitignore` and in
  `cloud-server/.dockerignore`, so the recordings are never committed or baked into the image. Only `voice_samples/README.txt` ships.
- Tests: 87 checks (8 new in `tests/test_voice_folder.py`). Not tested with real recordings or the real SpeechBrain model.

---

# Update — November 2026: easy voice enrollment

- **In-app guided enrollment** (`mobile-app/src/EnrollVoice.tsx`): tap **Enroll my voice** or say "Jarvis, enroll my voice" (new phone action
  `open_voice_enrollment`). It shows 6 sentences, records 5 s of each with the phone's microphone, uploads them, and shows the result. No ffmpeg,
  no scp, no server shell.
- **Server** (`app.py`, `voice_auth.py`): `GET /enroll/prompts`, `GET /enroll/status`, `POST /enroll/owner`. Bad recordings are refused with a clear reason
  (too short / unreadable / not consistent). **Replacing an existing voiceprint needs a `confirm_clip` that matches the current voice**; a wrong
  confirmation changes nothing and counts as a failed voice check.
- **Command line** (`python voice_auth.py enroll …`): now accepts wav, m4a, mp3, ogg (converted automatically) and prints each recording's length.
- Tests: 79 checks (7 new in `tests/test_voice_enrollment.py`). **Not tested: the phone screen on a real phone, the real SpeechBrain embeddings, or
  how well 6 sentences enroll YOUR voice** — the tests use stand-in audio and embeddings.

---

# Update — November 2026: say "Jarvis, <command>" in one breath, voice-checked

- **Phone background listener**: replaced Android's SpeechRecognizer (it keeps the microphone and returns only text, so a one-breath command could not
  be voice-checked) with an offline **Vosk** wake-word engine in `JarvisListenerService.kt`. The service owns the microphone, keeps a 1.5 s pre-roll,
  records until you stop talking (about 1.3 s of silence, 15 s max) and sends ONE clip (wake word + command) with `wake_in_audio: true`.
  "Jarvis" alone -> beep -> waits up to ~8 s for the command. No Vosk model bundled -> automatic fallback to the old recognizer + beep flow.
  The microphone is released while the server answers and the reply plays, so Jarvis never hears himself.
- **Server** (`app.py`, `identity.py`): `identity.strip_wake_phrase()`; a clip with `wake_in_audio` is transcribed first and the wake word must be
  at the start (at most one word before it). No wake word / nothing after it -> `{"ignored": true}` (200, no voice-failure, no intrusion alert).
  Otherwise the voice is matched on the whole clip, the wake word is cut off, and the rest is the command (owner and guest).
- **Web search**: "hiring", "job openings", "open positions", "vacancies", "recruiting" now trigger a live search, like "latest" and "currently".
- **Build**: `scripts/patch-android.js` adds the Vosk dependency and copies the model from `VOSK_MODEL_DIR`; `.github/workflows/build-apk.yml`
  downloads `vosk-model-small-en-us-0.15`.
- Tests: 72 checks (6 new in `tests/test_one_breath.py`). **The Android/Kotlin and Gradle changes were never compiled or run; the Vosk
  library version, the model URL and its accuracy on the word "Jarvis" are unverified.** No real voice matching was tested either.

---

# Update — November 2026: voice biometrics on every phone command

- **Every phone command is voice-checked; only risky ones ask for random words.** The phone app (screen on) already sent a recording with every
  command. The always-listening background mode did not (it sent text only, so it had a tiny unchecked allow-list and asked for random words for
  everything else). Now:
  - `JarvisListenerService.kt`: "Hey Jarvis" -> beep -> it records the command itself (ends after ~1.2 s of silence) and sends only the
    recording. One-breath commands ("Hey Jarvis open Chrome") can't be voice-checked and are refused with a spoken explanation.
  - `app.py`: a recording with empty text from the phone is transcribed on the server and that transcript is the command (owner and guest).
    A text-only request from `phone_background` is refused ("I need to hear your voice…") and counts as neither a failure nor a challenge.
    Removed the 60-second "trusted after a check" window (`_bg_trust`, `BG_TRUST_SECONDS`).
  - `security.py`: `TEXT_ONLY_ALLOWED["phone_background"]` is now empty by default (opt in with `PHONE_BG_TEXT_ONLY=intent1,intent2`).
    `STEP_UP_INTENTS` (the risky list that asks for random words) gained: docker_down, docker_stop_all, docker_prune_images,
    docker_prune_network, memory_purge_now, empty_recycle_bin, delete_temp_downloads, clean_drive.
- Tests: 66 checks (the old "spoken check then trusted for 60 s" tests were rewritten for this design). **The Android code was not compiled or
  run, and no real voice matching was tested** (it needs your enrolled voiceprint and the SpeechBrain model).

---

# Update — November 2026: phone-first routing

When you speak on the PHONE, commands now default to the phone; naming a device ("on my laptop") always wins.
- `router.py`: "open <app>" -> phone app launcher when spoken on the phone (it used to need the word "phone"); Spotify and "open the browser"
  follow the device; "next / previous song" -> phone. VS Code and Terminal stay on the laptop unless you say "on my phone".
- Fixed: "open Spotify on my phone" and "open Terminal on my phone" used to open on the LAPTOP. "on my phone" is also stripped from the app name
  before it is matched against installed apps (it used to be part of the name, e.g. "chrome on phone").
- New phone actions `phone_media_next` / `phone_media_prev` (Kotlin `mediaNext` / `mediaPrevious` in JarvisExtrasModule.kt + PhoneExtras.ts).
  **The phone app must be rebuilt for these** (not compiled or run here).
- Screenshots: spoken on the phone, "take a screenshot" / "Jarvis take screenshot" now screenshots the PHONE (new action `phone_screenshot`).
  Spoken on the laptop it still screenshots the laptop; name a device ("laptop screenshot", "screenshot of my phone") and the name wins.
  Android always shows its own "Start now" screen-capture prompt first (no app can skip it), so the phone must be unlocked and you tap it once;
  then `ScreenCaptureService` saves one PNG to Pictures/Jarvis (shows in the gallery; needs Android 10+). Kotlin: `screenshotScreen()` in
  ScreenCaptureModule.kt, a `mode` flag through ScreenCaptureActivity.kt, `saveScreenshot()` in ScreenCaptureService.kt. **Rebuild the phone app;
  none of the Kotlin/TypeScript was compiled or run here.**
- Tests: 62 checks (6 new in `tests/test_phone_first.py`).

---

# Update — November 2026: Groq model replacement (free plan)

Groq retired `llama-3.3-70b-versatile`, `llama-3.1-8b-instant` (16 Aug 2026) and `llama-4-scout-17b-16e-instruct` (17 Jul 2026).
- `groq_client.py`: defaults are now `openai/gpt-oss-120b` (chat), `openai/gpt-oss-20b` (small jobs), fallback chain `gpt-oss-20b, qwen/qwen3.8-27b`.
  Thinking models are detected (gpt-oss, Qwen 3.x), asked for `reasoning_effort=low` (Qwen: `none`) and given extra `max_tokens` so tiny calls
  (10–30 tokens) don't come back empty. New optional last resort: local Ollama (`OLLAMA_URL`).
- `groq_budget.py`: knows the new models (200,000 tokens a day each); the fallback can be a list, so every model's own allowance is used.
- `vision.py`: default `qwen/qwen3.8-27b` (Preview model — untested for images here); now counted against the free allowance and stops politely when it is used up.
- `.env.example`, `UPGRADE_GUIDE.md`, tests updated. Test suite: 56 checks (3 new: thinking settings, Ollama last resort, vision allowance).
- NOT tested against the live Groq API (no internet in the build sandbox): model IDs, the `reasoning_effort` values and Qwen's image support must be confirmed in your own console.

---

# What was fixed in this pass

## 1. Socket.IO now needs the secret (cloud-server/app.py)
- New `connect` check: a socket without the right secret is rejected before it can join any room.
  The secret is accepted in the `X-Brain-Secret` header OR in the Socket.IO `auth` payload.
- `register` only accepts the rooms "laptop" and "phone".
- `file_transfer` and `action_result` are ignored from sockets that never registered.
- CORS is no longer open to everyone (set `SOCKETIO_CORS_ORIGINS` only if a browser page must connect).
- laptop-agent/agent.py and mobile-app/src/JarvisClient.ts now send the secret both ways.

## 2. Lockout can't be dodged by changing the source name (app.py)
- `source` is now passed through `security.normalize_source()`; unknown names all count as "other".

## 3. DeepSeek `<think>` problem (cloud-server/groq_client.py)
- All 23 Groq calls go through one function, `_post()`.
- Small jobs (intent, split, name/date extraction, yes/no) now use `GROQ_FAST_MODEL`
  (default `llama-3.3-70b-versatile`). Chat replies and documents use `GROQ_MODEL`.
- For R1-style models: `reasoning_format: hidden`, extra token room for thinking, and any leftover
  `<think>...</think>` text is stripped, so it is never spoken or breaks JSON.
- New `.env` line: `GROQ_FAST_MODEL`.  CONFIRM both model IDs exist in your Groq console.

## 4. Small bugs
- "fan" now matches only the whole word (not "fantastic").
- "describe the webcam" now reaches `describe_webcam` instead of just taking a photo.
- `/enroll` accepts `audio_paths` (a list, at least 3) and returns a clear error instead of crashing.
- Windows app launcher no longer uses a shell; app names are limited to plain characters.
- Memory: "recent" and "corrections" no longer load the whole database.
- Laptop listener keeps recording while you are still talking, so a command isn't cut at 4 seconds
  (`SPEECH_RMS_THRESHOLD` is a starting guess - tune it for your mic).
- Renamed a local variable in `/command` that hid the `identity` module.

# Second pass

## 5. HTTPS everywhere (cloud-server, proxy-service, mobile-app, deployment)
- `docker-compose.yml` now runs **Caddy** in front of the brain: free automatic certificate for your
  domain, only ports 80/443 exposed, brain port 8000 no longer public. `Caddyfile` added.
  The old plain-http compose file is kept as `docker-compose.http.yml` (local testing only).
- Go proxy refuses an `AWS_BRAIN_URL` that is not `https://` (override: `ALLOW_INSECURE_BRAIN=true`).
- Phone APK build (`patch-android.js`) refuses an `http://` `BRAIN_URL` (override: `ALLOW_INSECURE_HTTP=1`).
- Proxy now compares its secret in constant time.
- You need: a domain name pointing at the server, and ports 80+443 open.

## 6. A leaked phone app no longer means a full reset
- `BRAIN_SHARED_SECRET` can hold several comma-separated secrets (proxy / laptop / phone).
  Delete one value to cut that device off; the rest keep working. (A secret inside an APK can never be
  fully hidden — this makes it cheap to replace.)

## 7. Abuse limits
- Web page `/api/log`: 10 requests per minute per visitor IP, input validated and size-capped,
  only `text` and `audio_base64` are forwarded. (Best-effort: Vercel may run several instances.)
- Brain: failed voice checks fire the webcam + screenshot + phone alert at most once per source per
  60 s (`INTRUSION_COOLDOWN_SECONDS`). Every attempt is still logged.
- Brain: requests over 8 MB are refused (`MAX_REQUEST_MB`). Proxy caps bodies at 8 MB too.

## 8. Speed
- No AI call to split a sentence unless it contains and/also/then/comma/semicolon.
- No AI call to find a date range unless the sentence mentions a time period.
- The remaining chat lookups (date range, "needs web search?", lifetime memory) run at the same time.
- Proxy waits 45 s instead of 15 s (`BRAIN_TIMEOUT_SECONDS`); the web route allows 60 s.
- Net: a typical chat message drops from ~5 AI calls in a row to ~2-3.

## Still open (can't be fixed in code)
- Server size: a `t2.micro` is very likely too small. Use ~4 GB RAM (see deployment README).
- Model IDs (`GROQ_MODEL`, `GROQ_FAST_MODEL`) must exist in your Groq account - check the console.
- Voice thresholds and `SPEECH_RMS_THRESHOLD` need tuning on your real voice and mic.
- The web portal's lockout is shared by all visitors ("web-portal"), so a determined attacker can still
  lock the portal for 5 minutes (not your phone or laptop). Fine for a hobby project; a hard fix needs
  per-visitor tracking.


# Third pass — making every command in the list work

## What was wrong that you didn't know about
- **Chat never ran.** The "chat" action was filed under the wrong room, so every ordinary question went to the
  fallback and got the reply "Acknowledged." Fixed. (My first audit missed this.)
- **The word "ac" matched inside other words** ("backup", "practice", "track") and could switch the air conditioner on.
- Smart home guessed the **fan** whenever it didn't recognise a device name; "extinguish" meant ON.

## New in this pass
- **Rule router** (`router.py`): exact phrase rules that decide phone vs laptop from your words (or from the device
  you're speaking on), pull out numbers and names, and send chat questions straight to the AI.
- **Real results**: every laptop/phone action now waits for the device and Jarvis reads the real outcome —
  counts, sizes, container names, errors. A slow action answers later on the device that asked.
- **~170 new actions**: laptop (lock, shutdown, volume, brightness, media keys, folders, Docker restart/logs/stats/prune/
  rebuild, disk and file tools, ports, docs, processes), phone (volume steps, ringer, DND, brightness %, timeout,
  keep-awake, wake, torch on/off, missed calls, storage, ringing alarm, recordings, media), cloud (RAM/CPU/disk, logs,
  Neon, proxy, latency, GitHub, time zones, forecast, currency, news, traffic), audit ledger queries, memory tools
  (counts, topics, first mention, timeline, protect, purge report, backup, integrity), routines, audio routing,
  persona / speech-speed / detail modes, Japanese practice mode, dashboard panels on the website.
- **Phone shows images and text** sent by the laptop; reports battery and incoming callers in the background.
- **Chat has a short-term thread, the current date/time, and facts about your own system.**
- **Smart home** matches whole words, asks which device when unsure, and can read states.
- Terminate-sessions now really disconnects everything and blocks reconnects for 30 seconds.
- Tests: `python tests/run_tests.py` (23 checks; all 367 commands run through the real code).

See `UPGRADE_GUIDE.md` for what you need to do once, and what genuinely can't be done.


# Fourth pass — working while the phone is locked
- **Lock awareness**: the phone reports whether it is locked (and when you unlock). New command: "Is my phone locked?"
- **Ask to unlock, then do it**: actions that open another screen (open app, Maps, in-app search, dark mode, settings,
  describe phone screen) now say "Your phone is locked, sir — unlock it and I'll do that straight away", hold the request
  for 3 minutes, and run it when you unlock (or say it was dropped). Max 3 held; a repeat replaces the old one.
- **Locked-phone voice**: commands spoken to the locked phone need the spoken three-word check (voice + words), then a
  60-second trust window; risky actions always re-check. The Android listener records the answer and sends it.
- **Stays connected with the screen off**: keeps CPU and Wi-Fi awake, asks once for "unrestricted battery" and
  "display over other apps" so background actions aren't blocked.
- Pictures / text sent to a locked phone wait and appear when you unlock.
- Tests: 32 checks (9 new for the locked-phone flow).


# Fifth pass — free web search and free domain
- **Web search**: Brave (no longer free, needs a card) replaced by **Tavily** — free plan, no card, 1,000 searches a month, plus a
  keyless mode with no account. Cost guards: always the 1-credit "basic" search, auto-upgrade off, self-imposed cap of 900 a
  month, and back-off when Tavily says the limit is reached.
- **Honest when search is down**: if search is unavailable (limit, offline, bad key) the AI is told so and says it can't check
  current information, instead of quietly answering from old knowledge.
- **Free domain**: the server keeps a **DuckDNS** name (`yourname.duckdns.org`) pointed at itself every 5 minutes; Caddy gets a
  free Let's Encrypt certificate for it. The DuckDNS token is never written to logs.
- Tests are now isolated from real settings files. 39 checks.


# Sixth pass — staying inside Groq's free allowance
- One normal chat message used to cost ~7,500 tokens (all ~290 actions were sent to the AI every time) — about 13 messages a day on the free big model.
  Now: exact-phrase rules (0 tokens) -> free local shortlist (`intent_index.py`) -> small AI chooses among 8 actions (~260 tokens) -> reply (~1,500).
- Local matcher tested on 84 new phrasings: the right action is in its top 8 every time. A "run the best match without asking" shortcut
  was tried and rejected (it picked a wrong action 1-4 times in 84).
- Web-search decision now uses rules, not an AI call. "Search the web for…", "google…", "look up…" force a real search.
- `groq_budget.py`: counts the tokens Groq reports, switches to the bigger-allowance model at 85%, handles "limit reached", and Jarvis says
  so plainly when everything is used up. New command: "How much of my free AI allowance is left?"
- Defaults: chat = Llama 3.3 70B, small jobs and fallback = Llama 3.1 8B (the old default, a DeepSeek "thinking" model, wasted thousands of hidden tokens).
- Chat history per reply cut to the last 3 exchanges. 53 automated checks.
