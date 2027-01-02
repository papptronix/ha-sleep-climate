"""What a night program must never do, and what it must always do: switch a bed back on that was switched off, send
a step twice, leave a bed on after the end, start twice. One test per way it went wrong (or could)."""
from __future__ import annotations

import asyncio
import datetime as dt

import pytest
from freezegun.api import FrozenDateTimeFactory

from homeassistant.core import HomeAssistant, SupportsResponse
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers import device_registry as dr, entity_registry as er
from pytest_homeassistant_custom_component.common import MockConfigEntry, async_fire_time_changed, async_mock_service

from custom_components.sleep_climate import devices, runner as runner_module
from custom_components.sleep_climate.const import DOMAIN
from custom_components.sleep_climate.engine import learn, program

from .test_ai_program import answer
from .test_init import BED, START, entry, fake_bed, switch_id  # noqa: F401 - the fixture

PST = dt.timezone(dt.timedelta(hours=-8))
PHASE = "sensor.sleep_climate_alex_phase"


def bed_services(hass: HomeAssistant):
    return [async_mock_service(hass, "climate", s) for s in ("set_temperature", "set_fan_mode", "set_hvac_mode")]


async def start(hass: HomeAssistant) -> None:
    await hass.services.async_call("switch", "turn_on", {"entity_id": switch_id(hass)}, blocking=True)
    await hass.async_block_till_done(wait_background_tasks=True)
    fake_bed(hass, "heat")
    await hass.async_block_till_done()


async def to(hass: HomeAssistant, freezer: FrozenDateTimeFactory, when: dt.datetime | dt.timedelta) -> None:
    if isinstance(when, dt.timedelta):
        freezer.tick(when)
    else:
        freezer.move_to(when)
    async_fire_time_changed(hass)
    await hass.async_block_till_done(wait_background_tasks=True)


def step_ends(hass: HomeAssistant) -> dt.datetime:
    return dt.datetime.fromisoformat(hass.states.get(PHASE).attributes["step_ends"])


def program_ends(hass: HomeAssistant) -> dt.datetime:
    return dt.datetime.fromisoformat(hass.states.get(PHASE).attributes["end"])


# ----- starting -----
async def test_a_second_tap_while_the_ai_designs_starts_one_run(hass: HomeAssistant, entry, monkeypatch) -> None:  # noqa: F811
    """A start waits (up to 20 s) for the AI's design. The tile still reads off meanwhile, so it gets tapped again:
    one run, not two."""
    bed_services(hass)
    started = []
    hass.bus.async_listen("sleep_climate_started", started.append)
    hass.config_entries.async_update_entry(entry, options={**entry.options, "ai_task_entity": "ai_task.writer",
                                                           "ai_program": True})
    c, r = entry.runtime_data.coordinator, entry.runtime_data.runner
    gate = asyncio.Event()

    async def designing(_timeout: float) -> None:
        await gate.wait()

    monkeypatch.setattr(c, "async_design_now", designing)
    first = hass.async_create_task(r.async_start())
    await asyncio.sleep(0)
    second = hass.async_create_task(r.async_start())
    await asyncio.sleep(0)
    assert second.done() and not first.done()
    gate.set()
    await first
    await hass.async_block_till_done(wait_background_tasks=True)
    assert len(started) == 1 and r.running


# ----- never back on -----
async def test_nothing_is_sent_to_a_bed_just_switched_off(hass: HomeAssistant, entry,  # noqa: F811
                                                         freezer: FrozenDateTimeFactory) -> None:
    """Switched off with the remote seconds before the next step: that step isn't sent (it would switch the bed
    back on), and the program ends."""
    temps, _fans, modes = bed_services(hass)
    finished = []
    hass.bus.async_listen("sleep_climate_finished", finished.append)
    await start(hass)
    ends = step_ends(hass)
    await to(hass, freezer, ends - dt.timedelta(seconds=10))
    fake_bed(hass, "off")  # the remote
    await hass.async_block_till_done()
    sent = (len(temps), len(modes))
    await to(hass, freezer, ends + dt.timedelta(seconds=1))
    assert (len(temps), len(modes)) == sent
    assert hass.states.get(switch_id(hass)).state == "on"  # (it could still be a blip)
    await to(hass, freezer, dt.timedelta(seconds=31))
    assert hass.states.get(switch_id(hass)).state == "off" and (len(temps), len(modes)) == sent
    assert finished[-1].data["reason"] == "switched off by hand"


