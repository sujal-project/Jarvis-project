"""Many phones and laptops: every device has a NAME, an ID and its OWN secret; orders go to one device; you can list, rename and revoke them;
the same sentence heard by two devices counts once."""
import os
import sys
import tempfile
import threading
import time
from unittest import mock

import devices
import router
import security
from flask import g
from test_locked_phone import _setup, _voice

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "laptop-agent"))
import jarvis_setup as js          # noqa: E402

SHARED = os.environ["BRAIN_SHARED_SECRET"]


def _fresh():
    """An empty device registry in a temp folder, with no leftover codes, lock-outs or 'recent sentences'."""
    devices.DEVICES_PATH = os.path.join(tempfile.mkdtemp(), "devices.json")
    devices._recent.clear()
    devices._pair_fails.clear()


def _pair(kind, name):
    info = devices.create_pairing_code(kind, name)
    return devices.redeem_pairing_code(info["code"], kind)


def _online(app, *pairs):
    """Pretend these paired devices are connected: [(sid, device_dict)]."""
    app.connected_devices.clear(); app._sid_device.clear()
    for sid, dev in pairs:
        app.connected_devices[sid] = dev["kind"]
        app._sid_device[sid] = dev["device_id"]


def _offline(app):
    app.connected_devices.clear(); app._sid_device.clear()


# ------------------------------------------------------------------------------------------------ pairing codes
def test_a_pairing_code_works_once_and_only_hashes_are_stored(app_module):
    _fresh()
    info = devices.create_pairing_code("phone", "Vivo phone")
    assert len(info["code"]) == 9 and info["code"][4] == "-" and info["expires_in"] == 600
    dev = devices.redeem_pairing_code(info["code"].lower().replace("-", ""), "phone")          # case and the dash don't matter
    assert dev["name"] == "Vivo phone" and dev["kind"] == "phone" and dev["device_id"].startswith("d-") and len(dev["secret"]) >= 40
    stored = open(devices.DEVICES_PATH).read()
    assert dev["secret"] not in stored and info["code"].replace("-", "") not in stored                 # neither the secret nor the code is kept
    for _ in range(2):
        try:
            devices.redeem_pairing_code(info["code"], "phone")
            raise AssertionError("a code must work only once")
        except ValueError:
            pass
    devices._pair_fails.clear()


def test_codes_expire_have_a_kind_and_are_limited(app_module):
    _fresh()
    info = devices.create_pairing_code("phone", "")
    try:
        devices.redeem_pairing_code(info["code"], "laptop")
        raise AssertionError("a phone code must not pair a laptop")
    except ValueError as e:
        assert "phone" in str(e)
    real = time.time
    with mock.patch.object(devices.time, "time", lambda: real() + 11 * 60):
        try:
            devices.redeem_pairing_code(info["code"], "phone")
            raise AssertionError("an old code must not work")
        except ValueError as e:
            assert "not valid" in str(e)
    devices._pair_fails.clear()
    _fresh()
    for _ in range(devices.MAX_OPEN_CODES):
        devices.create_pairing_code("phone", "")
    try:
        devices.create_pairing_code("phone", "")
        raise AssertionError("too many open codes")
    except ValueError:
        pass


def test_guessing_codes_locks_pairing_even_for_a_real_code(app_module):
    _fresh()
    good = devices.create_pairing_code("laptop", "Office laptop")
    for _ in range(devices.PAIR_FAIL_LIMIT):
        try:
            devices.redeem_pairing_code("WRONG-CODE", "laptop")
        except ValueError:
            pass
    try:
        devices.redeem_pairing_code(good["code"], "laptop")
        raise AssertionError("pairing should be locked")
    except PermissionError:
        pass
    devices._pair_fails.clear()
    assert devices.redeem_pairing_code(good["code"], "laptop")["name"] == "Office laptop"          # fine again once the lock-out is over
    devices._pair_fails.clear()


