"""Tests for setting up the Elero integration and the YAML import."""

from __future__ import annotations

from typing import Any
from unittest.mock import patch

import pytest
from pytest_homeassistant_custom_component.common import MockConfigEntry

from homeassistant.config_entries import ConfigEntryState, ConfigSubentryData
from homeassistant.const import CONF_DEVICE_CLASS, CONF_NAME
from homeassistant.core import HomeAssistant
from homeassistant.helpers import (
    area_registry as ar,
    device_registry as dr,
    entity_registry as er,
    issue_registry as ir,
)
from homeassistant.setup import async_setup_component

from custom_components.elero.const import (
    CONF_CHANNEL,
    CONF_CHANNELS,
    CONF_CONNECTION,
    CONF_DEVICE_PATH,
    CONF_DIMMABLE,
    CONF_GROUP_ID,
    CONF_REMOTE_TRANSMITTERS_ADDRESS,
    CONF_SUBENTRY_ID,
    CONF_SUPPORTED_FEATURES,
    CONF_TILT_STEP,
    CONF_VENTILATION_POSITION,
    CONF_YAML_IMPORTED,
    CONNECTION_REMOTE,
    DOMAIN,
    SUBENTRY_GROUP,
)

from .conftest import (
    DEVICE_PATH,
    SERIAL_NUMBER,
    FakePort,
    FakeStick,
    cover_options,
    cover_subentry_data,
    elero_entry,
    elero_entry_v2,
    group_options,
    light_options,
    serial_entry_data,
    subentry_id,
)

YAML_CONFIG: dict[str, Any] = {
    DOMAIN: {
        "transmitters": [
            {
                "serial_number": SERIAL_NUMBER,
                "baudrate": 38400,
                "bytesize": 8,
                "parity": "N",
                "stopbits": 1,
            }
        ]
    },
    "cover": [
        {
            "platform": DOMAIN,
            "covers": {
                "livingroom_door": {
                    "serial_number": SERIAL_NUMBER,
                    "name": "livingroom_door",
                    "channel": 1,
                    "device_class": "rolling door",
                    "supported_features": ["up", "down", "stop"],
                },
                "livingroom_window": {
                    "serial_number": SERIAL_NUMBER,
                    "name": "livingroom_window",
                    "channel": 2,
                    "device_class": "venetian blind",
                    "supported_features": ["up", "down", "stop", "open_tilt"],
                },
                "unknown_stick": {
                    "serial_number": "OTHER",
                    "name": "unknown",
                    "channel": 3,
                    "device_class": "venetian blind",
                    "supported_features": ["up"],
                },
            },
        }
    ],
}


async def test_setup_entry(
    hass: HomeAssistant,
    config_entry: MockConfigEntry,
    device_registry: dr.DeviceRegistry,
    entity_registry: er.EntityRegistry,
) -> None:
    config_entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(config_entry.entry_id)
    await hass.async_block_till_done()
    assert config_entry.state is ConfigEntryState.LOADED

    hub = device_registry.async_get_device_by_identifier(
        (DOMAIN, SERIAL_NUMBER), config_entry.entry_id
    )
    assert hub is not None
    assert hub.serial_number == SERIAL_NUMBER

    # Every cover is a device of its own, connected via the transmitter.
    cover = device_registry.async_get_device_by_identifier(
        (DOMAIN, f"{SERIAL_NUMBER}_1"), config_entry.entry_id
    )
    assert cover is not None
    assert cover.name == "Living room"
    assert cover.via_device_id == hub.id

    entity_id = entity_registry.async_get_entity_id(
        "cover", DOMAIN, f"{SERIAL_NUMBER}_1"
    )
    assert entity_id == "cover.living_room"
    entity = entity_registry.async_get(entity_id)
    assert entity.config_entry_id == config_entry.entry_id
    assert entity.device_id == cover.id
    # The cover, its state sensor and its device belong to the cover subentry,
    # so the device page links to the cover settings.
    living_room = subentry_id(config_entry, "cover", "Living room")
    assert entity.config_subentry_id == living_room
    assert cover.config_subentry_id == living_room
    sensor = entity_registry.async_get("sensor.living_room_elero_state")
    assert sensor.config_subentry_id == living_room
    assert hub.config_subentry_id is None


