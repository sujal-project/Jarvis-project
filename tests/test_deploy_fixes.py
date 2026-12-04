"""Regression tests for problems found in the pre-deployment review."""
import ast
import os
import types

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def _read(*parts):
    return open(os.path.join(ROOT, *parts), encoding="utf-8").read()


def test_server_can_start_without_a_terminal():
    # Inside Docker there is no terminal; Flask-SocketIO refuses to start without this flag.
    assert "allow_unsafe_werkzeug=True" in _read("cloud-server", "app.py")


def test_websocket_library_is_installed():
    assert "simple-websocket" in _read("cloud-server", "requirements.txt")


def test_wrong_database_does_not_stop_startup():
    import ledger
    old_url, old_conn = ledger.DATABASE_URL, ledger._conn
    try:
        ledger.DATABASE_URL = "postgresql://user:pass@nowhere/db"

        def boom():
            raise RuntimeError("cannot connect")
        ledger._conn = boom
        ledger.init_schema()          # must not raise
    finally:
        ledger.DATABASE_URL, ledger._conn = old_url, old_conn


def test_database_connection_has_a_timeout():
    assert "connect_timeout" in _read("cloud-server", "ledger.py")


def test_container_clock_matches_the_owner():
    for f in ("docker-compose.yml", "docker-compose.http.yml"):
        assert "TZ=${TIMEZONE" in _read("cloud-server", f), f
    assert "tzdata" in _read("cloud-server", "Dockerfile")


def test_models_survive_a_rebuild():
    for f in ("docker-compose.yml", "docker-compose.http.yml"):
        s = _read("cloud-server", f)
        assert "/root/.cache/huggingface" in s and "/app/pretrained_models" in s, f


def test_env_file_is_never_baked_into_the_image():
    assert ".env" in _read("cloud-server", ".dockerignore").split()


def test_laptop_agent_keeps_retrying_until_the_server_is_up():
    tree = ast.parse(_read("laptop-agent", "agent.py"))
    fn = next(n for n in tree.body if isinstance(n, ast.FunctionDef) and n.name == "_connect")
    calls = {"n": 0}

    class FakeSio:
        def connect(self, *a, **k):
            calls["n"] += 1
            if calls["n"] < 3:
                raise ConnectionError("server not up yet")

    ns = {"sio": FakeSio(), "BRAIN_URL": "x", "time": types.SimpleNamespace(sleep=lambda s: None),
          "device_auth": types.SimpleNamespace(headers=lambda: {}, socket_auth=lambda: {})}
    exec(compile(ast.Module([fn], []), "agent", "exec"), ns)
    ns["_connect"]()
    assert calls["n"] == 3


def test_proxy_build_command_creates_go_sum():
    assert "go mod tidy" in _read("deployment", "README.md")


def test_gitignore_protects_secrets_and_generated_files():
    lines = [l.strip() for l in _read(".gitignore").splitlines()]
    for must in (".env", "token.json", "google-credentials.json", "*.pem", ".venv/", "__pycache__/", "node_modules/",
                 "cloud-server/voice_samples/*"):
        assert must in lines, must
    assert "!.env.example" in lines          # the example file stays in the repo


def test_speech_libraries_are_pinned_to_versions_that_work_with_torch_231():
    req = _read("cloud-server", "requirements.txt").splitlines()
    for must in ("transformers==4.44.2", "huggingface_hub<1.0", "kokoro==0.9.4", "misaki[en,ja]==0.9.4", "torch==2.3.1"):
        assert must in req, must


def test_wake_listener_has_a_debug_switch():
    src = _read("laptop-agent", "wake_listener.py")
    assert 'WAKE_DEBUG = os.getenv("WAKE_DEBUG", "0") == "1"' in src
    assert "(debug) mic level" in src


def test_server_logs_every_voice_decision_with_its_score():
    src = _read("cloud-server", "app.py")
    assert "def _log_voice_check" in src and "voice check: role=" in src


def test_laptop_listener_plays_replies_with_the_windows_player():
    src = _read("laptop-agent", "wake_listener.py")
    assert "winsound.PlaySound(path, winsound.SND_FILENAME)" in src and "import sys" in src


def test_an_empty_web_search_is_never_answered_from_memory():
    src = _read("cloud-server", "web_search.py")
    assert '"none":' in src and "do not guess from memory" in src
    assert 'print(f"web search: status={status}' in src


def test_japanese_speech_has_its_dictionary():
    docker = _read("cloud-server", "Dockerfile")
    assert "python -m unidic download" in docker
    assert docker.index("pip install --no-cache-dir -r requirements.txt") < docker.index("python -m unidic download")
