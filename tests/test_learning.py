"""Tests for learning the travel times from full runs."""

from __future__ import annotations

from typing import Any

import pytest
from pytest_homeassistant_custom_component.common import MockConfigEntry

from homeassistant.components.cover import (
    ATTR_CURRENT_POSITION,
    DOMAIN as COVER_DOMAIN,
    CoverEntityFeature,
)
from homeassistant.const import (
    ATTR_ENTITY_ID,
    ATTR_SUPPORTED_FEATURES,
    SERVICE_CLOSE_COVER,
    SERVICE_OPEN_COVER,
    SERVICE_STOP_COVER,
)
from homeassistant.core import HomeAssistant

from custom_components.elero.const import (
    CONF_TRAVEL_LEARNING,
    CONF_TRAVEL_SAMPLES_DOWN,
    CONF_TRAVEL_TIME_DOWN,
    CONF_TRAVEL_TIME_UP,
)
from custom_components.elero.diagnostics import async_get_config_entry_diagnostics
from custom_components.elero.learning import TravelLearner
from custom_components.elero.transmitter import (
    COMMAND_INFO,
    INFO_BLOCKING,
    INFO_BOTTOM_POSITION_STOP,
    INFO_INTERMEDIATE_POSITION_STOP,
    INFO_MOVING_DOWN,
    INFO_MOVING_UP,
    INFO_START_TO_MOVE_DOWN,
    INFO_STOPPED_IN_UNDEFINED_POSITION,
    INFO_TOP_POSITION_STOP,
)
from custom_components.elero.travel import DIRECTION_DOWN, DIRECTION_UP

from .conftest import STATUS_BOTTOM, STATUS_TOP, FakeStick, cover_options, elero_entry

COVER = "cover.living_room"


def _learner_at(status: str) -> TravelLearner:
    learner = TravelLearner()
    learner.response(status, 0)
    return learner


def test_full_run_down() -> None:
    learner = _learner_at(INFO_TOP_POSITION_STOP)
    learner.command(DIRECTION_DOWN, 10)
    assert learner.measuring == DIRECTION_DOWN
    assert learner.response(INFO_START_TO_MOVE_DOWN, 10.5) is None
    assert learner.response(INFO_MOVING_DOWN, 29) is None
    # Arrived between 29 and 30: 19.5 s.
    assert learner.response(INFO_BOTTOM_POSITION_STOP, 30) == pytest.approx(19.5)
    assert learner.measuring is None
    assert learner.learned(DIRECTION_DOWN) == 19.5
    assert learner.learned(DIRECTION_UP) is None
    # Now at the bottom: UP is measured.
    learner.command(DIRECTION_UP, 40)
    assert learner.measuring == DIRECTION_UP
    learner.response(INFO_MOVING_UP, 61.5)
    assert learner.response(INFO_TOP_POSITION_STOP, 62) == pytest.approx(21.75)


def test_backing_off_at_the_top() -> None:
    """The motor reports moving down for a moment after reaching the top."""
    learner = _learner_at(INFO_BOTTOM_POSITION_STOP)
    learner.command(DIRECTION_UP, 0)
    learner.response(INFO_MOVING_UP, 21.5)
    learner.response(INFO_MOVING_DOWN, 22.0)
    learner.response(INFO_MOVING_DOWN, 22.5)
    # Arrived between 21.5 and 22.0, not when the end position is reported.
    assert learner.response(INFO_TOP_POSITION_STOP, 23.1) == pytest.approx(21.75)


def test_median_of_last_runs() -> None:
    learner = _learner_at(INFO_TOP_POSITION_STOP)
    now = 0.0
    for measured in (20.0, 20.4, 25.0, 19.8, 20.2):
        learner.command(DIRECTION_DOWN, now)
        learner.response(INFO_MOVING_DOWN, now + measured - 0.25)
        learner.response(INFO_BOTTOM_POSITION_STOP, now + measured + 0.25)
        learner.response(INFO_TOP_POSITION_STOP, now + 100)  # moved up by remote
        now += 200
    # 25 s was more than 15 % off and dropped.
    assert list(learner.samples[DIRECTION_DOWN]) == pytest.approx(
        [20.0, 20.4, 19.8, 20.2]
    )
    assert learner.learned(DIRECTION_DOWN) == 20.1
    assert "too far" in learner.discarded[-1]["reason"]