async def test_setup_entry_not_ready(
    hass: HomeAssistant,
    config_entry: MockConfigEntry,
    stick: FakeStick,
    ports: list[FakePort],
) -> None:
    stick.fail_open = True
    config_entry.add_to_hass(hass)
    await hass.config_entries.async_setup(config_entry.entry_id)
    assert config_entry.state is ConfigEntryState.SETUP_RETRY


async def test_setup_entry_rediscovers_moved_stick(
    hass: HomeAssistant,
    config_entry: MockConfigEntry,
    stick: FakeStick,
    mock_serial: dict[str, Any],
) -> None:
    """A stale device path is replaced by the path found via the serial number."""
    stick.bad_ports.add("/dev/ttyUSB7")
    entry = MockConfigEntry(
        domain=DOMAIN,
        unique_id=SERIAL_NUMBER,
        data={**config_entry.data, CONF_DEVICE_PATH: "/dev/ttyUSB7"},
    )
    entry.add_to_hass(hass)

    assert await hass.config_entries.async_setup(entry.entry_id)
    assert entry.state is ConfigEntryState.LOADED
    assert mock_serial["opened"][-1]["port"] == DEVICE_PATH


async def test_unload_entry(hass: HomeAssistant, config_entry: MockConfigEntry) -> None:
    config_entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(config_entry.entry_id)
    await hass.async_block_till_done()
    transmitter = config_entry.runtime_data.transmitter
    port = transmitter._serial

    assert await hass.config_entries.async_unload(config_entry.entry_id)
    assert config_entry.state is ConfigEntryState.NOT_LOADED
    assert not port.is_open
    assert not transmitter.connected


async def test_yaml_import_takes_over_existing_entities(
    hass: HomeAssistant,
    entity_registry: er.EntityRegistry,
    issue_registry: ir.IssueRegistry,
) -> None:
    """Entities of the legacy YAML platform keep their entity ID and name."""
    legacy = entity_registry.async_get_or_create(
        "cover",
        DOMAIN,
        f"{SERIAL_NUMBER}_1",
        suggested_object_id="livingroom_door",
        original_name="livingroom_door",
    )
    area = ar.async_get(hass).async_create("Wohnzimmer")
    entity_registry.async_update_entity(
        legacy.entity_id, name="Wohnzimmer Tür", area_id=area.id
    )
    assert legacy.config_entry_id is None

    assert await async_setup_component(hass, DOMAIN, YAML_CONFIG)
    assert await async_setup_component(hass, "cover", YAML_CONFIG)
    await hass.async_block_till_done()

    entries = hass.config_entries.async_entries(DOMAIN)
    assert len(entries) == 1
    entry = entries[0]
    assert entry.unique_id == SERIAL_NUMBER
    assert entry.data[CONF_DEVICE_PATH] == DEVICE_PATH
    assert entry.state is ConfigEntryState.LOADED

    covers = _covers(entry)
    assert set(covers) == {1, 2}
    # The custom entity name is shown in the options.
    assert covers[1][CONF_NAME] == "Wohnzimmer Tür"
    assert covers[2][CONF_NAME] == "livingroom_window"
    assert covers[1][CONF_DEVICE_CLASS] == "rolling door"
    assert covers[2][CONF_SUPPORTED_FEATURES] == [
        "up",
        "down",
        "stop",
        "open_tilt",
    ]

    taken_over = entity_registry.async_get(legacy.entity_id)
    assert taken_over.entity_id == "cover.livingroom_door"
    # Name and area are kept: the cover's own device has them.
    assert taken_over.name is None
    assert taken_over.area_id is None
    device = dr.async_get(hass).async_get(taken_over.device_id)
    assert device.identifiers == {(DOMAIN, f"{SERIAL_NUMBER}_1")}
    assert device.name == "Wohnzimmer Tür"
    assert device.area_id == area.id
    assert taken_over.config_entry_id == entry.entry_id
    assert taken_over.device_id is not None
    state = hass.states.get("cover.livingroom_door")
    assert state is not None
    assert state.attributes["friendly_name"] == "Wohnzimmer Tür"

    # One YAML cover references an unknown transmitter: the YAML must stay.
    issue = issue_registry.async_get_issue(DOMAIN, "yaml_import_incomplete")
    assert issue is not None
    assert "OTHER" in issue.translation_placeholders["problems"]
    assert issue_registry.async_get_issue(DOMAIN, "deprecated_yaml") is None