async def test_a_blip_at_a_step_gets_the_step_when_the_bed_is_back(hass: HomeAssistant, entry,  # noqa: F811
                                                                  freezer: FrozenDateTimeFactory) -> None:
    """Off for a moment (a mode change, a reconnect) right when a step is due: the step goes out when it is on again."""
    temps, _fans, _modes = bed_services(hass)
    await start(hass)
    ends = step_ends(hass)
    await to(hass, freezer, ends - dt.timedelta(seconds=5))
    fake_bed(hass, "off")
    await to(hass, freezer, ends + dt.timedelta(seconds=1))
    assert temps[-1].data["temperature"] == 100  # the warm-up's still
    fake_bed(hass, "heat")
    await hass.async_block_till_done(wait_background_tasks=True)
    assert temps[-1].data["temperature"] == 90 and hass.states.get(PHASE).state == "ease"
    await to(hass, freezer, dt.timedelta(seconds=40))
    assert hass.states.get(switch_id(hass)).state == "on"


async def test_a_restart_does_not_send_the_step_again(hass: HomeAssistant, entry,  # noqa: F811
                                                     freezer: FrozenDateTimeFactory) -> None:
    """Home Assistant restarts in the night: the step running now was sent already, so the sleeper's own setting
    since then stays. The next step is sent as planned."""
    temps, _fans, modes = bed_services(hass)
    await start(hass)
    await to(hass, freezer, dt.timedelta(hours=2))
    assert hass.states.get(PHASE).state == "early" and temps[-1].data["temperature"] == 80
    hass.states.async_set(BED, "heat", {"hvac_modes": ["off", "heat"], "temperature": 86, "min_temp": 66,
                                        "max_temp": 109, "fan_modes": ["35%"]})  # turned up by hand
    sent = (len(temps), len(modes))
    assert await hass.config_entries.async_reload(entry.entry_id)
    await hass.async_block_till_done(wait_background_tasks=True)
    assert hass.states.get(PHASE).state == "early" and (len(temps), len(modes)) == sent
    await to(hass, freezer, step_ends(hass) + dt.timedelta(seconds=1))
    assert hass.states.get(PHASE).state == "late" and len(temps) == sent[0] + 1


async def test_a_restart_with_the_bed_out_of_reach_never_switches_it_on(hass: HomeAssistant, entry,  # noqa: F811
                                                                       freezer: FrozenDateTimeFactory,
                                                                       monkeypatch) -> None:
    """After a restart the bed's Bluetooth link is still connecting. When it is back and off (switched off during the
    restart), nothing is sent to it: the program ends."""
    temps, _fans, modes = bed_services(hass)
    finished = []
    hass.bus.async_listen("sleep_climate_finished", finished.append)
    await start(hass)
    await to(hass, freezer, dt.timedelta(hours=2))
    assert await hass.config_entries.async_unload(entry.entry_id)
    hass.states.async_set(BED, "unavailable", {})
    release = asyncio.Event()

    async def reachable(_self, _timeout: float) -> bool:  # the step waiting for the bed, let go by the test
        await release.wait()
        return True

    monkeypatch.setattr(devices.ClimateBed, "async_wait_available", reachable)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    assert hass.states.get(switch_id(hass)).state == "on"
    sent = (len(temps), len(modes))
    fake_bed(hass, "off")  # back, and off
    await hass.async_block_till_done()
    release.set()
    await hass.async_block_till_done(wait_background_tasks=True)
    assert (len(temps), len(modes)) == sent
    await to(hass, freezer, dt.timedelta(seconds=31))
    assert hass.states.get(switch_id(hass)).state == "off" and (len(temps), len(modes)) == sent
    assert finished[-1].data["reason"] == "switched off by hand"


async def test_a_bed_that_switched_itself_off_is_switched_back_on(hass: HomeAssistant, entry,  # noqa: F811
                                                                 freezer: FrozenDateTimeFactory) -> None:
    """The bed was on when its link dropped, and its own run timer ran out before the top-up could reach it: it
    switched itself off. Back in reach, the step running now switches it on again."""
    temps, _fans, modes = bed_services(hass)
    device = entry.runtime_data.device
    device.ran_out = lambda: True
    await start(hass)
    await to(hass, freezer, dt.timedelta(hours=2))
    hass.states.async_set(BED, "unavailable", {})
    await to(hass, freezer, dt.timedelta(minutes=40))
    sent = len(temps)
    fake_bed(hass, "off")
    await hass.async_block_till_done(wait_background_tasks=True)
    assert modes[-1].data["hvac_mode"] == "heat" and temps[-1].data["temperature"] == 80 and len(temps) == sent + 1
    fake_bed(hass, "heat")
    await to(hass, freezer, dt.timedelta(seconds=40))
    assert hass.states.get(switch_id(hass)).state == "on"


