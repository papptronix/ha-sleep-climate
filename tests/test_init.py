"""Sign-in and setup, and a whole night on a fake bed, inside a real Home Assistant (test harness)."""
from __future__ import annotations

import datetime as dt
import time

import pytest
from freezegun.api import FrozenDateTimeFactory

from homeassistant.config_entries import SOURCE_USER
from homeassistant.core import HomeAssistant
from homeassistant.util import dt as dt_util
from homeassistant.helpers import config_entry_oauth2_flow, entity_registry as er
from homeassistant.setup import async_setup_component
from homeassistant.util.unit_system import US_CUSTOMARY_SYSTEM
from pytest_homeassistant_custom_component.common import (
    MockConfigEntry,
    async_fire_time_changed,
    async_mock_service,
)
from pytest_homeassistant_custom_component.test_util.aiohttp import AiohttpClientMocker

from custom_components.sleep_climate.const import DOMAIN, OAUTH2_AUTHORIZE, OAUTH2_TOKEN, OURA_API
from custom_components.sleep_climate.engine import program

from .conftest import oura_history

BED = "climate.bed"
BIORHYTHM = {
    "warmup": {"temp": 104, "fan": 35, "minutes": 5},
    "ease": {"temp": 91, "fan": 35, "minutes": 45},
    "early": {"temp": 91, "fan": 35, "minutes": 195},
    "late": {"temp": 84, "fan": 35},
    "prewake": {"temp": 84, "fan": 35, "minutes": 30},
    "wake": {"temp": 104, "fan": 50, "minutes": 10},
}
START = dt.datetime(2026, 11, 18, 22, 0)  # Wednesday 10 PM (local)


def mock_oura(aioclient_mock: AiohttpClientMocker, today: dt.date) -> None:
    aioclient_mock.get(OURA_API + "sleep", json={"data": oura_history(today), "next_token": None})
    aioclient_mock.get(OURA_API + "daily_readiness", json={"data": [], "next_token": None})
    aioclient_mock.get(OURA_API + "personal_info", json={"id": "oura-user-1"})


def fake_bed(hass: HomeAssistant, state: str = "off") -> None:
    hass.states.async_set(BED, state, {
        "hvac_modes": ["off", "heat"], "preset_modes": ["Turbo"], "supported_features": 25,
        "fan_modes": [f"{p}%" for p in range(5, 101, 5)],
        "min_temp": 66, "max_temp": 109, "temperature": 80,
    })


@pytest.mark.usefixtures("current_request_with_host", "setup_credentials")
async def test_set_up_with_the_recommended_program(hass: HomeAssistant, hass_client_no_auth,
                                                   aioclient_mock: AiohttpClientMocker) -> None:
    """No program of your own: the recommended one (from the studies) and done, one page fewer."""
    await hass.config.async_set_time_zone("America/Los_Angeles")
    hass.config.units = US_CUSTOMARY_SYSTEM
    hass.states.async_set(BED, "off", {"hvac_modes": ["off", "heat", "cool"], "min_temp": 55, "max_temp": 115})
    result = await hass.config_entries.flow.async_init(DOMAIN, context={"source": SOURCE_USER})
    state = config_entry_oauth2_flow._encode_jwt(
        hass, {"flow_id": result["flow_id"], "redirect_uri": "https://example.com/auth/external/callback"})
    client = await hass_client_no_auth()
    await client.get(f"/auth/external/callback?code=abcd&state={state}")
    aioclient_mock.post(OAUTH2_TOKEN, json={"refresh_token": "r", "access_token": "a", "type": "Bearer",
                                            "expires_in": 86400})
    mock_oura(aioclient_mock, dt.date.today())
    result = await hass.config_entries.flow.async_configure(result["flow_id"])
    schema = {str(k): k for k in result["data_schema"].schema}
    assert schema["source"].default() == "recommended"
    result = await hass.config_entries.flow.async_configure(result["flow_id"], {
        "name": "Sam", "climate_entity": BED, "source": "recommended",
        "weekday_rule": "usual", "weekday_earliest": "06:00:00", "weekday_latest": "06:45:00",
        "weekend_rule": "usual", "weekend_earliest": "07:00:00", "weekend_latest": "08:00:00",
    })
    assert result["type"] == "create_entry"
    o = result["result"].options
    # A bed without a fan that can cool: the cooled pad program
    assert o["preset"] == "cool_pad" and o["program_source"] == "recommended"
    assert [s["temp"] for s in o["program"]] == [s["temp"] for s in program.preset("cool_pad", "°F")]
    await hass.async_block_till_done()


@pytest.mark.usefixtures("current_request_with_host", "setup_credentials")
async def test_sign_in_and_set_up(hass: HomeAssistant, hass_client_no_auth, aioclient_mock: AiohttpClientMocker) -> None:
    await hass.config.async_set_time_zone("America/Los_Angeles")
    hass.config.units = US_CUSTOMARY_SYSTEM
    fake_bed(hass)
    result = await hass.config_entries.flow.async_init(DOMAIN, context={"source": SOURCE_USER})
    state = config_entry_oauth2_flow._encode_jwt(
        hass, {"flow_id": result["flow_id"], "redirect_uri": "https://example.com/auth/external/callback"})
    assert result["url"].startswith(OAUTH2_AUTHORIZE)
    assert "scope=personal+daily" in result["url"]
    client = await hass_client_no_auth()
    resp = await client.get(f"/auth/external/callback?code=abcd&state={state}")
    assert resp.status == 200
    aioclient_mock.post(OAUTH2_TOKEN, json={"refresh_token": "r", "access_token": "a", "type": "Bearer",
                                            "expires_in": 86400})
    mock_oura(aioclient_mock, dt.date.today())
    result = await hass.config_entries.flow.async_configure(result["flow_id"])
    assert result["type"] == "form" and result["step_id"] == "bed"
    result = await hass.config_entries.flow.async_configure(result["flow_id"], {
        "name": "Alex", "climate_entity": BED, "source": "mine",
        "weekday_rule": "best", "weekday_earliest": "06:00:00", "weekday_latest": "06:45:00",
        "weekend_rule": "sleep_target", "weekend_earliest": "07:00:00", "weekend_latest": "08:00:00",
    })
    # The sleeper's own program, unchanged (their usual biorhythm), starting from the recommended one.
    assert result["type"] == "form" and result["step_id"] == "program"
    result = await hass.config_entries.flow.async_configure(result["flow_id"], BIORHYTHM)
    assert result["type"] == "create_entry" and result["title"] == "Alex"
    entry = result["result"]
    assert [(s["temp"], s["fan"], s["minutes"]) for s in entry.options["program"]] == [
        (104, 35, 5), (91, 35, 45), (91, 35, 195), (84, 35, None), (84, 35, 30), (104, 50, 10)]
    assert entry.options["program"][2]["label"] == "Deep-sleep hours"
    assert entry.unique_id == "oura-user-1"
    assert entry.options["mornings"]["weekday"] == {"type": "best", "earliest": "06:00", "latest": "06:45"}
    assert entry.options["hvac_mode"] == "heat"
    await hass.async_block_till_done()
    plan = hass.states.get("sensor.sleep_climate_alex_tonight_s_plan")
    assert plan is not None and plan.state != "unavailable"


