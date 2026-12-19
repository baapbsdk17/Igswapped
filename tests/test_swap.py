import pytest

import ig
import sessions
import swap
from tests.conftest import ig_state, world

SID_A = "111:tokA:1700000000:sigA"
SID_B = "222:tokB:1700000000:sigB"
MID_A = "midA"
MID_B = "midB"


async def _seed():
    sessions.put("acc1", await ig.bootstrap_session(SID_A, MID_A), "alice", added_by=1000)
    sessions.put("acc2", await ig.bootstrap_session(SID_B, MID_B), "bobby", added_by=1000)


async def _collect(label_a, label_b, uid=1000):
    lines = []

    async def on_step(text):
        lines.append(text)

    result = await swap.run(label_a, label_b, uid, on_step)
    return result, lines


@pytest.mark.asyncio
async def test_preview_shows_both_usernames():
    await _seed()
    pa, pb = await swap.preview("acc1", "acc2")
    assert pa.username == "alice"
    assert pb.username == "bobby"


@pytest.mark.asyncio
async def test_preview_rejects_same_account():
    cookies = await ig.bootstrap_session(SID_A, MID_A)
    sessions.put("acc1", cookies, "alice", added_by=1000)
    sessions.put("acc1_dup", cookies, "alice", added_by=1000)
    with pytest.raises(swap.SwapError):
        await swap.preview("acc1", "acc1_dup")


@pytest.mark.asyncio
async def test_successful_swap_exchanges_usernames():
    await _seed()
    result, lines = await _collect("acc1", "acc2")
    assert "complete" in result.lower()
    st = ig_state()
    assert st["users"]["111"]["username"] == "bobby"
    assert st["users"]["222"]["username"] == "alice"
    assert sessions.get("acc1")["username"] == "bobby"
    assert sessions.get("acc2")["username"] == "alice"
    assert any("holding name" in l for l in lines)
    assert any(l.startswith("✅") for l in lines)


@pytest.mark.asyncio
async def test_rollback_when_second_account_rejects_the_name():
    await _seed()
    # check_username says @alice is free, but acc2's own edit submission is specifically
    # rejected for it (e.g. a race with the real Instagram) — acc1's revert is unaffected.
    world(rejectedit="alice:222")
    result, lines = await _collect("acc1", "acc2")
    assert "restored" in result.lower()
    st = ig_state()
    assert st["users"]["111"]["username"] == "alice"   # restored
    assert st["users"]["222"]["username"] == "bobby"   # untouched
    assert sessions.get("acc1")["username"] == "alice"
    assert any("rolling back" in l.lower() or "restored" in l.lower() for l in lines)


@pytest.mark.asyncio
async def test_stuck_message_when_rollback_itself_fails():
    await _seed()
    # acc2 is rejected for @alice, AND acc1 can't get its own name back either —
    # the final message must say it's stuck, never falsely claim it was restored.
    world(rejectedit="alice:222")
    world(rejectedit="alice:111")
    result, lines = await _collect("acc1", "acc2")
    assert "stuck" in result.lower()
    assert "restored to @alice" not in result.lower()
    st = ig_state()
    assert st["users"]["111"]["username"].startswith("tmp_")
    assert st["users"]["222"]["username"] == "bobby"


@pytest.mark.asyncio
async def test_waits_out_a_grace_period_before_freeing():
    await _seed()
    world(grace="alice:2")  # "not yet free" twice, then available
    result, lines = await _collect("acc1", "acc2")
    assert "complete" in result.lower()
    assert ig_state()["users"]["222"]["username"] == "alice"


@pytest.mark.asyncio
async def test_partial_result_when_grace_never_clears():
    await _seed()
    world(grace="bobby:999")  # acc1 can never reclaim @bobby's old name after step 2
    result, lines = await _collect("acc1", "acc2")
    assert "partial" in result.lower()
    st = ig_state()
    assert st["users"]["222"]["username"] == "alice"          # step 2 still succeeded
    assert st["users"]["111"]["username"].startswith("tmp_")  # acc1 stuck on holding name


@pytest.mark.asyncio
async def test_dead_session_raises_before_anything_changes():
    await _seed()
    world(authfail="111")
    with pytest.raises(swap.SwapError):
        await swap.preview("acc1", "acc2")
    with pytest.raises(swap.SwapError):
        async def on_step(_t):
            pass
        await swap.run("acc1", "acc2", 1000, on_step)
    assert ig_state()["users"]["222"]["username"] == "bobby"  # acc2 was never touched


@pytest.mark.asyncio
async def test_unknown_label_raises():
    with pytest.raises(swap.SwapError):
        await swap.preview("ghost1", "ghost2")


@pytest.mark.asyncio
async def test_cooldown_set_after_a_swap_attempt(monkeypatch):
    import config
    monkeypatch.setattr(config, "SWAP_COOLDOWN_MIN", 10.0)
    await _seed()
    assert sessions.cooldown_left("acc1") == 0  # never swapped yet
    await _collect("acc1", "acc2")
    left_a, left_b = sessions.cooldown_left("acc1"), sessions.cooldown_left("acc2")
    assert 0 < left_a <= 600
    assert 0 < left_b <= 600


@pytest.mark.asyncio
async def test_cooldown_disabled_by_default_in_tests():
    await _seed()
    await _collect("acc1", "acc2")
    assert sessions.cooldown_left("acc1") == 0  # SWAP_COOLDOWN_MIN=0 in the test env


@pytest.mark.asyncio
async def test_jobs_list_by_status_after_a_run():
    import jobs
    await _seed()
    assert jobs.list_by_status("done") == []
    await _collect("acc1", "acc2")
    done = jobs.list_by_status("done")
    assert len(done) == 1
    assert done[0]["label_a"] == "acc1" and done[0]["label_b"] == "acc2"
    assert jobs.list_by_status("running") == []  # must not be left stuck at "running"
