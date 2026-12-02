"""Tests for the polling of the receivers (EleroCoordinator)."""

from __future__ import annotations

from datetime import timedelta
import logging

import pytest
from pytest_homeassistant_custom_component.common import (
    MockConfigEntry,
    async_fire_time_changed,
)

from homeassistant.components.cover import CoverState
from homeassistant.components.homeassistant import (
    DOMAIN as HA_DOMAIN,
    SERVICE_UPDATE_ENTITY,
)
from homeassistant.const import ATTR_ENTITY_ID, STATE_ON, STATE_UNAVAILABLE
from homeassistant.core import HomeAssistant
from homeassistant.setup import async_setup_component
from homeassistant.util import dt as dt_util

from custom_components.elero.coordinator import EleroCoordinator
from custom_components.elero.transmitter import COMMAND_CHECK, COMMAND_INFO

from .conftest import (
    STATUS_BOTTOM,
    STATUS_SWITCHED_OFF,
    STATUS_SWITCHED_ON,
    FakeStick,
    cover_options,
    elero_entry,
    light_options,
)

LIVING_ROOM = "cover.living_room"
KITCHEN = "cover.kitchen"
LAMP = "light.terrace"
STATE_SENSOR = "sensor.living_room_elero_state"


async def _setup(hass: HomeAssistant, entry: MockConfigEntry) -> None:
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done(wait_background_tasks=True)


async def _tick(hass: HomeAssistant, seconds: float = 61) -> None:
    async_fire_time_changed(hass, dt_util.utcnow() + timedelta(seconds=seconds))
    await hass.async_block_till_done(wait_background_tasks=True)


def _info_polls(stick: FakeStick) -> list[int]:
    """Return the channels asked for their state, in order."""
    return [
        (frame[3] << 8 | frame[4]).bit_length()
        for frame in stick.commands
        if frame[2] == COMMAND_INFO
    ]


async def test_one_cycle_for_covers_and_lights(
    hass: HomeAssistant, stick: FakeStick
) -> None:
    """Covers and lights of a stick are polled in one cycle, by channel."""
    stick.lights = {5}
    stick.status[5] = STATUS_SWITCHED_OFF
    entry = elero_entry(
        [cover_options(1, "Living room"), cover_options(2, "Kitchen")],
        lights=[light_options(5, "Terrace")],
    )
    await _setup(hass, entry)
    assert isinstance(entry.runtime_data.coordinator, EleroCoordinator)
    # The first poll right after the setup.
    assert _info_polls(stick) == [1, 2, 5]

    stick.commands.clear()
    stick.status[2] = STATUS_BOTTOM
    stick.status[5] = STATUS_SWITCHED_ON
    await _tick(hass, 30)
    assert _info_polls(stick) == []
    await _tick(hass)
    assert _info_polls(stick) == [1, 2, 5]
    assert hass.states.get(KITCHEN).state == CoverState.CLOSED
    assert hass.states.get(LAMP).state == STATE_ON


async def test_untaught_channel_is_not_polled(
    hass: HomeAssistant, config_entry: MockConfigEntry, stick: FakeStick
) -> None:
    stick.learned = {1}
    await _setup(hass, config_entry)
    stick.commands.clear()
    await _tick(hass)
    assert _info_polls(stick) == [1]


async def test_silent_stick_makes_everything_unavailable(
    hass: HomeAssistant,
    config_entry: MockConfigEntry,
    stick: FakeStick,
    caplog: pytest.LogCaptureFixture,
) -> None:
    """No receiver answers: the cycle fails, logged once, and recovers."""
    caplog.set_level(logging.INFO)
    await _setup(hass, config_entry)
    stick.silent = True
    await _tick(hass)
    for entity_id in (LIVING_ROOM, KITCHEN, STATE_SENSOR):
        assert hass.states.get(entity_id).state == STATE_UNAVAILABLE
    coordinator = config_entry.runtime_data.coordinator
    assert coordinator.last_update_success is False
    assert coordinator.last_exception.translation_key == "update_failed"

    await _tick(hass)
    assert caplog.text.count("Error fetching elero transmitter") == 1

    stick.silent = False
    await _tick(hass)
    assert hass.states.get(LIVING_ROOM).state == CoverState.OPEN
    assert hass.states.get(STATE_SENSOR).state == "top"
    assert "Fetching elero transmitter A1B2C3D4 data recovered" in caplog.text