async def test_a_bed_switched_off_before_it_dropped_out_stays_off(hass: HomeAssistant, entry,  # noqa: F811
                                                                 freezer: FrozenDateTimeFactory) -> None:
    """Switched off by hand, then out of reach: when it is back (still off) it is not taken for a bed whose timer
    ran out. And a bed whose timer hasn't run out wasn't switched off by it either."""
    temps, _fans, modes = bed_services(hass)
    device = entry.runtime_data.device
    device.ran_out = lambda: True
    await start(hass)
    await to(hass, freezer, dt.timedelta(hours=2))
    fake_bed(hass, "off")  # the remote
    await hass.async_block_till_done()
    hass.states.async_set(BED, "unavailable", {})
    await to(hass, freezer, dt.timedelta(minutes=40))
    assert hass.states.get(switch_id(hass)).state == "on"  # (nothing is known while it is out of reach)
    sent = (len(temps), len(modes))
    fake_bed(hass, "off")
    await to(hass, freezer, dt.timedelta(seconds=31))
    assert hass.states.get(switch_id(hass)).state == "off" and (len(temps), len(modes)) == sent

    device.ran_out = lambda: False
    await start(hass)
    hass.states.async_set(BED, "unavailable", {})
    await to(hass, freezer, dt.timedelta(minutes=3))
    sent = (len(temps), len(modes))
    fake_bed(hass, "off")
    await to(hass, freezer, dt.timedelta(seconds=31))
    assert hass.states.get(switch_id(hass)).state == "off" and (len(temps), len(modes)) == sent


# ----- always off at the end -----
async def test_the_end_with_the_bed_out_of_reach(hass: HomeAssistant, entry, freezer: FrozenDateTimeFactory) -> None:  # noqa: F811
    """The program ends while the bed can't be reached: it is switched off when it is back."""
    _temps, _fans, modes = bed_services(hass)
    await start(hass)
    end = program_ends(hass)
    await to(hass, freezer, end - dt.timedelta(minutes=1))
    hass.states.async_set(BED, "unavailable", {})
    await to(hass, freezer, end + dt.timedelta(seconds=1))
    assert hass.states.get(switch_id(hass)).state == "off"
    assert not [c for c in modes if c.data["hvac_mode"] == "off"]
    fake_bed(hass, "heat")  # back, still running
    await to(hass, freezer, dt.timedelta(seconds=61))
    assert modes[-1].data["hvac_mode"] == "off"
    off = len(modes)
    await to(hass, freezer, dt.timedelta(minutes=5))
    assert len(modes) == off  # once


async def test_a_bed_used_again_after_the_end_is_left_alone(hass: HomeAssistant, entry,  # noqa: F811
                                                           freezer: FrozenDateTimeFactory) -> None:
    """Out of reach at the end, then set by hand from the controls: the late switch-off is dropped."""
    _temps, _fans, modes = bed_services(hass)
    await start(hass)
    end = program_ends(hass)
    await to(hass, freezer, end - dt.timedelta(minutes=1))
    hass.states.async_set(BED, "unavailable", {})
    await to(hass, freezer, end + dt.timedelta(seconds=1))
    fake_bed(hass, "heat")
    await hass.services.async_call(DOMAIN, "adjust", {"entity_id": switch_id(hass), "temperature": 90}, blocking=True)
    await to(hass, freezer, dt.timedelta(minutes=5))
    assert not [c for c in modes if c.data["hvac_mode"] == "off"]


async def test_a_program_that_ended_during_a_restart(hass: HomeAssistant, entry, freezer: FrozenDateTimeFactory) -> None:  # noqa: F811
    """Home Assistant was down when the program ended: back up, the bed is switched off and the finished event
    fires. Hours later nothing is done any more."""
    _temps, _fans, modes = bed_services(hass)
    finished = []
    hass.bus.async_listen("sleep_climate_finished", finished.append)
    await start(hass)
    end = program_ends(hass)
    assert await hass.config_entries.async_unload(entry.entry_id)
    freezer.move_to(end + dt.timedelta(minutes=5))
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done(wait_background_tasks=True)
    assert modes[-1].data["hvac_mode"] == "off" and hass.states.get(switch_id(hass)).state == "off"
    assert [e.data["reason"] for e in finished] == ["finished"]
    assert hass.states.get(PHASE).attributes["last_reason"] == "finished"

    freezer.move_to(START.replace(tzinfo=PST) + dt.timedelta(days=1))
    fake_bed(hass, "off")
    await start(hass)
    end = program_ends(hass)
    assert await hass.config_entries.async_unload(entry.entry_id)
    freezer.move_to(end + dt.timedelta(hours=3))
    offs = len([c for c in modes if c.data["hvac_mode"] == "off"])
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done(wait_background_tasks=True)
    assert len([c for c in modes if c.data["hvac_mode"] == "off"]) == offs and len(finished) == 1