@pytest.mark.parametrize(
    ("start", "direction"),
    [
        (INFO_BOTTOM_POSITION_STOP, DIRECTION_DOWN),  # already there
        (INFO_STOPPED_IN_UNDEFINED_POSITION, DIRECTION_DOWN),  # not at an end
        (INFO_INTERMEDIATE_POSITION_STOP, DIRECTION_UP),
        (INFO_TOP_POSITION_STOP, None),  # stop or a programmed position
    ],
)
def test_no_run(start: str, direction: int | None) -> None:
    learner = _learner_at(start)
    learner.command(direction, 0)
    assert learner.measuring is None


@pytest.mark.parametrize(
    ("answers", "reason"),
    [
        ([(5, INFO_STOPPED_IN_UNDEFINED_POSITION)], "answer"),
        ([(5, INFO_BLOCKING)], "answer"),
        ([(5, INFO_INTERMEDIATE_POSITION_STOP)], "answer"),
        ([(5, INFO_MOVING_UP)], "other way"),
        (
            [(5, INFO_MOVING_DOWN), (6, INFO_MOVING_UP), (7, INFO_MOVING_DOWN)],
            "other way",
        ),
        ([(5, INFO_MOVING_DOWN), (6, INFO_MOVING_UP), (7, INFO_BLOCKING)], "answer"),
        ([(20, INFO_BOTTOM_POSITION_STOP)], "no moving answer"),
        ([(10, INFO_MOVING_DOWN), (20, INFO_BOTTOM_POSITION_STOP)], "unclear"),
        ([(0.2, INFO_MOVING_DOWN), (0.6, INFO_BOTTOM_POSITION_STOP)], "implausible"),
    ],
)
def test_bad_run(answers: list[tuple[float, str]], reason: str) -> None:
    learner = _learner_at(INFO_TOP_POSITION_STOP)
    learner.command(DIRECTION_DOWN, 0)
    for now, status in answers:
        learner.response(status, now)
    assert learner.measuring is None
    assert learner.learned(DIRECTION_DOWN) is None
    assert reason in learner.discarded[-1]["reason"]


def test_interrupted_by_command() -> None:
    learner = _learner_at(INFO_TOP_POSITION_STOP)
    learner.command(DIRECTION_DOWN, 0)
    learner.response(INFO_MOVING_DOWN, 2)
    learner.command(None, 3)
    assert learner.measuring is None
    assert learner.discarded[-1] == {
        "direction": "down",
        "after_seconds": 3,
        "reason": "another command",
    }
    learner.response(INFO_BOTTOM_POSITION_STOP, 20)
    assert learner.learned(DIRECTION_DOWN) is None


# The cover entity.


class Clock:
    """The event loop clock, moved by the tests."""

    def __init__(self, hass: HomeAssistant) -> None:
        self.now = hass.loop.time()


@pytest.fixture
def clock(hass: HomeAssistant, monkeypatch: pytest.MonkeyPatch) -> Clock:
    clock = Clock(hass)
    monkeypatch.setattr(hass.loop, "time", lambda: clock.now)
    return clock


async def _wait(hass: HomeAssistant, clock: Clock, seconds: float) -> None:
    for _ in range(round(seconds * 10)):
        clock.now += 0.1
        await hass.async_block_till_done(wait_background_tasks=True)


def _entry(up: float = 0, down: float = 0, **settings: Any) -> MockConfigEntry:
    cover = cover_options(1, "Living room", features=["up", "down", "stop"])
    cover[CONF_TRAVEL_TIME_UP] = up
    cover[CONF_TRAVEL_TIME_DOWN] = down
    cover.update(settings)
    return elero_entry([cover])


async def _setup(hass: HomeAssistant, entry: MockConfigEntry) -> None:
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done(wait_background_tasks=True)


async def _call(hass: HomeAssistant, service: str) -> None:
    await hass.services.async_call(
        COVER_DOMAIN, service, {ATTR_ENTITY_ID: COVER}, blocking=True
    )
    await hass.async_block_till_done(wait_background_tasks=True)


def _learner(hass: HomeAssistant) -> TravelLearner:
    entity: Any = hass.data["entity_components"][COVER_DOMAIN].get_entity(COVER)
    return entity.travel_learner


def _polls(stick: FakeStick) -> int:
    return sum(1 for frame in stick.commands if frame[2] == COMMAND_INFO)


