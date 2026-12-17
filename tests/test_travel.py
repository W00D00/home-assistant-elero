"""Tests for the time based position estimate of Elero covers."""

from __future__ import annotations

import logging
from types import SimpleNamespace
from typing import Any

import pytest
from pytest_homeassistant_custom_component.common import (
    MockConfigEntry,
    mock_restore_cache,
)

from homeassistant.components.cover import (
    ATTR_CURRENT_POSITION,
    ATTR_POSITION,
    DOMAIN as COVER_DOMAIN,
    CoverEntityFeature,
    CoverState,
)
from homeassistant.const import (
    ATTR_ENTITY_ID,
    ATTR_SUPPORTED_FEATURES,
    SERVICE_CLOSE_COVER,
    SERVICE_OPEN_COVER,
    SERVICE_SET_COVER_POSITION,
    SERVICE_STOP_COVER,
)
from homeassistant.core import HomeAssistant, State
from homeassistant.exceptions import HomeAssistantError

from custom_components.elero import (
    cover as cover_module,
    transmitter as transmitter_module,
)
from custom_components.elero.const import (
    CONF_TRAVEL_MIDPOINT,
    CONF_TRAVEL_MIDPOINT_UP,
    CONF_TRAVEL_TIME_DOWN,
    CONF_TRAVEL_TIME_UP,
)
from custom_components.elero.transmitter import (
    COMMAND_INFO,
    COMMAND_SEND,
    PAYLOAD_DOWN,
    PAYLOAD_STOP,
    PAYLOAD_UP,
)
from custom_components.elero.travel import (
    DIRECTION_DOWN,
    DIRECTION_UP,
    TravelCalculator,
)

from .conftest import (
    STATUS_BOTTOM,
    STATUS_MOVING_UP,
    STATUS_STOPPED_UNDEFINED,
    STATUS_TILT,
    STATUS_TOP,
    FakeStick,
    cover_options,
    elero_entry,
    group_options,
)

COVER = "cover.living_room"


def test_calculator() -> None:
    travel = TravelCalculator(20, 10)
    assert travel.position(0) is None
    travel.set_position(0)
    travel.start(DIRECTION_UP, 100)
    assert travel.is_traveling
    assert travel.position(105) == 25
    assert travel.position(130) == 100  # never beyond the end position
    travel.stop(108)
    assert not travel.is_traveling
    assert travel.position(200) == 40
    travel.start(DIRECTION_DOWN, 200)
    assert travel.position(202) == 20
    assert travel.position(300) == 0
    assert travel.travel_time(0, 40) == 8
    assert travel.travel_time(100, 25) == 7.5
    # An unknown position stays unknown while moving.
    travel.set_position(None)
    travel.start(DIRECTION_UP, 0)
    assert travel.position(5) is None


def test_calculator_midpoint() -> None:
    """A roller shutter at 33 % after half of the travel time."""
    travel = TravelCalculator(20, 20, midpoint=33)
    travel.set_position(100)
    travel.start(DIRECTION_DOWN, 0)
    assert travel.position(10) == pytest.approx(33)
    assert travel.position(5) == pytest.approx(66.5)
    assert travel.position(15) == pytest.approx(16.5)
    # The same curve on the way up, and for the time to a position.
    travel.set_position(0)
    travel.start(DIRECTION_UP, 0)
    assert travel.position(10) == pytest.approx(33)
    assert travel.travel_time(100, 33) == pytest.approx(10)
    assert travel.travel_time(100, 50) == pytest.approx(10 * 50 / 67)
    travel.set_position(50)
    assert travel.position(0) == pytest.approx(50)


def _entry(
    up: float = 20,
    down: float = 10,
    midpoint: int | None = None,
    midpoint_up: int | None = None,
) -> MockConfigEntry:
    cover = cover_options(1, "Living room", features=["up", "down", "stop"])
    cover[CONF_TRAVEL_TIME_UP] = up
    cover[CONF_TRAVEL_TIME_DOWN] = down
    if midpoint is not None:
        cover[CONF_TRAVEL_MIDPOINT] = midpoint
    if midpoint_up is not None:
        cover[CONF_TRAVEL_MIDPOINT_UP] = midpoint_up
    return elero_entry([cover])


async def _setup(hass: HomeAssistant, entry: MockConfigEntry) -> None:
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done(wait_background_tasks=True)


