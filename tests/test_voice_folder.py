"""Enrolling from a folder of recordings on the server (drop files in ./voice_samples, restart)."""
import json
import os
import tempfile

import numpy as np

import voice_auth

RNG = np.random.default_rng(11)
BASE = RNG.normal(size=64)


def _fresh(files=6, noise=0.05, extra=True, same_voice=True):
    """A temp 'voice_samples' folder with fake recordings, and a fresh empty voiceprint location (stubs stand in for SpeechBrain)."""
    root = tempfile.mkdtemp()
    folder = os.path.join(root, "voice_samples")
    os.makedirs(folder)
    voice_auth.OWNER_PATH = os.path.join(root, "owner_voice.json")
    voice_auth.SAMPLES_DIR = folder
    voice_auth.embed = lambda p: np.array(json.load(open(p))["vec"])
    voice_auth.audio_seconds = lambda p: float(json.load(open(p))["secs"])
    for i in range(files):
        vec = BASE + RNG.normal(scale=noise, size=64) if same_voice else RNG.normal(size=64)
        json.dump({"vec": list(map(float, vec)), "secs": 3.5}, open(os.path.join(folder, f"clip{i + 1}.wav"), "w"))
    if extra:
        open(os.path.join(folder, "README.txt"), "w").write("not audio")
        open(os.path.join(folder, "notes.pdf"), "w").write("not audio")
    os.environ.pop("ENROLL_DELETE_AFTER", None)
    return folder


def test_startup_enrolls_from_the_folder_when_there_is_no_voiceprint(app_module):
    folder = _fresh(6)
    assert voice_auth.owner_status() is None
    note = voice_auth.auto_enroll_if_needed()
    assert note and "enrolled from 6 recordings" in note, note
    st = voice_auth.owner_status()
    assert st["samples"] == 6 and 0.50 <= st["threshold"] <= 0.75
    assert len(os.listdir(folder)) == 8                    # recordings are kept unless you ask for deletion


def test_recordings_can_be_deleted_after_enrolling(app_module):
    folder = _fresh(6)
    os.environ["ENROLL_DELETE_AFTER"] = "1"
    try:
        assert "enrolled" in voice_auth.auto_enroll_if_needed()
    finally:
        os.environ.pop("ENROLL_DELETE_AFTER", None)
    assert sorted(os.listdir(folder)) == ["README.txt", "notes.pdf"]       # only the audio went; other files are untouched


def test_too_few_recordings_enroll_nothing_and_say_why(app_module):
    folder = _fresh(2)
    note = voice_auth.auto_enroll_if_needed()
    assert note and "need at least 3" in note and voice_auth.owner_status() is None
    assert len(voice_auth.sample_files(folder)) == 2


def test_inconsistent_recordings_enroll_nothing(app_module):
    _fresh(6, same_voice=False)
    note = voice_auth.auto_enroll_if_needed()
    assert note and "did not work" in note and "consistent" in note and voice_auth.owner_status() is None


def test_startup_never_overwrites_an_existing_voiceprint(app_module):
    _fresh(6)
    assert "enrolled" in voice_auth.auto_enroll_if_needed()
    first = voice_auth.owner_status()["enrolled_at"]
    for i in range(6):                                                     # a stranger's files appear in the folder later
        json.dump({"vec": list(map(float, RNG.normal(size=64))), "secs": 3.0}, open(os.path.join(voice_auth.SAMPLES_DIR, f"x{i}.wav"), "w"))
    assert voice_auth.auto_enroll_if_needed() is None
    assert voice_auth.owner_status()["enrolled_at"] == first


def test_no_folder_or_empty_folder_is_silent(app_module):
    _fresh(0)
    assert voice_auth.auto_enroll_if_needed() is None
    voice_auth.SAMPLES_DIR = os.path.join(tempfile.mkdtemp(), "does-not-exist")
    assert voice_auth.auto_enroll_if_needed() is None


def test_explicit_command_replaces_an_existing_voiceprint(app_module):
    _fresh(6)
    voice_auth.auto_enroll_if_needed()
    voice_auth.enroll_from_folder()                                         # `python voice_auth.py enroll-folder` (needs server access)
    assert voice_auth.owner_status()["samples"] == 6


def test_the_recordings_folder_is_kept_out_of_git_and_the_image(app_module):
    import conftest
    root = conftest.ROOT
    assert "cloud-server/voice_samples/*" in open(os.path.join(root, ".gitignore")).read()
    assert "voice_samples" in open(os.path.join(root, "cloud-server", ".dockerignore")).read()
    assert "./voice_samples:/data/voice_samples" in open(os.path.join(root, "cloud-server", "docker-compose.yml")).read()
    assert os.listdir(os.path.join(root, "cloud-server", "voice_samples")) == ["README.txt"]      # nothing but the instructions ships
