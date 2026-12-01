"""Tests for the Elero config flow and options flow."""

from __future__ import annotations

import pytest
from pytest_homeassistant_custom_component.common import MockConfigEntry
import voluptuous as vol

from homeassistant.config_entries import (
    SOURCE_RECONFIGURE,
    SOURCE_USB,
    SOURCE_USER,
    ConfigEntryState,
)
from homeassistant.const import CONF_DEVICE_CLASS, CONF_NAME
from homeassistant.core import HomeAssistant
from homeassistant.data_entry_flow import FlowResultType
from homeassistant.helpers.service_info.usb import UsbServiceInfo

from custom_components.elero.const import (
    CONF_CHANNEL,
    CONF_CHANNELS,
    CONF_CONNECTION,
    CONF_COVERS,
    CONF_DEVICE_PATH,
    CONF_DIMMABLE,
    CONF_GROUP_ID,
    CONF_GROUPS,
    CONF_INTERMEDIATE_POSITION,
    CONF_LIGHTS,
    CONF_REMOTE_TRANSMITTERS_ADDRESS,
    CONF_SUPPORTED_FEATURES,
    CONF_TILT_STEP,
    CONF_TRANSMITTER_SERIAL_NUMBER,
    CONF_VENTILATION_POSITION,
    CONNECTION_REMOTE,
    CONNECTION_SERIAL,
    DOMAIN,
)

from .conftest import (
    DEVICE_PATH,
    SERIAL_NUMBER,
    FakePort,
    FakeStick,
    cover_options,
    elero_entry,
    group_options,
    light_options,
)


async def _start_user_flow(hass: HomeAssistant, step: str) -> str:
    result = await hass.config_entries.flow.async_init(
        DOMAIN, context={"source": SOURCE_USER}
    )
    assert result["type"] is FlowResultType.MENU
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {"next_step_id": step}
    )
    assert result["type"] is FlowResultType.FORM
    assert result["step_id"] == step
    return result["flow_id"]


async def test_serial_flow_creates_covers_for_taught_channels(
    hass: HomeAssistant, stick: FakeStick
) -> None:
    stick.learned = {1, 3, 9}
    flow_id = await _start_user_flow(hass, CONNECTION_SERIAL)

    result = await hass.config_entries.flow.async_configure(
        flow_id, {CONF_DEVICE_PATH: DEVICE_PATH, "add_channels": True}
    )
    await hass.async_block_till_done()

    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert result["title"] == f"Elero Transmitter {SERIAL_NUMBER}"
    assert result["result"].unique_id == SERIAL_NUMBER
    assert result["data"][CONF_CONNECTION] == CONNECTION_SERIAL
    assert result["data"][CONF_DEVICE_PATH] == DEVICE_PATH
    assert result["data"][CONF_TRANSMITTER_SERIAL_NUMBER] == SERIAL_NUMBER

    entry = result["result"]
    channels = [cover[CONF_CHANNEL] for cover in entry.options[CONF_COVERS]]
    assert channels == [1, 3, 9]
    assert entry.subentries == {}
    assert hass.states.get("cover.channel_3") is not None


async def test_serial_flow_without_covers(hass: HomeAssistant) -> None:
    flow_id = await _start_user_flow(hass, CONNECTION_SERIAL)
    result = await hass.config_entries.flow.async_configure(
        flow_id, {CONF_DEVICE_PATH: DEVICE_PATH, "add_channels": False}
    )
    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert result["result"].options == {CONF_COVERS: [], CONF_GROUPS: []}


