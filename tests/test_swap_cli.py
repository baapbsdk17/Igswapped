"""End-to-end proof that tools/swap_cli.py actually drives a real swap through ig.py/sessions.py/
swap.py -- the exact same backend the Telegram bot uses -- with nothing but stdin answers, no
Telegram, no bot token, no server. This is what you'd run in Termux on a phone."""
import sys

import pytest

sys.path.insert(0, "tools")
import swap_cli  # noqa: E402

SID_A = "111:tokA:1700000000:sigA"
SID_B = "222:tokB:1700000000:sigB"


@pytest.mark.asyncio
async def test_cli_runs_a_full_swap(monkeypatch, capsys):
    answers = iter([SID_A, "midA", SID_B, "midB", "yes"])
    monkeypatch.setattr(swap_cli, "ask", lambda prompt: _next(answers))

    await swap_cli.main()

    out = capsys.readouterr().out
    assert "acc1 verified: @alice" in out
    assert "acc2 verified: @bobby" in out
    assert "Swap complete: acc1 ↔ acc2 now hold @bobby and @alice." in out


@pytest.mark.asyncio
async def test_cli_cancels_without_changing_anything(monkeypatch, capsys):
    answers = iter([SID_A, "midA", SID_B, "midB", "no"])
    monkeypatch.setattr(swap_cli, "ask", lambda prompt: _next(answers))

    await swap_cli.main()

    out = capsys.readouterr().out
    assert "Cancelled -- nothing was changed." in out
    assert "Swap complete" not in out


async def _next(it):
    return next(it)
