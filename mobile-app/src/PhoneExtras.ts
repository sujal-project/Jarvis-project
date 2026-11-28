/**
 * Phone actions added after the command audit. App.tsx calls
 * handleExtraAction() FIRST; if it returns true the action was handled here
 * (and a result with a `speak` sentence was sent back, which Jarvis reads out).
 * Anything not handled falls through to the original switch in App.tsx.
 */
import { Vibration, NativeModules, PermissionsAndroid, Linking, Platform, DeviceEventEmitter } from 'react-native';
import Geolocation from '@react-native-community/geolocation';
import DeviceInfo from 'react-native-device-info';
import Torch from 'react-native-torch';
import SystemSetting from 'react-native-system-setting';
import RNFS from 'react-native-fs';

const { JarvisNative, JarvisExtras, JarvisSetup } = NativeModules;

type Reply = (payload: object) => void;
export type ExtrasDeps = {
  socket: any;
  showImage: (img: { uri: string; caption?: string }) => void;
  showText: (t: { title: string; text: string }) => void;
  setSystemBrightness: (v: number) => any;
};

// Actions that open another screen or app, so they only make sense with the phone unlocked.
// (Everything else — battery, ringing, volume, torch, SMS, notifications, location, recordings — works on a locked phone.)
export const NEEDS_UNLOCK = new Set([
  'open_app_phone', 'open_maps_search', 'open_maps_directions', 'search_in_app_phone',
  'describe_phone_screen', 'phone_screenshot', 'open_voice_enrollment', 'open_setup_wizard', 'dark_mode', 'eye_protection', 'location_settings',
]);

export async function isPhoneLocked(): Promise<boolean> {
  try { return !!(await JarvisExtras?.isLocked?.()); } catch { return false; }
}

// Pictures / text sent from the laptop while the phone is locked wait here and appear once you unlock.
let pending: { image?: { uri: string; caption?: string }; text?: { title: string; text: string } } = {};
export function showPendingOnUnlock(deps: { showImage: (i: any) => void; showText: (t: any) => void }) {
  if (pending.image) deps.showImage(pending.image);
  if (pending.text) deps.showText(pending.text);
  pending = {};
}

let lastVolume = 0.5;     // remembered so "unmute" can restore it
let torchOn = false;
const sleep = (ms: number) => new Promise((r) => setTimeout(r, ms));
const pct = (v: any, dflt: number) => Math.max(0, Math.min(100, Number.isFinite(Number(v)) ? Number(v) : dflt));

async function ask(permission: string) {
  if (Platform.OS === 'android') {
    try { return (await PermissionsAndroid.request(permission as any)) === 'granted'; } catch { return false; }
  }
  return true;
}

function fail(reply: Reply, speak: string, error?: string) {
  reply({ ok: false, error: error || speak, speak });
}

function notifText(n: any): string {
  if (typeof n === 'string') return n;
  const app = n.app || n.appName || n.package || '';
  return `${app ? app + ': ' : ''}${[n.title, n.text].filter(Boolean).join(' — ')}`.trim();
}

