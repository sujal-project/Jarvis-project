"""
Record your voice for enrollment THROUGH THE SAME PATH Jarvis listens with: this laptop's microphone, the same settings
and the same silence trimming. The first enrollment mixed phone and Sound Recorder clips, which sound different from what the
listener captures live, so your live voice scored 0.63 to 0.74 against a bar of 0.67 (right on the edge). Clips recorded here
match what the server will really hear, so live scores should be higher and steadier.

    python record_enrollment.py                 (12 sentences, saved in  C:\\Users\\<you>\\jarvis-voice-live)
    python record_enrollment.py --folder D:\\voice

Stop the listener (wake_listener.py) first, or two programs will fight over the microphone.
"""
import argparse
import os
import sys
import time
import wave

import numpy as np

import wake_logic

SAMPLE_RATE = 16000
RECORD_SECONDS = 6          # a window long enough for one sentence; the silence around you is trimmed off afterwards
MIN_LEVEL = 700             # int16 RMS of the trimmed clip: below this nothing (or only a whisper) was heard
NOISY_FLOOR = 350           # room noise above this lowers every score: warn the owner
MAX_TRIES = 3

# Mostly normal commands (long ones make a steadier voiceprint), plus a few SHORT ones, because short commands are exactly
# where the check was failing ("open chrome", "are you there?").
SENTENCES = [
    "Hey Jarvis, what's the weather like today?",
    "Jarvis, open Chrome on my laptop.",
    "Hey Jarvis, set a timer for five minutes.",
    "Jarvis, what time is it right now?",
    "Hey Jarvis, take a screenshot of my screen.",
    "Jarvis, turn the volume down a little.",
    "Hey Jarvis, search the web for the latest tech news.",
    "Jarvis, remind me tomorrow at two in the afternoon.",
    "Hey Jarvis, lock my laptop.",
    "Jarvis, how much battery does my laptop have?",
    "Jarvis, open Chrome.",
    "Hey Jarvis, are you there?",
]


def save_wav(path: str, audio: np.ndarray, sample_rate: int = SAMPLE_RATE) -> None:
    with wave.open(path, "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(sample_rate)
        wf.writeframes(np.asarray(audio, dtype=np.int16).tobytes())


def _rms(audio: np.ndarray) -> float:
    return float(np.sqrt(np.mean(audio.astype(np.float64) ** 2))) if audio.size else 0.0


def room_noise(audio: np.ndarray, sample_rate: int = SAMPLE_RATE) -> float:
    """Typical background level: the quietest fifth of the 30 ms pieces."""
    frame = int(sample_rate * 0.03)
    usable = audio.size // frame * frame
    if usable == 0:
        return 0.0
    rms = np.sqrt((audio[:usable].astype(np.float64).reshape(-1, frame) ** 2).mean(axis=1))
    return float(np.percentile(rms, 20))


def record_clips(record_fn, sentences, outdir, say=print, ask=input, pause=time.sleep):
    """Records one clip per sentence into outdir (live01.wav, live02.wav ...). Returns the list of saved paths.
    record_fn() -> int16 mono audio. Everything that touches the keyboard, screen or clock is passed in so this can be tested."""
    os.makedirs(outdir, exist_ok=True)
    saved = []
    for i, sentence in enumerate(sentences, 1):
        for attempt in range(1, MAX_TRIES + 1):
            ask(f'\n[{i}/{len(sentences)}] Press Enter, wait one second, then say:\n      "{sentence}"\n')
            pause(1.0)
            say("      ... recording ...")
            audio = record_fn()
            clip = wake_logic.trim_to_speech(audio, SAMPLE_RATE)
            seconds, level, noise = clip.size / SAMPLE_RATE, _rms(clip), room_noise(audio)
            if level < MIN_LEVEL:
                say(f"      I barely heard anything (level {int(level)}). Check the microphone and try again.")
                continue
            if seconds < 1.5:
                say("      That was too short. Say the whole sentence and try again.")
                continue
            if noise > NOISY_FLOOR:
                say(f"      Note: the room is noisy (background {int(noise)}). Quieter is better, but keeping this one.")
            path = os.path.join(outdir, f"live{i:02d}.wav")
            save_wav(path, clip)
            say(f"      saved {os.path.basename(path)}  ({seconds:.1f} s, level {int(level)})")
            saved.append(path)
            break
        else:
            say(f"      Skipping sentence {i} after {MAX_TRIES} tries.")
    return saved


def main():
    parser = argparse.ArgumentParser(description="Record voice-enrollment clips through the listener's own microphone path.")
    parser.add_argument("--folder", default=os.path.join(os.path.expanduser("~"), "jarvis-voice-live"))
    args = parser.parse_args()
    import sounddevice as sd

    def record():
        audio = sd.rec(int(RECORD_SECONDS * SAMPLE_RATE), samplerate=SAMPLE_RATE, channels=1, dtype="int16")
        sd.wait()
        return audio.flatten()

    print("Jarvis voice enrollment (live microphone)")
    print("Sit where you normally sit, speak in your normal voice and at your normal speed. Quiet room, nobody else talking.")
    print(f"Clips are saved in: {args.folder}\n(keep this folder OUT of OneDrive — it is your biometric key)")
    saved = record_clips(record, SENTENCES, args.folder)
    print(f"\nDone: {len(saved)} clips saved in {args.folder}")
    if len(saved) < 8:
        print("Fewer than 8 clips is a weak voiceprint. Run this again to redo the missing ones.")
    return 0 if len(saved) >= 3 else 1


if __name__ == "__main__":
    sys.exit(main())