@pytest.fixture
async def entry(hass: HomeAssistant, setup_credentials, aioclient_mock, freezer: FrozenDateTimeFactory):
    await hass.config.async_set_time_zone("America/Los_Angeles")
    hass.config.units = US_CUSTOMARY_SYSTEM
    freezer.move_to(START.replace(tzinfo=dt.timezone(dt.timedelta(hours=-8))))
    mock_oura(aioclient_mock, START.date())
    fake_bed(hass)
    e = MockConfigEntry(
        domain=DOMAIN, title="Alex", unique_id="oura-user-1",
        data={"auth_implementation": DOMAIN, "token": {"access_token": "a", "refresh_token": "r",
                                                         "expires_at": time.time() + 10 ** 7, "type": "Bearer"}},
        options={"climate_entity": BED, "program": program.preset("warm_air", "°F"), "hvac_mode": "heat",
                 "mornings": {"weekday": {"type": "fixed", "time": "06:40"},
                              "weekend": {"type": "fixed", "time": "08:00"}},
                 "length": 480, "fan_min": 20, "fan_max": 50},
    )
    e.add_to_hass(hass)
    assert await hass.config_entries.async_setup(e.entry_id)
    await hass.async_block_till_done()
    return e


def switch_id(hass: HomeAssistant) -> str:
    return er.async_get(hass).async_get_entity_id("switch", DOMAIN, "oura-user-1_night_program")


async def test_whole_night(hass: HomeAssistant, entry, freezer: FrozenDateTimeFactory) -> None:
    temps = async_mock_service(hass, "climate", "set_temperature")
    modes = async_mock_service(hass, "climate", "set_hvac_mode")
    fans = async_mock_service(hass, "climate", "set_fan_mode")
    events = []
    hass.bus.async_listen("sleep_climate_started", events.append)

    await hass.services.async_call("switch", "turn_on", {"entity_id": switch_id(hass)}, blocking=True)
    await hass.async_block_till_done()
    assert hass.states.get(switch_id(hass)).state == "on"
    assert events and events[0].data["end"].startswith("2026-11-19T06:40")
    assert temps[-1].data["temperature"] == 100 and fans[-1].data["fan_mode"] == "50%"
    assert modes[-1].data["hvac_mode"] == "heat"
    assert hass.states.get("sensor.sleep_climate_alex_phase").state == "warmup"
    assert hass.states.get("sensor.sleep_climate_alex_program_ends").state.startswith("2026-11-19T14:40")  # UTC

    for expect in (90, 80, 80, 83, 100):  # ease, early, late, prewake, wake
        sched = hass.states.get("sensor.sleep_climate_alex_phase").attributes["step_ends"]
        freezer.move_to(dt.datetime.fromisoformat(sched) + dt.timedelta(seconds=1))
        async_fire_time_changed(hass)
        await hass.async_block_till_done()
        assert temps[-1].data["temperature"] == expect

    freezer.move_to(dt.datetime(2026, 11, 19, 6, 41, tzinfo=dt.timezone(dt.timedelta(hours=-8))))
    async_fire_time_changed(hass)
    await hass.async_block_till_done()
    assert hass.states.get(switch_id(hass)).state == "off"
    assert hass.states.get("sensor.sleep_climate_alex_phase").state == "off"


async def test_switched_off_by_hand(hass: HomeAssistant, entry, freezer: FrozenDateTimeFactory) -> None:
    async_mock_service(hass, "climate", "set_temperature")
    async_mock_service(hass, "climate", "set_fan_mode")
    modes = async_mock_service(hass, "climate", "set_hvac_mode")
    await hass.services.async_call("switch", "turn_on", {"entity_id": switch_id(hass)}, blocking=True)
    await hass.async_block_till_done()
    fake_bed(hass, "heat")
    freezer.tick(dt.timedelta(minutes=20))
    async_fire_time_changed(hass)
    await hass.async_block_till_done()
    fake_bed(hass, "off")  # the remote
    await hass.async_block_till_done()
    assert hass.states.get(switch_id(hass)).state == "on"  # not yet: could be a Bluetooth blip
    freezer.tick(dt.timedelta(seconds=31))
    async_fire_time_changed(hass)
    await hass.async_block_till_done()
    assert hass.states.get(switch_id(hass)).state == "off"
    assert not [c for c in modes if c.data["hvac_mode"] == "off"]  # already off: not sent again


async def test_carries_on_after_reload(hass: HomeAssistant, entry, freezer: FrozenDateTimeFactory) -> None:
    temps = async_mock_service(hass, "climate", "set_temperature")
    async_mock_service(hass, "climate", "set_hvac_mode")
    async_mock_service(hass, "climate", "set_fan_mode")
    await hass.services.async_call("switch", "turn_on", {"entity_id": switch_id(hass)}, blocking=True)
    await hass.async_block_till_done()
    fake_bed(hass, "heat")
    freezer.tick(dt.timedelta(hours=2))
    async_fire_time_changed(hass)
    await hass.async_block_till_done()
    assert await hass.config_entries.async_reload(entry.entry_id)
    await hass.async_block_till_done()
    assert hass.states.get(switch_id(hass)).state == "on"
    assert hass.states.get("sensor.sleep_climate_alex_phase").state == "early"
    assert temps[-1].data["temperature"] == 80


async def test_switch_off_turns_bed_off(hass: HomeAssistant, entry, freezer: FrozenDateTimeFactory) -> None:
    async_mock_service(hass, "climate", "set_temperature")
    async_mock_service(hass, "climate", "set_fan_mode")
    modes = async_mock_service(hass, "climate", "set_hvac_mode")
    await hass.services.async_call("switch", "turn_on", {"entity_id": switch_id(hass)}, blocking=True)
    fake_bed(hass, "heat")
    freezer.tick(dt.timedelta(seconds=5))
    await hass.services.async_call("switch", "turn_off", {"entity_id": switch_id(hass)}, blocking=True)
    await hass.async_block_till_done()
    assert modes[-1].data["hvac_mode"] == "off"
    assert hass.states.get(switch_id(hass)).state == "off"


async def test_settings_menu(hass: HomeAssistant, entry) -> None:
    result = await hass.config_entries.options.async_init(entry.entry_id)
    assert result["type"] == "menu" and result["menu_options"] == ["program", "goal", "mornings", "limits", "away",
                                                                    "summary"]
    result = await hass.config_entries.options.async_configure(result["flow_id"], {"next_step_id": "program"})
    assert result["step_id"] == "program" and [str(k) for k in result["data_schema"].schema] == ["source"]
    result = await hass.config_entries.options.async_configure(result["flow_id"], {"source": "mine"})
    assert result["step_id"] == "biorhythm"
    assert [str(k) for k in result["data_schema"].schema] == list(program.PHASES)
    result = await hass.config_entries.options.async_configure(result["flow_id"], BIORHYTHM)
    # Saved at once, and back to the menu (HA's dialogs have no Back button)
    assert result["type"] == "menu" and result["description_placeholders"]["saved"] == "✓ Your biorhythm saved."
    await hass.async_block_till_done()
    assert entry.options["program"][1]["temp"] == 91
    assert entry.options["mornings"]["weekday"] == {"type": "fixed", "time": "06:40"}  # untouched

    result = await hass.config_entries.options.async_init(entry.entry_id)
    result = await hass.config_entries.options.async_configure(result["flow_id"], {"next_step_id": "mornings"})
    result = await hass.config_entries.options.async_configure(result["flow_id"], {
        "weekday_rule": "best", "weekday_earliest": "07:00:00", "weekday_latest": "06:00:00",
        "weekend_rule": "usual", "weekend_earliest": "07:00:00", "weekend_latest": "09:00:00"})
    assert result["errors"] == {"weekday_latest": "window"}


