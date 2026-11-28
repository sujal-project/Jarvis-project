# Install the Jarvis phone app

This is the whole process, start to finish, in plain words.

## What you'll have at the end (and what it looks like)

An app called **JarvisMobile** on your phone. Be ready for this: **it has almost
no screen.** When you open it you see a plain white page with one line of status
text ("Jarvis Mobile — connected") and, sometimes, a red alert message. That's
all. It isn't a chat app. The app is the *ears and hands* of Jarvis — you talk
to it, it talks back, and it does things on your phone. The screen is mostly
irrelevant.

## Before you start — three things must be ready

**1. Your Jarvis server must be running** (the AWS part — see
`deployment/README.md`). The phone app is just a messenger; if the server is
off, the app can't do anything.

**2. Your own voice must be enrolled on the server.** Without it, Jarvis
rejects *everyone*, including you. On the server, record 5 or more short clips
of yourself speaking (different sentences, quiet room), then run:

    python voice_auth.py enroll s1.wav s2.wav s3.wav s4.wav s5.wav

**3. Decide on an `https://` address for your server.** This one matters for
safety. The phone app sends your voice recordings and your secret key directly
to your server. If the address starts with `http://`, all of that travels
**unencrypted** — anyone on the same Wi-Fi or network path could read the secret.
It will still *work* over `http://`, but it isn't safe. The free fixes are
a Cloudflare Tunnel (free, gives you an https address with no router setup) or
Caddy with a free DuckDNS name (free certificate). Ask me and I'll set either
one up with you. Whatever you pick, you'll end up with an address like
`https://jarvis.yourname.com` — that's your **BRAIN_URL**.

You'll also need your **BRAIN_SECRET** — exactly the same value as
`BRAIN_SHARED_SECRET` in your server's `.env`. It must be at least 16
characters using only letters, numbers and `_-.~+=/`. To make a good one:
`openssl rand -hex 24`.

---

## Step 1 — Build the APK (choose ONE way)

### Way A: GitHub builds it for you (no tools on your computer)

1. Put the `jarvis-project` folder in a **PRIVATE** GitHub repository.
   > ⚠️ **Private, not public.** The finished APK has your server address and
   > secret built into it (the app needs them to reach your server). On a
   > public repository, anyone logged into GitHub can download the build
   > output — which would hand them your secret.
2. In the repository: **Settings → Secrets and variables → Actions → New
   repository secret.** Add two secrets:
   - `BRAIN_URL` → your server address, e.g. `https://jarvis.yourname.com`
   - `BRAIN_SECRET` → your secret
3. Open the **Actions** tab → **Build Jarvis Mobile APK** → **Run workflow.**
4. Wait. The first build takes **15–25 minutes** (it downloads a lot).
5. When it turns green, open the run and download **jarvis-mobile-apk** from
   the *Artifacts* section at the bottom. Unzip it — inside is `app-release.apk`.

### Way B: Build on your own computer

