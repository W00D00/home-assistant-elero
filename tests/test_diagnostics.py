"""Tests for the Elero diagnostics and the integration-wide actions."""

from __future__ import annotations

from pytest_homeassistant_custom_component.common import MockConfigEntry
from pytest_homeassistant_custom_component.components.diagnostics import (
    get_diagnostics_for_config_entry,
)
from pytest_homeassistant_custom_component.typing import ClientSessionGenerator

from homeassistant.core import HomeAssistant
from homeassistant.setup import async_setup_component

from custom_components.elero.const import (
    CONF_CONNECTION,
    CONF_REMOTE_TRANSMITTERS_ADDRESS,
    CONF_TRANSMITTER_SERIAL_NUMBER,
    CONNECTION_REMOTE,
    DOMAIN,
    SERVICE_TILT_STEP,
)

from .conftest import SERIAL_NUMBER, STATUS_BOTTOM, FakeStick


async def test_diagnostics(
    hass: HomeAssistant,
    hass_client: ClientSessionGenerator,
    config_entry: MockConfigEntry,
    stick: FakeStick,
) -> None:
    stick.status[2] = STATUS_BOTTOM
    assert await async_setup_component(hass, "diagnostics", {})
    config_entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(config_entry.entry_id)
    await hass.async_block_till_done(wait_background_tasks=True)

    result = await get_diagnostics_for_config_entry(hass, hass_client, config_entry)

    assert result["transmitter"]["serial_number"] == SERIAL_NUMBER
    assert result["transmitter"]["connected"] is True
    assert result["transmitter"]["untaught_channels"] == []
    assert result["entry"]["data"]["serial_number"] == SERIAL_NUMBER
    assert {sub["title"] for sub in result["entry"]["subentries"]} >= {
        "Living room",
        "Kitchen",
    }
    assert result["covers"]["1"] == {
        "entity_id": "cover.living_room",
        "available": True,
        "elero_state": "top position stop",
        "travel_learning": {
            "measuring": None,
            "learned_up": None,
            "learned_down": None,
            "samples_up": [],
            "samples_down": [],
            "discarded": [],
        },
    }
    assert result["covers"]["2"]["elero_state"] == "bottom position stop"
    assert result["polling"] == {
        "interval_seconds": 60.0,
        "last_update_success": True,
        "last_error": None,
        "fast_polling_channels": [],
        "channels": {
            "1": {"status": "top position stop", "reachable": True},
            "2": {"status": "bottom position stop", "reachable": True},
        },
    }


async def test_diagnostics_redacts_remote_address(
    hass: HomeAssistant, hass_client: ClientSessionGenerator
) -> None:
    entry = MockConfigEntry(
        domain=DOMAIN,
        title="Elero Transmitter REMOTE1",
        unique_id="REMOTE1",
        version=3,
        data={
            CONF_CONNECTION: CONNECTION_REMOTE,
            CONF_REMOTE_TRANSMITTERS_ADDRESS: "10.0.0.2:2000",
            CONF_TRANSMITTER_SERIAL_NUMBER: "REMOTE1",
        },
    )
    assert await async_setup_component(hass, "diagnostics", {})
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done(wait_background_tasks=True)

    result = await get_diagnostics_for_config_entry(hass, hass_client, entry)

    assert result["entry"]["data"][CONF_REMOTE_TRANSMITTERS_ADDRESS] == "**REDACTED**"
    assert result["transmitter"]["serial_number"] == "REMOTE1"


async def test_tilt_step_registered_without_entries(hass: HomeAssistant) -> None:
    """The action exists as soon as the integration is set up (action-setup)."""
    assert await async_setup_component(hass, DOMAIN, {})
    assert hass.services.has_service(DOMAIN, SERVICE_TILT_STEP)