async def test_no_fan_bed_program_form(hass: HomeAssistant, entry) -> None:
    hass.states.async_set(BED, "off", {"hvac_modes": ["off", "auto"], "min_temp": 55, "max_temp": 115})
    hass.config_entries.async_update_entry(entry, options={**entry.options, "program": program.preset("cool_pad", "°F")})
    await hass.async_block_till_done()
    result = await hass.config_entries.options.async_init(entry.entry_id)
    result = await hass.config_entries.options.async_configure(result["flow_id"], {"next_step_id": "program"})
    result = await hass.config_entries.options.async_configure(result["flow_id"], {"source": "mine"})
    early = result["data_schema"].schema["early"].schema.schema
    assert [str(k) for k in early] == ["temp", "minutes"]
    no_fan = {k: {f: x for f, x in v.items() if f != "fan"} for k, v in BIORHYTHM.items()}
    result = await hass.config_entries.options.async_configure(result["flow_id"], no_fan)
    assert result["type"] == "menu"
    await hass.async_block_till_done()
    assert all(s["fan"] is None for s in entry.options["program"])


async def test_controls(hass: HomeAssistant, entry, freezer: FrozenDateTimeFactory) -> None:
    temps = async_mock_service(hass, "climate", "set_temperature")
    modes = async_mock_service(hass, "climate", "set_hvac_mode")
    fans = async_mock_service(hass, "climate", "set_fan_mode")
    presets = async_mock_service(hass, "climate", "set_preset_mode")
    sw = switch_id(hass)
    # Without a program: a plain remote.
    await hass.services.async_call(DOMAIN, "adjust", {"entity_id": sw, "temperature": 120, "fan": 33}, blocking=True)
    assert temps[-1].data["temperature"] == 109  # the device's maximum
    assert fans[-1].data["fan_mode"] == "35%"  # the nearest speed it has
    await hass.services.async_call(DOMAIN, "adjust", {"entity_id": sw, "preset_mode": "Turbo"}, blocking=True)
    assert presets[-1].data["preset_mode"] == "Turbo"

    await hass.services.async_call("switch", "turn_on", {"entity_id": sw}, blocking=True)
    await hass.async_block_till_done()
    fake_bed(hass, "heat")
    freezer.tick(dt.timedelta(minutes=60))  # in the deep-sleep hours (80°)
    async_fire_time_changed(hass)
    await hass.async_block_till_done()
    await hass.services.async_call(DOMAIN, "adjust", {"entity_id": sw, "temperature": 86}, blocking=True)
    assert temps[-1].data["temperature"] == 86
    await hass.services.async_call(DOMAIN, "back_to_plan", {"entity_id": sw}, blocking=True)
    assert temps[-1].data["temperature"] == 80 and fans[-1].data["fan_mode"] == "35%"
    assert hass.states.get(sw).state == "on"
    # Off from the controls ends the program.
    await hass.services.async_call(DOMAIN, "adjust", {"entity_id": sw, "hvac_mode": "off"}, blocking=True)
    await hass.async_block_till_done()
    assert modes[-1].data["hvac_mode"] == "off"
    assert hass.states.get(sw).state == "off"


async def test_hold(hass: HomeAssistant, entry, freezer: FrozenDateTimeFactory) -> None:
    """Hold keeps the bed as it is through the next steps; Back to plan ends the hold and sets the planned step."""
    temps = async_mock_service(hass, "climate", "set_temperature")
    async_mock_service(hass, "climate", "set_hvac_mode")
    async_mock_service(hass, "climate", "set_fan_mode")
    sw = switch_id(hass)
    await hass.services.async_call("switch", "turn_on", {"entity_id": sw}, blocking=True)
    await hass.async_block_till_done()
    fake_bed(hass, "heat")
    freezer.tick(dt.timedelta(minutes=60))  # in the deep-sleep hours (80°)
    async_fire_time_changed(hass)
    await hass.async_block_till_done()
    await hass.services.async_call(DOMAIN, "adjust", {"entity_id": sw, "temperature": 86}, blocking=True)
    await hass.services.async_call(DOMAIN, "hold", {"entity_id": sw}, blocking=True)
    await hass.async_block_till_done()
    assert hass.states.get(sw).attributes["hold"] is True
    runner = entry.runtime_data.runner
    i = runner.run["index"]
    nxt = runner.run["schedule"][i + 1]
    sent = len(temps)
    freezer.move_to(dt_util.parse_datetime(nxt["start"]) + dt.timedelta(seconds=5))
    async_fire_time_changed(hass)
    await hass.async_block_till_done()
    assert runner.run["index"] == i + 1  # the next step began
    assert len(temps) == sent  # but left the bed as it was
    await hass.services.async_call(DOMAIN, "back_to_plan", {"entity_id": sw}, blocking=True)
    await hass.async_block_till_done()
    assert temps[-1].data["temperature"] == nxt["temp"]
    assert hass.states.get(sw).attributes["hold"] is False
    # Released without Back to plan: the next step follows the program again.
    await hass.services.async_call(DOMAIN, "hold", {"entity_id": sw}, blocking=True)
    await hass.services.async_call(DOMAIN, "hold", {"entity_id": sw, "hold": False}, blocking=True)
    await hass.async_block_till_done()
    assert hass.states.get(sw).attributes["hold"] is False


async def test_runs_for_without_a_program(hass: HomeAssistant, entry, freezer: FrozenDateTimeFactory) -> None:
    """Outside a program the bed runs as long as picked ("Runs for"): remembered while it's off, applied at the next
    start from the controls, and switched off at the end."""
    modes = async_mock_service(hass, "climate", "set_hvac_mode")
    sw = switch_id(hass)
    await hass.services.async_call(DOMAIN, "run_for", {"entity_id": sw, "length": 60}, blocking=True)
    await hass.async_block_till_done()
    attrs = hass.states.get(sw).attributes
    assert attrs["run_length"] == 60 and attrs["turns_off_at"] is None  # off: only remembered
    await hass.services.async_call(DOMAIN, "adjust", {"entity_id": sw, "hvac_mode": "heat"}, blocking=True)
    fake_bed(hass, "heat")
    await hass.async_block_till_done()
    ends = dt_util.parse_datetime(hass.states.get(sw).attributes["turns_off_at"])
    assert ends == dt_util.now() + dt.timedelta(minutes=60)
    freezer.tick(dt.timedelta(minutes=59))
    async_fire_time_changed(hass)
    await hass.async_block_till_done()
    assert modes[-1].data["hvac_mode"] == "heat"
    freezer.tick(dt.timedelta(minutes=1, seconds=1))
    async_fire_time_changed(hass)
    await hass.async_block_till_done()
    assert modes[-1].data["hvac_mode"] == "off"
    attrs = hass.states.get(sw).attributes
    assert attrs["turns_off_at"] is None and attrs["run_length"] == 60  # still remembered
    assert hass.states.get(sw).state == "off"  # no program involved


