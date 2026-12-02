"""Tests for the Elero ventilation and intermediate position buttons."""

from __future__ import annotations

from datetime import timedelta

import pytest
from pytest_homeassistant_custom_component.common import (
    MockConfigEntry,
    async_fire_time_changed,
)

from homeassistant.components.button import DOMAIN as BUTTON_DOMAIN, SERVICE_PRESS
from homeassistant.const import ATTR_ENTITY_ID, ATTR_FRIENDLY_NAME, STATE_UNAVAILABLE
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers import device_registry as dr, entity_registry as er
from homeassistant.util import dt as dt_util

from custom_components.elero.const import DOMAIN, SUBENTRY_COVER
from custom_components.elero.transmitter import (
    PAYLOAD_INTERMEDIATE_POS,
    PAYLOAD_VENTILATION_POS_TILTING,
)

from .conftest import (
    SERIAL_NUMBER,
    STATUS_TOP,
    FakeStick,
    cover_options,
    elero_entry,
    group_options,
    subentry_id,
)

VENTILATION = "button.living_room_ventilation_position"
INTERMEDIATE = "button.living_room_intermediate_position"
KITCHEN_VENTILATION = "button.kitchen_ventilation_position"


async def _setup(hass: HomeAssistant, entry: MockConfigEntry) -> None:
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done(wait_background_tasks=True)


async def _enable(
    hass: HomeAssistant, entry: MockConfigEntry, *entity_ids: str
) -> None:
    """Enable disabled buttons and reload the entry, like the user does."""
    registry = er.async_get(hass)
    for entity_id in entity_ids:
        registry.async_update_entity(entity_id, disabled_by=None)
    assert await hass.config_entries.async_reload(entry.entry_id)
    await hass.async_block_till_done(wait_background_tasks=True)


async def test_buttons_disabled_by_default(
    hass: HomeAssistant, config_entry: MockConfigEntry
) -> None:
    """Every cover gets both buttons, disabled until the user enables them."""
    await _setup(hass, config_entry)
    registry = er.async_get(hass)
    for channel, name in ((1, "living_room"), (2, "kitchen")):
        for key in ("ventilation", "intermediate"):
            entity_id = f"button.{name}_{key}_position"
            entry = registry.async_get(entity_id)
            assert entry is not None, entity_id
            assert entry.unique_id == f"{SERIAL_NUMBER}_{channel}_{key}"
            assert entry.disabled_by is er.RegistryEntryDisabler.INTEGRATION
            assert entry.translation_key == key
            assert hass.states.get(entity_id) is None


async def test_buttons_belong_to_the_cover_device(
    hass: HomeAssistant, config_entry: MockConfigEntry
) -> None:
    await _setup(hass, config_entry)
    registry = er.async_get(hass)
    device_id = registry.async_get("cover.living_room").device_id
    device = dr.async_get(hass).async_get(device_id)
    assert (DOMAIN, f"{SERIAL_NUMBER}_1") in device.identifiers
    assert registry.async_get(VENTILATION).device_id == device_id
    assert registry.async_get(INTERMEDIATE).device_id == device_id


async def test_enabled_buttons(
    hass: HomeAssistant, config_entry: MockConfigEntry
) -> None:
    await _setup(hass, config_entry)
    await _enable(hass, config_entry, VENTILATION, INTERMEDIATE)

    state = hass.states.get(VENTILATION)
    assert state.state != STATE_UNAVAILABLE
    assert state.attributes[ATTR_FRIENDLY_NAME] == "Living room Ventilation position"
    state = hass.states.get(INTERMEDIATE)
    assert state.state != STATE_UNAVAILABLE
    assert state.attributes[ATTR_FRIENDLY_NAME] == "Living room Intermediate position"
    # The other cover's buttons stay disabled.
    assert hass.states.get(KITCHEN_VENTILATION) is None


