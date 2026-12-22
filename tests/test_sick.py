"""The sick plan: telling a fever-like night from the ring, and the night the bed runs then (engine/sick.py)."""
from __future__ import annotations

import datetime as dt

from custom_components.sleep_climate.engine import planner, program, sick

from .conftest import oura_history, oura_night

TODAY = dt.date(2026, 11, 18)  # a Wednesday
PROFILE = {"normal": program.preset("warm_air", "°F"), "unit": "°F", "fan_min": 20, "fan_max": 50, "length": 480,
           "mornings": {"weekday": {"type": "usual"}, "weekend": {"type": "usual"}}}


def ready(dev: float, day: dt.date = TODAY) -> dict:
    return {day.isoformat(): {"temperature_deviation": dev, "contributors": {}}}


def nights(**last) -> list[dict]:
    return planner.nights_by_day(oura_history(TODAY, **last))


def test_a_fever_like_night_is_told_from_three_signs():
    usual = nights()
    night, before = usual[-1], usual[:-1]
    assert sick.signs(night, before, 0.3) is None
    assert sick.signs(night, before, 0.7) is None  # raised skin temperature alone, under 1.0: a warm night, not a fever
    assert sick.signs(night, before, 1.2) == {"skin": 1.2, "breath": None, "lowest_hr": None}
    fast = nights(breath=16.1)[-1]  # 1.6 breaths a minute over the usual 14.5
    assert sick.signs(fast, before, 0.6) == {"skin": 0.6, "breath": 1.6, "lowest_hr": None}
    assert sick.signs(fast, before, 0.4) is None  # faster breathing without the skin temperature: not enough
    high = nights(lowest_hr=57)[-1]
    assert sick.signs(high, before, 0.6) == {"skin": 0.6, "breath": None, "lowest_hr": 9}
    assert sick.signs(nights(breath=15.0)[-1], before, 0.6) is None  # half a breath over usual is ordinary
    assert sick.signs(night, before, None) is None  # the ring gave no skin temperature
    # A short history: breathing and heart rate have no "usual" yet, the skin temperature still counts by itself.
    assert sick.signs(fast, before[-10:], 0.6) is None
    assert sick.signs(fast, before[-10:], 1.0) == {"skin": 1.0, "breath": None, "lowest_hr": None}


def test_the_ring_says_sick_after_a_fever_like_night_and_well_after_a_clear_one():
    ns = nights(breath=16.4, lowest_hr=58)
    st = sick.ring_status(ns, ns[-1], ready(1.3))
    assert st["sick"] and st["night"] == TODAY.isoformat() and st["since"] == TODAY.isoformat()
    assert sick.signs_text(st["signs"]) == "skin temperature +1.3 °C, breathing +1.9/min, lowest heart rate +10 bpm"
    # Three nights in a row: since the first of them.
    days = [TODAY - dt.timedelta(days=k) for k in (2, 1, 0)]
    r = {}
    for d in days:
        r.update(ready(1.1, d))
    st = sick.ring_status(ns, ns[-1], r)
    assert st["sick"] and st["since"] == days[0].isoformat() and st["flagged"] == [d.isoformat() for d in days]
    # Yesterday fever-like, last night clear: over.
    st = sick.ring_status(ns, ns[-1], {**ready(1.4, days[1]), **ready(0.1)})
    assert not st["sick"] and st["flagged"] == [days[1].isoformat()]
    # No recent night (the ring wasn't worn): the ring says nothing.
    assert not sick.ring_status(ns, None, ready(1.3))["sick"]
    # Whose verdict counts: the newest night's, for 32 hours after it ended.
    end = ns[-1]["end"]
    assert sick.newest(ns, end + dt.timedelta(hours=31, minutes=59)) is ns[-1]
    assert sick.newest(ns, end + dt.timedelta(hours=32, minutes=1)) is None and sick.newest([], end) is None


def test_the_sick_night_is_the_sleepers_own_program_with_four_changes():
    steps, done = sick.night(PROFILE["normal"], PROFILE)
    by = {s["key"]: s for s in steps}
    assert (by["early"]["temp"], by["late"]["temp"]) == (77, 77) and (by["early"]["fan"], by["late"]["fan"]) == (50, 50)
    assert by["warmup"]["minutes"] == 20 and by["warmup"]["temp"] == 100  # the 7-minute burst lasts 20 (chills)
    assert (by["ease"]["temp"], by["ease"]["minutes"], by["prewake"]["temp"]) == (90, 45, 83)  # as they set them
    assert (by["wake"]["temp"], by["wake"]["fan"], by["wake"]["minutes"]) == (83, 35, 10)  # no burst at wake-up
    assert done == {"cooler": 3, "air": 15, "warmup": 20, "burst": True}
    assert by["late"]["normal_temp"] == 80 and by["warmup"]["normal_minutes"] == 7
    c = sick.change({"source": "ring", "signs": {"skin": 1.8, "breath": 1.9, "lowest_hr": 12}}, done)
    assert c["short"] == "Sick plan: night −3°, more air, longer warm start, no wake-up burst"
    assert "skin temperature +1.8 °C, breathing +1.9/min, lowest heart rate +12 bpm over your usual" in c["why"]
    assert "ends by itself after a normal night" in c["why"] and c["refs"] == [] and c["topics"] == []
    assert sick.change({"source": "manual"}, done)["why"].startswith("You turned the sick plan on: ")
    assert sick.summary(steps) == "Sick plan · deep-sleep hours -3°, late night -3°"


