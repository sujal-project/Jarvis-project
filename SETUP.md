# Setting up Jarvis on a new phone or laptop

You need two things from your deployed server: its address (like `https://jarvis.example.com`) and its secret (`BRAIN_SHARED_SECRET` in the server's `.env`).
The server must be the updated version (it has the setup check). Everything below only changes the phone or laptop you are standing at.

## Any Android phone — about 5 minutes
1. **Install the app.** Build it once (GitHub Actions or `mobile-app/BUILD_APK.md`) and install the SAME APK on every phone. The server address and secret are inside it, so
   there is nothing to type on the phone.
2. **Open Jarvis.** The **Set up this phone** screen opens by itself the first time (later: tap *Set up this phone*, or say "Jarvis, set up this phone").
3. **Tap Fix on each red item.** Jarvis looked at THIS phone and asked your server what is missing:
   - Permissions (microphone, location, notifications …) show Android's normal pop-up — tap Allow.
   - The special switches (Do Not Disturb, brightness/system settings, battery, lock-screen admin, notification access) open the exact Android Settings page — switch Jarvis on and come back.
     Android does not allow ANY app to turn these on by itself.
   - On Vivo, Xiaomi, Oppo, Realme, Huawei, Samsung and similar phones also tap *Open this phone's Auto-start / background settings* and allow Jarvis, or the phone may stop it when the screen is off.
4. **Tap Check again** until nothing important is red. Items marked *optional* only matter if you want that feature.
5. **Tap Next: enroll my voice** and read the 6 sentences (use this phone — a different microphone can need its own enrollment).
6. **Test:** say "Jarvis, check my setup", then "Jarvis, what time is it".

## Any laptop — Windows, macOS or Linux — about 5 minutes
1. **Copy the `laptop-agent` folder** to the laptop. You need Python 3.9 or newer (python.org; on Linux also `sudo apt install python3-venv`).
2. **Open a terminal in that folder** and run (Windows: `py jarvis_setup.py`):

       python jarvis_setup.py

   It asks for your server address and secret (the secret is hidden as you type), **tests them**, installs the libraries one by one into a private `.venv`, saves `.env` (readable only by you),
   looks at the laptop and prints what works and what is missing with the exact fix, then offers to start Jarvis by itself at login
   (Task Scheduler on Windows, launchd on macOS, systemd on Linux). Run it as your normal user, not as administrator/root.
3. **macOS:** allow Microphone, Accessibility and Screen Recording when asked. **Linux:** `sudo apt install libportaudio2` if the sound library fails; use an Xorg session (Wayland can block screenshots and typing).
4. **Test:** say "Jarvis, check my setup".

Handy options: `python jarvis_setup.py --check` (only look), `--dry-run` (show what it would do), `--uninstall` (remove the start-at-login entries), `--yes --url … --secret …` (no questions).

## Many phones and laptops — give each its own name and secret (recommended)
Install on as many devices as you like. Pair each one so Jarvis can tell them apart and you can cut one off if it is lost:
1. On a device that is already working, say **"Jarvis, pair a new phone"** (or **laptop**, or "…called Home laptop"). Say the random words when asked. Jarvis says a code like *K7M4-Q9XP* — it works once, for 10 minutes.
2. **Phone:** open Jarvis → **Pair this phone** (or Set up this phone → the pairing row) → type the code, keep or change the name → **Pair** → close the app completely and open it again.
   **Laptop:** `python jarvis_setup.py --pair` (it asks for the code and a name). The laptop then keeps its OWN secret, not the shared one.
3. From then on: *"how many devices do I have"*, *"lock the office laptop"*, *"ring my Vivo phone"*, *"revoke my Vivo phone"*.
When every device is paired, set `ALLOW_SHARED_SECRET=0` on the server (only if nothing else, like the portfolio proxy, uses the shared secret).

## What is the same everywhere, and what is not
- The **brain** (server) is the same for every device. Your voice check, memory, AI and maintenance all live there.
- **Windows** is the main laptop target. **macOS / Linux** work for most actions, but eight are Windows-only (checking whether the laptop is locked, resetting the display, night light,
  display contrast, now playing, stopping a frozen program, emptying the recycle bin, cleaning the drive). The setup check lists exactly what applies to YOUR laptop.
- **Phones** differ by Android version (screenshots to the gallery need Android 10+) and by maker (background limits). The setup check lists exactly what applies to YOUR phone.
- Nothing here has been run on a real phone or laptop by the person who wrote it — if the check or a button misbehaves on yours, that is the first thing to report.
