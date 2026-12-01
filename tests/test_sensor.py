"""Tests for the Elero state sensors."""

from __future__ import annotations

from datetime import timedelta

import pytest
from pytest_homeassistant_custom_component.common import (
    MockConfigEntry,
    async_fire_time_changed,
)

from homeassistant.components.cover import DOMAIN as COVER_DOMAIN
from homeassistant.components.sensor import ATTR_OPTIONS, SensorDeviceClass
from homeassistant.const import (
    ATTR_DEVICE_CLASS,
    ATTR_ENTITY_ID,
    ATTR_FRIENDLY_NAME,
    SERVICE_CLOSE_COVER_TILT,
    SERVICE_OPEN_COVER,
    SERVICE_OPEN_COVER_TILT,
    STATE_UNAVAILABLE,
)
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers import entity_registry as er
from homeassistant.util import dt as dt_util

from custom_components.elero.sensor import OPTIONS, STATE_OPTIONS
from custom_components.elero.transmitter import INFO

from .conftest import (
    SERIAL_NUMBER,
    STATUS_BOTTOM,
    STATUS_TOP,
    FakeStick,
    cover_options,
    elero_entry,
)

LIVING_ROOM = "sensor.living_room_elero_state"
KITCHEN = "sensor.kitchen_elero_state"


async def _setup(hass: HomeAssistant, entry: MockConfigEntry) -> None:
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done(wait_background_tasks=True)


def test_every_elero_state_has_an_option() -> None:
    """Every state the stick can report maps to a sensor option."""
    assert set(STATE_OPTIONS) == set(INFO.values())
    assert set(STATE_OPTIONS.values()) == set(OPTIONS)


async def test_state_sensor(
    hass: HomeAssistant, config_entry: MockConfigEntry, stick: FakeStick
) -> None:
    stick.status[2] = STATUS_BOTTOM
    await _setup(hass, config_entry)

    state = hass.states.get(LIVING_ROOM)
    assert state.state == "top"
    assert state.attributes[ATTR_DEVICE_CLASS] == SensorDeviceClass.ENUM
    assert state.attributes[ATTR_OPTIONS] == OPTIONS
    assert state.attributes[ATTR_FRIENDLY_NAME] == "Living room Elero state"
    assert hass.states.get(KITCHEN).state == "bottom"

    entry = er.async_get(hass).async_get(LIVING_ROOM)
    assert entry.unique_id == f"{SERIAL_NUMBER}_1_elero_state"
    assert entry.config_entry_id == config_entry.entry_id


@pytest.mark.parametrize(
    ("service", "expected"),
    [
        (SERVICE_OPEN_COVER, "moving_up"),
        (SERVICE_OPEN_COVER_TILT, "intermediate"),
        (SERVICE_CLOSE_COVER_TILT, "ventilation"),
    ],
)
async def test_state_follows_commands(
    hass: HomeAssistant,
    config_entry: MockConfigEntry,
    service: str,
    expected: str,
) -> None:
    await _setup(hass, config_entry)
    await hass.services.async_call(
        COVER_DOMAIN, service, {ATTR_ENTITY_ID: "cover.living_room"}, blocking=True
    )
    await hass.async_block_till_done()
    assert hass.states.get(LIVING_ROOM).state == expected
    assert hass.states.get(KITCHEN).state == "top"


async def test_state_follows_polling(
    hass: HomeAssistant, config_entry: MockConfigEntry, stick: FakeStick
) -> None:
    await _setup(hass, config_entry)
    stick.status[1] = STATUS_BOTTOM
    async_fire_time_changed(hass, dt_util.utcnow() + timedelta(minutes=5))
    await hass.async_block_till_done(wait_background_tasks=True)
    assert hass.states.get(LIVING_ROOM).state == "bottom"


async def test_unavailable_with_the_cover(
    hass: HomeAssistant, config_entry: MockConfigEntry, stick: FakeStick
) -> None:
    await _setup(hass, config_entry)
    stick.silent = True
    with pytest.raises(HomeAssistantError):
        await hass.services.async_call(
            COVER_DOMAIN,
            SERVICE_OPEN_COVER,
            {ATTR_ENTITY_ID: "cover.living_room"},
            blocking=True,
        )
    await hass.async_block_till_done()
    assert hass.states.get(LIVING_ROOM).state == STATE_UNAVAILABLE

    stick.silent = False
    stick.status[1] = STATUS_TOP
    async_fire_time_changed(hass, dt_util.utcnow() + timedelta(minutes=5))
    await hass.async_block_till_done(wait_background_tasks=True)
    assert hass.states.get(LIVING_ROOM).state == "top"


async def test_unlearned_channel(hass: HomeAssistant, stick: FakeStick) -> None:
    stick.learned = {1}
    stick.status = {1: STATUS_TOP}
    await _setup(
        hass,
        elero_entry([cover_options(1, "Living room"), cover_options(2, "Kitchen")]),
    )
    assert hass.states.get(LIVING_ROOM).state == "top"
    assert hass.states.get(KITCHEN).state == STATE_UNAVAILABLE


async def test_sensor_removed_with_the_cover(
    hass: HomeAssistant, config_entry: MockConfigEntry
) -> None:
    await _setup(hass, config_entry)
    registry = er.async_get(hass)
    assert registry.async_get(KITCHEN) is not None

    hass.config_entries.async_remove_subentry(
        config_entry,
        next(
            sub.subentry_id
            for sub in config_entry.subentries.values()
            if sub.subentry_type == "cover" and sub.data["channel"] == 2
        ),
    )
    await hass.async_block_till_done(wait_background_tasks=True)
    assert registry.async_get(KITCHEN) is None
    assert registry.async_get(LIVING_ROOM) is not None
