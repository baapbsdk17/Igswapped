"""
Swaps two accounts' usernames via a safe three-step dance (Instagram won't let two accounts hold
the same username even for an instant, so one side has to free its name through a temporary one
first). Any failure rolls back whatever was already changed, and every step is logged to jobs.py
and reported live through `on_step` so the Telegram message can show progress as it happens.
"""
from __future__ import annotations

import asyncio
import secrets
from typing import Awaitable, Callable

import config
import ig
import jobs
import sessions

OnStep = Callable[[str], Awaitable[None]]


class SwapError(Exception):
    pass


async def _load(label: str) -> tuple[dict, ig.Profile]:
    rec = sessions.get(label)
    if rec is None:
        raise SwapError(f"No session saved as '{label}'. Add it first with /sessadd.")
    cookies = rec["cookies"]
    try:
        profile = await ig.fetch_profile(cookies)
    except ig.IGAuthError as exc:
        raise SwapError(f"'{label}': {exc} Re-add it with /sessadd.") from exc
    except ig.IGError as exc:
        raise SwapError(f"'{label}': {exc}") from exc
    sessions.set_username(label, profile.username)
    return cookies, profile


async def _available_after_wait(cookies: dict, candidate: str) -> bool:
    for i in range(config.USERNAME_POLL_TRIES):
        ok, _why = await ig.check_username(cookies, candidate)
        if ok:
            return True
        if i < config.USERNAME_POLL_TRIES - 1:
            await asyncio.sleep(config.USERNAME_POLL_GAP)
    return False


async def _temp_username(cookies: dict) -> str:
    for _ in range(5):
        candidate = f"tmp_{secrets.token_hex(4)}"
        ok, _why = await ig.check_username(cookies, candidate)
        if ok:
            return candidate
    raise SwapError("Could not find a free temporary username after 5 tries — try again shortly.")


async def preview(label_a: str, label_b: str) -> tuple[ig.Profile, ig.Profile]:
    """Validates both sessions and returns their current profiles, for the confirmation message.
    Raises SwapError on anything wrong (dead session, same account, etc.)."""
    (_ca, pa), (_cb, pb) = await asyncio.gather(_load(label_a), _load(label_b))
    if pa.user_id == pb.user_id:
        raise SwapError("Those two labels are the same Instagram account.")
    return pa, pb


