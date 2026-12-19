from __future__ import annotations

import logging

from telegram import InlineKeyboardButton, InlineKeyboardMarkup, Update
from telegram.ext import ContextTypes

import config
import ig
import jobs
import sessions
import state
import swap
from access import admin_only
from timeutil import fmt_seconds

logger = logging.getLogger(__name__)

HELP = (
    "🔁 *VOLT Swap Bot*\n\n"
    "Each Instagram account is added once as a *session* — its exported login cookie, "
    "never a password or OTP — then referred to by a short label.\n\n"
    "*Sessions*\n"
    "`/sessadd <label> <sessionid> <mid>` — add or replace a session\n"
    "`/sessions` — list saved sessions\n"
    "`/session <label>` — re-check one session right now\n"
    "`/revoke <label>` — delete a saved session\n\n"
    "*Swapping*\n"
    "`/swap <label_a> <label_b>` — preview, then confirm, a username swap\n"
    "`/job <id>` — see the step-by-step log of a past swap\n"
    "`/diag` — live check: are saved sessions and the bot's view of Instagram still in sync\n\n"
    "Just two values — `sessionid` and `mid` — from a browser you're logged into Instagram with "
    "(DevTools → Application → Cookies, or Cookie-Editor on desktop Chrome/Firefox). The rest "
    "(account id, CSRF token) the bot works out on its own."
)


@admin_only
async def cmd_start(update: Update, context: ContextTypes.DEFAULT_TYPE):
    await update.message.reply_text(HELP, parse_mode="Markdown")


cmd_help = cmd_start


@admin_only
async def cmd_sessadd(update: Update, context: ContextTypes.DEFAULT_TYPE):
    text = update.message.text or ""
    parts = text.split()
    if len(parts) != 4:
        await update.message.reply_text(
            "Usage: `/sessadd <label> <sessionid> <mid>`\n"
            "Example: `/sessadd acc1 15718649181%3AJhw5e...Tgos-Qb1ymxwdKfmeA ayZk1wABAAEF3ES1y0jpiymOBX_i`",
            parse_mode="Markdown")
        return
    _cmd, label, sessionid, mid = parts
    msg = await update.message.reply_text(f"Checking the session for '{label}'…")
    try:
        cookies = await ig.bootstrap_session(sessionid, mid)
        profile = await ig.fetch_profile(cookies)
    except ig.IGAuthError as exc:
        await msg.edit_text(f"❌ {exc}")
        return
    except ig.IGError as exc:
        await msg.edit_text(f"❌ Could not validate that session: {exc}")
        return
    sessions.put(label, cookies, profile.username, update.effective_user.id)
    extra = "" if profile.extra_known else "\n⚠️ Couldn't read email/phone from the edit page — swaps still work, just double-check those two fields afterward."
    await msg.edit_text(f"✅ '{label}' saved — currently @{profile.username}.{extra}")

    # the message you pasted contains the cookie in plain text — delete it once it's stored
    try:
        await update.message.delete()
    except Exception:
        pass


@admin_only
async def cmd_sessions(update: Update, context: ContextTypes.DEFAULT_TYPE):
    labels = sessions.all_labels()
    if not labels:
        await update.message.reply_text("No sessions saved yet. Add one with /sessadd.")
        return
    lines = ["Saved sessions:"]
    for label in labels:
        rec = sessions.get(label)
        lines.append(f"• {label} — @{rec.get('username', '?')}")
    await update.message.reply_text("\n".join(lines))  # no parse_mode: usernames can contain "_"