async def test_serial_flow_unknown_port_needs_serial_number(
    hass: HomeAssistant, ports: list[FakePort]
) -> None:
    ports.append(FakePort("/dev/ttyACM0", None, None, None))
    flow_id = await _start_user_flow(hass, CONNECTION_SERIAL)

    result = await hass.config_entries.flow.async_configure(
        flow_id, {CONF_DEVICE_PATH: "/dev/ttyACM0", "add_channels": False}
    )
    assert result["type"] is FlowResultType.FORM
    assert result["errors"] == {
        CONF_TRANSMITTER_SERIAL_NUMBER: "serial_number_required"
    }

    result = await hass.config_entries.flow.async_configure(
        result["flow_id"],
        {
            CONF_DEVICE_PATH: "/dev/ttyACM0",
            CONF_TRANSMITTER_SERIAL_NUMBER: " B1234567 ",
            "add_channels": False,
        },
    )
    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert result["data"][CONF_TRANSMITTER_SERIAL_NUMBER] == "B1234567"


async def test_serial_flow_cannot_connect(
    hass: HomeAssistant, stick: FakeStick
) -> None:
    flow_id = await _start_user_flow(hass, CONNECTION_SERIAL)
    stick.fail_open = True

    result = await hass.config_entries.flow.async_configure(
        flow_id, {CONF_DEVICE_PATH: DEVICE_PATH, "add_channels": True}
    )
    assert result["type"] is FlowResultType.FORM
    assert result["step_id"] == CONNECTION_SERIAL
    assert result["errors"] == {"base": "cannot_connect"}

    stick.fail_open = False
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {CONF_DEVICE_PATH: DEVICE_PATH, "add_channels": False}
    )
    assert result["type"] is FlowResultType.CREATE_ENTRY


async def test_serial_flow_already_configured(
    hass: HomeAssistant, config_entry: MockConfigEntry
) -> None:
    config_entry.add_to_hass(hass)
    flow_id = await _start_user_flow(hass, CONNECTION_SERIAL)
    result = await hass.config_entries.flow.async_configure(
        flow_id, {CONF_DEVICE_PATH: DEVICE_PATH, "add_channels": True}
    )
    assert result["type"] is FlowResultType.ABORT
    assert result["reason"] == "already_configured"


async def test_remote_flow(hass: HomeAssistant, stick: FakeStick) -> None:
    flow_id = await _start_user_flow(hass, CONNECTION_REMOTE)

    stick.fail_open = True
    result = await hass.config_entries.flow.async_configure(
        flow_id,
        {
            CONF_REMOTE_TRANSMITTERS_ADDRESS: "10.0.0.2:2000",
            CONF_TRANSMITTER_SERIAL_NUMBER: "REMOTE1",
            "add_channels": False,
        },
    )
    assert result["errors"] == {"base": "cannot_connect"}
    assert result["step_id"] == CONNECTION_REMOTE

    stick.fail_open = False
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"],
        {
            CONF_REMOTE_TRANSMITTERS_ADDRESS: " 10.0.0.2:2000 ",
            CONF_TRANSMITTER_SERIAL_NUMBER: "REMOTE1",
            "add_channels": False,
        },
    )
    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert result["data"] == {
        CONF_CONNECTION: CONNECTION_REMOTE,
        CONF_REMOTE_TRANSMITTERS_ADDRESS: "10.0.0.2:2000",
        CONF_TRANSMITTER_SERIAL_NUMBER: "REMOTE1",
    }


def _usb_info(serial_number: str | None = SERIAL_NUMBER) -> UsbServiceInfo:
    return UsbServiceInfo(
        device=DEVICE_PATH,
        vid="0403",
        pid="6001",
        serial_number=serial_number,
        manufacturer="elero GmbH",
        description="Transmitter Stick",
    )


async def test_usb_discovery(hass: HomeAssistant) -> None:
    result = await hass.config_entries.flow.async_init(
        DOMAIN, context={"source": SOURCE_USB}, data=_usb_info()
    )
    assert result["type"] is FlowResultType.FORM
    assert result["step_id"] == "usb_confirm"

    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {"add_channels": False}
    )
    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert result["data"][CONF_DEVICE_PATH] == DEVICE_PATH


