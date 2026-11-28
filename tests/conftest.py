import os
import sys
import json
import re
import types
import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "tests"))
import tempfile
# Tests must never touch real Jarvis settings / memory files: point them at a throwaway folder.
os.environ["CHROMA_PERSIST_DIR"] = tempfile.mkdtemp(prefix="jarvis_test_")
os.environ.setdefault("BRAIN_SHARED_SECRET", "test-secret")
os.environ.setdefault("GROQ_API_KEY", "test-key")
import stubs  # noqa: E402

stubs.install(os.path.join(ROOT, "cloud-server"))

# The command-simulation tests replace groq_client's functions with fakes; keep the real ones for tests that need them.
import groq_client as _groq  # noqa: E402
_REAL_GROQ = types.SimpleNamespace(classify_intent=_groq.classify_intent, needs_web_search=_groq.needs_web_search,
                                   _post=_groq._post)


@pytest.fixture(scope="session")
def real_groq():
    return _REAL_GROQ


@pytest.fixture(scope="session")
def app_module():
    import importlib
    app = importlib.import_module("app")
    if not hasattr(app, "_real_call_device"):          # many tests replace app.call_device with a stub; keep the real one for the tests that need it
        app._real_call_device = app.call_device
    return app


@pytest.fixture(scope="session")
def agent_handlers():
    """Action names the laptop agent can actually run (old handlers + new module)."""
    src = open(os.path.join(ROOT, "laptop-agent", "agent.py")).read()
    names = set(re.findall(r'^\s*"([a-z_]+)":\s*h_', src, re.M))
    sys.path.insert(0, os.path.join(ROOT, "laptop-agent"))
    import laptop_extras
    ctx = types.SimpleNamespace(result=lambda *a, **k: None, sio=None, PROJECT_DIR="/tmp", DOWNLOADS_DIR="/tmp", BRAIN_URL="", SECRET="")
    names |= set(laptop_extras.build(ctx).keys())
    return names


@pytest.fixture(scope="session")
def phone_actions():
    out = set()
    for f in ("App.tsx", "PhoneExtras.ts"):
        out |= set(re.findall(r"case '([a-z_]+)'", open(os.path.join(ROOT, "mobile-app", "src", f)).read()))
    return out


@pytest.fixture(scope="session")
def commands():
    """All 367 commands from the PDF inventory, cleaned of their explanatory notes."""
    data = json.load(open(os.path.join(ROOT, "tests", "commands.json")))
    return [dict(c, clean=re.sub(r"\s*\(.*$", "", c["text"]).strip().strip('"')) for c in data]
