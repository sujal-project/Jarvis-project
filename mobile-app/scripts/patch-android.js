#!/usr/bin/env node
/**
 * Applies every edit the generated React Native project needs before it
 * becomes the Jarvis app — so you don't hand-edit XML/Kotlin/Gradle files.
 *
 *   BRAIN_URL=https://... BRAIN_SECRET=... \
 *     node scripts/patch-android.js <generated-project-dir> <android-native-dir>
 *
 * What it does:
 *   1. Points the app's entry file (index.js) at our App — the generated
 *      project loads its OWN App.tsx by default, so without this the
 *      installed app would just be React Native's welcome screen.
 *   2. Adds all permissions + services/receivers/activity to the manifest.
 *   3. Allows plain-HTTP to your server — ONLY if BRAIN_URL starts with http://
 *   4. Registers JarvisPackage in MainApplication.kt.
 *   5. Adds the OkHttp library the background services use.
 *   6. Copies res/xml/device_admin.xml.
 *   7. Writes your server address + secret into the three source files that
 *      need them (App.tsx, JarvisListenerService.kt, ScreenCaptureService.kt).
 *
 * Safe to run twice (each step checks whether it's already done). If an
 * expected anchor isn't found — e.g. a future React Native template changes
 * shape — it STOPS and says exactly which step failed, instead of leaving
 * you with a half-patched project that fails later in a confusing way.
 */
const fs = require("fs");
const path = require("path");

const [, , projectDirArg, nativeDirArg] = process.argv;
if (!projectDirArg || !nativeDirArg) {
  console.error("Usage: node patch-android.js <generated-project-dir> <android-native-dir>");
  process.exit(1);
}
const projectDir = path.resolve(projectDirArg);
const nativeDir = path.resolve(nativeDirArg);

function fail(step, message) {
  console.error(`\n❌ Patch step failed: ${step}\n   ${message}\n`);
  process.exit(1);
}
const read = (p) => fs.readFileSync(p, "utf8");
const write = (p, s) => fs.writeFileSync(p, s);
const done = (msg) => console.log(`  ✓ ${msg}`);

// --- Inputs -----------------------------------------------------------------
const BRAIN_URL = (process.env.BRAIN_URL || "").trim().replace(/\/+$/, "");
const BRAIN_SECRET = (process.env.BRAIN_SECRET || "").trim();

if (BRAIN_URL.startsWith("http://") && process.env.ALLOW_INSECURE_HTTP !== "1") {
  fail(
    "inputs",
    "BRAIN_URL starts with http:// — your secret and voice audio would travel unencrypted. " +
    "Use https:// (see cloud-server/docker-compose.yml), or set ALLOW_INSECURE_HTTP=1 for a local test only."
  );
}

