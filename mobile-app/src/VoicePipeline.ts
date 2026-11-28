/**
 * VoicePipeline — implements the Section 15 lifecycle on the phone:
 * wake word -> local transcription -> send text + a voice-print audio clip
 * to the brain server -> play back the spoken (TTS) reply.
 *
 * Honesty note on the "local Faster-Whisper" claim in your doc: compiling
 * Faster-Whisper (a Python/CTranslate2 project) into an Android app means
 * embedding a whisper.cpp-style native binary via a custom native module —
 * a real, separate Android NDK build project on its own. That's beyond what
 * I can hand you as source files alone; it needs its own build environment.
 *
 * What's built here instead: @react-native-voice/voice, which uses Android's
 * built-in on-device speech recognition. It gets you the same *behavior*
 * (wake word -> hands-free transcription -> tiny text string sent, not raw
 * audio) without a custom native build. If you later compile a real
 * whisper.cpp Android binding, swap it in here — everything downstream
 * (sendCommand, the server) only cares that it receives text.
 *
 * The audio clip captured alongside recognition IS real, raw audio (via
 * react-native-audio-recorder-player) — that part is sent to the server for
 * genuine voice-biometric verification, matching Section 15 Step 2.
 *
 * Native Whisper opt-in: android-native/whisper-jni/ now has a real JNI
 * bridge (WhisperModule) matching this, but it needs an NDK build + a
 * bundled model file before it exists at runtime — see that folder's
 * README.md. USE_NATIVE_WHISPER below stays false until you've actually
 * done that build; flipping it before then will just throw at call time.
 */
import { NativeModules, PermissionsAndroid, Platform } from 'react-native';
import Voice from '@react-native-voice/voice';
import AudioRecorderPlayer from 'react-native-audio-recorder-player';
import RNFS from 'react-native-fs';
import Sound from 'react-native-sound';

const USE_NATIVE_WHISPER = false; // flip after building android-native/whisper-jni
const WHISPER_MODEL_ASSET = 'ggml-tiny.en.bin'; // must exist under android/app/src/main/assets/models/
const { JarvisWhisper } = NativeModules;

// The assistant's name is changeable by voice ("from today your name is
// Friday") and stored server-side. This starts at the default; App.tsx
// replaces it with whatever the server says (at startup, and instantly
// when a rename happens) via setWakeName() below.
let WAKE_PHRASES = ['hey jarvis', 'jarvis'];

export function setWakeName(name: string) {
  const clean = name.trim().toLowerCase();
  if (clean) WAKE_PHRASES = [`hey ${clean}`, clean];
}
const RECORDING_PATH = `${RNFS.CachesDirectoryPath}/jarvis_clip.m4a`;
// Kokoro-82M outputs WAV, not MP3 (Edge-TTS's format) — updated accordingly.
const TTS_PATH = `${RNFS.CachesDirectoryPath}/jarvis_reply.wav`;

const recorder = new AudioRecorderPlayer();

type SendCommandFn = (
  text: string,
  audioBase64: string | null,
  wakeFree?: boolean
) => Promise<{
  reply: string;
  audio_base64?: string;
  translation_mode_active?: boolean;
  lab_mode_active?: boolean;
  lab_mode_expires_in?: number;
  ignored?: boolean;
}>;

let listening = false;
let recording = false;
// Live translation mode: once the server confirms this is active, every
// recognized utterance gets sent straight through with no wake word
// needed — that's what makes a real back-and-forth conversation possible
// instead of having to say "Hey Jarvis" before every single sentence.
// Tracked purely from the server's own response, so it can never drift
// out of sync with what the server actually thinks the state is.
let inTranslationMode = false;

// Lab mode (hands-free work / study session): the server says "lab mode is on for N more seconds" in every answer. While that
// clock runs, any sentence of 2+ words is sent WITHOUT the wake word. The server still matches YOUR voice on each one and
// silently ignores everyone else (a visitor, a TV). Like translation mode it is tracked only from the server's answers.
let labUntil = 0;
const labActive = () => Date.now() < labUntil;
function noteServerModes(res: { translation_mode_active?: boolean; lab_mode_active?: boolean; lab_mode_expires_in?: number }) {
  inTranslationMode = !!res.translation_mode_active;
  labUntil = res.lab_mode_active ? Date.now() + (res.lab_mode_expires_in || 0) * 1000 : 0;
}

export async function requestVoicePermissions() {
  if (Platform.OS !== 'android') return;
  const perms = [PermissionsAndroid.PERMISSIONS.RECORD_AUDIO];
  // Android 13+ also needs permission to show the "Jarvis is listening"
  // notification that the always-on background service has to display.
  if (Number(Platform.Version) >= 33) perms.push(PermissionsAndroid.PERMISSIONS.POST_NOTIFICATIONS);
  await PermissionsAndroid.requestMultiple(perms);
}