async def test_yaml_import_keeps_ui_changes(
    hass: HomeAssistant, config_entry: MockConfigEntry
) -> None:
    """A repeated import only adds channels that are not configured yet."""
    config_entry.add_to_hass(hass)

    assert await async_setup_component(hass, DOMAIN, YAML_CONFIG)
    await hass.async_block_till_done()

    titles = {
        channel: cover[CONF_NAME] for channel, cover in _covers(config_entry).items()
    }
    # Channel 1 and 2 already existed with names from the UI.
    assert titles == {1: "Living room", 2: "Kitchen"}
    assert len(hass.config_entries.async_entries(DOMAIN)) == 1


async def test_yaml_import_adds_missing_channels(
    hass: HomeAssistant,
) -> None:
    entry = MockConfigEntry(
        domain=DOMAIN,
        unique_id=SERIAL_NUMBER,
        version=3,
        data={CONF_CONNECTION: "serial", CONF_DEVICE_PATH: DEVICE_PATH},
    )
    entry.add_to_hass(hass)
    entry.mock_state(hass, ConfigEntryState.NOT_LOADED)

    from custom_components.elero.config_flow import EleroConfigFlow

    flow = EleroConfigFlow()
    flow.hass = hass
    flow.context = {"source": "import"}
    result = await flow.async_step_import(
        {
            "serial_number": SERIAL_NUMBER,
            CONF_CONNECTION: "serial",
            CONF_DEVICE_PATH: DEVICE_PATH,
            "covers": [
                {
                    "name": "A",
                    CONF_CHANNEL: 4,
                    CONF_DEVICE_CLASS: "awning",
                    CONF_SUPPORTED_FEATURES: ["up"],
                },
                {
                    "name": "A duplicate",
                    CONF_CHANNEL: 4,
                    CONF_DEVICE_CLASS: "awning",
                    CONF_SUPPORTED_FEATURES: ["up"],
                },
            ],
        }
    )
    assert result["reason"] == "already_configured"
    assert [cover[CONF_NAME] for cover in _covers(entry).values()] == ["A"]
    assert entry.data[CONF_YAML_IMPORTED]

    # The YAML is imported only once: covers removed in the UI or added to the
    # YAML later are not touched.
    flow = EleroConfigFlow()
    flow.hass = hass
    flow.context = {"source": "import"}
    result = await flow.async_step_import(
        {
            "serial_number": SERIAL_NUMBER,
            CONF_CONNECTION: "serial",
            CONF_DEVICE_PATH: DEVICE_PATH,
            "covers": [
                {
                    "name": "B",
                    CONF_CHANNEL: 5,
                    CONF_DEVICE_CLASS: "awning",
                    CONF_SUPPORTED_FEATURES: ["up"],
                }
            ],
        }
    )
    assert result["reason"] == "already_configured"
    assert [cover[CONF_NAME] for cover in _covers(entry).values()] == ["A"]


async def test_yaml_import_does_not_resurrect_deleted_covers(
    hass: HomeAssistant,
) -> None:
    assert await async_setup_component(hass, DOMAIN, YAML_CONFIG)
    assert await async_setup_component(hass, "cover", YAML_CONFIG)
    await hass.async_block_till_done()
    entry = hass.config_entries.async_entries(DOMAIN)[0]
    assert entry.data[CONF_YAML_IMPORTED]
    assert len(_covers(entry)) == 2
    hass.config_entries.async_remove_subentry(
        entry, _covers(entry)[1][CONF_SUBENTRY_ID]
    )
    await hass.async_block_till_done()

    from custom_components.elero import _async_collect_yaml_imports

    imports, _ = await _async_collect_yaml_imports(hass, YAML_CONFIG)
    for data in imports:
        await hass.config_entries.flow.async_init(
            DOMAIN, context={"source": "import"}, data=data
        )
    await hass.async_block_till_done()
    assert list(_covers(entry)) == [2]


