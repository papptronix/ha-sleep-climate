"""Nights away (engine/away.py): what counts as one, and what they are left out of."""
from __future__ import annotations

import datetime as dt

import pytest

from custom_components.sleep_climate.engine import ai_program, away, learn, planner

from .conftest import oura_history, oura_night
from .test_ai_program import PROFILE
from .test_planner import TODAY, by_key, profile

T = dt.datetime(2026, 11, 18, 22, 0, tzinfo=dt.UTC)
WELL = {TODAY.isoformat(): {"temperature_deviation": 0.0, "contributors": {}}}


def hours(h: float) -> dt.datetime:
    return T + dt.timedelta(hours=h)


def ago(k: int) -> str:
    return (TODAY - dt.timedelta(days=k)).isoformat()


@pytest.mark.parametrize(("entity", "state", "kind", "said"), [
    ("person.alex", "home", None, False),
    ("person.alex", "not_home", None, True),
    ("person.alex", "Grandma's", None, True),  # another zone is not home
    ("device_tracker.alex_phone", "unavailable", None, None),
    ("person.alex", "unknown", None, None),
    ("input_boolean.away_mode", "on", None, True),
    ("input_boolean.away_mode", "off", None, False),
    ("calendar.trips", "on", None, True),
    ("binary_sensor.away", "on", None, True),
    ("binary_sensor.bed", "on", "occupancy", False),  # a sensor of who is there says it the other way round
    ("binary_sensor.bed", "off", "occupancy", True),
    ("binary_sensor.bed", None, "presence", None),
])
def test_what_a_state_says(entity, state, kind, said) -> None:
    assert away.is_away(entity, state, kind) is said


def test_a_night_is_away_when_most_of_it_was() -> None:
    start, end = hours(1), hours(9)  # 8 hours
    assert away.night([(hours(-20), True)], start, end) is True
    assert away.night([(hours(-20), False)], start, end) is False
    assert away.night([(hours(-20), True), (hours(4), False)], start, end) is False  # home after 3 of the 8 hours
    assert away.night([(hours(-20), True), (hours(6), False)], start, end) is True
    assert away.night([(hours(-20), False), (hours(10), True)], start, end) is False  # left after getting up
    # Half of what is known counts; known for less than half of the night it says nothing.
    assert away.night([(hours(-20), True), (hours(6), None)], start, end) is True
    assert away.night([(hours(-20), True), (hours(4), None)], start, end) is None
    assert away.night([(hours(6), True)], start, end) is None
    assert away.night([], start, end) is None


def plan(nights: list[dict], ready=None, gone=(), **kw) -> dict:
    return planner.plan(planner.nights_by_day(nights), WELL if ready is None else ready, profile(**kw), TODAY, away=frozenset(gone))


def test_last_night_away_asks_for_nothing_but_strain() -> None:
    nights = oura_history(TODAY, late_awake_epochs=12, deep_min=20)
    nights[-2] |= {"deep_sleep_duration": 20 * 60}
    warm = {TODAY.isoformat(): {"temperature_deviation": 0.5, "contributors": {}}}
    assert plan(nights)["changes"] and plan(nights, warm)["changes"]
    gone = [ago(0), ago(1)]
    for ready in (WELL, warm):  # (another bed's warmth: nothing to cool here)
        p = plan(nights, ready, gone)
        assert p["changes"] == [] and by_key(p)["late"]["temp"] == 80
        assert p["facts"]["away"] == {"nights": 2, "last": True}
    low = {TODAY.isoformat(): {"temperature_deviation": 0.5, "contributors": {"hrv_balance": 40}}}
    p = plan(nights, low, gone)
    assert p["changes"][0]["topics"] == ["strain"] and all(c["temp"] == 0 for c in p["changes"][1:])
    assert by_key(p)["early"]["temp"] == 79


def test_a_fever_counts_in_any_bed() -> None:
    hot = {TODAY.isoformat(): {"temperature_deviation": 1.3, "contributors": {}}}
    p = plan(oura_history(TODAY), hot, [ago(0)])
    assert p["facts"]["fever_like_nights"] == [ago(0)] and p["facts"]["away"]["last"]