async def test_runs_for_until_wake_and_changes(hass: HomeAssistant, entry, freezer: FrozenDateTimeFactory) -> None:
    """Picked while it runs: from now. Until wake-up = the morning's wake-up. Switched off another way: over."""
    modes = async_mock_service(hass, "climate", "set_hvac_mode")
    sw = switch_id(hass)
    fake_bed(hass, "heat")  # on from its own remote: the bed's own timer until something is picked
    await hass.async_block_till_done()
    assert hass.states.get(sw).attributes["turns_off_at"] is None
    await hass.services.async_call(DOMAIN, "run_for", {"entity_id": sw, "length": "wake"}, blocking=True)
    await hass.async_block_till_done()
    ends = dt_util.parse_datetime(hass.states.get(sw).attributes["turns_off_at"])
    assert dt_util.as_local(ends).strftime("%H:%M") == "06:40"  # Wednesday night: Thursday's weekday wake-up
    await hass.services.async_call(DOMAIN, "run_for", {"entity_id": sw, "length": "120"}, blocking=True)
    await hass.async_block_till_done()
    assert dt_util.parse_datetime(hass.states.get(sw).attributes["turns_off_at"]) == dt_util.now() + dt.timedelta(hours=2)
    # Switched off at its remote: the run is over after the grace (not a Bluetooth blip), nothing sent later.
    fake_bed(hass, "off")
    await hass.async_block_till_done()
    freezer.tick(dt.timedelta(seconds=31))
    async_fire_time_changed(hass)
    await hass.async_block_till_done()
    assert hass.states.get(sw).attributes["turns_off_at"] is None
    freezer.tick(dt.timedelta(hours=3))
    async_fire_time_changed(hass)
    await hass.async_block_till_done()
    assert not modes  # never switched it (back) on or off
    # A length out of range is refused.
    with pytest.raises(Exception):
        await hass.services.async_call(DOMAIN, "run_for", {"entity_id": sw, "length": 2000}, blocking=True)


async def test_runs_for_carries_on_and_gives_way_to_a_program(hass: HomeAssistant, entry,
                                                             freezer: FrozenDateTimeFactory) -> None:
    async_mock_service(hass, "climate", "set_temperature")
    async_mock_service(hass, "climate", "set_fan_mode")
    modes = async_mock_service(hass, "climate", "set_hvac_mode")
    sw = switch_id(hass)
    fake_bed(hass, "heat")
    await hass.services.async_call(DOMAIN, "run_for", {"entity_id": sw, "length": 30}, blocking=True)
    await hass.async_block_till_done()
    ends = hass.states.get(sw).attributes["turns_off_at"]
    assert await hass.config_entries.async_reload(entry.entry_id)
    await hass.async_block_till_done()
    assert hass.states.get(sw).attributes["turns_off_at"] == ends  # after a restart: the same end
    # A night program started: it decides; the run's end doesn't switch the bed off.
    await hass.services.async_call("switch", "turn_on", {"entity_id": sw}, blocking=True)
    await hass.async_block_till_done()
    assert hass.states.get(sw).attributes["turns_off_at"] is None
    await hass.services.async_call(DOMAIN, "run_for", {"entity_id": sw, "length": 60}, blocking=True)  # ignored
    freezer.tick(dt.timedelta(minutes=31))
    async_fire_time_changed(hass)
    await hass.async_block_till_done()
    assert hass.states.get(sw).state == "on"
    assert not [c for c in modes if c.data["hvac_mode"] == "off"]
    assert hass.states.get(sw).attributes["run_length"] == 30


async def test_runs_for_ended_during_a_restart(hass: HomeAssistant, entry, freezer: FrozenDateTimeFactory) -> None:
    modes = async_mock_service(hass, "climate", "set_hvac_mode")
    sw = switch_id(hass)
    fake_bed(hass, "heat")
    await hass.services.async_call(DOMAIN, "run_for", {"entity_id": sw, "length": 30}, blocking=True)
    await hass.async_block_till_done()
    assert await hass.config_entries.async_unload(entry.entry_id)
    await hass.async_block_till_done()
    freezer.tick(dt.timedelta(minutes=35))  # down past its end
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    assert modes[-1].data["hvac_mode"] == "off"
    assert hass.states.get(sw).attributes["turns_off_at"] is None


async def test_bedjet_timer_set_for_a_run(hass: HomeAssistant) -> None:
    """A BedJet's own timer is set to the run's length once it reports on."""
    from homeassistant.helpers import device_registry as dr
    from custom_components.sleep_climate.devices import BedJetBed

    bj = MockConfigEntry(domain="bedjet")
    bj.add_to_hass(hass)
    dev = dr.async_get(hass).async_get_or_create(config_entry_id=bj.entry_id, identifiers={("bedjet", "aa:bb")})
    reg = er.async_get(hass)
    reg.async_get_or_create("climate", "bedjet", "aa:bb", suggested_object_id="side", device_id=dev.id, config_entry=bj)
    reg.async_get_or_create("number", "bedjet", "aa:bb_runtime_remaining", device_id=dev.id, config_entry=bj,
                            suggested_object_id="side_runtime_remaining")
    hass.states.async_set("climate.side", "heat", {})
    hass.states.async_set("number.side_runtime_remaining", "30", {"min": 0, "max": 720})
    sets = async_mock_service(hass, "number", "set_value")
    bed = BedJetBed(hass, "climate.side")
    assert bed.timer_entity() == "number.side_runtime_remaining"
    await bed.async_run_for(120)
    assert [c.data["value"] for c in sets] == [120]
    bed.cancel()


async def test_card_data(hass: HomeAssistant, entry, hass_ws_client) -> None:
    client = await hass_ws_client(hass)
    await client.send_json_auto_id({"type": "sleep_climate/card", "entity_id": switch_id(hass)})
    msg = await client.receive_json()
    assert msg["success"], msg
    r = msg["result"]
    assert r["title"] == "Alex" and r["climate_entity"] == BED and r["running"] is False and r["has_fan"] is True
    assert set(r["entities"]) == {"night_program", "plan", "phase", "ends"}
    assert r["run"]["sick"] is None and r["sick_plan"] is None and r["run"]["away"] is None
    assert r["run"]["end"].startswith("2026-11-19T06:40")  # if started now
    assert [s["key"] for s in r["run"]["schedule"]] == list(program.PHASES)
    await client.send_json_auto_id({"type": "sleep_climate/card", "entity_id": "switch.nope"})
    assert not (await client.receive_json())["success"]


async def test_restart_with_bed_switched_off(hass: HomeAssistant, entry, freezer: FrozenDateTimeFactory) -> None:
    """Switched off while Home Assistant was down: the program ends and the bed is never turned back on."""
    async_mock_service(hass, "climate", "set_temperature")
    async_mock_service(hass, "climate", "set_fan_mode")
    modes = async_mock_service(hass, "climate", "set_hvac_mode")
    finished = []
    hass.bus.async_listen("sleep_climate_finished", finished.append)
    await hass.services.async_call("switch", "turn_on", {"entity_id": switch_id(hass)}, blocking=True)
    await hass.async_block_till_done()
    assert await hass.config_entries.async_unload(entry.entry_id)
    fake_bed(hass, "off")
    sent = len(modes)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    assert hass.states.get(switch_id(hass)).state == "off"
    assert len(modes) == sent  # nothing sent: not turned back on
    assert finished and finished[-1].data["reason"] == "switched off by hand"