async def test_yaml_autodiscovery_without_transmitters(
    hass: HomeAssistant, issue_registry: ir.IssueRegistry
) -> None:
    """An empty 'elero:' section imports every connected stick."""
    assert await async_setup_component(hass, DOMAIN, {DOMAIN: None})
    await hass.async_block_till_done()
    entries = hass.config_entries.async_entries(DOMAIN)
    assert len(entries) == 1
    assert entries[0].data[CONF_DEVICE_PATH] == DEVICE_PATH
    assert entries[0].subentries == {}
    assert issue_registry.async_get_issue(DOMAIN, "deprecated_yaml") is not None
    assert issue_registry.async_get_issue(DOMAIN, "yaml_import_incomplete") is None


async def test_yaml_remote_transmitter(
    hass: HomeAssistant, ports: list, issue_registry: ir.IssueRegistry
) -> None:
    ports.clear()
    config = {
        DOMAIN: {
            "remote_transmitters": [
                {"serial_number": "REMOTE1", "address": "10.0.0.2:2000"}
            ],
            "transmitters": [{"serial_number": "MISSING"}, {"device_path": "/dev/x"}],
        }
    }
    assert await async_setup_component(hass, DOMAIN, config)
    await hass.async_block_till_done()
    entries = hass.config_entries.async_entries(DOMAIN)
    assert len(entries) == 1
    assert entries[0].unique_id == "REMOTE1"
    assert entries[0].data[CONF_CONNECTION] == CONNECTION_REMOTE
    assert entries[0].data[CONF_REMOTE_TRANSMITTERS_ADDRESS] == "10.0.0.2:2000"
    issue = issue_registry.async_get_issue(DOMAIN, "yaml_import_incomplete")
    assert "MISSING" in issue.translation_placeholders["problems"]
    assert "/dev/x" in issue.translation_placeholders["problems"]


async def test_no_yaml(hass: HomeAssistant, issue_registry: ir.IssueRegistry) -> None:
    assert await async_setup_component(hass, DOMAIN, {})
    await hass.async_block_till_done()
    assert hass.config_entries.async_entries(DOMAIN) == []
    assert issue_registry.async_get_issue(DOMAIN, "deprecated_yaml") is None


async def test_remove_orphaned_device(
    hass: HomeAssistant,
    config_entry: MockConfigEntry,
    device_registry: dr.DeviceRegistry,
) -> None:
    from custom_components.elero import async_remove_config_entry_device

    config_entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(config_entry.entry_id)
    await hass.async_block_till_done()

    hub = device_registry.async_get_device_by_identifier(
        (DOMAIN, SERIAL_NUMBER), config_entry.entry_id
    )
    orphan = device_registry.async_get_or_create(
        config_entry_id=config_entry.entry_id,
        identifiers={(DOMAIN, f"{SERIAL_NUMBER}_9")},
    )
    assert not await async_remove_config_entry_device(hass, config_entry, hub)
    assert await async_remove_config_entry_device(hass, config_entry, orphan)