async def test_usb_discovery_cannot_connect(
    hass: HomeAssistant, stick: FakeStick
) -> None:
    result = await hass.config_entries.flow.async_init(
        DOMAIN, context={"source": SOURCE_USB}, data=_usb_info()
    )
    stick.fail_open = True
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {"add_channels": False}
    )
    assert result["type"] is FlowResultType.FORM
    assert result["step_id"] == "usb_confirm"
    assert result["errors"] == {"base": "cannot_connect"}


async def test_usb_discovery_without_serial(hass: HomeAssistant) -> None:
    result = await hass.config_entries.flow.async_init(
        DOMAIN, context={"source": SOURCE_USB}, data=_usb_info(None)
    )
    assert result["type"] is FlowResultType.ABORT
    assert result["reason"] == "no_serial_number"


async def test_usb_discovery_keeps_path(
    hass: HomeAssistant, config_entry: MockConfigEntry
) -> None:
    config_entry.add_to_hass(hass)
    info = _usb_info()
    info.device = "/dev/ttyUSB3"
    result = await hass.config_entries.flow.async_init(
        DOMAIN, context={"source": SOURCE_USB}, data=info
    )
    assert result["type"] is FlowResultType.ABORT
    assert result["reason"] == "already_configured"
    # The stable by-id path is not replaced by the kernel name.
    assert config_entry.data[CONF_DEVICE_PATH] == DEVICE_PATH


async def test_reconfigure(
    hass: HomeAssistant,
    config_entry: MockConfigEntry,
    stick: FakeStick,
    ports: list[FakePort],
) -> None:
    config_entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(config_entry.entry_id)
    await hass.async_block_till_done()

    result = await hass.config_entries.flow.async_init(
        DOMAIN,
        context={"source": SOURCE_RECONFIGURE, "entry_id": config_entry.entry_id},
    )
    assert result["step_id"] == "reconfigure"

    stick.bad_ports.add("/dev/ttyUSB9")
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {CONF_DEVICE_PATH: "/dev/ttyUSB9"}
    )
    assert result["errors"] == {"base": "cannot_connect"}
    # The entry was unloaded for the test and is running again.
    await hass.async_block_till_done()
    assert config_entry.state is ConfigEntryState.LOADED

    ports.append(FakePort("/dev/ttyUSB2", "OTHER", "elero GmbH", "Transmitter Stick"))
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {CONF_DEVICE_PATH: "/dev/ttyUSB2"}
    )
    assert result["errors"] == {"base": "wrong_stick"}

    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {CONF_DEVICE_PATH: "/dev/ttyUSB1"}
    )
    await hass.async_block_till_done()
    assert result["type"] is FlowResultType.ABORT
    assert result["reason"] == "reconfigure_successful"
    assert config_entry.data[CONF_DEVICE_PATH] == "/dev/ttyUSB1"
    assert config_entry.state is ConfigEntryState.LOADED
    assert config_entry.runtime_data.transmitter.connected


async def test_reconfigure_remote(hass: HomeAssistant) -> None:
    entry = MockConfigEntry(
        domain=DOMAIN,
        unique_id="REMOTE1",
        data={
            CONF_CONNECTION: CONNECTION_REMOTE,
            CONF_REMOTE_TRANSMITTERS_ADDRESS: "10.0.0.2:2000",
            CONF_TRANSMITTER_SERIAL_NUMBER: "REMOTE1",
        },
    )
    entry.add_to_hass(hass)
    result = await hass.config_entries.flow.async_init(
        DOMAIN, context={"source": SOURCE_RECONFIGURE, "entry_id": entry.entry_id}
    )
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {CONF_REMOTE_TRANSMITTERS_ADDRESS: "10.0.0.3:2000"}
    )
    assert result["reason"] == "reconfigure_successful"
    assert entry.data[CONF_REMOTE_TRANSMITTERS_ADDRESS] == "10.0.0.3:2000"


async def _setup(hass: HomeAssistant, entry: MockConfigEntry) -> None:
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()


async def _options_step(hass: HomeAssistant, entry: MockConfigEntry, step: str):
    result = await hass.config_entries.options.async_init(entry.entry_id)
    assert result["type"] is FlowResultType.MENU
    assert step in result["menu_options"]
    return await hass.config_entries.options.async_configure(
        result["flow_id"], {"next_step_id": step}
    )


