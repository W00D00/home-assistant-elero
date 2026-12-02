"""Tests for the Elero cover entities."""

from __future__ import annotations

from datetime import timedelta
import logging
from unittest.mock import patch

import pytest
from pytest_homeassistant_custom_component.common import (
    MockConfigEntry,
    async_fire_time_changed,
)
import voluptuous as vol

from homeassistant.components.cover import (
    ATTR_CURRENT_POSITION,
    ATTR_CURRENT_TILT_POSITION,
    ATTR_POSITION,
    ATTR_TILT_POSITION,
    DOMAIN as COVER_DOMAIN,
    CoverEntityFeature,
    CoverState,
)
from homeassistant.const import (
    ATTR_DEVICE_CLASS,
    ATTR_ENTITY_ID,
    ATTR_SUPPORTED_FEATURES,
    SERVICE_CLOSE_COVER,
    SERVICE_CLOSE_COVER_TILT,
    SERVICE_OPEN_COVER,
    SERVICE_OPEN_COVER_TILT,
    SERVICE_SET_COVER_POSITION,
    SERVICE_SET_COVER_TILT_POSITION,
    SERVICE_STOP_COVER,
    STATE_UNAVAILABLE,
    STATE_UNKNOWN,
)
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers import (
    area_registry as ar,
    device_registry as dr,
    entity_registry as er,
)
from homeassistant.setup import async_setup_component
from homeassistant.util import dt as dt_util

from custom_components.elero.const import (
    ATTR_CHANNELS,
    ATTR_ELERO_STATE,
    CONF_INTERMEDIATE_POSITION,
    CONF_TILT_STEP,
    CONF_VENTILATION_POSITION,
    DOMAIN,
)
from custom_components.elero.coordinator import EleroCoordinator
from custom_components.elero.cover import (
    EleroCover,
    EleroGroupCover,
    position_to_payload,
    tilt_to_payload,
)
from custom_components.elero.transmitter import (
    PAYLOAD_DOWN,
    PAYLOAD_INTERMEDIATE_POS,
    PAYLOAD_STOP,
    PAYLOAD_UP,
    PAYLOAD_VENTILATION_POS_TILTING,
    EleroTransmitter,
)

from .conftest import (
    DEVICE_PATH,
    SERIAL_NUMBER,
    STATUS_BOTTOM,
    STATUS_INTERMEDIATE,
    STATUS_MOVING_UP,
    STATUS_TILT,
    STATUS_TOP,
    FakeStick,
    cover_options,
    elero_entry,
    group_options,
)

LIVING_ROOM = "cover.living_room"
KITCHEN = "cover.kitchen"
GROUP = "cover.ground_floor"
GROUP_ID = "01GROUPID"


async def _setup(hass: HomeAssistant, entry: MockConfigEntry) -> None:
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()


@pytest.fixture
def group_entry() -> MockConfigEntry:
    """Return a config entry with three covers and an Elero group."""
    return elero_entry(
        [
            cover_options(1, "Living room"),
            cover_options(2, "Kitchen"),
            cover_options(3, "Office", device_class="roller shutter"),
        ],
        [
            group_options(
                GROUP_ID,
                "Ground floor",
                [1, 2],
                ["up", "down", "stop", "close_tilt"],
            )
        ],
    )


@pytest.mark.parametrize(
    ("position", "payload"),
    [
        (0, PAYLOAD_DOWN),
        (12, PAYLOAD_DOWN),
        (13, PAYLOAD_VENTILATION_POS_TILTING),
        (50, PAYLOAD_VENTILATION_POS_TILTING),
        (51, PAYLOAD_INTERMEDIATE_POS),
        (87, PAYLOAD_INTERMEDIATE_POS),
        (88, PAYLOAD_UP),
        (100, PAYLOAD_UP),
    ],
)
def test_position_to_payload(position: int, payload: int) -> None:
    assert position_to_payload(position) == payload


def test_tilt_to_payload() -> None:
    assert tilt_to_payload(0) == PAYLOAD_VENTILATION_POS_TILTING
    assert tilt_to_payload(50) == PAYLOAD_VENTILATION_POS_TILTING
    assert tilt_to_payload(51) == PAYLOAD_INTERMEDIATE_POS