# ----- a step that couldn't be sent -----
async def test_a_step_that_failed_is_tried_again(hass: HomeAssistant, entry, freezer: FrozenDateTimeFactory,  # noqa: F811
                                                monkeypatch) -> None:
    """A command that fails (a Bluetooth link dropping) is tried again a little later, not only at the next step
    hours away."""
    monkeypatch.setattr(runner_module, "RETRY_S", 0)
    temps: list[float] = []
    fail = {"on": False}

    async def set_temperature(call) -> None:
        if fail["on"]:
            raise HomeAssistantError("Bluetooth link dropped")
        temps.append(call.data["temperature"])

    hass.services.async_register("climate", "set_temperature", set_temperature)
    async_mock_service(hass, "climate", "set_fan_mode")
    async_mock_service(hass, "climate", "set_hvac_mode")
    await start(hass)
    fail["on"] = True
    await to(hass, freezer, step_ends(hass) + dt.timedelta(seconds=1))  # ease: fails 3 times
    assert hass.states.get(PHASE).state == "ease" and temps[-1] == 100
    fail["on"] = False
    await to(hass, freezer, dt.timedelta(seconds=runner_module.STEP_RETRY_S + 1))
    assert temps[-1] == 90 and hass.states.get(PHASE).state == "ease"
    sent = len(temps)
    await to(hass, freezer, dt.timedelta(seconds=runner_module.STEP_RETRY_S + 1))
    assert len(temps) == sent  # once it is through, no more tries


def _bedjet(hass: HomeAssistant):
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
    return BedJetBed(hass, "climate.side"), dev, bj


async def test_bedjet_timer_that_could_not_be_set_is_tried_again(hass: HomeAssistant,
                                                                freezer: FrozenDateTimeFactory) -> None:
    """One failed write to the BedJet's own timer (its Bluetooth link) must not be the end of it: the old timer would
    run out and switch the bed off mid-step."""
    bed, _dev, _cfg = _bedjet(hass)
    sets: list[float] = []
    fail = {"left": 2}

    async def set_value(call) -> None:
        if fail["left"]:
            fail["left"] -= 1
            raise HomeAssistantError("Bluetooth link dropped")
        sets.append(call.data["value"])

    hass.services.async_register("number", "set_value", set_value)
    with pytest.raises(HomeAssistantError):
        await bed._set_timer(60)
    assert not sets and not bed.ran_out()
    for _ in range(2):  # a minute later it fails again, another minute later it goes through
        freezer.tick(dt.timedelta(seconds=61))
        async_fire_time_changed(hass)
        await hass.async_block_till_done()
    assert sets == [58]  # what is left of the hour
    assert not bed.ran_out()
    freezer.tick(dt.timedelta(minutes=58))
    assert bed.ran_out()  # by now the BedJet has switched itself off
    bed.cancel()
    assert not bed.ran_out()


# ----- the bed's limits and sensors -----
async def test_limits_of_another_mode_are_not_the_programs(hass: HomeAssistant, entry) -> None:  # noqa: F811
    """A bed cooling by hand reports its cooling range (up to 78 °F on a BedJet). That isn't the heating program's
    range: read as such, it squeezed every step of the next plan under 78."""
    device, c = entry.runtime_data.device, entry.runtime_data.coordinator
    assert device.temp_limits() == (66, 109)
    hass.states.async_set(BED, "cool", {"hvac_modes": ["off", "heat", "cool"], "min_temp": 66, "max_temp": 78,
                                        "temperature": 72, "fan_modes": ["35%"]})
    assert device.temp_limits() == (None, None) and c.profile()["temp_max"] is None
    assert [s["temp"] for s in c.profile()["normal"]] == [100, 90, 80, 80, 83, 100]
    hass.states.async_set(BED, "heat", {"hvac_modes": ["off", "heat", "cool"], "min_temp": 66, "max_temp": 104,
                                        "temperature": 90, "fan_modes": ["35%"]})
    assert device.temp_limits() == (66, 104)
    # A phase saved over the bed's range is planned and drawn as the bed runs it.
    prog = [dict(s, temp=105) if s["key"] == "ease" else s for s in entry.options["program"]]
    hass.config_entries.async_update_entry(entry, options={**entry.options, "program": prog})
    assert c.profile()["normal"][1]["temp"] == 104 and c.base_program()[0][1]["temp"] == 105


