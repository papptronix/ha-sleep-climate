"""Sick nights: telling a fever-like night from the ring, and the night the bed runs while you're ill.

Pure Python (no Home Assistant imports).

A night is fever-like when the ring's skin temperature ran well over the sleeper's baseline: 1.0 °C or more by
itself, or 0.5 °C or more together with faster breathing (0.8 breaths a minute over their usual, and 2 robust SDs) or
a raised lowest heart rate (2.5 robust SDs over their usual). "Usual" is the median of the 60 nights before; with
fewer than 25 of them only the skin temperature counts.

Checked on about 2,400 ring nights of two sleepers before it was built. 45 nights were fever-like (1-3% of each
sleeper's nights): 27 to 45 minutes more waking, spread over the whole night, 16 to 27 minutes less deep sleep, and a
heart rate that stayed high all night. After a fever-like night the next one was fever-like again in a quarter to
over half of the cases; once a night was clear again, the next one never was (16 cases). The night before the first
one looked like any other: the ring can't see an illness coming.

So the sick plan follows the newest night: on after a fever-like one, off again after a clear one. A night's verdict
holds until the next night has been read, and for 32 hours at most (a ring that wasn't worn or hasn't synced doesn't
keep the sick plan on for a second evening). A switch turns it on by hand (the first evening, which the ring can't
know about) or off.

The sick night is the sleeper's own program, changed in up to four places. It is a comfort plan drawn from how those
nights went and from the usual course of a fever (chills first, heat later), not something a trial has tested:
  warm-up   a program that starts with a short burst and then eases off keeps the burst for 20 minutes (chills)
  early     the deep-sleep hours 3 °F (1.5 °C) cooler, with 15% more air where there is a fan
  late      the same for the rest of the night
  wake      no burst at the wake-up time: the bed stays as it was before waking, then turns off, so it doesn't wake
            someone who sleeps on
The falling-asleep and before-waking phases stay as the sleeper set them. The nightly rules and the AI night don't run
on a sick night, and nothing is learned from the sleeper's own changes during it.
"""
from __future__ import annotations

import datetime as dt
import statistics
from typing import Any

from .program import delta_f_to_unit

BASELINE_NIGHTS = 60    # each night is read against the nights before it
MIN_BASELINE = 25       # ... at least this many of them with a value
SKIN_ALONE_C = 1.0      # skin this far over baseline (Oura, °C): fever-like by itself
SKIN_WITH_C = 0.5       # ... or this far, with faster breathing or a raised lowest heart rate
BREATH_OVER = 0.8       # breaths a minute over usual,
BREATH_SD = 2.0         # and this many robust SDs
HR_SD = 2.5             # lowest heart rate this many robust SDs over usual
# A very even baseline has a tiny spread, which would make any change count as many SDs.
BREATH_SD_FLOOR = 0.2
HR_SD_FLOOR = 1.0
# A night's verdict counts this long after the night ended. Longer than a day on purpose: the next night is only read
# once it is over for sure (some hours after it ended), and until then the night before is all the ring has said.
VALID = dt.timedelta(hours=32)

COOLER_F = 3            # the deep-sleep hours and the late night run this much cooler
MORE_AIR = 15           # ... with this much more air (fan %), inside the night fan range
WARM_START_MIN = 20     # a short warm-up that the program eases off from lasts this long instead
WARM_START_F = 10       # "starts warm": the warm-up is this much warmer than the late night
EASES_OFF_F = 5         # "eases off": falling asleep is at least this much cooler than the warm-up


def _over(value: Any, earlier: list[Any], floor: float) -> tuple[float | None, float | None]:
    """How far `value` is over the median of `earlier`: in its own unit, and in robust SDs. (None, None) when there
    is no value or too few earlier ones."""
    v = [float(x) for x in earlier if isinstance(x, (int, float)) and not isinstance(x, bool)]
    if not isinstance(value, (int, float)) or isinstance(value, bool) or len(v) < MIN_BASELINE:
        return None, None
    med = statistics.median(v)
    sd = max(1.4826 * statistics.median([abs(x - med) for x in v]), floor)
    return value - med, (value - med) / sd


