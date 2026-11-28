import React, { useEffect, useRef, useState } from 'react';
import { View, Text, PermissionsAndroid, Platform, Vibration, NativeModules, Linking, Modal, Image, ScrollView, TouchableOpacity, DeviceEventEmitter } from 'react-native';
import Geolocation from '@react-native-community/geolocation';
import DeviceInfo from 'react-native-device-info';
import Torch from 'react-native-torch';
import SystemSetting from 'react-native-system-setting';
import NetInfo from '@react-native-community/netinfo';
import { accelerometer, setUpdateIntervalForType, SensorTypes } from 'react-native-sensors';
import RNFS from 'react-native-fs';
import { connectToJarvis } from './JarvisClient';
import { handleExtraAction, isPhoneLocked, showPendingOnUnlock } from './PhoneExtras';
import { startWakeWordLoop, playReply, setWakeName, requestVoicePermissions } from './VoicePipeline';
import EnrollVoice from './EnrollVoice';
import SetupWizard, { SETUP_DONE_FILE } from './SetupWizard';
import PairDevice from './PairDevice';
import { authHeaders, loadCreds } from './Device';

// Update this to wherever you actually keep your resume on the phone, or
// swap in a document-picker flow (e.g. react-native-document-picker) if you
// want to choose the file each time instead of a fixed path.
const RESUME_PATH = `${RNFS.DocumentDirectoryPath}/resume.pdf`;

const BRAIN_URL = 'http://your-ec2-public-dns:8000';
const BRAIN_SHARED_SECRET = 'must-match-cloud-server-value';
// This phone's own name / id / secret if it has been paired ("Jarvis, pair a new phone"); otherwise the shared secret above, as before.
const CREDS = loadCreds(BRAIN_SHARED_SECRET);
// System-wide brightness. Needs the "Modify system settings" toggle for this
// app (Settings -> Apps -> Special app access). The first version called
// setAppBrightness, which only changes Jarvis's OWN window — so "maximize my
// brightness" silently did nothing to the actual phone.
function setSystemBrightness(value: number) {
  const fn = (SystemSetting as any).setBrightnessForce ?? (SystemSetting as any).setBrightness;
  return fn.call(SystemSetting, value);
}

const LOW_BATTERY_THRESHOLD = 0.20;
const BATTERY_CHECK_INTERVAL_MS = 5 * 60 * 1000;

// Native module for SMS/notifications/lock-screen — see android/JarvisNativeModule.kt.
// These have no safe, maintained cross-platform JS library, so they're implemented
// as a small custom native module you register yourself (see mobile-app/README.md).
const { JarvisNative } = NativeModules;