async def test_the_bedroom_sensor_is_read_in_its_own_unit(hass: HomeAssistant, entry) -> None:  # noqa: F811
    c = entry.runtime_data.coordinator
    hass.states.async_set("sensor.bedroom", "20.0", {"unit_of_measurement": "°C"})
    hass.config_entries.async_update_entry(entry, options={**entry.options, "room_sensor": "sensor.bedroom"})
    assert c.room_temp() == 68.0
    hass.states.async_set("sensor.bedroom", "66.5", {"unit_of_measurement": "°F"})
    assert c.room_temp() == 66.5
    hass.states.async_set("sensor.bedroom", "66.5", {})  # no unit given: taken as Home Assistant's
    assert c.room_temp() == 66.5


async def test_a_bed_called_bedroom_has_no_room_sensor_by_that(hass: HomeAssistant) -> None:
    """"room" inside the device's name ("Bedroom BedJet") is in every one of its sensors' ids: the outlet's air isn't
    the bedroom's temperature."""
    bed, dev, cfg = _bedjet(hass)
    reg = er.async_get(hass)
    reg.async_get_or_create("sensor", "bedjet", "aa:bb-outlet", device_id=dev.id, config_entry=cfg,
                            suggested_object_id="bedroom_bedjet_outlet_temperature",
                            original_device_class="temperature", original_name="Outlet temperature")
    reg.async_get_or_create("sensor", "bedjet", "aa:bb-t", device_id=dev.id, config_entry=cfg,
                            suggested_object_id="bedroom_bedjet_temperature",
                            original_device_class="temperature", original_name="Temperature")
    reg.async_get_or_create("sensor", "bedjet", "aa:bb-target", device_id=dev.id, config_entry=cfg,
                            suggested_object_id="bedroom_bedjet_target_room_temperature",
                            original_device_class="temperature", original_name="Target room temperature")
    assert bed.room_sensor() is None
    reg.async_get_or_create("sensor", "bedjet", "aa:bb-room", device_id=dev.id, config_entry=cfg,
                            suggested_object_id="bedroom_bedjet_room_temperature",
                            original_device_class="temperature", original_name="Room temperature")
    assert bed.room_sensor() == "sensor.bedroom_bedjet_room_temperature"
    reg.async_get_or_create("sensor", "bedjet", "aa:bb-ambient", device_id=dev.id, config_entry=cfg,
                            suggested_object_id="bedroom_bedjet_ambient_temperature",
                            original_device_class="temperature", original_name="Ambient temperature")
    assert bed.room_sensor() == "sensor.bedroom_bedjet_ambient_temperature"


# ----- Oura -----
async def test_history_is_read_again_once_for_a_new_field(hass: HomeAssistant, entry, aioclient_mock,  # noqa: F811
                                                         freezer: FrozenDateTimeFactory, hass_storage) -> None:
    """A history saved by a version that kept fewer fields of each night is read from Oura once more, whole."""
    from yarl import URL

    def sleep_starts() -> list[str]:
        return [str(URL(str(c[1])).query.get("start_date")) for c in aioclient_mock.mock_calls
                if str(c[1]).find("/sleep") > 0]

    two_years = (START.date() - dt.timedelta(days=730)).isoformat()
    key = f"sleep_climate.{entry.entry_id}.oura"
    await to(hass, freezer, dt.timedelta(seconds=31))  # saved
    assert hass_storage[key]["data"]["keys"] == 2
    hass_storage[key]["data"].pop("keys")  # as an older version left it
    for night in hass_storage[key]["data"]["sleeps"].values():
        night.pop("average_breath")
    n = len(sleep_starts())
    assert await hass.config_entries.async_reload(entry.entry_id)
    await hass.async_block_till_done()
    assert sleep_starts()[n:] == [two_years]
    nights = entry.runtime_data.coordinator._sleeps
    assert all(v.get("average_breath") == 14.5 for v in nights.values())
    await to(hass, freezer, dt.timedelta(seconds=31))
    assert hass_storage[key]["data"]["keys"] == 2
    n = len(sleep_starts())
    assert await hass.config_entries.async_reload(entry.entry_id)
    await hass.async_block_till_done()
    assert sleep_starts()[n:] and all(d > two_years for d in sleep_starts()[n:])


