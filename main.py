from __future__ import annotations

import logging

from telegram.ext import Application, CallbackQueryHandler, CommandHandler

import config
import handlers
import jobs
import log

logger = logging.getLogger(__name__)


async def _warn_about_interrupted_jobs(app: Application) -> None:
    """If the process died mid-swap (crash, redeploy) a job is left stuck at status 'running'.
    We never auto-resume one — too risky to guess Instagram's actual state — but the admin
    should hear about it immediately rather than discover it by accident."""
    stuck = jobs.list_by_status("running")
    if not stuck:
        return
    text = (f"⚠️ Found {len(stuck)} swap job(s) marked 'running' from before this restart — the "
            f"bot likely stopped mid-swap. Nothing was resumed automatically. Check these "
            f"accounts by hand (/session <label>, or /job <id> for the log) before swapping "
            f"them again:\n\n" + "\n".join(f"• {r['id']}: {r['label_a']} ↔ {r['label_b']}" for r in stuck))
    for admin_id in config.ADMIN_IDS:
        try:
            await app.bot.send_message(chat_id=admin_id, text=text)
        except Exception:
            logger.exception("Could not notify admin %s about interrupted jobs", admin_id)
    for r in stuck:
        jobs.finish(r["id"], "interrupted")  # don't re-alert on every future restart


def build_app() -> Application:
    app = Application.builder().token(config.BOT_TOKEN).post_init(_warn_about_interrupted_jobs).build()
    app.add_handler(CommandHandler(["start", "help"], handlers.cmd_start))
    app.add_handler(CommandHandler("sessadd", handlers.cmd_sessadd))
    app.add_handler(CommandHandler("sessions", handlers.cmd_sessions))
    app.add_handler(CommandHandler("session", handlers.cmd_session))
    app.add_handler(CommandHandler("revoke", handlers.cmd_revoke))
    app.add_handler(CommandHandler("swap", handlers.cmd_swap))
    app.add_handler(CommandHandler("job", handlers.cmd_job))
    app.add_handler(CommandHandler("diag", handlers.cmd_diag))
    app.add_handler(CallbackQueryHandler(handlers.on_swap_button, pattern=r"^(swapok:|swapno$)"))

    async def on_error(update, context):
        logger.exception("Unhandled error", exc_info=context.error)

    app.add_error_handler(on_error)
    return app


def main() -> None:
    log.setup()
    if not config.BOT_TOKEN:
        raise SystemExit("BOT_TOKEN is empty — set it in config.py.")
    log.note(f"Starting. Admins: {sorted(config.ADMIN_IDS)}")
    app = build_app()
    app.run_polling(drop_pending_updates=True)


if __name__ == "__main__":
    main()