async def test_failed_step_carries_on(hass: HomeAssistant, entry, freezer: FrozenDateTimeFactory, monkeypatch) -> None:
    """A command that keeps failing skips that step; the program carries on and the next step is sent."""
    from homeassistant.exceptions import HomeAssistantError

    from custom_components.sleep_climate import runner

    monkeypatch.setattr(runner, "RETRY_S", 0)
    temps = []
    fail = {"on": False}

    async def set_temperature(call):
        if fail["on"]:
            raise HomeAssistantError("Bluetooth link dropped")
        temps.append(call.data["temperature"])

    hass.services.async_register("climate", "set_temperature", set_temperature)
    async_mock_service(hass, "climate", "set_fan_mode")
    async_mock_service(hass, "climate", "set_hvac_mode")
    await hass.services.async_call("switch", "turn_on", {"entity_id": switch_id(hass)}, blocking=True)
    await hass.async_block_till_done(wait_background_tasks=True)
    fake_bed(hass, "heat")
    fail["on"] = True
    ends = hass.states.get("sensor.sleep_climate_alex_phase").attributes["step_ends"]
    freezer.move_to(dt.datetime.fromisoformat(ends) + dt.timedelta(seconds=1))  # ease: fails 3 times
    async_fire_time_changed(hass)
    await hass.async_block_till_done(wait_background_tasks=True)
    assert hass.states.get(switch_id(hass)).state == "on"
    assert hass.states.get("sensor.sleep_climate_alex_phase").state == "ease"
    fail["on"] = False
    ends = hass.states.get("sensor.sleep_climate_alex_phase").attributes["step_ends"]
    freezer.move_to(dt.datetime.fromisoformat(ends) + dt.timedelta(seconds=1))  # deep-sleep hours
    async_fire_time_changed(hass)
    await hass.async_block_till_done(wait_background_tasks=True)
    assert temps[-1] == 80 and hass.states.get(switch_id(hass)).state == "on"


async def test_unreachable_step_sent_when_back(hass: HomeAssistant, entry, freezer: FrozenDateTimeFactory, monkeypatch) -> None:
    from custom_components.sleep_climate import runner

    monkeypatch.setattr(runner, "UNAVAILABLE_WAIT_S", 0)
    temps = async_mock_service(hass, "climate", "set_temperature")
    async_mock_service(hass, "climate", "set_fan_mode")
    async_mock_service(hass, "climate", "set_hvac_mode")
    await hass.services.async_call("switch", "turn_on", {"entity_id": switch_id(hass)}, blocking=True)
    await hass.async_block_till_done()
    hass.states.async_set(BED, "unavailable", {})
    ends = hass.states.get("sensor.sleep_climate_alex_phase").attributes["step_ends"]
    freezer.move_to(dt.datetime.fromisoformat(ends) + dt.timedelta(seconds=1))
    async_fire_time_changed(hass)
    await hass.async_block_till_done()
    assert temps[-1].data["temperature"] == 100  # still the warm-up's: ease couldn't be sent
    assert hass.states.get(switch_id(hass)).state == "on"
    fake_bed(hass, "heat")  # back
    await hass.async_block_till_done()
    assert temps[-1].data["temperature"] == 90


async def test_bedjet_offline_still_has_fan(hass: HomeAssistant, entry) -> None:
    """A BedJet whose Bluetooth link is down still gets fan speeds in its program form."""
    reg = er.async_get(hass)
    reg.async_get_or_create("climate", "bedjet", "aa:bb", suggested_object_id="side")
    hass.states.async_set("climate.side", "unavailable", {})
    hass.config_entries.async_update_entry(entry, options={**entry.options, "climate_entity": "climate.side",
                                                           "program": program.preset("cool_pad", "°F")})
    await hass.async_block_till_done()
    result = await hass.config_entries.options.async_init(entry.entry_id)
    result = await hass.config_entries.options.async_configure(result["flow_id"], {"next_step_id": "program"})
    result = await hass.config_entries.options.async_configure(result["flow_id"], {"source": "mine"})
    assert [str(k) for k in result["data_schema"].schema["early"].schema.schema] == ["temp", "fan", "minutes"]


async def test_bedjet_timer_topped_up_past_its_limit(hass: HomeAssistant, freezer: FrozenDateTimeFactory) -> None:
    """A step longer than the BedJet runs at once (2 hours at a warm setting): its timer is set to the most it takes,
    then topped up before it runs out, so the bed doesn't switch itself off mid-step."""
    from homeassistant.helpers import device_registry as dr
    from custom_components.sleep_climate.devices import BedJetBed

    bj = MockConfigEntry(domain="bedjet")
    bj.add_to_hass(hass)
    dev = dr.async_get(hass).async_get_or_create(config_entry_id=bj.entry_id, identifiers={("bedjet", "aa:bb")})
    reg = er.async_get(hass)
    reg.async_get_or_create("climate", "bedjet", "aa:bb", suggested_object_id="side", device_id=dev.id, config_entry=bj)
    reg.async_get_or_create("number", "bedjet", "aa:bb_runtime_remaining", device_id=dev.id, config_entry=bj,
                            suggested_object_id="side_runtime_remaining")
    hass.states.async_set("climate.side", "heat", {})
    hass.states.async_set("number.side_runtime_remaining", "45", {"min": 0, "max": 120})
    sets = async_mock_service(hass, "number", "set_value")
    bed = BedJetBed(hass, "climate.side")

    await bed._set_timer(200)  # a 195-minute step + 5
    assert [c.data["value"] for c in sets] == [120]
    freezer.tick(dt.timedelta(minutes=109))
    async_fire_time_changed(hass)
    await hass.async_block_till_done()
    assert len(sets) == 1
    freezer.tick(dt.timedelta(minutes=1))  # 10 minutes before it would run out
    async_fire_time_changed(hass)
    await hass.async_block_till_done()
    assert [c.data["value"] for c in sets] == [120, 90]
    freezer.tick(dt.timedelta(hours=3))  # 90 fits: nothing more
    async_fire_time_changed(hass)
    await hass.async_block_till_done()
    assert len(sets) == 2

    # Switched off (or the program over): no top-up turns anything back on
    await bed._set_timer(300)
    hass.states.async_set("climate.side", "off", {})
    freezer.tick(dt.timedelta(minutes=115))
    async_fire_time_changed(hass)
    await hass.async_block_till_done()
    assert len(sets) == 3
    hass.states.async_set("climate.side", "heat", {})
    await bed._set_timer(300)
    bed.cancel()
    freezer.tick(dt.timedelta(minutes=115))
    async_fire_time_changed(hass)
    await hass.async_block_till_done()
    assert len(sets) == 4


async def _with_ai(hass: HomeAssistant, entry) -> None:
    hass.config_entries.async_update_entry(entry, options={**entry.options, "ai_task_entity": "ai_task.writer"})
    await hass.async_block_till_done()


async def test_ai_note(hass: HomeAssistant, entry, hass_ws_client) -> None:
    from homeassistant.core import SupportsResponse

    async_mock_service(hass, "climate", "set_temperature")
    async_mock_service(hass, "climate", "set_fan_mode")
    async_mock_service(hass, "climate", "set_hvac_mode")
    ai = async_mock_service(hass, "ai_task", "generate_data", response={"data": "  Tonight runs as normal,\nending at 6:40 AM. "},
                            supports_response=SupportsResponse.ONLY)
    await _with_ai(hass, entry)
    notes = []
    hass.bus.async_listen("sleep_climate_note", notes.append)
    await hass.services.async_call("switch", "turn_on", {"entity_id": switch_id(hass)}, blocking=True)
    await hass.async_block_till_done(wait_background_tasks=True)
    assert ai and ai[0].data["entity_id"] == "ai_task.writer"
    instructions = ai[0].data["instructions"]
    assert "Warm-up" in instructions and "Alex" in instructions and "°F" in instructions
    phase = hass.states.get("sensor.sleep_climate_alex_phase")
    assert phase.attributes["note"] == "Tonight runs as normal, ending at 6:40 AM."
    assert phase.attributes["note_pending"] is False
    assert notes and notes[0].data["text"] == "Tonight runs as normal, ending at 6:40 AM."
    client = await hass_ws_client(hass)
    await client.send_json_auto_id({"type": "sleep_climate/card", "entity_id": switch_id(hass)})
    r = (await client.receive_json())["result"]
    assert r["run"]["note"].startswith("Tonight runs") and r["popup"] is True