async def test_oura_that_hangs_does_not_hold_up_a_running_night(hass: HomeAssistant, entry, aioclient_mock,  # noqa: F811
                                                               freezer: FrozenDateTimeFactory) -> None:
    """After a restart the night carries on before Oura has answered, and a request that hangs is given up."""
    from custom_components.sleep_climate import oura

    bed_services(hass)
    await start(hass)
    await to(hass, freezer, dt.timedelta(hours=2))
    assert await hass.config_entries.async_unload(entry.entry_id)
    asked = asyncio.Event()
    seen = {}

    async def hangs(method, url, data):
        seen["running"] = entry.runtime_data.runner.running  # the run was restored before Oura was asked
        asked.set()
        await asyncio.Event().wait()

    aioclient_mock.clear_requests()
    aioclient_mock.get(oura.OURA_API + "sleep", side_effect=hangs)
    setup = hass.async_create_task(hass.config_entries.async_setup(entry.entry_id))
    await asked.wait()
    assert seen == {"running": True} and not setup.done()
    freezer.tick(dt.timedelta(seconds=oura.REQUEST_TIMEOUT_S + 1))
    async_fire_time_changed(hass)
    assert await setup
    await hass.async_block_till_done()
    assert hass.states.get(switch_id(hass)).state == "on" and hass.states.get(PHASE).state == "early"
    assert entry.runtime_data.coordinator.last_update_success is False


def test_the_ai_design_is_made_again_when_the_night_grows() -> None:
    """A ring syncing in the middle of the night hands out the night so far. A design made from it is made again
    from the whole night: the design's key carries when the night ended."""
    from custom_components.sleep_climate.coordinator import PlanCoordinator

    class Fake:
        _settings_key = lambda self: "s"  # noqa: E731
        away_days: frozenset[str] = frozenset()
        _design_key = PlanCoordinator._design_key

    half = {"day": "2026-11-18", "end": dt.datetime(2026, 11, 18, 2, 10, tzinfo=PST)}
    whole = {"day": "2026-11-18", "end": dt.datetime(2026, 11, 18, 6, 30, tzinfo=PST)}
    assert Fake()._design_key([half]) != Fake()._design_key([whole])
    assert Fake()._design_key([whole]) == Fake()._design_key([dict(whole)])
    assert Fake()._design_key([]) == "none|s"
    # Told later that the night was spent away: it is made again without it. (A night that isn't shown changes nothing.)
    gone = Fake()
    gone.away_days = frozenset({"2026-11-18", "2026-06-01"})
    assert gone._design_key([whole]) == Fake()._design_key([whole]) + "|away 2026-11-18"


# ----- the AI's night, learning -----
async def test_the_ai_night_gets_tonights_bedroom(hass: HomeAssistant, entry) -> None:  # noqa: F811
    """The AI designs in the morning; how cold the bedroom is counts at bedtime: the room rule is applied at the
    start, within reach of the sleeper's own program."""
    bed_services(hass)
    async_mock_service(hass, "ai_task", "generate_data", supports_response=SupportsResponse.ONLY,
                       response={"data": answer()})
    hass.states.async_set("sensor.bedroom", "70", {"unit_of_measurement": "°F"})
    hass.config_entries.async_update_entry(entry, options={**entry.options, "ai_task_entity": "ai_task.writer",
                                                           "ai_program": True, "room_sensor": "sensor.bedroom"})
    await hass.config_entries.async_reload(entry.entry_id)
    await hass.async_block_till_done(wait_background_tasks=True)
    run = entry.runtime_data.runner.preview(START.replace(tzinfo=PST))
    by = {s["key"]: s for s in run["schedule"]}
    assert run["ai"] and (by["early"]["temp"], by["late"]["temp"]) == (78, 84)
    assert not [c for c in run["changes"] if c.get("key") == "room"]
    hass.states.async_set("sensor.bedroom", "58", {"unit_of_measurement": "°F"})  # a cold evening
    run = entry.runtime_data.runner.preview(START.replace(tzinfo=PST))
    by = {s["key"]: s for s in run["schedule"]}
    assert (by["early"]["temp"], by["late"]["temp"]) == (81, 86)  # +3, the late night held at their 80 + 6
    room = [c for c in run["changes"] if c.get("key") == "room"]
    assert room and "cool bedroom (58°)" in room[0]["short"]


