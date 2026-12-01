"""Tests for the command priority on the serial line."""

from __future__ import annotations

from collections.abc import Callable
import threading
import time

import pytest

from custom_components.elero.transmitter import (
    COMMAND_INFO,
    COMMAND_SEND,
    PAYLOAD_DOWN,
    PAYLOAD_STOP,
    PRIORITY_COMMAND,
    PRIORITY_INFO,
    PRIORITY_STOP,
    EleroError,
    EleroTransmitter,
    PriorityLock,
    bytes_to_channels,
)

from .conftest import DEVICE_PATH, SERIAL_NUMBER, FakeStick


def _wait_for(condition: Callable[[], bool]) -> None:
    deadline = time.monotonic() + 5
    while not condition():
        assert time.monotonic() < deadline, "timed out"
        time.sleep(0.001)


def _waiting(lock: PriorityLock) -> int:
    with lock._cond:
        return len(lock._waiters)


def _start(target: Callable[[], None]) -> threading.Thread:
    thread = threading.Thread(target=target, daemon=True)
    thread.start()
    return thread


def _sent_frames(stick: FakeStick) -> list[tuple[str, int, int | None]]:
    """Return (kind, channel, payload) of the frames after the connect check."""
    frames = []
    for data in stick.commands:
        if data[2] == COMMAND_INFO:
            frames.append(("info", min(bytes_to_channels(data[3], data[4])), None))
        elif data[2] == COMMAND_SEND:
            frames.append(("send", min(bytes_to_channels(data[3], data[4])), data[5]))
    return frames


def test_priority_lock_order() -> None:
    lock = PriorityLock()
    order: list[str] = []
    lock.acquire(PRIORITY_INFO)

    def worker(name: str, priority: int) -> Callable[[], None]:
        def run() -> None:
            with lock.hold(priority):
                order.append(name)

        return run

    threads = []
    for count, (name, priority) in enumerate(
        [
            ("info1", PRIORITY_INFO),
            ("cmd1", PRIORITY_COMMAND),
            ("info2", PRIORITY_INFO),
            ("stop", PRIORITY_STOP),
            ("cmd2", PRIORITY_COMMAND),
        ],
        start=1,
    ):
        threads.append(_start(worker(name, priority)))
        _wait_for(lambda count=count: _waiting(lock) == count)

    lock.release()
    for thread in threads:
        thread.join(5)
    # Most urgent first, the same priority in arrival order.
    assert order == ["stop", "cmd1", "cmd2", "info1", "info2"]


def test_command_overtakes_waiting_queries(stick: FakeStick) -> None:
    transmitter = EleroTransmitter(DEVICE_PATH, SERIAL_NUMBER)
    transmitter.connect()
    stick.commands.clear()
    # Somebody (e.g. a running query) holds the serial line.
    transmitter._lock.acquire(PRIORITY_INFO)

    threads = [_start(lambda: transmitter.info(3))]
    _wait_for(lambda: _waiting(transmitter._lock) == 1)
    threads.append(_start(lambda: transmitter.info(4)))
    _wait_for(lambda: _waiting(transmitter._lock) == 2)
    threads.append(_start(lambda: transmitter.down(5)))
    _wait_for(lambda: _waiting(transmitter._lock) == 3)
    threads.append(_start(lambda: transmitter.stop(6)))
    _wait_for(lambda: _waiting(transmitter._lock) == 4)

    transmitter._lock.release()
    for thread in threads:
        thread.join(5)

    assert _sent_frames(stick) == [
        ("send", 6, PAYLOAD_STOP),
        ("send", 5, PAYLOAD_DOWN),
        ("info", 3, None),
        ("info", 4, None),
    ]


def test_duplicate_query_is_dropped(stick: FakeStick) -> None:
    transmitter = EleroTransmitter(DEVICE_PATH, SERIAL_NUMBER)
    transmitter.connect()
    stick.commands.clear()
    responses: list[str] = []
    transmitter.register_channel(3, lambda resp: responses.append(resp["status"]))
    transmitter._lock.acquire(PRIORITY_INFO)

    first = _start(lambda: transmitter.info(3))
    _wait_for(lambda: _waiting(transmitter._lock) == 1)
    # The same query again while the first one still waits: returns at once.
    transmitter.info(3)
    assert _waiting(transmitter._lock) == 1

    transmitter._lock.release()
    first.join(5)
    assert _sent_frames(stick) == [("info", 3, None)]
    assert len(responses) == 1

    # Once the first query is done, the channel can be queried again.
    transmitter.info(3)
    assert _sent_frames(stick) == [("info", 3, None), ("info", 3, None)]
    assert transmitter._pending_info == set()


def test_query_not_dropped_while_running(stick: FakeStick) -> None:
    """A query that already runs does not swallow the next one."""
    transmitter = EleroTransmitter(DEVICE_PATH, SERIAL_NUMBER)
    transmitter.connect()
    stick.commands.clear()
    started = threading.Event()
    proceed = threading.Event()
    respond = stick.respond

    def slow_respond(data: bytes) -> bytes:
        if data[2] == COMMAND_INFO and not started.is_set():
            started.set()
            proceed.wait(5)
        return respond(data)

    stick.respond = slow_respond  # type: ignore[method-assign]

    first = _start(lambda: transmitter.info(3))
    started.wait(5)
    second = _start(lambda: transmitter.info(3))
    _wait_for(lambda: _waiting(transmitter._lock) == 1)
    proceed.set()
    first.join(5)
    second.join(5)
    assert _sent_frames(stick) == [("info", 3, None), ("info", 3, None)]


def test_command_goes_between_retries(stick: FakeStick) -> None:
    """A query that is retried lets a waiting command go first."""
    transmitter = EleroTransmitter(DEVICE_PATH, SERIAL_NUMBER)
    transmitter.connect()
    stick.commands.clear()
    first_attempt = threading.Event()
    proceed = threading.Event()
    respond = stick.respond

    def flaky_respond(data: bytes) -> bytes:
        if data[2] == COMMAND_INFO and not first_attempt.is_set():
            first_attempt.set()
            proceed.wait(5)
            respond(data)
            return b""  # no answer, the query is repeated
        return respond(data)

    stick.respond = flaky_respond  # type: ignore[method-assign]

    query = _start(lambda: transmitter.info(3))
    first_attempt.wait(5)
    command = _start(lambda: transmitter.down(5))
    _wait_for(lambda: _waiting(transmitter._lock) == 1)
    proceed.set()
    query.join(5)
    command.join(5)
    assert _sent_frames(stick) == [
        ("info", 3, None),
        ("send", 5, PAYLOAD_DOWN),
        ("info", 3, None),
    ]


def test_pending_query_cleared_when_closed(stick: FakeStick) -> None:
    transmitter = EleroTransmitter(DEVICE_PATH, SERIAL_NUMBER)
    transmitter.connect()
    transmitter.close_serial()
    with pytest.raises(EleroError):
        transmitter.info(3)
    assert transmitter._pending_info == set()