class Clock:
    """The event loop clock, moved by the tests."""

    def __init__(self, hass: HomeAssistant) -> None:
        self.now = hass.loop.time()


@pytest.fixture
def clock(hass: HomeAssistant, monkeypatch: pytest.MonkeyPatch) -> Clock:
    clock = Clock(hass)
    monkeypatch.setattr(hass.loop, "time", lambda: clock.now)
    return clock


async def _wait(hass: HomeAssistant, clock: Clock, seconds: float) -> None:
    """Let time pass in steps of 0.1 seconds (estimate and timers)."""
    for _ in range(round(seconds * 10)):
        clock.now += 0.1
        await hass.async_block_till_done(wait_background_tasks=True)


def _near(hass: HomeAssistant, expected: int) -> bool:
    """Return True if the estimate is within 1% (timers fire in 0.1 s steps)."""
    position = _position(hass)
    return position is not None and abs(position - expected) <= 1


async def _call(hass: HomeAssistant, service: str, **data: Any) -> None:
    await hass.services.async_call(
        COVER_DOMAIN, service, {ATTR_ENTITY_ID: COVER, **data}, blocking=True
    )
    await hass.async_block_till_done(wait_background_tasks=True)


def _payloads(stick: FakeStick) -> list[int]:
    return [frame[5] for frame in stick.commands if frame[2] == COMMAND_SEND]


def _position(hass: HomeAssistant) -> int | None:
    """Return the estimate now (the state is written once a second)."""
    entity = hass.data["entity_components"][COVER_DOMAIN].get_entity(COVER)
    entity._apply_travel()
    entity.async_write_ha_state()
    return hass.states.get(COVER).attributes.get(ATTR_CURRENT_POSITION)


async def test_set_position_up(
    hass: HomeAssistant, stick: FakeStick, clock: Clock
) -> None:
    """UP, then STOP when the estimate reaches the position."""
    stick.status[1] = STATUS_BOTTOM
    await _setup(hass, _entry())
    state = hass.states.get(COVER)
    assert state.state == CoverState.CLOSED
    assert state.attributes[ATTR_SUPPORTED_FEATURES] & CoverEntityFeature.SET_POSITION
    assert _position(hass) == 0

    await _call(hass, SERVICE_SET_COVER_POSITION, **{ATTR_POSITION: 40})
    assert _payloads(stick) == [PAYLOAD_UP]
    assert hass.states.get(COVER).state == CoverState.OPENING

    await _wait(hass, clock, 5)
    assert _near(hass, 25)
    assert hass.states.get(COVER).state == CoverState.OPENING

    await _wait(hass, clock, 4)
    assert _payloads(stick) == [PAYLOAD_UP, PAYLOAD_STOP]
    assert _near(hass, 40)
    assert hass.states.get(COVER).state == CoverState.OPEN

    # The receiver reports "stopped in an undefined position": it stays.
    await _wait(hass, clock, 5)
    assert _near(hass, 40)


async def test_set_position_down(
    hass: HomeAssistant, stick: FakeStick, clock: Clock
) -> None:
    await _setup(hass, _entry())
    assert _position(hass) == 100
    await _call(hass, SERVICE_SET_COVER_POSITION, **{ATTR_POSITION: 25})
    assert _payloads(stick) == [PAYLOAD_DOWN]
    assert hass.states.get(COVER).state == CoverState.CLOSING
    await _wait(hass, clock, 8)
    assert _payloads(stick) == [PAYLOAD_DOWN, PAYLOAD_STOP]
    assert _near(hass, 25)


async def test_set_position_ends_without_stop(
    hass: HomeAssistant, stick: FakeStick, clock: Clock
) -> None:
    """0 and 100 are the end positions: no STOP."""
    await _setup(hass, _entry())
    await _call(hass, SERVICE_SET_COVER_POSITION, **{ATTR_POSITION: 0})
    await _wait(hass, clock, 6)
    assert _near(hass, 40)
    stick.status[1] = STATUS_BOTTOM
    await _wait(hass, clock, 6)
    assert _payloads(stick) == [PAYLOAD_DOWN]
    assert _position(hass) == 0
    assert hass.states.get(COVER).state == CoverState.CLOSED

    await _call(hass, SERVICE_SET_COVER_POSITION, **{ATTR_POSITION: 100})
    assert _payloads(stick) == [PAYLOAD_DOWN, PAYLOAD_UP]