async def test_ai_note_fails_quietly(hass: HomeAssistant, entry) -> None:
    from homeassistant.core import SupportsResponse
    from homeassistant.exceptions import HomeAssistantError

    async_mock_service(hass, "climate", "set_temperature")
    async_mock_service(hass, "climate", "set_fan_mode")
    async_mock_service(hass, "climate", "set_hvac_mode")
    async_mock_service(hass, "ai_task", "generate_data", supports_response=SupportsResponse.ONLY,
                       raise_exception=HomeAssistantError("provider down"))
    await _with_ai(hass, entry)
    await hass.services.async_call("switch", "turn_on", {"entity_id": switch_id(hass)}, blocking=True)
    await hass.async_block_till_done(wait_background_tasks=True)
    phase = hass.states.get("sensor.sleep_climate_alex_phase")
    assert phase.attributes["note"] is None and phase.attributes["note_pending"] is False
    assert hass.states.get(switch_id(hass)).state == "on"


async def test_no_ai_no_note(hass: HomeAssistant, entry) -> None:
    async_mock_service(hass, "climate", "set_temperature")
    async_mock_service(hass, "climate", "set_fan_mode")
    async_mock_service(hass, "climate", "set_hvac_mode")
    await hass.services.async_call("switch", "turn_on", {"entity_id": switch_id(hass)}, blocking=True)
    await hass.async_block_till_done(wait_background_tasks=True)
    assert hass.states.get("sensor.sleep_climate_alex_phase").attributes["note_pending"] is False


async def test_summary_settings(hass: HomeAssistant, entry) -> None:
    hass.states.async_set("ai_task.writer", "unknown")
    result = await hass.config_entries.options.async_init(entry.entry_id)
    assert "summary" in result["menu_options"]
    result = await hass.config_entries.options.async_configure(result["flow_id"], {"next_step_id": "summary"})
    schema = {str(k): k for k in result["data_schema"].schema}
    assert schema["popup_to"].default() == "starter"  # the person who started it, by default
    result = await hass.config_entries.options.async_configure(result["flow_id"], {
        "popup": False, "popup_to": "starter", "ai_task_entity": "ai_task.writer"})
    assert result["type"] == "menu"
    await hass.async_block_till_done()
    assert entry.options["popup"] is False and entry.options["ai_task_entity"] == "ai_task.writer"
    result = await hass.config_entries.options.async_init(entry.entry_id)
    result = await hass.config_entries.options.async_configure(result["flow_id"], {"next_step_id": "summary"})
    result = await hass.config_entries.options.async_configure(result["flow_id"], {"popup": True, "popup_to": "people"})
    assert result["errors"] == {"popup_people": "pick_people"}
    result = await hass.config_entries.options.async_configure(result["flow_id"], {
        "popup": True, "popup_to": "people", "popup_people": ["person.sam"]})
    await hass.async_block_till_done()
    assert "ai_task_entity" not in entry.options and entry.options["popup"] is True
    assert entry.options["popup_to"] == "people" and entry.options["popup_people"] == ["person.sam"]


async def test_ai_fields_greyed_without_ai(hass: HomeAssistant, entry) -> None:
    """No AI task in Home Assistant: no AI biorhythm to choose (a note says what to set up), the AI task read-only."""
    result = await hass.config_entries.options.async_init(entry.entry_id)
    result = await hass.config_entries.options.async_configure(result["flow_id"], {"next_step_id": "program"})
    assert "once an AI is set up" in result["description_placeholders"]["ai_state"]
    sel = {str(k): v for k, v in result["data_schema"].schema.items()}
    assert sel["source"].config["options"] == ["recommended", "mine"]
    result = await hass.config_entries.options.async_configure(result["flow_id"], {"next_step_id": "summary"}) \
        if result["type"] == "menu" else await hass.config_entries.options.async_configure(
            result["flow_id"], {"source": "recommended"})
    # Saving reloads the entry in the background: let it finish here, not during teardown (a lingering-timer error
    # in CI, 12-03).
    await hass.async_block_till_done(wait_background_tasks=True)
    result = await hass.config_entries.options.async_configure(result["flow_id"], {"next_step_id": "summary"})
    sel = {str(k): v for k, v in result["data_schema"].schema.items()}
    assert sel["ai_task_entity"].config.get("read_only") is True
    hass.states.async_set("ai_task.writer", "unknown")
    result = await hass.config_entries.options.async_init(entry.entry_id)
    result = await hass.config_entries.options.async_configure(result["flow_id"], {"next_step_id": "program"})
    assert result["description_placeholders"]["ai_state"] == ""
    sel = {str(k): v for k, v in result["data_schema"].schema.items()}
    assert sel["source"].config["options"] == ["recommended", "mine", "ai"]
    await hass.async_block_till_done(wait_background_tasks=True)


async def test_recommended_program(hass: HomeAssistant, entry) -> None:
    """Night program > Recommended: the research-based program for the bed (it blows air: heated air)."""
    result = await hass.config_entries.options.async_init(entry.entry_id)
    result = await hass.config_entries.options.async_configure(result["flow_id"], {"next_step_id": "program"})
    result = await hass.config_entries.options.async_configure(result["flow_id"], {"source": "recommended"})
    await hass.async_block_till_done()
    assert entry.options["program_source"] == "recommended" and entry.options["preset"] == "warm_air"
    assert [s["temp"] for s in entry.options["program"]] == [s["temp"] for s in program.preset("warm_air", "°F")]


async def test_started_by(hass: HomeAssistant, entry, hass_admin_user) -> None:
    from homeassistant.core import Context

    async_mock_service(hass, "climate", "set_temperature")
    async_mock_service(hass, "climate", "set_fan_mode")
    async_mock_service(hass, "climate", "set_hvac_mode")
    await hass.services.async_call("switch", "turn_on", {"entity_id": switch_id(hass)}, blocking=True,
                                   context=Context(user_id=hass_admin_user.id))
    await hass.async_block_till_done()
    assert entry.runtime_data.runner.run["started_by"] == hass_admin_user.id


async def test_last_run_kept(hass: HomeAssistant, entry, freezer: FrozenDateTimeFactory) -> None:
    """After the program ends, the phase sensor still says what ran, also after a restart."""
    async_mock_service(hass, "climate", "set_temperature")
    async_mock_service(hass, "climate", "set_fan_mode")
    async_mock_service(hass, "climate", "set_hvac_mode")
    await hass.services.async_call("switch", "turn_on", {"entity_id": switch_id(hass)}, blocking=True)
    await hass.async_block_till_done()
    freezer.move_to(dt.datetime(2026, 11, 19, 6, 41, tzinfo=dt.timezone(dt.timedelta(hours=-8))))
    async_fire_time_changed(hass)
    await hass.async_block_till_done(wait_background_tasks=True)
    st = hass.states.get("sensor.sleep_climate_alex_phase")
    a = st.attributes
    assert a["last_reason"] == "finished" and a["last_started"].startswith("2026-11-18T22:00")
    assert a["last_summary"]
    assert await hass.config_entries.async_reload(entry.entry_id)
    await hass.async_block_till_done()
    assert hass.states.get("sensor.sleep_climate_alex_phase").attributes["last_reason"] == "finished"


