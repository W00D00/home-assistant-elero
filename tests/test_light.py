"""Tests for the Elero light entities."""

from __future__ import annotations

from datetime import timedelta
import logging

import pytest
from pytest_homeassistant_custom_component.common import (
    MockConfigEntry,
    async_fire_time_changed,
)

from homeassistant.components.cover import DOMAIN as COVER_DOMAIN, CoverState
from homeassistant.components.light import (
    ATTR_EFFECT,
    ATTR_EFFECT_LIST,
    DOMAIN as LIGHT_DOMAIN,
    LightEntityFeature,
)
from homeassistant.const import (
    ATTR_ENTITY_ID,
    ATTR_SUPPORTED_FEATURES,
    SERVICE_OPEN_COVER,
    SERVICE_TURN_OFF,
    SERVICE_TURN_ON,
    STATE_OFF,
    STATE_ON,
    STATE_UNAVAILABLE,
    STATE_UNKNOWN,
)
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers import device_registry as dr, entity_registry as er
from homeassistant.util import dt as dt_util

from custom_components.elero.const import ATTR_CHANNELS, ATTR_ELERO_STATE, DOMAIN
from custom_components.elero.transmitter import (
    PAYLOAD_BUTTON_RELEASED,
    PAYLOAD_DOWN,
    PAYLOAD_INTERMEDIATE_POS,
    PAYLOAD_STOP,
    PAYLOAD_UP,
    PAYLOAD_VENTILATION_POS_TILTING,
)

from .conftest import (
    SERIAL_NUMBER,
    STATUS_SWITCHED_OFF,
    STATUS_SWITCHED_ON,
    FakeStick,
    cover_options,
    elero_entry,
    light_options,
)

LAMP = "light.terrace"
DIMMER = "light.hall"
COVER = "cover.living_room"


async def _setup(hass: HomeAssistant, entry: MockConfigEntry) -> None:
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()


@pytest.fixture
def light_entry(stick: FakeStick) -> MockConfigEntry:
    """Return an entry with a cover, a switching light and a dimmer."""
    stick.lights = {5, 6}
    stick.status[5] = STATUS_SWITCHED_OFF
    stick.status[6] = STATUS_SWITCHED_ON
    return elero_entry(
        [cover_options(1, "Living room")],
        lights=[
            light_options(5, "Terrace"),
            light_options(6, "Hall", dimmable=True),
        ],
    )


async def test_initial_state(hass: HomeAssistant, light_entry: MockConfigEntry) -> None:
    await _setup(hass, light_entry)

    lamp = hass.states.get(LAMP)
    assert lamp.state == STATE_OFF
    assert lamp.attributes[ATTR_CHANNELS] == [5]
    assert lamp.attributes[ATTR_ELERO_STATE] == "switching device switched off"
    assert lamp.attributes[ATTR_SUPPORTED_FEATURES] == 0
    assert ATTR_EFFECT_LIST not in lamp.attributes

    dimmer = hass.states.get(DIMMER)
    assert dimmer.state == STATE_ON
    assert dimmer.attributes[ATTR_SUPPORTED_FEATURES] == LightEntityFeature.EFFECT
    assert dimmer.attributes[ATTR_EFFECT_LIST] == [
        "dim_up",
        "dim_down",
        "min_brightness",
        "max_brightness",
    ]
    # The cover next to the lights is unchanged.
    assert hass.states.get(COVER).state == CoverState.OPEN


async def test_turn_on_is_a_short_press(
    hass: HomeAssistant, light_entry: MockConfigEntry, stick: FakeStick
) -> None:
    await _setup(hass, light_entry)
    stick.sent.clear()

    await hass.services.async_call(
        LIGHT_DOMAIN, SERVICE_TURN_ON, {ATTR_ENTITY_ID: LAMP}, blocking=True
    )

    assert stick.sent == [((5,), PAYLOAD_UP), ((5,), PAYLOAD_BUTTON_RELEASED)]
    state = hass.states.get(LAMP)
    assert state.state == STATE_ON
    assert state.attributes[ATTR_ELERO_STATE] == "switching device switched on"


async def test_turn_off_sends_stop(
    hass: HomeAssistant, light_entry: MockConfigEntry, stick: FakeStick
) -> None:
    await _setup(hass, light_entry)
    stick.sent.clear()

    await hass.services.async_call(
        LIGHT_DOMAIN, SERVICE_TURN_OFF, {ATTR_ENTITY_ID: DIMMER}, blocking=True
    )

    assert stick.sent == [((6,), PAYLOAD_STOP)]
    assert hass.states.get(DIMMER).state == STATE_OFF


@pytest.mark.parametrize(
    ("effect", "expected"),
    [
        ("dim_up", [PAYLOAD_UP, PAYLOAD_BUTTON_RELEASED]),
        ("dim_down", [PAYLOAD_DOWN, PAYLOAD_BUTTON_RELEASED]),
        ("min_brightness", [PAYLOAD_VENTILATION_POS_TILTING]),
        ("max_brightness", [PAYLOAD_INTERMEDIATE_POS]),
    ],
)
async def test_dimmer_effects(
    hass: HomeAssistant,
    light_entry: MockConfigEntry,
    stick: FakeStick,
    effect: str,
    expected: list[int],
) -> None:
    await _setup(hass, light_entry)
    stick.sent.clear()

    await hass.services.async_call(
        LIGHT_DOMAIN,
        SERVICE_TURN_ON,
        {ATTR_ENTITY_ID: DIMMER, ATTR_EFFECT: effect},
        blocking=True,
    )

    assert stick.sent == [((6,), payload) for payload in expected]
    assert hass.states.get(DIMMER).state == STATE_ON


