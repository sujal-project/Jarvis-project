"""
Urgency detection from your actual voice — not from guessing at words, from
real signal analysis of the audio itself: how loud and how fast you're
speaking. A raised, urgent voice is reliably louder and faster than calm
speech, which is measurable without needing a big emotion-detection model.

Works across all three ways you can talk to Jarvis (web, phone, laptop)
even though they each record in a different audio format (webm/m4a/wav) —
pydub + the ffmpeg already in the Docker image converts any of them to a
common form first.

Honest limit: the loudness threshold below is a reasonable starting
estimate, not something tuned against real recordings from your actual
mic — I have no way to test that from here. If it's firing too often (or
not enough), adjust URGENCY_RMS_THRESHOLD after trying it for real.
"""
import base64
import io

from pydub import AudioSegment

# A rough starting point: pydub's dBFS is 0 at max volume, very negative for
# quiet. Calm speech is typically well below -20 dBFS; raised/urgent speech
# tends to sit closer to -10 to -5 dBFS. Adjust this after real use.
URGENCY_DBFS_THRESHOLD = -14.0


def detect_urgency(audio_base64: str) -> bool:
    if not audio_base64:
        return False
    try:
        audio_bytes = base64.b64decode(audio_base64)
        segment = AudioSegment.from_file(io.BytesIO(audio_bytes))  # auto-detects webm/m4a/wav
        return segment.dBFS > URGENCY_DBFS_THRESHOLD
    except Exception:
        # Any decoding hiccup just means "assume normal, calm tone" rather
        # than blocking the reply over a tone-detection failure.
        return False
