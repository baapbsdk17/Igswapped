"""India time (IST, UTC+05:30) everywhere. Datetimes are NAIVE IST, same as the old saved ISO strings."""
from __future__ import annotations

import os
import time
from datetime import datetime, timedelta, timezone

IST = timezone(timedelta(hours=5, minutes=30))

try:                                    # Linux / macOS: whole process on IST too
    os.environ["TZ"] = "Asia/Kolkata"
    time.tzset()
except Exception:                       # Windows has no tzset — now_ist() covers it
    pass


def now_ist() -> datetime:
    return datetime.now(IST).replace(tzinfo=None)


def now_iso() -> str:
    return now_ist().isoformat()


def ist_from_ts(ts: float) -> datetime:
    return datetime.fromtimestamp(ts, IST).replace(tzinfo=None)


def ist_str(ts: float | None = None) -> str:
    """'27 Nov 2026, 04:52 PM IST'"""
    d = ist_from_ts(ts) if ts is not None else now_ist()
    return d.strftime("%d %b %Y, %I:%M %p") + " IST"


def parse_iso(s: str | None) -> datetime | None:
    if not s:
        return None
    try:
        d = datetime.fromisoformat(s)
    except (TypeError, ValueError):
        return None
    if d.tzinfo is not None:
        d = d.astimezone(IST).replace(tzinfo=None)
    return d


def fmt_seconds(total: float) -> str:
    """3d 4h 15m 30s"""
    total = max(0, int(total))
    d, r = divmod(total, 86400)
    h, r = divmod(r, 3600)
    m, s = divmod(r, 60)
    parts = [f"{d}d" if d else "", f"{h}h" if h else "", f"{m}m" if m else "", f"{s}s" if s else ""]
    out = " ".join(p for p in parts if p)
    return out or "< 1s"


def format_duration(start_iso: str | None, end: datetime | None = None) -> str:
    start = parse_iso(start_iso)
    if start is None:
        return "—"
    return fmt_seconds(((end or now_ist()) - start).total_seconds())


def since_block(since_iso: str | None) -> str:
    """Two lines used by every alert: when monitoring started + how long it took."""
    start = parse_iso(since_iso)
    if start is None:
        return ""
    return (f"📅 Monitoring since: {start.strftime('%d %b %Y, %I:%M %p')} IST\n"
            f"⏱️ Time Taken: {format_duration(since_iso)}")


def fmt_left(td: timedelta) -> str:
    secs = max(0, int(td.total_seconds()))
    d, r = divmod(secs, 86400)
    h, r = divmod(r, 3600)
    m = r // 60
    return " ".join(p for p in (f"{d}d" if d else "", f"{h}h" if h else "", f"{m}m") if p)


def fmt_expiry(dt: datetime) -> str:
    """30-11-2026 09.35 AM IST"""
    return dt.strftime("%d-%m-%Y %I.%M %p") + " IST"