async def test_one_silent_receiver_only_affects_its_entities(
    hass: HomeAssistant, config_entry: MockConfigEntry, stick: FakeStick
) -> None:
    await _setup(hass, config_entry)
    # The stick answers, but not for channel 2.
    del stick.status[2]
    original = stick.respond

    def _respond(data: bytes) -> bytes:
        if data[2] == COMMAND_INFO and data[4] == 0b10:
            return b""
        return original(data)

    stick.respond = _respond  # type: ignore[method-assign]
    await _tick(hass)
    assert hass.states.get(LIVING_ROOM).state == CoverState.OPEN
    assert hass.states.get(KITCHEN).state == STATE_UNAVAILABLE
    assert config_entry.runtime_data.coordinator.last_update_success is True


async def test_failed_channel_check_fails_the_cycle(
    hass: HomeAssistant, config_entry: MockConfigEntry, stick: FakeStick
) -> None:
    """The channels are read again if the check at connect failed."""
    await _setup(hass, config_entry)
    coordinator = config_entry.runtime_data.coordinator
    coordinator.transmitter._learned_channels = set()
    stick.silent = True
    await _tick(hass)
    assert coordinator.last_update_success is False
    assert hass.states.get(LIVING_ROOM).state == STATE_UNAVAILABLE

    stick.silent = False
    stick.commands.clear()
    await _tick(hass)
    assert stick.commands[0][2] == COMMAND_CHECK
    assert _info_polls(stick) == [1, 2]
    assert hass.states.get(LIVING_ROOM).state == CoverState.OPEN


@pytest.mark.parametrize("entity_id", [LIVING_ROOM, STATE_SENSOR])
async def test_update_entity_polls_one_receiver(
    hass: HomeAssistant,
    config_entry: MockConfigEntry,
    stick: FakeStick,
    entity_id: str,
) -> None:
    """homeassistant.update_entity asks only the receiver of the entity."""
    await _setup(hass, config_entry)
    assert await async_setup_component(hass, HA_DOMAIN, {})
    stick.commands.clear()
    stick.status[1] = STATUS_BOTTOM
    await hass.services.async_call(
        HA_DOMAIN, SERVICE_UPDATE_ENTITY, {ATTR_ENTITY_ID: entity_id}, blocking=True
    )
    await hass.async_block_till_done()
    assert _info_polls(stick) == [1]
    assert hass.states.get(LIVING_ROOM).state == CoverState.CLOSED
    assert hass.states.get(STATE_SENSOR).state == "bottom"


async def test_update_entity_skips_untaught_channel(
    hass: HomeAssistant, config_entry: MockConfigEntry, stick: FakeStick
) -> None:
    stick.learned = {1}
    await _setup(hass, config_entry)
    assert await async_setup_component(hass, HA_DOMAIN, {})
    stick.commands.clear()
    await hass.services.async_call(
        HA_DOMAIN, SERVICE_UPDATE_ENTITY, {ATTR_ENTITY_ID: KITCHEN}, blocking=True
    )
    assert _info_polls(stick) == []


async def test_polling_stops_on_unload(
    hass: HomeAssistant, config_entry: MockConfigEntry, stick: FakeStick
) -> None:
    await _setup(hass, config_entry)
    assert await hass.config_entries.async_unload(config_entry.entry_id)
    await hass.async_block_till_done()
    stick.commands.clear()
    await _tick(hass)
    assert stick.commands == []
