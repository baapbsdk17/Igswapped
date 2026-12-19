"""
Fake Instagram (ASGI, served over HTTP/2 by hypercorn) used by the tests. Simulates just enough
of the real endpoints ig.py calls to prove swap.py's logic (including rollback and the "freed
name takes a moment to become available" case) without ever touching the real Instagram.

GET  /                                               → sets a csrftoken cookie (the "bootstrap" step)
GET  /api/v1/users/<uid>/info/                     → {"user": {...}, "status":"ok"} or 401
GET  /accounts/edit/                                → HTML with email/phone embedded (or not)
POST /api/v1/web/accounts/check_username/           → {"available": bool}
POST /accounts/edit/                                → {"status":"ok"|"fail", "form_errors": {...}}
GET  /__ctl?block=badname&grace=newname:2&authfail=111   → change the fake world
"""
import re
from urllib.parse import parse_qs

WORLD = {
    "users": {
        "111": {"username": "alice", "full_name": "Alice A", "biography": "bio a",
                "external_url": "", "email": "a@x.com", "phone_number": "+1111", "gender": 1},
        "222": {"username": "bobby", "full_name": "Bob B", "biography": "bio b",
                "external_url": "", "email": "b@x.com", "phone_number": "+2222", "gender": 1},
    },
    "blocked": set(),     # usernames that always fail (both check_username and the real edit)
    "grace": {},          # username -> remaining "still taken" responses before it frees up
    "authfail": set(),    # ds_user_ids whose session is "expired"
    "noscrape": set(),    # ds_user_ids for whom /accounts/edit/ GET returns no email/phone
    "reject_edit": {},    # username -> set of uids for whom the POST edit (only) is rejected,
                           # even though check_username says it's free — models IG disagreeing
                           # between the two calls, e.g. a race with another signup.
    "no_csrf": set(),     # ds_user_ids for whom GET / does NOT hand back a csrftoken cookie
    "throttle": {},       # ds_user_id -> remaining 429 responses to serve before letting calls through
}


def _cookie_dict(headers) -> dict:
    raw = ""
    for k, v in headers:
        if k == b"cookie":
            raw = v.decode()
            break
    out = {}
    for part in raw.split(";"):
        if "=" in part:
            k, _, v = part.strip().partition("=")
            out[k] = v
    return out


def _taken_usernames(exclude_uid: str | None = None) -> set[str]:
    return {u["username"] for uid, u in WORLD["users"].items() if uid != exclude_uid}