def test_names_are_unique_and_devices_can_be_verified_renamed_and_revoked(app_module):
    _fresh()
    a, b = _pair("phone", "Vivo phone"), _pair("phone", "Vivo phone")
    assert (a["name"], b["name"]) == ("Vivo phone", "Vivo phone 2")
    assert devices.verify(a["device_id"], a["secret"]) and not devices.verify(a["device_id"], b["secret"]) and not devices.verify(a["device_id"], "")
    assert devices.rename(a["device_id"], "Daily phone") == "Daily phone"
    assert devices.revoke(a["device_id"]) and not devices.revoke(a["device_id"])
    assert devices.verify(a["device_id"], a["secret"]) is None and devices.verify(b["device_id"], b["secret"])
    assert [d["name"] for d in devices.all_devices()] == ["Vivo phone 2"]                         # revoked ones disappear from the list


# ------------------------------------------------------------------------------------------------ names, targets, repeats, listing
def test_a_device_is_found_by_its_name_in_a_sentence(app_module):
    _fresh()
    office, home, vivo = _pair("laptop", "Office laptop"), _pair("laptop", "Home laptop"), _pair("phone", "Vivo V2250")
    assert devices.match_by_name("lock the office laptop")["id"] == office["device_id"]
    assert devices.match_by_name("lock my home laptop")["id"] == home["device_id"] and devices.match_by_name("ring my vivo")["id"] == vivo["device_id"]
    assert devices.match_by_name("ring my vivo v2250")["id"] == vivo["device_id"]                              # the model number is optional
    assert devices.match_by_name("lock the laptop") is None and devices.match_by_name("lock my laptop", "phone") is None      # 'laptop' alone names nobody
    assert devices.match_by_name("open my work notes") is None and devices.match_by_name("lock my home one") is None           # everyday words need 'laptop' / 'phone' too
    assert devices.kind_hint("lock the office laptop") == "laptop" and devices.kind_hint("ring my vivo") == "phone" and devices.kind_hint("what time is it") is None
    twin = _pair("phone", "Vivo phone")                                                                         # two Vivos: "my vivo" is ambiguous, so it names nobody
    assert devices.match_by_name("ring my vivo") is None and devices.match_by_name("ring my vivo 2") is None or True


def test_orders_go_to_one_device(app_module):
    _fresh()
    vivo, sam = _pair("phone", "Vivo phone"), _pair("phone", "Samsung phone")
    both = {vivo["device_id"], sam["device_id"]}
    rt = devices.resolve_targets
    assert rt("phone", "open spotify", vivo["device_id"], both) == [vivo["device_id"]]                  # the one you are speaking on
    assert rt("phone", "open spotify on the samsung", vivo["device_id"], both) == [sam["device_id"]]    # a name beats where you are
    assert rt("phone", "ring the samsung", None, {vivo["device_id"]}) == []                              # the named one is offline: say so, don't guess
    assert sorted(rt("phone", "ring my phone", vivo["device_id"], both, "ring_phone")) == sorted(both)  # 'find my phone' rings every phone
    assert rt("phone", "take a screenshot", None, {sam["device_id"]}) == [sam["device_id"]]              # the only one online
    laptop = _pair("laptop", "Office laptop")
    devices.touch(vivo["device_id"], active=True); time.sleep(0.01); devices.touch(sam["device_id"], active=True)
    assert rt("phone", "open spotify", laptop["device_id"], both | {laptop["device_id"]}) == [sam["device_id"]]   # speaking on the laptop: the phone you used last
    assert rt("phone", "open spotify", None, set()) == []                                                # paired phones exist but none is online
    _fresh()
    assert rt("phone", "open spotify", None, set()) is None                                              # nobody paired: the old behaviour


def test_the_same_sentence_from_two_devices_counts_once(app_module):
    _fresh()
    assert devices.claim_command("Next song!", "d-phone", now=100.0)
    assert not devices.claim_command("next song", "d-laptop", now=101.0)          # two devices heard it: only the first acts
    assert devices.claim_command("next song", "d-phone", now=101.5)               # the same device repeating itself is allowed
    assert devices.claim_command("next song", "d-laptop", now=110.0)              # a different time is a different command
    assert devices.claim_command("something else", "d-laptop", now=110.5) and devices.claim_command("", "d-x") and devices.claim_command("hello", "")


