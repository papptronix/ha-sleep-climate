"""The sick plan inside Home Assistant: the ring turns it on, the way back to the regular plan, and the night it runs."""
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


def status(hass: HomeAssistant) -> dict | None:
    """What the plan sensor says of the sick plan: None while the ring shows no fever-like night."""
    return hass.states.get(PLAN).attributes["sick_plan"]


async def ill(hass: HomeAssistant, entry, aioclient_mock: AiohttpClientMocker) -> None:  # noqa: F811
    """The ring's newest night was fever-like."""
    oura(aioclient_mock, START.date(), [ready(START.date(), 1.4)], breath=16.6, lowest_hr=58)
    await entry.runtime_data.coordinator.async_refresh()
    await hass.async_block_till_done(wait_background_tasks=True)


async def regular(hass: HomeAssistant, on: bool = True) -> None:
    await hass.services.async_call(DOMAIN, "regular_plan", {"entity_id": switch_id(hass), **({} if on else {"regular": False})},
                                   blocking=True)
    await hass.async_block_till_done(wait_background_tasks=True)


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


async def test_the_sick_night(hass: HomeAssistant, entry, aioclient_mock: AiohttpClientMocker) -> None:  # noqa: F811
    """After a fever-like night: the sleeper's own program with a longer warm start, cooler deep-sleep hours and late
    night with more air, and no burst at wake-up. There is no switch for it."""
    bed_services(hass)
    note = async_mock_service(hass, "ai_task", "generate_data", supports_response=SupportsResponse.ONLY,
                              response={"data": "A note."})
    hass.config_entries.async_update_entry(entry, options={**entry.options, "ai_task_entity": "ai_task.writer"})
    started = []
    hass.bus.async_listen("sleep_climate_started", started.append)
    assert [s.entity_id for s in hass.states.async_all("switch")] == [switch_id(hass)]
    assert status(hass) is None
    await regular(hass)  # nothing to choose: nothing is remembered
    assert entry.runtime_data.coordinator._regular == {}

    await ill(hass, entry, aioclient_mock)
    plan = hass.states.get(PLAN)
    assert plan.state == "Sick plan · deep-sleep hours -3°, late night -3°"
    assert plan.attributes["facts"]["sick"]["since"] == START.date().isoformat()

    await turn(hass, switch_id(hass), True)
    s = schedule(hass)
    assert s["warmup"]["minutes"] == 20 and s["warmup"]["temp"] == 100  # the warm start, longer
    assert (s["ease"]["temp"], s["prewake"]["temp"]) == (90, 83)  # as they set them
    assert (s["early"]["temp"], s["early"]["fan"]) == (77, 50) and (s["late"]["temp"], s["late"]["fan"]) == (77, 50)
    assert (s["wake"]["temp"], s["wake"]["fan"]) == (83, 35)  # no burst: as it was before waking
    phase = hass.states.get(PHASE)
    assert phase.attributes["sick"] is True and phase.attributes["plan_used"] is True
    assert [c["key"] for c in phase.attributes["changes"]] == ["sick"]
    assert phase.attributes["changes"][0]["why"].startswith("The sick plan is on because your ring showed a fever-like night")
    assert phase.attributes["end"].startswith("2026-11-19T06:40")  # the morning is the usual one
    assert started[-1].data["sick"] is True
    assert not note and phase.attributes["note_pending"] is False  # the plan says it all: no AI note
    assert hass.states.get(switch_id(hass)).attributes["sick"] is True