async def test_learn_without_travel_times(
    hass: HomeAssistant, stick: FakeStick, clock: Clock
) -> None:
    """Without travel times the normal 2 s fast poll measures the run."""
    stick.status[1] = STATUS_TOP
    entry = _entry()
    await _setup(hass, entry)
    await _call(hass, SERVICE_CLOSE_COVER)
    assert _learner(hass).measuring == DIRECTION_DOWN
    await _wait(hass, clock, 15.05)
    stick.status[1] = STATUS_BOTTOM
    await _wait(hass, clock, 3)
    learner = _learner(hass)
    assert learner.measuring is None
    # Fast polls every 2 s: arrival between 14 and 16 s.
    assert learner.learned(DIRECTION_DOWN) == pytest.approx(15, abs=1.1)

    diagnostics = await async_get_config_entry_diagnostics(hass, entry)
    learning = diagnostics["covers"]["1"]["travel_learning"]
    assert learning["learned_down"] == learner.learned(DIRECTION_DOWN)
    assert learning["samples_up"] == []


async def test_end_polls_near_arrival(
    hass: HomeAssistant, stick: FakeStick, clock: Clock
) -> None:
    """With a travel time, polls every 0.5 s from 90 % of it on."""
    stick.status[1] = STATUS_BOTTOM
    await _setup(hass, _entry(up=20, down=20))
    await _call(hass, SERVICE_OPEN_COVER)
    await _wait(hass, clock, 17.9)
    before = _polls(stick)
    await _wait(hass, clock, 2.0)
    # 0.5 s end polls plus the 2 s fast poll.
    assert _polls(stick) - before >= 4
    stick.status[1] = STATUS_TOP
    await _wait(hass, clock, 1)
    learner = _learner(hass)
    assert learner.learned(DIRECTION_UP) == pytest.approx(20, abs=0.4)
    # Polling goes back to normal (a fast poll may still be due).
    await _wait(hass, clock, 3)
    before = _polls(stick)
    await _wait(hass, clock, 10)
    assert _polls(stick) == before


async def test_stop_is_no_run(
    hass: HomeAssistant, stick: FakeStick, clock: Clock
) -> None:
    stick.status[1] = STATUS_TOP
    await _setup(hass, _entry(up=20, down=20))
    await _call(hass, SERVICE_CLOSE_COVER)
    await _wait(hass, clock, 5)
    await _call(hass, SERVICE_STOP_COVER)
    await _wait(hass, clock, 30)
    learner = _learner(hass)
    assert learner.measuring is None
    assert learner.learned(DIRECTION_DOWN) is None
    # The answer to STOP or the command itself ends the run.
    assert learner.discarded[-1]["after_seconds"] == pytest.approx(5, abs=0.2)


def _cover_data(entry: MockConfigEntry) -> dict[str, Any]:
    return next(
        dict(sub.data)
        for sub in entry.subentries.values()
        if sub.subentry_type == "cover"
    )


def _entity(hass: HomeAssistant) -> Any:
    return hass.data["entity_components"][COVER_DOMAIN].get_entity(COVER)


async def _run_down(
    hass: HomeAssistant, stick: FakeStick, clock: Clock, seconds: float
) -> None:
    """Close the cover from the top; it arrives after the seconds."""
    stick.status[1] = STATUS_TOP
    await _call(hass, SERVICE_CLOSE_COVER)
    await _wait(hass, clock, seconds)
    stick.status[1] = STATUS_BOTTOM
    await _wait(hass, clock, 3)


async def test_learned_time_saved_without_reload(
    hass: HomeAssistant, stick: FakeStick, clock: Clock
) -> None:
    stick.status[1] = STATUS_TOP
    entry = _entry(up=20, down=20)
    await _setup(hass, entry)
    entity = _entity(hass)

    await _run_down(hass, stick, clock, 19.05)
    data = _cover_data(entry)
    assert data[CONF_TRAVEL_TIME_DOWN] == pytest.approx(19, abs=0.3)
    assert data[CONF_TRAVEL_SAMPLES_DOWN] == [pytest.approx(19, abs=0.3)]
    assert data[CONF_TRAVEL_TIME_UP] == 20
    # Taken over by the running cover, which was not reloaded.
    await hass.async_block_till_done()
    assert _entity(hass) is entity
    assert entity._travel.travel_time_down == data[CONF_TRAVEL_TIME_DOWN]

    # A change of other settings still reloads.
    sub = next(iter(entry.subentries.values()))
    hass.config_entries.async_update_subentry(
        entry, sub, data={**sub.data, CONF_TRAVEL_LEARNING: False}
    )
    await hass.async_block_till_done(wait_background_tasks=True)
    assert _entity(hass) is not entity
    # The measurements are kept.
    assert (
        list(_learner(hass).samples[DIRECTION_DOWN]) == data[CONF_TRAVEL_SAMPLES_DOWN]
    )