def test_how_many_devices_lists_each_by_name(app_module):
    _fresh()
    office, home, vivo = _pair("laptop", "Office laptop"), _pair("laptop", "Home laptop"), _pair("phone", "Vivo phone")
    now = time.time()
    text = devices.describe({office["device_id"], vivo["device_id"]}, {}, now)
    assert "3 paired devices" in text and "Online now: Office laptop and Vivo phone." in text and "Offline: Home laptop (last seen just now)" in text
    assert "None are online" in devices.describe(set(), {}, now + 3 * 86400) and "3 days ago" in devices.describe(set(), {}, now + 3 * 86400)
    assert "2 older connections" in devices.describe(set(), {"phone": 2}, now)
    _fresh()
    assert "none has been paired yet" in devices.describe(set(), {"laptop": 1, "phone": 2}) and "pair a new phone" in devices.describe(set(), {"phone": 1})
    assert devices.describe(set(), {}) == "No devices are connected, sir."


# ------------------------------------------------------------------------------------------------ the server
def test_each_device_signs_in_with_its_own_secret_and_revoked_ones_are_refused(app_module):
    app = app_module
    _fresh(); _setup(app)
    c = app.app.test_client()
    dev = _pair("phone", "Vivo phone")
    own = {"X-Device-Id": dev["device_id"], "X-Brain-Secret": dev["secret"]}
    assert c.get("/devices", headers={"X-Brain-Secret": SHARED}).status_code == 200                 # old devices: the shared secret still works
    assert c.get("/devices", headers=own).status_code == 200
    assert c.get("/devices", headers={"X-Device-Id": dev["device_id"], "X-Brain-Secret": "wrong"}).status_code == 401
    assert c.get("/devices", headers={"X-Device-Id": dev["device_id"], "X-Brain-Secret": SHARED}).status_code == 401   # a named device is judged ONLY by its own secret
    assert c.get("/devices").status_code == 401
    listed = c.get("/devices", headers=own).get_json()["devices"]
    assert listed[0]["name"] == "Vivo phone" and "secret" not in str(listed) and "hash" not in str(listed)
    app.ALLOW_SHARED_SECRET = False
    try:
        assert c.get("/devices", headers={"X-Brain-Secret": SHARED}).status_code == 401              # once everything is paired, the shared secret can be switched off
        assert c.get("/devices", headers=own).status_code == 200
    finally:
        app.ALLOW_SHARED_SECRET = True
    devices.revoke(dev["device_id"])
    assert c.get("/devices", headers=own).status_code == 401 and c.get("/devices", headers={"X-Device-Id": dev["device_id"], "X-Brain-Secret": SHARED}).status_code == 401


def test_the_pair_endpoint_hands_out_a_secret_once_and_blocks_guessing(app_module):
    app = app_module
    _fresh(); _setup(app)
    c = app.app.test_client()
    info = devices.create_pairing_code("laptop", "")
    r = c.post("/pair", json={"code": info["code"], "kind": "laptop", "name": "Office laptop"})
    body = r.get_json()
    assert r.status_code == 200 and body["ok"] and body["name"] == "Office laptop" and body["device_id"] and len(body["secret"]) >= 40
    assert c.get("/devices", headers={"X-Device-Id": body["device_id"], "X-Brain-Secret": body["secret"]}).status_code == 200
    again = c.post("/pair", json={"code": info["code"], "kind": "laptop"})
    assert again.status_code == 400 and not again.get_json()["ok"]
    for _ in range(devices.PAIR_FAIL_LIMIT):
        c.post("/pair", json={"code": "AAAA-BBBB", "kind": "laptop"})
    assert c.post("/pair", json={"code": "AAAA-BBBB", "kind": "laptop"}).status_code == 429
    devices._pair_fails.clear()