async def run(label_a: str, label_b: str, uid: int, on_step: OnStep) -> str:
    """Returns a human-readable final status line. Raises SwapError only for problems caught
    before anything was changed (dead session, same account) — once a change has actually been
    made on Instagram, failures are handled here with rollback rather than raised."""
    rec_a, rec_b = sessions.get(label_a), sessions.get(label_b)
    if rec_a is None or rec_b is None:
        raise SwapError("One of those labels no longer has a saved session.")
    cookies_a, cookies_b = rec_a["cookies"], rec_b["cookies"]

    try:
        profile_a = await ig.fetch_profile(cookies_a)
        profile_b = await ig.fetch_profile(cookies_b)
    except ig.IGError as exc:
        raise SwapError(str(exc)) from exc
    if profile_a.user_id == profile_b.user_id:
        raise SwapError("Those two labels are the same Instagram account.")

    name_a, name_b = profile_a.username, profile_b.username
    jid = jobs.new_job(label_a, label_b, uid)
    jobs.log_step(jid, f"start: {label_a}=@{name_a} ↔ {label_b}=@{name_b}")
    # stamped now, not only on success — the cooldown exists because *attempting* changes is what
    # risks a flag from Instagram, whether or not the attempt actually goes through
    sessions.mark_swapped(label_a)
    sessions.mark_swapped(label_b)

    async def step(text: str, ok: bool | None = None) -> None:
        jobs.log_step(jid, text, ok)
        await on_step(text)

    try:
        temp = await _temp_username(cookies_a)
    except SwapError as exc:
        await step(f"❌ {exc}", False)
        jobs.finish(jid, "aborted")
        raise

    # step 1: A -> temp (nothing committed yet if this fails)
    await step(f"⏳ Moving {label_a} (@{name_a}) to a holding name…")
    try:
        await ig.change_username(cookies_a, profile_a, temp)
    except ig.IGError as exc:
        await step(f"❌ Could not free @{name_a}: {exc}", False)
        jobs.finish(jid, "aborted")
        raise SwapError(f"Nothing was changed. Could not free @{name_a}: {exc}")
    sessions.set_username(label_a, temp)
    await step(f"✅ {label_a} is now @{temp}", True)
    await asyncio.sleep(config.STEP_GAP)

    # step 2: B -> name_a
    await step(f"⏳ Giving @{name_a} to {label_b}…")
    if not await _available_after_wait(cookies_a, name_a):
        await step(f"❌ @{name_a} never became available — rolling back {label_a}.", False)
        restored = await _revert(cookies_a, profile_a, temp, name_a, label_a, step)
        jobs.finish(jid, "rolled back" if restored else "stuck")
        if restored:
            return f"🔄 @{name_a} did not free up in time. {label_a} has been restored to @{name_a}; nothing else changed."
        return (f"⚠️ @{name_a} did not free up in time, and restoring {label_a} also failed — "
                f"it is currently stuck on the holding name @{temp}. Check /session {label_a}.")
    try:
        await ig.change_username(cookies_b, profile_b, name_a)
    except ig.IGError as exc:
        await step(f"❌ Could not set {label_b} to @{name_a}: {exc}", False)
        restored = await _revert(cookies_a, profile_a, temp, name_a, label_a, step)
        jobs.finish(jid, "rolled back" if restored else "stuck")
        if restored:
            return f"🔄 {label_b} rejected @{name_a} ({exc}). {label_a} has been restored to @{name_a}; nothing else changed."
        return (f"⚠️ {label_b} rejected @{name_a} ({exc}), and restoring {label_a} also failed — "
                f"it is currently stuck on the holding name @{temp}. Check /session {label_a}.")
    sessions.set_username(label_b, name_a)
    await step(f"✅ {label_b} is now @{name_a}", True)
    await asyncio.sleep(config.STEP_GAP)

    # step 3: A (temp) -> name_b
    await step(f"⏳ Giving @{name_b} to {label_a}…")
    if not await _available_after_wait(cookies_b, name_b):
        await step(f"❌ @{name_b} never became available — {label_a} stays on the holding name.", False)
        jobs.finish(jid, "partial")
        return (f"⚠️ Partial swap: {label_b} is @{name_a}, but @{name_b} hasn't freed up yet "
                f"so {label_a} is still @{temp}. Run /swap {label_a} {label_b} again shortly to finish it.")
    try:
        await ig.change_username(cookies_a, profile_a, name_b)
    except ig.IGError as exc:
        await step(f"❌ Could not set {label_a} to @{name_b}: {exc}", False)
        jobs.finish(jid, "partial")
        return (f"⚠️ Partial swap: {label_b} is @{name_a}, but {label_a} could not take @{name_b} "
                f"({exc}) and stays @{temp}. Run /swap {label_a} {label_b} again to retry the last step.")
    sessions.set_username(label_a, name_b)
    await step(f"✅ {label_a} is now @{name_b}", True)
    jobs.finish(jid, "done")
    return f"🎉 Swap complete: {label_a} ↔ {label_b} now hold @{name_b} and @{name_a}."


async def _revert(cookies_a: dict, profile_a: ig.Profile, temp: str, name_a: str, label_a: str,
                   step: OnStep) -> bool:
    """Tries to put label_a back on its original name after an aborted swap. Returns whether
    it actually succeeded — callers must not claim "restored" unless this is True."""
    try:
        await ig.change_username(cookies_a, profile_a, name_a)
        sessions.set_username(label_a, name_a)
        await step(f"↩️ {label_a} restored to @{name_a}", True)
        return True
    except ig.IGError as exc:
        await step(f"⚠️ Rollback failed: {label_a} is stuck on the holding name @{temp}. "
                   f"Fix it by hand or re-run /swap once @{name_a} frees up. ({exc})", False)
        return False
