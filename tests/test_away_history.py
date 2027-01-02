"""Nights away, read from the recorder by a running integration."""
from __future__ import annotations

import datetime as dt
import time

import pytest
from freezegun.api import FrozenDateTimeFactory

from homeassistant.core import HomeAssistant, SupportsResponse
from homeassistant.util import dt as dt_util
from homeassistant.util.unit_system import US_CUSTOMARY_SYSTEM
from pytest_homeassistant_custom_component.common import MockConfigEntry, async_mock_service
from pytest_homeassistant_custom_component.components.recorder.common import async_wait_recording_done

from custom_components.sleep_climate.const import DOMAIN
from custom_components.sleep_climate.engine import program

from .test_ai_program import answer
from .test_init import BED, START, fake_bed, mock_oura

PST = dt.timezone(dt.timedelta(hours=-8))
WHO = "person.alex"
TRIP = frozenset({"2026-11-14", "2026-11-15", "2026-11-16", "2026-11-17"})


@pytest.fixture(autouse=True)
def auto_enable_custom_integrations(recorder_mock, enable_custom_integrations):
    """The recorder has to be there before Home Assistant is (so it can't come after the other fixtures)."""
    yield


def at(day: int, hour: int) -> dt.datetime:
    return dt.datetime(2026, 11, day, hour, 0, tzinfo=PST)


async def start(hass: HomeAssistant, freezer: FrozenDateTimeFactory, aioclient_mock, **options) -> MockConfigEntry:
    """A trip from Friday noon to Tuesday noon, then the evening of START, with Sleep Climate set up."""
    await hass.config.async_set_time_zone("America/Los_Angeles")
    hass.config.units = US_CUSTOMARY_SYSTEM
    for when, state in ((at(1, 12), "home"), (at(13, 12), "not_home"), (at(15, 20), "Cabin"), (at(17, 12), "home")):
        freezer.move_to(when)
        hass.states.async_set(WHO, state)
        await async_wait_recording_done(hass)
    freezer.move_to(START.replace(tzinfo=PST))
    mock_oura(aioclient_mock, START.date())
    fake_bed(hass)
    e = MockConfigEntry(
        domain=DOMAIN, title="Alex", unique_id="oura-user-1",
        data={"auth_implementation": DOMAIN, "token": {"access_token": "a", "refresh_token": "r",
                                                         "expires_at": time.time() + 10 ** 7, "type": "Bearer"}},
        options={"climate_entity": BED, "program": program.preset("warm_air", "°F"), "hvac_mode": "heat",
                 "mornings": {"weekday": {"type": "fixed", "time": "06:40"}, "weekend": {"type": "fixed", "time": "08:00"}},
                 "length": 480, "fan_min": 20, "fan_max": 50, **options})
    e.add_to_hass(hass)
    assert await hass.config_entries.async_setup(e.entry_id)
    await hass.async_block_till_done(wait_background_tasks=True)
    return e


@pytest.mark.usefixtures("setup_credentials")
async def test_picked_in_the_settings(hass: HomeAssistant, freezer, aioclient_mock) -> None:
    """Every night counts until something is picked; then the trip of the last days is known at once."""
    e = await start(hass, freezer, aioclient_mock)
    c = e.runtime_data.coordinator
    assert c.away_days == frozenset() and "away" not in c.data["facts"]

    async def pick(value: dict) -> dict:
        result = await hass.config_entries.options.async_init(e.entry_id)
        result = await hass.config_entries.options.async_configure(result["flow_id"], {"next_step_id": "away"})
        assert result["step_id"] == "away"
        result = await hass.config_entries.options.async_configure(result["flow_id"], value)
        await hass.async_block_till_done(wait_background_tasks=True)
        return result

    hass.states.async_set("binary_sensor.hall", "off", {"device_class": "motion"})
    assert (await pick({"away_entity": "binary_sensor.hall"}))["errors"] == {"away_entity": "away_kind"}
    result = await pick({"away_entity": WHO})
    assert result["type"] == "menu" and result["description_placeholders"]["saved"] == "✓ Nights away saved."
    c = e.runtime_data.coordinator
    assert e.options["away_entity"] == WHO and c.away_days == TRIP
    assert c.data["facts"]["away"] == {"nights": 4, "last": False}
    # The run has it too, for the line behind "Why".
    assert e.runtime_data.runner.preview(dt_util.now())["away"] == {"nights": 4, "last": False}
    # Left empty again: every night counts.
    await pick({})
    assert "away_entity" not in e.options and e.runtime_data.coordinator.away_days == frozenset()