async def test_new_command_cancels_timed_stop(
    hass: HomeAssistant, stick: FakeStick, clock: Clock
) -> None:
    await _setup(hass, _entry())
    await _call(hass, SERVICE_SET_COVER_POSITION, **{ATTR_POSITION: 50})
    await _wait(hass, clock, 2)
    await _call(hass, SERVICE_OPEN_COVER)
    await _wait(hass, clock, 10)
    assert _payloads(stick) == [PAYLOAD_DOWN, PAYLOAD_UP]


async def test_stop_while_moving(
    hass: HomeAssistant, stick: FakeStick, clock: Clock
) -> None:
    stick.status[1] = STATUS_BOTTOM
    await _setup(hass, _entry())
    await _call(hass, SERVICE_OPEN_COVER)
    await _wait(hass, clock, 5)
    await _call(hass, SERVICE_STOP_COVER)
    assert _near(hass, 25)
    assert hass.states.get(COVER).state == CoverState.OPEN
    # From there, a position is reached by moving down.
    await _call(hass, SERVICE_SET_COVER_POSITION, **{ATTR_POSITION: 10})
    await _wait(hass, clock, 2)
    assert _payloads(stick) == [PAYLOAD_UP, PAYLOAD_STOP, PAYLOAD_DOWN, PAYLOAD_STOP]
    assert _near(hass, 10)


async def test_open_when_open(
    hass: HomeAssistant, stick: FakeStick, clock: Clock
) -> None:
    """The first poll after UP reports the top: the movement ends there."""
    await _setup(hass, _entry())
    await _call(hass, SERVICE_OPEN_COVER)
    stick.status[1] = STATUS_TOP
    await _wait(hass, clock, 2.5)
    assert hass.states.get(COVER).state == CoverState.OPEN
    assert _position(hass) == 100


async def test_remote_movement_position_unknown(
    hass: HomeAssistant, stick: FakeStick, clock: Clock
) -> None:
    """Moved by a remote: the start is unknown until the next end position."""
    stick.status[1] = STATUS_BOTTOM
    await _setup(hass, _entry())
    stick.status[1] = STATUS_MOVING_UP
    await _wait(hass, clock, 61)
    assert hass.states.get(COVER).state == CoverState.OPENING
    assert _position(hass) is None
    stick.status[1] = STATUS_STOPPED_UNDEFINED
    await _wait(hass, clock, 3)
    assert hass.states.get(COVER).state == CoverState.OPEN
    assert _position(hass) is None
    with pytest.raises(HomeAssistantError) as err:
        await _call(hass, SERVICE_SET_COVER_POSITION, **{ATTR_POSITION: 50})
    assert err.value.translation_key == "position_unknown"
    # Opening and closing still work, and the end position is known again.
    await _call(hass, SERVICE_CLOSE_COVER)
    stick.status[1] = STATUS_BOTTOM
    await _wait(hass, clock, 6)
    assert _position(hass) == 0


async def test_programmed_position(
    hass: HomeAssistant, stick: FakeStick, clock: Clock
) -> None:
    """The ventilation position shows its configured percentage."""
    stick.status[1] = STATUS_TILT
    await _setup(hass, _entry())
    assert _near(hass, 25)


async def test_one_travel_time_for_both_directions(
    hass: HomeAssistant, stick: FakeStick, clock: Clock
) -> None:
    entry = _entry(up=0, down=10)
    await _setup(hass, entry)
    travel = entry.runtime_data.covers[1]._travel
    assert (travel.travel_time_up, travel.travel_time_down) == (10, 10)


async def test_without_travel_time(hass: HomeAssistant, stick: FakeStick) -> None:
    """Without travel times nothing changes."""
    entry = _entry(up=0, down=0)
    await _setup(hass, entry)
    assert entry.runtime_data.covers[1]._travel is None
    features = hass.states.get(COVER).attributes[ATTR_SUPPORTED_FEATURES]
    assert not features & CoverEntityFeature.SET_POSITION


async def test_restore_position(hass: HomeAssistant, stick: FakeStick) -> None:
    """After a restart, a cover stopped in between keeps its position."""
    mock_restore_cache(
        hass, [State(COVER, CoverState.OPEN, {ATTR_CURRENT_POSITION: 37})]
    )
    stick.status[1] = STATUS_STOPPED_UNDEFINED
    await _setup(hass, _entry())
    assert _near(hass, 37)