async def test_migrate_subentries_to_options(
    hass: HomeAssistant,
    device_registry: dr.DeviceRegistry,
    entity_registry: er.EntityRegistry,
) -> None:
    """Version 1 covers and groups end up as version 3 subentries.

    Version 1 subentries had all entities on one device per subentry; the
    migration goes through version 2 (options) to version 3 (a subentry per
    cover and group, each with a device of its own).
    """
    entry = MockConfigEntry(
        domain=DOMAIN,
        title=f"Elero Transmitter {SERIAL_NUMBER}",
        unique_id=SERIAL_NUMBER,
        version=1,
        data=serial_entry_data(),
        subentries_data=[
            cover_subentry_data(1, "livingroom_door"),
            cover_subentry_data(2, "Kitchen", device_class="roller shutter"),
            ConfigSubentryData(
                data={CONF_CHANNELS: [1, 2], CONF_SUPPORTED_FEATURES: ["up"]},
                subentry_type=SUBENTRY_GROUP,
                title="Ground floor",
                unique_id=None,
            ),
        ],
    )
    entry.add_to_hass(hass)
    area = ar.async_get(hass).async_create("Wohnzimmer")
    subentries = {sub.title: sub.subentry_id for sub in entry.subentries.values()}
    group_id = subentries["Ground floor"]

    # The state of version 1: one device per cover and group.
    old_devices = {}
    for title, unique_id in (
        ("livingroom_door", f"{SERIAL_NUMBER}_1"),
        ("Kitchen", f"{SERIAL_NUMBER}_2"),
        ("Ground floor", f"{SERIAL_NUMBER}_group_{group_id}"),
    ):
        device = device_registry.async_get_or_create(
            config_entry_id=entry.entry_id,
            config_subentry_id=subentries[title],
            identifiers={(DOMAIN, unique_id)},
            name=title,
        )
        old_devices[title] = device.id
        entity_registry.async_get_or_create(
            "cover",
            DOMAIN,
            unique_id,
            config_entry=entry,
            config_subentry_id=subentries[title],
            device_id=device.id,
            suggested_object_id=title,
        )
    device_registry.async_update_device(
        old_devices["livingroom_door"],
        name_by_user="Wohnzimmer Tür",
        area_id=area.id,
    )

    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()

    assert entry.version == 3
    assert entry.options == {}
    assert [
        (channel, cover[CONF_NAME], cover[CONF_DEVICE_CLASS])
        for channel, cover in _covers(entry).items()
    ] == [(1, "livingroom_door", "venetian blind"), (2, "Kitchen", "roller shutter")]
    groups = [sub for sub in entry.subentries.values() if sub.subentry_type == "group"]
    assert [(sub.title, dict(sub.data)) for sub in groups] == [
        (
            "Ground floor",
            {
                CONF_GROUP_ID: group_id,
                CONF_CHANNELS: [1, 2],
                CONF_SUPPORTED_FEATURES: ["up"],
            },
        )
    ]

    hub = device_registry.async_get_device_by_identifier(
        (DOMAIN, SERIAL_NUMBER), entry.entry_id
    )
    assert hub.config_subentry_id is None
    devices = dr.async_entries_for_config_entry(device_registry, entry.entry_id)
    # The transmitter and a device per cover and group, each in its subentry.
    assert len(devices) == 4
    for device in devices:
        assert device.config_entry_id == entry.entry_id
        if device.id != hub.id:
            assert device.config_subentry_id in entry.subentries

    # Entity IDs are kept, name and area of the old device are on the new one.
    door = entity_registry.async_get("cover.livingroom_door")
    assert door.config_subentry_id == _covers(entry)[1][CONF_SUBENTRY_ID]
    assert door.name is None
    assert door.area_id is None
    door_device = device_registry.async_get(door.device_id)
    assert door_device.via_device_id == hub.id
    assert door_device.name_by_user == "Wohnzimmer Tür"
    assert door_device.area_id == area.id
    assert hass.states.get("cover.livingroom_door").attributes["friendly_name"] == (
        "Wohnzimmer Tür"
    )
    group = entity_registry.async_get("cover.ground_floor")
    assert group.unique_id == f"{SERIAL_NUMBER}_group_{group_id}"
    assert device_registry.async_get(group.device_id).name == "Ground floor"
    assert hass.states.get("cover.ground_floor") is not None
    assert hass.states.get("cover.kitchen") is not None


async def test_removed_cover_entity_is_deleted(
    hass: HomeAssistant,
    config_entry: MockConfigEntry,
    entity_registry: er.EntityRegistry,
) -> None:
    config_entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(config_entry.entry_id)
    await hass.async_block_till_done()
    assert entity_registry.async_get("cover.kitchen") is not None

    hass.config_entries.async_remove_subentry(
        config_entry, subentry_id(config_entry, "cover", "Kitchen")
    )
    await hass.async_block_till_done()
    assert entity_registry.async_get("cover.kitchen") is None
    assert hass.states.get("cover.kitchen") is None
    assert entity_registry.async_get("cover.living_room") is not None


