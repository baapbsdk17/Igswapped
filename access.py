"""Admin-only gate. Every command needs this — the bot touches live Instagram sessions."""
from __future__ import annotations

from functools import wraps

from telegram import Update
from telegram.ext import ContextTypes

import config


def is_admin(uid: int | None) -> bool:
    return uid is not None and uid in config.ADMIN_IDS


def admin_only(fn):
    @wraps(fn)
    async def wrapper(update: Update, context: ContextTypes.DEFAULT_TYPE):
        uid = update.effective_user.id if update.effective_user else None
        if not is_admin(uid):
            if update.effective_message:
                await update.effective_message.reply_text(
                    f"⛔ This bot is private.\n\n🪪 Your user ID: {uid}")
            return
        return await fn(update, context)
    return wrapper
