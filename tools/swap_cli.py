"""
Interactive command-line swap tool -- no Telegram, no Render, no tunnel. Run this directly
wherever you want the Instagram traffic to actually come from (e.g. in Termux on a phone), and
it'll use that device's own IP for every request. It reuses the exact same ig.py / sessions.py /
jobs.py / swap.py the Telegram bot uses underneath -- same rollback, cooldown, retry and 429
handling -- this is just a different front door onto the same logic, for when hosting the bot
somewhere else (Render, a tunnel) is more trouble than it's worth for how often you actually swap.

Usage (from the repo root):
    python tools/swap_cli.py

It will ask for account 1's sessionid + mid, then account 2's, verify both live against
Instagram, show you a preview, ask for confirmation, then run the swap with live progress --
in that order, same as described.

Needs only `httpx` installed (NOT python-telegram-bot -- this never touches Telegram):
    pip install "httpx[http2,socks]"
"""
from __future__ import annotations

import asyncio
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))  # repo root

import ig      # noqa: E402
import sessions  # noqa: E402
import swap    # noqa: E402


async def ask(prompt: str) -> str:
    return (await asyncio.to_thread(input, prompt)).strip()


async def add_account(label: str) -> None:
    print(f"\n--- {label} ---")
    while True:
        sessionid = await ask(f"{label} sessionid: ")
        mid = await ask(f"{label} mid: ")
        print("Checking with Instagram…")
        try:
            cookies = await ig.bootstrap_session(sessionid, mid)
            profile = await ig.fetch_profile(cookies)
        except ig.IGError as exc:
            print(f"❌ {exc}")
            again = await ask("Try again for this account? (y/n): ")
            if again.strip().lower() != "y":
                raise SystemExit(1)
            continue
        sessions.put(label, cookies, profile.username, added_by=0)
        extra = "" if profile.extra_known else "  (couldn't read email/phone -- edits will skip those fields)"
        print(f"✅ {label} verified: @{profile.username}{extra}")
        return


async def main() -> None:
    print("VOLT Swap -- interactive CLI (runs right here, no server involved)")

    await add_account("acc1")
    await add_account("acc2")

    print("\nRe-checking both sessions once more before swapping…")
    try:
        pa, pb = await swap.preview("acc1", "acc2")
    except swap.SwapError as exc:
        print(f"❌ {exc}")
        raise SystemExit(1)

    print(f"\nAbout to swap:   acc1 (@{pa.username})   <->   acc2 (@{pb.username})")
    go = await ask("Type 'yes' to proceed, anything else to cancel: ")
    if go.strip().lower() != "yes":
        print("Cancelled -- nothing was changed.")
        return

    async def on_step(text: str) -> None:
        print(text)

    try:
        result = await swap.run("acc1", "acc2", uid=0, on_step=on_step)
    except swap.SwapError as exc:
        print(f"\n❌ {exc}")
        raise SystemExit(1)
    print(f"\n{result}")


if __name__ == "__main__":
    try:
        asyncio.run(main())
    except KeyboardInterrupt:
        print("\nCancelled.")
