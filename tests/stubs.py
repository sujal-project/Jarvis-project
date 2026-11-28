"""
Lets the cloud server be imported on a machine without the heavy libraries
(torch, chromadb, Flask-SocketIO, Google APIs, a database...). Any missing
third-party module is replaced by a permissive stand-in, so tests can exercise
the project's own routing and handler code. NOT used in production.
"""
import sys
import types
from unittest.mock import MagicMock

PROJECT_MODULES = set()


class _Stub(types.ModuleType):
    def __init__(self, name):
        super().__init__(name)
        self.__path__ = []
        self._mock = MagicMock(name=name)

    def __getattr__(self, item):
        if item.startswith("__"):
            raise AttributeError(item)
        return getattr(self._mock, item)


def install(project_dir, extra_real_stub=()):
    import os
    for f in os.listdir(project_dir):
        if f.endswith(".py"):
            PROJECT_MODULES.add(f[:-3])
    sys.path.insert(0, project_dir)

    STUB = {"apscheduler", "chromadb", "cryptography", "docx", "faster_whisper", "fpdf", "google", "google_auth_oauthlib",
            "googleapiclient", "kokoro", "openpyxl", "psycopg2", "pydub", "pypdf", "soundfile", "speechbrain", "torch", "torchaudio",
            "dotenv"} | set(extra_real_stub)

    class Finder:
        def find_spec(self, name, path=None, target=None):
            top = name.split(".")[0]
            if top in STUB and top not in PROJECT_MODULES:
                from importlib.machinery import ModuleSpec
                return ModuleSpec(name, self, is_package=True)
            return None

        def create_module(self, spec):
            return _Stub(spec.name)

        def exec_module(self, module):
            pass
    sys.meta_path.insert(0, Finder())

    # SocketIO needs a decorator-friendly fake
    fs = types.ModuleType("flask_socketio")

    class SocketIO:
        def __init__(self, app=None, **kw):
            self.server = MagicMock()
            self.emitted = []

        def on(self, *a, **k):
            return lambda f: f

        def emit(self, event, data=None, **kw):
            self.emitted.append((event, data, kw))

        def run(self, *a, **k):
            pass
    fs.SocketIO = SocketIO
    fs.emit = lambda *a, **k: None
    fs.join_room = lambda *a, **k: None
    sys.modules["flask_socketio"] = fs