async def test_on_by_itself_and_the_regular_plan_for_an_illness(hass: HomeAssistant, entry,  # noqa: F811
                                                                aioclient_mock: AiohttpClientMocker,
                                                                freezer: FrozenDateTimeFactory) -> None:
    """A fever-like night turns the sick plan on. Back to the regular plan holds for that illness, through more
    fever-like nights and a restart; the next illness turns the sick plan on again."""
    bed_services(hass)
    c = entry.runtime_data.coordinator
    today = START.date()
    await ill(hass, entry, aioclient_mock)
    assert status(hass) == {"on": True, "since": today.isoformat(),
                            "signs": "skin temperature +1.4 °C, breathing +2.1/min, lowest heart rate +10 bpm"}
    plan = hass.states.get(PLAN)
    assert plan.state.startswith("Sick plan") and plan.attributes["facts"]["fever_like_nights"] == [today.isoformat()]
    why = plan.attributes["changes"][0]["why"]
    assert "(skin temperature +1.4 °C" in why and "ends by itself" in why and "regular plan" in why

    await regular(hass)
    assert status(hass)["on"] is False and not hass.states.get(PLAN).state.startswith("Sick plan")
    assert entry.runtime_data.runner.preview(dt_util.now())["sick"] is None
    await c.async_refresh()
    await hass.async_block_till_done()
    assert status(hass)["on"] is False
    await regular(hass, False)  # the sick plan after all
    assert status(hass)["on"] is True and hass.states.get(PLAN).state.startswith("Sick plan")
    await regular(hass)

    days = [today + dt.timedelta(days=k) for k in range(5)]
    skins = [1.4, 1.2, 0.1, 1.1]

    async def night(k: int, upto: int | None = None) -> None:
        freezer.move_to((START + dt.timedelta(days=k)).replace(tzinfo=PST))
        oura(aioclient_mock, days[k], [ready(d, s) for d, s in zip(days[:k + 1], skins)])
        await hass.config_entries.async_reload(entry.entry_id)  # (what was chosen is saved)
        await hass.async_block_till_done(wait_background_tasks=True)

    c._save_sick()
    await c._sick_store.async_save({"ring": c.ring, "regular": c._regular})
    await night(1)  # a second fever-like night: the same illness
    assert status(hass)["on"] is False
    c = entry.runtime_data.coordinator
    assert c._regular["night"] == days[1].isoformat()
    await c._sick_store.async_save({"ring": c.ring, "regular": c._regular})
    await night(2)  # a clear one: over
    assert status(hass) is None and entry.runtime_data.coordinator._regular == {}
    await night(3)  # and ill again
    assert status(hass)["on"] is True and status(hass)["since"] == days[3].isoformat()


async def test_when_an_illness_is_over(hass: HomeAssistant, entry) -> None:  # noqa: F811
    c = entry.runtime_data.coordinator
    now = START.replace(tzinfo=PST)

    def after(night: str, since: str) -> dict:
        c._regular = {"at": "2026-11-10T22:00:00-08:00", "night": "2026-11-10"}
        c.ring = {"sick": True, "night": night, "since": since, "ended": f"{night}T06:30:00-08:00"}
        c._follow_illness(now)
        return c._regular

    assert after("2026-11-11", "2026-11-09")["night"] == "2026-11-11"
    assert after("2026-11-14", "2026-11-10")["night"] == "2026-11-14"  # the ring wasn't worn in between
    assert after("2026-11-13", "2026-11-13") == {}  # a clear night in between that was synced together with this one
    assert after("2026-11-18", "2026-11-10") == {}  # over a week later
    c._regular = {"at": "nonsense"}
    c._follow_illness(now)
    assert c._regular == {}


