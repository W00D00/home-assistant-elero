"""Tests for setting up the Elero integration and the YAML import."""

from __future__ import annotations

from typing import Any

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
    CONF_COVERS,
    CONF_DEVICE_PATH,
    CONF_GROUP_ID,
    CONF_GROUPS,
    CONF_REMOTE_TRANSMITTERS_ADDRESS,
    CONF_SUPPORTED_FEATURES,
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
    cover_subentry_data,
    serial_entry_data,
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
    assert entity.config_subentry_id is None
    assert entity.device_id == cover.id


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

    covers = {cover[CONF_CHANNEL]: cover for cover in entry.options[CONF_COVERS]}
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
        cover[CONF_CHANNEL]: cover[CONF_NAME]
        for cover in config_entry.options[CONF_COVERS]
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
        version=2,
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
    assert [cover[CONF_NAME] for cover in entry.options[CONF_COVERS]] == ["A"]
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
    assert [cover[CONF_NAME] for cover in entry.options[CONF_COVERS]] == ["A"]


async def test_yaml_import_does_not_resurrect_deleted_covers(
    hass: HomeAssistant,
) -> None:
    assert await async_setup_component(hass, DOMAIN, YAML_CONFIG)
    assert await async_setup_component(hass, "cover", YAML_CONFIG)
    await hass.async_block_till_done()
    entry = hass.config_entries.async_entries(DOMAIN)[0]
    assert entry.data[CONF_YAML_IMPORTED]
    assert len(entry.options[CONF_COVERS]) == 2
    hass.config_entries.async_update_entry(
        entry,
        options={**entry.options, CONF_COVERS: entry.options[CONF_COVERS][1:]},
    )
    await hass.async_block_till_done()

    from custom_components.elero import _async_collect_yaml_imports

    imports, _ = await _async_collect_yaml_imports(hass, YAML_CONFIG)
    for data in imports:
        await hass.config_entries.flow.async_init(
            DOMAIN, context={"source": "import"}, data=data
        )
    await hass.async_block_till_done()
    assert len(entry.options[CONF_COVERS]) == 1


async def test_yaml_autodiscovery_without_transmitters(
    hass: HomeAssistant, issue_registry: ir.IssueRegistry
) -> None:
    """An empty 'elero:' section imports every connected stick."""
    assert await async_setup_component(hass, DOMAIN, {DOMAIN: None})
    await hass.async_block_till_done()
    entries = hass.config_entries.async_entries(DOMAIN)
    assert len(entries) == 1
    assert entries[0].data[CONF_DEVICE_PATH] == DEVICE_PATH
    assert entries[0].options[CONF_COVERS] == []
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
    """Version 1 covers and groups move to the options and the transmitter."""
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

    assert entry.version == 2
    assert entry.subentries == {}
    assert [
        (cover[CONF_CHANNEL], cover[CONF_NAME], cover[CONF_DEVICE_CLASS])
        for cover in entry.options[CONF_COVERS]
    ] == [(1, "livingroom_door", "venetian blind"), (2, "Kitchen", "roller shutter")]
    assert entry.options[CONF_GROUPS] == [
        {
            CONF_GROUP_ID: group_id,
            CONF_NAME: "Ground floor",
            CONF_CHANNELS: [1, 2],
            CONF_SUPPORTED_FEATURES: ["up"],
        }
    ]

    hub = device_registry.async_get_device_by_identifier(
        (DOMAIN, SERIAL_NUMBER), entry.entry_id
    )
    devices = dr.async_entries_for_config_entry(device_registry, entry.entry_id)
    # The transmitter and a device per cover and group, none bound to the
    # removed subentries.
    assert len(devices) == 4
    for device in devices:
        assert device.config_entry_id == entry.entry_id
        assert device.config_subentry_id is None

    # Entity IDs are kept, name and area of the old device are on the new one.
    door = entity_registry.async_get("cover.livingroom_door")
    assert door.config_subentry_id is None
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

    hass.config_entries.async_update_entry(
        config_entry,
        options={
            **config_entry.options,
            CONF_COVERS: config_entry.options[CONF_COVERS][:1],
        },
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
        version=2,
        data={
            CONF_CONNECTION: CONNECTION_REMOTE,
            CONF_REMOTE_TRANSMITTERS_ADDRESS: "10.0.0.2:2000",
            "serial_number": "REMOTE1",
        },
        options={CONF_COVERS: [], CONF_GROUPS: []},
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