@pytest.mark.usefixtures("setup_credentials")
async def test_told_nights_are_kept(hass: HomeAssistant, freezer, aioclient_mock) -> None:
    """Each night is asked for once; what the recorder has forgotten since stays known."""
    from unittest.mock import patch

    e = await start(hass, freezer, aioclient_mock, away_entity=WHO)
    c = e.runtime_data.coordinator
    assert c.away_days == TRIP and len(c._away) == 10
    asked = "homeassistant.components.recorder.history.state_changes_during_period"
    with patch(asked, return_value={}) as ask:
        await c.async_refresh()
        assert not ask.called
        # Oura revised a night (it ends later now): only then the recorder is asked. With nothing found it stays as it was.
        c._away["2026-11-16"]["end"] = "earlier"
        await c.async_refresh()
        assert ask.call_count == 1 and c.away_days == TRIP
        # Another entity: all of the last days are.
        hass.config_entries.async_update_entry(e, options={**e.options, "away_entity": "input_boolean.trip"})
        await c.async_refresh()
        assert ask.call_args.args[3] == "input_boolean.trip" and c.away_days == TRIP
    with patch(asked, side_effect=RuntimeError("database is locked")):  # the night's plan doesn't depend on it
        c._away.pop("2026-11-18")
        await c.async_refresh()
        assert c.last_update_success and "2026-11-18" not in c._away
    # A helper made just now: the nights before it stay as they were, the ones from now on are told by it.
    hass.states.async_set("input_boolean.trip", "on")
    await async_wait_recording_done(hass)
    freezer.move_to(at(19, 12))
    aioclient_mock.clear_requests()
    mock_oura(aioclient_mock, dt.date(2026, 11, 19))
    await c.async_refresh()
    assert c.away_days == TRIP | {"2026-11-19"} and c._away["2026-11-16"]["by"] == "input_boolean.trip"


@pytest.mark.usefixtures("setup_credentials")
async def test_a_bed_sensor(hass: HomeAssistant, freezer, aioclient_mock) -> None:
    """On while somebody is in bed: a night with it off was away, and by day it says nothing. Until the sensor is there
    (after a restart) nothing is read."""
    sensor = "binary_sensor.bed"
    await hass.config.async_set_time_zone("America/Los_Angeles")
    for when, state in ((at(16, 22), "on"), (at(17, 7), "off")):  # the night to the 17th in bed, the next one not
        freezer.move_to(when)
        hass.states.async_set(sensor, state, {"device_class": "occupancy"})
        await async_wait_recording_done(hass)
    e = await start(hass, freezer, aioclient_mock)
    hass.states.async_remove(sensor)
    await async_wait_recording_done(hass)
    hass.config_entries.async_update_entry(e, options={**e.options, "away_entity": sensor})
    c = e.runtime_data.coordinator
    await c.async_refresh()
    assert c.away_days == frozenset() and not c._away
    hass.states.async_set(sensor, "off", {"device_class": "occupancy"})
    await c.async_refresh()
    assert c.away_days == {"2026-11-18"} and c._away["2026-11-17"]["away"] is False and not c.away_now()


@pytest.mark.usefixtures("setup_credentials")
async def test_no_ai_night_is_designed_while_away(hass: HomeAssistant, freezer, aioclient_mock) -> None:
    ai = async_mock_service(hass, "ai_task", "generate_data", response={"data": answer()},
                            supports_response=SupportsResponse.ONLY)
    e = await start(hass, freezer, aioclient_mock, away_entity=WHO, ai_program=True, ai_task_entity="ai_task.writer")
    c = e.runtime_data.coordinator
    assert len(ai) == 1 and "4 recent nights in another bed are not listed" in ai[0].data["instructions"]
    assert "2026-11-15" not in ai[0].data["instructions"]
    # Away again, and a night of that in: nothing is sent, until they are home (or start the program).
    freezer.move_to(at(18, 23))
    hass.states.async_set(WHO, "not_home")
    await async_wait_recording_done(hass)
    freezer.move_to(at(19, 12))
    aioclient_mock.clear_requests()
    mock_oura(aioclient_mock, dt.date(2026, 11, 19))
    await c.async_refresh()
    await hass.async_block_till_done(wait_background_tasks=True)
    assert "2026-11-19" in c.away_days and len(ai) == 1 and c.data["facts"]["away"]["last"]
    freezer.move_to(at(19, 18))
    hass.states.async_set(WHO, "home")
    await c.async_refresh()
    await hass.async_block_till_done(wait_background_tasks=True)
    assert len(ai) == 2 and "Last night was one: only how their body did" in ai[1].data["instructions"]
    await c.async_refresh()
    await hass.async_block_till_done(wait_background_tasks=True)
    assert len(ai) == 2
