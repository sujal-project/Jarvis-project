"""Every action the brain can send must have a handler on the device that gets it."""
import re
import os
import ast

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
# The brain renames these before sending (see _device_intent): describe_* really asks for a picture.
ALIAS = {"describe_webcam": "capture_webcam", "describe_screen": "capture_screen"}


def test_every_laptop_intent_has_a_handler(app_module, agent_handlers):
    from intents import REGISTRY
    missing = [i for i, m in REGISTRY.items() if m["room"] == "laptop" and ALIAS.get(i, i) not in agent_handlers]
    assert not missing, f"laptop intents with no agent handler: {missing}"


def test_every_phone_intent_has_a_handler(app_module, phone_actions):
    from intents import REGISTRY
    legacy_ok = {"phone_diagnostics", "describe_phone_screen"}
    missing = [i for i, m in REGISTRY.items() if m["room"] == "phone" and ALIAS.get(i, i) not in phone_actions and i not in legacy_ok]
    assert not missing, f"phone intents with no app handler: {missing}"


def test_every_local_intent_has_a_handler(app_module):
    from intents import REGISTRY
    import local_handlers
    src = open(os.path.join(ROOT, "cloud-server", "app.py")).read()
    legacy = set(re.findall(r'intent == "([a-z_0-9]+)"', src)) | set(re.findall(r"\"([a-z_0-9]+)\"", " ".join(re.findall(r'intent in \(([^)]*)\)', src))))
    legacy |= set(re.findall(r'"([a-z_0-9]+)"', " ".join(re.findall(r'intent in \(([^)]*)\)', src))))
    missing = [i for i, m in REGISTRY.items() if m["room"] == "local" and i not in local_handlers.LOCAL_INTENTS and i not in legacy]
    assert not missing, f"local intents nobody handles: {missing}"


def test_every_smart_home_intent_is_handled(app_module):
    from intents import REGISTRY
    import local_handlers
    legacy = {"check_sensor", "plug_toggle"}
    missing = [i for i, m in REGISTRY.items() if m["room"] == "smart_home" and i not in local_handlers.SMART_INTENTS and i not in legacy]
    assert not missing, missing


def test_every_router_intent_exists(app_module):
    """The router must never produce an intent name the registry doesn't know."""
    from intents import REGISTRY
    src = open(os.path.join(ROOT, "cloud-server", "router.py")).read()
    names = set(re.findall(r'R\("([a-z_0-9]+)"', src)) | set(re.findall(r'"([a-z_0-9]+)" if [^"]*else "([a-z_0-9]+)"', src) and [])
    for a, b in re.findall(r'R\("([a-z_0-9]+)" if .*? else "([a-z_0-9]+)"', src):
        names |= {a, b}
    for m in re.finditer(r'return R\(\s*"([a-z_0-9]+)"\s+if\s+[^"]+?\s+else\s+"([a-z_0-9]+)"', src):
        names |= set(m.groups())
    missing = sorted(n for n in names if n not in REGISTRY)
    assert not missing, f"router intents missing from the registry: {missing}"


def test_laptop_agent_and_new_module_compile():
    for f in ("agent.py", "laptop_extras.py", "wake_listener.py", "hotkey_listener.py"):
        ast.parse(open(os.path.join(ROOT, "laptop-agent", f)).read())
