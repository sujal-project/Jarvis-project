# Jarvis Mobile

The phone app. **To build and install it, follow `BUILD_APK.md`** — it covers
getting the APK, installing it, the first-run permissions, and what to expect.

`scripts/build_apk.sh` does the whole build, including every edit this app
needs in the generated Android project (permissions, services, package
registration, the HTTP library, and your server address + secret), via
`scripts/patch-android.js`. There is nothing to hand-edit.

## Two permissions Android won't let you request programmatically
- **Notification access** (for `read_notifications`): the user must go to
  Settings → Apps → Special app access → Notification access, and enable it
  for this app manually. There's no API to trigger that dialog yourself.
- **Device admin** (for `lock_phone`): the user must accept the device-admin
  prompt once (triggered by `DevicePolicyManager.ACTION_ADD_DEVICE_ADMIN`)
  before `lockNow()` will work.

## Voice pipeline (wake word, biometric audio, spoken replies)
`src/VoicePipeline.ts` is now wired in and does three things:
1. Listens continuously for "Hey Jarvis" / "Jarvis" via `@react-native-voice/voice`
   (Android's built-in on-device speech recognition — see the honesty note at
   the top of that file for why this isn't literally Faster-Whisper).
2. Records a real audio clip in parallel via `react-native-audio-recorder-player`
   and sends it as `audio_base64` to `/command`, so the phone path actually
   gets voice-biometric verified (unlike the web portal, which only sends text).
3. Plays back the server's synthesized reply via `react-native-sound`
   (Kokoro-82M output, WAV format).

You'll need `RECORD_AUDIO` in the manifest (already listed above) and to run
`npx react-native run-android` after `npm install` for autolinking to wire up
the native dependencies.

## File transfer & accelerometer — now fully wired
- `send_resume_to_laptop` reads a real file via `react-native-fs` (from
  `RESUME_PATH` in `App.tsx` — update that constant to your actual file, or
  swap in a document-picker flow) and streams it to the laptop over the
  socket highway.
- Incoming files (e.g. resume sent laptop → phone) are saved straight to the
  phone's Downloads folder via `RNFS.writeFile`.
- `get_accelerometer` reads from a live `react-native-sensors` subscription
  kept running for the lifetime of the app, so it answers instantly instead
  of trying to sample synchronously.

## On-device Faster-Whisper — bridge scaffold now exists
`android-native/whisper-jni/` has a real JNI bridge (`WhisperBridge.kt`,
`WhisperModule.kt`, `whisper_jni.cpp`, `CMakeLists.txt`) written to match
whisper.cpp's own Android integration pattern, registered in `JarvisPackage`.
`VoicePipeline.ts` has a `USE_NATIVE_WHISPER` flag ready to switch over to it.

**What's still on you, and genuinely can't be done from source alone:**
- `git submodule add` the actual whisper.cpp C++ source into that folder
- Download a GGML model file (`ggml-tiny.en.bin`, ~75MB) into `assets/models/`
- Do one real NDK build in Android Studio to confirm it compiles — I can't
  run a build here to verify the exact current whisper.cpp CMake target
  names still match what's in `CMakeLists.txt`

Full steps are in `android-native/whisper-jni/README.md`. Until you've done
that build, leave `USE_NATIVE_WHISPER = false` — `@react-native-voice/voice`
is what's actually running and tested-by-inspection today.

## Always-listening background service — new
`android-native/JarvisListenerService.kt` keeps listening for "Hey Jarvis"
even when the app is closed or the screen is off, using a foreground
service with a persistent notification (Android requires that notification
for background mic access — you'll see "Jarvis is listening" in your
notification shade whenever it's running). `JarvisBootReceiver.kt` tries to restart
it after a reboot, but newer Android (14/15) often refuses to start a microphone service in the background at boot —
if so, just open the Jarvis app once after restarting your phone.

**Setup:** automatic — `scripts/patch-android.js` adds the manifest entries and the OkHttp
library, and writes your server address and secret into `JarvisListenerService.kt`.

**Real limitation, not a bug:** Vivo (and Xiaomi, OnePlus, and others) are
known for aggressively killing background services and background mic
access to save battery. If the notification disappears or it stops
responding after a while, go into your phone's battery settings and turn
off battery optimization for this app, and allow "auto-start"/"background
activity" if your phone has that setting. There's no way to fully prevent
this from code alone — it's a manufacturer-level restriction.

## Phone screen reading — new
"What's on my phone screen?" now works, via `ScreenCaptureActivity.kt` +
`ScreenCaptureService.kt` + `ScreenCaptureModule.kt`. It captures exactly
one frame (not continuous recording), sends it to the brain server's
`/vision/describe` endpoint, and speaks the answer back.

**Real limit, not a bug — cannot be removed:** Android shows its own
"Jarvis wants to record your screen" popup every single time this runs.
This is intentional on Android's part specifically so this kind of access
can never be silent or automatic — there is no setting or code change that
skips it, on any Android version.

**Setup:** automatic — the manifest entries (including the Android 14 `FOREGROUND_SERVICE_MEDIA_PROJECTION`
permission) and your server details in `ScreenCaptureService.kt` are applied by `scripts/patch-android.js`.