async def test_restore_ignored_in_end_position(
    hass: HomeAssistant, stick: FakeStick
) -> None:
    mock_restore_cache(
        hass, [State(COVER, CoverState.OPEN, {ATTR_CURRENT_POSITION: 37})]
    )
    stick.status[1] = STATUS_TOP
    await _setup(hass, _entry())
    assert _position(hass) == 100


async def test_group_command_moves_member_estimate(
    hass: HomeAssistant, stick: FakeStick, clock: Clock
) -> None:
    """A group command is followed by the estimate of its members."""
    stick.status[1] = STATUS_BOTTOM
    cover = cover_options(1, "Living room", features=["up", "down", "stop"])
    cover[CONF_TRAVEL_TIME_UP] = 20
    entry = elero_entry(
        [cover, cover_options(2, "Kitchen")],
        [group_options("g1", "Ground floor", [1, 2], ["up", "down", "stop"])],
    )
    await _setup(hass, entry)
    await hass.services.async_call(
        COVER_DOMAIN,
        SERVICE_OPEN_COVER,
        {ATTR_ENTITY_ID: "cover.ground_floor"},
        blocking=True,
    )
    await _wait(hass, clock, 5)
    assert _near(hass, 25)


async def test_set_position_with_midpoint(
    hass: HomeAssistant, stick: FakeStick, clock: Clock
) -> None:
    """With midpoint 33, 33 % is reached after half of the travel time."""
    await _setup(hass, _entry(up=20, down=20, midpoint=33))
    await _call(hass, SERVICE_SET_COVER_POSITION, **{ATTR_POSITION: 33})
    await _wait(hass, clock, 9.8)
    assert _payloads(stick) == [PAYLOAD_DOWN]
    await _wait(hass, clock, 0.4)
    assert _payloads(stick) == [PAYLOAD_DOWN, PAYLOAD_STOP]
    assert _near(hass, 33)


