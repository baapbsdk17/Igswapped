"""
Talks to Instagram's *web* endpoints using two cookies the account owner exported themselves —
sessionid and mid — no password, no OTP ever touches this bot. ds_user_id is read out of the
sessionid itself and csrftoken is fetched fresh from Instagram (bootstrap_session), so those two
values are all /sessadd ever has to ask for.

Instagram does not publish or guarantee these endpoints; they are the ones its own web app uses,
reverse-engineered the usual way, and they can change without notice. Everything that talks to the
wire lives in this one file so a change on Instagram's side only needs a patch here. IG_BASE_URL is
swappable (tests point it at a fake local server) so the rest of the bot — swap.py, handlers.py —
is fully testable offline even though the real endpoints can only be proven by running /diag after
you deploy.

A 429 here turned out NOT to be an IP problem when this was actually tested: the same account hit
the same 429 from a cloud host, this project's own sandbox, and a phone's own mobile connection
alike. That points at Instagram throttling the account/session for this endpoint, not the network
it's called from — so switching IPs (a proxy, a different host, tools/swap_cli.py run from a
phone, ...) does not fix this specific kind of 429. config.PROXY_URL and tools/socks_proxy.py
still exist for routing through a specific proxy for other reasons, and don't bother pointing
either at a free public proxy list expecting it to help anything — live-tested ~1800 proxies
pulled from the usual free GitHub lists against real Instagram, 0 of them even completed a
connection.
"""
from __future__ import annotations

import asyncio
import re
from dataclasses import dataclass

import httpx

import attempts
import config

_TRANSIENT = (httpx.ConnectError, httpx.ConnectTimeout, httpx.ReadTimeout, httpx.WriteTimeout,
              httpx.PoolTimeout, httpx.RemoteProtocolError)

UA = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) "
      "Chrome/131.0.0.0 Safari/537.36")


class IGError(Exception):
    """Something Instagram told us, in plain words."""


class IGAuthError(IGError):
    """The session is dead/expired — re-add it with /sessadd."""


class IGRateLimited(IGError):
    """Instagram throttled the request (HTTP 429) — not a dead session. In testing this showed up
    identically from several completely different IPs (a cloud server, a phone's own mobile
    connection, ...) for the same account, which points at this being keyed to the
    account/session making too many calls to this endpoint recently, not to whichever network the
    request came from — switching IPs/proxies did not change the outcome. Safe to try again after
    actually waiting a while and making far fewer calls in the meantime (every /sessadd, /diag and
    /swap preview counts)."""


class IGCooldown(IGError):
    """Refused locally, before any request to Instagram — this account was already attempted
    inside config.ACCOUNT_ATTEMPT_COOLDOWN_MIN minutes. Not an Instagram error at all; this bot
    stopping itself from retrying an account that may still be mid-throttle. See attempts.py."""


def parse_cookie_string(raw: str) -> dict[str, str]:
    """'sessionid=...; csrftoken=...; ds_user_id=...' (semicolon or newline separated) → dict."""
    out: dict[str, str] = {}
    for part in re.split(r"[;\n]+", raw or ""):
        part = part.strip()
        if not part or "=" not in part:
            continue
        k, _, v = part.partition("=")
        k, v = k.strip(), v.strip().strip('"')
        if k:
            out[k] = v
    return out


def cookie_header(cookies: dict[str, str]) -> str:
    return "; ".join(f"{k}={v}" for k, v in cookies.items())


def extract_user_id(sessionid: str) -> str | None:
    """Instagram's sessionid cookie is '{user_id}:{token}:{timestamp}:{signature}' — the account's
    numeric id sits right at the front, colon-separated (or '%3A' if it's still percent-encoded
    the way a cookie export shows it). This is what lets /sessadd skip asking for ds_user_id."""
    head = re.split(r":|%3A", sessionid or "", maxsplit=1)[0]
    return head if head.isdigit() else None


