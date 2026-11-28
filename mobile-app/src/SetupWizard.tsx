/**
 * Setup screen — makes a new phone ready in a few taps.
 *
 * It looks at THIS phone (Android version, maker, which permissions and special switches are on), asks your Jarvis server what works and
 * what is missing, and shows a checklist. Each item that needs something has a "Fix" button that either asks for the permission or opens
 * the exact Android Settings page for that switch. Come back to the app and the list refreshes by itself.
 *
 * Android does not let ANY app switch the special-access items on by itself (Do Not Disturb, battery, modify settings, device admin …) —
 * this takes you to the right page so it is one tap instead of a hunt through Settings.
 *
 * Opens by itself the first time the app is installed on a phone; open it again any time from "Set up this phone" or say
 * "Jarvis, set up this phone".
 */
import React, { useCallback, useEffect, useRef, useState } from 'react';
import { AppState, Modal, NativeModules, PermissionsAndroid, ScrollView, Text, TouchableOpacity, View } from 'react-native';
import RNFS from 'react-native-fs';
import { authHeaders, Creds } from './Device';

const { JarvisSetup } = NativeModules;
export const SETUP_DONE_FILE = `${RNFS.DocumentDirectoryPath}/setup_done.json`;

type Area = { key: string; title: string; status: 'ready' | 'limited' | 'needs_setup' | 'unavailable'; detail: string; fix: string; fix_key: string; optional: boolean };
type Props = { visible: boolean; onClose: () => void; brainUrl: string; creds: Creds; onEnroll: () => void; onPair: () => void };

const COLOR: Record<string, string> = { ready: '#1B7F3B', limited: '#B26A00', needs_setup: '#B00020', unavailable: '#777777' };
const MARK: Record<string, string> = { ready: '✓', limited: '~', needs_setup: '✗', unavailable: '–' };

// Which Android runtime permissions to ask for, by the names the report uses.
const RUNTIME: Record<string, string | undefined> = {
  record_audio: PermissionsAndroid.PERMISSIONS.RECORD_AUDIO,
  post_notifications: (PermissionsAndroid.PERMISSIONS as any).POST_NOTIFICATIONS,
  location: PermissionsAndroid.PERMISSIONS.ACCESS_FINE_LOCATION,
  camera: PermissionsAndroid.PERMISSIONS.CAMERA,
  contacts: PermissionsAndroid.PERMISSIONS.READ_CONTACTS,
  sms: PermissionsAndroid.PERMISSIONS.READ_SMS,
  call_log: PermissionsAndroid.PERMISSIONS.READ_CALL_LOG,
  phone_state: PermissionsAndroid.PERMISSIONS.READ_PHONE_STATE,
};

