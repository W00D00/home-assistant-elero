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
from homeassistant.helpers import device_registry as dr, entity_registry as er
from homeassistant.helpers.service_info.usb import UsbServiceInfo

from custom_components.elero.const import (
    CONF_CHANNEL,
    CONF_CHANNELS,
    CONF_CONNECTION,
    CONF_DEVICE_PATH,
    CONF_DIM_HOLD_TIME,
    CONF_DIMMABLE,
    CONF_GROUP_ID,
    CONF_INTERMEDIATE_POSITION,
    CONF_INVERT_DIRECTION,
    CONF_REMOTE_TRANSMITTERS_ADDRESS,
    CONF_SUPPORTED_FEATURES,
    CONF_TILT_STEP,
    CONF_TRANSMITTER_SERIAL_NUMBER,
    CONF_TRAVEL_LEARNING,
    CONF_TRAVEL_MIDPOINT,
    CONF_TRAVEL_MIDPOINT_UP,
    CONF_TRAVEL_SAMPLES_DOWN,
    CONF_TRAVEL_SAMPLES_UP,
    CONF_TRAVEL_TIME_DOWN,
    CONF_TRAVEL_TIME_UP,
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
    subentry_id,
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
    assert entry.version == 3
    assert entry.options == {}
    covers = sorted(entry.subentries.values(), key=lambda sub: sub.data[CONF_CHANNEL])
    assert [sub.subentry_type for sub in covers] == ["cover"] * 3
    assert [sub.data[CONF_CHANNEL] for sub in covers] == [1, 3, 9]
    assert [sub.title for sub in covers] == ["Channel 1", "Channel 3", "Channel 9"]
    assert covers[0].unique_id == "channel_1"
    assert hass.states.get("cover.channel_3") is not None


async def test_serial_flow_without_covers(hass: HomeAssistant) -> None:
    flow_id = await _start_user_flow(hass, CONNECTION_SERIAL)
    result = await hass.config_entries.flow.async_configure(
        flow_id, {CONF_DEVICE_PATH: DEVICE_PATH, "add_channels": False}
    )
    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert result["result"].options == {}
    assert result["result"].subentries == {}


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


async def _add(hass: HomeAssistant, entry: MockConfigEntry, subentry_type: str):
    """Start the flow that adds a subentry of the type."""
    return await hass.config_entries.subentries.async_init(
        (entry.entry_id, subentry_type), context={"source": SOURCE_USER}
    )


async def _reconfigure(
    hass: HomeAssistant, entry: MockConfigEntry, subentry_type: str, title: str
):
    """Start the flow that changes a subentry (the gear on its device)."""
    return await hass.config_entries.subentries.async_init(
        (entry.entry_id, subentry_type),
        context={
            "source": SOURCE_RECONFIGURE,
            "subentry_id": subentry_id(entry, subentry_type, title),
        },
    )


async def _configure(hass: HomeAssistant, result, user_input):
    result = await hass.config_entries.subentries.async_configure(
        result["flow_id"], user_input
    )
    await hass.async_block_till_done()
    return result


def _subentries(entry: MockConfigEntry, subentry_type: str) -> list:
    return [
        sub for sub in entry.subentries.values() if sub.subentry_type == subentry_type
    ]


async def test_supported_subentry_types(
    hass: HomeAssistant, config_entry: MockConfigEntry
) -> None:
    """Covers, groups and lights can be added and changed."""
    config_entry.add_to_hass(hass)
    assert config_entry.supported_subentry_types == {
        "cover": {"supports_reconfigure": True},
        "group": {"supports_reconfigure": True},
        "light": {"supports_reconfigure": True},
    }


async def test_no_options_flow(
    hass: HomeAssistant, config_entry: MockConfigEntry
) -> None:
    """The polling interval is not configurable (appropriate-polling)."""
    await _setup(hass, config_entry)
    assert not config_entry.supports_options


async def test_add_cover(
    hass: HomeAssistant, config_entry: MockConfigEntry, stick: FakeStick
) -> None:
    stick.learned = {1, 2, 5, 6}
    await _setup(hass, config_entry)
    result = await _add(hass, config_entry, "cover")
    assert result["type"] is FlowResultType.FORM
    assert result["step_id"] == "user"
    # Only taught channels without a cover are offered.
    assert result["data_schema"].schema[CONF_CHANNEL].config["options"] == ["5", "6"]

    result = await _configure(
        hass,
        result,
        {
            CONF_NAME: "Bathroom",
            CONF_CHANNEL: "6",
            CONF_DEVICE_CLASS: "venetian_blind",
            CONF_SUPPORTED_FEATURES: ["up", "down"],
        },
    )
    assert result["type"] is FlowResultType.CREATE_ENTRY
    cover = next(
        sub for sub in _subentries(config_entry, "cover") if sub.title == "Bathroom"
    )
    assert cover.unique_id == "channel_6"
    assert dict(cover.data) == {
        CONF_CHANNEL: 6,
        CONF_DEVICE_CLASS: "venetian blind",
        CONF_SUPPORTED_FEATURES: ["up", "down"],
        CONF_VENTILATION_POSITION: 25,
        CONF_INTERMEDIATE_POSITION: 75,
        CONF_TILT_STEP: 20,
        CONF_TRAVEL_TIME_UP: 0.0,
        CONF_TRAVEL_TIME_DOWN: 0.0,
        CONF_TRAVEL_MIDPOINT: 50,
        CONF_TRAVEL_MIDPOINT_UP: 0,
        CONF_TRAVEL_LEARNING: True,
        CONF_INVERT_DIRECTION: False,
    }
    # The entry was reloaded; the cover and its device belong to the subentry.
    assert hass.states.get("cover.bathroom") is not None
    entity = er.async_get(hass).async_get("cover.bathroom")
    assert entity.config_subentry_id == cover.subentry_id
    device = dr.async_get(hass).async_get(entity.device_id)
    assert device.config_subentry_id == cover.subentry_id


async def test_add_cover_no_free_channel(
    hass: HomeAssistant, config_entry: MockConfigEntry, stick: FakeStick
) -> None:
    stick.learned = {1, 2}
    await _setup(hass, config_entry)
    result = await _add(hass, config_entry, "cover")
    assert result["type"] is FlowResultType.ABORT
    assert result["reason"] == "no_free_channels"


async def test_add_cover_entry_not_loaded(
    hass: HomeAssistant, config_entry: MockConfigEntry
) -> None:
    """Without a connection all channels except the configured ones are offered."""
    config_entry.add_to_hass(hass)
    result = await _add(hass, config_entry, "cover")
    options = result["data_schema"].schema[CONF_CHANNEL].config["options"]
    assert options == [str(ch) for ch in range(3, 16)]


async def test_reconfigure_cover(
    hass: HomeAssistant, config_entry: MockConfigEntry
) -> None:
    await _setup(hass, config_entry)
    result = await _reconfigure(hass, config_entry, "cover", "Living room")
    assert result["type"] is FlowResultType.FORM
    assert result["step_id"] == "reconfigure"
    assert result["description_placeholders"] == {CONF_CHANNEL: "1"}
    result = await _configure(
        hass,
        result,
        {
            CONF_NAME: "Terrace door",
            CONF_DEVICE_CLASS: "rolling_door",
            CONF_SUPPORTED_FEATURES: ["up", "down", "stop"],
        },
    )
    assert result["type"] is FlowResultType.ABORT
    assert result["reason"] == "reconfigure_successful"
    cover = next(
        sub for sub in _subentries(config_entry, "cover") if sub.data[CONF_CHANNEL] == 1
    )
    assert cover.title == "Terrace door"
    assert cover.data[CONF_DEVICE_CLASS] == "rolling door"
    # The entity ID stays, the name changes.
    state = hass.states.get("cover.living_room")
    assert state.attributes["friendly_name"].endswith("Terrace door")


async def test_reconfigure_cover_positions(
    hass: HomeAssistant, config_entry: MockConfigEntry
) -> None:
    """Ventilation/intermediate position and tilt step are set per cover."""
    await _setup(hass, config_entry)
    result = await _reconfigure(hass, config_entry, "cover", "Living room")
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
    assert schema[CONF_TILT_STEP] == 20
    assert schema[CONF_TRAVEL_TIME_UP] == 0
    assert schema[CONF_TRAVEL_TIME_DOWN] == 0

    result = await _configure(
        hass,
        result,
        {
            CONF_NAME: "Living room",
            CONF_DEVICE_CLASS: "venetian_blind",
            CONF_SUPPORTED_FEATURES: ["up", "down", "set_position"],
            CONF_VENTILATION_POSITION: 90.0,
            CONF_INTERMEDIATE_POSITION: 40.0,
            CONF_TILT_STEP: 450.0,
            CONF_TRAVEL_TIME_UP: 24.55,
            CONF_TRAVEL_TIME_DOWN: 21.0,
            CONF_TRAVEL_MIDPOINT: 33.0,
            CONF_TRAVEL_MIDPOINT_UP: 57.0,
            CONF_TRAVEL_LEARNING: False,
        },
    )
    assert result["reason"] == "reconfigure_successful"
    cover = next(
        sub for sub in _subentries(config_entry, "cover") if sub.data[CONF_CHANNEL] == 1
    )
    assert cover.data[CONF_VENTILATION_POSITION] == 90
    assert cover.data[CONF_INTERMEDIATE_POSITION] == 40
    assert cover.data[CONF_TILT_STEP] == 450
    assert cover.data[CONF_TRAVEL_TIME_UP] == 24.6
    assert cover.data[CONF_TRAVEL_TIME_DOWN] == 21.0
    assert cover.data[CONF_TRAVEL_LEARNING] is False
    # Travel times set by hand start the learning anew.
    assert cover.data[CONF_TRAVEL_SAMPLES_UP] == []
    assert cover.data[CONF_TRAVEL_SAMPLES_DOWN] == []
    # The reloaded cover uses them.
    entity = config_entry.runtime_data.covers[1]
    assert entity._ventilation_position == 90
    assert entity._tilt_step == 450
    assert entity._travel.travel_time_up == 24.6
    assert entity._travel.travel_time_down == 21.0
    assert entity._travel.midpoint == 33
    assert entity._travel.midpoint_up == 57
    assert cover.data[CONF_TRAVEL_MIDPOINT_UP] == 57

    # The form shows the stored values next time.
    result = await _reconfigure(hass, config_entry, "cover", "Living room")
    schema = result["data_schema"](
        {
            CONF_NAME: "Living room",
            CONF_DEVICE_CLASS: "venetian_blind",
            CONF_SUPPORTED_FEATURES: ["up"],
        }
    )
    assert schema[CONF_VENTILATION_POSITION] == 90
    assert schema[CONF_TILT_STEP] == 450
    assert schema[CONF_TRAVEL_TIME_UP] == 24.6


@pytest.mark.parametrize("key", ["ventilation_position", "intermediate_position"])
@pytest.mark.parametrize("value", [0, 100])
async def test_cover_position_range(
    hass: HomeAssistant, config_entry: MockConfigEntry, key: str, value: int
) -> None:
    """0 and 100 are the end positions, not a programmed position."""
    await _setup(hass, config_entry)
    result = await _reconfigure(hass, config_entry, "cover", "Living room")
    with pytest.raises(vol.Invalid):
        result["data_schema"](
            {
                CONF_NAME: "Living room",
                CONF_DEVICE_CLASS: "venetian_blind",
                CONF_SUPPORTED_FEATURES: ["up"],
                key: value,
            }
        )


async def test_remove_cover_updates_groups(hass: HomeAssistant) -> None:
    entry = elero_entry(
        [cover_options(1), cover_options(2), cover_options(3)],
        [
            group_options("g1", "Pair", [1, 2], ["up"]),
            group_options("g2", "All", [1, 2, 3], ["up"]),
        ],
    )
    await _setup(hass, entry)
    hass.config_entries.async_remove_subentry(
        entry, subentry_id(entry, "cover", "Cover 2")
    )
    await hass.async_block_till_done()
    assert [sub.data[CONF_CHANNEL] for sub in _subentries(entry, "cover")] == [1, 3]
    # A group with less than two covers left is removed.
    groups = _subentries(entry, "group")
    assert [(sub.title, sub.data[CONF_CHANNELS]) for sub in groups] == [("All", [1, 3])]
    assert hass.states.get("cover.cover_2") is None
    assert hass.states.get("cover.pair") is None
    assert hass.states.get("cover.all") is not None


async def test_add_group(hass: HomeAssistant, config_entry: MockConfigEntry) -> None:
    await _setup(hass, config_entry)
    result = await _add(hass, config_entry, "group")
    assert result["type"] is FlowResultType.FORM
    options = result["data_schema"].schema[CONF_CHANNELS].config["options"]
    assert [o["label"] for o in options] == ["1: Living room", "2: Kitchen"]

    result = await _configure(
        hass,
        result,
        {CONF_NAME: "Ground floor", CONF_CHANNELS: ["1"], CONF_SUPPORTED_FEATURES: []},
    )
    assert result["errors"] == {CONF_CHANNELS: "select_two_channels"}

    result = await _configure(
        hass,
        result,
        {
            CONF_NAME: "Ground floor",
            CONF_CHANNELS: ["2", "1"],
            CONF_SUPPORTED_FEATURES: ["up", "down", "stop"],
        },
    )
    assert result["type"] is FlowResultType.CREATE_ENTRY
    group = _subentries(config_entry, "group")[0]
    assert group.title == "Ground floor"
    assert group.data[CONF_CHANNELS] == [1, 2]
    assert group.data[CONF_GROUP_ID]
    assert hass.states.get("cover.ground_floor") is not None


async def test_add_group_needs_two_covers(hass: HomeAssistant) -> None:
    entry = elero_entry([cover_options(1)])
    await _setup(hass, entry)
    result = await _add(hass, entry, "group")
    assert result["type"] is FlowResultType.ABORT
    assert result["reason"] == "not_enough_covers"


async def test_reconfigure_and_remove_group(hass: HomeAssistant) -> None:
    entry = elero_entry(
        [cover_options(1), cover_options(2)],
        [group_options("g1", "Group", [1, 2], ["up"])],
    )
    await _setup(hass, entry)

    result = await _reconfigure(hass, entry, "group", "Group")
    assert result["step_id"] == "reconfigure"
    result = await _configure(
        hass,
        result,
        {CONF_NAME: "Group", CONF_CHANNELS: ["2"], CONF_SUPPORTED_FEATURES: ["up"]},
    )
    assert result["errors"] == {CONF_CHANNELS: "select_two_channels"}
    result = await _configure(
        hass,
        result,
        {
            CONF_NAME: "All",
            CONF_CHANNELS: ["1", "2"],
            CONF_SUPPORTED_FEATURES: ["up", "down"],
        },
    )
    assert result["reason"] == "reconfigure_successful"
    group = _subentries(entry, "group")[0]
    assert group.title == "All"
    assert dict(group.data) == {
        CONF_GROUP_ID: "g1",
        CONF_CHANNELS: [1, 2],
        CONF_SUPPORTED_FEATURES: ["up", "down"],
    }
    # The group ID and so the entity ID stay.
    assert hass.states.get("cover.group").attributes["friendly_name"] == "All"

    hass.config_entries.async_remove_subentry(entry, group.subentry_id)
    await hass.async_block_till_done()
    assert hass.states.get("cover.group") is None


async def test_add_light(
    hass: HomeAssistant, config_entry: MockConfigEntry, stick: FakeStick
) -> None:
    stick.learned = {1, 2, 5, 6}
    await _setup(hass, config_entry)

    result = await _add(hass, config_entry, "light")
    assert result["type"] is FlowResultType.FORM
    # Channels of covers are not offered.
    assert result["data_schema"].schema[CONF_CHANNEL].config["options"] == ["5", "6"]
    result = await _configure(
        hass, result, {CONF_NAME: "Terrace", CONF_CHANNEL: "6", CONF_DIMMABLE: True}
    )
    assert result["type"] is FlowResultType.CREATE_ENTRY
    light = _subentries(config_entry, "light")[0]
    assert light.title == "Terrace"
    assert light.unique_id == "channel_6"
    # The hold time of Dim up / Dim down defaults to 1 s.
    assert dict(light.data) == {
        CONF_CHANNEL: 6,
        CONF_DIMMABLE: True,
        CONF_DIM_HOLD_TIME: 1.0,
    }
    assert len(_subentries(config_entry, "cover")) == 2
    assert hass.states.get("light.terrace") is not None

    # A channel with a light is not offered for a new cover.
    result = await _add(hass, config_entry, "cover")
    assert result["data_schema"].schema[CONF_CHANNEL].config["options"] == ["5"]


async def test_reconfigure_and_remove_light(
    hass: HomeAssistant, stick: FakeStick
) -> None:
    entry = elero_entry(
        [cover_options(1)], lights=[light_options(5, "Terrace"), light_options(6)]
    )
    await _setup(hass, entry)

    result = await _reconfigure(hass, entry, "light", "Terrace")
    assert result["step_id"] == "reconfigure"
    assert result["description_placeholders"] == {CONF_CHANNEL: "5"}
    # A light stored before 4.20 is offered the default hold time.
    assert result["data_schema"]({CONF_NAME: "Garden", CONF_DIMMABLE: True}) == {
        CONF_NAME: "Garden",
        CONF_DIMMABLE: True,
        CONF_DIM_HOLD_TIME: 1.0,
    }
    result = await _configure(
        hass,
        result,
        {CONF_NAME: "Garden", CONF_DIMMABLE: True, CONF_DIM_HOLD_TIME: 2},
    )
    assert result["reason"] == "reconfigure_successful"
    light = next(
        sub for sub in _subentries(entry, "light") if sub.data[CONF_CHANNEL] == 5
    )
    assert light.title == "Garden"
    assert light.data[CONF_DIMMABLE] is True
    assert light.data[CONF_DIM_HOLD_TIME] == 2.0
    # The entity ID stays, the name changes.
    assert hass.states.get("light.terrace").attributes["friendly_name"] == "Garden"

    hass.config_entries.async_remove_subentry(entry, light.subentry_id)
    await hass.async_block_till_done()
    assert hass.states.get("light.terrace") is None
    assert len(_subentries(entry, "cover")) == 1
