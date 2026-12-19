"""
In-memory JSON files with atomic, debounced saving.

The old bot re-read every JSON file from disk on almost every call (dozens of times per check).
Now each file is read ONCE at start, kept in memory, and written back atomically:
    store.mark()      → "changed", written by the background flusher within ~2 s
    store.save()      → written right now (used for important state: alerts sent, access changes)
File formats are exactly the old ones, so existing data keeps working.
"""
from __future__ import annotations

import asyncio
import json
import logging
import os
import tempfile
import time
from typing import Any, Callable

logger = logging.getLogger(__name__)

_ALL: list["JsonStore"] = []


class JsonStore:
    def __init__(self, path: str, default: Callable[[], Any] = dict, validate: Callable[[Any], Any] | None = None):
        self.path = path
        self._default = default
        self._validate = validate
        self.dirty = False
        self.data = self._load()
        _ALL.append(self)

    # ── io ──────────────────────────────────────────────────────────────────
    def _load(self) -> Any:
        try:
            with open(self.path, "r", encoding="utf-8-sig") as f:
                raw = f.read()
            if not raw.strip():
                return self._default()
            data = json.loads(raw)
        except FileNotFoundError:
            return self._default()
        except json.JSONDecodeError as exc:
            bad = f"{self.path}.{time.strftime('%Y%m%d%H%M%S')}.corrupt"
            try:
                os.replace(self.path, bad)
                logger.error("Invalid JSON in %s — kept as %s (%s)", self.path, bad, exc)
            except OSError:
                logger.exception("Invalid JSON in %s", self.path)
            return self._default()
        except OSError as exc:
            logger.warning("Could not read %s: %s", self.path, exc)
            return self._default()
        if not isinstance(data, type(self._default())):
            return self._default()
        if self._validate:
            try:
                data = self._validate(data)
            except Exception as exc:          # never crash on a weird file
                logger.warning("Could not validate %s: %s", self.path, exc)
                return self._default()
        return data

    def reload(self) -> None:
        self.data = self._load()
        self.dirty = False

    def save(self) -> None:
        self.dirty = False
        directory = os.path.dirname(os.path.abspath(self.path))
        os.makedirs(directory, exist_ok=True)
        tmp = None
        try:
            with tempfile.NamedTemporaryFile("w", encoding="utf-8", dir=directory, delete=False,
                                             prefix=".tmp_", suffix=".json") as f:
                tmp = f.name
                json.dump(self.data, f, indent=2, ensure_ascii=False)
            os.replace(tmp, self.path)
            tmp = None
        except OSError as exc:
            self.dirty = True
            logger.warning("Could not save %s: %s", self.path, exc)
        finally:
            if tmp and os.path.exists(tmp):
                try:
                    os.remove(tmp)
                except OSError:
                    pass

    def mark(self) -> None:
        self.dirty = True


def flush_all() -> None:
    for s in _ALL:
        if s.dirty:
            s.save()


async def flusher_loop(every: float = 2.0) -> None:
    while True:
        await asyncio.sleep(every)
        try:
            flush_all()
        except Exception:                      # pragma: no cover
            logger.exception("flush failed")


def read_json(path: str, default: Any = None) -> Any:
    try:
        with open(path, "r", encoding="utf-8-sig") as f:
            return json.load(f)
    except (OSError, json.JSONDecodeError):
        return default


def write_json(path: str, data: Any) -> None:
    s = JsonStore.__new__(JsonStore)
    s.path, s.data, s.dirty = path, data, True
    JsonStore.save(s)
