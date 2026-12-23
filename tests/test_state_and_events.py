"""Tests for StateMachine, EventBus, and CancellationToken primitives."""

from __future__ import annotations

import asyncio

import pytest

from jarvis.core.cancellation import CancellationToken, CancelledError
from jarvis.core.events import Event, EventBus, EventType
from jarvis.core.state import JarvisState, StateMachine


def test_state_machine_transitions() -> None:
    sm = StateMachine()
    seen: list[tuple[JarvisState, str]] = []
    unsub = sm.subscribe(lambda snap: seen.append((snap.state, snap.detail)))

    sm.transition(JarvisState.THINKING, "reasoning", turn_id=1)
    sm.transition(JarvisState.RESEARCHING, "keenable", turn_id=1)
    sm.transition(JarvisState.IDLE)
    unsub()
    sm.transition(JarvisState.SPEAKING, "ignored")

    assert seen == [
        (JarvisState.THINKING, "reasoning"),
        (JarvisState.RESEARCHING, "keenable"),
        (JarvisState.IDLE, ""),
    ]
    assert sm.state == JarvisState.SPEAKING


def test_event_bus_sync_and_async() -> None:
    async def _run() -> None:
        bus = EventBus()
        sync_events: list[Event] = []
        async_events: list[Event] = []

        bus.subscribe(EventType.USER_MESSAGE, sync_events.append)

        async def _handler(ev: Event) -> None:
            async_events.append(ev)

        bus.subscribe_async(EventType.USER_MESSAGE, _handler)
        bus.emit(EventType.USER_MESSAGE, {"text": "hi"}, turn_id=7)
        await asyncio.sleep(0.05)

        assert len(sync_events) == 1
        assert sync_events[0].payload["text"] == "hi"
        assert sync_events[0].turn_id == 7
        assert len(async_events) == 1

    asyncio.run(_run())


def test_cancellation_token_propagation() -> None:
    parent = CancellationToken()
    child = parent.child()
    reasons: list[str] = []
    child.on_cancel(reasons.append)

    parent.cancel("barge_in")
    assert parent.is_cancelled
    assert child.is_cancelled
    assert reasons == ["barge_in"]
    with pytest.raises(CancelledError):
        child.raise_if_cancelled()


def test_cancellation_token_wait_async() -> None:
    async def _run() -> None:
        token = CancellationToken()
        asyncio.get_running_loop().call_later(0.03, lambda: token.cancel("stop"))
        res = await token.wait_async(timeout=1.0)
        assert res is True
        assert token.reason == "stop"

    asyncio.run(_run())