async def test_options_menu(hass: HomeAssistant) -> None:
    entry = elero_entry([cover_options(1)])
    entry.add_to_hass(hass)
    result = await hass.config_entries.options.async_init(entry.entry_id)
    # Groups need two covers.
    assert result["menu_options"] == [
        "add_cover",
        "edit_cover",
        "remove_covers",
        "add_light",
        "polling",
    ]

    entry = elero_entry([])
    entry.add_to_hass(hass)
    result = await hass.config_entries.options.async_init(entry.entry_id)
    assert result["menu_options"] == ["add_cover", "add_light", "polling"]


async def test_add_cover(
    hass: HomeAssistant, config_entry: MockConfigEntry, stick: FakeStick
) -> None:
    stick.learned = {1, 2, 5}
    await _setup(hass, config_entry)

    result = await _options_step(hass, config_entry, "add_cover")
    assert result["type"] is FlowResultType.FORM
    # Only taught channels which are not configured yet are offered.
    channel_selector = result["data_schema"].schema[CONF_CHANNEL]
    assert channel_selector.config["options"] == ["5"]

    result = await hass.config_entries.options.async_configure(
        result["flow_id"],
        {
            CONF_NAME: "Bathroom",
            CONF_CHANNEL: "5",
            CONF_DEVICE_CLASS: "roller_shutter",
            CONF_SUPPORTED_FEATURES: ["up", "down"],
        },
    )
    await hass.async_block_till_done()
    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert config_entry.options[CONF_COVERS][-1] == {
        CONF_CHANNEL: 5,
        CONF_NAME: "Bathroom",
        CONF_DEVICE_CLASS: "roller shutter",
        CONF_SUPPORTED_FEATURES: ["up", "down"],
        # Defaults of the form, filled in by the frontend.
        CONF_VENTILATION_POSITION: 25,
        CONF_INTERMEDIATE_POSITION: 75,
        CONF_TILT_STEP: 300,
    }
    # The entry was reloaded and the new cover exists.
    assert hass.states.get("cover.bathroom") is not None


async def test_add_cover_no_free_channel(
    hass: HomeAssistant, config_entry: MockConfigEntry, stick: FakeStick
) -> None:
    stick.learned = {1, 2}
    await _setup(hass, config_entry)
    result = await _options_step(hass, config_entry, "add_cover")
    assert result["type"] is FlowResultType.ABORT
    assert result["reason"] == "no_free_channels"


async def test_add_cover_entry_not_loaded(
    hass: HomeAssistant, config_entry: MockConfigEntry
) -> None:
    """Without a connection all channels except the configured ones are offered."""
    config_entry.add_to_hass(hass)
    result = await _options_step(hass, config_entry, "add_cover")
    options = result["data_schema"].schema[CONF_CHANNEL].config["options"]
    assert options == [str(ch) for ch in range(3, 16)]


async def test_edit_cover(hass: HomeAssistant, config_entry: MockConfigEntry) -> None:
    await _setup(hass, config_entry)
    result = await _options_step(hass, config_entry, "edit_cover")
    assert result["step_id"] == "edit_cover"
    result = await hass.config_entries.options.async_configure(
        result["flow_id"], {CONF_CHANNEL: "1"}
    )
    assert result["step_id"] == "cover_details"
    assert result["description_placeholders"] == {CONF_CHANNEL: "1"}
    result = await hass.config_entries.options.async_configure(
        result["flow_id"],
        {
            CONF_NAME: "Terrace door",
            CONF_DEVICE_CLASS: "rolling_door",
            CONF_SUPPORTED_FEATURES: ["up", "down", "stop"],
        },
    )
    await hass.async_block_till_done()
    assert result["type"] is FlowResultType.CREATE_ENTRY
    cover = config_entry.options[CONF_COVERS][0]
    assert cover[CONF_CHANNEL] == 1
    assert cover[CONF_NAME] == "Terrace door"
    assert cover[CONF_DEVICE_CLASS] == "rolling door"
    # The entity ID stays, the name changes.
    state = hass.states.get("cover.living_room")
    assert state.attributes["friendly_name"].endswith("Terrace door")