@pytest.mark.parametrize(
    ("tilt", "payload"),
    [
        (0, PAYLOAD_INTERMEDIATE_POS),
        (65, PAYLOAD_INTERMEDIATE_POS),
        (66, PAYLOAD_VENTILATION_POS_TILTING),
        (100, PAYLOAD_VENTILATION_POS_TILTING),
    ],
)
def test_tilt_to_payload_custom(tilt: int, payload: int) -> None:
    """The closer of the two positions (ventilation 90%, intermediate 40%)."""
    assert tilt_to_payload(tilt, 90, 40) == payload


async def test_state_before_first_response(
    hass: HomeAssistant, config_entry: MockConfigEntry, stick: FakeStick
) -> None:
    """The state can be written before the receiver has answered."""
    config_entry.add_to_hass(hass)
    transmitter = EleroTransmitter(DEVICE_PATH, SERIAL_NUMBER)
    transmitter.connect()
    coordinator = EleroCoordinator(hass, config_entry, transmitter, [1])
    cover = EleroCover(coordinator, "Cover", 1, "roller shutter", ["up"])
    group = EleroGroupCover(coordinator, "Group", "g1", [cover], ["up"])
    for entity in (cover, group):
        assert entity.state is None
        assert entity.is_opening is False
        assert entity.current_cover_position is None


async def test_initial_state(
    hass: HomeAssistant, config_entry: MockConfigEntry, stick: FakeStick
) -> None:
    stick.status[2] = STATUS_BOTTOM
    await _setup(hass, config_entry)

    state = hass.states.get(LIVING_ROOM)
    assert state.state == CoverState.OPEN
    assert state.attributes[ATTR_CURRENT_POSITION] == 100
    assert state.attributes[ATTR_ELERO_STATE] == "top position stop"
    assert state.attributes[ATTR_CHANNELS] == [1]
    assert state.attributes[ATTR_DEVICE_CLASS] == "blind"
    assert state.attributes[ATTR_SUPPORTED_FEATURES] == (
        CoverEntityFeature.OPEN
        | CoverEntityFeature.CLOSE
        | CoverEntityFeature.STOP
        | CoverEntityFeature.SET_POSITION
        | CoverEntityFeature.OPEN_TILT
        | CoverEntityFeature.CLOSE_TILT
    )
    assert hass.states.get(KITCHEN).state == CoverState.CLOSED


@pytest.mark.parametrize(
    ("service", "data", "payload", "expected_state"),
    [
        (SERVICE_OPEN_COVER, {}, PAYLOAD_UP, CoverState.OPENING),
        (SERVICE_CLOSE_COVER, {}, PAYLOAD_DOWN, CoverState.CLOSING),
        (SERVICE_STOP_COVER, {}, PAYLOAD_STOP, CoverState.OPEN),
        (
            SERVICE_SET_COVER_POSITION,
            {ATTR_POSITION: 75},
            PAYLOAD_INTERMEDIATE_POS,
            CoverState.OPEN,
        ),
        (
            SERVICE_OPEN_COVER_TILT,
            {},
            PAYLOAD_INTERMEDIATE_POS,
            CoverState.OPEN,
        ),
        (
            SERVICE_CLOSE_COVER_TILT,
            {},
            PAYLOAD_VENTILATION_POS_TILTING,
            CoverState.OPEN,
        ),
    ],
)
async def test_services(
    hass: HomeAssistant,
    config_entry: MockConfigEntry,
    stick: FakeStick,
    service: str,
    data: dict,
    payload: int,
    expected_state: str,
) -> None:
    await _setup(hass, config_entry)
    stick.sent.clear()

    await hass.services.async_call(
        COVER_DOMAIN, service, {ATTR_ENTITY_ID: LIVING_ROOM, **data}, blocking=True
    )

    assert stick.sent == [((1,), payload)]
    assert hass.states.get(LIVING_ROOM).state == expected_state


