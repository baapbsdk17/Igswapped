"""
A local, best-effort guess at whether an account is still "cooling down" from Instagram's side —
NOT something Instagram tells this bot. Testing showed the same account get HTTP 429 on the exact
same endpoint from three completely different networks in a row (a cloud host, this project's own
sandbox, and a phone's own mobile connection) — which points at Instagram throttling by account/
session, not by network. A different IP, a proxy, a tunnel: none of that is in this bot's control
and none of it fixed that. What IS in this bot's control is not making an existing throttle worse
by retrying the same account too soon — every /sessadd, /diag and /swap preview hits the same
endpoint, so each one spends from the same budget whether it succeeds or fails.

Keyed by ds_user_id, not by label, since the same account can be re-added under a different label
(or on a different device entirely) and it's still the same account as far as Instagram is
concerned.
"""
from __future__ import annotations

import config
from store import JsonStore
from timeutil import now_ist, now_iso, parse_iso

STORE = JsonStore(config.ATTEMPTS_FILE, dict)


def note_attempt(uid: str) -> None:
    STORE.data[uid] = now_iso()
    STORE.save()


def seconds_since_last_attempt(uid: str) -> float | None:
    """None if this account has never been attempted (or the record is unreadable) — meaning
    there's nothing to wait for."""
    last = parse_iso(STORE.data.get(uid))
    if last is None:
        return None
    return (now_ist() - last).total_seconds()
