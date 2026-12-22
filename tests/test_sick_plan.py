"""The sick plan inside Home Assistant: the switch, the ring turning it on, and the night it runs."""
from __future__ import annotations

import datetime as dt

from freezegun.api import FrozenDateTimeFactory

from homeassistant.core import HomeAssistant, SupportsResponse
from homeassistant.helpers import entity_registry as er
from homeassistant.util import dt as dt_util
from pytest_homeassistant_custom_component.common import async_fire_time_changed, async_mock_service
from pytest_homeassistant_custom_component.test_util.aiohttp import AiohttpClientMocker

from custom_components.sleep_climate.const import DOMAIN, OURA_API

from .conftest import oura_history
from .test_ai_program import answer
from .test_init import BED, START, entry, fake_bed, switch_id  # noqa: F401 - the fixture

PST = dt.timezone(dt.timedelta(hours=-8))
PLAN = "sensor.sleep_climate_alex_tonight_s_plan"
PHASE = "sensor.sleep_climate_alex_phase"


def sick_switch(hass: HomeAssistant) -> str:
    return er.async_get(hass).async_get_entity_id("switch", DOMAIN, "oura-user-1_sick_plan")


def bed_services(hass: HomeAssistant):
    return [async_mock_service(hass, "climate", s) for s in ("set_temperature", "set_fan_mode", "set_hvac_mode")]


def oura(aioclient_mock: AiohttpClientMocker, today: dt.date, readiness: list[dict], **last) -> None:
    """What Oura answers from now on: the nights up to `today` (the last one with `last`'s changes) and `readiness`."""
    aioclient_mock.clear_requests()
    aioclient_mock.get(OURA_API + "sleep", json={"data": oura_history(today, **last), "next_token": None})
    aioclient_mock.get(OURA_API + "daily_readiness", json={"data": readiness, "next_token": None})
    aioclient_mock.get(OURA_API + "personal_info", json={"id": "oura-user-1"})


def ready(day: dt.date, skin: float) -> dict:
    return {"day": day.isoformat(), "score": 60, "temperature_deviation": skin, "temperature_trend_deviation": 0.2,
            "contributors": {}}


def schedule(hass: HomeAssistant) -> dict[str, dict]:
    return {s["key"]: s for s in hass.states.get(PHASE).attributes["schedule"]}


async def turn(hass: HomeAssistant, entity: str, on: bool) -> None:
    await hass.services.async_call("switch", "turn_on" if on else "turn_off", {"entity_id": entity}, blocking=True)
    await hass.async_block_till_done(wait_background_tasks=True)


async def test_switched_on_by_hand(hass: HomeAssistant, entry, freezer: FrozenDateTimeFactory) -> None:  # noqa: F811
    """The first evening of an illness (the ring can't know yet): the switch turns the sick plan on for tonight. The
    night is the sleeper's own program with a longer warm start, cooler deep-sleep hours and late night with more
    air, and no burst at wake-up. By noon the ring decides again."""
    bed_services(hass)
    note = async_mock_service(hass, "ai_task", "generate_data", supports_response=SupportsResponse.ONLY,
                              response={"data": "A note."})
    hass.config_entries.async_update_entry(entry, options={**entry.options, "ai_task_entity": "ai_task.writer"})
    started = []
    hass.bus.async_listen("sleep_climate_started", started.append)
    sw = sick_switch(hass)
    assert hass.states.get(sw).state == "off" and hass.states.get(sw).attributes["source"] is None

    await turn(hass, sw, True)
    st = hass.states.get(sw)
    assert st.state == "on" and st.attributes["source"] == "manual"
    assert st.attributes["until"] == "2026-11-19T12:00:00-08:00" and st.attributes["ring_fever_like"] is False
    plan = hass.states.get(PLAN)
    assert plan.state == "Sick plan · deep-sleep hours -3°, late night -3°"
    assert plan.attributes["facts"]["sick"] == {"source": "manual"}

    await turn(hass, switch_id(hass), True)
    s = schedule(hass)
    assert s["warmup"]["minutes"] == 20 and s["warmup"]["temp"] == 100  # the warm start, longer
    assert (s["ease"]["temp"], s["prewake"]["temp"]) == (90, 83)  # as they set them
    assert (s["early"]["temp"], s["early"]["fan"]) == (77, 50) and (s["late"]["temp"], s["late"]["fan"]) == (77, 50)
    assert (s["wake"]["temp"], s["wake"]["fan"]) == (83, 35)  # no burst: as it was before waking
    phase = hass.states.get(PHASE)
    assert phase.attributes["sick"] is True and phase.attributes["plan_used"] is True
    assert [c["key"] for c in phase.attributes["changes"]] == ["sick"]
    assert phase.attributes["changes"][0]["why"].startswith("You turned the sick plan on: ")
    assert phase.attributes["end"].startswith("2026-11-19T06:40")  # the morning is the usual one
    assert started[-1].data["sick"] is True
    assert not note and phase.attributes["note_pending"] is False  # the plan says it all: no AI note
    assert hass.states.get(switch_id(hass)).attributes["sick"] is True

    freezer.move_to(dt.datetime(2026, 11, 19, 12, 0, 1, tzinfo=PST))
    async_fire_time_changed(hass)
    await hass.async_block_till_done(wait_background_tasks=True)
    assert hass.states.get(sw).state == "off"
    assert not hass.states.get(PLAN).state.startswith("Sick plan")