async def test_tilt_position_service(hass: HomeAssistant, stick: FakeStick) -> None:
    entry = elero_entry(
        [cover_options(4, "Tilt", features=["set_tilt_position", "stop_tilt"])]
    )
    await _setup(hass, entry)
    stick.sent.clear()

    await hass.services.async_call(
        COVER_DOMAIN,
        SERVICE_SET_COVER_TILT_POSITION,
        {ATTR_ENTITY_ID: "cover.tilt", ATTR_TILT_POSITION: 20},
        blocking=True,
    )
    await hass.services.async_call(
        COVER_DOMAIN, "stop_cover_tilt", {ATTR_ENTITY_ID: "cover.tilt"}, blocking=True
    )
    assert stick.sent == [
        ((4,), PAYLOAD_VENTILATION_POS_TILTING),
        ((4,), PAYLOAD_STOP),
    ]
    state = hass.states.get("cover.tilt")
    assert state.attributes[ATTR_CURRENT_TILT_POSITION] == 50


async def test_polling_updates_state(
    hass: HomeAssistant, config_entry: MockConfigEntry, stick: FakeStick
) -> None:
    await _setup(hass, config_entry)
    assert hass.states.get(LIVING_ROOM).state == CoverState.OPEN

    # E.g. moved by a wall switch or a MultiTel2 remote.
    stick.status[1] = STATUS_MOVING_UP
    stick.status[2] = 0x06  # overheated
    async_fire_time_changed(hass, dt_util.utcnow() + timedelta(seconds=61))
    await hass.async_block_till_done(wait_background_tasks=True)

    assert hass.states.get(LIVING_ROOM).state == CoverState.OPENING
    kitchen = hass.states.get(KITCHEN)
    assert kitchen.state == STATE_UNKNOWN
    assert kitchen.attributes[ATTR_ELERO_STATE] == "overheated"


async def test_unlearned_channel_is_unavailable(
    hass: HomeAssistant, config_entry: MockConfigEntry, stick: FakeStick
) -> None:
    stick.learned = {1}
    stick.status = {1: STATUS_TOP}
    await _setup(hass, config_entry)
    assert hass.states.get(LIVING_ROOM).state == CoverState.OPEN
    assert hass.states.get(KITCHEN).state == STATE_UNAVAILABLE


async def test_group_sends_one_telegram(
    hass: HomeAssistant, group_entry: MockConfigEntry, stick: FakeStick
) -> None:
    stick.status[2] = STATUS_BOTTOM
    await _setup(hass, group_entry)

    group = hass.states.get(GROUP)
    assert group is not None
    assert group.attributes[ATTR_CHANNELS] == [1, 2]
    assert group.attributes[ATTR_DEVICE_CLASS] == "blind"
    # One open, one closed -> not closed, average position.
    assert group.state == CoverState.OPEN
    assert group.attributes[ATTR_CURRENT_POSITION] == 50

    stick.sent.clear()
    stick.commands.clear()
    await hass.services.async_call(
        COVER_DOMAIN, SERVICE_CLOSE_COVER, {ATTR_ENTITY_ID: GROUP}, blocking=True
    )
    await hass.async_block_till_done()

    assert stick.sent == [((1, 2), PAYLOAD_DOWN)]
    assert len(stick.commands) == 1
    assert hass.states.get(LIVING_ROOM).state == CoverState.CLOSING
    assert hass.states.get(KITCHEN).state == CoverState.CLOSING
    assert hass.states.get(GROUP).state == CoverState.CLOSING
    # The office cover is not part of the group.
    assert hass.states.get("cover.office").state == CoverState.OPEN


async def test_group_follows_members(
    hass: HomeAssistant, group_entry: MockConfigEntry, stick: FakeStick
) -> None:
    await _setup(hass, group_entry)
    stick.status[1] = STATUS_BOTTOM
    stick.status[2] = STATUS_BOTTOM

    async_fire_time_changed(hass, dt_util.utcnow() + timedelta(seconds=61))
    await hass.async_block_till_done(wait_background_tasks=True)

    group = hass.states.get(GROUP)
    assert group.state == CoverState.CLOSED
    assert group.attributes[ATTR_CURRENT_POSITION] == 0