@pytest.mark.parametrize(
    ("entity_id", "payload", "elero_state"),
    [
        (VENTILATION, PAYLOAD_VENTILATION_POS_TILTING, "ventilation"),
        (INTERMEDIATE, PAYLOAD_INTERMEDIATE_POS, "intermediate"),
    ],
)
async def test_press_sends_the_programmed_position(
    hass: HomeAssistant,
    config_entry: MockConfigEntry,
    stick: FakeStick,
    entity_id: str,
    payload: int,
    elero_state: str,
) -> None:
    await _setup(hass, config_entry)
    await _enable(hass, config_entry, entity_id)
    stick.sent.clear()

    await hass.services.async_call(
        BUTTON_DOMAIN, SERVICE_PRESS, {ATTR_ENTITY_ID: entity_id}, blocking=True
    )
    await hass.async_block_till_done()

    assert stick.sent == [((1,), payload)]
    # The cover and its state sensor show the command like a tilt service.
    assert hass.states.get("sensor.living_room_elero_state").state == elero_state


async def test_unavailable_with_the_cover(
    hass: HomeAssistant, config_entry: MockConfigEntry, stick: FakeStick
) -> None:
    await _setup(hass, config_entry)
    await _enable(hass, config_entry, VENTILATION)

    stick.silent = True
    with pytest.raises(HomeAssistantError):
        await hass.services.async_call(
            BUTTON_DOMAIN, SERVICE_PRESS, {ATTR_ENTITY_ID: VENTILATION}, blocking=True
        )
    await hass.async_block_till_done()
    assert hass.states.get(VENTILATION).state == STATE_UNAVAILABLE
    assert hass.states.get("cover.living_room").state == STATE_UNAVAILABLE

    stick.silent = False
    stick.status[1] = STATUS_TOP
    async_fire_time_changed(hass, dt_util.utcnow() + timedelta(minutes=5))
    await hass.async_block_till_done(wait_background_tasks=True)
    assert hass.states.get(VENTILATION).state != STATE_UNAVAILABLE


async def test_unlearned_channel(hass: HomeAssistant, stick: FakeStick) -> None:
    stick.learned = {1}
    stick.status = {1: STATUS_TOP}
    entry = elero_entry([cover_options(1, "Living room"), cover_options(2, "Kitchen")])
    await _setup(hass, entry)
    await _enable(hass, entry, VENTILATION, KITCHEN_VENTILATION)
    assert hass.states.get(VENTILATION).state != STATE_UNAVAILABLE
    assert hass.states.get(KITCHEN_VENTILATION).state == STATE_UNAVAILABLE


async def test_buttons_removed_with_the_cover(
    hass: HomeAssistant, config_entry: MockConfigEntry
) -> None:
    await _setup(hass, config_entry)
    await _enable(hass, config_entry, VENTILATION)
    registry = er.async_get(hass)
    assert registry.async_get(KITCHEN_VENTILATION) is not None

    hass.config_entries.async_remove_subentry(
        config_entry, subentry_id(config_entry, SUBENTRY_COVER, "Kitchen")
    )
    await hass.async_block_till_done(wait_background_tasks=True)
    assert registry.async_get(KITCHEN_VENTILATION) is None
    # An enabled button of a remaining cover is kept, and stays enabled.
    assert registry.async_get(VENTILATION).disabled_by is None
    assert hass.states.get(VENTILATION) is not None


async def test_groups_have_no_buttons(hass: HomeAssistant) -> None:
    """Only covers get buttons; groups do not."""
    entry = elero_entry(
        [cover_options(1, "Living room")],
        groups=[group_options("g1", "All", [1], ["up", "down", "stop"])],
    )
    await _setup(hass, entry)
    buttons = [
        e
        for e in er.async_entries_for_config_entry(er.async_get(hass), entry.entry_id)
        if e.domain == BUTTON_DOMAIN
    ]
    assert len(buttons) == 2


async def test_buttons_belong_to_the_cover_subentry(
    hass: HomeAssistant, config_entry: MockConfigEntry
) -> None:
    """The buttons link to the subentry of their cover, like the cover itself."""
    await _setup(hass, config_entry)
    registry = er.async_get(hass)
    expected = subentry_id(config_entry, SUBENTRY_COVER, "Living room")
    assert registry.async_get("cover.living_room").config_subentry_id == expected
    for entity_id in (VENTILATION, INTERMEDIATE):
        assert registry.async_get(entity_id).config_subentry_id == expected