async def test_the_ring_turns_it_on_and_off(hass: HomeAssistant, entry, aioclient_mock: AiohttpClientMocker,  # noqa: F811
                                            freezer: FrozenDateTimeFactory) -> None:
    """A fever-like night on the ring: the sick plan is on by itself that evening. Switched off, it stays off for
    that illness; a clear night ends it either way."""
    bed_services(hass)
    c = entry.runtime_data.coordinator
    today = START.date()
    oura(aioclient_mock, today, [ready(today, 1.4)], breath=16.6, lowest_hr=58)
    await c.async_refresh()
    await hass.async_block_till_done()
    sw = sick_switch(hass)
    st = hass.states.get(sw)
    assert st.state == "on" and st.attributes["source"] == "ring" and st.attributes["since"] == today.isoformat()
    assert st.attributes["signs"] == "skin temperature +1.4 °C, breathing +2.1/min, lowest heart rate +10 bpm"
    plan = hass.states.get(PLAN)
    assert plan.state.startswith("Sick plan") and plan.attributes["facts"]["fever_like_nights"] == [today.isoformat()]
    why = plan.attributes["changes"][0]["why"]
    assert why.startswith("Your ring showed a fever-like night (skin temperature +1.4 °C") and "ends by itself" in why

    # Switched off while the ring says ill: off, and the next reading of the ring doesn't turn it back on.
    await turn(hass, sw, False)
    st = hass.states.get(sw)
    assert st.state == "off" and st.attributes["ring_fever_like"] is True
    assert not hass.states.get(PLAN).state.startswith("Sick plan")
    await c.async_refresh()
    await hass.async_block_till_done()
    assert hass.states.get(sw).state == "off"
    # Back on by the switch: following the ring again.
    await turn(hass, sw, True)
    assert hass.states.get(sw).attributes["source"] == "ring"
    await turn(hass, sw, False)

    # The next night is a second fever-like one: still off (the same illness).
    freezer.move_to((START + dt.timedelta(days=1)).replace(tzinfo=PST))
    oura(aioclient_mock, today + dt.timedelta(days=1), [ready(today, 1.4), ready(today + dt.timedelta(days=1), 1.2)])
    await c.async_refresh()
    await hass.async_block_till_done()
    assert hass.states.get(sw).state == "off" and hass.states.get(sw).attributes["ring_fever_like"] is True
    # A clear night: over. The next fever-like night turns the sick plan on again.
    freezer.move_to((START + dt.timedelta(days=2)).replace(tzinfo=PST))
    days = [today + dt.timedelta(days=k) for k in range(3)]
    oura(aioclient_mock, days[2], [ready(days[0], 1.4), ready(days[1], 1.2), ready(days[2], 0.1)])
    await c.async_refresh()
    await hass.async_block_till_done()
    assert hass.states.get(sw).state == "off" and hass.states.get(sw).attributes["ring_fever_like"] is False
    assert c._sick == {}
    freezer.move_to((START + dt.timedelta(days=3)).replace(tzinfo=PST))
    days.append(today + dt.timedelta(days=3))
    oura(aioclient_mock, days[3], [ready(days[0], 1.4), ready(days[1], 1.2), ready(days[2], 0.1), ready(days[3], 1.1)])
    await c.async_refresh()
    await hass.async_block_till_done()
    st = hass.states.get(sw)
    assert st.state == "on" and st.attributes["since"] == days[3].isoformat()