async def test_double_tap_ignored(hass: HomeAssistant, entry, freezer: FrozenDateTimeFactory) -> None:
    """A double tap on the button (on, then off within 3 s) keeps the program running."""
    async_mock_service(hass, "climate", "set_temperature")
    async_mock_service(hass, "climate", "set_fan_mode")
    modes = async_mock_service(hass, "climate", "set_hvac_mode")
    await hass.services.async_call("switch", "toggle", {"entity_id": switch_id(hass)}, blocking=True)
    freezer.tick(dt.timedelta(seconds=1))
    await hass.services.async_call("switch", "toggle", {"entity_id": switch_id(hass)}, blocking=True)
    await hass.async_block_till_done()
    assert hass.states.get(switch_id(hass)).state == "on"
    assert not [c for c in modes if c.data["hvac_mode"] == "off"]


async def test_daytime_start_compares_same_length(hass: HomeAssistant, entry, freezer: FrozenDateTimeFactory) -> None:
    """A daytime start (more than 15 h before the next wake-up): normal runs as long as tonight's program."""
    async_mock_service(hass, "climate", "set_temperature")
    async_mock_service(hass, "climate", "set_fan_mode")
    async_mock_service(hass, "climate", "set_hvac_mode")
    events = []
    hass.bus.async_listen("sleep_climate_started", events.append)
    freezer.move_to(dt.datetime(2026, 11, 19, 13, 0, tzinfo=dt.timezone(dt.timedelta(hours=-8))))
    await hass.services.async_call("switch", "turn_on", {"entity_id": switch_id(hass)}, blocking=True)
    await hass.async_block_till_done()
    data = events[-1].data
    assert data["kind"] == "day"
    assert data["normal_schedule"][-1]["end"] == data["schedule"][-1]["end"] == data["end"]


async def test_lie_in_start(hass: HomeAssistant, entry, freezer: FrozenDateTimeFactory) -> None:
    """Started 10 min before the weekend's 8:00 wake-up (a tap at 7:50, 2026-11-29): not a 10-minute wake step but
    the whole program over the usual time in bed, said in the changes and the AI's instructions."""
    from custom_components.sleep_climate import summary

    async_mock_service(hass, "climate", "set_temperature")
    async_mock_service(hass, "climate", "set_fan_mode")
    async_mock_service(hass, "climate", "set_hvac_mode")
    events = []
    hass.bus.async_listen("sleep_climate_started", events.append)
    freezer.move_to(dt.datetime(2026, 11, 21, 7, 50, tzinfo=dt.timezone(dt.timedelta(hours=-8))))  # Saturday
    await hass.services.async_call("switch", "turn_on", {"entity_id": switch_id(hass)}, blocking=True)
    await hass.async_block_till_done()
    data = events[-1].data
    started = dt.datetime(2026, 11, 21, 7, 50, tzinfo=dt.timezone(dt.timedelta(hours=-8)))
    end = dt.datetime.fromisoformat(data["end"])
    assert data["kind"] == "lie_in"
    assert end - started >= dt.timedelta(hours=6)
    assert data["schedule"][0]["key"] == "warmup" and data["schedule"][-1]["key"] == "wake"
    assert data["normal_schedule"][-1]["end"] == data["schedule"][-1]["end"] == data["end"]
    lie = [c for c in data["changes"] if c.get("key") == "lie_in"]
    assert lie and "10 min before your 8:00 AM wake-up" in lie[0]["why"] and not lie[0]["refs"]
    assert lie[0]["short"].startswith("A lie-in: your usual ")
    run = {**data, "plan_used": False}
    assert "- Started 10 min before your 8:00 AM wake-up" in summary.prompt("Alex", run, "°F", "English")


async def test_oura_history_saved(hass: HomeAssistant, entry, aioclient_mock: AiohttpClientMocker,
                                  freezer: FrozenDateTimeFactory, hass_storage) -> None:
    """Two years of nights are read once and saved; after a restart only the recent nights are read."""
    from yarl import URL

    def sleep_starts() -> list[str]:
        return [str(URL(str(c[1])).query.get("start_date")) for c in aioclient_mock.mock_calls if str(c[1]).find("/sleep") > 0]

    first = sleep_starts()
    assert first and first[0] == (START.date() - dt.timedelta(days=730)).isoformat()
    freezer.tick(dt.timedelta(seconds=31))
    async_fire_time_changed(hass)
    await hass.async_block_till_done()
    saved = hass_storage[f"sleep_climate.{entry.entry_id}.oura"]["data"]
    assert saved["sleeps"] and set(next(iter(saved["sleeps"].values()))) <= {
        "id", "day", "type", "bedtime_start", "bedtime_end", "sleep_phase_5_min", "latency", "deep_sleep_duration",
        "rem_sleep_duration", "awake_time", "total_sleep_duration", "efficiency", "average_heart_rate",
        "lowest_heart_rate", "average_hrv", "average_breath"}
    n = len(first)
    assert await hass.config_entries.async_reload(entry.entry_id)
    await hass.async_block_till_done()
    again = sleep_starts()[n:]
    assert again and all(d >= (START.date() - dt.timedelta(days=9)).isoformat() for d in again)


async def test_learns_from_changes(hass: HomeAssistant, entry, freezer: FrozenDateTimeFactory, hass_client) -> None:
    """Warming the late night by hand on 3 of the last nights: Repairs suggests making it the normal; fixing it does."""
    from homeassistant.helpers import issue_registry as ir

    from custom_components.sleep_climate.engine import learn

    assert await async_setup_component(hass, "repairs", {})
    async_mock_service(hass, "climate", "set_temperature")
    async_mock_service(hass, "climate", "set_fan_mode")
    async_mock_service(hass, "climate", "set_hvac_mode")
    runner = entry.runtime_data.runner
    for night in ("2026-11-16", "2026-11-17"):
        runner.observations = learn.observe(runner.observations, night, "late", 80, 84)
    await hass.services.async_call("switch", "turn_on", {"entity_id": switch_id(hass)}, blocking=True)
    await hass.async_block_till_done()
    issue_id = f"adjust_{entry.entry_id}_late"
    for _ in range(4):  # to the end of the late night, the bed set to 84 by hand (the plan says 80)
        ends = hass.states.get("sensor.sleep_climate_alex_phase").attributes["step_ends"]
        hass.states.async_set(BED, "heat", {"hvac_modes": ["off", "heat"], "temperature": 84, "min_temp": 66,
                                            "max_temp": 109, "fan_modes": ["35%"]})
        freezer.move_to(dt.datetime.fromisoformat(ends) + dt.timedelta(seconds=1))
        async_fire_time_changed(hass)
        await hass.async_block_till_done(wait_background_tasks=True)
    assert hass.states.get("sensor.sleep_climate_alex_phase").state == "prewake"
    issue = ir.async_get(hass).async_get_issue(DOMAIN, issue_id)
    assert issue is not None and issue.translation_placeholders["to"] == "84"
    assert hass.states.get("sensor.sleep_climate_alex_tonight_s_plan").attributes["suggestions"][0]["key"] == "late"

    freezer.move_to(START.replace(tzinfo=dt.timezone(dt.timedelta(hours=-8))))  # the test login's token is still valid
    client = await hass_client()
    resp = await client.post("/api/repairs/issues/fix", json={"handler": DOMAIN, "issue_id": issue_id})
    flow = await resp.json()
    assert flow["step_id"] == "confirm"
    resp = await client.post(f"/api/repairs/issues/fix/{flow['flow_id']}", json={})
    assert (await resp.json())["type"] == "create_entry"
    await hass.async_block_till_done()
    assert next(s for s in entry.options["program"] if s["key"] == "late")["temp"] == 84
    assert ir.async_get(hass).async_get_issue(DOMAIN, issue_id) is None
    assert runner.suggestions == []