export default function App() {
  const socketRef = useRef(connectToJarvis(BRAIN_URL, CREDS));
  const [status, setStatus] = useState('connecting…');
  const [alert, setAlert] = useState<string | null>(null);
  const [image, setImage] = useState<{ uri: string; caption?: string } | null>(null);
  const [textPanel, setTextPanel] = useState<{ title: string; text: string } | null>(null);
  const [enrollOpen, setEnrollOpen] = useState(false);   // guided voice enrollment screen (EnrollVoice.tsx)
  const [pairOpen, setPairOpen] = useState(false);       // give this phone its own name + secret (PairDevice.tsx)
  const [setupOpen, setSetupOpen] = useState(false);     // guided phone setup screen (SetupWizard.tsx)
  const lowBatteryWarned = useRef(false);
  const lastAccel = useRef({ x: 0, y: 0, z: 0 });

  // Sends a wake-word-triggered command over plain HTTP (not the socket
  // highway — that channel is for server-initiated device actions). This
  // is what actually sends the raw audio clip for biometric verification,
  // closing the gap where the web portal never did.
  async function sendCommand(text: string, audioBase64: string | null, wakeFree: boolean = false) {
    const res = await fetch(`${BRAIN_URL}/command`, {
      method: 'POST',
      headers: authHeaders(CREDS, { 'Content-Type': 'application/json' }),
      body: JSON.stringify({ text, source: 'phone', audio_base64: audioBase64, wake_free: wakeFree }),
    });
    return res.json();
  }

  useEffect(() => {
    // "Jarvis, enroll my voice" -> PhoneExtras emits this -> open the guided enrollment screen
    const enrollSub = DeviceEventEmitter.addListener('jarvis_open_enroll', () => setEnrollOpen(true));
    const setupSub = DeviceEventEmitter.addListener('jarvis_open_setup', () => setSetupOpen(true));   // "Jarvis, set up this phone"
    // First time the app is opened on a phone: show the guided setup screen once.
    RNFS.exists(SETUP_DONE_FILE).then((done: boolean) => { if (!done) setSetupOpen(true); }).catch(() => {});
    return () => { enrollSub.remove(); setupSub.remove(); };
  }, []);

  useEffect(() => {
    const socket = socketRef.current;
    socket.on('registered', async () => {
      setStatus('connected');
      // Tell the brain whether the phone is locked right now (it may be holding a request until you unlock).
      socket.emit('phone_event', { type: 'lock_state', locked: await isPhoneLocked() });
    });
    socket.on('reregister', () => socket.emit('register', { room: 'phone', device_id: CREDS.deviceId, name: CREDS.name }));

    async function ensurePermission(permission: string) {
      if (Platform.OS === 'android') {
        await PermissionsAndroid.request(permission as any);
      }
    }

    socket.on('jarvis_action', async (data: { action: string; raw_text?: string; req_id?: string }) => {
      // req_id lets the brain match this answer to the question it asked, so it can
      // say the REAL result (including failures) instead of just "done".
      const reply = (payload: object) => socket.emit('action_result', { action: data.action, req_id: data.req_id, ...payload });

      // Newer actions live in PhoneExtras.ts; anything it doesn't handle falls through to the switch below.
      if (await handleExtraAction(data, reply, { socket, showImage: setImage, showText: setTextPanel, setSystemBrightness })) {
        return;
      }

      switch (data.action) {
        case 'get_location':
          await ensurePermission(PermissionsAndroid.PERMISSIONS.ACCESS_FINE_LOCATION);
          Geolocation.getCurrentPosition(
            (pos) => reply({ ok: true, coords: pos.coords }),
            () => reply({ ok: false })
          );
          break;

        case 'open_maps_search':
          // Opens the REAL Google Maps app (or the Play Store if it's not
          // installed) to search nearby — this is just launching an app
          // with a link, same as tapping one, not reading any data
          // ourselves. Falls back to a browser maps search if the Maps
          // app itself isn't installed.
          {
            const query = encodeURIComponent((data as any).query || 'places nearby');
            const geoUri = `geo:0,0?q=${query}`;
            const webFallback = `https://www.google.com/maps/search/?api=1&query=${query}`;
            const canOpen = await Linking.canOpenURL(geoUri);
            await Linking.openURL(canOpen ? geoUri : webFallback);
            reply({ ok: true });
          }
          break;

        case 'open_maps_directions':
          // No origin given on purpose — Google Maps automatically uses
          // your current location as the starting point when you leave it
          // out, so there's no need for us to supply GPS coordinates here.
          {
            const destination = encodeURIComponent((data as any).destination || '');
            const navUri = `google.navigation:q=${destination}`;
            const webFallback = `https://www.google.com/maps/dir/?api=1&destination=${destination}`;
            const canOpen = await Linking.canOpenURL(navUri);
            await Linking.openURL(canOpen ? navUri : webFallback);
            reply({ ok: true });
          }
          break;

        case 'vibrate':
          Vibration.vibrate(400);
          reply({ ok: true });
          break;

        case 'panic_beacon':
          Vibration.vibrate([0, 400, 200, 400, 200, 400]);
          await SystemSetting.setVolume(1.0);
          // Play an alert sound here via react-native-sound if you add one;
          // volume is maxed and vibration pattern runs regardless.
          reply({ ok: true });
          break;

        case 'get_battery': {
          const level = await DeviceInfo.getBatteryLevel();
          reply({ ok: true, battery_percent: Math.round(level * 100) });
          break;
        }

        case 'mute_volume':
          await SystemSetting.setVolume(0);
          reply({ ok: true });
          break;

        case 'max_volume':
          await SystemSetting.setVolume(1.0);
          reply({ ok: true });
          break;

        case 'max_brightness':
          await setSystemBrightness(1.0);
          reply({ ok: true });
          break;

        case 'min_brightness':
          await setSystemBrightness(0.05);
          reply({ ok: true });
          break;

        case 'toggle_flashlight':
        case 'camera_led':
          try {
            await ensurePermission(PermissionsAndroid.PERMISSIONS.CAMERA);
            await Torch.switchState(true);
            setTimeout(() => Torch.switchState(false), 3000);
            reply({ ok: true });
          } catch (e) {
            reply({ ok: false, error: String(e) });
          }
          break;

        case 'check_wifi': {
          const state = await NetInfo.fetch();
          reply({ ok: true, connected: state.type === 'wifi' && state.isConnected });
          break;
        }

        case 'check_signal': {
          const state = await NetInfo.fetch();
          reply({ ok: true, type: state.type, details: state.details });
          break;
        }

        case 'get_accelerometer':
          reply({ ok: true, ...lastAccel.current });
          break;

        case 'lock_phone':
          if (JarvisNative?.lockScreen) {
            JarvisNative.lockScreen();
            reply({ ok: true });
          } else {
            reply({ ok: false, error: 'native module not linked — see android/JarvisNativeModule.kt' });
          }
          break;

        case 'read_sms':
          // READ_SMS is a "dangerous" permission — declaring it in the
          // manifest isn't enough, it has to be requested at runtime too.
          // This request was missing, so reading SMS always failed.
          try {
            if (!JarvisNative?.getLatestSms) {
              reply({ ok: false, error: 'native module not linked' });
              break;
            }
            const smsGranted = await PermissionsAndroid.request(PermissionsAndroid.PERMISSIONS.READ_SMS);
            if (smsGranted !== PermissionsAndroid.RESULTS.GRANTED) {
              reply({ ok: false, error: 'SMS permission not granted' });
              break;
            }
            const sms = await JarvisNative.getLatestSms();
            reply({ ok: true, sms });
          } catch (e) {
            reply({ ok: false, error: String(e) });
          }
          break;

        case 'clear_notifications':
          if (JarvisNative?.clearNotifications) {
            await JarvisNative.clearNotifications();
            reply({ ok: true });
          } else {
            reply({ ok: false, error: 'native module not linked, or notification access not granted' });
          }
          break;

        case 'read_notifications':
          if (JarvisNative?.getRecentNotifications) {
            const notifications = await JarvisNative.getRecentNotifications();
            reply({ ok: true, notifications });
          } else {
            reply({ ok: false, error: 'native module not linked, or notification access not granted' });
          }
          break;

        case 'phone_diagnostics': {
          const battery = await DeviceInfo.getBatteryLevel();
          const netState = await NetInfo.fetch();
          reply({ ok: true, battery_percent: Math.round(battery * 100), network: netState.type });
          break;
        }

        case 'show_image':
          // The web-terminal / dashboard render path for images pushed from
          // secure_perimeter or capture_webcam — hook this into your UI.
          reply({ ok: true, note: 'image received, render it in your UI' });
          break;

        case 'vision_result':
        case 'speak_result':
          // Jarvis looked at a photo and describes what's in it — show the
          // text and speak it, same as any other spoken reply.
          setAlert(data.raw_text || 'Vision result received.');
          if (data.audio_base64) playReply(data.audio_base64);
          reply({ ok: true });
          break;

        case 'describe_phone_screen':
          // Launches the native screen-capture flow — Android WILL show
          // its own "start recording?" popup here, every time, by design.
          // The actual description gets spoken by ScreenCaptureService.kt
          // itself once the answer comes back, not through this socket —
          // that native service isn't running inside this JS thread.
          if (NativeModules.JarvisScreenCapture?.describeScreen) {
            NativeModules.JarvisScreenCapture.describeScreen();
            reply({ ok: true, note: 'screen capture permission requested' });
          } else {
            reply({ ok: false, error: 'native module not built yet — see android-native/ScreenCaptureModule.kt' });
          }
          break;

        case 'search_in_app_phone':
          // The URL was already fully built server-side (see
          // app_search.py) — Android hands this off to the real installed
          // app automatically if it's registered for that link (same as
          // tapping a shared link), otherwise it opens in the browser.
          {
            const url = (data as any).url;
            if (url) {
              await Linking.openURL(url);
              reply({ ok: true });
            } else {
              reply({ ok: false, error: 'no search URL received' });
            }
          }
          break;

        case 'open_app_phone':
          // Fuzzy-matches the spoken app name against installed apps and
          // launches it — see JarvisNativeModule.kt's openAppByName.
          if (NativeModules.JarvisNative?.openAppByName) {
            const ok = await NativeModules.JarvisNative.openAppByName((data as any).app_name || '');
            reply({ ok });
          } else {
            reply({ ok: false, error: 'native module not built yet' });
          }
          break;

        case 'edit_existing_file_phone': {
          // Real file editing: finds the named file in Downloads, sends it
          // to the brain server to have its actual content revised, and
          // saves the result as a new file (never overwrites the original).
          const filename = (data as any).filename || '';
          const instruction = (data as any).edit_instruction || '';
          if (!filename) {
            reply({ ok: false, error: 'no filename understood' });
            break;
          }
          try {
            const entries = await RNFS.readDir(RNFS.DownloadDirectoryPath);
            const match = entries.find((e) => e.name.toLowerCase().includes(filename.toLowerCase()));
            if (!match) {
              reply({ ok: false, error: `couldn't find a file matching '${filename}' in Downloads` });
              break;
            }
            const fileBase64 = await RNFS.readFile(match.path, 'base64');
            const res = await fetch(`${BRAIN_URL}/documents/edit_existing`, {
              method: 'POST',
              headers: authHeaders(CREDS, { 'Content-Type': 'application/json' }),
              body: JSON.stringify({ file_base64: fileBase64, filename: match.name, instruction }),
            });
            const result = await res.json();
            const dotIndex = result.filename.lastIndexOf('.');
            const editedName =
              dotIndex === -1
                ? `${result.filename}_edited`
                : `${result.filename.slice(0, dotIndex)}_edited${result.filename.slice(dotIndex)}`;
            await RNFS.writeFile(`${RNFS.DownloadDirectoryPath}/${editedName}`, result.file_base64, 'base64');
            setAlert(`Saved ${editedName} to Downloads.`);
            reply({ ok: true, saved_to: editedName });
          } catch (err) {
            reply({ ok: false, error: String(err) });
          }
          break;
        }

        case 'wake_word_changed':
          // You just renamed the assistant by voice — start listening for
          // the new name right away instead of waiting for the next check.
          if ((data as any).name) setWakeName((data as any).name);
          reply({ ok: true });
          break;

        case 'reminder_alert':
          // Instant delivery path — fires only if the app's socket is
          // connected right when the reminder is due. The background
          // service's own polling (JarvisListenerService.kt) is the
          // catch-up path for when it isn't.
          setAlert(data.raw_text || 'Reminder!');
          if (data.audio_base64) playReply(data.audio_base64);
          reply({ ok: true });
          break;

        case 'show_alert':
        case 'send_phone_alert':
          setAlert(data.raw_text || 'Alert from Jarvis.');
          Vibration.vibrate([0, 300, 150, 300, 150, 300]);
          reply({ ok: true });
          break;

        case 'send_resume_to_laptop':
          try {
            const exists = await RNFS.exists(RESUME_PATH);
            if (!exists) {
              reply({ ok: false, error: `no file found at ${RESUME_PATH} — update RESUME_PATH or add a document-picker flow` });
              break;
            }
            const fileBase64 = await RNFS.readFile(RESUME_PATH, 'base64');
            socket.emit('file_transfer', { target_room: 'laptop', filename: 'resume.pdf', file_base64: fileBase64 });
            reply({ ok: true });
          } catch (err: any) {
            reply({ ok: false, error: String(err) });
          }
          break;

        default:
          reply({ ok: false, error: `no handler for ${data.action} on phone` });
      }
    });

    // Files pushed to this device (e.g. resume sent laptop -> phone) land here,
    // saved straight into the phone's Downloads folder.
    socket.on('file_transfer', async (data: { filename: string; file_base64: string }) => {
      try {
        const destPath = `${RNFS.DownloadDirectoryPath}/${data.filename}`;
        await RNFS.writeFile(destPath, data.file_base64, 'base64');
        setAlert(`Received ${data.filename} — saved to Downloads.`);
      } catch (err) {
        console.log('Failed to save incoming file:', err);
      }
    });

    // Section 15 hardware sensing: keep a live accelerometer reading cached
    // so get_accelerometer can answer instantly instead of sampling cold.
    setUpdateIntervalForType(SensorTypes.accelerometer, 400);
    const accelSub = accelerometer.subscribe(({ x, y, z }) => {
      lastAccel.current = { x, y, z };
    });

    // Section 15, Step 1: wake-word listening loop (see VoicePipeline.ts for
    // the honesty note on the Faster-Whisper substitution).
    // Ask the server what the assistant is currently called, so a rename
    // done while this app was closed still takes effect on launch.
    fetch(`${BRAIN_URL}/identity`, { headers: authHeaders(CREDS) })
      .then((r) => r.json())
      .then((d) => d?.name && setWakeName(d.name))
      .catch(() => {});

    (async () => {
      // Ask for the microphone permission FIRST. Android 14 crashes the app
      // if a microphone service is started before the permission is
      // granted, and the permission dialog is asynchronous — so starting
      // the listener right after asking (instead of after the answer)
      // would be a race that the dialog usually loses.
      await requestVoicePermissions();
      startWakeWordLoop(sendCommand);

      const micGranted = await PermissionsAndroid.check(PermissionsAndroid.PERMISSIONS.RECORD_AUDIO);
      if (micGranted) {
        // Also start the native background service so wake-word listening
        // keeps working when the app is closed or the screen is off — the
        // JS loop above only runs while this app is open in the foreground.
        NativeModules.JarvisNative?.startAlwaysListening?.().catch(() => {
          console.warn('Could not start background listening — native module not built yet?');
        });
      } else {
        setAlert('Microphone permission is off — Jarvis cannot listen. Turn it on in Settings > Apps > Jarvis.');
      }
    })();

    // Section 16: proactive low-battery voice warning, spoken once per drop
    // below 20% (not repeated every poll — lowBatteryWarned resets on charge).
    const batteryTimer = setInterval(async () => {
      const level = await DeviceInfo.getBatteryLevel();
      if (level < LOW_BATTERY_THRESHOLD && !lowBatteryWarned.current) {
        lowBatteryWarned.current = true;
        const { reply: warningText, audio_base64 } = await sendCommand(
          `internal: battery at ${Math.round(level * 100)} percent, generate a short low-battery warning in character`,
          null
        );
        if (audio_base64) await playReply(audio_base64);
        setAlert(warningText);
      } else if (level >= LOW_BATTERY_THRESHOLD) {
        lowBatteryWarned.current = false;
      }
    }, BATTERY_CHECK_INTERVAL_MS);

    // Background reports to the brain: battery (for 'how much did it charge' and the
    // 'tell me when it's full' alert) and incoming callers (for caller announcements).
    const reportBattery = async () => {
      try {
        const level = Math.round((await DeviceInfo.getBatteryLevel()) * 100);
        const charging = await DeviceInfo.isBatteryCharging();
        socket.emit('phone_event', { type: 'battery_report', percent: level, charging, locked: await isPhoneLocked() });
      } catch {}
    };
    reportBattery();
    const reportTimer = setInterval(reportBattery, 2 * 60 * 1000);
    const callSub = DeviceEventEmitter.addListener('JarvisIncomingCall', (e: { caller: string }) =>
      socket.emit('phone_event', { type: 'incoming_call', caller: e.caller }));
    NativeModules.JarvisExtras?.startCallWatcher?.().catch(() => {});

    // Work while the screen is locked: keep CPU + Wi-Fi awake, and watch lock/unlock so a request that was
    // waiting for "please unlock your phone" runs the moment you unlock.
    NativeModules.JarvisExtras?.keepAlive?.(true).catch(() => {});
    NativeModules.JarvisExtras?.startLockWatcher?.().catch(() => {});
    const extrasDeps = { showImage: setImage, showText: setTextPanel };
    const unlockSub = DeviceEventEmitter.addListener('JarvisPhoneUnlocked', () => {
      socket.emit('phone_event', { type: 'unlocked' });
      showPendingOnUnlock(extrasDeps);
    });
    const lockSub = DeviceEventEmitter.addListener('JarvisPhoneLocked', () => socket.emit('phone_event', { type: 'locked' }));

    // One-time prompts (needs the phone unlocked and the app on screen): background-run + display-over-apps.
    (async () => {
      try {
        const flag = `${RNFS.DocumentDirectoryPath}/reliability_asked`;
        if (await RNFS.exists(flag)) return;
        const X = NativeModules.JarvisExtras;
        if (!X || (await isPhoneLocked())) return;
        if (!(await X.isIgnoringBatteryOptimizations())) await X.requestIgnoreBatteryOptimizations();
        if (!(await X.canDrawOverlays())) await X.requestOverlayPermission();
        await RNFS.writeFile(flag, '1', 'utf8');
      } catch {}
    })();

    return () => {
      socket.disconnect();
      clearInterval(reportTimer);
      callSub.remove();
      unlockSub.remove();
      lockSub.remove();
      clearInterval(batteryTimer);
      accelSub.unsubscribe();
    };
  }, []);

  return (
    <View style={{ flex: 1, alignItems: 'center', justifyContent: 'center', padding: 16 }}>
      <Text>Jarvis Mobile — {status}</Text>
      <TouchableOpacity onPress={() => setSetupOpen(true)} style={{ marginTop: 16, padding: 12, borderRadius: 8, backgroundColor: '#1F3864' }}>
        <Text style={{ color: 'white' }}>Set up this phone</Text>
      </TouchableOpacity>
      <TouchableOpacity onPress={() => setPairOpen(true)} style={{ marginTop: 16, padding: 12, borderRadius: 8, backgroundColor: '#1F3864' }}>
        <Text style={{ color: 'white' }}>{CREDS.deviceId ? `Paired as ${CREDS.name || 'this phone'}` : 'Pair this phone'}</Text>
      </TouchableOpacity>
      <TouchableOpacity onPress={() => setEnrollOpen(true)} style={{ marginTop: 16, padding: 12, borderRadius: 8, backgroundColor: '#1F3864' }}>
        <Text style={{ color: 'white' }}>Enroll my voice</Text>
      </TouchableOpacity>
      <SetupWizard visible={setupOpen} onClose={() => setSetupOpen(false)} brainUrl={BRAIN_URL} creds={CREDS}
        onEnroll={() => { setSetupOpen(false); setEnrollOpen(true); }} onPair={() => { setSetupOpen(false); setPairOpen(true); }} />
      <PairDevice visible={pairOpen} onClose={() => setPairOpen(false)} brainUrl={BRAIN_URL} creds={CREDS} />
      <EnrollVoice visible={enrollOpen} onClose={() => setEnrollOpen(false)} brainUrl={BRAIN_URL} creds={CREDS} />
      {alert && <Text style={{ color: 'red', marginTop: 12 }}>{alert}</Text>}

      {/* Pictures sent from the laptop (screenshots, webcam, desktop view) */}
      <Modal visible={!!image} transparent animationType="fade" onRequestClose={() => setImage(null)}>
        <TouchableOpacity activeOpacity={1} onPress={() => setImage(null)}
          style={{ flex: 1, backgroundColor: 'rgba(0,0,0,0.92)', justifyContent: 'center', alignItems: 'center' }}>
          {image && <Image source={{ uri: image.uri }} resizeMode="contain" style={{ width: '96%', height: '80%' }} />}
          <Text style={{ color: 'white', marginTop: 10 }}>{image?.caption || ''}  (tap to close)</Text>
        </TouchableOpacity>
      </Modal>

      {/* Text sent from the laptop (folder lists, etc.) */}
      <Modal visible={!!textPanel} animationType="slide" onRequestClose={() => setTextPanel(null)}>
        <View style={{ flex: 1, padding: 16, backgroundColor: 'white' }}>
          <Text style={{ fontSize: 18, fontWeight: 'bold', marginBottom: 8 }}>{textPanel?.title}</Text>
          <ScrollView><Text selectable style={{ fontFamily: 'monospace' }}>{textPanel?.text}</Text></ScrollView>
          <TouchableOpacity onPress={() => setTextPanel(null)} style={{ padding: 14, alignItems: 'center' }}>
            <Text style={{ color: 'blue' }}>Close</Text>
          </TouchableOpacity>
        </View>
      </Modal>
    </View>
  );
}
