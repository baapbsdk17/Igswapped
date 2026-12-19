"""
A minimal SOCKS5 proxy server (RFC 1928 CONNECT only, RFC 1929 username/password auth) with
no third-party dependencies -- just the Python standard library. Built so it can run on a phone
inside Termux (Android) with nothing but `python socks_proxy.py`, no pip installs needed.

Why this exists: the swap bot's Instagram calls get HTTP 429'd hard from cloud/datacenter IPs
(Render included). Pointing config.PROXY_URL at a tunnel into THIS script, running on a phone on
a home/mobile connection, makes every Instagram request go out through that phone's own IP
instead -- without the bot itself needing to live there. See README's "Running your own proxy
from a phone (Termux)" section for the full setup, including exposing this publicly with ngrok.

Usage:
    python socks_proxy.py --port 1080 --user myuser --password mypass
    python socks_proxy.py --port 1080                      # no auth (fine for localhost-only use,
                                                             # NOT fine once a tunnel exposes this
                                                             # port to the internet -- always set
                                                             # --user/--password before tunneling)

Then, once tunneled (e.g. with ngrok: `ngrok tcp 1080`), set on Render:
    PROXY_URL=socks5://myuser:mypass@<tunnel-host>:<tunnel-port>
"""
from __future__ import annotations

import argparse
import asyncio
import logging
import struct

log = logging.getLogger("socks_proxy")

NOAUTH, USERPASS, NO_ACCEPTABLE = 0x00, 0x02, 0xFF
CONNECT = 0x01
ATYP_IPV4, ATYP_DOMAIN, ATYP_IPV6 = 0x01, 0x03, 0x04
SUCCEEDED, GENERAL_FAILURE, CMD_NOT_SUPPORTED = 0x00, 0x01, 0x07


async def _relay(src: asyncio.StreamReader, dst: asyncio.StreamWriter) -> None:
    try:
        while True:
            data = await src.read(65536)
            if not data:
                break
            dst.write(data)
            await dst.drain()
    except (ConnectionResetError, BrokenPipeError, asyncio.IncompleteReadError):
        pass
    finally:
        with contextlib_suppress():
            dst.close()


def contextlib_suppress():
    import contextlib
    return contextlib.suppress(Exception)


async def _handle(reader: asyncio.StreamReader, writer: asyncio.StreamWriter,
                   creds: tuple[str, str] | None) -> None:
    peer = writer.get_extra_info("peername")
    try:
        # -- greeting: VER, NMETHODS, METHODS[] --
        head = await reader.readexactly(2)
        ver, nmethods = head[0], head[1]
        methods = await reader.readexactly(nmethods)
        if ver != 0x05:
            writer.close()
            return

        if creds:
            if USERPASS not in methods:
                writer.write(bytes([0x05, NO_ACCEPTABLE]))
                await writer.drain()
                writer.close()
                return
            writer.write(bytes([0x05, USERPASS]))
            await writer.drain()
            # -- username/password subnegotiation (RFC 1929) --
            auth_head = await reader.readexactly(2)
            ulen = auth_head[1]
            uname = (await reader.readexactly(ulen)).decode("utf-8", "replace")
            plen_b = await reader.readexactly(1)
            plen = plen_b[0]
            passwd = (await reader.readexactly(plen)).decode("utf-8", "replace")
            ok = (uname, passwd) == creds
            writer.write(bytes([0x01, 0x00 if ok else 0x01]))
            await writer.drain()
            if not ok:
                log.warning("auth failed from %s", peer)
                writer.close()
                return
        else:
            writer.write(bytes([0x05, NOAUTH]))
            await writer.drain()

        # -- request: VER, CMD, RSV, ATYP, DST.ADDR, DST.PORT --
        req_head = await reader.readexactly(4)
        _, cmd, _, atyp = req_head
        if cmd != CONNECT:
            await _reply(writer, CMD_NOT_SUPPORTED)
            writer.close()
            return

        if atyp == ATYP_IPV4:
            addr = ".".join(str(b) for b in await reader.readexactly(4))
        elif atyp == ATYP_DOMAIN:
            n = (await reader.readexactly(1))[0]
            addr = (await reader.readexactly(n)).decode("ascii", "replace")
        elif atyp == ATYP_IPV6:
            raw = await reader.readexactly(16)
            addr = ":".join(f"{raw[i]:02x}{raw[i+1]:02x}" for i in range(0, 16, 2))
        else:
            await _reply(writer, GENERAL_FAILURE)
            writer.close()
            return
        port = struct.unpack(">H", await reader.readexactly(2))[0]

        try:
            target_reader, target_writer = await asyncio.wait_for(
                asyncio.open_connection(addr, port), timeout=15)
        except Exception:
            log.info("connect failed: %s:%s", addr, port)
            await _reply(writer, GENERAL_FAILURE)
            writer.close()
            return

        await _reply(writer, SUCCEEDED)
        log.info("tunnel open: %s -> %s:%s", peer, addr, port)
        await asyncio.gather(
            _relay(reader, target_writer),
            _relay(target_reader, writer),
        )
    except (asyncio.IncompleteReadError, ConnectionResetError):
        pass
    except Exception:
        log.exception("error handling connection from %s", peer)
    finally:
        with contextlib_suppress():
            writer.close()


async def _reply(writer: asyncio.StreamWriter, rep: int) -> None:
    # Bind address in the reply is irrelevant for a CONNECT-only proxy; 0.0.0.0:0 is standard filler.
    writer.write(bytes([0x05, rep, 0x00, ATYP_IPV4]) + bytes(4) + bytes(2))
    await writer.drain()


async def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--host", default="0.0.0.0", help="bind address (default: all interfaces)")
    ap.add_argument("--port", type=int, default=1080)
    ap.add_argument("--user", default=None, help="require this username (recommended once tunneled)")
    ap.add_argument("--password", default=None, help="require this password")
    args = ap.parse_args()

    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    creds = (args.user, args.password) if args.user and args.password else None
    if not creds:
        log.warning("running with NO authentication -- fine for localhost testing, but set "
                     "--user/--password before exposing this port with a tunnel.")

    server = await asyncio.start_server(
        lambda r, w: _handle(r, w, creds), args.host, args.port)
    addrs = ", ".join(str(s.getsockname()) for s in server.sockets)
    log.info("SOCKS5 proxy listening on %s", addrs)
    async with server:
        await server.serve_forever()


if __name__ == "__main__":
    try:
        asyncio.run(main())
    except KeyboardInterrupt:
        pass
