"""The program engine: presets, units, fitting, end times."""
from __future__ import annotations

import datetime as dt
from zoneinfo import ZoneInfo

import pytest

from custom_components.sleep_climate.engine import program

TZ = ZoneInfo("America/Los_Angeles")


def at(y, mo, d, h, mi):
    return dt.datetime(y, mo, d, h, mi, tzinfo=TZ)


def test_preset_units():
    f = program.preset("warm_air", "°F")
    c = program.preset("warm_air", "°C")
    assert [s["key"] for s in f] == list(program.PHASES)
    assert f[0]["temp"] == 100 and c[0]["temp"] == 38.0  # 37.8 -> nearest 0.5
    assert program.delta_f_to_unit(2, "°C") == 1.0 and program.delta_f_to_unit(3, "°C") == 1.5


def test_validate():
    steps = program.validate(program.preset("cool_pad", "°F"))
    assert steps[3]["minutes"] is None
    with pytest.raises(ValueError):
        program.validate(steps[:5])
    bad = [dict(s) for s in steps]
    bad[1]["fan"] = 140
    with pytest.raises(ValueError):
        program.validate(bad)


def test_fit_fills_and_shrinks():
    m = [7, 45, 180, None, 30, 10]
    assert program.fit(m, 480) == [7, 45, 180, 208, 30, 10]
    # a late start: the late night goes first, then the deep-sleep hours
    assert program.fit(m, 200) == [7, 45, 108, 0, 30, 10]
    assert sum(program.fit(m, 20)) == 20


# Weekend "enough sleep" rule: 7 h 30 after you'd fall asleep (16 min), kept within 7:00-8:00, rounded down to 5 min.
WEEKEND = {"wake": "07:00", "earliest": "07:00", "latest": "08:00", "sleep_min": 450, "latency": 16}
MORNINGS = {"weekday": {"wake": "06:45"}, "weekend": WEEKEND, "day": {"minutes": 520}}


@pytest.mark.parametrize(("now", "end", "kind"), [
    (at(2026, 11, 13, 21, 40), at(2026, 11, 14, 7, 0), "weekend"),   # Fri 9:40 PM -> Sat 7:00 (earliest)
    (at(2026, 11, 13, 23, 50), at(2026, 11, 14, 7, 35), "weekend"),  # Fri 11:50 PM -> 7:35
    (at(2026, 11, 14, 0, 40), at(2026, 11, 14, 8, 0), "weekend"),    # Sat 0:40 AM -> 8:00 (latest)
    (at(2026, 11, 15, 22, 0), at(2026, 11, 16, 6, 45), "weekday"),   # Sun night -> Mon 6:45
    (at(2026, 11, 13, 5, 40), at(2026, 11, 13, 6, 45), "weekday"),   # Fri 5:40 AM -> Fri's own 6:45 (65 min)
    (at(2026, 11, 13, 6, 27), at(2026, 11, 13, 15, 7), "lie_in"),    # Fri 6:27 AM: 18 min to 6:45 -> usual time in bed
    (at(2026, 11, 14, 7, 0), at(2026, 11, 14, 8, 0), "weekend"),     # Sat 7:00 AM: an hour to 8:00 is still a night
    (at(2026, 11, 14, 7, 10), at(2026, 11, 14, 15, 50), "lie_in"),   # Sat 7:10 AM: 50 min to 8:00 -> a lie-in
    (at(2026, 11, 14, 7, 57), at(2026, 11, 14, 16, 37), "lie_in"),   # Sat 7:57 AM: inside the last 5 min
    (at(2026, 11, 13, 13, 0), at(2026, 11, 13, 21, 40), "day"),      # a daytime start: usual time in bed
])
def test_resolve_end(now, end, kind):
    assert program.resolve_end(MORNINGS, now, 480) == (end, kind)


def test_resolve_end_without_plan():
    now = at(2026, 11, 16, 22, 0)
    assert program.resolve_end(None, now, 480) == (now + dt.timedelta(minutes=480), "weekday")
    fb = program.fallback_mornings({"weekday": {"type": "best", "earliest": "06:00", "latest": "06:45"}}, 480)
    assert program.resolve_end(fb, now, 480) == (at(2026, 11, 17, 6, 45), "weekday")


def test_schedule_ends_at_end():
    now, end = at(2026, 11, 16, 22, 0), at(2026, 11, 17, 6, 45)
    sched = program.schedule(program.preset("warm_air", "°F"), now, end)
    assert sched[0]["start"] == now.isoformat() and sched[-1]["end"] == end.isoformat()
    assert [s["key"] for s in sched] == list(program.PHASES)