def test_the_sick_night_respects_what_the_program_already_is():
    hot_start = [dict(s) for s in program.preset("warm_air", "°F")]
    by = {s["key"]: s for s in hot_start}
    by["ease"]["temp"] = 100      # falling asleep as warm as the warm-up: nothing eases off, so no longer burst
    by["early"]["fan"] = 60       # their own speed, over the night fan range: stays
    by["late"]["temp"] = 68       # near their own coolest limit
    steps, done = sick.night(hot_start, dict(PROFILE, temp_min=66))
    out = {s["key"]: s for s in steps}
    assert out["warmup"]["minutes"] == 7 and done["warmup"] is None
    assert out["early"]["fan"] == 60 and out["late"]["temp"] == 66
    # A cooling pad (no fan, a cool start): cooler hours and no warm wake-up; nothing else.
    pad = dict(PROFILE, normal=program.preset("cool_pad", "°C"), unit="°C", fan_min=None, fan_max=None)
    steps, done = sick.night(pad["normal"], pad)
    out = {s["key"]: s for s in steps}
    usual = {s["key"]: s for s in pad["normal"]}
    assert out["early"]["temp"] == usual["early"]["temp"] - 1.5 and out["early"]["fan"] is None
    assert out["warmup"]["minutes"] == usual["warmup"]["minutes"] and out["wake"]["temp"] == usual["prewake"]["temp"]
    assert done == {"cooler": 1.5, "air": 0, "warmup": None, "burst": True}


def test_the_plan_is_the_sick_night_while_the_sick_plan_is_on():
    ns = nights(breath=16.4, lowest_hr=58, late_awake_epochs=12)
    st = sick.ring_status(ns, ns[-1], ready(1.3))
    p = planner.plan(ns, ready(1.3), PROFILE, TODAY, sick={"source": "ring", "signs": st["signs"], "since": st["since"]})
    by = {s["key"]: s for s in p["steps"]}
    assert p["summary"].startswith("Sick plan") and [c["key"] for c in p["changes"]] == ["sick"]
    assert by["late"]["temp"] == 77 and by["ease"]["temp"] == 90 and by["wake"]["temp"] == 83
    assert p["facts"]["sick"]["source"] == "ring" and p["facts"]["fever_like_nights"] == [TODAY.isoformat()]
    assert p["mornings"]["weekday"]  # the night still ends at the morning's wake-up


def test_a_fever_like_night_is_not_read_by_the_ordinary_rules():
    """The sick plan switched off after a fever-like night: the sleeper's own program, not the skin-temperature rule's
    cooler night (and not a warmer late night for its restless second half)."""
    ns = nights(breath=16.4, lowest_hr=58, late_awake_epochs=12)
    p = planner.plan(ns, ready(1.3), PROFILE, TODAY)
    assert {s["key"]: s["temp"] for s in p["steps"]} == {s["key"]: s["temp"] for s in PROFILE["normal"]}
    assert not [c for c in p["changes"] if c["temp"] or c["fan"]]
    # The same night without the fever signs: the ordinary rules read it.
    p = planner.plan(nights(late_awake_epochs=12), ready(0.0), PROFILE, TODAY)
    assert any(c["short"].startswith("Late night") for c in p["changes"])


def test_fever_like_nights_stay_out_of_the_last_nights():
    """The first night after an illness: the little deep sleep of the sick nights isn't "lately"."""
    docs = oura_history(TODAY)
    for k in (2, 3):  # two fever-like nights, with very little deep sleep, then a normal one
        d = TODAY - dt.timedelta(days=k - 1)
        docs[-k] = oura_night(d, deep_min=20, breath=16.5, lowest_hr=58)
    r = {**ready(1.5, TODAY - dt.timedelta(days=1)), **ready(1.2, TODAY - dt.timedelta(days=2)), **ready(0.0)}
    p = planner.plan(planner.nights_by_day(docs), r, PROFILE, TODAY)
    assert not any("deep sleep lately" in c["short"] for c in p["changes"])
    # Without the fever signs the same nights do count.
    p = planner.plan(planner.nights_by_day(docs), {}, PROFILE, TODAY)
    assert any("deep sleep lately" in c["short"] for c in p["changes"])