async def test_estimate_follows_write_time(
    hass: HomeAssistant,
    stick: FakeStick,
    clock: Clock,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The stick answers 0.8 s after a command (issue #90).

    The motor acts when the telegram is written, so the estimate starts and
    stops at the write times and the timed STOP is written when the cover is
    at the position, not one answer time later.
    """
    fake_time = SimpleNamespace(monotonic=lambda: clock.now)
    monkeypatch.setattr(transmitter_module, "time", fake_time)
    monkeypatch.setattr(cover_module, "time", fake_time)
    written: list[tuple[int, float]] = []
    respond = stick.respond

    def slow_respond(data: bytes) -> bytes:
        if data[2] == COMMAND_SEND:
            written.append((data[5], clock.now))
            clock.now += 0.8
        return respond(data)

    monkeypatch.setattr(stick, "respond", slow_respond)
    stick.status[1] = STATUS_BOTTOM
    await _setup(hass, _entry())

    start = clock.now
    await _call(hass, SERVICE_SET_COVER_POSITION, **{ATTR_POSITION: 40})
    # Up 20 s: 40 % after 8 s from the write, the answer came at 0.8 s.
    assert _near(hass, 4)
    await _wait(hass, clock, 7.3)
    assert [payload for payload, _ in written] == [PAYLOAD_UP, PAYLOAD_STOP]
    assert written[1][1] - start == pytest.approx(8.0, abs=0.15)
    # The STOP answer arrived 0.8 s later: the estimate stopped at the write.
    assert _near(hass, 40)
    await _wait(hass, clock, 3)
    assert _near(hass, 40)


async def test_no_status_query_right_before_timed_stop(
    hass: HomeAssistant, stick: FakeStick, clock: Clock
) -> None:
    """A query due shortly before a timed STOP waits until the STOP is out.

    A query holds the serial line until the receiver answers, so the STOP
    would be late (issue #90).
    """
    stick.status[1] = STATUS_BOTTOM
    await _setup(hass, _entry())
    coordinator = hass.config_entries.async_entries("elero")[0].runtime_data.coordinator
    await _call(hass, SERVICE_SET_COVER_POSITION, **{ATTR_POSITION: 40})
    # The STOP is due 8 s after UP.
    await _wait(hass, clock, 6.5)
    stick.commands.clear()
    hass.async_create_task(coordinator.async_poll_channel(1))
    await _wait(hass, clock, 1.0)
    assert not stick.commands  # the query waits
    await _wait(hass, clock, 1.0)
    kinds = [
        (frame[2], frame[5] if frame[2] == COMMAND_SEND else None)
        for frame in stick.commands
    ]
    assert kinds[0] == (COMMAND_SEND, PAYLOAD_STOP)
    assert COMMAND_INFO in [kind for kind, _ in kinds[1:]]
    # Without a timed STOP ahead, queries are not held back.
    stick.commands.clear()
    hass.async_create_task(coordinator.async_poll_channel(1))
    await hass.async_block_till_done(wait_background_tasks=True)
    assert [frame[2] for frame in stick.commands] == [COMMAND_INFO]


async def test_polling_cycle_skips_queries_before_timed_stop(
    hass: HomeAssistant, stick: FakeStick, clock: Clock
) -> None:
    """The 60 second cycle leaves the line free shortly before a STOP."""
    await _setup(hass, _entry())
    coordinator = hass.config_entries.async_entries("elero")[0].runtime_data.coordinator
    coordinator.async_set_stop_deadline(1, clock.now + 1.0)
    stick.commands.clear()
    await coordinator.async_refresh()
    assert not stick.commands
    coordinator.async_set_stop_deadline(1, None)
    await coordinator.async_refresh()
    assert [frame[2] for frame in stick.commands] == [COMMAND_INFO]


async def test_late_moving_report_after_stop(
    hass: HomeAssistant, stick: FakeStick, clock: Clock
) -> None:
    """A poll right after STOP may still report moving (issue #90).

    It does not restart the estimate; a later movement (remote) does.
    """
    stick.status[1] = STATUS_BOTTOM
    await _setup(hass, _entry())
    await _call(hass, SERVICE_OPEN_COVER)
    await _wait(hass, clock, 5)
    await _call(hass, SERVICE_STOP_COVER)
    assert _near(hass, 25)
    coordinator = hass.config_entries.async_entries("elero")[0].runtime_data.coordinator
    # The receiver lags: the first poll after STOP still reports moving up.
    stick.status[1] = STATUS_MOVING_UP
    await coordinator.async_poll_channel(1)
    await _wait(hass, clock, 2)
    assert _near(hass, 25)
    stick.status[1] = STATUS_STOPPED_UNDEFINED
    await _wait(hass, clock, 3)
    assert _near(hass, 25)


async def test_timed_stop_debug_log(
    hass: HomeAssistant,
    stick: FakeStick,
    clock: Clock,
    caplog: pytest.LogCaptureFixture,
) -> None:
    """The timing of a timed STOP is in the debug log (issue #90)."""
    caplog.set_level(logging.DEBUG, logger="custom_components.elero")
    stick.status[1] = STATUS_BOTTOM
    await _setup(hass, _entry())
    await _call(hass, SERVICE_SET_COVER_POSITION, **{ATTR_POSITION: 40})
    await _wait(hass, clock, 8.2)
    assert "set position 40.0 from 0.0 (100 = top), up for 8.00 s" in caplog.text
    assert "timed stop, timer" in caplog.text
    assert "timed stop written" in caplog.text
    assert "target 40.0" in caplog.text
    assert "waited 0.00 s for the line" in caplog.text


def test_calculator_midpoint_per_direction() -> None:
    """Up: 60 % after half of the time, down: 33 %."""
    travel = TravelCalculator(20, 20, midpoint=33, midpoint_up=60)
    travel.set_position(0)
    travel.start(DIRECTION_UP, 0)
    assert travel.position(10) == pytest.approx(60)
    travel.stop(10)
    assert travel.position(50) == pytest.approx(60)
    # Turning back: the down curve takes over from the same position.
    travel.start(DIRECTION_DOWN, 50)
    assert travel.position(50) == pytest.approx(60)
    assert travel.position(70) == pytest.approx(0)
    travel.set_position(100)
    travel.start(DIRECTION_DOWN, 0)
    assert travel.position(10) == pytest.approx(33)
    # The time to a position follows the curve of the direction.
    assert travel.travel_time(0, 60) == pytest.approx(10)
    assert travel.travel_time(100, 33) == pytest.approx(10)
    # 0 or None: the same as down.
    travel.midpoint_up = 0
    assert travel.travel_time(0, 33) == pytest.approx(10)


async def test_set_position_with_midpoint_up(
    hass: HomeAssistant, stick: FakeStick, clock: Clock
) -> None:
    """From closed to 50 % with a curve of its own on the way up."""
    stick.status[1] = STATUS_BOTTOM
    await _setup(hass, _entry(up=20, down=20, midpoint=33, midpoint_up=60))
    await _call(hass, SERVICE_SET_COVER_POSITION, **{ATTR_POSITION: 60})
    await _wait(hass, clock, 9.8)
    assert _payloads(stick) == [PAYLOAD_UP]
    await _wait(hass, clock, 0.4)
    assert _payloads(stick) == [PAYLOAD_UP, PAYLOAD_STOP]
    assert _near(hass, 60)


async def test_estimate_from_first_unanswered_attempt(
    hass: HomeAssistant,
    stick: FakeStick,
    clock: Clock,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The answer to the first DOWN is lost, the retry is answered (#90).

    The receiver most likely moved on the first telegram, so the estimate
    starts at its write time and the STOP is not 2 s late.
    """
    fake_time = SimpleNamespace(monotonic=lambda: clock.now)
    monkeypatch.setattr(transmitter_module, "time", fake_time)
    monkeypatch.setattr(cover_module, "time", fake_time)
    written: list[tuple[int, float]] = []
    respond = stick.respond
    lost = {"down": True}

    def lossy_respond(data: bytes) -> bytes:
        response = respond(data)
        if data[2] == COMMAND_SEND:
            written.append((data[5], clock.now))
            if data[5] == PAYLOAD_DOWN and lost["down"]:
                lost["down"] = False
                clock.now += 2.0  # the serial timeout
                return b""
            clock.now += 0.1
        return response

    monkeypatch.setattr(stick, "respond", lossy_respond)
    await _setup(hass, _entry(up=20, down=20))

    start = clock.now
    await _call(hass, SERVICE_SET_COVER_POSITION, **{ATTR_POSITION: 60})
    # Down 20 s: 40 % take 8 s from the first write; 2.1 s are gone.
    assert [payload for payload, _ in written] == [PAYLOAD_DOWN, PAYLOAD_DOWN]
    assert _near(hass, 90)
    await _wait(hass, clock, 6.0)
    assert written[-1][0] == PAYLOAD_STOP
    assert written[-1][1] - start == pytest.approx(8.0, abs=0.15)
    assert _near(hass, 60)


async def test_stop_now_when_target_passed_during_send(
    hass: HomeAssistant,
    stick: FakeStick,
    clock: Clock,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A short move whose target is passed before DOWN returns (#90).

    The first answer is lost: after the 2 s timeout and the retry the
    estimate is already below the target, so STOP goes out at once instead
    of after the time from the other side.
    """
    fake_time = SimpleNamespace(monotonic=lambda: clock.now)
    monkeypatch.setattr(transmitter_module, "time", fake_time)
    monkeypatch.setattr(cover_module, "time", fake_time)
    written: list[tuple[int, float]] = []
    respond = stick.respond
    lost = {"down": True}

    def lossy_respond(data: bytes) -> bytes:
        response = respond(data)
        if data[2] == COMMAND_SEND:
            written.append((data[5], clock.now))
            if data[5] == PAYLOAD_DOWN and lost["down"]:
                lost["down"] = False
                clock.now += 2.0
                return b""
            clock.now += 0.1
        return response

    monkeypatch.setattr(stick, "respond", lossy_respond)
    await _setup(hass, _entry(up=20, down=20))
    # 100 -> 95 takes 1 s; the DOWN returns after 2.1 s.
    start = clock.now
    await _call(hass, SERVICE_SET_COVER_POSITION, **{ATTR_POSITION: 95})
    await _wait(hass, clock, 0.2)
    assert [payload for payload, _ in written] == [
        PAYLOAD_DOWN,
        PAYLOAD_DOWN,
        PAYLOAD_STOP,
    ]
    assert written[-1][1] - start < 2.4
    assert _near(hass, 89)


async def test_query_retry_waits_for_timed_stop(
    hass: HomeAssistant,
    stick: FakeStick,
    clock: Clock,
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
) -> None:
    """A status query retry does not start right before a timed STOP (#90).

    The query starts before the guard, but its answer is lost: the retry
    would hold the serial line for another 2 s when the STOP is due.
    """
    caplog.set_level(logging.DEBUG, logger="custom_components.elero")
    fake_time = SimpleNamespace(monotonic=lambda: clock.now)
    monkeypatch.setattr(transmitter_module, "time", fake_time)
    monkeypatch.setattr(cover_module, "time", fake_time)
    written: list[tuple[int, int | None, float]] = []
    respond = stick.respond
    lose = {"info": 0}

    def lossy_respond(data: bytes) -> bytes:
        response = respond(data)
        written.append(
            (data[2], data[5] if data[2] == COMMAND_SEND else None, clock.now)
        )
        if data[2] == COMMAND_INFO and lose["info"] > 0:
            lose["info"] -= 1
            clock.now += 2.0  # the serial timeout
            return b""
        clock.now += 0.1
        return response

    monkeypatch.setattr(stick, "respond", lossy_respond)
    await _setup(hass, _entry(up=20, down=20))
    coordinator = hass.config_entries.async_entries("elero")[0].runtime_data.coordinator

    start = clock.now
    await _call(hass, SERVICE_SET_COVER_POSITION, **{ATTR_POSITION: 60})
    # Down 20 s: the STOP is due 8 s after the DOWN write.
    await _wait(hass, clock, 4.7)
    written.clear()
    # 3.2 s before the STOP: the query may start, but no answer comes.
    lose["info"] = 2
    hass.async_create_task(coordinator.async_poll_channel(1))
    await _wait(hass, clock, 3.5)
    sent = [(kind, payload) for kind, payload, _ in written]
    assert sent[:2] == [(COMMAND_INFO, None), (COMMAND_SEND, PAYLOAD_STOP)]
    assert written[1][2] - start == pytest.approx(8.0, abs=0.15)
    assert _near(hass, 60)
    assert "Deferred 'Info'" in caplog.text
    # The receiver is asked again after the STOP and stays available.
    await _wait(hass, clock, 1.0)
    assert (COMMAND_INFO, None) in [(kind, payload) for kind, payload, _ in written[2:]]
    assert hass.states.get(COVER).state != "unavailable"


async def test_guard_lasts_until_stop_is_sent(
    hass: HomeAssistant,
    stick: FakeStick,
    clock: Clock,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """An overdue STOP still holds the queries back until it is sent (#90).

    An old STOP that ends late does not forget a newer deadline.
    """
    monkeypatch.setattr(
        transmitter_module, "time", SimpleNamespace(monotonic=lambda: clock.now)
    )
    await _setup(hass, _entry())
    coordinator = hass.config_entries.async_entries("elero")[0].runtime_data.coordinator
    transmitter = coordinator.transmitter
    old = coordinator.async_set_stop_deadline(1, clock.now + 1.0)
    clock.now += 3.0  # 2 s overdue, the line was busy
    stick.commands.clear()
    await coordinator.async_refresh()
    assert not stick.commands
    assert transmitter.stop_guard() is not None
    # A new set position, then the old STOP ends: the new deadline stays.
    new = coordinator.async_set_stop_deadline(1, clock.now + 1.0)
    coordinator.async_set_stop_deadline(1, None, old)
    await coordinator.async_refresh()
    assert not stick.commands
    coordinator.async_set_stop_deadline(1, None, new)
    assert transmitter.stop_guard() is None
    await coordinator.async_refresh()
    assert [frame[2] for frame in stick.commands] == [COMMAND_INFO]
    # A STOP that never ends does not stop the queries for good.
    coordinator.async_set_stop_deadline(1, clock.now)
    clock.now += 16.0
    stick.commands.clear()
    await coordinator.async_refresh()
    assert [frame[2] for frame in stick.commands] == [COMMAND_INFO]


async def test_deferred_polls_are_combined(
    hass: HomeAssistant, stick: FakeStick, clock: Clock
) -> None:
    """Several polls held back by a timed STOP become one query after it."""
    await _setup(hass, _entry())
    coordinator = hass.config_entries.async_entries("elero")[0].runtime_data.coordinator
    token = coordinator.async_set_stop_deadline(1, clock.now + 1.0)
    stick.commands.clear()
    for _ in range(3):
        await coordinator.async_poll_channel(1)
    assert not stick.commands
    await _wait(hass, clock, 1.0)
    coordinator.async_set_stop_deadline(1, None, token)
    await _wait(hass, clock, 1.0)
    assert [frame[2] for frame in stick.commands] == [COMMAND_INFO]
    assert hass.states.get(COVER).state != "unavailable"
