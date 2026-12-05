"""Diagnostics support for Elero.

The downloaded file helps with bug reports: the configuration of the
transmitter, the channels taught to the stick and the last state of every
receiver. The network address of a remote transmitter is redacted.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

from homeassistant.components.diagnostics import async_redact_data
from homeassistant.core import HomeAssistant

from .const import CONF_REMOTE_TRANSMITTERS_ADDRESS

if TYPE_CHECKING:
    from . import EleroConfigEntry

TO_REDACT = {CONF_REMOTE_TRANSMITTERS_ADDRESS}


async def async_get_config_entry_diagnostics(
    hass: HomeAssistant, entry: EleroConfigEntry
) -> dict[str, Any]:
    """Return the diagnostics of a transmitter."""
    runtime = entry.runtime_data
    transmitter = runtime.transmitter
    coordinator = runtime.coordinator
    return {
        "entry": {
            "version": entry.version,
            "minor_version": entry.minor_version,
            "data": async_redact_data(dict(entry.data), TO_REDACT),
            "options": dict(entry.options),
            "subentries": [
                {
                    "type": subentry.subentry_type,
                    "title": subentry.title,
                    "data": dict(subentry.data),
                }
                for subentry in entry.subentries.values()
            ],
        },
        "transmitter": {
            "serial_number": transmitter.serial_number,
            "connected": transmitter.connected,
            "learned_channels": sorted(transmitter.learned_channels),
            "untaught_channels": sorted(runtime.untaught_channels),
        },
        "polling": {
            "interval_seconds": coordinator.update_interval.total_seconds()
            if coordinator.update_interval
            else None,
            "last_update_success": coordinator.last_update_success,
            "last_error": str(coordinator.last_exception)
            if coordinator.last_exception
            else None,
            "fast_polling_channels": coordinator.fast_polling(),
            "channels": {
                str(channel): {"status": state.status, "reachable": state.reachable}
                for channel, state in sorted(coordinator.data.items())
            },
        },
        "covers": {
            str(channel): {
                "entity_id": cover.entity_id,
                "available": cover.available,
                "elero_state": cover.elero_state,
                "travel_learning": cover.travel_learner.as_dict(),
            }
            for channel, cover in sorted(runtime.covers.items())
        },
    }
