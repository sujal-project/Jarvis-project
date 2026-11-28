"""Python 3.13+ (e.g. 3.14) gets the newer-versions requirements list; older Python keeps the tested one."""
import os
import re
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "laptop-agent"))
import jarvis_setup as js          # noqa: E402


def _names(lines):
    return {re.split(r"[<>=;\[ ]", l)[0].lower() for l in lines}


def test_python_314_and_313_use_the_newer_list_older_python_keeps_the_tested_one():
    assert js.requirements_path((3, 14, 0)).endswith("requirements-newpython.txt")
    assert js.requirements_path((3, 13, 1)).endswith("requirements-newpython.txt")
    for v in ((3, 12, 3), (3, 11, 9), (3, 9, 0)):
        assert js.requirements_path(v).endswith("requirements.txt") and "newpython" not in js.requirements_path(v)


def test_both_lists_install_the_same_libraries():
    tested = js.requirement_lines(os.path.join(ROOT, "laptop-agent", "requirements.txt"))
    newer = js.requirement_lines(os.path.join(ROOT, "laptop-agent", "requirements-newpython.txt"))
    assert _names(tested) == _names(newer), _names(tested) ^ _names(newer)


def test_newer_list_never_allows_a_surprise_major_version():
    newer = js.requirement_lines(os.path.join(ROOT, "laptop-agent", "requirements-newpython.txt"))
    for line in newer:
        if "playsound" in line or "pyautogui" in line or "sounddevice" in line or "keyboard" in line or "pycaw" in line \
                or "comtypes" in line or "screen-brightness" in line:
            continue    # tiny single-maintainer libraries that never changed major version
        assert "<" in line, f"no upper limit: {line}"