async def test_the_ring_only_counts_while_it_is_last_night(hass: HomeAssistant, entry,  # noqa: F811
                                                           aioclient_mock: AiohttpClientMocker,
                                                           freezer: FrozenDateTimeFactory) -> None:
    """A ring that hasn't synced since a fever-like night doesn't keep the sick plan on for days; nor does Oura being
    out of reach."""
    c = entry.runtime_data.coordinator
    today = START.date()
    oura(aioclient_mock, today, [ready(today, 1.4)])
    await c.async_refresh()
    await hass.async_block_till_done()
    assert hass.states.get(sick_switch(hass)).state == "on"
    # (The night ended at 06:30: its verdict counts for 32 hours, into the next afternoon.)
    assert c.ring_sick(dt.datetime(2026, 11, 19, 14, 29, tzinfo=PST))
    assert not c.ring_sick(dt.datetime(2026, 11, 19, 14, 31, tzinfo=PST))
    aioclient_mock.clear_requests()
    aioclient_mock.get(OURA_API + "sleep", status=503)  # Oura is down
    freezer.move_to((START + dt.timedelta(days=1)).replace(tzinfo=PST))  # the next evening
    await c.async_refresh()
    await hass.async_block_till_done()
    assert c.last_update_success is False and hass.states.get(sick_switch(hass)).state == "off"
    assert entry.runtime_data.runner.preview(dt_util.now())["sick"] is None  # a start now runs the normal program
    oura(aioclient_mock, today, [ready(today, 1.4)])  # back, with no newer night
    await c.async_refresh()
    await hass.async_block_till_done()
    assert hass.states.get(sick_switch(hass)).state == "off"
    assert not hass.states.get(PLAN).state.startswith("Sick plan")


async def test_the_morning_after_a_fever_like_night(hass: HomeAssistant, entry,  # noqa: F811
                                                    aioclient_mock: AiohttpClientMocker,
                                                    freezer: FrozenDateTimeFactory) -> None:
    """Back to bed the morning after a fever-like night: the new night has ended but isn't read yet (it might still
    be going), so the night before still counts and the sick plan stays on. Once the new night is read, it decides."""
    c = entry.runtime_data.coordinator
    today = START.date()
    nxt = today + dt.timedelta(days=1)
    oura(aioclient_mock, today, [ready(today, 1.4)])
    await c.async_refresh()
    await hass.async_block_till_done()
    sw = sick_switch(hass)
    assert hass.states.get(sw).state == "on"

    # 07:30 the next morning: the ring has synced a new, clear night that ended at 06:30.
    freezer.move_to(dt.datetime(2026, 11, 19, 7, 30, tzinfo=PST))
    oura(aioclient_mock, nxt, [ready(today, 1.4), ready(nxt, 0.1)])
    await c.async_refresh()
    await hass.async_block_till_done()
    st = hass.states.get(sw)
    assert st.state == "on" and st.attributes["source"] == "ring" and st.attributes["since"] == today.isoformat()
    assert hass.states.get(PLAN).state.startswith("Sick plan")
    assert entry.runtime_data.runner.preview(dt_util.now())["sick"]  # a start now runs the sick night
    # Three hours after it ended the new night is read: clear, so the sick plan is over.
    freezer.move_to(dt.datetime(2026, 11, 19, 9, 31, tzinfo=PST))
    await c.async_refresh()
    await hass.async_block_till_done()
    st = hass.states.get(sw)
    assert st.state == "off" and st.attributes["ring_fever_like"] is False
    assert not hass.states.get(PLAN).state.startswith("Sick plan")
    assert entry.runtime_data.runner.preview(dt_util.now())["sick"] is None


async def test_switched_while_the_program_runs(hass: HomeAssistant, entry, freezer: FrozenDateTimeFactory) -> None:  # noqa: F811
    """Feeling ill in the night: the switch changes the program that is running, from the step running now on."""
    temps, fans, _ = bed_services(hass)
    await turn(hass, switch_id(hass), True)
    fake_bed(hass, "heat")
    before = hass.states.get(PHASE).attributes
    freezer.tick(dt.timedelta(hours=2))
    async_fire_time_changed(hass)
    await hass.async_block_till_done(wait_background_tasks=True)
    assert hass.states.get(PHASE).state == "early" and temps[-1].data["temperature"] == 80

    await turn(hass, sick_switch(hass), True)
    phase = hass.states.get(PHASE)
    assert phase.state == "early" and phase.attributes["sick"] is True
    assert temps[-1].data["temperature"] == 77 and fans[-1].data["fan_mode"] == "50%"
    assert (phase.attributes["started"], phase.attributes["end"]) == (before["started"], before["end"])
    assert hass.states.get(switch_id(hass)).state == "on"
    sent = len(temps)
    await turn(hass, sick_switch(hass), True)  # on already: nothing is sent again
    assert len(temps) == sent

    await turn(hass, sick_switch(hass), False)
    phase = hass.states.get(PHASE)
    assert phase.attributes["sick"] is False and temps[-1].data["temperature"] == 80
    assert fans[-1].data["fan_mode"] == "35%"