def signs(night: dict[str, Any], before: list[dict[str, Any]], dev: float | None) -> dict[str, Any] | None:
    """A fever-like night's signs, or None when it isn't one.

    night: planner.night_metrics's result; before: the nights before it, oldest first; dev: Oura's skin temperature
    deviation for that night (daily_readiness of the day it ended), °C.
    Returns {"skin": °C over baseline, "breath": breaths/min over usual or None, "lowest_hr": bpm over usual or None}
    (the last two only when they count as a sign)."""
    if not isinstance(dev, (int, float)) or isinstance(dev, bool) or dev < SKIN_WITH_C:
        return None
    base = before[-BASELINE_NIGHTS:]
    d_breath, z_breath = _over(night.get("breath"), [n.get("breath") for n in base], BREATH_SD_FLOOR)
    d_hr, z_hr = _over(night.get("lowest_hr"), [n.get("lowest_hr") for n in base], HR_SD_FLOOR)
    fast = d_breath is not None and d_breath >= BREATH_OVER and z_breath >= BREATH_SD
    high = z_hr is not None and z_hr >= HR_SD
    if dev < SKIN_ALONE_C and not (fast or high):
        return None
    return {"skin": round(float(dev), 2), "breath": round(d_breath, 1) if fast else None,
            "lowest_hr": round(d_hr) if high else None}


def newest(past: list[dict[str, Any]], now: dt.datetime) -> dict[str, Any] | None:
    """The night whose verdict counts now: the newest settled one, if it ended within VALID."""
    return past[-1] if past and now - past[-1]["end"] <= VALID else None


def ring_status(past: list[dict[str, Any]], last: dict[str, Any] | None,
                readiness: dict[str, dict[str, Any]]) -> dict[str, Any]:
    """What the ring says about tonight.

    past: the sleeper's settled nights, oldest first; last: the one whose verdict counts (newest(); None: no recent
    night); readiness: Oura daily_readiness documents by day (the last week is enough).
    Returns {"sick": last night was fever-like, "night": its day, "ended": when it ended (ISO), "signs": its signs,
    "since": the first night of this run of fever-like nights, "flagged": every fever-like day seen}."""
    flagged: dict[str, dict[str, Any]] = {}
    for i, n in enumerate(past):
        r = readiness.get(n["day"])
        if not r:
            continue
        s = signs(n, past[:i], r.get("temperature_deviation"))
        if s:
            flagged[n["day"]] = s
    out: dict[str, Any] = {"sick": False, "night": last["day"] if last else None,
                           "ended": last["end"].isoformat() if last else None, "signs": None, "since": None,
                           "flagged": sorted(flagged)}
    if last and last["day"] in flagged:
        since = last["day"]
        for n in reversed([n for n in past if n["day"] < last["day"]]):
            if n["day"] not in flagged:
                break
            since = n["day"]
        out.update(sick=True, signs=flagged[last["day"]], since=since)
    return out


def signs_text(s: dict[str, Any] | None) -> str:
    """"skin temperature +1.8 °C, breathing +1.9/min, lowest heart rate +12 bpm"."""
    if not s:
        return ""
    parts = [f"skin temperature {s['skin']:+.1f} °C"]
    if s.get("breath") is not None:
        parts.append(f"breathing {s['breath']:+.1f}/min")
    if s.get("lowest_hr") is not None:
        parts.append(f"lowest heart rate {s['lowest_hr']:+d} bpm")
    return ", ".join(parts)