async def test_group_services(
    hass: HomeAssistant, group_entry: MockConfigEntry, stick: FakeStick
) -> None:
    await _setup(hass, group_entry)
    stick.sent.clear()
    for service in (SERVICE_OPEN_COVER, SERVICE_STOP_COVER, SERVICE_CLOSE_COVER_TILT):
        await hass.services.async_call(
            COVER_DOMAIN, service, {ATTR_ENTITY_ID: GROUP}, blocking=True
        )
    assert stick.sent == [
        ((1, 2), PAYLOAD_UP),
        ((1, 2), PAYLOAD_STOP),
        ((1, 2), PAYLOAD_VENTILATION_POS_TILTING),
    ]


async def test_group_without_configured_members(hass: HomeAssistant) -> None:
    entry = elero_entry([], [group_options("ghost", "Ghost", [7, 8], ["up"])])
    await _setup(hass, entry)
    assert hass.states.get("cover.ghost") is None


async def test_command_failure_raises(
    hass: HomeAssistant,
    config_entry: MockConfigEntry,
    stick: FakeStick,
    caplog: pytest.LogCaptureFixture,
) -> None:
    caplog.set_level(logging.INFO)
    await _setup(hass, config_entry)
    stick.silent = True
    with pytest.raises(HomeAssistantError) as exc_info:
        await hass.services.async_call(
            COVER_DOMAIN,
            SERVICE_OPEN_COVER,
            {ATTR_ENTITY_ID: LIVING_ROOM},
            blocking=True,
        )
    assert exc_info.value.translation_domain == DOMAIN
    assert exc_info.value.translation_key == "communication_error"
    assert exc_info.value.translation_placeholders["transmitter"] == SERIAL_NUMBER
    await hass.async_block_till_done()
    assert hass.states.get(LIVING_ROOM).state == STATE_UNAVAILABLE

    # Logged once when it becomes unavailable, not on every failed poll.
    for _ in range(2):
        async_fire_time_changed(hass, dt_util.utcnow() + timedelta(minutes=5))
        await hass.async_block_till_done(wait_background_tasks=True)
    assert caplog.text.count("channel 1 of transmitter") == 1
    assert "is unavailable" in caplog.text

    # The next successful poll makes the cover available again.
    stick.silent = False
    async_fire_time_changed(hass, dt_util.utcnow() + timedelta(minutes=5))
    # The poll runs as a background task; wait for it like the other tests do.
    await hass.async_block_till_done(wait_background_tasks=True)
    assert hass.states.get(LIVING_ROOM).state == CoverState.OPEN
    assert "channel 1 of transmitter 'A1B2C3D4' is available again" in caplog.text


async def test_unconfirmed_group_command(
    hass: HomeAssistant, group_entry: MockConfigEntry, stick: FakeStick
) -> None:
    """The real stick does not confirm group telegrams; that is no error."""
    await _setup(hass, group_entry)
    stick.confirm_groups = False
    stick.commands.clear()
    await hass.services.async_call(
        COVER_DOMAIN, SERVICE_CLOSE_COVER, {ATTR_ENTITY_ID: GROUP}, blocking=True
    )
    await hass.async_block_till_done()
    assert len(stick.commands) == 1
    assert hass.states.get(LIVING_ROOM).state == CoverState.CLOSING
    assert hass.states.get(KITCHEN).state == CoverState.CLOSING
    assert hass.states.get(GROUP).state == CoverState.CLOSING


async def test_group_command_failure_raises(
    hass: HomeAssistant, group_entry: MockConfigEntry, stick: FakeStick
) -> None:
    await _setup(hass, group_entry)
    stick.write_errors = 100
    with pytest.raises(HomeAssistantError):
        await hass.services.async_call(
            COVER_DOMAIN, SERVICE_CLOSE_COVER, {ATTR_ENTITY_ID: GROUP}, blocking=True
        )
    await hass.async_block_till_done()
    assert hass.states.get(LIVING_ROOM).state == STATE_UNAVAILABLE
    assert hass.states.get(KITCHEN).state == STATE_UNAVAILABLE