async def test_first_learned_time_enables_position(
    hass: HomeAssistant, stick: FakeStick, clock: Clock
) -> None:
    """A cover without travel times gets them, and position control."""
    stick.status[1] = STATUS_TOP
    entry = _entry()
    await _setup(hass, entry)
    entity = _entity(hass)
    assert entity._travel is None
    assert not (
        hass.states.get(COVER).attributes[ATTR_SUPPORTED_FEATURES]
        & CoverEntityFeature.SET_POSITION
    )

    await _run_down(hass, stick, clock, 15.05)
    await hass.async_block_till_done(wait_background_tasks=True)
    learned = _cover_data(entry)[CONF_TRAVEL_TIME_DOWN]
    assert learned == pytest.approx(15, abs=1.1)
    # Taken over without a reload, which would drop the runs of other covers.
    assert _entity(hass) is entity
    assert entity._travel.travel_time_down == learned
    assert entity._travel.travel_time_up == learned
    state = hass.states.get(COVER)
    assert state.attributes[ATTR_SUPPORTED_FEATURES] & CoverEntityFeature.SET_POSITION
    assert state.attributes[ATTR_CURRENT_POSITION] == 0


async def test_learning_off(
    hass: HomeAssistant, stick: FakeStick, clock: Clock
) -> None:
    stick.status[1] = STATUS_TOP
    entry = _entry(up=20, down=20, **{CONF_TRAVEL_LEARNING: False})
    await _setup(hass, entry)
    before = _cover_data(entry)
    await _run_down(hass, stick, clock, 19.05)
    # Measured for the diagnostics, but nothing is saved.
    assert _learner(hass).learned(DIRECTION_DOWN) == pytest.approx(19, abs=0.3)
    assert _cover_data(entry) == before


async def test_small_change_keeps_time(
    hass: HomeAssistant, stick: FakeStick, clock: Clock
) -> None:
    stick.status[1] = STATUS_TOP
    entry = _entry(up=20, down=19, **{CONF_TRAVEL_SAMPLES_DOWN: [19.0, 19.1]})
    await _setup(hass, entry)
    assert list(_learner(hass).samples[DIRECTION_DOWN]) == [19.0, 19.1]
    await _run_down(hass, stick, clock, 19.05)
    data = _cover_data(entry)
    assert data[CONF_TRAVEL_TIME_DOWN] == 19
    assert len(data[CONF_TRAVEL_SAMPLES_DOWN]) == 3


async def test_first_learned_time_keeps_other_runs(
    hass: HomeAssistant, stick: FakeStick, clock: Clock
) -> None:
    """A cover learning its first travel time does not drop another's run."""
    first = cover_options(1, "Living room", features=["up", "down", "stop"])
    second = cover_options(2, "Kitchen", features=["up", "down", "stop"])
    second[CONF_TRAVEL_TIME_UP] = second[CONF_TRAVEL_TIME_DOWN] = 30
    entry = elero_entry([first, second])
    stick.status[1] = stick.status[2] = STATUS_TOP
    await _setup(hass, entry)
    components = hass.data["entity_components"][COVER_DOMAIN]
    for entity_id in ("cover.kitchen", COVER):
        await hass.services.async_call(
            COVER_DOMAIN,
            SERVICE_CLOSE_COVER,
            {ATTR_ENTITY_ID: entity_id},
            blocking=True,
        )
    await _wait(hass, clock, 15.05)
    stick.status[1] = STATUS_BOTTOM
    await _wait(hass, clock, 3)
    assert components.get_entity(COVER).travel_learner.learned(DIRECTION_DOWN)
    await _wait(hass, clock, 9)
    stick.status[2] = STATUS_BOTTOM
    await _wait(hass, clock, 3)
    learned = components.get_entity("cover.kitchen").travel_learner.learned(
        DIRECTION_DOWN
    )
    assert learned == pytest.approx(27, abs=1.1)