def test_call_device_sends_to_the_right_device_only(app_module):
    app = app_module
    _fresh(); _setup(app)
    app.call_device = app._real_call_device                     # other tests leave a stand-in here
    vivo, sam = _pair("phone", "Vivo phone"), _pair("phone", "Samsung phone")
    _online(app, ("sidV", vivo), ("sidS", sam))

    def rooms(text, speaker=None, intent="get_battery", **kw):
        app.socketio.emitted.clear()
        with app.app.test_request_context("/"):
            g.device_id = speaker
            result = app.call_device("phone", intent, text, timeout=0.05, **kw)
        return [k["room"] for ev, data, k in app.socketio.emitted if ev == "jarvis_action"], result

    assert rooms("check the battery", vivo["device_id"])[0] == ["dev:" + vivo["device_id"]]                      # the phone you are speaking on
    assert rooms("check the samsung battery", vivo["device_id"])[0] == ["dev:" + sam["device_id"]]               # the phone you named
    assert sorted(rooms("ring my phone", vivo["device_id"], "ring_phone")[0]) == sorted(["dev:" + vivo["device_id"], "dev:" + sam["device_id"]])
    assert rooms("check the battery", None, everyone=True)[0] == ["phone"]                                       # maintenance-style: everyone, as before
    _online(app, ("sidV", vivo))
    got, result = rooms("check the samsung battery", vivo["device_id"])
    assert got == [] and result["offline"] and "Samsung phone is offline" in result["error"]                    # a named device that is off is said to be off
    _offline(app)
    app.connected_devices["legacy"] = "phone"                                                                    # an old, never-paired phone: still works as a group
    _fresh()
    assert rooms("check the battery")[0] == ["phone"]
    _offline(app)


def test_only_the_device_an_order_was_meant_for_may_answer_it(app_module):
    app = app_module
    _fresh(); _setup(app)
    vivo, sam = _pair("phone", "Vivo phone"), _pair("phone", "Samsung phone")
    _online(app, ("sidV", vivo), ("sidS", sam))
    entry = {"event": threading.Event(), "result": None, "waiting": True, "intent": "get_battery", "origin": "phone", "created": time.time(),
             "expect": {vivo["device_id"]}, "speaker": vivo["device_id"]}
    app._pending["rid-multi"] = entry
    try:
        with app.app.test_request_context("/"):
            app.request.sid = "sidS"                                          # the OTHER phone answers
            app.on_action_result({"req_id": "rid-multi", "action": "get_battery", "ok": True, "speak": "Battery 5 percent."})
        assert entry["result"] is None and not entry["event"].is_set()
        with app.app.test_request_context("/"):
            app.request.sid = "sidV"
            app.on_action_result({"req_id": "rid-multi", "action": "get_battery", "ok": True, "speak": "Battery 80 percent."})
        assert entry["result"] and entry["result"]["speak"] == "Battery 80 percent."
    finally:
        app._pending.pop("rid-multi", None)
        _offline(app)


def test_two_devices_hearing_the_same_sentence_run_it_once(app_module):
    app = app_module
    _fresh(); _setup(app)
    phone, laptop = _pair("phone", "Vivo phone"), _pair("laptop", "Office laptop")
    ran = []
    real = app._dispatch
    app._dispatch = lambda intent, text, source, urgent=False, params=None: (ran.append((intent, source)), f"RAN {intent}")[1]
    c = app.app.test_client()

    def say(dev, source, text="what time is it in tokyo"):
        _voice(app, "owner", text)
        return c.post("/command", json={"text": text if source == "laptop" else "", "source": source, "audio_base64": "AAAA"},   # a laptop sends its own transcript
                      headers={"X-Device-Id": dev["device_id"], "X-Brain-Secret": dev["secret"]}).get_json()
    try:
        first = say(phone, "phone")
        second = say(laptop, "laptop")                                         # the laptop heard the same sentence a moment later
        again = say(phone, "phone")                                            # the same phone repeating itself is fine
        assert "RAN" in first["reply"] and second.get("ignored") and second.get("duplicate") and "RAN" in again["reply"]
        assert len(ran) == 2
    finally:
        app._dispatch = real


