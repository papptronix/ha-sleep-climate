"""The AI program option: the AI designs the whole night (engine/ai_program.py, coordinator.py, runner.py)."""
from __future__ import annotations

import json

import pytest

from homeassistant.core import HomeAssistant, SupportsResponse
from homeassistant.exceptions import HomeAssistantError
from pytest_homeassistant_custom_component.common import async_mock_service

from custom_components.sleep_climate.engine import ai_program, program, words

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
    a["steps"]["early"]["temp"] = 60        # far below their own 80
    a["steps"]["late"]["fan"] = 90          # above the night fan range
    a["steps"]["early"]["minutes"] = 999    # too long
    a["steps"]["wake"]["minutes"] = 25      # the wake burst keeps the sleeper's own length (a best wake-up is timed for it)
    night = ai_program.parse("Here you go:\n```json\n" + json.dumps(a) + "\n```", PROFILE, STUDIES)
    by = {s["key"]: s for s in night["steps"]}
    assert [s["key"] for s in night["steps"]] == list(program.PHASES)
    assert by["early"]["temp"] == 74 and by["late"]["fan"] == 50 and by["early"]["minutes"] == 300  # 80 - 6: the band
    assert by["wake"]["minutes"] == 10
    assert by["warmup"]["fan"] == 55        # warm-up and wake may go above the night range
    assert by["late"]["minutes"] is None and by["early"]["normal_temp"] == 80
    assert night["summary"] == "Cooler deep sleep, warmer late"
    assert [r["t"] for r in night["changes"][1]["refs"]] == ["Tassi & Muzet 2000"]  # [9] isn't a study
    assert night["note"] == "Your late nights were restless, so the bed stays warmer then, and wakes you gently."


def test_bed_offline_limits_come_from_the_program() -> None:
    """An offline bed reports no limits (12-01: an offline BedJet broke the design with float(None)): a range around
    the sleeper's own program (its coolest 80 °F - 10, its warmest 100 °F + 5)."""
    prof = dict(PROFILE, temp_min=None, temp_max=None)
    assert ai_program.limits(prof) == (70.0, 105.0)
    a = json.loads(answer())
    a["steps"]["early"]["temp"] = 60
    night = ai_program.parse(json.dumps(a), prof, STUDIES)
    assert {s["key"]: s["temp"] for s in night["steps"]}["early"] == 74  # within 6 °F of their own 80
    assert "70-105°F" in ai_program.prompt("Alex", [], {}, prof, STUDIES, "en")


def test_parse_stays_near_the_sleepers_own_program() -> None:
    """The sleeper's program is the comfort baseline: no phase further than 6 °F from it, their own setting never
    moved by a limit, and never the way they keep undoing by hand."""
    hot = {k: dict(v, temp=104) for k, v in json.loads(answer())["steps"].items()}  # 104 °F all night, 5 hours of it
    by = {s["key"]: s for s in ai_program.parse(answer(steps=hot), PROFILE, STUDIES)["steps"]}
    assert (by["early"]["temp"], by["late"]["temp"], by["prewake"]["temp"]) == (86, 86, 89)
    assert by["warmup"]["temp"] == 104 and by["ease"]["temp"] == 96
    # Their own warm-up of 108 is over the 104 limit: the limit holds the AI to their setting, not below it.
    own = [dict(s, temp=108) if s["key"] == "warmup" else s for s in PROFILE["normal"]]
    warm = dict(json.loads(answer())["steps"], warmup={"temp": 112, "fan": 55, "minutes": 8})
    by = {s["key"]: s for s in ai_program.parse(answer(steps=warm), dict(PROFILE, normal=own), STUDIES)["steps"]}
    assert by["warmup"]["temp"] == 108
    # They turned the ease-down back up to 90 on recent nights: the AI's 86 isn't planned again.
    cool = dict(json.loads(answer())["steps"], ease={"temp": 86, "fan": 35, "minutes": 40})
    held = dict(PROFILE, comfort={"ease": {"min": 92}})
    by = {s["key"]: s for s in ai_program.parse(answer(steps=cool), held, STUDIES)["steps"]}
    assert by["ease"]["temp"] == 90  # no further than their own program
    by = {s["key"]: s for s in ai_program.parse(answer(steps=cool), PROFILE, STUDIES)["steps"]}
    assert by["ease"]["temp"] == 86


@pytest.mark.parametrize("temp", [float("inf"), "Infinity", "NaN", 27, 240])
def test_parse_refuses_nonsense_temperatures(temp) -> None:
    """Not a number, or a night in the wrong unit (27 would be °C on a °F bed): refused, so the sleeper's own program
    runs, instead of being squeezed into the limits as a flat night at one of them."""
    steps = dict(json.loads(answer())["steps"], early={"temp": temp, "fan": 30, "minutes": 180})
    text = json.dumps({"steps": steps, "summary": "x", "reasons": []})
    with pytest.raises(ValueError):
        ai_program.parse(text, PROFILE, STUDIES)