async def test_device_names_of_several_transmitters(
    hass: HomeAssistant,
    config_entry: MockConfigEntry,
    device_registry: dr.DeviceRegistry,
) -> None:
    """The first transmitter is "Elero", further ones get the serial number."""
    second = MockConfigEntry(
        domain=DOMAIN,
        title="Elero Transmitter REMOTE1",
        unique_id="REMOTE1",
        version=3,
        data={
            CONF_CONNECTION: CONNECTION_REMOTE,
            CONF_REMOTE_TRANSMITTERS_ADDRESS: "10.0.0.2:2000",
            "serial_number": "REMOTE1",
        },
    )
    config_entry.add_to_hass(hass)
    second.add_to_hass(hass)
    # Setting up the integration sets up both entries.
    assert await hass.config_entries.async_setup(config_entry.entry_id)
    await hass.async_block_till_done()
    assert second.state is ConfigEntryState.LOADED

    first_hub = device_registry.async_get_device_by_identifier(
        (DOMAIN, SERIAL_NUMBER), config_entry.entry_id
    )
    second_hub = device_registry.async_get_device_by_identifier(
        (DOMAIN, "REMOTE1"), second.entry_id
    )
    assert first_hub.name == "Elero"
    assert second_hub.name == "Elero REMOTE1"


def _covers(entry: MockConfigEntry) -> dict[int, dict[str, Any]]:
    """Return the cover subentries by channel, as name and data."""
    return {
        cover[CONF_CHANNEL]: cover
        for cover in (
            {**sub.data, CONF_NAME: sub.title, CONF_SUBENTRY_ID: sub.subentry_id}
            for sub in entry.subentries.values()
            if sub.subentry_type == "cover"
        )
    }


def _v2_registry(
    hass: HomeAssistant, entry: MockConfigEntry
) -> dict[str, dr.DeviceEntry]:
    """Create the devices and entities of a version 2 entry (no subentries)."""
    device_registry = dr.async_get(hass)
    entity_registry = er.async_get(hass)
    hub = device_registry.async_get_or_create(
        config_entry_id=entry.entry_id, identifiers={(DOMAIN, SERIAL_NUMBER)}
    )
    devices = {}
    for domain, unique_id, object_id in (
        ("cover", f"{SERIAL_NUMBER}_1", "living_room"),
        ("cover", f"{SERIAL_NUMBER}_group_g1", "ground_floor"),
        ("light", f"{SERIAL_NUMBER}_light_5", "terrace"),
    ):
        device = device_registry.async_get_or_create(
            config_entry_id=entry.entry_id,
            identifiers={(DOMAIN, unique_id)},
        )
        device_registry.async_update_device(device.id, via_device_id=hub.id)
        devices[object_id] = device
        entity_registry.async_get_or_create(
            domain,
            DOMAIN,
            unique_id,
            config_entry=entry,
            device_id=device.id,
            suggested_object_id=object_id,
        )
    entity_registry.async_get_or_create(
        "sensor",
        DOMAIN,
        f"{SERIAL_NUMBER}_1_elero_state",
        config_entry=entry,
        device_id=devices["living_room"].id,
        suggested_object_id="living_room_elero_state",
    )
    # A position button the user enabled (4.9.0).
    entity_registry.async_get_or_create(
        "button",
        DOMAIN,
        f"{SERIAL_NUMBER}_1_ventilation",
        config_entry=entry,
        device_id=devices["living_room"].id,
        suggested_object_id="living_room_ventilation_position",
    )
    return devices


def _v2_entry() -> MockConfigEntry:
    return elero_entry_v2(
        [
            cover_options(1, "Living room")
            | {CONF_VENTILATION_POSITION: 10, CONF_TILT_STEP: 300},
            cover_options(2, "Kitchen"),
        ],
        [group_options("g1", "Ground floor", [1, 2], ["up"])],
        scan_interval=90,
        lights=[light_options(5, "Terrace", dimmable=True)],
    )


