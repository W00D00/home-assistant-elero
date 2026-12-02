"""Tests for the fast polling of moving Elero receivers."""

from __future__ import annotations

from datetime import timedelta
from unittest.mock import patch

from pytest_homeassistant_custom_component.common import (
    MockConfigEntry,
    async_fire_time_changed,
)

from homeassistant.components.cover import DOMAIN as COVER_DOMAIN, CoverState
from homeassistant.const import (
    ATTR_ENTITY_ID,
    SERVICE_CLOSE_COVER,
    SERVICE_OPEN_COVER,
    SERVICE_STOP_COVER,
)
from homeassistant.core import HomeAssistant
from homeassistant.util import dt as dt_util

from custom_components.elero.transmitter import COMMAND_INFO

from .conftest import (
    STATUS_BOTTOM,
    STATUS_MOVING_DOWN,
    STATUS_TOP,
    FakeStick,
    cover_options,
    elero_entry,
    group_options,
)

LIVING_ROOM = "cover.living_room"
KITCHEN = "cover.kitchen"
STATE_SENSOR = "sensor.living_room_elero_state"


async def _setup(hass: HomeAssistant, entry: MockConfigEntry) -> None:
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done(wait_background_tasks=True)


async def _tick(hass: HomeAssistant, seconds: float = 3) -> None:
    """Let the fast poll interval (not the scan interval) pass."""
    # Timers requested from the executor are set up on the event loop first.
    await hass.async_block_till_done(wait_background_tasks=True)
    async_fire_time_changed(hass, dt_util.utcnow() + timedelta(seconds=seconds))
    await hass.async_block_till_done(wait_background_tasks=True)


def _info_polls(stick: FakeStick, channel: int) -> int:
    """Return how often the state of a channel was asked for."""
    return sum(
        1
        for frame in stick.commands
        if frame[2] == COMMAND_INFO and frame[4] == 1 << (channel - 1)
    )


async def test_end_position_shows_within_seconds(
    hass: HomeAssistant, config_entry: MockConfigEntry, stick: FakeStick
) -> None:
    await _setup(hass, config_entry)
    stick.status[1] = STATUS_BOTTOM
    await _tick(hass, 61)
    assert hass.states.get(LIVING_ROOM).state == CoverState.CLOSED

    await hass.services.async_call(
        COVER_DOMAIN, SERVICE_OPEN_COVER, {ATTR_ENTITY_ID: LIVING_ROOM}, blocking=True
    )
    await hass.async_block_till_done()
    assert hass.states.get(LIVING_ROOM).state == CoverState.OPENING
    assert hass.states.get(STATE_SENSOR).state == "moving_up"

    # Still moving at the first fast poll.
    await _tick(hass)
    assert hass.states.get(LIVING_ROOM).state == CoverState.OPENING

    # The receiver arrives at the top: shown at the next fast poll.
    stick.status[1] = STATUS_TOP
    await _tick(hass)
    assert hass.states.get(LIVING_ROOM).state == CoverState.OPEN
    assert hass.states.get(STATE_SENSOR).state == "top"

    # Then fast polling stops.
    stick.commands.clear()
    for _ in range(3):
        await _tick(hass)
    assert _info_polls(stick, 1) == 0


async def test_no_fast_polling_while_idle(
    hass: HomeAssistant, config_entry: MockConfigEntry, stick: FakeStick
) -> None:
    await _setup(hass, config_entry)
    stick.commands.clear()
    for _ in range(3):
        await _tick(hass)
    assert stick.commands == []


async def test_stop_is_confirmed_once(
    hass: HomeAssistant, config_entry: MockConfigEntry, stick: FakeStick
) -> None:
    await _setup(hass, config_entry)
    stick.commands.clear()
    await hass.services.async_call(
        COVER_DOMAIN, SERVICE_STOP_COVER, {ATTR_ENTITY_ID: LIVING_ROOM}, blocking=True
    )
    for _ in range(3):
        await _tick(hass)
    # Only the poll shortly after every command.
    assert _info_polls(stick, 1) == 1


