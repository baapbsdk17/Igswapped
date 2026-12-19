"""Logging: quiet by default, only important lines ("notes") are always printed, in IST."""
from __future__ import annotations

import logging
import sys
from datetime import datetime

import config
from timeutil import IST

NOTE_LEVEL = 35  # between WARNING and ERROR → always printed, labelled INFO


def setup() -> None:
    logging.addLevelName(NOTE_LEVEL, "INFO")
    logging.basicConfig(
        format="%(asctime)s | %(levelname)s | %(name)s | %(message)s",
        level=getattr(logging, config.LOG_LEVEL, logging.WARNING),
        stream=sys.stdout,
    )
    logging.Formatter.converter = lambda *_a: datetime.now(IST).timetuple()
    for noisy in ("httpx", "httpcore", "telegram", "hpack", "h2"):
        logging.getLogger(noisy).setLevel(logging.WARNING)


_note_logger = logging.getLogger("swapbot")


def note(msg: str) -> None:
    _note_logger.log(NOTE_LEVEL, msg)
