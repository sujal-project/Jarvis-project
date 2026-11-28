# Real on-device Whisper — what this folder is, honestly

I flagged in the last pass that the phone's wake-word listening uses
Android's built-in speech recognizer, not a compiled Faster-Whisper binary,
because that needs its own native (C++/NDK) build. This folder is that real
native bridge — but I need to be direct about what it is and isn't:

**What's here:** a working Kotlin/JNI wrapper (`WhisperBridge.kt`,
`WhisperModule.kt`) written to the same interface pattern the upstream
`ggerganov/whisper.cpp` project's own Android example uses (I'm recalling
that project's structure from training knowledge, not fetching it live in
this sandbox — check the actual repo for the current file layout before
relying on exact function names). A `CMakeLists.txt` that expects the
whisper.cpp C++ source to sit alongside it as a git submodule.

**What's NOT here, and can't be from source files alone:**
1. The actual whisper.cpp C++ source — you `git submodule add` it yourself.
2. A compiled `.so` native library — that only exists after you run a real
   NDK build (Android Studio with the NDK component installed, or
   `./gradlew` with `externalNativeBuild` wired to the CMakeLists here).
3. A GGML model file (e.g. `ggml-tiny.en.bin`, ~75MB) bundled into the app's
   assets — you download this from the whisper.cpp model repo and place it
   yourself; I have no network access to fetch it for you.

**Realistic path to get this actually running:**
1. `cd mobile-app/android-native/whisper-jni && git submodule add <whisper.cpp repo URL> whisper-cpp-src`
2. Point this folder's `CMakeLists.txt` `add_subdirectory()` at that checkout.
3. Download a `tiny.en` or `base.en` GGML model file into
   `android/app/src/main/assets/models/`.
4. Wire Gradle to actually invoke this CMakeLists — in `android/app/build.gradle`,
   inside `android { defaultConfig { ... } }` add:
   ```
   externalNativeBuild {
       cmake { path "../../android-native/whisper-jni/CMakeLists.txt" }
   }
   ```
5. Build once in Android Studio with the NDK installed — this is where
   you'll find out if anything here needs adjusting for the exact current
   whisper.cpp CMake target names, since I can't compile it myself to verify.
6. Swap `VoicePipeline.ts` to call `WhisperModule.transcribe(...)` instead
   of `@react-native-voice/voice` once you've confirmed it builds.

Until you do that build, `VoicePipeline.ts` (using `@react-native-voice/voice`)
remains the actually-working default — I haven't ripped that out, since a
scaffold that can't run yet shouldn't replace something that does.