async def _assert_migrated_to_subentries(
    hass: HomeAssistant, entry: MockConfigEntry, devices: dict[str, dr.DeviceEntry]
) -> None:
    device_registry = dr.async_get(hass)
    entity_registry = er.async_get(hass)
    assert entry.version == 3
    assert entry.minor_version == 3
    # The polling interval is no longer an option (4.11.0).
    assert entry.options == {}
    subs = {sub.title: sub for sub in entry.subentries.values()}
    assert set(subs) == {"Living room", "Kitchen", "Ground floor", "Terrace"}
    living_room = subs["Living room"]
    assert living_room.subentry_type == "cover"
    assert living_room.unique_id == "channel_1"
    assert living_room.data[CONF_VENTILATION_POSITION] == 10
    assert living_room.data[CONF_TILT_STEP] == 300
    assert CONF_NAME not in living_room.data
    assert subs["Ground floor"].data[CONF_GROUP_ID] == "g1"
    assert subs["Terrace"].subentry_type == "light"
    assert subs["Terrace"].data == {CONF_CHANNEL: 5, CONF_DIMMABLE: True}

    # Devices and entities moved to their subentry; IDs, names, areas kept.
    for object_id, title, domains in (
        ("living_room", "Living room", ("cover", "sensor")),
        ("ground_floor", "Ground floor", ("cover",)),
        ("terrace", "Terrace", ("light",)),
    ):
        device = device_registry.async_get(devices[object_id].id)
        assert device.config_subentry_id == subs[title].subentry_id, title
        for domain in domains:
            suffix = "_elero_state" if domain == "sensor" else ""
            entity = entity_registry.async_get(f"{domain}.{object_id}{suffix}")
            assert entity.config_subentry_id == subs[title].subentry_id
            assert entity.device_id == device.id
    button = entity_registry.async_get("button.living_room_ventilation_position")
    assert button.config_subentry_id == subs["Living room"].subentry_id
    assert button.device_id == devices["living_room"].id
    assert button.disabled_by is None
    assert hass.states.get("button.living_room_ventilation_position") is not None
    assert device_registry.async_get(devices["living_room"].id).name_by_user == (
        "Wohnzimmer Rollo"
    )
    hub = device_registry.async_get_device_by_identifier(
        (DOMAIN, SERIAL_NUMBER), entry.entry_id
    )
    assert hub.config_subentry_id is None

    assert entry.state is ConfigEntryState.LOADED
    assert hass.states.get("cover.living_room").attributes["friendly_name"] == (
        "Wohnzimmer Rollo"
    )
    assert hass.states.get("cover.ground_floor") is not None
    assert hass.states.get("light.terrace") is not None
    assert entry.runtime_data.covers[1]._ventilation_position == 10


async def test_migrate_options_to_subentries(hass: HomeAssistant) -> None:
    """Version 2 covers, groups and lights become version 3 subentries."""
    entry = _v2_entry()
    entry.add_to_hass(hass)
    devices = _v2_registry(hass, entry)
    dr.async_get(hass).async_update_device(
        devices["living_room"].id, name_by_user="Wohnzimmer Rollo"
    )

    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    await _assert_migrated_to_subentries(hass, entry, devices)


async def test_migrate_options_to_subentries_before_2026_8(
    hass: HomeAssistant,
) -> None:
    """Without new_config_subentry_id the deprecated add/remove calls move it."""
    entry = _v2_entry()
    entry.add_to_hass(hass)
    devices = _v2_registry(hass, entry)
    device_registry = dr.async_get(hass)
    device_registry.async_update_device(
        devices["living_room"].id, name_by_user="Wohnzimmer Rollo"
    )

    update_device = device_registry.async_update_device
    calls: list[dict[str, Any]] = []

    def _old_update_device(device_id: str, **kwargs: Any) -> Any:
        if "new_config_subentry_id" in kwargs:
            raise TypeError("unexpected keyword argument 'new_config_subentry_id'")
        calls.append(kwargs)
        return update_device(device_id, **kwargs)

    with patch.object(
        device_registry, "async_update_device", side_effect=_old_update_device
    ):
        assert await hass.config_entries.async_setup(entry.entry_id)
        await hass.async_block_till_done()

    assert {"add_config_subentry_id", "add_config_entry_id"} <= set(calls[0])
    assert calls[1]["remove_config_subentry_id"] is None
    await _assert_migrated_to_subentries(hass, entry, devices)


async def test_migrate_drops_duplicate_channel(hass: HomeAssistant) -> None:
    """A channel used by a cover and a light is kept for the cover only."""
    entry = elero_entry_v2([cover_options(5, "Cover")], lights=[light_options(5)])
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    assert entry.version == 3
    assert [sub.title for sub in entry.subentries.values()] == ["Cover"]