def night(normal: list[dict[str, Any]], profile: dict[str, Any]) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    """The sick night from the sleeper's own program: (steps, what was changed).

    profile: unit, fan_min/fan_max (the night fan range), temp_min (optional), as planner.plan's.
    Steps carry normal_temp / normal_fan / normal_minutes like the planner's. What was changed: {"cooler": degrees,
    "air": fan %, "warmup": minutes or None, "burst": the wake-up burst was taken out}."""
    unit = profile.get("unit", "°F")
    has_fan = profile.get("fan_min") is not None and all(s.get("fan") is not None for s in normal)
    steps = [dict(s, normal_temp=s["temp"], normal_fan=s.get("fan"), normal_minutes=s["minutes"]) for s in normal]
    by = {s["key"]: s for s in steps}
    done: dict[str, Any] = {"cooler": 0, "air": 0, "warmup": None, "burst": False}
    cut = delta_f_to_unit(COOLER_F, unit)
    for key in ("early", "late"):
        s = by[key]
        low = s["temp"] - cut
        if profile.get("temp_min") is not None:
            low = max(low, profile["temp_min"])
        new = min(s["temp"], low)  # never warmer than their own program
        done["cooler"] = max(done["cooler"], s["temp"] - new)
        s["temp"] = new
        if has_fan:
            fan = max(s["fan"], min(s["fan"] + MORE_AIR, profile["fan_max"]))  # a speed over the range stays
            done["air"] = max(done["air"], fan - s["fan"])
            s["fan"] = fan
    # Chills come first: a short warm burst that the program then eases off from runs longer.
    warm, ease, late = by["warmup"], by["ease"], by["late"]
    starts_warm = warm["normal_temp"] >= late["normal_temp"] + delta_f_to_unit(WARM_START_F, unit)
    eases_off = ease["normal_temp"] <= warm["normal_temp"] - delta_f_to_unit(EASES_OFF_F, unit)
    if starts_warm and eases_off and 0 < int(warm["minutes"] or 0) < WARM_START_MIN:
        warm["minutes"] = WARM_START_MIN
        done["warmup"] = WARM_START_MIN
    # No burst at the wake-up time: the bed stays as it was before waking, then turns off.
    before, wake = by["prewake"], by["wake"]
    if (wake["temp"], wake.get("fan")) != (before["temp"], before.get("fan")):
        wake["temp"], wake["fan"] = before["temp"], before.get("fan")
        done["burst"] = True
    return steps, done


def change(decision: dict[str, Any], done: dict[str, Any]) -> dict[str, Any]:
    """The sick night's one line in tonight's changes: what it does and why it is on.

    decision: {"source": "ring" | "manual", "signs": signs() (ring)}; done: night()'s second result."""
    parts, short = [], []
    if done["cooler"]:
        parts.append(f"the deep-sleep hours and the late night run {done['cooler']:g}° cooler"
                     + (" with more air" if done["air"] else ""))
        short.append(f"night −{done['cooler']:g}°" + (", more air" if done["air"] else ""))
    elif done["air"]:
        parts.append("the deep-sleep hours and the late night get more air")
        short.append("more air")
    if done["warmup"]:
        parts.append(f"the warm start lasts {done['warmup']} minutes, for chills")
        short.append("longer warm start")
    if done["burst"]:
        parts.append("there is no burst at wake-up, so the bed won't wake you if you sleep on")
        short.append("no wake-up burst")
    if decision.get("source") == "ring":
        found = signs_text(decision.get("signs"))
        why = ("Your ring showed a fever-like night" + (f" ({found} over your usual)" if found else "")
               + ": " + ("; ".join(parts) or "your program runs as it is") + ". It ends by itself after a normal "
               "night; the Sick plan switch turns it off sooner.")
    else:
        why = ("You turned the sick plan on: " + ("; ".join(parts) or "your program runs as it is") + ". It stays on "
               "for tonight; after that your ring decides.")
    steps = (["early", "late"] if done["cooler"] or done["air"] else []) + (["warmup"] if done["warmup"] else []) \
        + (["wake"] if done["burst"] else [])
    return {"key": "sick", "steps": steps, "temp": -done["cooler"], "fan": done["air"], "minutes": 0, "why": why,
            "science": "", "short": "Sick plan: " + (", ".join(short) or "your program as it is"), "refs": [],
            "topics": []}


def summary(steps: list[dict[str, Any]]) -> str:
    """"Sick plan · deep-sleep hours -3°, late night -3°": the plan sensor's state on a sick night."""
    parts = [f"{s['label'].lower()} {s['temp'] - s['normal_temp']:+g}°" for s in steps
             if s["key"] in ("early", "late") and s["temp"] != s["normal_temp"]]
    return ("Sick plan" + (" · " + ", ".join(parts) if parts else ""))[:250]
