VOICE SAMPLES — put 5 to 10 recordings of YOUR voice in this folder (on the server), then restart Jarvis:

    docker compose restart jarvis-brain
    docker compose logs jarvis-brain | grep -i "voice enrolled"

What to record
  * 5 to 10 short clips, 3 to 6 seconds each, a different sentence every time.
  * Say real commands, starting with the wake word:  "Jarvis, what's the weather today?",
    "Hey Jarvis, open Chrome on my phone", "Jarvis, set a reminder for tomorrow morning" ...
  * Record with the microphone you will really use (your phone), in a quiet room, speaking naturally.
  * Any common format works: .wav .m4a .mp3 .ogg .opus .flac .aac .webm  (no converting needed).

How it works
  * With NO voiceprint yet, Jarvis enrolls from this folder at startup and writes a line to the log.
  * It NEVER overwrites an existing voiceprint on its own. To redo it, run on the server:
        docker compose exec jarvis-brain python voice_auth.py enroll-folder
  * To delete these recordings automatically once the voiceprint exists, set ENROLL_DELETE_AFTER=1 in .env.

IMPORTANT — keep these recordings private
  * They are your biometric key: anyone who gets them can imitate or replay your voice.
  * This folder is excluded from git (.gitignore) and from the Docker image (.dockerignore).
    Copy the files onto the server directly (scp / WinSCP) — do NOT commit them to GitHub.
  * Safest: set ENROLL_DELETE_AFTER=1, or delete them yourself once enrollment worked.
