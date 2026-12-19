import pytest

import ig
from tests.conftest import ig_state, world

COOK_A = "sessionid=sidA; csrftoken=csrfA; ds_user_id=111; mid=midA"
COOK_B = "sessionid=sidB; csrftoken=csrfB; ds_user_id=222; mid=midB"


def test_parse_cookie_string():
    d = ig.parse_cookie_string(COOK_A)
    assert d == {"sessionid": "sidA", "csrftoken": "csrfA", "ds_user_id": "111", "mid": "midA"}


def test_parse_cookie_string_newlines_and_quotes():
    d = ig.parse_cookie_string('sessionid="sid with stuff"\ncsrftoken=abc\n')
    assert d["sessionid"] == "sid with stuff"
    assert d["csrftoken"] == "abc"


def test_cookie_header_roundtrip():
    d = {"a": "1", "b": "2"}
    assert ig.cookie_header(d) == "a=1; b=2"


def test_extract_user_id_plain_colon():
    assert ig.extract_user_id("111:tokA:1700000000:sigA") == "111"


def test_extract_user_id_percent_encoded():
    assert ig.extract_user_id("15718649181%3AJhw5eGWJZKBwEY%3A29%3AAYmRxiu") == "15718649181"


def test_extract_user_id_garbage_returns_none():
    assert ig.extract_user_id("not-a-real-sessionid") is None
    assert ig.extract_user_id("") is None


@pytest.mark.asyncio
async def test_bootstrap_session_ok():
    cookies = await ig.bootstrap_session("111:tokA:1700000000:sigA", "midA")
    assert cookies["ds_user_id"] == "111"
    assert cookies["sessionid"] == "111:tokA:1700000000:sigA"
    assert cookies["mid"] == "midA"
    assert cookies["csrftoken"]  # bootstrapped, not supplied


@pytest.mark.asyncio
async def test_bootstrap_session_bad_sessionid():
    with pytest.raises(ig.IGError):
        await ig.bootstrap_session("garbage", "midA")


@pytest.mark.asyncio
async def test_bootstrap_session_no_csrf_from_server():
    from tests.conftest import world
    world(nocsrf="111")
    with pytest.raises(ig.IGError):
        await ig.bootstrap_session("111:tokA:1700000000:sigA", "midA")


@pytest.mark.asyncio
async def test_bootstrap_session_dead_session():
    from tests.conftest import world
    world(authfail="111")
    with pytest.raises(ig.IGAuthError):
        await ig.bootstrap_session("111:tokA:1700000000:sigA", "midA")


@pytest.mark.asyncio
async def test_fetch_profile_ok():
    profile = await ig.fetch_profile(ig.parse_cookie_string(COOK_A))
    assert profile.username == "alice"
    assert profile.extra_known is True
    assert profile.email == "a@x.com"


@pytest.mark.asyncio
async def test_fetch_profile_no_scrape():
    world(noscrape="111")
    profile = await ig.fetch_profile(ig.parse_cookie_string(COOK_A))
    assert profile.username == "alice"
    assert profile.extra_known is False


@pytest.mark.asyncio
async def test_fetch_profile_auth_fail():
    world(authfail="111")
    with pytest.raises(ig.IGAuthError):
        await ig.fetch_profile(ig.parse_cookie_string(COOK_A))


@pytest.mark.asyncio
async def test_fetch_profile_missing_ds_user_id():
    with pytest.raises(ig.IGError):
        await ig.fetch_profile({"sessionid": "x"})


@pytest.mark.asyncio
async def test_check_username_available_and_taken():
    cookies = ig.parse_cookie_string(COOK_A)
    ok, _ = await ig.check_username(cookies, "totally_free_name")
    assert ok is True
    ok, why = await ig.check_username(cookies, "bobby")  # held by account B
    assert ok is False


