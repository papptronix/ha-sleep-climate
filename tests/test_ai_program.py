"""The AI program option: the AI designs the whole night (engine/ai_program.py, coordinator.py, runner.py)."""
from __future__ import annotations

import json

import pytest

from homeassistant.core import HomeAssistant, SupportsResponse
from homeassistant.exceptions import HomeAssistantError
from pytest_homeassistant_custom_component.common import async_mock_service

from custom_components.sleep_climate.engine import ai_program, program

from .test_init import entry, switch_id  # noqa: F401 - the fixture

PROFILE = {"normal": program.preset("warm_air", "°F"), "unit": "°F", "temp_min": 66, "temp_max": 104,
           "fan_min": 20, "fan_max": 50, "room_temp": 68.5}
STUDIES = [{"id": "1", "t": "Raymann et al. 2008", "u": "https://pubmed.ncbi.nlm.nih.gov/18192289/", "kind": "trial",
            "year": 2008, "title": "Skin deep", "finding": "Warmer skin cut wakefulness late in the night."},
           {"id": "2", "t": "Tassi & Muzet 2000", "u": "https://pubmed.ncbi.nlm.nih.gov/12531174/", "kind": "review",
            "year": 2000, "title": "Sleep inertia", "finding": "Waking from light sleep is less groggy."}]


def answer(**over) -> str:
    steps = {"warmup": {"temp": 102, "fan": 55, "minutes": 8}, "ease": {"temp": 91, "fan": 35, "minutes": 40},
             "early": {"temp": 78, "fan": 30, "minutes": 200}, "late": {"temp": 84, "fan": 30},
             "prewake": {"temp": 88, "fan": 30, "minutes": 35}, "wake": {"temp": 100, "fan": 50, "minutes": 10}}
    data = {"summary": "Cooler deep sleep, warmer late", "steps": steps,
            "reasons": [{"steps": ["late"], "short": "Warmer late night", "why": "You woke 4 times after 3 AM.",
                         "cite": [1]},
                        {"steps": ["prewake"], "short": "Gentler wake", "why": "You often wake from deep sleep.",
                         "cite": [2, 9]}],
            "note": "Your late nights were restless, so the bed stays warmer then [1], and wakes you gently [2]."}
    data.update(over)
    return json.dumps(data)


def test_parse_keeps_a_good_design_inside_the_limits() -> None:
    a = json.loads(answer())
    a["steps"]["early"]["temp"] = 60        # below the 66 limit
    a["steps"]["late"]["fan"] = 90          # above the night fan range
    a["steps"]["early"]["minutes"] = 999    # too long
    night = ai_program.parse("Here you go:\n```json\n" + json.dumps(a) + "\n```", PROFILE, STUDIES)
    by = {s["key"]: s for s in night["steps"]}
    assert [s["key"] for s in night["steps"]] == list(program.PHASES)
    assert by["early"]["temp"] == 66 and by["late"]["fan"] == 50 and by["early"]["minutes"] == 300
    assert by["warmup"]["fan"] == 55        # warm-up and wake may go above the night range
    assert by["late"]["minutes"] is None and by["early"]["normal_temp"] == 80
    assert night["summary"] == "Cooler deep sleep, warmer late"
    assert [r["t"] for r in night["changes"][1]["refs"]] == ["Tassi & Muzet 2000"]  # [9] isn't a study
    assert night["note"].endswith("[2].") and [r["id"] for r in night["note_refs"]] == ["1", "2"]


def test_bed_offline_limits_come_from_the_program() -> None:
    """An offline bed reports no limits (12-01: an offline BedJet broke the design with float(None)): a range around
    the sleeper's own program (its coolest 80 °F - 10, its warmest 100 °F + 5)."""
    prof = dict(PROFILE, temp_min=None, temp_max=None)
    assert ai_program.limits(prof) == (70.0, 105.0)
    a = json.loads(answer())
    a["steps"]["early"]["temp"] = 50
    night = ai_program.parse(json.dumps(a), prof, STUDIES)
    assert {s["key"]: s["temp"] for s in night["steps"]}["early"] == 70
    assert "70-105°F" in ai_program.prompt("Alex", [], {}, prof, STUDIES, "en")


