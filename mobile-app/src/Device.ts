/**
 * This phone's identity with the Jarvis server — see DeviceCreds.kt.
 *
 * PAIRED: a device id + the phone's OWN secret (so the server can revoke just this phone). NOT PAIRED: the shared secret baked into the
 * app, as before. The credentials are read once, synchronously, when the app starts; after pairing, close and reopen the app so the
 * connection uses the new identity (the always-listening service picks it up immediately).
 */
import { NativeModules, Platform } from 'react-native';

const { JarvisDevice } = NativeModules;

export type Creds = { deviceId: string; secret: string; name: string };

export function loadCreds(bakedSecret: string): Creds {
  try {
    const raw = JarvisDevice?.getCredentials?.();
    if (raw) {
      const c = JSON.parse(raw);
      if (c.deviceId && c.secret) return { deviceId: c.deviceId, secret: c.secret, name: c.name || '' };
    }
  } catch (e) { /* fall back to the baked-in secret */ }
  return { deviceId: '', secret: bakedSecret, name: '' };
}

export function authHeaders(c: Creds, extra: Record<string, string> = {}): Record<string, string> {
  return { 'X-Brain-Secret': c.secret, ...(c.deviceId ? { 'X-Device-Id': c.deviceId } : {}), ...extra };
}

/** A sensible default name for this phone, e.g. "Vivo V2250" (the person can type their own). */
export function suggestedName(): string {
  const c: any = (Platform as any).constants || {};
  const text = [c.Brand || c.Manufacturer, c.Model].filter(Boolean).join(' ').trim();
  return text || 'My phone';
}

/** Turns the one-time code Jarvis said ("Jarvis, pair a new phone") into this phone's own id + secret and saves them. */
export async function pairWithCode(brainUrl: string, code: string, name: string): Promise<{ ok: boolean; message: string; name?: string }> {
  try {
    const res = await fetch(`${brainUrl}/pair`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ code: code.trim(), kind: 'phone', name: name.trim() }),
    });
    const body = await res.json();
    if (!res.ok || !body.ok) return { ok: false, message: body.reply || `Pairing failed (${res.status}).` };
    if (!JarvisDevice?.saveCredentials) return { ok: false, message: 'This build of the app cannot save pairing. Rebuild it with the latest code.' };
    await JarvisDevice.saveCredentials(body.device_id, body.secret, body.name);
    return { ok: true, message: `Paired as "${body.name}".`, name: body.name };
  } catch (e) {
    return { ok: false, message: "Couldn't reach your Jarvis server. Check the phone's internet and try again." };
  }
}

export async function forgetPairing(): Promise<void> {
  try { await JarvisDevice?.clearCredentials?.(); } catch (e) { /* nothing to forget */ }
}