export async function handleExtraAction(data: any, reply: Reply, deps: ExtrasDeps): Promise<boolean> {
  const need = (mod: any, what: string) => {
    if (!mod) { fail(reply, `That needs the updated Jarvis app build, sir — the ${what} part isn't installed on this phone yet.`); return false; }
    return true;
  };

  try {
    // A locked phone can't open apps or settings screens. Say so (the brain then asks you to unlock
    // and runs the request the moment you do).
    if (NEEDS_UNLOCK.has(data.action) && (await isPhoneLocked())) {
      reply({ ok: false, needs_unlock: true, speak: 'Your phone is locked, sir.' });
      return true;
    }
    switch (data.action) {
      case 'phone_lock_state': {
        const locked = await isPhoneLocked();
        reply({ ok: true, locked, speak: locked ? 'Yes, your phone is locked, sir.' : 'No, your phone is unlocked, sir.' });
        return true;
      }
      case 'ping':
        reply({ ok: true });
        return true;

      case 'get_battery': {
        const level = Math.round((await DeviceInfo.getBatteryLevel()) * 100);
        const charging = await DeviceInfo.isBatteryCharging();
        reply({ ok: true, percent: level, battery_percent: level, charging,
          speak: `Battery is at ${level} percent${charging ? ' and charging' : ', not charging'}, sir.` });
        return true;
      }

      // ---------------------------------------------------------- volume
      case 'mute_volume': {
        const cur = await SystemSetting.getVolume('music');
        if (cur > 0.02) lastVolume = cur;
        await SystemSetting.setVolume(0, { type: 'music', showUI: false, playSound: false });
        reply({ ok: true });
        return true;
      }
      case 'unmute_volume':
        await SystemSetting.setVolume(lastVolume || 0.5, { type: 'music', showUI: false, playSound: false });
        reply({ ok: true, speak: `Phone volume is back to ${Math.round((lastVolume || 0.5) * 100)} percent, sir.` });
        return true;
      case 'volume_up':
      case 'volume_down': {
        const cur = await SystemSetting.getVolume('music');
        const next = Math.max(0, Math.min(1, cur + (data.action === 'volume_up' ? 0.1 : -0.1)));
        await SystemSetting.setVolume(next, { type: 'music', showUI: false, playSound: false });
        reply({ ok: true, speak: `Phone volume is ${Math.round(next * 100)} percent, sir.` });
        return true;
      }
      case 'volume_set': {
        const p = pct(data.percent, 50);
        await SystemSetting.setVolume(p / 100, { type: 'music', showUI: false, playSound: false });
        reply({ ok: true, speak: `Phone volume is ${p} percent, sir.` });
        return true;
      }
      case 'alarm_volume_set': {
        const p = pct(data.percent, 80);
        await SystemSetting.setVolume(p / 100, { type: 'alarm', showUI: false, playSound: false });
        reply({ ok: true, speak: `Phone alarm volume is ${p} percent, sir.` });
        return true;
      }
      case 'ringer_silent':
      case 'ringer_vibrate':
      case 'ringer_normal': {
        if (!need(JarvisExtras, 'ringer')) return true;
        const mode = data.action.replace('ringer_', '');
        await JarvisExtras.setRingerMode(mode);
        if (mode === 'normal') {
          await SystemSetting.setVolume(1.0, { type: 'ring', showUI: false, playSound: false });
          await SystemSetting.setVolume(1.0, { type: 'music', showUI: false, playSound: false });
        }
        reply({ ok: true, speak: mode === 'normal' ? 'The ringer is back on and loud, sir.' : mode === 'vibrate' ? 'Phone is on vibrate, sir.' : 'The ringer is silent, sir.' });
        return true;
      }
      case 'dnd_on':
      case 'dnd_off': {
        if (!need(JarvisExtras, 'Do Not Disturb')) return true;
        await JarvisExtras.setDnd(data.action === 'dnd_on');
        reply({ ok: true, speak: data.action === 'dnd_on' ? 'Do Not Disturb is on, sir.' : 'Do Not Disturb is off, sir.' });
        return true;
      }

      // ---------------------------------------------------------- screen
      case 'brightness_set': {
        const p = pct(data.percent, 50);
        await deps.setSystemBrightness(p / 100);
        reply({ ok: true, speak: `Phone brightness is ${p} percent, sir.` });
        return true;
      }
      case 'dark_mode':
      case 'eye_protection':
        await Linking.sendIntent('android.settings.DISPLAY_SETTINGS');
        reply({ ok: true, speak: `Android doesn't let apps flip ${data.action === 'dark_mode' ? 'dark mode' : 'eye protection'} directly, sir, so I've opened the display settings for you.` });
        return true;
      case 'screen_timeout': {
        if (!need(JarvisExtras, 'screen timeout')) return true;
        const minutes = Math.max(0.25, Number(data.minutes) || 2);
        await JarvisExtras.setScreenTimeout(Math.round(minutes * 60000));
        reply({ ok: true, speak: `Screen timeout is ${minutes} minute${minutes === 1 ? '' : 's'}, sir.` });
        return true;
      }
      case 'keep_awake': {
        if (!need(JarvisExtras, 'keep-awake')) return true;
        const on = data.state !== 'off';
        await JarvisExtras.keepAwake(on);
        reply({ ok: true, speak: on ? 'The screen will stay awake while Jarvis is open, sir.' : 'The screen can sleep again, sir.' });
        return true;
      }
      case 'wake_screen':
        if (!need(JarvisExtras, 'screen wake')) return true;
        await JarvisExtras.wakeScreen();
        reply({ ok: true, speak: 'Screen on, sir.' });
        return true;
      case 'phone_screen_state': {
        if (!need(JarvisExtras, 'screen state')) return true;
        const on = await JarvisExtras.isScreenOn();
        reply({ ok: true, speak: on ? 'The phone screen is on, sir.' : 'The phone screen is off, sir.' });
        return true;
      }

      // ---------------------------------------------------------- torch / vibration
      case 'flashlight_on':
      case 'flashlight_off': {
        if (!(await ask(PermissionsAndroid.PERMISSIONS.CAMERA))) return fail(reply, 'I need the camera permission for the flashlight, sir.'), true;
        torchOn = data.action === 'flashlight_on';
        await Torch.switchState(torchOn);
        reply({ ok: true, speak: torchOn ? 'Flashlight on, sir.' : 'Flashlight off, sir.' });
        return true;
      }
      case 'toggle_flashlight':
      case 'camera_led': {
        if (!(await ask(PermissionsAndroid.PERMISSIONS.CAMERA))) return fail(reply, 'I need the camera permission for the flashlight, sir.'), true;
        const flashes = data.action === 'camera_led' ? 6 : 1;
        for (let i = 0; i < flashes; i++) {
          await Torch.switchState(true); await sleep(data.action === 'camera_led' ? 250 : 3000);
          await Torch.switchState(false); if (flashes > 1) await sleep(250);
        }
        torchOn = false;
        reply({ ok: true, speak: flashes > 1 ? 'Flashed the camera light, sir.' : 'Flashlight pulsed for three seconds, sir.' });
        return true;
      }
      case 'vibrate': {
        const secs = Math.max(0.1, Math.min(10, Number(data.seconds) || 0.4));
        Vibration.vibrate(Math.round(secs * 1000));
        reply({ ok: true, speak: secs > 1 ? `Vibrating for ${secs} seconds, sir.` : 'Buzz, sir.' });
        return true;
      }

      // ---------------------------------------------------------- find-my-phone
      case 'ring_phone':
      case 'panic_beacon': {
        Vibration.vibrate([0, 600, 300, 600, 300, 600, 300, 600], true);
        setTimeout(() => Vibration.cancel(), Math.min(60, Number(data.seconds) || 30) * 1000);
        try { await SystemSetting.setVolume(1.0, { type: 'music', showUI: false, playSound: false }); } catch {}
        if (JarvisExtras?.startRinging) {
          await JarvisExtras.startRinging(Number(data.seconds) || 30);
          reply({ ok: true, speak: 'Your phone is ringing at full volume, sir. Say stop ringing when you find it.' });
        } else {
          reply({ ok: true, speak: "Your phone is vibrating and at full volume, sir. The ringing alarm needs the updated app build." });
        }
        return true;
      }
      case 'stop_ring':
        Vibration.cancel();
        await JarvisExtras?.stopRinging?.();
        reply({ ok: true, speak: 'Stopped, sir.' });
        return true;

      // ---------------------------------------------------------- data
      case 'get_location': {
        await ask(PermissionsAndroid.PERMISSIONS.ACCESS_FINE_LOCATION);
        Geolocation.getCurrentPosition(
          (pos) => reply({ ok: true, coords: pos.coords, lat: pos.coords.latitude, lon: pos.coords.longitude,
            speak: undefined }),
          () => fail(reply, "I couldn't get a GPS fix, sir — is location switched on?"),
          { enableHighAccuracy: true, timeout: 12000, maximumAge: 15000 }
        );
        return true;
      }
      case 'phone_storage': {
        const free = await DeviceInfo.getFreeDiskStorage();
        const total = await DeviceInfo.getTotalDiskCapacity();
        const gb = (n: number) => (n / 1024 ** 3).toFixed(1);
        reply({ ok: true, free_pct: Math.round((free / total) * 100),
          speak: `Phone storage: ${gb(free)} GB free of ${gb(total)} GB (${Math.round(((total - free) / total) * 100)} percent used).` });
        return true;
      }
      case 'missed_calls': {
        if (!need(JarvisExtras, 'call log')) return true;
        await ask(PermissionsAndroid.PERMISSIONS.READ_CALL_LOG);
        const calls = await JarvisExtras.getMissedCalls();
        if (!calls.length) return reply({ ok: true, speak: 'No missed calls, sir.' }), true;
        const names = calls.slice(0, 4).map((c: any) => c.name || c.number || 'unknown');
        reply({ ok: true, speak: `${calls.length} missed call${calls.length === 1 ? '' : 's'}: ${names.join(', ')}.` });
        return true;
      }
      case 'location_status': {
        if (!need(JarvisExtras, 'location state')) return true;
        const on = await JarvisExtras.isLocationEnabled();
        reply({ ok: true, speak: on ? 'Yes, your phone location is switched on, sir.' : 'No, your phone location is switched off, sir.' });
        return true;
      }
      case 'location_settings':
        await Linking.sendIntent('android.settings.LOCATION_SOURCE_SETTINGS');
        reply({ ok: true, speak: "Android won't let an app switch location on or off, sir, so I've opened the location settings." });
        return true;
      case 'read_notifications': {
        if (!JarvisNative?.getRecentNotifications) return fail(reply, "I can't read notifications yet, sir — notification access isn't granted or the native module isn't built."), true;
        let items: string[] = (await JarvisNative.getRecentNotifications()).map(notifText);
        const app = (data.app || '').toLowerCase();
        if (app) items = items.filter((t) => t.toLowerCase().includes(app));
        if (!items.length) return reply({ ok: true, items, speak: app ? `No ${app} notifications, sir.` : 'No notifications, sir.' }), true;
        const head = items.slice(0, 5).join('. ');
        reply({ ok: true, items, speak: `You have ${items.length} ${app || ''} notification${items.length === 1 ? '' : 's'}. ${head}${items.length > 5 ? `. Plus ${items.length - 5} more.` : ''}` });
        return true;
      }
      case 'phone_screenshot': {
        // Android always shows its own "Start now" screen-capture prompt first (it cannot be skipped by any app).
        // After you tap it, ScreenCaptureService saves one PNG to Pictures/Jarvis in the gallery.
        const cap = NativeModules.JarvisScreenCapture;
        if (!need(cap?.screenshotScreen ? cap : null, 'screenshot')) return true;
        cap.screenshotScreen();
        reply({ ok: true, speak: "Tap 'Start now' on the screen-sharing prompt, sir, and I'll save the screenshot to your gallery." });
        return true;
      }
      case 'setup_check_phone': {
        // The brain reads this report and says what works on THIS phone and what to switch on (device_setup.py).
        if (!JarvisSetup?.getStatus) {
          reply({ ok: false, speak: "This build of the app has no setup check, sir — rebuild it with the latest code." });
          return true;
        }
        const report = await JarvisSetup.getStatus();
        reply({ ok: true, speak: "I've looked over the phone, sir.", report });
        return true;
      }
      case 'open_setup_wizard':
        DeviceEventEmitter.emit('jarvis_open_setup');       // App.tsx opens the guided Setup screen (SetupWizard.tsx)
        reply({ ok: true, speak: "Opening setup on your phone, sir." });
        return true;
      case 'open_voice_enrollment':
        // App.tsx listens for this and opens the guided enrollment screen (EnrollVoice.tsx).
        DeviceEventEmitter.emit('jarvis_open_enroll');
        reply({ ok: true, speak: "Opening voice enrollment on your phone, sir. I'll ask you to read a few sentences." });
        return true;
      case 'phone_media_next':
        if (!need(JarvisExtras, 'media control')) return true;
        await JarvisExtras.mediaNext();
        reply({ ok: true, speak: 'Next track, sir.' });
        return true;
      case 'phone_media_prev':
        if (!need(JarvisExtras, 'media control')) return true;
        await JarvisExtras.mediaPrevious();
        reply({ ok: true, speak: 'Previous track, sir.' });
        return true;
      case 'phone_media_toggle':
        if (!need(JarvisExtras, 'media control')) return true;
        await JarvisExtras.mediaPlayPause();
        reply({ ok: true, speak: 'Done, sir.' });
        return true;

      // ---------------------------------------------------------- files
      case 'send_recordings_to_laptop': {
        await ask(PermissionsAndroid.PERMISSIONS.READ_EXTERNAL_STORAGE);
        const dirs = ['/storage/emulated/0/Recordings', '/storage/emulated/0/Sounds', '/storage/emulated/0/Voice Recorder',
          '/storage/emulated/0/Music/Recordings', '/storage/emulated/0/Record', '/storage/emulated/0/Android/media/com.vivo.soundrecorder'];
        let files: any[] = [];
        for (const d of dirs) {
          try { files = files.concat((await RNFS.readDir(d)).filter((f) => f.isFile() && /\.(m4a|mp3|aac|wav|amr|3gp|opus|ogg)$/i.test(f.name))); } catch {}
        }
        files.sort((a, b) => (b.mtime?.getTime() || 0) - (a.mtime?.getTime() || 0));
        files = files.filter((f) => f.size < 8 * 1024 * 1024).slice(0, 3);
        if (!files.length) return fail(reply, "I couldn't find any recordings in the usual folders, sir."), true;
        for (const f of files) {
          deps.socket.emit('file_transfer', { target_room: 'laptop', filename: f.name, file_base64: await RNFS.readFile(f.path, 'base64') });
        }
        reply({ ok: true, speak: `Sent ${files.length} recent recording${files.length === 1 ? '' : 's'} to the laptop, sir.` });
        return true;
      }
      case 'record_phone_audio': {
        if (!need(JarvisExtras, 'recorder')) return true;
        if (!(await ask(PermissionsAndroid.PERMISSIONS.RECORD_AUDIO))) return fail(reply, 'I need the microphone permission, sir.'), true;
        const secs = Math.max(3, Math.min(120, Number(data.seconds) || 15));
        const path = await JarvisExtras.recordAudio(secs);
        const b64 = await RNFS.readFile(path, 'base64');
        deps.socket.emit('file_transfer', { target_room: 'laptop', filename: `phone_recording_${Date.now()}.m4a`, file_base64: b64 });
        RNFS.unlink(path).catch(() => {});
        reply({ ok: true, speak: `Recorded ${secs} seconds from the phone and saved it on the laptop, sir.` });
        return true;
      }

      // ---------------------------------------------------------- display things sent from the laptop
      case 'show_image':
        if (data.image_base64) {
          const isJpg = data.source_action === 'capture_webcam' || /webcam/i.test(data.caption || '');
          const img = { uri: `data:image/${isJpg ? 'jpeg' : 'png'};base64,${data.image_base64}`, caption: data.caption || data.source_action || '' };
          if (await isPhoneLocked()) pending.image = img; else deps.showImage(img);   // locked: show it when you unlock
        }
        reply({ ok: true });
        return true;
      case 'phone_show_text': {
        const t = { title: data.title || '', text: data.text || '' };
        if (await isPhoneLocked()) pending.text = t; else deps.showText(t);
        reply({ ok: true });
        return true;
      }
      default:
        return false;
    }
  } catch (e: any) {
    // A permission page had to be opened (Do Not Disturb access / Modify system settings), which needs the phone unlocked.
    if (e?.code === 'NO_POLICY_ACCESS' || e?.code === 'NO_WRITE_SETTINGS') {
      reply({ ok: false, needs_unlock: true, permission: true, error: e.code, speak: String(e.message || 'I need a permission for that, sir.') });
      return true;
    }
    const msg = String(e?.message || e);
    fail(reply, msg.length < 160 ? `That didn't work, sir: ${msg}` : "That didn't work on the phone, sir.", msg);
    return true;
  }
}
