"""The Oura rules on synthetic nights."""
from __future__ import annotations

import datetime as dt

from custom_components.sleep_climate.engine import planner, program

from .conftest import oura_history

TODAY = dt.date(2026, 11, 18)  # a Wednesday


def profile(unit="°F", fan=True, **kw):
    return {"normal": program.preset("warm_air" if fan else "cool_pad", unit), "unit": unit,
            "fan_min": 20 if fan else None, "fan_max": 50 if fan else None, "length": 480,
            "mornings": {"weekday": {"type": "usual"}, "weekend": {"type": "usual"}}, **kw}


def run(nights, ready=None, **kw):
    return planner.plan(planner.nights_by_day(nights), ready or {}, profile(**kw), TODAY)


def by_key(p):
    return {s["key"]: s for s in p["steps"]}


def test_ordinary_night_is_normal():
    p = run(oura_history(TODAY))
    assert p["changes"] == [] or all(c["temp"] == 0 and c["fan"] == 0 for c in p["changes"])
    assert by_key(p)["late"]["temp"] == 80


def test_slow_to_fall_asleep_changes_nothing():
    nights = oura_history(TODAY, latency_min=35)
    nights[-2]["latency"] = nights[-3]["latency"] = 35 * 60
    p = run(nights)
    assert by_key(p)["ease"]["minutes"] == 45 and not p["changes"]


def _restless(n=1):
    nights = oura_history(TODAY, late_awake_epochs=12)  # an hour awake in the second half last night
    for k in range(2, 2 + n - 1):
        nights[-k] = nights[-1] | {"day": nights[-k]["day"], "sleep_phase_5_min": nights[-1]["sleep_phase_5_min"]}
    return nights


def test_restless_late_warms_when_skin_is_not_warm():
    ready = {TODAY.isoformat(): {"temperature_deviation": 0.0, "contributors": {}}}
    p = run(_restless(), ready)
    s = by_key(p)
    assert s["late"]["temp"] == 80 + 2 and s["late"]["fan"] == 30 and s["early"]["temp"] == 80
    c = next(c for c in p["changes"] if c["short"].startswith("Late night"))
    assert c["why"].startswith("Awake 60 min after") and [r["t"] for r in c["refs"]] == ["Raymann 2008", "Haskell 1981"]
    p = run(_restless(2), ready)
    assert by_key(p)["late"]["temp"] == 80 + 3  # 2 of the last 3 nights


def test_restless_late_with_warm_skin_or_room_is_not_warmed():
    for ready, room in (({TODAY.isoformat(): {"temperature_deviation": 0.2, "contributors": {}}}, None),
                        ({}, None),  # no skin temperature: not warmed either
                        ({TODAY.isoformat(): {"temperature_deviation": 0.0, "contributors": {}}}, 75)):
        p = run(_restless(), ready, **({"room_temp": room} if room else {}))
        assert by_key(p)["late"]["temp"] <= 80
        assert not any(c["short"].startswith("Late night") for c in p["changes"]) and p["facts"]["late_held"]


def test_cool_skin_changes_nothing():
    ready = {TODAY.isoformat(): {"temperature_deviation": -0.8, "temperature_trend_deviation": -0.5, "contributors": {}}}
    p = run(oura_history(TODAY), ready)
    assert not p["changes"] and by_key(p)["late"]["temp"] == 80


def test_hot_skin_cools_and_adds_air():
    ready = {TODAY.isoformat(): {"temperature_deviation": 0.8, "temperature_trend_deviation": 0.2, "contributors": {}}}
    p = run(oura_history(TODAY), ready)
    s = by_key(p)
    assert s["early"]["temp"] == 80 - 3 and s["late"]["temp"] == 80 - 3
    assert s["late"]["fan"] == 50  # 35 + 15, within the 20-50 range
    assert s["warmup"]["temp"] == 100  # never changed


