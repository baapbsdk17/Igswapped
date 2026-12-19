# VOLT Swap Bot

A Telegram bot that swaps the usernames of two Instagram accounts you (or a client) control.
No account's password or OTP ever goes near this bot — each account is added as an exported
**session cookie**, the same way a browser stays logged in.

## How the swap actually works

Instagram never lets two accounts hold the same username at once, so a straight A↔B swap isn't
possible directly. The bot does it in three steps instead:

1. Account A is renamed to a random holding name (`tmp_xxxxxxxx`).
2. Account B takes A's old name.
3. Account A takes B's old name.

If any step fails, the bot automatically reverts what it already changed and tells you exactly
what state both accounts are in — it never leaves things half-done without saying so.

## Only swap occasionally? Skip the bot entirely

Everything above is for the Telegram bot: always-on, swap from anywhere, needs Render (or
somewhere else) hosting it 24/7. If a cloud host's IP is getting 429'd by Instagram and you don't
have a PC or a confirmed-working proxy, running the bot from a phone (Termux) that restarts a lot
just moves the unreliability around.

For that case there's a second, much simpler front door: **`tools/swap_cli.py`** — a plain
command-line script, no Telegram, no bot token, no server, no tunnel. Run it right on the device
whose IP you want to use (a phone in Termux, included), it asks you for each account's sessionid
and mid, verifies both live, shows a preview, and runs the swap with the same rollback/retry logic
as the bot — just on demand instead of always-on:

```
pip install "httpx[http2,socks]"     # the only dependency this needs — not python-telegram-bot
python tools/swap_cli.py
```

In Termux specifically: `pkg install python && pip install "httpx[http2,socks]"`, then the same
command. The whole `tools/` folder is independent of everything else in this repo except
`config.py`, `ig.py`, `sessions.py`, `jobs.py` and `swap.py` — no deploy, no always-on process, no
DNS/tunnel setup, nothing extra to keep running when you're not actively swapping.

## Getting a session (no password, no OTP, ever)

Only two values are needed — **sessionid** and **mid**. The bot works out the account id from
the sessionid itself, and fetches its own CSRF token from Instagram, so there's nothing else to
find.

**Android (Kiwi Browser's built-in DevTools, no extension needed):** open `instagram.com` (not
the app) in Kiwi and log in normally. Turn on **Desktop site** from the ⋮ menu, then open
**Inspect** (DevTools) → **Application** tab → **Cookies** → `https://www.instagram.com`. Tap the
`sessionid` row and copy the value shown in the "Cookie Value" box at the bottom (leave
"Show URL-decoded" off), then do the same for `mid`.

**Desktop:** the Cookie-Editor extension in Chrome or Firefox shows the same two values.

Give them to the bot:

```
/sessadd acc1 <sessionid value> <mid value>
```

The bot deletes your message right after reading it (Telegram keeps it in the chat history
otherwise). Do the same for the second account as `acc2` (or any labels you like). If you need a
second account's cookies from the same phone, use an Incognito/private tab for it rather than
logging out of the first — logging out invalidates that account's sessionid.

**Afterwards:** clear that string from your clipboard/notes. If you're done swapping for a
while, `/revoke <label>` deletes the stored session from the bot entirely.

## Commands

| Command | What it does |
|---|---|
| `/sessadd <label> <sessionid> <mid>` | Add or replace a saved session |
| `/sessions` | List saved sessions and their current username |
| `/session <label>` | Re-check one session right now |
| `/revoke <label>` | Delete a saved session |
| `/swap <label_a> <label_b>` | Preview, then confirm, a username swap |
| `/job <id>` | Full step-by-step log of a past swap |
| `/diag` | Live check — re-validates every saved session against real Instagram right now, and flags any job left stuck from a crash |

Only the Telegram user IDs in `ADMIN_IDS` (set in `config.py`) can use the bot at all.

## Deploying on Render

This copy is pre-configured for one specific deploy — `BOT_TOKEN` and `ADMIN_IDS` are hardcoded
in `config.py` rather than read from the environment, so there's nothing to fill in on Render.

1. Push this folder to a GitHub repo.
2. New → Blueprint on Render, point it at the repo — `render.yaml` sets it up as a **Background
   Worker** with a 1 GB Disk mounted at `/data` (so sessions survive redeploys).
3. Deploy. Message your bot `/start`.