async def test_an_ai_night_designed_while_the_bed_was_out_of_reach(hass: HomeAssistant, entry) -> None:  # noqa: F811
    """A design made while the bed couldn't be reached (right after a restart, say) didn't know the bed's range. Used
    once the bed is back, it is drawn and run inside that range, like the sleeper's own program: not a degree over a
    program that stops at the bed's limit."""
    bed_services(hass)
    own = {s["key"]: {"temp": s["temp"], "fan": s["fan"], "minutes": s["minutes"]} for s in entry.options["program"]}
    async_mock_service(hass, "ai_task", "generate_data", supports_response=SupportsResponse.ONLY,
                       response={"data": answer(steps=own)})
    hass.states.async_set(BED, "unavailable")
    hass.config_entries.async_update_entry(entry, options={**entry.options, "ai_task_entity": "ai_task.writer",
                                                           "ai_program": True})
    await hass.config_entries.async_reload(entry.entry_id)
    await hass.async_block_till_done(wait_background_tasks=True)
    c = entry.runtime_data.coordinator
    assert {s["key"]: s["temp"] for s in c.ai["steps"]}["warmup"] == 100  # designed with their own 100

    hass.states.async_set(BED, "off", {"hvac_modes": ["off", "heat"], "supported_features": 25, "min_temp": 66,
                                       "max_temp": 98, "fan_modes": [f"{p}%" for p in range(5, 101, 5)]})
    await hass.async_block_till_done()
    run = entry.runtime_data.runner.preview(START.replace(tzinfo=PST))
    by = {s["key"]: s for s in run["schedule"]}
    normal = {s["key"]: s for s in run["normal_schedule"]}
    assert run["ai"] and run["summary"].startswith("AI: your program as it is")
    for key in ("warmup", "wake"):
        assert by[key]["temp"] == 98 == normal[key]["temp"] == by[key]["normal_temp"], key
    assert all(by[k]["temp"] == normal[k]["temp"] for k in by)  # nothing drawn as changed


async def test_a_suggestion_goes_into_the_program_it_was_measured_against(hass: HomeAssistant, entry) -> None:  # noqa: F811
    """With the AI biorhythm over the recommended program, the sleeper's own biorhythm is the baseline: an accepted
    suggestion changes that, not the recommended program. A change to a recommended program makes it theirs."""
    r = entry.runtime_data.runner
    rec = program.preset("warm_air", "°F")
    mine = [dict(s, temp=s["temp"] - 3) for s in rec]
    hass.config_entries.async_update_entry(entry, options={
        **entry.options, "program": rec, "program_source": "recommended", "my_program": mine,
        "ai_task_entity": "ai_task.writer", "ai_program": True})
    await r.async_apply_suggestion("late", 84)
    o = entry.options
    assert {s["key"]: s["temp"] for s in o["my_program"]}["late"] == 84
    assert o["program"] == rec and o["program_source"] == "recommended"

    hass.config_entries.async_update_entry(entry, options={
        **{k: v for k, v in entry.options.items() if k != "my_program"}, "ai_program": False})
    await r.async_apply_suggestion("late", 82)
    o = entry.options
    assert {s["key"]: s["temp"] for s in o["program"]}["late"] == 82
    assert o["program_source"] == "mine" and o["my_program"] == o["program"]


async def test_the_devices_own_limit_is_not_a_hand_change(hass: HomeAssistant, entry,  # noqa: F811
                                                         freezer: FrozenDateTimeFactory) -> None:
    """A phase saved warmer than the bed goes: the bed sitting at its limit isn't the sleeper turning it down. (Also
    when the plan was made while the bed was out of reach, its range unknown.)"""
    bed_services(hass)
    prog = [dict(s, temp=112) if s["key"] == "ease" else s for s in entry.options["program"]]
    hass.config_entries.async_update_entry(entry, options={**entry.options, "program": prog})
    hass.states.async_set(BED, "unavailable", {})
    assert await hass.config_entries.async_reload(entry.entry_id)  # as saving the settings does
    await hass.async_block_till_done()
    assert hass.states.get("sensor.sleep_climate_alex_tonight_s_plan").attributes["steps"][1]["temp"] == 112
    fake_bed(hass)
    r = entry.runtime_data.runner
    await hass.services.async_call("switch", "turn_on", {"entity_id": switch_id(hass)}, blocking=True)
    await hass.async_block_till_done(wait_background_tasks=True)
    for _ in range(2):  # to the end of the ease-down, the bed at its own top
        ends = step_ends(hass)
        hass.states.async_set(BED, "heat", {"hvac_modes": ["off", "heat"], "temperature": 109, "min_temp": 66,
                                            "max_temp": 109, "fan_modes": ["35%"]})
        await to(hass, freezer, ends + dt.timedelta(seconds=1))
    assert hass.states.get(PHASE).state == "early"
    assert [(o["key"], o["planned"], o["set"]) for o in r.observations] == [("warmup", 100, 109), ("ease", 109, 109)]
    # (the warm-up was turned up by hand in this test; the ease-down at the bed's top is as planned)
    assert not [o for o in r.observations if o["key"] == "ease" and o["set"] != o["planned"]]


