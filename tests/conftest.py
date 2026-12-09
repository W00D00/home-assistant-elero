"""Fixtures for the Elero tests."""

from __future__ import annotations

from collections.abc import Generator
from dataclasses import dataclass
from typing import Any
from unittest.mock import patch

import pytest
from pytest_homeassistant_custom_component.common import MockConfigEntry
import serial

from homeassistant.config_entries import ConfigSubentryData
from homeassistant.const import CONF_DEVICE_CLASS, CONF_NAME

from custom_components.elero.config_flow import (
    cover_subentry,
    group_subentry,
    light_subentry,
)
from custom_components.elero.const import (
    CONF_BAUDRATE,
    CONF_BYTESIZE,
    CONF_CHANNEL,
    CONF_CHANNELS,
    CONF_CONNECTION,
    CONF_COVERS,
    CONF_DEVICE_PATH,
    CONF_DIM_HOLD_TIME,
    CONF_DIMMABLE,
    CONF_GROUP_ID,
    CONF_GROUPS,
    CONF_LIGHTS,
    CONF_PARITY,
    CONF_STOPBITS,
    CONF_SUPPORTED_FEATURES,
    CONF_TRANSMITTER_SERIAL_NUMBER,
    CONNECTION_SERIAL,
    DOMAIN,
    SUBENTRY_COVER,
)
from custom_components.elero.transmitter import (
    BYTE_HEADER,
    COMMAND_CHECK,
    COMMAND_INFO,
    COMMAND_SEND,
    PAYLOAD_BUTTON_RELEASED,
    PAYLOAD_DOWN,
    PAYLOAD_INTERMEDIATE_POS,
    PAYLOAD_STOP,
    PAYLOAD_UP,
    PAYLOAD_VENTILATION_POS_TILTING,
    bytes_to_channels,
    calculate_checksum,
    channels_to_bytes,
)

SERIAL_NUMBER = "A1B2C3D4"
DEVICE_PATH = "/dev/serial/by-id/usb-elero_GmbH_Transmitter_Stick_A1B2C3D4-if00-port0"

# Status bytes of the protocol.
STATUS_TOP = 0x01
STATUS_BOTTOM = 0x02
STATUS_INTERMEDIATE = 0x03
STATUS_TILT = 0x04
STATUS_MOVING_UP = 0x0A
STATUS_MOVING_DOWN = 0x0B
STATUS_STOPPED_UNDEFINED = 0x0D
STATUS_SWITCHED_OFF = 0x10
STATUS_SWITCHED_ON = 0x11

PAYLOAD_RESULT = {
    PAYLOAD_UP: STATUS_MOVING_UP,
    PAYLOAD_DOWN: STATUS_MOVING_DOWN,
    PAYLOAD_STOP: STATUS_STOPPED_UNDEFINED,
    PAYLOAD_INTERMEDIATE_POS: STATUS_INTERMEDIATE,
    PAYLOAD_VENTILATION_POS_TILTING: STATUS_TILT,
}

# Switching/dimming receivers (lights): payload -> new status. Button
# released keeps the status.
LIGHT_PAYLOAD_RESULT = {
    PAYLOAD_UP: STATUS_SWITCHED_ON,
    PAYLOAD_DOWN: STATUS_SWITCHED_ON,
    PAYLOAD_STOP: STATUS_SWITCHED_OFF,
    PAYLOAD_INTERMEDIATE_POS: STATUS_INTERMEDIATE,
    PAYLOAD_VENTILATION_POS_TILTING: STATUS_TILT,
}


def _frame(*values: int) -> bytes:
    return bytes([*values, calculate_checksum(*values)])


