"""In-memory only: which (label_a,label_b) a chat is about to confirm, and a lock so two swaps
can't run on the same label at once. Nothing here needs to survive a restart."""
from __future__ import annotations

PENDING: dict[int, tuple[str, str]] = {}   # chat_id -> (label_a, label_b) awaiting confirm
BUSY: set[str] = set()                     # labels currently part of a running swap


def lock(label_a: str, label_b: str) -> bool:
    if label_a in BUSY or label_b in BUSY:
        return False
    BUSY.add(label_a)
    BUSY.add(label_b)
    return True


def unlock(label_a: str, label_b: str) -> None:
    BUSY.discard(label_a)
    BUSY.discard(label_b)