async def test_recommended_keeps_the_program_in_use_as_your_biorhythm(hass: HomeAssistant, entry) -> None:  # noqa: F811
    """Choosing Recommended keeps the program you were running as your biorhythm, not an older copy of it."""
    rec = program.preset("warm_air", "°F")
    current = [dict(s, temp=s["temp"] + 2) for s in rec]
    older = [dict(s, temp=s["temp"] - 5) for s in rec]
    hass.config_entries.async_update_entry(entry, options={**entry.options, "program": current,
                                                           "program_source": "mine", "my_program": older})
    await hass.async_block_till_done()
    result = await hass.config_entries.options.async_init(entry.entry_id)
    result = await hass.config_entries.options.async_configure(result["flow_id"], {"next_step_id": "program"})
    await hass.config_entries.options.async_configure(result["flow_id"], {"source": "recommended"})
    await hass.async_block_till_done()
    assert entry.options["program_source"] == "recommended" and entry.options["my_program"] == current


async def test_turned_back_twice_and_the_plan_leaves_it_for_weeks(hass: HomeAssistant, entry,  # noqa: F811
                                                                  aioclient_mock, freezer: FrozenDateTimeFactory) -> None:
    """The plan cools the night after a warm-skin night; the sleeper turned the late night back up on two nights. The
    late night stays as they have it (and tonight's lines say so) for three weeks, also though nothing is turned back
    on those nights; then the plan may try again."""
    from .test_sick_plan import PLAN, oura, ready

    c, r = entry.runtime_data.coordinator, entry.runtime_data.runner
    today = START.date()
    oura(aioclient_mock, today, [ready(today, 0.45)])  # warm skin (not a fever): every night phase 2° cooler
    await c.async_refresh()
    await hass.async_block_till_done()
    late = {s["key"]: s for s in hass.states.get(PLAN).attributes["steps"]}["late"]
    assert late["temp"] == 78 and late["normal_temp"] == 80

    for k in (2, 1):  # the last two nights: planned 78, turned back up to 80
        night = (today - dt.timedelta(days=k)).isoformat()
        r.observations = learn.observe(r.observations, night, "late", 78, 80, 80)
    r._learned()
    await c.async_refresh()
    await hass.async_block_till_done()
    plan = hass.states.get(PLAN)
    steps = {s["key"]: s for s in plan.attributes["steps"]}
    assert steps["late"]["temp"] == 80 and steps["early"]["temp"] == 78  # the other phases still follow the ring
    assert "Late night not cooler than 80°: you turned it up on recent nights" in [
        ch["short"] for ch in plan.attributes["changes"]]
    assert "late night" not in plan.state

    # Two weeks of nights with nothing to turn back (the plan leaves the late night at 80): still left alone.
    for k in range(14):
        r.observations = learn.observe(r.observations, (today + dt.timedelta(days=k)).isoformat(), "late", 80, 80, 80)
    r._learned()
    freezer.move_to((START + dt.timedelta(days=14)).replace(tzinfo=PST))
    day = today + dt.timedelta(days=14)
    oura(aioclient_mock, day, [ready(day, 0.45)])
    await c.async_refresh()
    await hass.async_block_till_done()
    assert {s["key"]: s for s in hass.states.get(PLAN).attributes["steps"]}["late"]["temp"] == 80
    # Over three weeks after the last time: the plan may try again.
    freezer.move_to((START + dt.timedelta(days=22)).replace(tzinfo=PST))
    day = today + dt.timedelta(days=22)
    oura(aioclient_mock, day, [ready(day, 0.45)])
    await c.async_refresh()
    await hass.async_block_till_done()
    assert {s["key"]: s for s in hass.states.get(PLAN).attributes["steps"]}["late"]["temp"] == 78
