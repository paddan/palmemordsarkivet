"""Svar som skrivs i bakgrunden överlever att sidan slutar köras."""

from __future__ import annotations

import asyncio
import threading

import pytest

from live_answer import LiveAnswer, current


def test_result_and_text_are_available_after_the_starter_is_gone():
    release = threading.Event()

    async def work(live):
        live.markdown("halva")
        while not release.is_set():
            await asyncio.sleep(0.01)
        live.markdown("hela")
        return 7

    live = LiveAnswer.start(work)
    assert not live.wait(0.05)
    release.set()
    assert live.wait(5)
    assert (live.text, live.result()) == ("hela", 7)


def test_status_steps_are_collected():
    async def work(live):
        live.write("söker")
        live.update(label="klart", state="complete", expanded=False)

    live = LiveAnswer.start(work)
    assert live.wait(5)
    assert (live.steps, live.label, live.state) == (["söker"], "klart", "complete")


def test_error_is_raised_by_result():
    async def work(live):
        raise ValueError("trasigt")

    live = LiveAnswer.start(work)
    assert live.wait(5)
    with pytest.raises(ValueError, match="trasigt"):
        live.result()


def test_cancel_stops_waiting_work_even_when_it_catches_exceptions():
    async def work(live):
        try:
            await asyncio.sleep(60)
        except Exception:  # noqa: BLE001
            return "fångad"

    live = LiveAnswer.start(work)
    live.cancel()
    assert live.wait(5)
    assert live.cancelled


def test_current_is_only_set_inside_the_work():
    async def work(live):
        return current() is live

    live = LiveAnswer.start(work)
    assert live.wait(5)
    assert live.result() is True
    assert current() is None
