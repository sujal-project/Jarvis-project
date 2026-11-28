/**
 * Guided voice enrollment — the easy way to set up (or redo) your voiceprint.
 *
 * It shows 6 sentences one at a time, records each for 5 seconds with THIS phone's microphone (the same one your
 * commands are matched against later), uploads them to the brain in one request, and shows the result. Nothing to
 * convert, copy or run on the server. If you already have a voiceprint, you first record a short confirmation clip
 * (it must match your current voice) so that nobody else can replace your voice.
 *
 * Open it from the "Enroll my voice" button on the main screen, or say "Jarvis, enroll my voice".
 */
import React, { useEffect, useRef, useState } from 'react';
import { Modal, View, Text, TouchableOpacity, ScrollView } from 'react-native';
import AudioRecorderPlayer from 'react-native-audio-recorder-player';
import RNFS from 'react-native-fs';
import { requestVoicePermissions } from './VoicePipeline';
import { authHeaders, Creds } from './Device';

const RECORD_SECONDS = 5;
const CONFIRM_SENTENCE = "Jarvis, it's me. Please confirm my voice.";
const FALLBACK_PROMPTS = [
  "Jarvis, what's the weather like today?",
  'Hey Jarvis, open Chrome on my phone.',
  'Jarvis, set a reminder for tomorrow morning.',
  "Hey Jarvis, what's on my schedule this week?",
  'Jarvis, turn on the bedroom light.',
  "Hey Jarvis, let me know what's new in technology.",
];

type Props = { visible: boolean; onClose: () => void; brainUrl: string; creds: Creds };
type Stage = 'loading' | 'intro' | 'recording' | 'uploading' | 'done' | 'error';