class FakeStick:
    """Emulates the Elero Transmitter Stick protocol."""

    def __init__(self, learned: set[int] | None = None) -> None:
        """Initialize the fake stick."""
        self.learned = set(range(1, 16)) if learned is None else set(learned)
        self.status: dict[int, int] = dict.fromkeys(self.learned, STATUS_TOP)
        self.sent: list[tuple[tuple[int, ...], int]] = []
        self.commands: list[bytes] = []
        self.fail_open = False
        self.bad_ports: set[str] = set()
        self.write_errors = 0
        self.silent = False
        # Real sticks do not confirm a telegram for several channels.
        self.confirm_groups = True
        # Channels with a light receiver instead of a cover motor.
        self.lights: set[int] = set()
        # Whether "button released" is confirmed by the stick.
        self.confirm_release = True

    def respond(self, data: bytes) -> bytes:
        """Return the stick's response to a command frame."""
        assert data[0] == BYTE_HEADER
        assert sum(data) % 256 == 0, "invalid checksum"
        self.commands.append(data)
        if self.silent:
            return b""
        command = data[2]
        if command == COMMAND_CHECK:
            # Raw mask: real sticks may report the buggy channel 16 as well.
            mask = sum(1 << (channel - 1) for channel in self.learned)
            upper, lower = mask >> 8, mask & 0xFF
            return _frame(BYTE_HEADER, 0x04, 0x4B, upper, lower)
        channels = bytes_to_channels(data[3], data[4])
        if command == COMMAND_SEND:
            payload = data[5]
            self.sent.append((tuple(sorted(channels)), payload))
            if payload == PAYLOAD_BUTTON_RELEASED:
                if not self.confirm_release:
                    return b""
            else:
                for channel in channels:
                    results = (
                        LIGHT_PAYLOAD_RESULT
                        if channel in self.lights
                        else PAYLOAD_RESULT
                    )
                    self.status[channel] = results[payload]
            if len(channels) > 1 and not self.confirm_groups:
                return b""
        elif command != COMMAND_INFO:
            raise AssertionError(f"unexpected command {data.hex()}")
        # The answer reports the state of the lowest addressed channel.
        channel = min(channels)
        upper, lower = channels_to_bytes(channels)
        return _frame(
            BYTE_HEADER, 0x05, 0x4D, upper, lower, self.status.get(channel, 0)
        )


class FakeSerial:
    """A pyserial stand-in that talks to a FakeStick."""

    def __init__(self, stick: FakeStick) -> None:
        """Initialize the fake port."""
        self._stick = stick
        self._buffer = b""
        self.is_open = True

    def open(self) -> None:
        """Open the port."""
        self.is_open = True

    def close(self) -> None:
        """Close the port."""
        self.is_open = False

    def reset_input_buffer(self) -> None:
        """Drop pending input."""
        self._buffer = b""

    def write(self, data: bytes) -> int:
        """Send a frame to the stick."""
        if self._stick.write_errors:
            self._stick.write_errors -= 1
            raise serial.SerialException("write failed")
        self._buffer += self._stick.respond(bytes(data))
        return len(data)

    def read(self, size: int) -> bytes:
        """Read a response."""
        data, self._buffer = self._buffer[:size], self._buffer[size:]
        return data


@dataclass
class FakePort:
    """A pyserial ListPortInfo stand-in."""

    device: str
    serial_number: str | None
    manufacturer: str | None = "elero GmbH"
    product: str | None = "Transmitter Stick"


@pytest.fixture(autouse=True)
def auto_enable_custom_integrations(enable_custom_integrations: Any) -> None:
    """Enable loading the custom integration in all tests."""


@pytest.fixture
def stick() -> FakeStick:
    """Return the emulated stick."""
    return FakeStick()


@pytest.fixture
def ports() -> list[FakePort]:
    """Return the serial ports seen by pyserial."""
    return [FakePort("/dev/ttyUSB0", SERIAL_NUMBER)]


@pytest.fixture(autouse=True)
def mock_serial(stick: FakeStick, ports: list[FakePort]) -> Generator[dict[str, Any]]:
    """Replace pyserial with the fake stick."""
    opened: list[dict[str, Any]] = []

    def _serial(port: str, *args: Any, **kwargs: Any) -> FakeSerial:
        if stick.fail_open or port in stick.bad_ports:
            raise serial.SerialException(f"could not open port {port}")
        opened.append({"port": port, "args": args})
        return FakeSerial(stick)

    def _serial_for_url(url: str, *args: Any, **kwargs: Any) -> FakeSerial:
        if stick.fail_open:
            raise serial.SerialException(f"could not open {url}")
        opened.append({"port": url, "args": args})
        return FakeSerial(stick)

    with (
        patch("custom_components.elero.transmitter.serial.Serial", side_effect=_serial),
        patch(
            "custom_components.elero.transmitter.serial.serial_for_url",
            side_effect=_serial_for_url,
        ),
        patch(
            "custom_components.elero.transmitter.list_ports.comports",
            side_effect=lambda: ports,
        ),
        patch(
            "custom_components.elero.transmitter._serial_by_id",
            side_effect=lambda device: (
                DEVICE_PATH if device == "/dev/ttyUSB0" else None
            ),
        ),
    ):
        yield {"opened": opened}