def test_parse_celsius_rounds_to_half_degrees() -> None:
    prof = dict(PROFILE, unit="°C", temp_min=19, temp_max=40, normal=program.preset("warm_air", "°C"))
    own = {s["key"]: s["temp"] for s in prof["normal"]}
    steps = {k: dict(v, temp=own[k] + 1.3) for k, v in json.loads(answer())["steps"].items()}
    night = ai_program.parse(answer(steps=steps), prof, STUDIES)
    assert {s["key"]: s["temp"] for s in night["steps"]} == {k: t + 1.5 for k, t in own.items()}
    far = {k: dict(v, temp=own[k] - 9) for k, v in json.loads(answer())["steps"].items()}
    night = ai_program.parse(answer(steps=far), prof, STUDIES)
    assert {s["key"]: s["temp"] for s in night["steps"]}["late"] == own["late"] - 3.5  # the band, in °C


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
    # Their own program is the baseline, not a comparison; the room isn't in it (it is read when the night starts).
    assert "Start from it: warmup 100°F, fan 50%, 7 min" in text and "within 6°F of theirs" in text
    assert "the wake step keeps their 10 minutes" in text and "bedroom" not in text.lower()
    assert "What does not: one slow night to fall asleep" in text
    assert "by hand" not in text
    # Where they keep turning a phase back by hand: sent as a limit on that phase, never past their own program, and
    # nothing about the nights it happened on.
    prof = dict(PROFILE, comfort={"ease": {"min": 92}, "late": {"min": 79, "max": 83}})
    text = ai_program.prompt("Alex", nights, {}, prof, STUDIES, "en")
    assert ("They keep turning these back by hand, so: ease not cooler than 90°F; late not cooler than 79°F; "
            "late not warmer than 83°F.") in text
    # A fever-like night is left out of what is sent: its line, its sleep stages, and the usual values.
    ok = dict(nights[0], day="2026-11-30", hrv=61, phases="2222")
    text = ai_program.prompt("Alex", [ok, nights[0]], {}, PROFILE, STUDIES, "en", ill={"2026-12-01"})
    assert "2026-12-01" not in text and "HRV 52" not in text and "4422111122223333" not in text
    assert "2026-11-30: bed" in text and "Usual over the last 1 nights" in text
    assert "[ill]" not in text and "fever" not in text.lower()


def test_a_phase_kept_as_the_sleeper_has_it_is_said_instead_of_the_ais_words() -> None:
    """The AI cools the ease-down and warms the late night; they keep turning the ease-down back up. The ease-down
    stays, and so the AI's title and note (about a night that isn't this one) go: its reason for the late night stays,
    with a line on what was kept."""
    a = json.loads(answer())
    a["steps"]["ease"]["temp"] = 86
    a["summary"] = "Cooler ease-down, warmer late"
    a["reasons"] = [{"steps": ["ease"], "short": "Cooler ease-down", "why": "You fell asleep slowly.", "cite": [1]},
                    {"steps": ["late"], "short": "Warmer late night", "why": "You woke after 3 AM.", "cite": [1]},
                    {"steps": [], "short": "Your HRV is steady", "why": "No strain to plan around."}]
    held = dict(PROFILE, comfort={"ease": {"min": 92}})
    night = ai_program.parse(json.dumps(a), held, STUDIES)
    by = {s["key"]: s for s in night["steps"]}
    assert by["ease"]["temp"] == 90 and by["late"]["temp"] == 84
    assert [c["short"] for c in night["changes"]] == [
        "Warmer late night", "Your HRV is steady", "Ease down not cooler than 90°: you turned it up on recent nights"]
    assert night["note"] is None and words.lead(night["changes"]) == "Warmer late night."
    assert night["summary"].startswith("warm-up +2°, deep-sleep hours -2°, late night +4°")
    # Nothing kept: the AI's own words stand.
    night = ai_program.parse(json.dumps(a), PROFILE, STUDIES)
    assert night["summary"] == "Cooler ease-down, warmer late" and night["note"] and len(night["changes"]) == 3
    # Everything kept: their program as it is.
    own = {s["key"]: {"temp": s["temp"] - (3 if s["key"] in program.NIGHT_PHASES else 0), "fan": s["fan"],
                      "minutes": s["minutes"]} for s in PROFILE["normal"]}
    keep = dict(PROFILE, comfort={k: {"min": 200} for k in program.NIGHT_PHASES})
    night = ai_program.parse(answer(steps=own, reasons=[{"steps": ["early"], "short": "Cooler", "why": "x"}]), keep, STUDIES)
    assert night["summary"] == "your program as it is" and len(night["changes"]) == 4
    assert all(c["key"] == "comfort" for c in night["changes"])
    # The AI itself keeps their program: its own title would read as a change, so the title says what runs. Its note
    # stays; what didn't change has no reason.
    same = {s["key"]: {"temp": s["temp"], "fan": s["fan"], "minutes": s["minutes"]} for s in PROFILE["normal"]}
    night = ai_program.parse(answer(steps=same, summary="Warmer start, steady night"), PROFILE, STUDIES)
    assert night["summary"] == "your program as it is" and night["note"] and night["changes"] == []
    same["early"]["minutes"] += 15  # one phase longer: a design of its own, under its own title
    night = ai_program.parse(answer(steps=same, summary="Longer deep sleep"), PROFILE, STUDIES)
    assert night["summary"] == "Longer deep sleep"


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
    assert len(run["note_refs"]) == 2 and set(cited) == {r["u"].split("/")[-2] for r in run["note_refs"]}
    # An old design's long note is no single line: its first reason's few words are said instead.
    entry.runtime_data.coordinator.ai["note"] = "Your nights " + "were long and restless and " * 8 + "warm."
    from homeassistant.util import dt as dt_util
    again = entry.runtime_data.runner.preview(dt_util.now())
    assert again["note"] is None and again["why"] == "Warmer late night."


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