export default function EnrollVoice({ visible, onClose, brainUrl, creds }: Props) {
  const recorder = useRef(new AudioRecorderPlayer()).current;
  const [stage, setStage] = useState<Stage>('loading');
  const [prompts, setPrompts] = useState<string[]>(FALLBACK_PROMPTS);
  const [alreadyEnrolled, setAlreadyEnrolled] = useState(false);
  const [step, setStep] = useState(0);              // 0 = confirmation clip (only if already enrolled), then 1..N sentences
  const [secondsLeft, setSecondsLeft] = useState(0);
  const [isRecording, setIsRecording] = useState(false);
  const [message, setMessage] = useState('');
  const clips = useRef<string[]>([]);
  const confirmClip = useRef<string | null>(null);

  const headers = authHeaders(creds, { 'Content-Type': 'application/json' });

  // Each time the screen opens: reset, ask the server what is already enrolled and which sentences to read.
  useEffect(() => {
    if (!visible) return;
    clips.current = [];
    confirmClip.current = null;
    setStep(0); setMessage(''); setStage('loading'); setIsRecording(false);
    (async () => {
      try {
        const st = await (await fetch(`${brainUrl}/enroll/status`, { headers })).json();
        setAlreadyEnrolled(!!st.enrolled);
        const pr = await (await fetch(`${brainUrl}/enroll/prompts`, { headers })).json();
        if (Array.isArray(pr.prompts) && pr.prompts.length >= 3) setPrompts(pr.prompts);
        setStage('intro');
      } catch (e) {
        setMessage("Couldn't reach the Jarvis server. Check your connection and try again.");
        setStage('error');
      }
    })();
  }, [visible]);

  // The sentence to read at the current step.
  const total = prompts.length;
  const currentSentence = alreadyEnrolled && step === 0 ? CONFIRM_SENTENCE : prompts[(alreadyEnrolled ? step - 1 : step)] ?? '';
  const firstStep = alreadyEnrolled ? 0 : 1;
  const lastStep = total;
  const shownNumber = alreadyEnrolled && step === 0 ? 0 : step;

  async function recordOne(): Promise<string> {
    const path = `${RNFS.CachesDirectoryPath}/enroll_${Date.now()}.m4a`;
    setIsRecording(true);
    await recorder.startRecorder(path);
    for (let s = RECORD_SECONDS; s > 0; s--) {
      setSecondsLeft(s);
      await new Promise((r) => setTimeout(r, 1000));
    }
    await recorder.stopRecorder();
    setIsRecording(false); setSecondsLeft(0);
    const b64 = await RNFS.readFile(path, 'base64');
    RNFS.unlink(path).catch(() => {});
    return b64;
  }

  async function start() {
    await requestVoicePermissions();
    setStep(firstStep);
    setStage('recording');
  }

  async function onRecordPress() {
    if (isRecording) return;
    try {
      const b64 = await recordOne();
      if (alreadyEnrolled && step === 0) confirmClip.current = b64; else clips.current.push(b64);
      if (step >= lastStep) { await upload(); } else { setStep(step + 1); }
    } catch (e) {
      setIsRecording(false);
      setMessage("Couldn't record. Check that Jarvis may use the microphone, then try again.");
      setStage('error');
    }
  }

  async function upload() {
    setStage('uploading');
    try {
      const res = await fetch(`${brainUrl}/enroll/owner`, {
        method: 'POST', headers,
        body: JSON.stringify({ clips: clips.current, confirm_clip: confirmClip.current }),
      });
      const body = await res.json();
      if (body.ok) {
        setMessage(`Done. Your voice is enrolled from ${body.samples} sentences.\n` +
          `Match strictness: ${body.threshold}  (your own recordings matched each other at ${body.worst} at worst).\n` +
          (body.encrypted ? 'Your voiceprint is stored encrypted.' : 'Tip: set VOICE_DATA_KEY on the server to store it encrypted.'));
        setStage('done');
      } else {
        setMessage(body.reply || 'The server refused the recordings.');
        setStage('error');
      }
    } catch (e) {
      setMessage("Couldn't reach the Jarvis server to upload the recordings.");
      setStage('error');
    }
  }

  const bigBtn = { padding: 16, borderRadius: 10, backgroundColor: '#1F3864', alignItems: 'center' as const, marginTop: 16 };
  const bigTxt = { color: 'white', fontSize: 18, fontWeight: 'bold' as const };

  return (
    <Modal visible={visible} animationType="slide" onRequestClose={onClose}>
      <ScrollView contentContainerStyle={{ flexGrow: 1, padding: 20, backgroundColor: 'white', justifyContent: 'center' }}>
        <Text style={{ fontSize: 22, fontWeight: 'bold', marginBottom: 12 }}>Enroll my voice</Text>

        {stage === 'loading' && <Text>Checking with Jarvis…</Text>}

        {stage === 'intro' && (
          <View>
            <Text style={{ fontSize: 16, lineHeight: 24 }}>
              {alreadyEnrolled
                ? 'You already have a voiceprint. To replace it, you first say one confirmation sentence (it must match your current voice), then read 6 sentences.'
                : `You'll read ${total} short sentences aloud, one at a time. Each is recorded for ${RECORD_SECONDS} seconds.`}
              {'\n\n'}Tips: a quiet room, hold the phone the way you normally do, speak naturally, and read all of it — including "Jarvis".
            </Text>
            <TouchableOpacity onPress={start} style={bigBtn}><Text style={bigTxt}>Start</Text></TouchableOpacity>
          </View>
        )}

        {stage === 'recording' && (
          <View>
            <Text style={{ color: '#666' }}>
              {alreadyEnrolled && step === 0 ? 'Confirmation' : `Sentence ${shownNumber} of ${total}`}
            </Text>
            <Text style={{ fontSize: 24, fontWeight: 'bold', marginVertical: 18, lineHeight: 32 }}>“{currentSentence}”</Text>
            <TouchableOpacity onPress={onRecordPress} disabled={isRecording} style={[bigBtn, isRecording && { backgroundColor: '#B00020' }]}>
              <Text style={bigTxt}>{isRecording ? `Recording… ${secondsLeft}` : 'Tap, then read the sentence'}</Text>
            </TouchableOpacity>
          </View>
        )}

        {stage === 'uploading' && <Text style={{ fontSize: 16 }}>Sending your recordings and building your voiceprint… this can take a little while the first time.</Text>}

        {(stage === 'done' || stage === 'error') && (
          <View>
            <Text style={{ fontSize: 16, lineHeight: 24, color: stage === 'error' ? '#B00020' : 'black' }}>{message}</Text>
            {stage === 'error' && (
              <TouchableOpacity onPress={() => { clips.current = []; confirmClip.current = null; setStep(0); setMessage(''); setStage('intro'); }} style={bigBtn}>
                <Text style={bigTxt}>Try again</Text>
              </TouchableOpacity>
            )}
          </View>
        )}

        <TouchableOpacity onPress={onClose} disabled={isRecording} style={{ padding: 16, alignItems: 'center', marginTop: 12 }}>
          <Text style={{ color: 'blue', fontSize: 16 }}>{stage === 'done' ? 'Close' : 'Cancel'}</Text>
        </TouchableOpacity>
      </ScrollView>
    </Modal>
  );
}