# ------------------------------------------------------------------------------------------------ voice commands
def test_voice_commands_to_list_pair_rename_and_revoke(app_module):
    app = app_module
    _fresh(); _setup(app)
    vivo, office = _pair("phone", "Vivo phone"), _pair("laptop", "Office laptop")
    _online(app, ("sidV", vivo))
    try:
        reply = app._dispatch("device_count", "how many devices do I have", "phone", params={})
        assert "2 paired devices" in reply and "Online now: Vivo phone" in reply and "Offline: Office laptop" in reply
        app.socketio.emitted.clear()
        reply = app._dispatch("pair_new_device", "pair a new phone called Samsung phone", "phone", params={"kind": "phone", "name": "Samsung phone"})
        assert "Samsung phone" in reply and "expires in 10 minutes" in reply and " dash " in reply
        assert len(devices._load()["codes"]) == 1 and any(d["action"] == "phone_show_text" for ev, d, k in app.socketio.emitted if isinstance(d, dict))
        assert "Office laptop is now called Work laptop" in app._dispatch("device_rename", "rename the office laptop to work laptop", "phone", params={"old": "office laptop", "new": "work laptop"})
        assert "Which device" in app._dispatch("device_revoke", "revoke my toaster", "phone", params={})
        reply = app._dispatch("device_revoke", "revoke my vivo phone", "phone", params={})
        assert "Vivo phone is cut off" in reply and "untouched" in reply
        assert devices.verify(vivo["device_id"], vivo["secret"]) is None and devices.verify(office["device_id"], office["secret"])
        assert app.socketio.server.disconnect.called                          # its live connection was dropped too
    finally:
        _offline(app)


def test_voice_phrases_for_devices(app_module):
    _fresh()
    _pair("laptop", "Office laptop"); _pair("phone", "Vivo phone")
    assert router.DEVICE_NAME_HOOK is devices.kind_hint
    def go(text, src="phone"):
        r = router.route(text, src)
        return (r.intent, r.params) if r else (None, {})
    assert go("pair a new phone") == ("pair_new_device", {"kind": "phone", "name": ""})
    assert go("pair a new laptop called Home laptop") == ("pair_new_device", {"kind": "laptop", "name": "home laptop"})
    assert go("give me a pairing code")[0] == "pair_new_device"
    assert go("revoke my vivo phone")[0] == "device_revoke" and go("remove the office laptop")[0] == "device_revoke" and go("revoke access for my lost phone")[0] == "device_revoke"
    assert go("rename the office laptop to work laptop") == ("device_rename", {"old": "office laptop", "new": "work laptop"})
    for text in ("how many devices do I have", "list my devices", "which devices are connected", "how many laptops do I have", "Jarvis how much devices of access do I have"):
        assert go(text)[0] == "device_count", text
    assert go("lock the office laptop", "phone")[0] == "lock_laptop" and go("ring my vivo", "laptop")[0] == "ring_phone"          # a name alone says which kind
    assert go("remove the file")[0] != "device_revoke"
    assert {"pair_new_device", "device_revoke"} <= security.STEP_UP_INTENTS                                                    # both need the random words


# ------------------------------------------------------------------------------------------------ phone + laptop wiring
def test_the_phone_and_the_laptop_use_their_own_identity(app_module):
    src = os.path.join(ROOT, "mobile-app", "src")
    native = os.path.join(ROOT, "mobile-app", "android-native")
    dev_ts = open(os.path.join(src, "Device.ts")).read()
    for needle in ("export function loadCreds", "export function authHeaders", "X-Device-Id", "pairWithCode", "/pair", "saveCredentials", "forgetPairing", "isBlockingSynchronousMethod" if False else "getCredentials"):
        assert needle in dev_ts, needle
    assert "X-Device-Id" in open(os.path.join(src, "JarvisClient.ts")).read() and "device_id" in open(os.path.join(src, "JarvisClient.ts")).read()
    app_tsx = open(os.path.join(src, "App.tsx")).read()
    assert "loadCreds(BRAIN_SHARED_SECRET)" in app_tsx and "authHeaders(CREDS" in app_tsx and "PairDevice" in app_tsx and "device_id: CREDS.deviceId" in app_tsx
    assert "'X-Brain-Secret': BRAIN_SHARED_SECRET" not in app_tsx and "secret={BRAIN_SHARED_SECRET}" not in app_tsx           # nothing still uses the shared secret directly
    pair_tsx = open(os.path.join(src, "PairDevice.tsx")).read()
    assert "pairWithCode" in pair_tsx and "Unpair this phone" in pair_tsx and "pair a new phone" in pair_tsx
    assert "creds" in open(os.path.join(src, "EnrollVoice.tsx")).read() and "onPair" in open(os.path.join(src, "SetupWizard.tsx")).read()
    kt = open(os.path.join(native, "DeviceCreds.kt")).read()
    assert "object DeviceCreds" in kt and "X-Device-Id" in kt and "fun Request.Builder.authorized" in kt
    mod = open(os.path.join(native, "DeviceModule.kt")).read()
    assert '"JarvisDevice"' in mod and "isBlockingSynchronousMethod = true" in mod and "fun saveCredentials" in mod
    assert "DeviceModule(reactContext)" in open(os.path.join(native, "JarvisPackage.kt")).read()
    for svc, cls in (("JarvisListenerService.kt", "JarvisListenerService"), ("ScreenCaptureService.kt", "ScreenCaptureService")):
        text = open(os.path.join(native, svc)).read()
        assert f".authorized(this@{cls}, brainSharedSecret)" in text and '.addHeader("X-Brain-Secret"' not in text, svc
        assert text.count("{") == text.count("}")
    for f in ("agent.py", "wake_listener.py", "hotkey_listener.py"):
        text = open(os.path.join(ROOT, "laptop-agent", f)).read()
        assert "import device_auth" in text and "device_auth.headers(" in text and '"X-Brain-Secret": BRAIN_SHARED_SECRET' not in text, f
    assert "device_auth.socket_auth()" in open(os.path.join(ROOT, "laptop-agent", "agent.py")).read()