async def app(scope, receive, send):
    if scope["type"] == "lifespan":
        while True:
            msg = await receive()
            if msg["type"] == "lifespan.startup":
                await send({"type": "lifespan.startup.complete"})
            elif msg["type"] == "lifespan.shutdown":
                await send({"type": "lifespan.shutdown.complete"})
                return

    path, method = scope["path"], scope["method"]
    qs = parse_qs(scope.get("query_string", b"").decode(), keep_blank_values=True)

    async def reply(code, body, ctype="application/json"):
        await send({"type": "http.response.start", "status": code,
                    "headers": [(b"content-type", ctype.encode())]})
        await send({"type": "http.response.body", "body": body.encode()})

    async def read_body() -> bytes:
        body = b""
        while True:
            msg = await receive()
            body += msg.get("body", b"")
            if not msg.get("more_body"):
                return body

    if path == "/__ctl":
        if "block" in qs:
            WORLD["blocked"] |= set(filter(None, qs["block"][0].split(",")))
        if "unblock" in qs:
            WORLD["blocked"] -= set(filter(None, qs["unblock"][0].split(",")))
        if "grace" in qs:
            for part in qs["grace"][0].split(","):
                name, _, n = part.partition(":")
                WORLD["grace"][name] = int(n or 1)
        if "authfail" in qs:
            WORLD["authfail"] |= set(filter(None, qs["authfail"][0].split(",")))
        if "noscrape" in qs:
            WORLD["noscrape"] |= set(filter(None, qs["noscrape"][0].split(",")))
        if "rejectedit" in qs:
            name, _, uids = qs["rejectedit"][0].partition(":")
            WORLD["reject_edit"].setdefault(name, set()).update(filter(None, uids.split(",")))
        if "nocsrf" in qs:
            WORLD["no_csrf"] |= set(filter(None, qs["nocsrf"][0].split(",")))
        if "throttle" in qs:
            for part in qs["throttle"][0].split(","):
                tuid, _, n = part.partition(":")
                if tuid:
                    WORLD["throttle"][tuid] = int(n or 1)
        if "reset" in qs:
            WORLD["blocked"].clear(); WORLD["grace"].clear(); WORLD["authfail"].clear()
            WORLD["noscrape"].clear(); WORLD["reject_edit"].clear(); WORLD["no_csrf"].clear()
            WORLD["throttle"].clear()
            WORLD["users"]["111"]["username"] = "alice"
            WORLD["users"]["222"]["username"] = "bobby"
        return await reply(200, '{"ok":true}')

    if path == "/__state":
        import json as _json
        return await reply(200, _json.dumps({
            "users": WORLD["users"], "blocked": sorted(WORLD["blocked"]),
            "grace": WORLD["grace"], "authfail": sorted(WORLD["authfail"]),
            "noscrape": sorted(WORLD["noscrape"]), "no_csrf": sorted(WORLD["no_csrf"]),
            "throttle": WORLD["throttle"],
        }))

    cookies = _cookie_dict(scope.get("headers", []))
    uid = cookies.get("ds_user_id", "")

    if uid in WORLD["throttle"] and WORLD["throttle"][uid] > 0:
        WORLD["throttle"][uid] -= 1
        return await reply(429, '{"message":"Please wait a few minutes before you try again."}')

    if path == "/" and method == "GET":
        if uid in WORLD["authfail"]:
            return await reply(401, '{"message":"login_required"}')
        headers = [(b"content-type", b"text/html")]
        if uid not in WORLD["no_csrf"]:
            headers.append((b"set-cookie", b"csrftoken=TESTCSRF123; Path=/"))
        await send({"type": "http.response.start", "status": 200, "headers": headers})
        await send({"type": "http.response.body", "body": b"<html>ok</html>"})
        return

    m = re.match(r"^/api/v1/users/(\w+)/info/$", path)
    if m and method == "GET":
        target = m.group(1)
        if target in WORLD["authfail"]:
            return await reply(401, '{"message":"login_required"}')
        u = WORLD["users"].get(target)
        if u is None:
            return await reply(400, '{"message":"not found"}')
        return await reply(200, '{"status":"ok","user":{"pk":"%s","username":"%s","full_name":"%s",'
                                 '"biography":"%s","external_url":"%s"}}'
                            % (target, u["username"], u["full_name"], u["biography"], u["external_url"]))

    if path == "/accounts/edit/" and method == "GET":
        if uid in WORLD["authfail"]:
            return await reply(401, '{"message":"login_required"}')
        u = WORLD["users"].get(uid)
        if u is None or uid in WORLD["noscrape"]:
            return await reply(200, "<html>no profile json here</html>", "text/html")
        html = ('<html><script>window.x={"email":"%s","phone_number":"%s","gender":%s}</script></html>'
                % (u["email"], u["phone_number"], u["gender"]))
        return await reply(200, html, "text/html")

    if path == "/api/v1/web/accounts/check_username/" and method == "POST":
        body = (await read_body()).decode()
        candidate = parse_qs(body).get("username", [""])[0]
        if candidate in WORLD["blocked"]:
            return await reply(200, '{"available":false,"error":"blocked"}')
        if candidate in WORLD["grace"] and WORLD["grace"][candidate] > 0:
            WORLD["grace"][candidate] -= 1
            return await reply(200, '{"available":false,"error":"not yet free"}')
        if candidate in _taken_usernames():
            return await reply(200, '{"available":false,"error":"taken"}')
        return await reply(200, '{"available":true}')

    if path == "/accounts/edit/" and method == "POST":
        if uid in WORLD["authfail"]:
            return await reply(401, '{"message":"login_required"}')
        body = (await read_body()).decode()
        form = parse_qs(body)
        new_name = form.get("username", [""])[0]
        if uid not in WORLD["users"]:
            return await reply(400, '{"status":"fail","message":"unknown account"}')
        if uid in WORLD["reject_edit"].get(new_name, set()):
            return await reply(200, '{"status":"fail","form_errors":{"username":["Rejected for this account."]}}')
        if new_name in WORLD["blocked"]:
            return await reply(200, '{"status":"fail","form_errors":{"username":["This username isnt available."]}}')
        if new_name in _taken_usernames(exclude_uid=uid):
            return await reply(200, '{"status":"fail","form_errors":{"username":["This username isnt available."]}}')
        WORLD["users"][uid]["username"] = new_name
        return await reply(200, '{"status":"ok"}')

    return await reply(404, '{"message":"not found"}')
