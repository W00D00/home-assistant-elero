"""Tests of the warning about channels not taught to the stick."""

from __future__ import annotations

from datetime import timedelta
import logging

import pytest
from pytest_homeassistant_custom_component.common import (
    MockConfigEntry,
    async_fire_time_changed,
)

from homeassistant.components.cover import CoverState
from homeassistant.const import STATE_UNAVAILABLE
from homeassistant.core import HomeAssistant
from homeassistant.helpers import issue_registry as ir
from homeassistant.util import dt as dt_util

from custom_components.elero import untaught_issue_id
from custom_components.elero.const import DOMAIN
from custom_components.elero.transmitter import COMMAND_INFO, bytes_to_channels

from .conftest import (
    STATUS_SWITCHED_OFF,
    STATUS_TOP,
    FakeStick,
    cover_options,
    elero_entry,
    light_options,
)

LIVING_ROOM = "cover.living_room"
KITCHEN = "cover.kitchen"


async def _setup(hass: HomeAssistant, entry: MockConfigEntry) -> None:
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done(wait_background_tasks=True)


async def _advance(hass: HomeAssistant, delta: timedelta) -> None:
    async_fire_time_changed(hass, dt_util.utcnow() + delta)
    await hass.async_block_till_done(wait_background_tasks=True)


def _queried_channels(stick: FakeStick) -> set[int]:
    """Return the channels asked for their state ("Easy Info")."""
    return {
        channel
        for command in stick.commands
        if command[2] == COMMAND_INFO
        for channel in bytes_to_channels(command[3], command[4])
    }


def _issue(hass: HomeAssistant, entry: MockConfigEntry) -> ir.IssueEntry | None:
    return ir.async_get(hass).async_get_issue(DOMAIN, untaught_issue_id(entry))


async def test_no_issue_when_all_channels_are_taught(
    hass: HomeAssistant, config_entry: MockConfigEntry
) -> None:
    await _setup(hass, config_entry)
    assert _issue(hass, config_entry) is None
    assert hass.states.get(KITCHEN).state == CoverState.OPEN


async def test_untaught_channel_raises_issue_and_is_not_polled(
    hass: HomeAssistant,
    config_entry: MockConfigEntry,
    stick: FakeStick,
    caplog: pytest.LogCaptureFixture,
) -> None:
    stick.learned = {1}
    stick.status = {1: STATUS_TOP}
    with caplog.at_level(logging.WARNING):
        await _setup(hass, config_entry)

    issue = _issue(hass, config_entry)
    assert issue is not None
    assert issue.severity is ir.IssueSeverity.WARNING
    assert issue.translation_key == "channels_not_taught"
    assert issue.translation_placeholders["channels"] == "- Kitchen: 2"
    assert issue.translation_placeholders["transmitter"] == "A1B2C3D4"
    assert "The channel 2 of 'Kitchen' is not taught" in caplog.text

    assert hass.states.get(LIVING_ROOM).state == CoverState.OPEN
    assert hass.states.get(KITCHEN).state == STATE_UNAVAILABLE
    assert 2 not in _queried_channels(stick)

    # The regular polls skip the untaught channel as well.
    stick.commands.clear()
    await _advance(hass, timedelta(seconds=61))
    assert _queried_channels(stick) == {1}


async def test_issue_lists_untaught_lights(
    hass: HomeAssistant, stick: FakeStick
) -> None:
    stick.learned = {1}
    stick.status = {1: STATUS_TOP}
    entry = elero_entry(
        [cover_options(1, "Living room")],
        lights=[light_options(5, "Garden"), light_options(3, "Porch")],
    )
    await _setup(hass, entry)

    issue = _issue(hass, entry)
    assert issue is not None
    assert issue.translation_placeholders["channels"] == "- Porch: 3\n- Garden: 5"
    assert hass.states.get("light.garden").state == STATE_UNAVAILABLE
    assert not _queried_channels(stick) & {3, 5}


async def test_issue_clears_when_channel_is_taught_again(
    hass: HomeAssistant,
    config_entry: MockConfigEntry,
    stick: FakeStick,
    caplog: pytest.LogCaptureFixture,
) -> None:
    stick.learned = {1}
    stick.status = {1: STATUS_TOP}
    await _setup(hass, config_entry)
    assert _issue(hass, config_entry) is not None

    # E.g. taught again with the remote after a power cut; no restart.
    stick.learned = {1, 2}
    stick.status[2] = STATUS_TOP
    with caplog.at_level(logging.INFO):
        await _advance(hass, timedelta(hours=1, seconds=1))
    assert _issue(hass, config_entry) is None
    assert "The channel 2 of 'Kitchen' is taught" in caplog.text

    # The next poll brings the state of the cover.
    await _advance(hass, timedelta(hours=1, seconds=62))
    assert hass.states.get(KITCHEN).state == CoverState.OPEN
    assert 2 in _queried_channels(stick)


async def test_issue_raised_when_stick_loses_channel(
    hass: HomeAssistant, config_entry: MockConfigEntry, stick: FakeStick
) -> None:
    await _setup(hass, config_entry)
    assert _issue(hass, config_entry) is None

    stick.learned = {1}
    await _advance(hass, timedelta(hours=1, seconds=1))
    issue = _issue(hass, config_entry)
    assert issue is not None
    assert issue.translation_placeholders["channels"] == "- Kitchen: 2"

    await _advance(hass, timedelta(hours=1, seconds=62))
    assert hass.states.get(KITCHEN).state == STATE_UNAVAILABLE
    assert hass.states.get(LIVING_ROOM).state == CoverState.OPEN


async def test_failed_check_keeps_the_last_result(
    hass: HomeAssistant, config_entry: MockConfigEntry, stick: FakeStick
) -> None:
    stick.learned = {1}
    stick.status = {1: STATUS_TOP}
    await _setup(hass, config_entry)

    stick.silent = True
    await _advance(hass, timedelta(hours=1, seconds=1))
    assert _issue(hass, config_entry) is not None


async def test_issue_removed_with_entry(
    hass: HomeAssistant, config_entry: MockConfigEntry, stick: FakeStick
) -> None:
    stick.learned = {1}
    stick.status = {1: STATUS_TOP}
    await _setup(hass, config_entry)
    assert _issue(hass, config_entry) is not None

    assert await hass.config_entries.async_remove(config_entry.entry_id)
    await hass.async_block_till_done()
    assert _issue(hass, config_entry) is None


async def test_issue_follows_options_change(
    hass: HomeAssistant, config_entry: MockConfigEntry, stick: FakeStick
) -> None:
    stick.learned = {1}
    stick.status = {1: STATUS_TOP, 2: STATUS_SWITCHED_OFF}
    await _setup(hass, config_entry)
    assert _issue(hass, config_entry) is not None

    # Removing the untaught cover clears the warning.
    hass.config_entries.async_remove_subentry(
        config_entry,
        next(
            sub.subentry_id
            for sub in config_entry.subentries.values()
            if sub.subentry_type == "cover" and sub.data["channel"] == 2
        ),
    )
    await hass.async_block_till_done(wait_background_tasks=True)
    assert _issue(hass, config_entry) is None
