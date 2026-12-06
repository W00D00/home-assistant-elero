"""Tests for covers with inverted direction (top end position = closed)."""

from __future__ import annotations

import logging
from typing import Any

import pytest
from pytest_homeassistant_custom_component.common import (
    MockConfigEntry,
    mock_restore_cache,
)

from homeassistant.components.cover import (
    ATTR_CURRENT_POSITION,
    ATTR_POSITION,
    DOMAIN as COVER_DOMAIN,
    CoverState,
)
from homeassistant.const import (
    ATTR_ENTITY_ID,
    SERVICE_CLOSE_COVER,
    SERVICE_OPEN_COVER,
    SERVICE_SET_COVER_POSITION,
)
from homeassistant.core import HomeAssistant, State

from custom_components.elero.const import (
    CONF_INTERMEDIATE_POSITION,
    CONF_INVERT_DIRECTION,
    CONF_TRAVEL_TIME_DOWN,
    CONF_TRAVEL_TIME_UP,
    CONF_VENTILATION_POSITION,
)
from custom_components.elero.cover import (
    COMMAND_STATE,
    STATE_MAP,
    invert_state,
    position_to_payload,
)
from custom_components.elero.transmitter import (
    INFO_BOTTOM_POS_STOP_WICH_INT_POS,
    INFO_BOTTOM_POSITION_STOP,
    INFO_INTERMEDIATE_POSITION_STOP,
    INFO_MOVING_DOWN,
    INFO_MOVING_UP,
    INFO_TOP_POSITION_STOP,
    PAYLOAD_DOWN,
    PAYLOAD_INTERMEDIATE_POS,
    PAYLOAD_STOP,
    PAYLOAD_UP,
    PAYLOAD_VENTILATION_POS_TILTING,
)

from .conftest import (
    STATUS_BOTTOM,
    STATUS_STOPPED_UNDEFINED,
    STATUS_TOP,
    FakeStick,
    cover_options,
    elero_entry,
    group_options,
)
from .test_travel import Clock, _near, _payloads, _position, _wait, clock  # noqa: F401

COVER = "cover.living_room"
GROUP = "cover.terrace"


def _awning(
    channel: int = 1,
    name: str = "Living room",
    inverted: bool = True,
    **settings: Any,
) -> dict[str, Any]:
    cover = cover_options(
        channel, name, device_class="awning", features=["up", "down", "stop"]
    )
    cover[CONF_INVERT_DIRECTION] = inverted
    cover.update(settings)
    return cover


async def _setup(hass: HomeAssistant, entry: MockConfigEntry) -> None:
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done(wait_background_tasks=True)


async def _call(hass: HomeAssistant, service: str, entity_id: str = COVER, **data):
    await hass.services.async_call(
        COVER_DOMAIN, service, {ATTR_ENTITY_ID: entity_id, **data}, blocking=True
    )
    await hass.async_block_till_done(wait_background_tasks=True)


def test_invert_state() -> None:
    # Top end position: closed, 0 %; bottom: open, 100 %.
    assert invert_state(STATE_MAP[INFO_TOP_POSITION_STOP])[:4] == (
        True,
        False,
        False,
        0,
    )
    assert invert_state(STATE_MAP[INFO_BOTTOM_POSITION_STOP])[:4] == (
        False,
        False,
        False,
        100,
    )
    # Moving up closes, moving down opens.
    assert invert_state(STATE_MAP[INFO_MOVING_UP])[1:3] == (False, True)
    assert invert_state(STATE_MAP[INFO_MOVING_DOWN])[1:3] == (True, False)
    # Programmed positions keep their value; bottom with intermediate is open.
    assert (
        invert_state(STATE_MAP[INFO_INTERMEDIATE_POSITION_STOP])
        == STATE_MAP[INFO_INTERMEDIATE_POSITION_STOP]
    )
    assert invert_state(STATE_MAP[INFO_BOTTOM_POS_STOP_WICH_INT_POS])[0] is False
    # Optimistic state after UP: closing towards 0 %, not yet closed.
    assert invert_state(COMMAND_STATE[PAYLOAD_UP])[:4] == (False, False, True, 0)
    assert invert_state(COMMAND_STATE[PAYLOAD_DOWN])[:4] == (False, True, False, 100)


@pytest.mark.parametrize(
    ("position", "payload"),
    [
        (0, PAYLOAD_UP),
        (12, PAYLOAD_UP),
        (13, PAYLOAD_VENTILATION_POS_TILTING),
        (75, PAYLOAD_INTERMEDIATE_POS),
        (88, PAYLOAD_DOWN),
        (100, PAYLOAD_DOWN),
    ],
)
def test_position_to_payload_inverted(position: int, payload: int) -> None:
    assert position_to_payload(position, inverted=True) == payload


@pytest.mark.parametrize(
    ("status", "state", "position"),
    [
        (STATUS_TOP, CoverState.CLOSED, 0),
        (STATUS_BOTTOM, CoverState.OPEN, 100),
    ],
)
async def test_end_positions(
    hass: HomeAssistant, stick: FakeStick, status: int, state: str, position: int
) -> None:
    stick.status[1] = status
    await _setup(hass, elero_entry([_awning()]))
    cover = hass.states.get(COVER)
    assert cover.state == state
    assert cover.attributes[ATTR_CURRENT_POSITION] == position


async def test_not_inverted_by_default(hass: HomeAssistant, stick: FakeStick) -> None:
    """Awnings without the setting behave as before 4.18.0."""
    cover = _awning()
    del cover[CONF_INVERT_DIRECTION]
    await _setup(hass, elero_entry([cover]))
    assert hass.states.get(COVER).state == CoverState.OPEN
    stick.sent.clear()
    await _call(hass, SERVICE_OPEN_COVER)
    assert stick.sent == [((1,), PAYLOAD_UP)]