No `render.yaml`? Create the service manually as a **Background Worker** (not a Web Service —
it doesn't listen on a port), build command `pip install -r requirements.txt`, start command
`python -u main.py`, and attach a Disk at `/data` with `DATA_DIR=/data` set.

## What was tested, and what couldn't be

Instagram doesn't publish these endpoints, so they're the ones its own web app uses, and they
can change without notice. Everything that talks to Instagram lives in one file, `ig.py`, so a
change on their side only needs a patch there.

Offline, against a fake Instagram server standing in for the real one: a successful swap, the
case where the freed-up name takes a moment to become available (and the bot waits it out), the
case where it never frees up (clean rollback, nothing left half-changed), and the case where the
rollback itself fails (the bot says so plainly instead of claiming success) — 40 tests, all
passing, in `tests/` (not shipped in the zip; kept in the repo if you clone that instead).

What can't be tested from here: the actual shape of Instagram's replies today. After you deploy,
run `/session <label>` on a real saved session — if it comes back with the right username, the
live endpoints still match what `ig.py` expects. If Instagram has changed something, that's
where you'll see it, and it's a one-file fix in `ig.py`.

## A few things worth knowing

- **Cooldown.** By default the bot refuses to swap the same account again within 10 minutes of
  its last swap attempt (`SWAP_COOLDOWN_MIN`) — repeated username changes in a short window are
  what tends to get an account flagged. Set it to `0` to disable.
- **Crash mid-swap.** If the process dies between steps (a Render redeploy, a crash), the bot
  does not try to guess and auto-resume — it flags the interrupted job to every admin as soon as
  it comes back up, and `/diag` will keep showing it until you've checked the accounts by hand.
- **Network blips.** A dropped connection or timeout to Instagram is retried a couple of times
  automatically before the bot gives up and reports it — it won't abort/rollback a whole swap
  over one flaky request.
- **Rate limits (HTTP 429).** A 429 isn't a dead session. The bot retries a couple of times with
  backoff automatically (`RATE_LIMIT_RETRIES` / `RATE_LIMIT_GAP` in `config.py`); if it still
  fails, stop hitting that account for a while before trying again.
  **This was tested against the real thing, not guessed:** the first instinct is to blame the
  host's IP (Render's, say), but the same account got the same 429 from three completely
  different networks in testing — a cloud server, this project's own sandbox, and a phone's own
  mobile connection. Switching IPs changed nothing. That points at the throttle being tied to the
  *account/session* making too many calls to this endpoint recently, not to the network it came
  from — so a proxy or a different IP is not a fix here, only time (and making fewer calls —
  every `/sessadd`, `/diag` and `/swap` preview counts against the same limit) is.
- `PROXY_URL` and `tools/socks_proxy.py` (below) still exist and work correctly if you ever do
  need to route through a specific proxy for some other reason — just don't expect either one to
  clear an account-level 429, since that's not what caused it here.
- **Account cooldown (new).** Since a repeated call only adds to whatever limit a 429 came from,
  the bot now refuses — locally, without even contacting Instagram — to re-check the same account
  within `ACCOUNT_ATTEMPT_COOLDOWN_MIN` minutes (default 5) of the last attempt, success or
  failure. This applies to `/sessadd`, `/diag` and `/swap` preview alike, and to `tools/swap_cli.py`
  too, since both go through the same `ig.fetch_profile`. It's a guess, not a guarantee —
  Instagram's own cooldown could be longer or shorter — but it stops the bot from being the thing
  that makes an existing throttle worse. Set it to `0` to disable.
- Change usernames sparingly even with the cooldown — Instagram can still flag an account for
  unusual activity.
- The stored sessions file (`ig_sessions.json` in `DATA_DIR`) holds live login cookies — treat
  it like a password file. Don't share the bot's Disk or logs.
- `/sessadd`'s best-effort read of email/phone (needed so the edit form doesn't blank them) can
  fail silently if Instagram's edit page changes shape — the bot tells you when this happens
  (⚠️ in the confirmation message) so you can double-check those two fields after a swap.

## Running your own proxy from a phone (Termux)

The bot itself stays on Render (always on, survives phone restarts). Only the *Instagram* calls
get routed out through your phone's own connection — so a phone that restarts a lot is fine; when
it's briefly offline, a swap/`/sessadd` just fails cleanly and you retry once it's back, instead of
the whole bot going down.

**1. On the phone — run the proxy.** Install [Termux](https://f-droid.org/packages/com.termux/)
from F-Droid (not the outdated Play Store version). Then:

```
pkg update -y && pkg install -y python
python tools/socks_proxy.py --port 1080 --user myuser --password mypassword
```

(`tools/socks_proxy.py` is in this repo — `pkg install -y git && git clone <this repo's URL>`, or
just copy the one file over. It's pure Python, no extra packages needed.) Always set
`--user`/`--password` — once tunneled this port is reachable from the internet.

**2. Expose that port publicly.** The phone's local port 1080 isn't reachable from Render on its
own — a tunnel gives it a public address. [ngrok](https://ngrok.com) is the simplest: sign up free,
follow its own "Linux ARM64" install instructions on the ngrok dashboard (download + extract the
binary + `./ngrok config add-authtoken <yours>`, all in Termux), then:

```
./ngrok tcp 1080
```

This prints a public address like `0.tcp.ngrok.io:12345` — that's your tunnel into the phone.

**3. Point the bot at it.** On Render, set:

```
PROXY_URL=socks5://myuser:mypassword@0.tcp.ngrok.io:12345
```

Redeploy (or restart the service), then run `/diag` — it'll show the proxy is active. Every
Instagram call now goes out through the phone's connection.

**Keeping it running:** both `socks_proxy.py` and `ngrok tcp` need to keep running in Termux. A
`termux-wake-lock` (run it once in Termux) stops Android from suspending the app; after a phone
restart you'll need to relaunch both commands by hand unless you set up
[Termux:Boot](https://wiki.termux.com/wiki/Termux:Boot) to start them automatically. ngrok's free
tier also gives you a new address every time you restart it — update `PROXY_URL` on Render to
match whenever that happens.