def test_one_response_to_one_rough_night():
    """Raised skin temperature, low HRV and little deep sleep together: the largest cooling applies, not the sum."""
    nights = oura_history(TODAY, deep_min=30)
    for k in (2, 3):
        nights[-k]["deep_sleep_duration"] = 30 * 60
    ready = {TODAY.isoformat(): {"temperature_deviation": 0.8, "contributors": {"hrv_balance": 40}}}
    p = run(nights, ready)
    s = by_key(p)
    assert s["early"]["temp"] == 80 - 3 and s["late"]["temp"] == 80 - 3  # not 80 - 6
    assert s["early"]["fan"] == 50  # +15 (the largest), within the range
    assert [c["short"].split(":")[0] for c in p["changes"] if c["temp"]] == ["Night −3°, more air"]
    assert len(p["facts"]["covered"]) == 2  # low deep sleep, low HRV: already covered tonight


def test_deep_window_only_sizes_cooler_deep_hours():
    warm_early = [dict(s, temp={"early": 91, "late": 84}.get(s["key"], s["temp"])) for s in program.preset("warm_air", "°F")]
    p = planner.plan(planner.nights_by_day(oura_history(TODAY)), {}, profile(normal=warm_early), TODAY)
    early = by_key(p)["early"]
    assert early["minutes"] == early["normal_minutes"] and "deep_window_held" in p["facts"]
    assert not any(c["short"].startswith("Deep-sleep hours") for c in p["changes"])


def test_own_ease_down_length_is_kept():
    short = [dict(s, minutes=15) if s["key"] == "ease" else s for s in program.preset("warm_air", "°F")]
    p = planner.plan(planner.nights_by_day(oura_history(TODAY)), {}, profile(normal=short), TODAY)
    assert by_key(p)["ease"]["minutes"] == 15


def test_no_fan_device_never_mentions_fan():
    ready = {TODAY.isoformat(): {"temperature_deviation": 0.8, "temperature_trend_deviation": 0.2, "contributors": {}}}
    p = run(oura_history(TODAY), ready, fan=False)
    assert all(s["fan"] is None for s in p["steps"])
    assert all("fan" not in c["why"].lower() and "air" not in c["short"] for c in p["changes"])


def test_celsius_deltas_and_caps():
    ready = {TODAY.isoformat(): {"temperature_deviation": 0.8, "contributors": {"hrv_balance": 40}}}
    p = run(oura_history(TODAY), ready, unit="°C")
    s = by_key(p)
    normal = {x["key"]: x["temp"] for x in program.preset("warm_air", "°C")}
    assert s["late"]["temp"] == normal["late"] - 1.5  # 3 °F
    assert normal["early"] - s["early"]["temp"] <= 3.5  # the 6 °F cap


def test_device_limits_cap_night_steps():
    ready = {TODAY.isoformat(): {"temperature_deviation": 0.8, "contributors": {}}}
    p = run(oura_history(TODAY), ready, temp_min=79)
    assert by_key(p)["late"]["temp"] == 79


def test_best_wake_stays_in_window():
    nights = planner.nights_by_day(oura_history(TODAY, n=120))
    res = planner.best_wake(nights, {"weekday": ("05:30", "06:30")}, 10)
    end, burst, facts = res["weekday"]
    assert "05:40" <= end <= "06:30" and facts["nights"] >= planner.WAKE_MIN_ASLEEP


def test_plan_mornings_rules():
    prof = profile(mornings={"weekday": {"type": "fixed", "time": "06:40"},
                             "weekend": {"type": "sleep_target", "earliest": "07:00", "latest": "08:00"}})
    p = planner.plan(planner.nights_by_day(oura_history(TODAY)), {}, prof, TODAY)
    assert p["mornings"]["weekday"]["wake"] == "06:40"
    assert p["mornings"]["weekend"]["sleep_min"] in (420, 450, 480)
    assert p["mornings"]["day"]["minutes"] > 0