async def test_device_per_cover_and_group(
    hass: HomeAssistant,
    group_entry: MockConfigEntry,
    device_registry: dr.DeviceRegistry,
    entity_registry: er.EntityRegistry,
) -> None:
    """Every cover and group is a device, connected via the transmitter."""
    await _setup(hass, group_entry)
    hub = device_registry.async_get_device_by_identifier(
        (DOMAIN, SERIAL_NUMBER), group_entry.entry_id
    )
    assert hub.name == "Elero"
    assert er.async_entries_for_device(entity_registry, hub.id) == []
    devices = {
        device.name: device
        for device in dr.async_entries_for_config_entry(
            device_registry, group_entry.entry_id
        )
        if device.id != hub.id
    }
    assert sorted(devices) == ["Ground floor", "Kitchen", "Living room", "Office"]
    assert all(device.via_device_id == hub.id for device in devices.values())
    assert devices["Office"].model == "Roller shutter"
    assert sorted(
        entity.entity_id
        for entity in er.async_entries_for_device(
            entity_registry, devices["Living room"].id
        )
    ) == ["cover.living_room", "sensor.living_room_elero_state"]
    # The cover is the main entity of its device and shows the plain name.
    assert hass.states.get(LIVING_ROOM).attributes["friendly_name"] == "Living room"
    assert hass.states.get(GROUP).attributes["friendly_name"] == "Ground floor"


async def test_entity_moves_to_its_own_device(
    hass: HomeAssistant,
    config_entry: MockConfigEntry,
    device_registry: dr.DeviceRegistry,
    entity_registry: er.EntityRegistry,
) -> None:
    """A cover of 4.0.0 on the transmitter device gets a device of its own."""
    config_entry.add_to_hass(hass)
    hub = device_registry.async_get_or_create(
        config_entry_id=config_entry.entry_id,
        identifiers={(DOMAIN, SERIAL_NUMBER)},
        name="Elero",
    )
    area = ar.async_get(hass).async_create("Bathroom")
    for channel, name in ((1, "Living room"), (2, "Pantry")):
        entity = entity_registry.async_get_or_create(
            "cover",
            DOMAIN,
            f"{SERIAL_NUMBER}_{channel}",
            config_entry=config_entry,
            device_id=hub.id,
            suggested_object_id=name,
        )
        entity_registry.async_update_entity(
            entity.entity_id, name=name, area_id=area.id
        )

    await _setup(hass, config_entry)

    living_room = entity_registry.async_get(LIVING_ROOM)
    assert living_room.name is None
    assert living_room.area_id is None
    device = device_registry.async_get(living_room.device_id)
    assert device.name == "Living room"
    assert device.name_by_user is None
    assert device.area_id == area.id
    assert hass.states.get(LIVING_ROOM).attributes["friendly_name"] == "Living room"

    # A name the user gave the entity becomes the name of the device.
    kitchen = entity_registry.async_get("cover.pantry")
    kitchen_device = device_registry.async_get(kitchen.device_id)
    assert kitchen_device.name == "Kitchen"
    assert kitchen_device.name_by_user == "Pantry"
    assert hass.states.get("cover.pantry").attributes["friendly_name"] == "Pantry"
    # The move is a config entry migration: it runs once.
    assert config_entry.minor_version == 3


async def test_entity_move_runs_only_in_migration(
    hass: HomeAssistant,
    config_entry: MockConfigEntry,
    device_registry: dr.DeviceRegistry,
    entity_registry: er.EntityRegistry,
) -> None:
    """A migrated entry is not checked for 4.0.0 entities at every start."""
    config_entry.add_to_hass(hass)
    hass.config_entries.async_update_entry(config_entry, minor_version=3)
    hub = device_registry.async_get_or_create(
        config_entry_id=config_entry.entry_id,
        identifiers={(DOMAIN, SERIAL_NUMBER)},
        name="Elero",
    )
    entity = entity_registry.async_get_or_create(
        "cover",
        DOMAIN,
        f"{SERIAL_NUMBER}_1",
        config_entry=config_entry,
        device_id=hub.id,
        suggested_object_id="Living room",
    )
    entity_registry.async_update_entity(entity.entity_id, name="Living room")

    await _setup(hass, config_entry)

    assert entity_registry.async_get(LIVING_ROOM).name == "Living room"