async def test_migrate_future_version(hass: HomeAssistant) -> None:
    entry = MockConfigEntry(
        domain=DOMAIN, unique_id=SERIAL_NUMBER, version=4, data=serial_entry_data()
    )
    entry.add_to_hass(hass)
    await hass.config_entries.async_setup(entry.entry_id)
    assert entry.state is ConfigEntryState.MIGRATION_ERROR


@pytest.mark.parametrize(
    ("language", "state_suffix"),
    [("en", "elero_state"), ("hu", "elero_allapot")],
)
async def test_entity_ids_generated_from_device_names(
    hass: HomeAssistant,
    mock_serial: dict[str, Any],
    language: str,
    state_suffix: str,
) -> None:
    """Home Assistant generates entity IDs from the device and entity names.

    Covers, groups and lights take the device name. The state sensor adds
    its translated name, in the language of Home Assistant.
    """
    hass.config.language = language
    entry = elero_entry(
        [cover_options(1, "Étkező"), cover_options(2, "Living room")],
        groups=[group_options("g1", "Ground floor", [1, 2], ["up", "down"])],
        lights=[light_options(5, "Terrace")],
    )
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()

    for entity_id in (
        "cover.etkezo",
        "cover.living_room",
        "cover.ground_floor",
        "light.terrace",
        f"sensor.etkezo_{state_suffix}",
        f"sensor.living_room_{state_suffix}",
    ):
        assert hass.states.get(entity_id) is not None, entity_id


async def test_existing_entity_ids_kept(
    hass: HomeAssistant,
    mock_serial: dict[str, Any],
    entity_registry: er.EntityRegistry,
) -> None:
    """Entity IDs already in the registry, also renamed ones, are kept."""
    entry = elero_entry(
        [cover_options(1, "Living room")], lights=[light_options(5, "Terrace")]
    )
    entry.add_to_hass(hass)
    for domain, unique_id, object_id in (
        ("cover", f"{SERIAL_NUMBER}_1", "nappali_kezi"),
        ("sensor", f"{SERIAL_NUMBER}_1_elero_state", "nappali_allapot"),
        ("light", f"{SERIAL_NUMBER}_light_5", "terasz_lampa"),
    ):
        entity_registry.async_get_or_create(
            domain,
            DOMAIN,
            unique_id,
            suggested_object_id=object_id,
            config_entry=entry,
        )
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()

    for entity_id in (
        "cover.nappali_kezi",
        "sensor.nappali_allapot",
        "light.terasz_lampa",
    ):
        assert hass.states.get(entity_id) is not None, entity_id
    assert hass.states.get("cover.living_room") is None
    assert hass.states.get("light.terrace") is None


async def test_elero_state_attribute_deprecation_notice(
    hass: HomeAssistant,
    config_entry: MockConfigEntry,
    issue_registry: ir.IssueRegistry,
    caplog: pytest.LogCaptureFixture,
) -> None:
    """Covers get a notice that their elero_state attribute goes in 5.0.0."""
    config_entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(config_entry.entry_id)
    await hass.async_block_till_done()

    issue = issue_registry.async_get_issue(DOMAIN, "deprecated_elero_state_attribute")
    assert issue is not None
    assert issue.severity is ir.IssueSeverity.WARNING
    assert not issue.is_fixable
    assert issue.translation_key == "deprecated_elero_state_attribute"
    assert caplog.text.count("elero_state attribute of Elero covers is deprecated") == 1
    # A reload logs nothing again; an ignored notice stays ignored.
    ir.async_ignore_issue(hass, DOMAIN, "deprecated_elero_state_attribute", True)
    assert await hass.config_entries.async_reload(config_entry.entry_id)
    await hass.async_block_till_done()
    assert caplog.text.count("elero_state attribute of Elero covers is deprecated") == 1
    issue = issue_registry.async_get_issue(DOMAIN, "deprecated_elero_state_attribute")
    assert issue.dismissed_version is not None


async def test_no_elero_state_notice_without_covers(
    hass: HomeAssistant, issue_registry: ir.IssueRegistry
) -> None:
    """Only lights: their elero_state attribute stays, so no notice."""
    entry = elero_entry([], lights=[light_options(5, "Terrace")])
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()

    assert (
        issue_registry.async_get_issue(DOMAIN, "deprecated_elero_state_attribute")
        is None
    )