async def test_remove_covers_updates_groups(hass: HomeAssistant) -> None:
    entry = elero_entry(
        [cover_options(1), cover_options(2), cover_options(3)],
        [
            group_options("g1", "Pair", [1, 2], ["up"]),
            group_options("g2", "All", [1, 2, 3], ["up"]),
        ],
    )
    await _setup(hass, entry)
    result = await _options_step(hass, entry, "remove_covers")
    result = await hass.config_entries.options.async_configure(
        result["flow_id"], {CONF_CHANNELS: ["2"]}
    )
    await hass.async_block_till_done()
    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert [c[CONF_CHANNEL] for c in entry.options[CONF_COVERS]] == [1, 3]
    # A group with less than two covers left is removed.
    assert entry.options[CONF_GROUPS] == [group_options("g2", "All", [1, 3], ["up"])]
    assert hass.states.get("cover.cover_2") is None


async def test_add_group(hass: HomeAssistant, config_entry: MockConfigEntry) -> None:
    await _setup(hass, config_entry)
    result = await _options_step(hass, config_entry, "add_group")
    assert result["type"] is FlowResultType.FORM
    options = result["data_schema"].schema[CONF_CHANNELS].config["options"]
    assert [o["label"] for o in options] == ["1: Living room", "2: Kitchen"]

    result = await hass.config_entries.options.async_configure(
        result["flow_id"],
        {CONF_NAME: "Ground floor", CONF_CHANNELS: ["1"], CONF_SUPPORTED_FEATURES: []},
    )
    assert result["errors"] == {CONF_CHANNELS: "select_two_channels"}

    result = await hass.config_entries.options.async_configure(
        result["flow_id"],
        {
            CONF_NAME: "Ground floor",
            CONF_CHANNELS: ["2", "1"],
            CONF_SUPPORTED_FEATURES: ["up", "down", "stop"],
        },
    )
    await hass.async_block_till_done()
    assert result["type"] is FlowResultType.CREATE_ENTRY
    group = config_entry.options[CONF_GROUPS][0]
    assert group[CONF_CHANNELS] == [1, 2]
    assert group[CONF_GROUP_ID]
    assert hass.states.get("cover.ground_floor") is not None


async def test_edit_and_remove_group(hass: HomeAssistant) -> None:
    entry = elero_entry(
        [cover_options(1), cover_options(2)],
        [group_options("g1", "Group", [1, 2], ["up"])],
    )
    await _setup(hass, entry)

    result = await _options_step(hass, entry, "edit_group")
    result = await hass.config_entries.options.async_configure(
        result["flow_id"], {CONF_GROUP_ID: "g1"}
    )
    assert result["step_id"] == "group_details"
    result = await hass.config_entries.options.async_configure(
        result["flow_id"],
        {CONF_NAME: "Group", CONF_CHANNELS: ["2"], CONF_SUPPORTED_FEATURES: ["up"]},
    )
    assert result["errors"] == {CONF_CHANNELS: "select_two_channels"}
    result = await hass.config_entries.options.async_configure(
        result["flow_id"],
        {
            CONF_NAME: "All",
            CONF_CHANNELS: ["1", "2"],
            CONF_SUPPORTED_FEATURES: ["up", "down"],
        },
    )
    await hass.async_block_till_done()
    assert entry.options[CONF_GROUPS] == [
        group_options("g1", "All", [1, 2], ["up", "down"])
    ]

    result = await _options_step(hass, entry, "remove_groups")
    result = await hass.config_entries.options.async_configure(
        result["flow_id"], {CONF_GROUPS: ["g1"]}
    )
    await hass.async_block_till_done()
    assert entry.options[CONF_GROUPS] == []
    assert hass.states.get("cover.group") is None