You need Node.js 18+, Java 17 (JDK), and the Android SDK (easiest through
Android Studio's SDK Manager), with `ANDROID_HOME` set.

    cd mobile-app
    export BRAIN_URL=https://jarvis.yourname.com
    export BRAIN_SECRET=your-secret-here
    # For "Jarvis, <command>" in one breath WITH a voice check, bundle the small offline voice model:
    # download vosk-model-small-en-us-0.15 from https://alphacephei.com/vosk/models, unzip it, then:
    export VOSK_MODEL_DIR=/path/to/vosk-model-small-en-us-0.15
    bash scripts/build_apk.sh

When it finishes it prints the path of `app-release.apk`.

---

## Step 2 — Install it on your phone

1. Get `app-release.apk` onto your phone (USB cable, Google Drive, email to
   yourself — anything).
2. Tap the file. Android will say it blocks installs from this source —
   tap **Settings** and allow it for that one app (your Files app or browser).
3. Tap **Install.** If Play Protect warns that the app is unknown, choose
   **Install anyway** — that warning appears for every app not from the Play
   Store, including ones you built yourself.

## Step 3 — First run (do these once)

**Popups you'll tap "Allow" on when you open the app:**
- Microphone — essential; without it Jarvis can't hear you
- Notifications — needed for the small "Jarvis is listening" bar
- Location — when you first ask where you are
- Camera — when you first use the flashlight
- SMS — when you first ask to read a text message

**Switches Android makes you flip by hand** (apps are not allowed to flip these
themselves). Exact menu names differ by phone brand — search for them in your
Settings search bar:

| Turn on for Jarvis | Needed for | What happens without it |
|---|---|---|
| **Notification access** | "read my notifications" | That command fails |
| **Device admin apps** | "lock my phone" | That command fails |
| **Modify system settings** | "maximize brightness" | Brightness doesn't change |
| **All files access** | making/editing documents, file transfers | Files can't be saved to or read from Downloads |
| **Battery: Unrestricted / no optimization** | always-listening | Vivo (and Xiaomi, OnePlus…) kill background apps; Jarvis stops hearing you after a while |
| **Autostart / background activity** (if your phone has it) | always-listening | Same as above |

**Check it's alive:** open the app. It should say "connected" within a few
seconds. If you also see a small "Jarvis is listening" bar in your notifications,
the always-on listening is running.

---

## How it works, day to day

You say **"Hey Jarvis, turn off the bathroom light"** (or whatever name you've
given it). Here's what happens:

1. **Your phone hears the wake word** and records your sentence — both as text
   and as a short audio clip.
2. **It sends both to your server** over the internet.
3. **The server checks your voice** against your enrolled voiceprint. Not you →
   nothing happens (and after 3 wrong tries from that device it locks it out).
4. **It works out what you meant** and does it — sometimes on the phone itself
   (brightness, flashlight, opening an app), sometimes at home (lights), sometimes
   on your laptop, sometimes it just answers a question.
5. **It speaks the answer back** through your phone speaker. For things that fetch
   information (battery level, a text message, notifications, Wi-Fi, signal), you hear a
   quick confirmation first, then the actual answer a moment later.

A few things behave differently from what you might expect:

- **Hands-free listening runs in the background**, even with the screen off — but
  it depends on Android letting it. If it goes quiet, check the battery switches above.
- **After you restart the phone, open the Jarvis app once.** Newer Android versions
  often refuse to let a microphone service start by itself at boot.
- **"Look at my phone screen"** always shows an Android popup asking permission to
  record the screen, every single time. That's Android's rule and can't be turned off.
- **Translation mode** keeps listening without the wake word until you say stop or
  5 quiet minutes pass.
- **Reminders** are spoken at the right time, checked about once a minute.

---

## If something doesn't work

**The build fails.** Open the failing step in the Actions log (or your terminal) and
read the last red lines. The most likely cause is one of the older libraries the app
uses not agreeing with this version of React Native — a message like
*"Namespace not specified"* or *"Could not resolve …"*. This is the part I couldn't
test, because I have no internet in my workspace. **Paste me the error and I'll fix
it** — it's usually a one-line change.

**The patch step stops with "❌ Patch step failed".** It names the exact step and why.
Most often this means a BRAIN_SECRET with a forbidden character, or a newer React Native
template that changed shape.

**App opens but never says "connected".** The app can't reach your server. Check: is
the server running? Does BRAIN_URL match it exactly? If you used `http://`, the build
turned on plain-HTTP for you — but a firewall (like the AWS security group) must also
allow the port.

**It connects but ignores you.** Either the voice isn't enrolled on the server yet, or
the microphone permission is off, or the wake word isn't being recognized (try a
simple, common name — see the rename notes in `deployment/README.md`).

**A red "Unable to load script" screen.** This means a *debug* build got installed. Use
the APK from this guide's steps — they build the release version.

## Updating later

Change the code → build again → install the new APK over the old one. This normally
keeps your settings, because React Native's standard template signs every build with the
same built-in key. If Android ever refuses the update ("app not installed"), uninstall the
old one first and install again — you'll just redo the first-run permissions.

## What I could not test

Honestly: none of this has run on a real phone or a real build machine. The patch
script has been tested against a simulated project (it applies correctly, can be run
twice, and refuses bad input), but the Android build itself and the app on a real
device are untested. Expect that the first build may need one or two small fixes —
that's normal for a first build of this size, not a sign something's wrong.
