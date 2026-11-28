# Jarvis — Full System (Sections 14–21 implementation)

A voice-controlled personal assistant matching your Iron-Man-inspired doc:
public web gateway, stealth proxy, AWS "brain" with memory + voice biometrics
+ DeepSeek reasoning + Kokoro-82M local voice synthesis, a laptop agent with a real
Faster-Whisper wake-word listener, and a phone app scaffold with its own
wake-word loop, biometric audio capture, and spoken replies.

## Layers
| Folder | Runs on | Purpose |
|---|---|---|
| `web-gateway/` | Vercel | Next.js/TS portfolio + hidden voice-terminal, now with real mic-audio capture for biometric verification and TTS playback |
| `proxy-service/` | Render | Go/Gin relay hiding your home AWS address |
| `cloud-server/` | AWS EC2 (Docker) | Flask brain: semantic intent routing (Groq/DeepSeek), Kokoro-82M voice output, ChromaDB memory, voice biometrics, Neon audit ledger, automatic intrusion response, Socket.IO device highway |
| `laptop-agent/` | Your Acer | `agent.py` executes dispatched actions; `wake_listener.py` is a real Faster-Whisper wake-word listener that lets you *speak* to Jarvis locally |
| `mobile-app/` | Your Vivo (via React Native) | Phone-side sensors + a wake-word loop (`VoicePipeline.ts`), biometric audio capture, TTS playback, proactive low-battery warning |
| `deployment/README.md` | — | Step-by-step deploy order, env vars, and a full changelog of what's real vs. substituted |

## Start here
Read `deployment/README.md` — deploy order, env vars, and a section-by-section
list of what changed in the latest pass (DeepSeek model, wake-word listening,
real biometric audio, TTS voice output, proactive security response).

## What's genuinely finished vs. what still needs your hands
- **Finished, runnable code:** web gateway (now with real audio capture),
  proxy, brain server (routing, memory, DeepSeek replies, Kokoro-82M voice
  synthesis, weather lookup, phone-push + optional Twilio SMS alerts, audit
  ledger, purge job, automatic intrusion response), laptop agent (PyAutoGUI
  keyboard/mouse control), laptop wake-word listener (real Faster-Whisper),
  laptop hotkey listener (instant, non-voice reverse control), phone
  file-transfer and accelerometer.
- **Five new capabilities, just added:** Jarvis can now look at photos and
  describe them (`vision.py`), listen in the background even with the app
  closed (`JarvisListenerService.kt`), check/add calendar events and manage
  a to-do list (`calendar_todo.py`), notice repeated habits over time
  (`habits.py`), and read/send email through a contacts book (`gmail.py`,
  `contacts.py`). Every one of them needs a one-time setup step on your
  end — see `deployment/README.md`'s "New features — setup steps" section.
- **Get a real APK:** follow `mobile-app/BUILD_APK.md` — build it in the cloud
  with `.github/workflows/build-apk.yml` (no tools needed on your computer, use a
  PRIVATE repo) or run `mobile-app/scripts/build_apk.sh` yourself. It makes a
  standalone release APK; every Android edit is automated by `patch-android.js`.
- **Needs you to run it locally with real audio:** voice biometric enrollment
  (`voice_auth.py enroll`) — I can't record your voice for you.
- **Honest substitution, not a gap:** the phone's wake-word listening uses
  Android's built-in on-device speech recognition (`@react-native-voice/voice`)
  by default. A real native Whisper JNI bridge now exists in
  `android-native/whisper-jni/`, but needs its own NDK build + a downloaded
  model file before you flip `USE_NATIVE_WHISPER` to true — see that folder's
  README.
- **Not built, on purpose:** Bluetooth vehicle control (drive/steer/collision
  radar) — no hardware spec exists anywhere in your docs for what this would
  even control, and actuating a real moving vehicle needs failsafes this
  project doesn't have.
- **Needs your own accounts/credentials:** Groq API key (with a DeepSeek
  model selected), Neon connection string, your smart-home hub's token,
  Render deploy hook, AWS/Render/Vercel accounts, and (optional, paid) a
  Twilio account only if you want real carrier SMS alerts.