def test_parse_celsius_rounds_to_half_degrees() -> None:
    prof = dict(PROFILE, unit="°C", temp_min=19, temp_max=40, normal=program.preset("warm_air", "°C"))
    steps = {k: dict(v, temp=26.3) for k, v in json.loads(answer())["steps"].items()}
    night = ai_program.parse(answer(steps=steps), prof, STUDIES)
    assert {s["temp"] for s in night["steps"]} == {26.5}


@pytest.mark.parametrize("bad", ["no json here", answer(steps={"warmup": {"temp": 100, "minutes": 5}}),
                                 answer(steps=dict(json.loads(answer())["steps"], early={"fan": 30, "minutes": 90}))])
def test_parse_refuses_an_unusable_answer(bad: str) -> None:
    with pytest.raises(ValueError):
        ai_program.parse(bad, PROFILE, STUDIES)


def test_prompt_has_the_nights_limits_and_studies() -> None:
    import datetime as dt

    start = dt.datetime(2026, 11, 30, 22, 30)
    nights = [{"day": "2026-12-01", "start": start, "end": start + dt.timedelta(hours=8), "latency": 12, "total": 430,
               "deep": 80, "rem": 100, "awake": 35, "late_awake": 20, "efficiency": 88, "hr": 55, "lowest_hr": 48,
               "hrv": 52, "phases": "4422111122223333"}]
    text = ai_program.prompt("Alex", nights, {"2026-12-01": {"temperature_deviation": 0.21}}, PROFILE, STUDIES, "en")
    assert "66-104°F" in text and "fan 20-50%" in text and "temp +0.21" in text
    assert "2026-12-01 from 22:30: 4422111122223333" in text and "[2] Tassi & Muzet 2000" in text
    assert "The bedroom is 68.5°F now." in text


def _bed_services(hass: HomeAssistant) -> None:
    for svc in ("set_temperature", "set_fan_mode", "set_hvac_mode"):
        async_mock_service(hass, "climate", svc)


async def _ai_mode(hass: HomeAssistant, e) -> None:
    hass.config_entries.async_update_entry(e, options={**e.options, "ai_task_entity": "ai_task.writer",
                                                       "ai_program": True})
    await hass.config_entries.async_reload(e.entry_id)  # as saving the settings does
    await hass.async_block_till_done(wait_background_tasks=True)


async def test_ai_designs_the_night(hass: HomeAssistant, entry, hass_ws_client) -> None:  # noqa: F811
    _bed_services(hass)
    ai = async_mock_service(hass, "ai_task", "generate_data", supports_response=SupportsResponse.ONLY,
                            response={"data": answer()})
    await _ai_mode(hass, entry)
    assert len(ai) == 1 and "design" in ai[0].data["task_name"]
    assert "Their nights" in ai[0].data["instructions"]
    plan = hass.states.get("sensor.sleep_climate_alex_tonight_s_plan")
    assert plan.attributes["ai_summary"] == "Cooler deep sleep, warmer late"
    await hass.services.async_call("switch", "turn_on", {"entity_id": switch_id(hass)}, blocking=True)
    await hass.async_block_till_done(wait_background_tasks=True)
    assert len(ai) == 1  # the note came with the design: no second call
    phase = hass.states.get("sensor.sleep_climate_alex_phase")
    assert phase.attributes["ai"] is True and phase.attributes["note_pending"] is False
    assert phase.attributes["summary"].startswith("AI: Cooler deep sleep")
    assert phase.attributes["note"].startswith("Your late nights were restless")
    assert phase.attributes["schedule"][0]["temp"] == 102
    client = await hass_ws_client(hass)
    await client.send_json_auto_id({"type": "sleep_climate/card", "entity_id": switch_id(hass)})
    run = (await client.receive_json())["result"]["run"]
    assert run["ai"] is True and run["ai_mode"] is True and run["ai_fallback"] is None
    assert [c["short"] for c in run["changes"]][:2] == ["Warmer late night", "Gentler wake"]
    assert run["normal_schedule"][0]["temp"] == 100  # the sleeper's own program, for the chart
    from custom_components.sleep_climate.const import DOMAIN

    cited = hass.data[DOMAIN]["studies"].data["cited"][entry.entry_id]
    assert run["note_refs"] and set(cited) == {r["id"] for r in run["note_refs"]}