async def test_group_unique_id(
    hass: HomeAssistant,
    group_entry: MockConfigEntry,
    entity_registry: er.EntityRegistry,
) -> None:
    await _setup(hass, group_entry)
    entity = entity_registry.async_get(GROUP)
    assert entity.unique_id == f"{SERIAL_NUMBER}_group_{GROUP_ID}"
    # The group entity belongs to the group subentry.
    group = next(
        sub for sub in group_entry.subentries.values() if sub.subentry_type == "group"
    )
    assert entity.config_subentry_id == group.subentry_id


async def test_legacy_platform_creates_no_entities(
    hass: HomeAssistant, caplog: pytest.LogCaptureFixture, ports: list
) -> None:
    ports.clear()
    assert await async_setup_component(
        hass,
        COVER_DOMAIN,
        {
            COVER_DOMAIN: {
                "platform": DOMAIN,
                "covers": {
                    "x": {
                        "serial_number": SERIAL_NUMBER,
                        "name": "x",
                        "channel": 1,
                        "device_class": "awning",
                        "supported_features": ["up"],
                    }
                },
            }
        },
    )
    await hass.async_block_till_done()
    assert hass.states.async_entity_ids(COVER_DOMAIN) == []
    assert "deprecated" in caplog.text


@pytest.mark.parametrize(
    ("position", "payload"),
    [
        (0, PAYLOAD_DOWN),
        (20, PAYLOAD_DOWN),
        (21, PAYLOAD_INTERMEDIATE_POS),
        (40, PAYLOAD_INTERMEDIATE_POS),
        (65, PAYLOAD_INTERMEDIATE_POS),
        (66, PAYLOAD_VENTILATION_POS_TILTING),
        (90, PAYLOAD_VENTILATION_POS_TILTING),
        (95, PAYLOAD_VENTILATION_POS_TILTING),
        (96, PAYLOAD_UP),
    ],
)
def test_position_to_payload_custom(position: int, payload: int) -> None:
    """Ventilation at 90% (near the top), intermediate at 40%."""
    assert position_to_payload(position, 90, 40) == payload


def _custom_cover(channel: int = 1, name: str = "Living room") -> dict:
    return cover_options(channel, name) | {
        CONF_VENTILATION_POSITION: 90,
        CONF_INTERMEDIATE_POSITION: 40,
        CONF_TILT_STEP: 0,
    }


@pytest.mark.parametrize(
    ("status", "position", "tilt"),
    [
        (STATUS_TILT, 90, 90),
        (STATUS_INTERMEDIATE, 40, 40),
        (STATUS_TOP, 100, 50),
        (STATUS_BOTTOM, 0, 50),
    ],
)
async def test_custom_positions_shown(
    hass: HomeAssistant, stick: FakeStick, status: int, position: int, tilt: int
) -> None:
    """The cover shows its own ventilation/intermediate position.

    The tilt position uses them too.
    """
    stick.status[1] = status
    await _setup(hass, elero_entry([_custom_cover()]))
    state = hass.states.get(LIVING_ROOM)
    assert state.attributes[ATTR_CURRENT_POSITION] == position
    assert state.attributes[ATTR_CURRENT_TILT_POSITION] == tilt


async def test_custom_positions_set_position(
    hass: HomeAssistant, stick: FakeStick
) -> None:
    await _setup(hass, elero_entry([_custom_cover()]))
    stick.sent.clear()
    await hass.services.async_call(
        COVER_DOMAIN,
        SERVICE_SET_COVER_POSITION,
        {ATTR_ENTITY_ID: LIVING_ROOM, ATTR_POSITION: 90},
        blocking=True,
    )
    assert stick.sent == [((1,), PAYLOAD_VENTILATION_POS_TILTING)]
    assert hass.states.get(LIVING_ROOM).attributes[ATTR_CURRENT_POSITION] == 90


async def test_custom_positions_set_tilt_position(
    hass: HomeAssistant, stick: FakeStick
) -> None:
    """The tilt slider calls up the closer of the cover's own positions."""
    cover = _custom_cover()
    cover["supported_features"] = [
        *cover["supported_features"],
        "set_tilt_position",
    ]
    await _setup(hass, elero_entry([cover]))
    stick.sent.clear()
    await hass.services.async_call(
        COVER_DOMAIN,
        SERVICE_SET_COVER_TILT_POSITION,
        {ATTR_ENTITY_ID: LIVING_ROOM, ATTR_TILT_POSITION: 85},
        blocking=True,
    )
    assert stick.sent == [((1,), PAYLOAD_VENTILATION_POS_TILTING)]
    assert hass.states.get(LIVING_ROOM).attributes[ATTR_CURRENT_TILT_POSITION] == 90


