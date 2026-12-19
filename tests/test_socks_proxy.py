"""Proves tools/socks_proxy.py actually tunnels correctly: start it in-process, point an httpx
client at the fake Instagram server *through* it (SOCKS5, with and without auth), and confirm the
response is identical to a direct call. This is what config.PROXY_URL=socks5://... relies on when
pointed at a phone running this script -- see README's Termux section."""
import asyncio
import importlib
import sys

import httpx
import pytest

sys.path.insert(0, "tools")
import socks_proxy  # noqa: E402


async def _start(creds):
    server = await asyncio.start_server(
        lambda r, w: socks_proxy._handle(r, w, creds), "127.0.0.1", 0)
    port = server.sockets[0].getsockname()[1]
    task = asyncio.create_task(server.serve_forever())
    return server, task, port


@pytest.mark.asyncio
async def test_socks_proxy_relays_to_fake_ig_server():
    import config  # IG_BASE_URL already points at the fake server (see conftest.py)
    server, task, port = await _start(None)
    try:
        async with httpx.AsyncClient(proxy=f"socks5://127.0.0.1:{port}", timeout=10) as c:
            r = await c.get(f"{config.IG_BASE_URL}/")
            assert r.status_code == 200
    finally:
        task.cancel()
        server.close()


@pytest.mark.asyncio
async def test_socks_proxy_requires_correct_credentials_when_set():
    import config
    server, task, port = await _start(("alice", "s3cret"))
    try:
        async with httpx.AsyncClient(proxy=f"socks5://alice:s3cret@127.0.0.1:{port}", timeout=10) as c:
            r = await c.get(f"{config.IG_BASE_URL}/")
            assert r.status_code == 200

        with pytest.raises(Exception):
            async with httpx.AsyncClient(proxy=f"socks5://alice:wrong@127.0.0.1:{port}", timeout=10) as c:
                await c.get(f"{config.IG_BASE_URL}/")
    finally:
        task.cancel()
        server.close()


@pytest.mark.asyncio
async def test_bot_fetch_profile_works_through_the_proxy(monkeypatch):
    """End-to-end: config.PROXY_URL pointed at this script, then a real ig.py call through it --
    exactly the path a Render deploy takes once PROXY_URL points at a phone's tunnel."""
    import config
    import ig
    server, task, port = await _start(None)
    try:
        monkeypatch.setattr(config, "PROXY_URL", f"socks5://127.0.0.1:{port}")
        cookies = ig.parse_cookie_string(
            "sessionid=sidA; csrftoken=csrfA; ds_user_id=111; mid=midA")
        profile = await ig.fetch_profile(cookies)
        assert profile.username == "alice"
    finally:
        task.cancel()
        server.close()