async def test_ai_failure_runs_the_normal_program(hass: HomeAssistant, entry) -> None:  # noqa: F811
    _bed_services(hass)
    async_mock_service(hass, "ai_task", "generate_data", supports_response=SupportsResponse.ONLY,
                       raise_exception=HomeAssistantError("provider down"))
    await _ai_mode(hass, entry)
    await hass.services.async_call("switch", "turn_on", {"entity_id": switch_id(hass)}, blocking=True)
    await hass.async_block_till_done(wait_background_tasks=True)
    phase = hass.states.get("sensor.sleep_climate_alex_phase")
    assert phase.attributes["ai"] is False and phase.attributes["ai_fallback"].startswith("the AI failed")
    assert phase.attributes["schedule"][0]["temp"] == 100  # the normal warm-up
    assert hass.states.get(switch_id(hass)).state == "on"


async def test_ai_falls_back_to_your_stored_biorhythm(hass: HomeAssistant, entry, hass_ws_client) -> None:  # noqa: F811
    """AI biorhythm on over the recommended program, with your own biorhythm stored: when the AI has no night, your
    biorhythm runs, not the recommended program (owner 12-03), and the pop-up says so."""
    _bed_services(hass)
    async_mock_service(hass, "ai_task", "generate_data", supports_response=SupportsResponse.ONLY,
                       raise_exception=HomeAssistantError("provider down"))
    mine = [dict(s, temp=s["temp"] - 3) for s in program.preset("warm_air", "°F")]
    hass.config_entries.async_update_entry(entry, options={**entry.options, "program": program.preset("warm_air", "°F"),
                                                           "program_source": "recommended", "my_program": mine})
    await _ai_mode(hass, entry)
    assert entry.runtime_data.coordinator.base_program() == (mine, "mine")
    await hass.services.async_call("switch", "turn_on", {"entity_id": switch_id(hass)}, blocking=True)
    await hass.async_block_till_done(wait_background_tasks=True)
    client = await hass_ws_client(hass)
    await client.send_json_auto_id({"type": "sleep_climate/card", "entity_id": switch_id(hass)})
    run = (await client.receive_json())["result"]["run"]
    assert run["ai"] is False and run["program_source"] == "mine"
    assert run["normal_schedule"][0]["temp"] == 97  # your warm-up, not the recommended 100


async def test_ai_missing_reason_is_a_few_words(hass: HomeAssistant, entry) -> None:  # noqa: F811
    """No AI night because the ring hasn't synced: says since when."""
    from homeassistant.util import dt as dt_util

    await _ai_mode(hass, entry)
    c = entry.runtime_data.coordinator
    c.ai, c.ai_error = None, None
    now = dt_util.as_local(dt_util.utcnow()).replace(year=2026, month=12, day=3, hour=8)
    c._ai_inputs = ([{"day": "2026-11-29"}], {}, {}, now.date())
    assert c.ai_missing_reason(now) == "no new Oura night since Nov 29"
    c._ai_inputs = ([{"day": "2026-12-02"}], {}, {}, now.date())
    assert c.ai_missing_reason(now) == "not designed yet"