async def test_popup_people(hass: HomeAssistant, entry, hass_ws_client) -> None:
    hass.states.async_set("person.alex", "home", {"user_id": "u-alex"})
    hass.config_entries.async_update_entry(entry, options={**entry.options, "popup_people": ["person.alex"]})
    client = await hass_ws_client(hass)
    await client.send_json_auto_id({"type": "sleep_climate/card", "entity_id": switch_id(hass)})
    assert (await client.receive_json())["result"]["popup_users"] == ["u-alex"]


async def test_your_biorhythm_is_kept_while_recommended_runs(hass: HomeAssistant, entry) -> None:
    """Choosing Recommended doesn't lose your own steps: choosing Your biorhythm again shows them."""
    mine = [dict(s, temp=s["temp"] + 2) for s in program.preset("warm_air", "°F")]
    hass.config_entries.async_update_entry(entry, options={**entry.options, "program": mine, "program_source": "mine"})
    await hass.async_block_till_done()
    result = await hass.config_entries.options.async_init(entry.entry_id)
    result = await hass.config_entries.options.async_configure(result["flow_id"], {"next_step_id": "program"})
    result = await hass.config_entries.options.async_configure(result["flow_id"], {"source": "recommended"})
    await hass.async_block_till_done()
    assert entry.options["program"][0]["temp"] == 100 and entry.options["my_program"][0]["temp"] == 102
    result = await hass.config_entries.options.async_init(entry.entry_id)
    result = await hass.config_entries.options.async_configure(result["flow_id"], {"next_step_id": "program"})
    result = await hass.config_entries.options.async_configure(result["flow_id"], {"source": "mine"})
    assert result["step_id"] == "biorhythm"
    defaults = {str(k): k.default() for k in result["data_schema"].schema["warmup"].schema.schema}
    assert defaults["temp"] == 102  # your own warm-up, not the recommended 100


async def test_recommended_night_note_explains_its_shape(hass: HomeAssistant, entry) -> None:
    """On the recommended program the AI note says what its shape does, rather than that tonight "matches" it; the
    studies for its parts stand under "Why"."""
    from homeassistant.core import SupportsResponse

    for svc in ("set_temperature", "set_fan_mode", "set_hvac_mode"):
        async_mock_service(hass, "climate", svc)
    ai = async_mock_service(hass, "ai_task", "generate_data", response={"data": "A warm start helps you fall asleep [1]."},
                            supports_response=SupportsResponse.ONLY)
    hass.config_entries.async_update_entry(entry, options={**entry.options, "ai_task_entity": "ai_task.writer",
                                                           "program_source": "recommended"})
    await hass.async_block_till_done()
    await hass.services.async_call("switch", "turn_on", {"entity_id": switch_id(hass)}, blocking=True)
    await hass.async_block_till_done(wait_background_tasks=True)
    text = ai[0].data["instructions"]
    assert "what its shape does" in text and "say so in one sentence" not in text
    assert "the recommended program (dashed)" in text
    phase = hass.states.get("sensor.sleep_climate_alex_phase")
    assert phase.attributes["note"] == "A warm start helps you fall asleep."  # no study numbers in the line
    run = entry.runtime_data.runner.run
    assert len(run["basis"]) >= 3 and run["changes"] == [] and run["note_refs"] == run["basis"]


async def test_bed_room_sensor_is_the_default(hass: HomeAssistant, entry) -> None:
    """No bedroom sensor picked: the bed's own room sensor (a BedJet's ambient temperature) is used, not its other
    temperature sensors; one picked in Limits wins."""
    from homeassistant.helpers import device_registry as dr
    from pytest_homeassistant_custom_component.common import MockConfigEntry

    bj = MockConfigEntry(domain="bedjet")
    bj.add_to_hass(hass)
    dev = dr.async_get(hass).async_get_or_create(config_entry_id=bj.entry_id, identifiers={("bedjet", "aa:bb")})
    reg = er.async_get(hass)
    reg.async_get_or_create("climate", "bedjet", "aa:bb", suggested_object_id="side", device_id=dev.id,
                            config_entry=bj)
    reg.async_get_or_create("sensor", "bedjet", "aa:bb-outlet", suggested_object_id="side_outlet_temperature",
                            device_id=dev.id, config_entry=bj, original_device_class="temperature")
    reg.async_get_or_create("sensor", "bedjet", "aa:bb-ambient", suggested_object_id="side_ambient_temperature",
                            device_id=dev.id, config_entry=bj, original_device_class="temperature")
    hass.states.async_set("climate.side", "off", {})
    hass.states.async_set("sensor.side_ambient_temperature", "62.6", {"unit_of_measurement": "°F",
                                                                 "friendly_name": "Side ambient"})
    hass.states.async_set("sensor.side_outlet_temperature", "95", {"unit_of_measurement": "°F"})
    hass.config_entries.async_update_entry(entry, options={**entry.options, "climate_entity": "climate.side"})
    await hass.config_entries.async_reload(entry.entry_id)
    await hass.async_block_till_done()
    c = entry.runtime_data.coordinator
    assert c.device.room_sensor() == "sensor.side_ambient_temperature" and c.room_temp() == 62.6
    # The Limits page says which sensor counts and what it reads
    result = await hass.config_entries.options.async_init(entry.entry_id)
    result = await hass.config_entries.options.async_configure(result["flow_id"], {"next_step_id": "limits"})
    assert result["description_placeholders"]["room_state"] == (
        "Bedroom temperature from the bed's own sensor, Side ambient: 63 °F now. "
        "Pick another below to use it instead.")
    hass.states.async_remove("sensor.side_ambient_temperature")  # an offline bed: no state, the name from the registry
    reg.async_update_entity("sensor.side_ambient_temperature", original_name="Ambient temperature")
    dr.async_get(hass).async_update_device(dev.id, name="Alex's BedJet")
    result = await hass.config_entries.options.async_init(entry.entry_id)
    result = await hass.config_entries.options.async_configure(result["flow_id"], {"next_step_id": "limits"})
    assert result["description_placeholders"]["room_state"].startswith(
        "Bedroom temperature from the bed's own sensor, Alex's BedJet Ambient temperature: no reading right now")
    hass.states.async_set("sensor.bedroom", "70.2", {"unit_of_measurement": "°F"})
    hass.config_entries.async_update_entry(entry, options={**entry.options, "room_sensor": "sensor.bedroom"})
    assert c.room_temp() == 70.2


async def test_limits_page_without_a_room_sensor(hass: HomeAssistant, entry) -> None:
    result = await hass.config_entries.options.async_init(entry.entry_id)
    result = await hass.config_entries.options.async_configure(result["flow_id"], {"next_step_id": "limits"})
    assert result["description_placeholders"]["room_state"].startswith("No room sensor found on the bed")