export async function startWakeWordLoop(onCommand: SendCommandFn) {
  await requestVoicePermissions();

  if (USE_NATIVE_WHISPER) {
    return startNativeWhisperLoop(onCommand);
  }

  Voice.onSpeechResults = async (event) => {
    const rawTranscript = (event.value?.[0] || '').trim();
    if (!rawTranscript) return;

    let commandText: string;
    let wakeFree = false;
    if (inTranslationMode) {
      // Continuous conversation mode — no wake word, translate everything.
      commandText = rawTranscript;
    } else {
      const transcript = rawTranscript.toLowerCase();
      const matchedWake = WAKE_PHRASES.find((w) => transcript.startsWith(w));
      if (matchedWake) {
        commandText = rawTranscript.slice(matchedWake.length).trim();
      } else if (labActive() && transcript.split(/\s+/).length >= 2) {
        commandText = rawTranscript;   // lab mode: no wake word needed (the server checks it is really you)
        wakeFree = true;
      } else {
        // Not addressed to Jarvis — go back to listening.
        restartListening();
        return;
      }
    }

    const audioBase64 = await stopRecordingAndEncode();

    if (commandText) {
      const res = await onCommand(commandText, audioBase64, wakeFree);
      noteServerModes(res);
      if (!res.ignored && res.audio_base64) await playReply(res.audio_base64);
    }
    restartListening();
  };

  Voice.onSpeechStart = () => {
    startRecordingClip();
  };

  Voice.onSpeechError = () => {
    restartListening();
  };

  restartListening();
}

/**
 * Native path: continuously records short chunks via AudioRecorderPlayer,
 * feeds raw float samples into JarvisWhisper.transcribe(), and checks the
 * result for the wake phrase — same wake-word behavior, fully offline
 * transcription instead of Android's cloud-capable speech service. Only
 * reachable once android-native/whisper-jni/ has actually been built (see
 * that folder's README) and USE_NATIVE_WHISPER is flipped to true above.
 */
async function startNativeWhisperLoop(onCommand: SendCommandFn) {
  if (!JarvisWhisper) {
    console.warn('JarvisWhisper native module not found — build android-native/whisper-jni first.');
    return;
  }
  await JarvisWhisper.loadModel(WHISPER_MODEL_ASSET);

  const CHUNK_MS = 4000;
  while (true) {
    const clipPath = `${RNFS.CachesDirectoryPath}/jarvis_native_chunk.wav`;
    await recorder.startRecorder(clipPath);
    await new Promise((resolve) => setTimeout(resolve, CHUNK_MS));
    await recorder.stopRecorder();

    const audioBase64 = await RNFS.readFile(clipPath, 'base64');
    const samples = decodeWavPcm16ToFloatArray(audioBase64);
    const transcript: string = (await JarvisWhisper.transcribe(samples)).toLowerCase().trim();

    const matchedWake = WAKE_PHRASES.find((w) => transcript.startsWith(w));
    const labFree = !matchedWake && labActive() && transcript.split(/\s+/).length >= 2;   // lab mode: no wake word needed
    if (matchedWake || labFree) {
      const commandText = matchedWake ? transcript.slice(matchedWake.length).trim() : transcript;
      if (commandText) {
        const res = await onCommand(commandText, audioBase64, labFree);
        noteServerModes(res);
        if (!res.ignored && res.audio_base64) await playReply(res.audio_base64);
      }
    }
  }
}

/** Strips the 44-byte WAV header and converts 16-bit PCM to normalized floats for Whisper. */
function decodeWavPcm16ToFloatArray(base64Wav: string): number[] {
  const bytes = Buffer.from(base64Wav, 'base64');
  const pcm = bytes.subarray(44);
  const floats: number[] = new Array(Math.floor(pcm.length / 2));
  for (let i = 0; i < floats.length; i++) {
    const sample = pcm.readInt16LE(i * 2);
    floats[i] = sample / 32768;
  }
  return floats;
}

function restartListening() {
  if (listening) return;
  listening = true;
  Voice.start('en-US').finally(() => {
    listening = false;
  });
}

async function startRecordingClip() {
  if (recording) return;
  recording = true;
  try {
    await recorder.startRecorder(RECORDING_PATH);
  } catch {
    recording = false;
  }
}

async function stopRecordingAndEncode(): Promise<string | null> {
  if (!recording) return null;
  try {
    await recorder.stopRecorder();
    recording = false;
    const base64 = await RNFS.readFile(RECORDING_PATH, 'base64');
    return base64;
  } catch {
    recording = false;
    return null;
  }
}

export async function playReply(audioBase64: string) {
  try {
    await RNFS.writeFile(TTS_PATH, audioBase64, 'base64');
    const sound = new Sound(TTS_PATH, '', (error) => {
      if (!error) sound.play(() => sound.release());
    });
  } catch {
    // If playback fails, the text reply still made it back to the caller —
    // this only affects whether it's spoken aloud.
  }
}

export function stopWakeWordLoop() {
  Voice.destroy().then(Voice.removeAllListeners);
}
