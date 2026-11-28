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