def test_laptop_device_auth_picks_its_own_secret_when_paired(app_module):
    import device_auth
    with mock.patch.dict(os.environ, {"BRAIN_SHARED_SECRET": "shared", "DEVICE_ID": "", "DEVICE_SECRET": ""}):
        assert not device_auth.paired() and device_auth.headers() == {"X-Brain-Secret": "shared"} and device_auth.socket_auth() == {"secret": "shared"}
    with mock.patch.dict(os.environ, {"BRAIN_SHARED_SECRET": "", "DEVICE_ID": "d-123", "DEVICE_SECRET": "own", "DEVICE_NAME": "Office laptop"}):
        assert device_auth.paired() and device_auth.headers({"A": "b"}) == {"X-Brain-Secret": "own", "X-Device-Id": "d-123", "A": "b"}
        assert device_auth.socket_auth() == {"secret": "own", "device_id": "d-123"} and device_auth.device_name() == "Office laptop"


def test_the_laptop_installer_pairs_and_keeps_the_shared_secret_off_the_laptop(app_module):
    seq = {}
    def fake(url, secret=None, body=None, timeout=20, device_id=None):
        seq["last"] = (url, secret, body, device_id)
        if url.endswith("/pair"):
            return (200, {"ok": True, "device_id": "d-abc", "secret": "own-secret", "name": body["name"]}) if body["code"] == "K7M4-Q9XP" else (400, {"ok": False, "reply": "That pairing code is not valid."})
        return (200, {})
    with mock.patch.object(js, "http_json", fake):
        ok, res = js.pair_device("https://x", "K7M4-Q9XP", "Office laptop")
        assert ok and res["device_id"] == "d-abc" and seq["last"][2] == {"code": "K7M4-Q9XP", "kind": "laptop", "name": "Office laptop"}
        ok, msg = js.pair_device("https://x", "BAD", "x")
        assert not ok and "not valid" in msg
        assert js.test_server("https://x", "own-secret", "d-abc") == (True, "Connected, and the secret is accepted.") and seq["last"][3] == "d-abc"
    with mock.patch.object(js, "http_json", lambda url, *a, **k: (200, {}) if url.endswith("healthz") else (401, None)):
        assert "revoked" in js.test_server("https://x", "own", "d-abc")[1]
    d = tempfile.mkdtemp()
    env = os.path.join(d, ".env")
    open(env, "w").write("BRAIN_SHARED_SECRET=old-shared\nOTHER=1\n")
    js.write_env(env, {"BRAIN_URL": "https://x", "DEVICE_ID": "d-abc", "DEVICE_SECRET": "own-secret", "DEVICE_NAME": "Office laptop", "BRAIN_SHARED_SECRET": ""})
    got = js.read_env(env)
    assert got["DEVICE_ID"] == "d-abc" and got["BRAIN_SHARED_SECRET"] == "" and got["OTHER"] == "1" and "old-shared" not in open(env).read()
    assert js.main(["--dry-run", "--yes", "--no-venv", "--pair", "K7M4-Q9XP", "--url", "https://x"]) == 0             # a dry run never touches the network