async def test_no_ai_night_and_nothing_learned_while_sick(hass: HomeAssistant, entry,  # noqa: F811
                                                         freezer: FrozenDateTimeFactory) -> None:
    """The AI's night gives way to the sick plan, no design is asked for meanwhile, and the sleeper's own changes on a
    sick night don't count as how they like it."""
    bed_services(hass)
    ai = async_mock_service(hass, "ai_task", "generate_data", supports_response=SupportsResponse.ONLY,
                            response={"data": answer()})
    hass.config_entries.async_update_entry(entry, options={**entry.options, "ai_task_entity": "ai_task.writer",
                                                           "ai_program": True})
    await hass.config_entries.async_reload(entry.entry_id)
    await hass.async_block_till_done(wait_background_tasks=True)
    assert len(ai) == 1 and entry.runtime_data.coordinator.ai_night(START.replace(tzinfo=PST))
    await turn(hass, sick_switch(hass), True)
    await turn(hass, switch_id(hass), True)
    phase = hass.states.get(PHASE)
    assert phase.attributes["sick"] is True and phase.attributes["ai"] is False
    assert phase.attributes["ai_fallback"] is None and "AI" not in phase.attributes["summary"]
    assert schedule(hass)["early"]["temp"] == 77  # their own 80, not the AI's 78
    assert len(ai) == 1  # no note either

    runner = entry.runtime_data.runner
    for _ in range(3):  # to the end of the deep-sleep hours, the bed turned up to 86 by hand
        ends = hass.states.get(PHASE).attributes["step_ends"]
        hass.states.async_set(BED, "heat", {"hvac_modes": ["off", "heat"], "temperature": 86, "min_temp": 66,
                                            "max_temp": 109, "fan_modes": ["35%", "50%"]})
        freezer.move_to(dt.datetime.fromisoformat(ends) + dt.timedelta(seconds=1))
        async_fire_time_changed(hass)
        await hass.async_block_till_done(wait_background_tasks=True)
    assert hass.states.get(PHASE).state == "late" and runner.observations == []


async def test_the_rings_part_can_be_turned_off(hass: HomeAssistant, entry, aioclient_mock: AiohttpClientMocker  # noqa: F811
                                                ) -> None:
    """The setting (Limits): without it a fever-like night doesn't turn the sick plan on; the switch still does."""
    result = await hass.config_entries.options.async_init(entry.entry_id)
    result = await hass.config_entries.options.async_configure(result["flow_id"], {"next_step_id": "limits"})
    assert result["data_schema"]({"length": 480, "fan_min": 20, "fan_max": 50})["sick_auto"] is True  # on by itself
    result = await hass.config_entries.options.async_configure(
        result["flow_id"], {"length": 480, "fan_min": 20, "fan_max": 50, "sick_auto": False})
    assert result["type"] == "menu" and entry.options["sick_auto"] is False
    await hass.async_block_till_done(wait_background_tasks=True)  # (saving reloads the sleeper)
    c = entry.runtime_data.coordinator
    today = START.date()
    oura(aioclient_mock, today, [ready(today, 1.4)], breath=16.6, lowest_hr=58)
    await c.async_refresh()
    await hass.async_block_till_done()
    sw = sick_switch(hass)
    st = hass.states.get(sw)
    assert st.state == "off" and st.attributes["ring_fever_like"] is True  # (what the ring says is still shown)
    assert not hass.states.get(PLAN).state.startswith("Sick plan")
    assert hass.states.get(PLAN).attributes["facts"]["fever_like_nights"] == [today.isoformat()]

    await turn(hass, sw, True)
    st = hass.states.get(sw)
    assert st.state == "on" and st.attributes["source"] == "manual" and st.attributes["until"]
    assert hass.states.get(PLAN).state.startswith("Sick plan")
    await turn(hass, sw, False)
    assert hass.states.get(sw).state == "off" and c._sick == {}  # nothing left to remember
