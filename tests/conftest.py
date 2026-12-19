"""Every test runs against the fake Instagram server (tests/fake_ig.py, HTTP/2 via hypercorn).
Nothing here touches the real Instagram or Telegram."""
import os
import socket
import subprocess
import sys
import tempfile
import time

import httpx
import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)


def _free_port() -> int:
    s = socket.socket()
    s.bind(("127.0.0.1", 0))
    p = s.getsockname()[1]
    s.close()
    return p


PORT = int(os.environ.setdefault("FAKE_IG_PORT", str(_free_port())))
TMP = os.environ.get("DATA_DIR") or tempfile.mkdtemp(prefix="swapbot_test_")
os.makedirs(TMP, exist_ok=True)
os.environ.update({
    "DATA_DIR": TMP,
    "IG_BASE_URL": f"http://127.0.0.1:{PORT}",
    "BOT_TOKEN": "123456:TEST_TOKEN_abcdefghijklmnopqrstuvwxyz",
    "ADMIN_IDS": "1000",
    "LOG_LEVEL": "WARNING",
    "USERNAME_POLL_TRIES": "4",
    "USERNAME_POLL_GAP": "0.05",
    "STEP_GAP": "0.02",
    "NETWORK_RETRIES": "2",
    "NETWORK_RETRY_GAP": "0.02",
    "RATE_LIMIT_RETRIES": "2",
    "RATE_LIMIT_GAP": "0.02",
    "SWAP_COOLDOWN_MIN": "0",  # most tests don't care about cooldown; a dedicated test overrides it
    "ACCOUNT_ATTEMPT_COOLDOWN_MIN": "0",  # ditto, for the per-account fetch_profile guard
})

_server = None if os.environ.get("_FAKE_IG_STARTED") else subprocess.Popen(
    [sys.executable, "-m", "hypercorn", "--bind", f"127.0.0.1:{PORT}", "tests.fake_ig:app"],
    cwd=ROOT, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
os.environ["_FAKE_IG_STARTED"] = "1"
for _ in range(100):
    try:
        httpx.get(f"http://127.0.0.1:{PORT}/__ctl", timeout=1)
        break
    except Exception:
        time.sleep(0.1)


def world(**kw):
    q = "&".join(f"{k}={v}" for k, v in kw.items())
    httpx.get(f"http://127.0.0.1:{PORT}/__ctl?{q}", timeout=5)


def ig_state() -> dict:
    return httpx.get(f"http://127.0.0.1:{PORT}/__state", timeout=5).json()


@pytest.fixture(autouse=True)
def reset_world():
    world(reset=1)
    yield


@pytest.fixture(autouse=True)
def fresh_stores(tmp_path, monkeypatch):
    """Each test gets its own sessions.json / swap_jobs.json so tests don't see each other's data."""
    import config
    monkeypatch.setattr(config, "SESSIONS_FILE", str(tmp_path / "ig_sessions.json"))
    monkeypatch.setattr(config, "JOBS_FILE", str(tmp_path / "swap_jobs.json"))
    monkeypatch.setattr(config, "ATTEMPTS_FILE", str(tmp_path / "ig_attempts.json"))
    import sessions as sessions_mod
    import jobs as jobs_mod
    import attempts as attempts_mod
    from store import JsonStore
    sessions_mod.STORE = JsonStore(config.SESSIONS_FILE, dict)
    jobs_mod.STORE = JsonStore(config.JOBS_FILE, dict)
    attempts_mod.STORE = JsonStore(config.ATTEMPTS_FILE, dict)
    yield


def pytest_sessionfinish(session, exitstatus):
    if _server:
        _server.terminate()