def test_room_temperature():
    from custom_components.sleep_climate.engine import planner

    from .conftest import oura_history
    today = dt.date(2026, 11, 18)
    nights = planner.nights_by_day(oura_history(today))
    base = {"normal": program.preset("warm_air", "°F"), "unit": "°F", "fan_min": 20, "fan_max": 50, "mornings": {},
            "length": 480}

    def late(room):
        p = planner.plan(nights, {}, dict(base, room_temp=room), today)
        return next(s for s in p["steps"] if s["key"] == "late"), p

    ok, p = late(68)
    assert not [c for c in p["changes"] if "bedroom" in c["short"]]
    cold, p = late(58)  # 6 °F under the band: +3 °F
    assert any("cool bedroom" in c["short"] for c in p["changes"])
    assert cold["temp"] - ok["temp"] == 3
    warm, p = late(76)  # 4 °F over: -2 °F
    assert warm["temp"] - ok["temp"] == -2
    pc = planner.plan(nights, {}, dict(base, normal=program.preset("warm_air", "°C"), unit="°C", room_temp=14.0), today)
    assert any("cool bedroom (14°)" in c["short"] for c in pc["changes"])


# ---------- which nights count (the clock, not the calendar) ----------
def at(day: dt.date, h: int, m: int = 0) -> dt.datetime:
    return dt.datetime.combine(day, dt.time(h, m), dt.timezone(dt.timedelta(hours=-8)))


def test_last_night_goes_by_the_clock():
    """A night that ended this morning is last night until the next morning; with no night since, the one before
    isn't (it counted as "last night" until midnight)."""
    restless = planner.nights_by_day(_restless())
    ready = {TODAY.isoformat(): {"temperature_deviation": 0.0, "contributors": {}}}

    def late_rule(now, nights=restless):
        p = planner.plan(nights, ready, profile(), now.date(), now=now)
        return any(c["short"].startswith("Late night") for c in p["changes"]), p

    assert late_rule(at(TODAY, 22))[0]                               # the evening after
    assert late_rule(at(TODAY + dt.timedelta(days=1), 1))[0]         # after midnight, still that night
    fired, p = late_rule(at(TODAY + dt.timedelta(days=1), 22))       # the next evening, no new night from the ring
    assert not fired and "last_night" not in p["facts"]
    # The ring synced at 2:30 AM: Oura hands out the night so far. Until it is 3 hours old it isn't read.
    from .conftest import oura_night
    tomorrow = TODAY + dt.timedelta(days=1)
    part = oura_night(tomorrow, hours=4.0, late_awake_epochs=0)      # 22:30 - 2:30
    nights = planner.nights_by_day([*_restless(), part])
    fired, p = late_rule(at(tomorrow, 3), nights)
    assert fired and p["facts"]["last_night"] == TODAY.isoformat()   # still the whole night before
    fired, p = late_rule(at(tomorrow, 6), nights)
    assert p["facts"]["last_night"] == tomorrow.isoformat()


def test_old_nights_are_not_lately():
    """Little deep sleep on the last three recorded nights, but they are a week old (the ring was off): not "lately"."""
    docs = oura_history(TODAY, deep_min=30)
    for k in (2, 3):
        docs[-k]["deep_sleep_duration"] = 30 * 60
    fresh = planner.plan(planner.nights_by_day(docs), {}, profile(), TODAY, now=at(TODAY, 22))
    assert any("deep sleep lately" in c["short"] for c in fresh["changes"])
    week_on = TODAY + dt.timedelta(days=7)
    stale = planner.plan(planner.nights_by_day(docs), {}, profile(), week_on, now=at(week_on, 22))
    assert not stale["changes"] or not any("deep sleep lately" in c["short"] for c in stale["changes"])
    # A gap in the middle: last night and one from six days ago aren't "the last nights" either.
    docs = oura_history(TODAY)
    del docs[-6:-1]
    docs[-1]["deep_sleep_duration"] = docs[-2]["deep_sleep_duration"] = 20 * 60
    p = planner.plan(planner.nights_by_day(docs), {}, profile(), TODAY, now=at(TODAY, 22))
    assert not any("deep sleep lately" in c["short"] for c in p["changes"])