def test_learn_suggestions():
    from custom_components.sleep_climate.engine import learn

    normal = program.preset("warm_air", "°F")
    obs = []
    for night, setting in (("11-20", 86), ("11-21", 80), ("11-22", 85), ("11-23", 86), ("11-24", 82)):
        obs = learn.observe(obs, night, "late", 82, setting, 80)  # planned 82 (their own 80, +2 from Oura)
    obs = learn.observe(obs, "11-24", "late", 82, 83, 80)  # the same night again: replaces, doesn't add
    s = learn.suggestions(obs, normal, "°F")
    # What they set (86, 85, 86, 83: the median, halves up), not their program moved by a difference from the plan.
    assert s == [{"key": "late", "label": "Late night", "from": 80, "to": 86, "nights": 4, "of": 5}]
    assert learn.suggestions(obs, normal, "°F", (66, 84))[0]["to"] == 84  # inside the limits
    assert learn.suggestions(learn.forget(obs, "late"), normal, "°F") == []
    assert learn.observe([], "11-24", "wake", 100, 104) == []  # the wake burst doesn't count
    warm = learn.observe([], "11-24", "warmup", 100, 104)  # the warm-up is noted (for the comfort hold only)
    assert len(warm) == 1 and learn.suggestions(warm * 5, normal, "°F") == []
    two = learn.observe(learn.observe([], "a", "early", 80, 82), "b", "early", 80, 81)
    assert learn.suggestions(two, normal, "°F") == []  # not enough nights yet


def test_learning_from_a_plan_far_from_their_program():
    """An AI night planned the ease-down at 84 where their own program has 90; they set it back to 90 every night.
    That is their program, not a wish for 96 (their 90 plus the 6 they added): nothing to suggest. The AI and the
    nightly rules are told not to plan it cooler again."""
    from custom_components.sleep_climate.engine import learn

    normal = program.preset("warm_air", "°F")
    today = dt.date(2026, 12, 5)
    obs = []
    for night in ("2026-12-01", "2026-12-02", "2026-12-03", "2026-12-04"):
        obs = learn.observe(obs, night, "ease", 84, 90, 90)
    assert learn.suggestions(obs, normal, "°F") == []
    assert learn.comfort(obs, "°F", today) == {"ease": {"min": 90}}
    # Set cooler than both the plan and their program on 3 nights: that one is suggested, and held.
    obs = []
    for night, setting in (("2026-12-01", 77), ("2026-12-02", 80), ("2026-12-03", 76), ("2026-12-04", 77)):
        obs = learn.observe(obs, night, "early", 80, setting, 80)
    assert learn.suggestions(obs, normal, "°F") == [
        {"key": "early", "label": "Deep-sleep hours", "from": 80, "to": 77, "nights": 3, "of": 4}]
    assert learn.comfort(obs, "°F", today) == {"early": {"max": 77}}
    # One night's change isn't a habit; observations saved by older versions (no "normal") still read.
    assert learn.comfort(learn.observe([], "2026-12-01", "late", 80, 84, 80), "°F", today) == {}
    old = [{"night": f"12-0{k}", "key": "late", "planned": 80, "set": 83} for k in (1, 2, 3)]
    assert learn.suggestions(old, normal, "°F")[0]["to"] == 83
    assert learn.comfort(old, "°F", today) == {}  # (a night without a readable date doesn't hold anything)


def test_a_phase_they_keep_turning_back_is_left_alone_for_weeks():
    """Turned back up on two nights: the plan leaves that phase alone, also on the nights after (when there is
    nothing to turn back, so nothing new is noted). After three weeks it is tried again: one more correction holds it
    for another three; left as planned, it is let go."""
    from custom_components.sleep_climate.engine import learn

    day = dt.date(2026, 12, 1)

    def on(k):
        return (day + dt.timedelta(days=k)).isoformat()

    def held(obs, k):
        return learn.comfort(obs, "°F", day + dt.timedelta(days=k))

    obs = learn.observe([], on(0), "early", 78, 80, 80)
    assert held(obs, 1) == {}
    obs = learn.observe(obs, on(1), "early", 78, 80, 80)
    assert held(obs, 2) == {"early": {"min": 80}}
    for k in range(2, 22):  # held nights: the plan is their own 80, and they leave it
        obs = learn.observe(obs, on(k), "early", 80, 80, 80)
        assert held(obs, k + 1) == {"early": {"min": 80}}, k
    assert held(obs, 23) == {}  # three weeks after the last correction: tried again
    again = learn.observe(obs, on(23), "early", 78, 80, 80)  # ... and turned back once more
    assert held(again, 24) == {"early": {"min": 80}} and held(again, 44) == {"early": {"min": 80}}
    fine = learn.observe(obs, on(23), "early", 78, 78, 80)  # ... or left as planned
    assert held(fine, 24) == {}
    # Both corrections lie within the last 60 days: one from long ago and a single new one aren't "keeps doing it".
    far = learn.observe(learn.observe([], on(0), "early", 78, 80, 80), on(70), "early", 78, 80, 80)
    assert held(far, 71) == {}
    assert held(learn.observe(far, on(72), "early", 78, 80, 80), 73) == {"early": {"min": 80}}
    # Both ways on the same phase: it stays where they have it. The warm-up counts too (the AI designs it).
    obs = []
    for k, (planned, setting) in enumerate(((78, 80), (78, 81), (83, 80), (84, 81))):
        obs = learn.observe(obs, on(k), "late", planned, setting, 80)
        obs = learn.observe(obs, on(k), "warmup", 98, 104, 104)
    assert held(obs, 4) == {"late": {"min": 80, "max": 81}, "warmup": {"min": 104}}
    assert len(learn.observe(obs * 60, on(9), "late", 80, 80, 80)) == learn.KEEP