def serial_entry_data() -> dict[str, Any]:
    """Return config entry data of a local stick."""
    return {
        CONF_CONNECTION: CONNECTION_SERIAL,
        CONF_DEVICE_PATH: DEVICE_PATH,
        CONF_TRANSMITTER_SERIAL_NUMBER: SERIAL_NUMBER,
        CONF_BAUDRATE: 38400,
        CONF_BYTESIZE: 8,
        CONF_PARITY: "N",
        CONF_STOPBITS: 1,
    }


DEFAULT_TEST_FEATURES = [
    "up",
    "down",
    "stop",
    "set_position",
    "open_tilt",
    "close_tilt",
]


def cover_subentry_data(
    channel: int,
    title: str | None = None,
    device_class: str = "venetian blind",
    features: list[str] | None = None,
) -> ConfigSubentryData:
    """Return the subentry data of a cover (config entry version 1)."""
    return ConfigSubentryData(
        data={
            CONF_CHANNEL: channel,
            CONF_DEVICE_CLASS: device_class,
            CONF_SUPPORTED_FEATURES: features or DEFAULT_TEST_FEATURES,
        },
        subentry_type=SUBENTRY_COVER,
        title=title or f"Cover {channel}",
        unique_id=f"channel_{channel}",
    )


def cover_options(
    channel: int,
    name: str | None = None,
    device_class: str = "venetian blind",
    features: list[str] | None = None,
) -> dict[str, Any]:
    """Return the stored options of a cover."""
    return {
        CONF_CHANNEL: channel,
        CONF_NAME: name or f"Cover {channel}",
        CONF_DEVICE_CLASS: device_class,
        CONF_SUPPORTED_FEATURES: features or DEFAULT_TEST_FEATURES,
    }


def group_options(
    group_id: str, name: str, channels: list[int], features: list[str]
) -> dict[str, Any]:
    """Return the stored options of an Elero group."""
    return {
        CONF_GROUP_ID: group_id,
        CONF_NAME: name,
        CONF_CHANNELS: channels,
        CONF_SUPPORTED_FEATURES: features,
    }


def light_options(
    channel: int,
    name: str | None = None,
    dimmable: bool = False,
    dim_hold_time: float | None = None,
) -> dict[str, Any]:
    """Return the stored options of a light (without hold time: as before 4.20)."""
    options = {
        CONF_CHANNEL: channel,
        CONF_NAME: name or f"Light {channel}",
        CONF_DIMMABLE: dimmable,
    }
    if dim_hold_time is not None:
        options[CONF_DIM_HOLD_TIME] = dim_hold_time
    return options


def elero_entry(
    covers: list[dict[str, Any]],
    groups: list[dict[str, Any]] | None = None,
    scan_interval: int | None = None,
    lights: list[dict[str, Any]] | None = None,
) -> MockConfigEntry:
    """Return a config entry of the local stick with covers, groups and lights.

    Covers, groups and lights are subentries (config entry version 3).
    """
    options: dict[str, Any] = {}
    if scan_interval is not None:
        options["scan_interval"] = scan_interval
    return MockConfigEntry(
        domain=DOMAIN,
        title=f"Elero Transmitter {SERIAL_NUMBER}",
        unique_id=SERIAL_NUMBER,
        version=3,
        data=serial_entry_data(),
        options=options,
        subentries_data=[
            *(cover_subentry(cover) for cover in covers),
            *(group_subentry(group) for group in groups or []),
            *(light_subentry(light) for light in lights or []),
        ],
    )


def elero_entry_v2(
    covers: list[dict[str, Any]],
    groups: list[dict[str, Any]] | None = None,
    scan_interval: int | None = None,
    lights: list[dict[str, Any]] | None = None,
) -> MockConfigEntry:
    """Return a config entry of version 2 (covers, groups, lights in options)."""
    options: dict[str, Any] = {CONF_COVERS: covers, CONF_GROUPS: groups or []}
    if scan_interval is not None:
        options["scan_interval"] = scan_interval
    if lights is not None:
        options[CONF_LIGHTS] = lights
    return MockConfigEntry(
        domain=DOMAIN,
        title=f"Elero Transmitter {SERIAL_NUMBER}",
        unique_id=SERIAL_NUMBER,
        version=2,
        data=serial_entry_data(),
        options=options,
    )


def subentry_id(entry: MockConfigEntry, subentry_type: str, title: str) -> str:
    """Return the ID of the subentry of a type with the title."""
    return next(
        sub.subentry_id
        for sub in entry.subentries.values()
        if sub.subentry_type == subentry_type and sub.title == title
    )


@pytest.fixture
def config_entry() -> MockConfigEntry:
    """Return a config entry with two covers."""
    return elero_entry([cover_options(1, "Living room"), cover_options(2, "Kitchen")])