def test_a_raised_trend_alone_changes_nothing():
    """Oura's slower trend figure up, last night itself not: the next nights were ordinary (2,400 nights), so no
    cooler night. Last night 0.4 °C up does."""
    ready = {TODAY.isoformat(): {"temperature_deviation": 0.1, "temperature_trend_deviation": 0.6, "contributors": {}}}
    p = run(oura_history(TODAY), ready)
    assert not p["changes"] and by_key(p)["late"]["temp"] == 80 and p["facts"]["temp_trend"] == 0.6
    ready = {TODAY.isoformat(): {"temperature_deviation": 0.4, "temperature_trend_deviation": 0.0, "contributors": {}}}
    p = run(oura_history(TODAY), ready)
    assert by_key(p)["late"]["temp"] == 78 and "trend" not in p["changes"][0]["why"]


def test_limits_never_move_the_sleepers_own_settings():
    """A program that is already outside a limit or the night fan range runs as the sleeper set it, with or without a
    plan (it used to be squeezed into them only on nights with a fresh plan)."""
    own = [dict(s) for s in program.preset("warm_air", "°F")]
    for s in own:
        if s["key"] == "ease":
            s["temp"], s["fan"] = 96, 60   # over a 92 limit, over the 20-50 fan range
        if s["key"] == "late":
            s["temp"] = 70                 # under a 72 limit
    p = planner.plan(planner.nights_by_day(oura_history(TODAY)), {}, profile(normal=own, temp_min=72, temp_max=92), TODAY)
    s = by_key(p)
    assert (s["ease"]["temp"], s["ease"]["fan"], s["late"]["temp"]) == (96, 60, 70) and p["summary"] == "Normal"
    # A change still stops at the limit: skin temperature up would cool the late night 3 °F, but 70 is under 72 already.
    ready = {TODAY.isoformat(): {"temperature_deviation": 0.8, "contributors": {}}}
    p = planner.plan(planner.nights_by_day(oura_history(TODAY)), ready, profile(normal=own, temp_min=72, temp_max=92), TODAY)
    s = by_key(p)
    assert s["late"]["temp"] == 70 and s["early"]["temp"] == 77 and s["ease"]["temp"] == 93
    assert s["ease"]["fan"] == 60  # their own speed, not pulled into the range


def test_a_cooler_phase_before_waking_stays_cooler():
    """Their own program has the phase before waking cooler than the late night: left that way (it used to be raised to
    the late night on every planned night, with no reason given)."""
    own = [dict(s, temp=76) if s["key"] == "prewake" else s for s in program.preset("warm_air", "°F")]
    p = planner.plan(planner.nights_by_day(oura_history(TODAY)), {}, profile(normal=own), TODAY)
    assert by_key(p)["prewake"]["temp"] == 76 and p["summary"] == "Normal"
    # A program that warms toward getting up keeps doing so when the late night is warmed past it.
    own = [dict(s, temp=81) if s["key"] == "prewake" else s for s in program.preset("warm_air", "°F")]
    ready = {TODAY.isoformat(): {"temperature_deviation": 0.0, "contributors": {}}}
    p = planner.plan(planner.nights_by_day(_restless()), ready, profile(normal=own), TODAY)
    s = by_key(p)
    assert s["late"]["temp"] == 82 and s["prewake"]["temp"] == 82
    assert next(c for c in p["changes"] if c["short"].startswith("Late night"))["steps"] == ["late", "prewake"]


def test_best_window_without_enough_nights_stays_in_the_window():
    """A "best" wake-up before the search has enough nights: the usual wake time, but inside the window (the usual
    6:30 with a 5:30-6:00 window ended the night at 6:30)."""
    prof = profile(mornings={"weekday": {"type": "best", "earliest": "05:30", "latest": "06:00"},
                             "weekend": {"type": "best", "earliest": "08:00", "latest": "09:00"}})
    p = planner.plan(planner.nights_by_day(oura_history(TODAY)), {}, prof, TODAY)
    assert p["facts"]["usual_wake"]["weekday"] == "06:00"  # the usual 6:30, pulled into the window
    assert p["mornings"]["weekday"]["wake"] == "06:00" and p["mornings"]["weekend"]["wake"] == "08:00"
    few = planner.plan(planner.nights_by_day(oura_history(TODAY, n=2)), {}, prof, TODAY)
    assert few["mornings"]["weekend"]["wake"] == "09:00"  # no usual time either: the window's latest