async def test_the_old_switch_and_setting_are_gone_after_the_upgrade(hass: HomeAssistant, entry,  # noqa: F811
                                                                    aioclient_mock: AiohttpClientMocker) -> None:
    """Up to 0.7: a switch entity, a setting, and the switch's word in the store. None of them counts any more."""
    await ill(hass, entry, aioclient_mock)
    c = entry.runtime_data.coordinator
    assert await hass.config_entries.async_unload(entry.entry_id)
    reg = er.async_get(hass)
    old = reg.async_get_or_create("switch", DOMAIN, "oura-user-1_sick_plan", config_entry=entry,
                                  suggested_object_id="sleep_climate_alex_sick_plan")
    hass.config_entries.async_update_entry(entry, options={**entry.options, "sick_auto": False})
    await c._sick_store.async_save({"ring": c.ring, "override": {"mode": "off", "at": dt_util.now().isoformat()}})
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done(wait_background_tasks=True)
    assert reg.async_get(old.entity_id) is None and hass.states.get(old.entity_id) is None
    assert "sick_auto" not in entry.options
    assert status(hass)["on"] is True and hass.states.get(PLAN).state.startswith("Sick plan")
    result = await hass.config_entries.options.async_init(entry.entry_id)
    result = await hass.config_entries.options.async_configure(result["flow_id"], {"next_step_id": "limits"})
    assert "sick_auto" not in result["data_schema"].schema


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
    assert status(hass)["on"] is True
    # (The night ended at 06:30: its verdict counts for 32 hours, into the next afternoon.)
    assert c.ring_sick(dt.datetime(2026, 11, 19, 14, 29, tzinfo=PST))
    assert not c.ring_sick(dt.datetime(2026, 11, 19, 14, 31, tzinfo=PST))
    aioclient_mock.clear_requests()
    aioclient_mock.get(OURA_API + "sleep", status=503)  # Oura is down
    freezer.move_to((START + dt.timedelta(days=1)).replace(tzinfo=PST))  # the next evening
    await c.async_refresh()
    await hass.async_block_till_done()
    assert c.last_update_success is False and status(hass) is None
    assert entry.runtime_data.runner.preview(dt_util.now())["sick"] is None  # a start now runs the normal program
    oura(aioclient_mock, today, [ready(today, 1.4)])  # back, with no newer night
    await c.async_refresh()
    await hass.async_block_till_done()
    assert status(hass) is None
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
    assert status(hass)["on"] is True

    # 07:30 the next morning: the ring has synced a new, clear night that ended at 06:30.
    freezer.move_to(dt.datetime(2026, 11, 19, 7, 30, tzinfo=PST))
    oura(aioclient_mock, nxt, [ready(today, 1.4), ready(nxt, 0.1)])
    await c.async_refresh()
    await hass.async_block_till_done()
    assert status(hass)["on"] is True and status(hass)["since"] == today.isoformat()
    assert hass.states.get(PLAN).state.startswith("Sick plan")
    assert entry.runtime_data.runner.preview(dt_util.now())["sick"]  # a start now runs the sick night
    # Three hours after it ended the new night is read: clear, so the sick plan is over.
    freezer.move_to(dt.datetime(2026, 11, 19, 9, 31, tzinfo=PST))
    await c.async_refresh()
    await hass.async_block_till_done()
    assert status(hass) is None
    assert not hass.states.get(PLAN).state.startswith("Sick plan")
    assert entry.runtime_data.runner.preview(dt_util.now())["sick"] is None


async def test_back_to_the_regular_plan_while_the_program_runs(hass: HomeAssistant, entry,  # noqa: F811
                                                              aioclient_mock: AiohttpClientMocker,
                                                              freezer: FrozenDateTimeFactory) -> None:
    """In the night: the program that is running changes over, from the step running now on."""
    temps, fans, _ = bed_services(hass)
    await ill(hass, entry, aioclient_mock)
    await turn(hass, switch_id(hass), True)
    fake_bed(hass, "heat")
    before = hass.states.get(PHASE).attributes
    assert before["sick"] is True
    freezer.tick(dt.timedelta(hours=2))
    async_fire_time_changed(hass)
    await hass.async_block_till_done(wait_background_tasks=True)
    assert hass.states.get(PHASE).state == "early" and temps[-1].data["temperature"] == 77

    await regular(hass)
    phase = hass.states.get(PHASE)
    assert phase.state == "early" and phase.attributes["sick"] is False
    assert temps[-1].data["temperature"] == 80 and fans[-1].data["fan_mode"] == "35%"
    assert (phase.attributes["started"], phase.attributes["end"]) == (before["started"], before["end"])
    assert hass.states.get(switch_id(hass)).state == "on"
    sent = len(temps)
    await regular(hass)  # already: nothing is sent again
    assert len(temps) == sent

    await regular(hass, False)
    assert hass.states.get(PHASE).attributes["sick"] is True and temps[-1].data["temperature"] == 77
    assert fans[-1].data["fan_mode"] == "50%"


async def test_no_ai_night_and_nothing_learned_while_sick(hass: HomeAssistant, entry,  # noqa: F811
                                                         aioclient_mock: AiohttpClientMocker,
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
    await ill(hass, entry, aioclient_mock)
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