def test_nights_away_are_not_among_the_last_nights_or_the_usual_ones() -> None:
    nights = oura_history(TODAY)
    for k in (1, 2):  # two nights away with little deep sleep, then an ordinary one at home
        nights[-1 - k] |= {"deep_sleep_duration": 10 * 60}
    for k in (0, 3, 4):
        nights[-1 - k] |= {"deep_sleep_duration": 95 * 60}
    assert any(c["topics"][:1] == ["early"] for c in plan(nights)["changes"])
    p = plan(nights, gone=[ago(1), ago(2)])
    assert p["changes"] == [] and p["facts"]["away"] == {"nights": 2, "last": False}
    assert p["facts"]["baseline_nights"] == 60  # older nights fill up
    # Long ago it isn't said any more.
    assert "away" not in plan(nights, gone=[ago(20), ago(21)])["facts"]
    assert "away" not in plan(nights)["facts"]


def test_usual_wake_time_is_told_at_home() -> None:
    """A month somewhere else, sleeping in: the program at home still ends at the usual time."""
    nights = [oura_night(TODAY - dt.timedelta(days=k), hours=8 if k > 30 else 10.5) for k in range(90, -1, -1)]
    gone = [ago(k) for k in range(31)]
    usual = {"weekday": {"type": "usual"}, "weekend": {"type": "usual"}}
    assert plan(nights, mornings=usual)["mornings"]["weekday"]["wake"] == "09:00"
    assert plan(nights, gone=gone, mornings=usual)["mornings"]["weekday"]["wake"] == "06:30"


def test_the_goal_is_measured_at_home() -> None:
    nights = oura_history(TODAY, n=40)
    for k in range(5):
        nights[-1 - k] |= {"deep_sleep_duration": 20 * 60}
    kw = {"goal": "deep", "goal_since": ago(20)}
    all_in, home = (plan(nights, gone=g, **kw)["facts"]["goal"] for g in ([], [ago(k) for k in range(5)]))
    assert all_in["last"] == 20 and home["last"] is None
    assert home["lately"] >= all_in["lately"] and home["usual"] == all_in["usual"]


def test_days_away_do_not_wear_a_correction_off() -> None:
    day = dt.date(2026, 12, 1)
    obs = []
    for night in ("2026-11-29", "2026-11-30"):
        obs = learn.observe(obs, night, "early", 78, 80, 80)
    held = {"early": {"min": 80}}
    assert learn.comfort(obs, "°F", day + dt.timedelta(days=20)) == held
    assert learn.comfort(obs, "°F", day + dt.timedelta(days=21)) == {}
    gone = {(day + dt.timedelta(days=k)).isoformat() for k in range(5, 10)}
    assert learn.comfort(obs, "°F", day + dt.timedelta(days=25), gone) == held  # five of those days were away
    assert learn.comfort(obs, "°F", day + dt.timedelta(days=26), gone) == {}
    before = {"2026-11-20", "2026-11-21"}  # a trip before the corrections changes nothing
    assert learn.comfort(obs, "°F", day + dt.timedelta(days=21), before) == {}


def test_the_ai_is_not_shown_nights_away() -> None:
    nights = planner.nights_by_day(oura_history(TODAY))
    ready = {TODAY.isoformat(): {"temperature_deviation": 0.31}}

    def prompt(gone=(), ill=(), later: int = 0) -> str:
        return ai_program.prompt("Alex", nights, ready, PROFILE, [], "en", ill=set(ill), away=set(gone),
                                 today=TODAY + dt.timedelta(days=later))

    plain = prompt()
    assert "another bed" not in plain and f"{ago(0)}: bed" in plain and f"{ago(0)} from" in plain
    text = prompt([ago(3), ago(4)])
    assert "\n2 recent nights in another bed are not listed: read nothing into the gap.\n" in text
    assert ago(3) not in text and ago(4) not in text and f"{ago(15)}: bed" in text and "Last night was one" not in text
    text = prompt([ago(0)])
    assert "1 recent night in another bed is not listed" in text and ago(0) not in text
    assert "Last night was one: only how their body did counts from it: HR avg" in text and "temp +0.31." in text
    assert "Last night was one" not in prompt([ago(0)], [ago(0)])  # a fever-like one: nothing of it
    assert "Last night was one" in prompt([ago(0)], later=1)  # (not today's date yet: early in the morning)
    assert "Last night was one" not in prompt([ago(0)], later=3)  # the ring hasn't synced since the trip
    assert "another bed" not in prompt([ago(40)])
