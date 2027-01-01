"""The goal (engine/goal.py): the small lean it gives the night, how it is measured, and the one line of words."""
from __future__ import annotations

import datetime as dt

import pytest

from homeassistant.core import HomeAssistant

from custom_components.sleep_climate.engine import ai_program, goal, planner, words

from .conftest import oura_history
from .test_ai_program import PROFILE, STUDIES
from .test_init import entry  # noqa: F401 - the fixture
from .test_planner import TODAY, by_key, profile

READY = {TODAY.isoformat(): {"temperature_deviation": 0.0, "contributors": {}}}


def plan(name: str | None, ready=None, **kw) -> dict:
    prof = profile(goal=name, goal_since=kw.pop("since", TODAY.isoformat()), **kw)
    return planner.plan(planner.nights_by_day(oura_history(TODAY)), READY if ready is None else ready, prof, TODAY)


def line(p: dict) -> dict:
    return next(c for c in p["changes"] if c.get("key") == "goal")


@pytest.mark.parametrize(("name", "phase", "temp", "fan", "minutes", "says"), [
    ("asleep", "ease", 92, 35, 45, "Falling asleep 2° warmer to fall asleep faster."),
    ("deep", "early", 78, 40, 180, "Deep-sleep hours 2° cooler with more air for deeper sleep."),
    ("awake", "late", 81, 30, None, "Late night 1° warmer with less air for fewer wake-ups."),
    ("mornings", "prewake", 85, 35, 45, "Before waking 2° warmer and 15 min longer for an easier morning."),
])
def test_each_goal_leans_its_phase(name, phase, temp, fan, minutes, says) -> None:
    p, plain = plan(name), plan(None)
    s, own = by_key(p), by_key(plain)
    assert (s[phase]["temp"], s[phase]["fan"]) == (temp, fan)
    if minutes:
        assert s[phase]["minutes"] == minutes
    assert all(s[k] == own[k] for k in s if k != phase)  # nothing else moves, lengths included
    assert [c["key"] for c in p["changes"] if c.get("key")] == ["goal"] and line(p)["refs"]
    assert words.lead(p["changes"]) == says and line(p)["why"].startswith("Your goal: ")
    assert plain["changes"] == [] and words.lead([]) is None and "goal" not in plain["facts"]


def test_fewer_wake_ups_follows_the_skin_and_the_room() -> None:
    warm = plan("awake", {TODAY.isoformat(): {"temperature_deviation": 0.2, "contributors": {}}})
    assert (by_key(warm)["late"]["temp"], by_key(warm)["late"]["fan"]) == (78, 40)
    assert line(warm)["why"].endswith("since your skin ran warm last night.")
    room = plan("awake", room_temp=73)
    assert by_key(room)["late"]["temp"] == 78 and "the bedroom is warm" in words.lead(room["changes"]).lower()
    assert plan("awake", {})["changes"] == []  # the ring didn't say: no lean


def test_the_rules_come_first() -> None:
    """A rule the same way on the phase applies alone (nothing adds up) and is what is said; a rule the other way nets
    out against the goal."""
    hot = {TODAY.isoformat(): {"temperature_deviation": 0.5, "contributors": {}}}
    p = plan("deep", hot)
    assert by_key(p)["early"]["temp"] == 78 and not [c for c in p["changes"] if c.get("key") == "goal"]
    assert words.lead(p["changes"]) == "You ran warm last night." and "covered" not in p["facts"]
    p = plan("asleep", hot)  # the whole night 2° cooler, falling asleep 2° warmer
    assert by_key(p)["ease"]["temp"] == 90 and not [c for c in p["changes"] if c.get("key") == "goal"]
    p = plan("deep", room_temp=63)
    assert by_key(p)["early"]["temp"] == 79 and line(p)["temp"] == -2  # 2° cooler, and 1° warmer for the room
    assert words.lead(p["changes"]) == "The bedroom is cool."


def test_the_goal_stays_inside_the_limits() -> None:
    p = plan("asleep", temp_max=91)
    assert by_key(p)["ease"]["temp"] == 91 and line(p)["temp"] == 1 and "1° warmer" in line(p)["why"]
    assert plan("asleep", temp_max=88)["changes"] == []  # their own 90 stays, and nothing is said
    p = plan("mornings", temp_max=80)
    assert line(p)["why"] == "Your goal: before waking 15 min longer for an easier morning."
    held = plan("asleep", comfort={"ease": {"max": 90}})
    assert by_key(held)["ease"]["temp"] == 90 and [c["key"] for c in held["changes"]] == ["comfort"]
    assert words.lead(held["changes"]) == "Ease down kept where you keep setting it by hand."
    c = plan("deep", unit="°C")
    assert line(c)["temp"] == -1 and "1° cooler" in line(c)["why"]


def test_a_bed_without_a_fan_is_never_told_about_air() -> None:
    for name in goal.GOALS:
        p = plan(name, fan=False)
        assert line(p) and "air" not in line(p)["why"] and "fan" not in line(p)["why"]