def test_a_phase_they_keep_turning_up_is_not_cooled_again():
    ready = {TODAY.isoformat(): {"temperature_deviation": 0.8, "contributors": {}}}
    p = run(oura_history(TODAY), ready, comfort={"late": {"min": 79}, "early": {"min": 84}})
    s = by_key(p)
    assert s["late"]["temp"] == 79    # what they set on those nights
    assert s["early"]["temp"] == 80   # never past their own program
    assert s["ease"]["temp"] == 87 and len(p["facts"]["comfort"]) == 2
    # Tonight's lines say what runs: the rule that still cools the other phases, and what was kept.
    shorts = [c["short"] for c in p["changes"]]
    assert shorts[0].startswith("Night −3°") and shorts[1:] == [
        "Deep-sleep hours not cooler than 80°: you turned it up on recent nights",
        "Late night not cooler than 79°: you turned it up on recent nights"]
    assert s["early"]["fan"] == 35 and s["late"]["fan"] == 50  # no extra air either on the phase left as it was
    assert p["summary"].startswith("ease down -3°, late night -1°, before waking -3°")
    # A rule whose only phase is kept as it is isn't one of tonight's changes.
    nights = oura_history(TODAY)
    for n in nights[-3:]:
        n["deep_sleep_duration"] = 20 * 60
    p = run(nights)
    assert [c["short"] for c in p["changes"] if c["temp"]] == ["Deep-sleep hours −2°: less deep sleep lately"]
    p = run(nights, comfort={"early": {"min": 80}})
    assert by_key(p)["early"]["temp"] == 80 and by_key(p)["early"]["fan"] == 35
    assert [c["short"] for c in p["changes"] if c["temp"] or c.get("key") == "comfort"] == [
        "Deep-sleep hours not cooler than 80°: you turned it up on recent nights"]
    p = run(oura_history(TODAY), {}, room_temp=58, comfort={"late": {"max": 81}})
    assert by_key(p)["late"]["temp"] == 81 and by_key(p)["early"]["temp"] == 83
    # A hold only stops a change the way they keep undoing: a phase the plan moves the way they went themselves
    # stays as planned (set warmer still on those nights: tonight's warmer late night isn't taken back).
    p = run(oura_history(TODAY), {}, room_temp=58, comfort={"late": {"min": 86}})
    assert by_key(p)["late"]["temp"] == 83 and "comfort" not in p["facts"]
    p = run(oura_history(TODAY), ready, comfort={"late": {"max": 75}})
    assert by_key(p)["late"]["temp"] == 77 and "comfort" not in p["facts"]


def test_the_room_rule_on_a_night_the_rules_did_not_plan():
    """The AI's night, moved for the bedroom as it is when the program starts."""
    prof = profile()
    steps = [dict(s, normal_temp=s["temp"], normal_fan=s["fan"], normal_minutes=s["minutes"]) for s in prof["normal"]]
    by = {s["key"]: s for s in steps}
    by["early"]["temp"], by["late"]["temp"] = 78, 85
    out, change = planner.apply_room(steps, 58, prof)   # 6 °F under the band: +3 °F
    got = {s["key"]: s["temp"] for s in out}
    assert (got["early"], got["late"], got["ease"]) == (81, 86, 90)   # the late night stops 6 °F from their own 80
    assert change["short"] == "Night +3°: cool bedroom (58°)" and change["topics"] == ["room"] and change["temp"] == 3
    assert planner.apply_room(steps, 68, prof) == (steps, None) and planner.apply_room(steps, None, prof) == (steps, None)
    assert steps[2]["temp"] == 78  # the steps given aren't changed
    out, change = planner.apply_room(steps, 26.0, dict(prof, unit="°C"))  # (a °C home: 26 °C is warm)
    assert change["short"].startswith("Night −") and "warm bedroom (26°)" in change["short"]