def test_a_minutes_morning_goes_by_the_day_it_ends_on():
    """Sunday 11:30 PM, weekdays at a fixed 6:40, weekends "the usual time in bed": the night ends on Monday, so
    Monday's rule decides (it ended at 7:30 by Sunday's rule)."""
    mornings = {"weekday": {"wake": "06:40"}, "weekend": {"minutes": 480}, "day": {"minutes": 480}}
    assert program.resolve_end(mornings, at(2026, 11, 15, 23, 30), 480) == (at(2026, 11, 16, 6, 40), "weekday")
    # Saturday night into Sunday: the weekend's own rule, from the start.
    assert program.resolve_end(mornings, at(2026, 11, 14, 23, 30), 480) == (at(2026, 11, 15, 7, 30), "weekend")
    # Friday night with weekdays "minutes" and a fixed weekend time: Saturday's rule.
    mornings = {"weekday": {"minutes": 480}, "weekend": {"wake": "08:00"}, "day": {"minutes": 480}}
    assert program.resolve_end(mornings, at(2026, 11, 13, 23, 30), 480) == (at(2026, 11, 14, 8, 0), "weekend")
    assert program.resolve_end(mornings, at(2026, 11, 12, 0, 30), 480) == (at(2026, 11, 12, 8, 30), "weekday")


def test_a_night_across_a_clock_change_keeps_its_real_length():
    """The night the clocks go forward (2027-03-14, 2:00 -> 3:00 in Los Angeles): 22:00 to 6:45 is 7 h 45 of real time,
    and every phase gets its real minutes (counted on the clock face, the deep-sleep hours lost the hour)."""
    now, end = at(2027, 3, 13, 22, 0), at(2027, 3, 14, 6, 45)
    sched = program.schedule(program.preset("warm_air", "°F"), now, end)
    assert sum(s["minutes"] for s in sched) == 465
    by = {s["key"]: s for s in sched}
    early_start, early_end = (dt.datetime.fromisoformat(by["early"][k]) for k in ("start", "end"))
    assert (early_end - early_start) == dt.timedelta(minutes=180)  # ISO times with offsets: real time
    assert sched[-1]["end"] == end.isoformat() and sched[0]["start"] == now.isoformat()
    # "minutes from the start" and the usual time in bed are real minutes too.
    start = at(2027, 3, 14, 1, 30)
    assert program.minutes_between(start, program.add(start, 120)) == 120
    assert program.add(start, 120) == at(2027, 3, 14, 4, 30)  # 1:30 + 2 h of real time is 4:30 that morning
    assert program.resolve_end({"weekday": {"minutes": 480}, "weekend": {"minutes": 480}, "day": {"minutes": 480}},
                               at(2027, 3, 13, 23, 0), 480)[0] == at(2027, 3, 14, 8, 0)


@pytest.mark.parametrize("name", ["warm_air", "cool_pad"])
def test_every_start_begins_with_the_warm_up(name):
    """Whenever the program is started (every 5 minutes of a week), it begins with its first step, whole, and keeps
    the steps in order: a start is someone getting into bed, never a jump into the cold middle of the night or straight
    to the wake-up (owner 2026-11-29: a 7:50 AM start ran only the wake-up step)."""
    steps = program.preset(name, "°F")
    keys = [s["key"] for s in steps]
    t = at(2026, 11, 16, 0, 0)  # a Monday
    while t < at(2026, 11, 23, 0, 0):
        end, _ = program.resolve_end(MORNINGS, t, 480)
        sched = program.schedule(steps, t, end)
        assert sched[0]["key"] == keys[0] and sched[0]["minutes"] == steps[0]["minutes"], t
        assert [s["key"] for s in sched] == [k for k in keys if k in {s["key"] for s in sched}], t
        assert sched[-1]["key"] == keys[-1], t
        t += dt.timedelta(minutes=5)


def test_note_names_the_program_it_compares_with() -> None:
    import datetime as dt

    from custom_components.sleep_climate.summary import prompt

    start = dt.datetime(2026, 11, 18, 22, 0, tzinfo=dt.UTC)
    run = {"schedule": program.schedule(program.preset("warm_air", "°F"), start, start + dt.timedelta(hours=8)),
           "normal_schedule": [], "end": (start + dt.timedelta(hours=8)).isoformat(), "changes": [], "plan_used": True,
           "studies": [], "program_source": "recommended"}
    text = prompt("Alex", run, "°F", "en")
    assert "the recommended program (dashed)" in text and "normal program" not in text
    assert "your biorhythm (dashed)" in prompt("Alex", dict(run, program_source="mine"), "°F", "en")