@pytest.mark.asyncio
async def test_network_error_retries_then_raises_igerror(monkeypatch):
    import config
    monkeypatch.setattr(config, "IG_BASE_URL", "http://127.0.0.1:1")  # nothing listens here
    with pytest.raises(ig.IGError):
        await ig.fetch_profile(ig.parse_cookie_string(COOK_A))


@pytest.mark.asyncio
async def test_rate_limit_retries_then_succeeds():
    world(throttle="111:2")  # first 2 calls for this uid get a 429, 3rd goes through
    profile = await ig.fetch_profile(ig.parse_cookie_string(COOK_A))
    assert profile.username == "alice"


@pytest.mark.asyncio
async def test_rate_limit_exhausted_raises_igratelimited():
    world(throttle="111:99")  # never clears within the retry budget
    with pytest.raises(ig.IGRateLimited):
        await ig.fetch_profile(ig.parse_cookie_string(COOK_A))


@pytest.mark.asyncio
async def test_proxy_url_is_actually_used(monkeypatch):
    """Not a proxy-rotation test -- just proof that config.PROXY_URL is really wired into every
    client ig.py builds, not just accepted and ignored. Pointing it at a dead local port should
    make every call fail the way a broken proxy would, even though IG_BASE_URL (the fake server)
    is perfectly reachable on its own."""
    import config
    monkeypatch.setattr(config, "PROXY_URL", "http://127.0.0.1:1")  # nothing listens here
    with pytest.raises(ig.IGError):
        await ig.fetch_profile(ig.parse_cookie_string(COOK_A))


@pytest.mark.asyncio
async def test_change_username_ok_and_blocked():
    cookies = ig.parse_cookie_string(COOK_A)
    profile = await ig.fetch_profile(cookies)
    await ig.change_username(cookies, profile, "alice_new")
    assert ig_state()["users"]["111"]["username"] == "alice_new"

    world(block="nope")
    with pytest.raises(ig.IGError):
        await ig.change_username(cookies, profile, "nope")


@pytest.mark.asyncio
async def test_account_cooldown_blocks_a_repeat_call_without_hitting_instagram(monkeypatch):
    """The self-protection in attempts.py: calling fetch_profile twice for the same account
    inside the cooldown window refuses the second call locally -- it should never even reach the
    fake server. Proven by throttling account 222 so any real request would 429; the cooldown
    must fire before that, from the first call alone."""
    import config
    monkeypatch.setattr(config, "ACCOUNT_ATTEMPT_COOLDOWN_MIN", 5.0)

    cookies = ig.parse_cookie_string(COOK_B)
    await ig.fetch_profile(cookies)  # first call: goes through, and is recorded

    world(throttle="222:99")  # if a second real request were made, it would hang on 429s
    with pytest.raises(ig.IGCooldown):
        await ig.fetch_profile(cookies)


@pytest.mark.asyncio
async def test_account_cooldown_disabled_by_default_setting():
    """ACCOUNT_ATTEMPT_COOLDOWN_MIN=0 (the test-suite default, and a valid real setting) means no
    guard at all -- back-to-back calls for the same account both go through."""
    cookies = ig.parse_cookie_string(COOK_A)
    await ig.fetch_profile(cookies)
    await ig.fetch_profile(cookies)  # would raise IGCooldown if the guard were mistakenly active


@pytest.mark.asyncio
async def test_account_cooldown_clears_once_elapsed(monkeypatch):
    import config
    import attempts
    monkeypatch.setattr(config, "ACCOUNT_ATTEMPT_COOLDOWN_MIN", 5.0)

    cookies = ig.parse_cookie_string(COOK_B)
    await ig.fetch_profile(cookies)
    with pytest.raises(ig.IGCooldown):
        await ig.fetch_profile(cookies)

    # simulate the cooldown window having already passed
    import datetime
    from timeutil import now_ist
    past = (now_ist() - datetime.timedelta(minutes=10)).isoformat()
    attempts.STORE.data["222"] = past
    attempts.STORE.save()

    await ig.fetch_profile(cookies)  # no longer refused