async def test_open_and_close(hass: HomeAssistant, stick: FakeStick) -> None:
    """Open sends DOWN, close sends UP."""
    await _setup(hass, elero_entry([_awning()]))
    stick.sent.clear()
    await _call(hass, SERVICE_OPEN_COVER)
    assert stick.sent == [((1,), PAYLOAD_DOWN)]
    stick.status[1] = STATUS_BOTTOM
    await _call(hass, SERVICE_CLOSE_COVER)
    assert stick.sent == [((1,), PAYLOAD_DOWN), ((1,), PAYLOAD_UP)]
    assert hass.states.get(COVER).state == CoverState.CLOSING


async def test_programmed_positions(hass: HomeAssistant, stick: FakeStick) -> None:
    """The ventilation/intermediate % are on the inverted scale."""
    cover = _awning(**{CONF_VENTILATION_POSITION: 30, CONF_INTERMEDIATE_POSITION: 60})
    cover["supported_features"] = ["up", "down", "stop", "set_position"]
    await _setup(hass, elero_entry([cover]))
    stick.sent.clear()
    await _call(hass, SERVICE_SET_COVER_POSITION, **{ATTR_POSITION: 60})
    assert stick.sent == [((1,), PAYLOAD_INTERMEDIATE_POS)]
    await _call(hass, SERVICE_SET_COVER_POSITION, **{ATTR_POSITION: 95})
    assert stick.sent[-1] == ((1,), PAYLOAD_DOWN)


def _travel_awning() -> dict[str, Any]:
    return _awning(**{CONF_TRAVEL_TIME_UP: 20, CONF_TRAVEL_TIME_DOWN: 10})


async def test_travel_set_position(
    hass: HomeAssistant,
    stick: FakeStick,
    clock: Clock,  # noqa: F811
) -> None:
    """From the top (closed), 40 % open means DOWN for 4 of 10 seconds."""
    await _setup(hass, elero_entry([_travel_awning()]))
    assert _position(hass) == 0
    await _call(hass, SERVICE_SET_COVER_POSITION, **{ATTR_POSITION: 40})
    assert _payloads(stick) == [PAYLOAD_DOWN]
    assert hass.states.get(COVER).state == CoverState.OPENING
    await _wait(hass, clock, 2)
    assert _near(hass, 20)
    await _wait(hass, clock, 3)
    assert _payloads(stick) == [PAYLOAD_DOWN, PAYLOAD_STOP]
    assert _near(hass, 40)

    # Back to 10 %: UP (closing) for 30 % of the 20 s up time.
    await _call(hass, SERVICE_SET_COVER_POSITION, **{ATTR_POSITION: 10})
    assert _payloads(stick)[-1] == PAYLOAD_UP
    assert hass.states.get(COVER).state == CoverState.CLOSING
    await _wait(hass, clock, 6.5)
    assert _payloads(stick)[-1] == PAYLOAD_STOP
    assert _near(hass, 10)

    # 0 and 100 are the end positions.
    await _call(hass, SERVICE_SET_COVER_POSITION, **{ATTR_POSITION: 0})
    assert _payloads(stick)[-1] == PAYLOAD_UP
    await _call(hass, SERVICE_SET_COVER_POSITION, **{ATTR_POSITION: 100})
    assert _payloads(stick)[-1] == PAYLOAD_DOWN


async def test_travel_end_position(
    hass: HomeAssistant,
    stick: FakeStick,
    clock: Clock,  # noqa: F811
) -> None:
    stick.status[1] = STATUS_BOTTOM
    await _setup(hass, elero_entry([_travel_awning()]))
    assert _position(hass) == 100
    assert hass.states.get(COVER).state == CoverState.OPEN


async def test_restore_position(hass: HomeAssistant, stick: FakeStick) -> None:
    mock_restore_cache(
        hass, [State(COVER, CoverState.OPEN, {ATTR_CURRENT_POSITION: 37})]
    )
    stick.status[1] = STATUS_STOPPED_UNDEFINED
    entry = elero_entry([_travel_awning()])
    await _setup(hass, entry)
    assert _near(hass, 37)
    # The estimate itself counts from the bottom (motor directions).
    assert entry.runtime_data.covers[1]._travel.position(0) == pytest.approx(63)


async def test_group_of_inverted_covers(hass: HomeAssistant, stick: FakeStick) -> None:
    entry = elero_entry(
        [_awning(1, "Living room"), _awning(2, "Kitchen")],
        [group_options("g1", "Terrace", [1, 2], ["up", "down", "stop"])],
    )
    await _setup(hass, entry)
    assert hass.states.get(GROUP).state == CoverState.CLOSED
    stick.sent.clear()
    await _call(hass, SERVICE_OPEN_COVER, GROUP)
    await _call(hass, SERVICE_CLOSE_COVER, GROUP)
    assert stick.sent == [((1, 2), PAYLOAD_DOWN), ((1, 2), PAYLOAD_UP)]


async def test_mixed_group_warns(
    hass: HomeAssistant, stick: FakeStick, caplog: pytest.LogCaptureFixture
) -> None:
    entry = elero_entry(
        [_awning(1, "Living room"), _awning(2, "Kitchen", inverted=False)],
        [group_options("g1", "Terrace", [1, 2], ["up", "down", "stop"])],
    )
    with caplog.at_level(logging.WARNING):
        await _setup(hass, entry)
    assert "mixes covers with and without inverted direction" in caplog.text
    stick.sent.clear()
    await _call(hass, SERVICE_OPEN_COVER, GROUP)
    assert stick.sent == [((1, 2), PAYLOAD_UP)]
