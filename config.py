"""
Settings for the swap bot.

Secrets come from environment variables (Render → Environment) or a local `.env` file.
Only BOT_TOKEN and ADMIN_IDS are required.
"""
from __future__ import annotations

import os

BASE_DIR = os.path.dirname(os.path.abspath(__file__))


def _load_dotenv(path: str) -> None:
    try:
        with open(path, "r", encoding="utf-8-sig") as f:
            for raw in f:
                line = raw.strip()
                if not line or line.startswith("#") or "=" not in line:
                    continue
                key, _, val = line.partition("=")
                key, val = key.strip(), val.strip()
                if len(val) >= 2 and val[0] == val[-1] and val[0] in "\"'":
                    val = val[1:-1]
                os.environ.setdefault(key, val)
    except FileNotFoundError:
        pass


_load_dotenv(os.path.join(BASE_DIR, ".env"))


def _float(name: str, default: float) -> float:
    try:
        return float(str(os.getenv(name, default)).strip())
    except ValueError:
        return default


def _int(name: str, default: int) -> int:
    try:
        return int(str(os.getenv(name, default)).strip())
    except ValueError:
        return default


# ── Telegram ────────────────────────────────────────────────────────────────
# Hardcoded on purpose — this is a throwaway/single-use deployment, not something reused or
# shared as a template. Put the real token in before deploying.
BOT_TOKEN = "9145591364:AAHCRdSK02VrHMnhy7F04yYBqiYANRKriMA"
ADMIN_IDS: set[int] = {19425770, 8189930588}
LOG_LEVEL = os.getenv("LOG_LEVEL", "WARNING").upper()

# ── Files ───────────────────────────────────────────────────────────────────
# On Render, attach a Disk and set DATA_DIR to its mount path (e.g. /data) so sessions/jobs
# survive redeploys. Without one, data lives next to the code (lost on redeploy).
DATA_DIR = os.path.abspath(os.getenv("DATA_DIR") or BASE_DIR)
os.makedirs(DATA_DIR, exist_ok=True)


def data_path(name: str) -> str:
    return os.path.join(DATA_DIR, name)


SESSIONS_FILE = data_path("ig_sessions.json")
JOBS_FILE = data_path("swap_jobs.json")
ATTEMPTS_FILE = data_path("ig_attempts.json")

# ── Instagram ───────────────────────────────────────────────────────────────
IG_BASE_URL = os.getenv("IG_BASE_URL", "https://www.instagram.com").rstrip("/")  # tests point this at a fake server

# Optional: route every Instagram request through one proxy, e.g. "http://user:pass@host:port"
# or "socks5://host:port" (socks needs `pip install httpx[socks]`). Unset (default) = connect
# directly. Testing found Instagram's 429s on this endpoint are tied to the account/session, not
# the network making the call (the same account got 429'd from three different networks in a
# row) — so this is for routing through a specific proxy for some other reason, not a 429 fix.
PROXY_URL = os.getenv("PROXY_URL", "").strip() or None

# Self-protection, not an Instagram-side guarantee: refuses to call fetch_profile again for the
# same account (by ds_user_id) within this many minutes of the last attempt, successful or not.
# Exists because repeating a call that just got 429'd only adds to whatever limit caused it. 0
# disables it.
ACCOUNT_ATTEMPT_COOLDOWN_MIN = _float("ACCOUNT_ATTEMPT_COOLDOWN_MIN", 5.0)
IG_APP_ID = os.getenv("IG_APP_ID", "936619743392459").strip()
REQUEST_TIMEOUT = _float("IG_TIMEOUT", 20.0)
USERNAME_POLL_TRIES = _int("USERNAME_POLL_TRIES", 6)       # retries while waiting for a freed name to clear
USERNAME_POLL_GAP = _float("USERNAME_POLL_GAP", 3.0)       # seconds between retries
STEP_GAP = _float("STEP_GAP", 2.0)                         # seconds between the three change calls
NETWORK_RETRIES = _int("NETWORK_RETRIES", 2)               # extra tries on a dropped connection/timeout
NETWORK_RETRY_GAP = _float("NETWORK_RETRY_GAP", 1.5)        # seconds, multiplied by attempt number
RATE_LIMIT_RETRIES = _int("RATE_LIMIT_RETRIES", 2)         # extra tries on a 429 from Instagram
RATE_LIMIT_GAP = _float("RATE_LIMIT_GAP", 5.0)             # seconds, multiplied by attempt number (or Retry-After)

# ── Safety ──────────────────────────────────────────────────────────────────
# Minimum gap between two swaps that touch the same label — Instagram can flag an account for
# changing its username back-to-back. 0 disables the cooldown.
SWAP_COOLDOWN_MIN = _float("SWAP_COOLDOWN_MIN", 10.0)