async def test_choose_the_ai_biorhythm(hass: HomeAssistant, entry) -> None:  # noqa: F811
    """Night program > AI biorhythm: on, with the AI task there is picked for it; clearing the AI task while it's on
    isn't allowed."""
    from homeassistant.helpers import entity_registry as er

    er.async_get(hass).async_get_or_create("ai_task", "anthropic", "t1", suggested_object_id="writer")
    hass.states.async_set("ai_task.writer", "unknown")
    result = await hass.config_entries.options.async_init(entry.entry_id)
    result = await hass.config_entries.options.async_configure(result["flow_id"], {"next_step_id": "program"})
    result = await hass.config_entries.options.async_configure(result["flow_id"], {"source": "ai"})
    # A warning first: whose data, to which provider
    assert result["step_id"] == "ai_confirm" and result["menu_options"] == ["ai_on", "init"]
    assert result["description_placeholders"] == {"provider": "Claude (Anthropic)", "name": "Alex"}
    result = await hass.config_entries.options.async_configure(result["flow_id"], {"next_step_id": "init"})  # Cancel
    assert result["step_id"] == "init" and not result["description_placeholders"]["saved"]
    assert not entry.options.get("ai_program")
    result = await hass.config_entries.options.async_configure(result["flow_id"], {"next_step_id": "program"})
    result = await hass.config_entries.options.async_configure(result["flow_id"], {"source": "ai"})
    result = await hass.config_entries.options.async_configure(result["flow_id"], {"next_step_id": "ai_on"})
    assert result["type"] == "menu" and result["step_id"] == "init"
    await hass.async_block_till_done()
    assert entry.options["ai_program"] is True and entry.options["ai_task_entity"] == "ai_task.writer"
    result = await hass.config_entries.options.async_init(entry.entry_id)
    result = await hass.config_entries.options.async_configure(result["flow_id"], {"next_step_id": "summary"})
    result = await hass.config_entries.options.async_configure(result["flow_id"], {"popup": True, "popup_to": "starter"})
    assert result["errors"] == {"ai_task_entity": "ai_program_needs_task"}


async def test_start_asks_the_ai_again_after_a_failure(hass: HomeAssistant, entry) -> None:  # noqa: F811
    """The design failed (the AI was down): a start doesn't wait out the 2-hour retry, it asks again at once."""
    _bed_services(hass)
    calls = []

    async def generate(call):
        calls.append(call)
        if len(calls) == 1:
            raise HomeAssistantError("provider down")
        return {"data": answer()}

    hass.services.async_register("ai_task", "generate_data", generate, supports_response=SupportsResponse.ONLY)
    await _ai_mode(hass, entry)
    assert len(calls) == 1
    phase = hass.states.get("sensor.sleep_climate_alex_phase")
    await hass.services.async_call("switch", "turn_on", {"entity_id": switch_id(hass)}, blocking=True)
    await hass.async_block_till_done(wait_background_tasks=True)
    assert len(calls) == 2
    phase = hass.states.get("sensor.sleep_climate_alex_phase")
    assert phase.attributes["ai"] is True and phase.attributes["schedule"][0]["temp"] == 102


async def test_failed_design_says_when_it_tries_again(hass: HomeAssistant, entry) -> None:  # noqa: F811
    _bed_services(hass)
    async_mock_service(hass, "ai_task", "generate_data", supports_response=SupportsResponse.ONLY,
                       raise_exception=HomeAssistantError("provider down"))
    await _ai_mode(hass, entry)
    await hass.services.async_call("switch", "turn_on", {"entity_id": switch_id(hass)}, blocking=True)
    await hass.async_block_till_done(wait_background_tasks=True)
    fallback = hass.states.get("sensor.sleep_climate_alex_phase").attributes["ai_fallback"]
    assert fallback.startswith("the AI failed, retry at ")


async def test_a_new_version_retries_a_failed_design(hass: HomeAssistant, entry) -> None:  # noqa: F811
    """A failure recorded by an older version (whose bug may be fixed) doesn't hold the next try."""
    from custom_components.sleep_climate.const import DOMAIN  # noqa: F401
    _bed_services(hass)
    async_mock_service(hass, "ai_task", "generate_data", supports_response=SupportsResponse.ONLY,
                       raise_exception=HomeAssistantError("provider down"))
    await _ai_mode(hass, entry)
    c = entry.runtime_data.coordinator
    assert c.ai_retry_at() is not None
    c.ai["failed_version"] = "0.0.1"
    assert c.ai_retry_at() is None
