/**
 * Pair this phone — gives it its OWN name and secret.
 *
 * Say "Jarvis, pair a new phone" (on any paired device): Jarvis says a one-time code, valid for 10 minutes. Type it here and pick a name.
 * From then on this phone has its own secret, and "Jarvis, revoke my <name>" cuts off just this phone if you ever lose it.
 */
import React, { useEffect, useState } from 'react';
import { Modal, ScrollView, Text, TextInput, TouchableOpacity, View } from 'react-native';
import { Creds, forgetPairing, pairWithCode, suggestedName } from './Device';

type Props = { visible: boolean; onClose: () => void; brainUrl: string; creds: Creds };

export default function PairDevice({ visible, onClose, brainUrl, creds }: Props) {
  const [code, setCode] = useState('');
  const [name, setName] = useState('');
  const [message, setMessage] = useState('');
  const [done, setDone] = useState(false);
  const [busy, setBusy] = useState(false);

  useEffect(() => { if (visible) { setCode(''); setName(suggestedName()); setMessage(''); setDone(false); } }, [visible]);

  async function pair() {
    setBusy(true); setMessage('');
    const r = await pairWithCode(brainUrl, code, name);
    setBusy(false);
    setMessage(r.ok ? `${r.message} Now close the Jarvis app completely and open it again to finish.` : r.message);
    setDone(r.ok);
  }

  const input = { borderWidth: 1, borderColor: '#BBB', borderRadius: 8, padding: 12, fontSize: 18, marginTop: 6 };
  return (
    <Modal visible={visible} animationType="slide" onRequestClose={onClose}>
      <ScrollView contentContainerStyle={{ padding: 20, backgroundColor: 'white', flexGrow: 1, justifyContent: 'center' }}>
        <Text style={{ fontSize: 22, fontWeight: 'bold', marginBottom: 8 }}>Pair this phone</Text>
        {creds.deviceId ? (
          <View>
            <Text style={{ lineHeight: 22 }}>This phone is paired as “{creds.name || creds.deviceId}”. It has its own secret; you can cut it off by saying “Jarvis, revoke my {creds.name || 'phone'}”.</Text>
            <TouchableOpacity onPress={async () => { await forgetPairing(); setMessage('Forgotten on this phone. Close and reopen the app. (To also cut it off on the server, say “Jarvis, revoke my ' + (creds.name || 'phone') + '”.)'); setDone(true); }}
              style={{ marginTop: 16, padding: 14, alignItems: 'center' }}><Text style={{ color: '#B00020', fontSize: 16 }}>Unpair this phone</Text></TouchableOpacity>
          </View>
        ) : (
          <View>
            <Text style={{ lineHeight: 22 }}>Say “Jarvis, pair a new phone”. Jarvis says a code that works once for 10 minutes. Type it here.</Text>
            <Text style={{ marginTop: 14 }}>Pairing code</Text>
            <TextInput value={code} onChangeText={setCode} autoCapitalize="characters" autoCorrect={false} placeholder="K7M4-Q9XP" style={input} />
            <Text style={{ marginTop: 14 }}>Name for this phone</Text>
            <TextInput value={name} onChangeText={setName} autoCorrect={false} style={input} />
            <TouchableOpacity onPress={pair} disabled={busy || code.trim().length < 8}
              style={{ marginTop: 18, padding: 16, borderRadius: 10, backgroundColor: busy || code.trim().length < 8 ? '#9AA5B8' : '#1F3864', alignItems: 'center' }}>
              <Text style={{ color: 'white', fontSize: 18, fontWeight: 'bold' }}>{busy ? 'Pairing…' : 'Pair'}</Text>
            </TouchableOpacity>
          </View>
        )}
        {!!message && <Text style={{ marginTop: 16, lineHeight: 22, color: done ? '#1B7F3B' : '#B00020' }}>{message}</Text>}
        <TouchableOpacity onPress={onClose} style={{ padding: 16, alignItems: 'center', marginTop: 12 }}>
          <Text style={{ color: 'blue', fontSize: 16 }}>{done ? 'Close' : 'Cancel'}</Text>
        </TouchableOpacity>
      </ScrollView>
    </Modal>
  );
}