if (!/^https?:\/\/[^\s"'$\\]+$/.test(BRAIN_URL)) {
  fail("inputs", `BRAIN_URL must look like https://your-server (no spaces, quotes or $). Got: "${BRAIN_URL}"`);
}
// The secret gets written inside a quoted string in Kotlin AND TypeScript.
// Kotlin treats $ as interpolation and both treat \ and " specially, so a
// secret containing those would silently produce a broken or wrong value.
if (!/^[A-Za-z0-9_\-.~+=\/]{16,}$/.test(BRAIN_SECRET)) {
  fail(
    "inputs",
    "BRAIN_SECRET must be at least 16 characters using only letters, digits and _-.~+=/ " +
      "(no spaces, quotes, $ or \\). Generate one with: openssl rand -hex 24"
  );
}

const manifestPath = path.join(projectDir, "android/app/src/main/AndroidManifest.xml");
const gradlePath = path.join(projectDir, "android/app/build.gradle");
const javaRoot = path.join(projectDir, "android/app/src/main/java");

console.log("Patching generated project at", projectDir);

// --- 1. entry file ------------------------------------------------------------
{
  const indexPath = path.join(projectDir, "index.js");
  if (!fs.existsSync(indexPath)) fail("entry file", `index.js not found at ${indexPath}`);
  let src = read(indexPath);
  if (/from\s+['"]\.\/src\/App['"]/.test(src)) {
    done("index.js already loads our App");
  } else if (/from\s+['"]\.\/App['"]/.test(src)) {
    src = src.replace(/from\s+(['"])\.\/App\1/, "from $1./src/App$1");
    write(indexPath, src);
    done("index.js now loads src/App (the Jarvis app) instead of the default screen");
  } else {
    fail("entry file", "index.js has no `import App from './App'` line to redirect — check it manually.");
  }
}

// --- 2 + 3. manifest ------------------------------------------------------------
{
  if (!fs.existsSync(manifestPath)) fail("manifest", `AndroidManifest.xml not found at ${manifestPath}`);
  let m = read(manifestPath);
  if (m.includes("jarvis:patched")) {
    done("manifest already patched");
  } else {
    const perms = read(path.join(nativeDir, "manifest-permissions.xml")).trim();
    const comps = read(path.join(nativeDir, "manifest-components.xml")).trim();

    // The generated template already declares INTERNET; don't duplicate it.
    const permLines = perms
      .split("\n")
      .filter((line) => !(m.includes(line.trim()) && line.includes("uses-permission")))
      .join("\n    ");

    const appIdx = m.search(/<application\b/);
    const appEnd = m.lastIndexOf("</application>");
    if (appIdx === -1 || appEnd === -1) fail("manifest", "Could not find <application> ... </application> in AndroidManifest.xml.");

    m = m.slice(0, appEnd) + "      " + comps + "\n    " + m.slice(appEnd);
    m = m.slice(0, appIdx) + "<!-- jarvis:patched -->\n    " + permLines + "\n\n    " + m.slice(appIdx);
    done("manifest: permissions + services/receivers/activity added");

    if (BRAIN_URL.startsWith("http://")) {
      // Android 9+ refuses plain HTTP unless the app opts in. Without this
      // the phone could never reach a server addressed with http://.
      if (/android:usesCleartextTraffic="[^"]*"/.test(m)) {
        m = m.replace(/android:usesCleartextTraffic="[^"]*"/, 'android:usesCleartextTraffic="true"');
      } else {
        m = m.replace(/<application\b/, '<application android:usesCleartextTraffic="true"');
      }
      done("manifest: plain-HTTP allowed (your BRAIN_URL is http:// — see the HTTPS note in INSTALL guide)");
    } else {
      done("manifest: BRAIN_URL is https://, plain-HTTP left blocked (good)");
    }
    write(manifestPath, m);
  }
}

// --- 4. register the native package -----------------------------------------------
let appPackage = null;
{
  const found = [];
  (function walk(dir) {
    for (const e of fs.readdirSync(dir, { withFileTypes: true })) {
      const p = path.join(dir, e.name);
      if (e.isDirectory()) walk(p);
      else if (e.name === "MainApplication.kt") found.push(p);
    }
  })(javaRoot);
  if (found.length !== 1) fail("native package", `Expected exactly one MainApplication.kt under ${javaRoot}, found ${found.length}.`);

  const mainAppPath = found[0];
  let src = read(mainAppPath);
  appPackage = (src.match(/^package\s+([\w.]+)/m) || [])[1];
  if (appPackage !== "com.jarvismobile") {
    fail(
      "native package",
      `The project's package is "${appPackage}" but our Kotlin files declare "com.jarvismobile". ` +
        "Re-generate the project with the name JarvisMobile."
    );
  }
  if (src.includes("JarvisPackage()")) {
    done("JarvisPackage already registered");
  } else {
    const re = /PackageList\(this\)\.packages\.apply\s*\{/;
    if (!re.test(src)) {
      fail("native package", "Could not find `PackageList(this).packages.apply {` in MainApplication.kt. Add `add(JarvisPackage())` inside getPackages() by hand.");
    }
    src = src.replace(re, (match) => `${match}\n              add(JarvisPackage())`);
    write(mainAppPath, src);
    done("JarvisPackage registered in MainApplication.kt");
  }
}

// --- 5. OkHttp ------------------------------------------------------------------------
{
  if (!fs.existsSync(gradlePath)) fail("gradle", `app/build.gradle not found at ${gradlePath}`);
  let g = read(gradlePath);
  if (g.includes("com.squareup.okhttp3:okhttp")) {
    done("OkHttp already in build.gradle");
  } else {
    const re = /dependencies\s*\{/;
    if (!re.test(g)) fail("gradle", "Could not find a `dependencies {` block in android/app/build.gradle.");
    g = g.replace(re, (match) => `${match}\n    implementation("com.squareup.okhttp3:okhttp:4.12.0")`);
    write(gradlePath, g);
    done("OkHttp added to build.gradle");
  }
}

// --- 5b. Vosk (offline wake word that keeps the audio) ---------------------------------------------
{
  let g = read(gradlePath);
  if (g.includes("com.alphacephei:vosk-android")) {
    done("Vosk already in build.gradle");
  } else {
    g = g.replace(/dependencies\s*\{/, (match) =>
      `${match}\n    implementation("com.alphacephei:vosk-android:0.3.47")\n    implementation("net.java.dev.jna:jna:5.13.0@aar")`);
    write(gradlePath, g);
    done("Vosk added to build.gradle (check alphacephei.com/vosk for a newer vosk-android version)");
  }
  // The small English model (~40 MB). Download vosk-model-small-en-us-0.15 from https://alphacephei.com/vosk/models,
  // unzip it, and point VOSK_MODEL_DIR at the unzipped folder. Without it the app still works, but one-breath commands
  // ("Jarvis, <command>") cannot be voice-checked and you must say the wake word, wait for the beep, then the command.
  const modelSrc = (process.env.VOSK_MODEL_DIR || "").trim();
  const modelDest = path.join(projectDir, "android/app/src/main/assets/vosk-model");
  if (modelSrc && fs.existsSync(modelSrc)) {
    fs.rmSync(modelDest, { recursive: true, force: true });
    fs.cpSync(modelSrc, modelDest, { recursive: true });
    done("Vosk model copied into the app's assets");
  } else if (fs.existsSync(modelDest)) {
    done("Vosk model already in the app's assets");
  } else {
    console.log("  ! No Vosk model: set VOSK_MODEL_DIR=/path/to/vosk-model-small-en-us-0.15 to enable one-breath voice-checked commands.");
  }
}

// --- 6. device_admin.xml -----------------------------------------------------------------
{
  const destDir = path.join(projectDir, "android/app/src/main/res/xml");
  fs.mkdirSync(destDir, { recursive: true });
  fs.copyFileSync(path.join(nativeDir, "res/xml/device_admin.xml"), path.join(destDir, "device_admin.xml"));
  done("res/xml/device_admin.xml copied");
}

// --- 7. server address + secret ----------------------------------------------------------------
{
  const targets = [
    path.join(projectDir, "src/App.tsx"),
    path.join(javaRoot, "com/jarvismobile/JarvisListenerService.kt"),
    path.join(javaRoot, "com/jarvismobile/ScreenCaptureService.kt"),
  ];
  const URL_PLACEHOLDER = "http://your-ec2-public-dns:8000";
  const SECRET_PLACEHOLDER = "must-match-cloud-server-value";

  for (const file of targets) {
    if (!fs.existsSync(file)) fail("credentials", `Expected file not found: ${file}`);
    let src = read(file);
    const alreadyDone = !src.includes(URL_PLACEHOLDER) && !src.includes(SECRET_PLACEHOLDER) && src.includes(BRAIN_URL);
    if (alreadyDone) {
      done(`${path.basename(file)} already has your server details`);
      continue;
    }
    if (!src.includes(URL_PLACEHOLDER) || !src.includes(SECRET_PLACEHOLDER)) {
      fail("credentials", `${path.basename(file)} is missing a placeholder to replace (and doesn't already contain your URL).`);
    }
    src = src.split(URL_PLACEHOLDER).join(BRAIN_URL).split(SECRET_PLACEHOLDER).join(BRAIN_SECRET);
    write(file, src);
    done(`${path.basename(file)}: server address + secret set`);
  }
}

console.log("\n✅ Patching complete.\n");