async def test_movement_seen_by_normal_polling(
    hass: HomeAssistant, config_entry: MockConfigEntry, stick: FakeStick
) -> None:
    """A cover moved by the remote is followed closely too."""
    await _setup(hass, config_entry)
    stick.status[1] = STATUS_MOVING_DOWN
    await _tick(hass, 61)
    assert hass.states.get(LIVING_ROOM).state == CoverState.CLOSING

    stick.status[1] = STATUS_BOTTOM
    await _tick(hass)
    assert hass.states.get(LIVING_ROOM).state == CoverState.CLOSED


async def test_fast_polling_is_limited(
    hass: HomeAssistant, config_entry: MockConfigEntry, stick: FakeStick
) -> None:
    """A receiver stuck in moving falls back to the normal polling."""
    await _setup(hass, config_entry)
    with patch("custom_components.elero.coordinator.FAST_POLL_MAX", 3):
        await hass.services.async_call(
            COVER_DOMAIN,
            SERVICE_OPEN_COVER,
            {ATTR_ENTITY_ID: LIVING_ROOM},
            blocking=True,
        )
        stick.commands.clear()
        for _ in range(6):
            await _tick(hass)
        assert _info_polls(stick, 1) == 3

        # A new command starts fast polling again.
        await hass.services.async_call(
            COVER_DOMAIN,
            SERVICE_CLOSE_COVER,
            {ATTR_ENTITY_ID: LIVING_ROOM},
            blocking=True,
        )
        stick.commands.clear()
        await _tick(hass)
        assert _info_polls(stick, 1) == 1


async def test_group_members_are_followed(
    hass: HomeAssistant, stick: FakeStick
) -> None:
    entry = elero_entry(
        [cover_options(1, "Living room"), cover_options(2, "Kitchen")],
        [group_options("01GROUPID", "Ground floor", [1, 2], ["up", "down"])],
    )
    stick.confirm_groups = False
    await _setup(hass, entry)

    await hass.services.async_call(
        COVER_DOMAIN,
        SERVICE_CLOSE_COVER,
        {ATTR_ENTITY_ID: "cover.ground_floor"},
        blocking=True,
    )
    stick.status[1] = STATUS_BOTTOM
    stick.status[2] = STATUS_BOTTOM
    stick.commands.clear()
    await _tick(hass)

    assert hass.states.get(LIVING_ROOM).state == CoverState.CLOSED
    assert hass.states.get(KITCHEN).state == CoverState.CLOSED
    assert hass.states.get("cover.ground_floor").state == CoverState.CLOSED


async def test_no_fast_poll_after_removal(
    hass: HomeAssistant, config_entry: MockConfigEntry, stick: FakeStick
) -> None:
    await _setup(hass, config_entry)
    await hass.services.async_call(
        COVER_DOMAIN, SERVICE_OPEN_COVER, {ATTR_ENTITY_ID: LIVING_ROOM}, blocking=True
    )
    assert await hass.config_entries.async_unload(config_entry.entry_id)
    await hass.async_block_till_done()
    stick.commands.clear()
    await _tick(hass)
    assert stick.commands == []


async def test_one_polling_cycle_per_transmitter(
    hass: HomeAssistant, config_entry: MockConfigEntry, stick: FakeStick
) -> None:
    """All covers are polled together, every 60 seconds by default."""
    await _setup(hass, config_entry)
    stick.commands.clear()

    await _tick(hass, 30)
    assert _info_polls(stick, 1) == 0
    assert _info_polls(stick, 2) == 0

    await _tick(hass, 61)
    assert _info_polls(stick, 1) == 1
    assert _info_polls(stick, 2) == 1


async def test_old_polling_interval_option_is_dropped(
    hass: HomeAssistant, stick: FakeStick
) -> None:
    """The interval of 4.10.0 and older is removed; polling stays at 60 s."""
    entry = elero_entry([cover_options(1, "Living room")], scan_interval=20)
    await _setup(hass, entry)
    assert entry.options == {}
    assert entry.minor_version == 2
    stick.commands.clear()

    await _tick(hass, 21)
    assert _info_polls(stick, 1) == 0
    await _tick(hass, 61)
    assert _info_polls(stick, 1) == 1
