#!/usr/bin/env bash
# Builds a real, standalone, installable APK of the Jarvis phone app.
#
#   export BRAIN_URL=https://your-server        # where your Jarvis server lives
#   export BRAIN_SECRET=<same value as BRAIN_SHARED_SECRET on the server>
#   bash scripts/build_apk.sh
#
# Needs on this machine: Node 18+, JDK 17, and the Android SDK (with
# ANDROID_HOME set). No Android Studio / no machine? Use the GitHub Actions
# workflow instead — see BUILD_APK.md, it runs this same script in the cloud.
#
# NOTE: this builds a RELEASE apk, on purpose. A "debug" apk doesn't contain
# the app's code — it tries to download it from a developer's laptop and
# shows a red "Unable to load script" error on your phone instead.
set -euo pipefail

cd "$(dirname "$0")/.."   # now in mobile-app/
PROJECT_NAME="JarvisMobile"
RN_VERSION="0.74.5"

: "${BRAIN_URL:?Set BRAIN_URL first, e.g.  export BRAIN_URL=https://your-server}"
: "${BRAIN_SECRET:?Set BRAIN_SECRET first (the same value as BRAIN_SHARED_SECRET on your server)}"

if [ ! -d "$PROJECT_NAME" ]; then
  echo "==> Generating a fresh React Native $RN_VERSION project..."
  npx --yes @react-native-community/cli@latest init "$PROJECT_NAME" \
    --version "$RN_VERSION" \
    --skip-install \
    --skip-git-init
else
  echo "==> $PROJECT_NAME already exists, reusing it (delete the folder to start fresh)."
fi

echo "==> Copying the app's source in..."
mkdir -p "$PROJECT_NAME/src"
cp -r src/* "$PROJECT_NAME/src/"

echo "==> Copying the native Android code in..."
NATIVE_DIR="$PROJECT_NAME/android/app/src/main/java/com/jarvismobile"
mkdir -p "$NATIVE_DIR"
cp android-native/*.kt "$NATIVE_DIR/"
# The Whisper bridge's .kt files go in the same package. It's optional and
# only loads its native library if JS actually calls it, so it's safe to ship.
cp android-native/whisper-jni/*.kt "$NATIVE_DIR/"

echo "==> Merging dependencies into package.json..."
node scripts/merge-package-json.js "$PROJECT_NAME/package.json" package.json

echo "==> Installing npm dependencies (a few minutes)..."
(cd "$PROJECT_NAME" && npm install)

echo "==> Applying Android patches (manifest, permissions, package registration, your server details)..."
node scripts/patch-android.js "$PROJECT_NAME" android-native

echo "==> Building the APK (the first build downloads a lot — 10-20 minutes is normal)..."
chmod +x "$PROJECT_NAME/android/gradlew"
(cd "$PROJECT_NAME/android" && ./gradlew assembleRelease)

APK_PATH="$PROJECT_NAME/android/app/build/outputs/apk/release/app-release.apk"
if [ -f "$APK_PATH" ]; then
  echo ""
  echo "✅ Built: $(pwd)/$APK_PATH"
  echo "   Copy that file to your phone and open it to install (see BUILD_APK.md)."
else
  echo "❌ The build finished but the APK isn't where expected — read the Gradle output above."
  exit 1
fi