async def test_polling_interval(
    hass: HomeAssistant, config_entry: MockConfigEntry, stick: FakeStick
) -> None:
    await _setup(hass, config_entry)
    covers = config_entry.options[CONF_COVERS]

    result = await _options_step(hass, config_entry, "polling")
    assert result["type"] is FlowResultType.FORM
    result = await hass.config_entries.options.async_configure(
        result["flow_id"], {"scan_interval": 120}
    )
    await hass.async_block_till_done()
    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert config_entry.options["scan_interval"] == 120
    assert config_entry.options[CONF_COVERS] == covers

    # Other changes keep the interval.
    stick.learned = {1, 2, 5}
    result = await _options_step(hass, config_entry, "add_cover")
    result = await hass.config_entries.options.async_configure(
        result["flow_id"],
        {
            CONF_NAME: "Bathroom",
            CONF_CHANNEL: "5",
            CONF_DEVICE_CLASS: "roller_shutter",
            CONF_SUPPORTED_FEATURES: ["up", "down"],
        },
    )
    await hass.async_block_till_done()
    assert config_entry.options["scan_interval"] == 120


async def test_options_menu_with_lights(hass: HomeAssistant) -> None:
    entry = elero_entry([], lights=[light_options(5)])
    entry.add_to_hass(hass)
    result = await hass.config_entries.options.async_init(entry.entry_id)
    assert result["menu_options"] == [
        "add_cover",
        "add_light",
        "edit_light",
        "remove_lights",
        "polling",
    ]


async def test_add_light(
    hass: HomeAssistant, config_entry: MockConfigEntry, stick: FakeStick
) -> None:
    stick.learned = {1, 2, 5, 6}
    await _setup(hass, config_entry)
    covers = config_entry.options[CONF_COVERS]

    result = await _options_step(hass, config_entry, "add_light")
    assert result["type"] is FlowResultType.FORM
    # Channels of covers are not offered.
    assert result["data_schema"].schema[CONF_CHANNEL].config["options"] == ["5", "6"]
    result = await hass.config_entries.options.async_configure(
        result["flow_id"],
        {CONF_NAME: "Terrace", CONF_CHANNEL: "6", CONF_DIMMABLE: True},
    )
    await hass.async_block_till_done()
    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert config_entry.options[CONF_LIGHTS] == [
        {CONF_CHANNEL: 6, CONF_NAME: "Terrace", CONF_DIMMABLE: True}
    ]
    assert config_entry.options[CONF_COVERS] == covers
    assert hass.states.get("light.terrace") is not None

    # A channel with a light is not offered for a new cover.
    result = await _options_step(hass, config_entry, "add_cover")
    assert result["data_schema"].schema[CONF_CHANNEL].config["options"] == ["5"]


async def test_cover_changes_keep_lights(hass: HomeAssistant, stick: FakeStick) -> None:
    lights = [light_options(5, "Terrace")]
    entry = elero_entry([cover_options(1), cover_options(2)], lights=lights)
    await _setup(hass, entry)
    result = await _options_step(hass, entry, "remove_covers")
    result = await hass.config_entries.options.async_configure(
        result["flow_id"], {CONF_CHANNELS: ["2"]}
    )
    await hass.async_block_till_done()
    assert entry.options[CONF_LIGHTS] == lights
    assert hass.states.get("light.terrace") is not None