@admin_only
async def cmd_session(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if not context.args:
        await update.message.reply_text("Usage: `/session <label>`", parse_mode="Markdown")
        return
    label = context.args[0]
    rec = sessions.get(label)
    if rec is None:
        await update.message.reply_text(f"No session saved as '{label}'.")
        return
    msg = await update.message.reply_text(f"Re-checking '{label}'…")
    try:
        profile = await ig.fetch_profile(rec["cookies"])
    except ig.IGError as exc:
        await msg.edit_text(f"❌ '{label}': {exc}")
        return
    sessions.set_username(label, profile.username)
    await msg.edit_text(f"✅ '{label}' is alive — @{profile.username}")


@admin_only
async def cmd_revoke(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if not context.args:
        await update.message.reply_text("Usage: `/revoke <label>`", parse_mode="Markdown")
        return
    label = context.args[0]
    if sessions.remove(label):
        await update.message.reply_text(f"🗑️ '{label}' deleted.")
    else:
        await update.message.reply_text(f"No session saved as '{label}'.")


@admin_only
async def cmd_swap(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if len(context.args) < 2:
        await update.message.reply_text("Usage: `/swap <label_a> <label_b>`", parse_mode="Markdown")
        return
    label_a, label_b = context.args[0], context.args[1]
    if label_a == label_b:
        await update.message.reply_text("Those are the same label.")
        return
    if label_a in state.BUSY or label_b in state.BUSY:
        await update.message.reply_text("One of those is already mid-swap — wait for it to finish.")
        return
    wait_a, wait_b = sessions.cooldown_left(label_a), sessions.cooldown_left(label_b)
    if wait_a or wait_b:
        which = label_a if wait_a >= wait_b else label_b
        await update.message.reply_text(
            f"Cooldown: {which} was swapped recently. Wait {fmt_seconds(max(wait_a, wait_b))} more "
            f"before swapping it again — repeated changes in a short window are what tends to get "
            f"accounts flagged. (Set SWAP_COOLDOWN_MIN=0 to disable this.)")
        return
    msg = await update.message.reply_text(f"Checking '{label_a}' and '{label_b}'…")
    try:
        pa, pb = await swap.preview(label_a, label_b)
    except swap.SwapError as exc:
        await msg.edit_text(f"❌ {exc}")
        return
    except Exception as exc:  # noqa: BLE001 — never leave the admin staring at "Checking…" forever
        logger.exception("cmd_swap preview failed unexpectedly")
        await msg.edit_text(f"❌ Unexpected error while checking those sessions: {exc}")
        return
    state.PENDING[update.effective_chat.id] = (label_a, label_b)
    kb = InlineKeyboardMarkup([[
        InlineKeyboardButton("✅ Confirm swap", callback_data=f"swapok:{label_a}:{label_b}"),
        InlineKeyboardButton("✖️ Cancel", callback_data="swapno"),
    ]])
    # no parse_mode here: labels/usernames can contain "_", which legacy Markdown mis-parses
    # as italics and makes Telegram reject the whole message.
    await msg.edit_text(
        f"Confirm swap\n\n{label_a} — @{pa.username}\n{label_b} — @{pb.username}\n\n"
        f"After confirming:\n{label_a} → @{pb.username}\n{label_b} → @{pa.username}\n\n"
        f"This changes both accounts live on Instagram. Proceed?",
        reply_markup=kb)


@admin_only
async def on_swap_button(update: Update, context: ContextTypes.DEFAULT_TYPE):
    q = update.callback_query
    await q.answer()
    chat_id = q.message.chat_id
    pending = state.PENDING.pop(chat_id, None)

    if q.data == "swapno":
        await q.edit_message_text("Cancelled — nothing was changed.")
        return

    if not q.data.startswith("swapok:") or pending is None:
        await q.edit_message_text("This confirmation expired — run /swap again.")
        return
    label_a, label_b = q.data.split(":")[1:3]
    if (label_a, label_b) != pending:
        await q.edit_message_text("This confirmation expired — run /swap again.")
        return
    if not state.lock(label_a, label_b):
        await q.edit_message_text("One of those is already mid-swap — wait for it to finish.")
        return

    # no parse_mode anywhere below: labels/usernames can contain "_", which legacy Markdown
    # mis-parses as italics and makes Telegram reject the whole edit.
    lines: list[str] = [f"Swapping {label_a} ↔ {label_b}"]

    async def on_step(text: str) -> None:
        lines.append(text)
        try:
            await q.edit_message_text("\n".join(lines))
        except Exception:
            pass  # a transient Telegram edit error shouldn't stop the swap

    try:
        result = await swap.run(label_a, label_b, update.effective_user.id, on_step)
        lines.append(result)
    except swap.SwapError as exc:
        lines.append(f"❌ {exc}")
    except Exception as exc:  # noqa: BLE001 — surface it rather than leaving the swap looking frozen
        logger.exception("swap.run crashed unexpectedly for %s <-> %s", label_a, label_b)
        lines.append(f"❌ Unexpected error ({type(exc).__name__}): {exc}\n"
                      f"Check /session {label_a} and /session {label_b} by hand before retrying.")
    finally:
        state.unlock(label_a, label_b)
    try:
        await q.edit_message_text("\n".join(lines))
    except Exception:
        pass


@admin_only
async def cmd_diag(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """Live check: are the saved sessions actually still working right now, against the real
    Instagram endpoints? Run this once right after deploying, and again any time a swap behaves
    oddly — ig.py's endpoints are reverse-engineered and Instagram can change them without notice."""
    if config.PROXY_URL:
        # host[:port] only — never echo credentials from a proxy URL back into a Telegram chat
        proxy_host = config.PROXY_URL.rsplit("@", 1)[-1]
        proxy_line = f"Proxy: {proxy_host}"
    else:
        proxy_line = "Proxy: none (connecting directly)"
    lines = [f"IG_BASE_URL: {config.IG_BASE_URL}", proxy_line,
             f"Cooldown: {config.SWAP_COOLDOWN_MIN:g} min · poll: {config.USERNAME_POLL_TRIES}×{config.USERNAME_POLL_GAP:g}s"]
    labels = sessions.all_labels()
    if not labels:
        lines.append("No sessions saved yet — add one with /sessadd.")
    msg = await update.message.reply_text("\n".join(lines + ["Checking saved sessions…"]))
    for label in labels:
        rec = sessions.get(label)
        try:
            profile = await ig.fetch_profile(rec["cookies"])
        except ig.IGError as exc:
            lines.append(f"❌ {label} — {exc}")
            continue
        sessions.set_username(label, profile.username)
        extra = "" if profile.extra_known else " (couldn't read email/phone)"
        lines.append(f"✅ {label} — @{profile.username}{extra}")

    stuck = jobs.list_by_status("running")
    if stuck:
        lines.append("")
        lines.append(f"⚠️ {len(stuck)} job(s) still marked 'running' — likely interrupted by a "
                      f"restart. Check those accounts by hand:")
        for r in stuck:
            lines.append(f"  job {r['id']}: {r['label_a']} ↔ {r['label_b']}")

    await msg.edit_text("\n".join(lines))


@admin_only
async def cmd_job(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if not context.args:
        await update.message.reply_text("Usage: `/job <id>`", parse_mode="Markdown")
        return
    rec = jobs.get(context.args[0])
    if rec is None:
        await update.message.reply_text("No job with that ID.")
        return
    lines = [f"Job {rec['id']} — {rec['label_a']} ↔ {rec['label_b']} — {rec['status']}"]
    for s in rec["steps"]:
        lines.append(f"{s['t']}  {s['text']}")
    await update.message.reply_text("\n".join(lines))  # no parse_mode: step text has free-form "_"