async def bootstrap_session(sessionid: str, mid: str) -> dict[str, str]:
    """Turns just (sessionid, mid) into the full cookie set the rest of ig.py needs. ds_user_id is
    read straight out of the sessionid; csrftoken isn't something the account owner has to find at
    all — Instagram hands a fresh one to anyone, logged in or not, on a plain GET, via Set-Cookie,
    so we ask for one the same way a real browser tab would on its first visit."""
    uid = extract_user_id(sessionid)
    if uid is None:
        raise IGError("Couldn't read the account id from that sessionid — make sure you copied "
                       "the whole value, not a truncated piece of it.")
    seed_cookies = {"sessionid": sessionid, "mid": mid, "ds_user_id": uid}
    async with httpx.AsyncClient(base_url=config.IG_BASE_URL, timeout=config.REQUEST_TIMEOUT,
                                  http2=True, cookies=seed_cookies, proxy=config.PROXY_URL) as c:
        r = await _request(c, "GET", "/", headers={"User-Agent": UA})
        if r.status_code in (401, 403):
            raise IGAuthError("Session looks expired or logged out.")
        csrftoken = c.cookies.get("csrftoken") or r.cookies.get("csrftoken")
        if not csrftoken:
            raise IGError("Instagram didn't hand back a CSRF token for this session — double-check "
                           "the sessionid and mid are correct and not expired.")
        return {"sessionid": sessionid, "mid": mid, "ds_user_id": uid, "csrftoken": csrftoken}


@dataclass
class Profile:
    user_id: str
    username: str
    full_name: str = ""
    biography: str = ""
    external_url: str = ""
    email: str = ""
    phone_number: str = ""
    gender: str | None = None
    extra_known: bool = False  # True once email/phone were actually read from the edit page


def _headers(cookies: dict[str, str], *, form: bool = False) -> dict[str, str]:
    h = {
        "User-Agent": UA,
        "X-IG-App-ID": config.IG_APP_ID,
        "X-Requested-With": "XMLHttpRequest",
        "X-CSRFToken": cookies.get("csrftoken", ""),
        "Referer": f"{config.IG_BASE_URL}/accounts/edit/",
        "Origin": config.IG_BASE_URL,
        "Cookie": cookie_header(cookies),
    }
    if form:
        h["Content-Type"] = "application/x-www-form-urlencoded"
    return h


def _client() -> httpx.AsyncClient:
    return httpx.AsyncClient(base_url=config.IG_BASE_URL, timeout=config.REQUEST_TIMEOUT,
                              http2=True, proxy=config.PROXY_URL)


async def _request(c: httpx.AsyncClient, method: str, path: str, **kw) -> httpx.Response:
    """GET/POST with a few retries on a dropped connection or timeout — Instagram (or the network
    in between) has the occasional blip, and treating every one as a hard failure would make the
    bot abort/rollback a swap over nothing. A genuine failure still becomes a clear IGError.

    A 429 (rate limited) is retried too, with a longer backoff (honouring Retry-After when
    Instagram sends one) — separate from the network-error retry budget above, since a 429 isn't
    a dropped connection, it's Instagram saying "slow down"."""
    last_exc: Exception | None = None
    for attempt in range(config.NETWORK_RETRIES + 1):
        try:
            resp = await c.request(method, path, **kw)
        except _TRANSIENT as exc:
            last_exc = exc
            if attempt < config.NETWORK_RETRIES:
                await asyncio.sleep(config.NETWORK_RETRY_GAP * (attempt + 1))
            continue

        if resp.status_code != 429:
            return resp

        for rl_attempt in range(config.RATE_LIMIT_RETRIES):
            retry_after = resp.headers.get("Retry-After")
            try:
                gap = float(retry_after) if retry_after else config.RATE_LIMIT_GAP * (rl_attempt + 1)
            except ValueError:
                gap = config.RATE_LIMIT_GAP * (rl_attempt + 1)
            await asyncio.sleep(gap)
            resp = await c.request(method, path, **kw)
            if resp.status_code != 429:
                return resp
        raise IGRateLimited(
            "Instagram is rate-limiting this request (HTTP 429) and it hasn't cleared after a few "
            "retries. This isn't necessarily a dead session or a bad IP — the same account can get "
            "this from completely different networks, which points at it being tied to the account/"
            "session itself, not the connection. Stop hitting this account for a while (longer than "
            "a few minutes if it's been happening a lot) and avoid repeated /sessadd, /diag or "
            "/swap attempts in the meantime — each one is another call against the same limit.")
    raise IGError(f"Could not reach Instagram ({type(last_exc).__name__}) after "
                  f"{config.NETWORK_RETRIES + 1} tries. This is probably temporary — try again shortly.") from last_exc