export default function SetupWizard({ visible, onClose, brainUrl, creds, onEnroll, onPair }: Props) {
  const [loading, setLoading] = useState(true);
  const [device, setDevice] = useState('');
  const [areas, setAreas] = useState<Area[]>([]);
  const [summary, setSummary] = useState('');
  const [error, setError] = useState('');
  const report = useRef<any>(null);

  const refresh = useCallback(async () => {
    setLoading(true); setError('');
    try {
      if (!JarvisSetup?.getStatus) throw new Error('no-native');
      report.current = await JarvisSetup.getStatus();
      report.current.paired = !!creds.deviceId;          // does this phone have its OWN name and secret?
      report.current.device_name = creds.name || '';
    } catch (e) {
      setError("This build of the app has no setup helper. Rebuild the app with the latest code.");
      setLoading(false);
      return;
    }
    try {
      const res = await fetch(`${brainUrl}/setup/report`, {
        method: 'POST',
        headers: authHeaders(creds, { 'Content-Type': 'application/json' }),
        body: JSON.stringify({ platform: 'phone', report: report.current }),
      });
      if (res.status === 401) { setError("The Jarvis server did not accept this app's secret. Rebuild the app with the right BRAIN_SECRET."); setLoading(false); return; }
      if (res.status === 404) { setError('Your Jarvis server is an older version without the setup check. Deploy the updated server first.'); setLoading(false); return; }
      const body = await res.json();
      setDevice(body.device); setAreas(body.areas); setSummary(body.summary);
    } catch (e) {
      setError("Couldn't reach your Jarvis server. Check the phone's internet and that the server is running, then tap Check again.");
    }
    setLoading(false);
  }, [brainUrl, creds]);

  // Refresh when the screen opens, and whenever you come back from an Android Settings page.
  useEffect(() => { if (visible) refresh(); }, [visible, refresh]);
  useEffect(() => {
    if (!visible) return;
    const sub = AppState.addEventListener('change', (s) => { if (s === 'active') refresh(); });
    return () => sub.remove();
  }, [visible, refresh]);

  async function fix(area: Area) {
    if (area.fix_key === 'permissions') {
      const perms = report.current?.permissions || {};
      const wanted = Object.keys(RUNTIME).filter((k) => perms[k] === false && RUNTIME[k]);
      // The popups only cover items that are still off; "Messages" and others are optional and only asked if you tap their Fix.
      const only = area.key === 'messages' ? ['contacts', 'sms', 'call_log', 'phone_state'] : area.key === 'camera' ? ['camera'] : area.key === 'location' ? ['location']
        : area.key === 'microphone' ? ['record_audio'] : ['record_audio', 'post_notifications'];
      const list = wanted.filter((k) => only.includes(k)).map((k) => RUNTIME[k] as any);
      if (list.length) { try { await PermissionsAndroid.requestMultiple(list); } catch (e) { /* the popup was dismissed */ } }
      refresh();
    } else if (area.fix_key === 'pair') {
      onPair();
    } else if (area.fix_key) {
      await JarvisSetup.open(area.fix_key);      // AppState 'active' refreshes the list when you return
    }
  }

  async function finish() {
    try { await RNFS.writeFile(SETUP_DONE_FILE, JSON.stringify({ at: Date.now() }), 'utf8'); } catch (e) { /* not important */ }
    onClose();
  }

  const needs = areas.filter((a) => a.status === 'needs_setup');
  const sorted = [...areas].sort((a, b) => (a.status === 'needs_setup' ? 0 : 1) - (b.status === 'needs_setup' ? 0 : 1) || Number(a.optional) - Number(b.optional));

  return (
    <Modal visible={visible} animationType="slide" onRequestClose={finish}>
      <ScrollView contentContainerStyle={{ padding: 20, backgroundColor: 'white', flexGrow: 1 }}>
        <Text style={{ fontSize: 22, fontWeight: 'bold', marginBottom: 4 }}>Set up this phone</Text>
        {!!device && <Text style={{ color: '#555', marginBottom: 10 }}>{device}</Text>}

        {loading && <Text>Looking at your phone and asking Jarvis…</Text>}
        {!!error && <Text style={{ color: '#B00020', lineHeight: 22, marginVertical: 8 }}>{error}</Text>}

        {!loading && !error && (
          <Text style={{ marginBottom: 12, lineHeight: 22 }}>
            {needs.length === 0 ? 'Everything works on this phone. ' : `${needs.length} thing${needs.length === 1 ? '' : 's'} to switch on — tap Fix on each. `}
            Items marked optional only matter if you want that feature.
          </Text>
        )}

        {sorted.map((a) => (
          <View key={a.key} style={{ borderTopWidth: 1, borderColor: '#E5E5E5', paddingVertical: 10 }}>
            <Text style={{ fontSize: 16, fontWeight: 'bold', color: COLOR[a.status] }}>
              {MARK[a.status]} {a.title}{a.optional && a.status === 'needs_setup' ? '  (optional)' : ''}
            </Text>
            {a.status !== 'ready' && <Text style={{ color: '#444', marginTop: 2, lineHeight: 20 }}>{a.detail}</Text>}
            {a.status === 'needs_setup' && !!a.fix_key && (
              <TouchableOpacity onPress={() => fix(a)} style={{ alignSelf: 'flex-start', marginTop: 6, paddingVertical: 8, paddingHorizontal: 16, borderRadius: 8, backgroundColor: '#1F3864' }}>
                <Text style={{ color: 'white' }}>Fix</Text>
              </TouchableOpacity>
            )}
            {a.key === 'always_listening' && a.status !== 'unavailable' && (
              <TouchableOpacity onPress={() => JarvisSetup?.open?.('autostart')} style={{ alignSelf: 'flex-start', marginTop: 6 }}>
                <Text style={{ color: 'blue' }}>Open this phone's Auto-start / background settings</Text>
              </TouchableOpacity>
            )}
          </View>
        ))}

        <View style={{ borderTopWidth: 1, borderColor: '#E5E5E5', marginTop: 8, paddingTop: 12 }}>
          <TouchableOpacity onPress={refresh} style={{ padding: 14, borderRadius: 10, backgroundColor: '#1F3864', alignItems: 'center' }}>
            <Text style={{ color: 'white', fontSize: 16, fontWeight: 'bold' }}>Check again</Text>
          </TouchableOpacity>
          <TouchableOpacity onPress={() => { finish(); onEnroll(); }} style={{ padding: 14, alignItems: 'center', marginTop: 6 }}>
            <Text style={{ color: 'blue', fontSize: 16 }}>Next: enroll my voice</Text>
          </TouchableOpacity>
          <TouchableOpacity onPress={finish} style={{ padding: 14, alignItems: 'center' }}>
            <Text style={{ color: 'blue', fontSize: 16 }}>Done</Text>
          </TouchableOpacity>
        </View>
      </ScrollView>
    </Modal>
  );
}