def rows(values: list[tuple[int, str]]) -> list[dict]:
    """Nights ending on the days before TODAY: (deep minutes, 5-minute stages), oldest first."""
    n = len(values)
    return [{"day": (TODAY - dt.timedelta(days=n - 1 - i)).isoformat(), "latency": 12.4, "deep": d, "phases": ph}
            for i, (d, ph) in enumerate(values)]


def test_progress_is_last_night_then_two_weeks() -> None:
    ph = "4422" + "1" * 10 + "44" + "2" * 10 + "4" + "3" * 4 + "44"  # awake 15 min in between, woken from REM
    nights = rows([(80, ph)] * 20 + [(95, ph)] * 13)
    since = nights[19]["day"]
    g = goal.progress("deep", since, nights, nights[-1])
    assert g == {"goal": "deep", "since": since, "last": 95, "usual": 80, "lately": None}  # 13 nights: too few to say
    nights = rows([(80, ph)] * 20 + [(70, ph)] * 14)
    g = goal.progress("deep", nights[19]["day"], nights, None)
    assert (g["last"], g["usual"], g["lately"]) == (None, 80, 70)  # said as it is, also when it got worse
    assert goal.progress("awake", TODAY.isoformat(), nights, nights[-1])["last"] == 15
    assert goal.progress("asleep", TODAY.isoformat(), nights, nights[-1])["last"] == 12
    # A fever-like night says nothing about an ordinary one; a handful of nights is no usual yet.
    sick = {n["day"] for n in nights[-14:]}
    assert goal.progress("deep", nights[19]["day"], nights, None, sick)["lately"] is None
    assert goal.progress("deep", TODAY.isoformat(), nights[:3], None)["usual"] is None
    assert goal.progress(None, None, nights, None) is None and goal.progress("other", None, nights, None) is None


def test_progress_of_the_mornings_counts_light_sleep() -> None:
    light, rem = "4422113322", "4422112233"
    nights = rows([(80, rem), (80, light)] * 10 + [(80, light)] * 14)
    g = goal.progress("mornings", nights[19]["day"], nights, nights[-1])
    assert g["last"] is None and g["usual"] == 7 and g["lately"] == 14
    g = goal.progress("mornings", TODAY.isoformat(), nights, nights[-1])
    assert g["last"] == 14 and g["lately"] is None


def test_one_line_of_words() -> None:
    a, b = {"cause": ("night", "ran warm")}, {"cause": ("night", "woke a lot")}
    room, strain = {"cause": ("is", "the bedroom is cool")}, {"cause": ("is", "Oura flags your HRV balance")}
    assert words.lead([a, b, room]) == "You ran warm and woke a lot last night."
    assert words.lead([b, room, strain]) == "You woke a lot last night and the bedroom is cool."
    assert words.lead([strain, {"short": "no cause"}]) == "Oura flags your HRV balance."
    assert words.brief("You ran warm [1] and woke a lot [2, 3] . It was long.") == "You ran warm and woke a lot."
    assert words.brief("word " * 40) is None and words.brief("") is None and words.brief(None) is None


def test_the_ai_is_told_the_goal() -> None:
    text = ai_program.prompt("Alex", [], {}, dict(PROFILE, goal="awake"), STUDIES, "en")
    assert "What matters most to Alex: to wake up less at night." in text and "or their goal asks for" in text
    text = ai_program.prompt("Alex", [], {}, PROFILE, STUDIES, "en")
    assert "matters most" not in text and "goal" not in text


async def test_the_goal_page(hass: HomeAssistant, entry, freezer) -> None:  # noqa: F811
    flows = hass.config_entries.options

    async def pick(name: str) -> None:
        r = await flows.async_init(entry.entry_id)
        r = await flows.async_configure(r["flow_id"], {"next_step_id": "goal"})
        assert r["step_id"] == "goal"
        r = await flows.async_configure(r["flow_id"], {"goal": name})
        assert r["type"] == "menu"
        await hass.async_block_till_done()

    coordinator = entry.runtime_data.coordinator
    before = coordinator._settings_key()
    await pick("none")
    assert "goal" not in entry.options and coordinator._settings_key() == before  # an AI night stays good without one
    await pick("deep")
    since = entry.options["goal_since"]
    assert entry.options["goal"] == "deep" and since == "2026-11-18"
    assert entry.runtime_data.coordinator._settings_key() != before  # a goal asks the AI for a new design
    plan_ = hass.states.get("sensor.sleep_climate_alex_tonight_s_plan")
    assert plan_.attributes["facts"]["goal"]["goal"] == "deep"
    freezer.tick(dt.timedelta(days=3))
    await pick("deep")
    assert entry.options["goal_since"] == since  # the same again: measured from the day it was set
    await pick("awake")
    assert entry.options["goal"] == "awake" and entry.options["goal_since"] == "2026-11-21"
    await pick("none")
    assert "goal" not in entry.options and "goal_since" not in entry.options