async def test_unconfirmed_release_is_no_error(
    hass: HomeAssistant, light_entry: MockConfigEntry, stick: FakeStick
) -> None:
    """A missing answer to "button released" is not repeated."""
    await _setup(hass, light_entry)
    stick.confirm_release = False
    stick.commands.clear()

    await hass.services.async_call(
        LIGHT_DOMAIN, SERVICE_TURN_ON, {ATTR_ENTITY_ID: LAMP}, blocking=True
    )

    assert len(stick.commands) == 2
    assert hass.states.get(LAMP).state == STATE_ON


async def test_covers_never_send_button_released(
    hass: HomeAssistant, light_entry: MockConfigEntry, stick: FakeStick
) -> None:
    await _setup(hass, light_entry)
    stick.sent.clear()

    await hass.services.async_call(
        COVER_DOMAIN, SERVICE_OPEN_COVER, {ATTR_ENTITY_ID: COVER}, blocking=True
    )

    assert stick.sent == [((1,), PAYLOAD_UP)]


async def test_polling_updates_state(
    hass: HomeAssistant, light_entry: MockConfigEntry, stick: FakeStick
) -> None:
    await _setup(hass, light_entry)
    assert hass.states.get(LAMP).state == STATE_OFF

    # Switched with a remote or a wall switch.
    stick.status[5] = STATUS_SWITCHED_ON
    async_fire_time_changed(hass, dt_util.utcnow() + timedelta(seconds=61))
    await hass.async_block_till_done(wait_background_tasks=True)

    assert hass.states.get(LAMP).state == STATE_ON


async def test_non_light_state_keeps_unknown(
    hass: HomeAssistant, light_entry: MockConfigEntry, stick: FakeStick
) -> None:
    stick.status[5] = 0x0D  # stopped in undefined position
    await _setup(hass, light_entry)

    state = hass.states.get(LAMP)
    assert state.state == STATE_UNKNOWN
    assert state.attributes[ATTR_ELERO_STATE] == "stopped in undefined position"


async def test_command_failure_raises(
    hass: HomeAssistant,
    light_entry: MockConfigEntry,
    stick: FakeStick,
    caplog: pytest.LogCaptureFixture,
) -> None:
    caplog.set_level(logging.INFO)
    await _setup(hass, light_entry)
    stick.silent = True
    with pytest.raises(HomeAssistantError) as exc_info:
        await hass.services.async_call(
            LIGHT_DOMAIN, SERVICE_TURN_ON, {ATTR_ENTITY_ID: LAMP}, blocking=True
        )
    assert exc_info.value.translation_key == "communication_error"
    await hass.async_block_till_done()
    assert hass.states.get(LAMP).state == STATE_UNAVAILABLE
    assert "is unavailable" in caplog.text

    stick.silent = False
    async_fire_time_changed(hass, dt_util.utcnow() + timedelta(minutes=5))
    await hass.async_block_till_done(wait_background_tasks=True)
    assert hass.states.get(LAMP).state == STATE_OFF
    assert "is available again" in caplog.text


async def test_unlearned_channel_is_unavailable(
    hass: HomeAssistant, light_entry: MockConfigEntry, stick: FakeStick
) -> None:
    stick.learned = {1, 6}
    await _setup(hass, light_entry)
    assert hass.states.get(LAMP).state == STATE_UNAVAILABLE
    assert hass.states.get(DIMMER).state == STATE_ON


async def test_device_per_light(
    hass: HomeAssistant,
    light_entry: MockConfigEntry,
    device_registry: dr.DeviceRegistry,
    entity_registry: er.EntityRegistry,
) -> None:
    await _setup(hass, light_entry)
    hub = device_registry.async_get_device_by_identifier(
        (DOMAIN, SERIAL_NUMBER), light_entry.entry_id
    )
    lamp = device_registry.async_get_device_by_identifier(
        (DOMAIN, f"{SERIAL_NUMBER}_light_5"), light_entry.entry_id
    )
    dimmer = device_registry.async_get_device_by_identifier(
        (DOMAIN, f"{SERIAL_NUMBER}_light_6"), light_entry.entry_id
    )
    assert lamp.name == "Terrace"
    assert lamp.model == "Elero light"
    assert dimmer.model == "Elero dimmer"
    assert lamp.via_device_id == hub.id
    # No Elero state sensor for lights; the state is an attribute.
    assert [
        entity.entity_id
        for entity in er.async_entries_for_device(entity_registry, lamp.id)
    ] == [LAMP]
    assert hass.states.get(LAMP).attributes["friendly_name"] == "Terrace"


async def test_removed_light_is_deleted(
    hass: HomeAssistant,
    light_entry: MockConfigEntry,
    device_registry: dr.DeviceRegistry,
    entity_registry: er.EntityRegistry,
) -> None:
    await _setup(hass, light_entry)
    assert entity_registry.async_get(LAMP) is not None

    hass.config_entries.async_remove_subentry(
        light_entry,
        next(
            sub.subentry_id
            for sub in light_entry.subentries.values()
            if sub.subentry_type == "light" and sub.data["channel"] == 5
        ),
    )
    await hass.async_block_till_done()

    assert entity_registry.async_get(LAMP) is None
    assert (
        device_registry.async_get_device_by_identifier(
            (DOMAIN, f"{SERIAL_NUMBER}_light_5"), light_entry.entry_id
        )
        is None
    )
    assert hass.states.get(DIMMER).state == STATE_ON
    assert hass.states.get(COVER).state == CoverState.OPEN


async def test_no_lights_no_light_entities(
    hass: HomeAssistant, stick: FakeStick
) -> None:
    await _setup(hass, elero_entry([cover_options(1, "Living room")]))
    assert hass.states.async_entity_ids(LIGHT_DOMAIN) == []