async def test_default_positions_without_settings(
    hass: HomeAssistant, config_entry: MockConfigEntry, stick: FakeStick
) -> None:
    """Covers configured before 4.7.0 keep 25% and 75%."""
    stick.status[1] = STATUS_TILT
    await _setup(hass, config_entry)
    assert hass.states.get(LIVING_ROOM).attributes[ATTR_CURRENT_POSITION] == 25


@pytest.mark.parametrize(
    ("direction", "payload"), [("up", PAYLOAD_UP), ("down", PAYLOAD_DOWN)]
)
async def test_tilt_step(
    hass: HomeAssistant, stick: FakeStick, direction: str, payload: int
) -> None:
    """A tilt step is UP or DOWN, then STOP after the configured time."""
    await _setup(hass, elero_entry([_custom_cover()]))
    stick.sent.clear()
    with patch("custom_components.elero.cover.asyncio.sleep") as sleep:
        await hass.services.async_call(
            DOMAIN,
            "tilt_step",
            {ATTR_ENTITY_ID: LIVING_ROOM, "direction": direction},
            blocking=True,
        )
    assert stick.sent == [((1,), payload), ((1,), PAYLOAD_STOP)]
    sleep.assert_awaited_once_with(0)


async def test_tilt_step_duration(
    hass: HomeAssistant, config_entry: MockConfigEntry, stick: FakeStick
) -> None:
    """The duration of the service call wins over the cover setting."""
    await _setup(hass, config_entry)
    stick.sent.clear()
    with patch("custom_components.elero.cover.asyncio.sleep") as sleep:
        await hass.services.async_call(
            DOMAIN,
            "tilt_step",
            {ATTR_ENTITY_ID: LIVING_ROOM, "direction": "down", "duration": 750},
            blocking=True,
        )
        sleep.assert_awaited_once_with(0.75)
        sleep.reset_mock()
        # Without a duration, the default of 20 ms is used.
        await hass.services.async_call(
            DOMAIN,
            "tilt_step",
            {ATTR_ENTITY_ID: LIVING_ROOM, "direction": "up"},
            blocking=True,
        )
        sleep.assert_awaited_once_with(0.02)
    assert stick.sent == [
        ((1,), PAYLOAD_DOWN),
        ((1,), PAYLOAD_STOP),
        ((1,), PAYLOAD_UP),
        ((1,), PAYLOAD_STOP),
    ]


async def test_tilt_step_group(hass: HomeAssistant, stick: FakeStick) -> None:
    """A group steps all its covers with one telegram each."""
    entry = elero_entry(
        [cover_options(1, "Living room"), cover_options(2, "Kitchen")],
        [group_options(GROUP_ID, "Ground floor", [1, 2], ["up", "down", "stop"])],
    )
    await _setup(hass, entry)
    stick.sent.clear()
    with patch("custom_components.elero.cover.asyncio.sleep"):
        await hass.services.async_call(
            DOMAIN,
            "tilt_step",
            {ATTR_ENTITY_ID: GROUP, "direction": "up"},
            blocking=True,
        )
    assert stick.sent == [((1, 2), PAYLOAD_UP), ((1, 2), PAYLOAD_STOP)]


@pytest.mark.parametrize(
    "data",
    [{"direction": "left"}, {"direction": "up", "duration": 10001}, {}],
)
async def test_tilt_step_invalid(
    hass: HomeAssistant, config_entry: MockConfigEntry, stick: FakeStick, data: dict
) -> None:
    await _setup(hass, config_entry)
    stick.sent.clear()
    with pytest.raises(vol.Invalid):
        await hass.services.async_call(
            DOMAIN, "tilt_step", {ATTR_ENTITY_ID: LIVING_ROOM, **data}, blocking=True
        )
    assert stick.sent == []