async def test_edit_and_remove_light(hass: HomeAssistant, stick: FakeStick) -> None:
    entry = elero_entry(
        [cover_options(1)], lights=[light_options(5, "Terrace"), light_options(6)]
    )
    await _setup(hass, entry)

    result = await _options_step(hass, entry, "edit_light")
    result = await hass.config_entries.options.async_configure(
        result["flow_id"], {CONF_CHANNEL: "5"}
    )
    assert result["step_id"] == "light_details"
    assert result["description_placeholders"] == {CONF_CHANNEL: "5"}
    result = await hass.config_entries.options.async_configure(
        result["flow_id"], {CONF_NAME: "Garden", CONF_DIMMABLE: True}
    )
    await hass.async_block_till_done()
    assert entry.options[CONF_LIGHTS][0] == {
        CONF_CHANNEL: 5,
        CONF_NAME: "Garden",
        CONF_DIMMABLE: True,
    }
    # The entity ID stays, the name changes.
    assert hass.states.get("light.terrace").attributes["friendly_name"] == "Garden"

    result = await _options_step(hass, entry, "remove_lights")
    result = await hass.config_entries.options.async_configure(
        result["flow_id"], {CONF_LIGHTS: ["5", "6"]}
    )
    await hass.async_block_till_done()
    # Without lights the options look like before the light platform.
    assert CONF_LIGHTS not in entry.options
    assert hass.states.get("light.terrace") is None
    assert len(entry.options[CONF_COVERS]) == 1


async def test_edit_cover_positions(
    hass: HomeAssistant, config_entry: MockConfigEntry
) -> None:
    """Ventilation/intermediate position and tilt step are set per cover."""
    await _setup(hass, config_entry)
    result = await _options_step(hass, config_entry, "edit_cover")
    result = await hass.config_entries.options.async_configure(
        result["flow_id"], {CONF_CHANNEL: "1"}
    )
    # A cover without settings shows the defaults.
    schema = result["data_schema"](
        {
            CONF_NAME: "Living room",
            CONF_DEVICE_CLASS: "venetian_blind",
            CONF_SUPPORTED_FEATURES: ["up"],
        }
    )
    assert schema[CONF_VENTILATION_POSITION] == 25
    assert schema[CONF_INTERMEDIATE_POSITION] == 75
    assert schema[CONF_TILT_STEP] == 300

    result = await hass.config_entries.options.async_configure(
        result["flow_id"],
        {
            CONF_NAME: "Living room",
            CONF_DEVICE_CLASS: "venetian_blind",
            CONF_SUPPORTED_FEATURES: ["up", "down", "set_position"],
            CONF_VENTILATION_POSITION: 90.0,
            CONF_INTERMEDIATE_POSITION: 40.0,
            CONF_TILT_STEP: 450.0,
        },
    )
    await hass.async_block_till_done()
    assert result["type"] is FlowResultType.CREATE_ENTRY
    cover = config_entry.options[CONF_COVERS][0]
    assert cover[CONF_VENTILATION_POSITION] == 90
    assert cover[CONF_INTERMEDIATE_POSITION] == 40
    assert cover[CONF_TILT_STEP] == 450

    # The form shows the stored values next time.
    result = await _options_step(hass, config_entry, "edit_cover")
    result = await hass.config_entries.options.async_configure(
        result["flow_id"], {CONF_CHANNEL: "1"}
    )
    schema = result["data_schema"](
        {
            CONF_NAME: "Living room",
            CONF_DEVICE_CLASS: "venetian_blind",
            CONF_SUPPORTED_FEATURES: ["up"],
        }
    )
    assert schema[CONF_VENTILATION_POSITION] == 90
    assert schema[CONF_TILT_STEP] == 450


@pytest.mark.parametrize("key", ["ventilation_position", "intermediate_position"])
@pytest.mark.parametrize("value", [0, 100])
async def test_cover_position_range(
    hass: HomeAssistant, config_entry: MockConfigEntry, key: str, value: int
) -> None:
    """0 and 100 are the end positions, not a programmed position."""
    await _setup(hass, config_entry)
    result = await _options_step(hass, config_entry, "edit_cover")
    result = await hass.config_entries.options.async_configure(
        result["flow_id"], {CONF_CHANNEL: "1"}
    )
    with pytest.raises(vol.Invalid):
        result["data_schema"](
            {
                CONF_NAME: "Living room",
                CONF_DEVICE_CLASS: "venetian_blind",
                CONF_SUPPORTED_FEATURES: ["up"],
                key: value,
            }
        )