async def fetch_profile(cookies: dict[str, str]) -> Profile:
    """Who is this session logged in as, and what does their profile currently hold.

    Needs ds_user_id in the cookie string (every browser cookie export for a logged-in
    Instagram tab includes it). Email/phone are filled in on a best-effort basis from the
    edit-profile page — if that scrape fails we still return the rest, flagged as such.
    """
    uid = cookies.get("ds_user_id", "")
    if not uid:
        raise IGError("That cookie string has no ds_user_id — export *all* cookies for "
                       "instagram.com, not just sessionid.")
    if config.ACCOUNT_ATTEMPT_COOLDOWN_MIN > 0:
        elapsed = attempts.seconds_since_last_attempt(uid)
        limit = config.ACCOUNT_ATTEMPT_COOLDOWN_MIN * 60
        if elapsed is not None and elapsed < limit:
            from timeutil import fmt_seconds
            raise IGCooldown(
                f"This account was contacted {fmt_seconds(elapsed)} ago. Repeating the same call "
                f"this soon only adds to whatever limit a recent 429 came from — wait "
                f"{fmt_seconds(limit - elapsed)} more before trying again.")
    attempts.note_attempt(uid)
    async with _client() as c:
        r = await _request(c, "GET", f"/api/v1/users/{uid}/info/", headers=_headers(cookies))
        if r.status_code in (401, 403):
            raise IGAuthError("Session looks expired or logged out.")
        if r.status_code != 200:
            raise IGError(f"Instagram returned {r.status_code} while reading the profile.")
        try:
            data = r.json()
            u = data["user"]
        except (ValueError, KeyError) as exc:
            raise IGError("Could not read the profile reply (Instagram may have changed its API).") from exc

        prof = Profile(user_id=str(u.get("pk", uid)), username=u.get("username", ""),
                        full_name=u.get("full_name", ""), biography=u.get("biography", "") or "",
                        external_url=u.get("external_url", "") or "")

        # best-effort: email/phone only show up on the owner's own edit page
        try:
            r2 = await _request(c, "GET", "/accounts/edit/", headers=_headers(cookies))
            if r2.status_code == 200:
                m_email = re.search(r'"email"\s*:\s*"([^"]*)"', r2.text)
                m_phone = re.search(r'"phone_number"\s*:\s*"([^"]*)"', r2.text)
                m_gender = re.search(r'"gender"\s*:\s*(\d+)', r2.text)
                if m_email or m_phone:
                    prof.email = (m_email.group(1) if m_email else "")
                    prof.phone_number = (m_phone.group(1) if m_phone else "")
                    prof.gender = m_gender.group(1) if m_gender else None
                    prof.extra_known = True
        except IGError:
            pass  # best-effort only — fetch_profile still returns what it has
        return prof


async def check_username(cookies: dict[str, str], candidate: str) -> tuple[bool, str]:
    """(available, reason-if-not). Raises IGAuthError if the session is dead."""
    async with _client() as c:
        r = await _request(c, "POST", "/api/v1/web/accounts/check_username/",
                            headers=_headers(cookies, form=True), data={"username": candidate})
        if r.status_code in (401, 403):
            raise IGAuthError("Session looks expired or logged out.")
        try:
            data = r.json()
        except ValueError as exc:
            raise IGError("Could not read the username-check reply.") from exc
        if data.get("available"):
            return True, ""
        return False, data.get("error") or "not available"


async def change_username(cookies: dict[str, str], profile: Profile, new_username: str) -> None:
    """Submit the edit form with the new username, carrying forward every field we know about
    so nothing else on the profile gets blanked out. Raises IGError with Instagram's own message
    on failure (e.g. username taken, invalid, rate-limited)."""
    body = {
        "username": new_username,
        "first_name": profile.full_name,
        "biography": profile.biography,
        "external_url": profile.external_url,
    }
    if profile.extra_known:
        body["email"] = profile.email
        body["phone_number"] = profile.phone_number
        if profile.gender is not None:
            body["gender"] = profile.gender
    async with _client() as c:
        r = await _request(c, "POST", "/accounts/edit/", headers=_headers(cookies, form=True), data=body)
        if r.status_code in (401, 403):
            raise IGAuthError("Session looks expired or logged out.")
        try:
            data = r.json()
        except ValueError as exc:
            raise IGError(f"Instagram returned {r.status_code} with no readable body.") from exc
        if data.get("status") == "ok":
            return
        errs = data.get("form_errors") or {}
        if "username" in errs:
            raise IGError("; ".join(errs["username"]))
        raise IGError(data.get("message") or "Instagram rejected the change.")
