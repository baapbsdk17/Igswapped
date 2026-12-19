"""Stored Instagram sessions: {label: {"cookies": {...}, "username": "...", "added_by": uid, "added_at": iso}}"""
from __future__ import annotations

import config
from store import JsonStore
from timeutil import now_ist, now_iso, parse_iso

STORE = JsonStore(config.SESSIONS_FILE, dict)


def all_labels() -> list[str]:
    return sorted(STORE.data.keys())


def get(label: str) -> dict | None:
    return STORE.data.get(label)


def put(label: str, cookies: dict[str, str], username: str, added_by: int) -> None:
    STORE.data[label] = {"cookies": cookies, "username": username, "added_by": added_by, "added_at": now_iso()}
    STORE.save()


def remove(label: str) -> bool:
    if label not in STORE.data:
        return False
    del STORE.data[label]
    STORE.save()
    return True


def set_username(label: str, username: str) -> None:
    if label in STORE.data:
        STORE.data[label]["username"] = username
        STORE.mark()


def mark_swapped(label: str) -> None:
    """Stamps the moment a swap actually touched this label's account, for the cooldown check."""
    if label in STORE.data:
        STORE.data[label]["last_swap_at"] = now_iso()
        STORE.mark()


def cooldown_left(label: str) -> float:
    """Seconds left before another swap should touch this label. 0 if none, unknown, or disabled."""
    if config.SWAP_COOLDOWN_MIN <= 0:
        return 0.0
    rec = STORE.data.get(label)
    last = parse_iso(rec.get("last_swap_at")) if rec else None
    if last is None:
        return 0.0
    elapsed = (now_ist() - last).total_seconds()
    remaining = config.SWAP_COOLDOWN_MIN * 60 - elapsed
    return max(0.0, remaining)
