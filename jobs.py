"""History of swap attempts — purely an audit log (who, when, before/after, each step's result)."""
from __future__ import annotations

import uuid

import config
from store import JsonStore
from timeutil import now_iso

STORE = JsonStore(config.JOBS_FILE, dict)


def new_job(label_a: str, label_b: str, uid: int) -> str:
    jid = uuid.uuid4().hex[:8]
    STORE.data[jid] = {"id": jid, "label_a": label_a, "label_b": label_b, "started_by": uid,
                       "started_at": now_iso(), "status": "running", "steps": []}
    STORE.save()
    return jid


def log_step(jid: str, text: str, ok: bool | None = None) -> None:
    rec = STORE.data.get(jid)
    if rec is None:
        return
    rec["steps"].append({"t": now_iso(), "text": text, "ok": ok})
    STORE.mark()


def finish(jid: str, status: str) -> None:
    rec = STORE.data.get(jid)
    if rec is None:
        return
    rec["status"] = status
    rec["ended_at"] = now_iso()
    STORE.save()


def get(jid: str) -> dict | None:
    return STORE.data.get(jid)


def list_by_status(status: str) -> list[dict]:
    return [r for r in STORE.data.values() if r.get("status") == status]
