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
    assert "skin no warmer than usual" in c["why"] and [r["t"] for r in c["refs"]] == ["Raymann 2008", "Haskell 1981"]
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
