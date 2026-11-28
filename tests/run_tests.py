"""
Runs the tests with real pytest if it is installed, otherwise with a tiny
built-in runner (same test files, same fixtures). Usage:  python tests/run_tests.py
"""
import os
import sys
import types
import inspect
import importlib
import traceback

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

try:
    import pytest  # noqa: F401
    sys.exit(pytest.main([HERE, "-q"]))
except ImportError:
    pass

# ---- minimal stand-in for pytest.fixture -------------------------------------
shim = types.ModuleType("pytest")
_fixtures = {}


def fixture(*dargs, **dkw):
    def wrap(fn):
        _fixtures[fn.__name__] = fn
        return fn
    return wrap(dargs[0]) if dargs and callable(dargs[0]) else wrap


shim.fixture = fixture
shim.mark = types.SimpleNamespace(parametrize=lambda *a, **k: (lambda f: f))
sys.modules["pytest"] = shim
importlib.import_module("conftest")

cache = {}


def resolve(name):
    if name not in cache:
        fn = _fixtures[name]
        cache[name] = fn(*[resolve(p) for p in inspect.signature(fn).parameters])
    return cache[name]


passed = failed = 0
for fname in sorted(os.listdir(HERE)):
    if not (fname.startswith("test_") and fname.endswith(".py")):
        continue
    mod = importlib.import_module(fname[:-3])
    for name, fn in sorted(vars(mod).items()):
        if name.startswith("test_") and callable(fn):
            try:
                fn(*[resolve(p) for p in inspect.signature(fn).parameters])
                passed += 1
                print(f"PASS  {fname}::{name}")
            except Exception:  # noqa: BLE001
                failed += 1
                print(f"FAIL  {fname}::{name}")
                traceback.print_exc(limit=4)
print(f"\n{passed} passed, {failed} failed")
sys.exit(1 if failed else 0)
