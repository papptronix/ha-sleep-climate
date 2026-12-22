"""Night programs: the six phases, presets, and fitting a program into the time until wake-up.

Pure Python (no Home Assistant imports), so it can be unit tested on its own.

A program is six phases in order. Each has a target temperature (in the unit Home Assistant uses), an optional fan
speed (beds that blow air) and a length in minutes. The "late" phase has no length: it fills whatever
time is left so the program ends exactly at the wake-up time.

    warmup   a short burst to take the chill off (heaters) or pre-cool (coolers)
    ease     easing down while you fall asleep
    early    the deep-sleep hours (most deep sleep comes in the first cycles)
    late     the rest of the night (mostly REM, when the body barely regulates its temperature)
    prewake  warming toward getting up
    wake     a short warm burst at wake-up time, then off
"""
from __future__ import annotations

import datetime as dt
from typing import Any

PHASES = ("warmup", "ease", "early", "late", "prewake", "wake")
NIGHT_PHASES = ("ease", "early", "late", "prewake")
LABELS = {
    "warmup": "Warm-up",
    "ease": "Ease down",
    "early": "Deep-sleep hours",
    "late": "Late night",
    "prewake": "Before waking",
    "wake": "Wake",
}
# When a late start leaves too little time, phases shrink in this order (indexes into PHASES):
# late night, deep-sleep hours, ease-down, before waking, warm-up, wake.
SHRINK_ORDER = (3, 2, 1, 4, 0, 5)
DAYTIME_START_MIN = 15 * 60  # the next wake-up more than 15 h away: a daytime start (nap, night shift)
# Less than this before the morning's wake-up: a lie-in, the usual time in bed from the start (a tap at 7:50 AM with an
# 8:00 AM wake-up ran only the 10-minute wake step, which looked like a flat 100°F program).
SHORT_NIGHT_MIN = 60

# The recommended programs, in °F: what runs when you haven't entered your own and haven't chosen the AI biorhythm
# (and every night's starting point before the Oura fine-tuning). Each phase follows the studies the rules rest on
# (engine/studies.py SEED):
#   warm-up   warm skin, hands and feet first speeds falling asleep (Kräuchi 1999; Raymann 2005; Haghayegh 2019)
#   ease      a little warmth while falling asleep, then easing toward neutral (Raymann 2005)
#   early     the deep-sleep hours near thermoneutral, never hot: heat cuts slow-wave sleep (Haskell 1981;
#             Okamoto-Mizuno & Mizuno 2012); moving air helps in warmth (Tsuzuki 2008)
#   late      neutral like the deep-sleep hours, never cold: the body barely regulates its temperature in REM and cold
#             disrupts sleep more than heat (Haskell 1981); after restless late nights the nightly rule warms it
#             (Raymann 2008)
#   prewake   warming toward getting up, so you surface from lighter sleep (Tassi & Muzet 2000)
#   wake      a short warm burst at the wake-up time (Hilditch & McHill 2019)
# temp is the target; fan a percentage or None (no fan); minutes None = fills the night.
PRESETS: dict[str, list[dict[str, Any]]] = {
    # Heated or cooled air with a fan (BedJet and similar).
    "warm_air": [
        {"key": "warmup", "temp": 100, "fan": 50, "minutes": 7},
        {"key": "ease", "temp": 90, "fan": 35, "minutes": 45},
        {"key": "early", "temp": 80, "fan": 35, "minutes": 180},
        {"key": "late", "temp": 80, "fan": 35, "minutes": None},
        {"key": "prewake", "temp": 83, "fan": 35, "minutes": 30},
        {"key": "wake", "temp": 100, "fan": 50, "minutes": 10},
    ],
    # Water-cooled pads and covers (Sleepme, Eight Sleep via a climate entity): pre-cool, coolest in the deep-sleep
    # hours, a little warmer late, warm wake-up.
    "cool_pad": [
        {"key": "warmup", "temp": 68, "fan": None, "minutes": 20},
        {"key": "ease", "temp": 70, "fan": None, "minutes": 45},
        {"key": "early", "temp": 64, "fan": None, "minutes": 180},
        {"key": "late", "temp": 67, "fan": None, "minutes": None},
        {"key": "prewake", "temp": 72, "fan": None, "minutes": 30},
        {"key": "wake", "temp": 80, "fan": None, "minutes": 10},
    ],
}


def f_to_unit(temp_f: float, unit: str) -> float:
    """A temperature in °F to `unit` ("°F" or "°C"), °C to the nearest 0.5."""
    return temp_f if unit == "°F" else round((temp_f - 32) * 5 / 9 * 2) / 2


def delta_f_to_unit(delta_f: float, unit: str) -> float:
    """A temperature difference in °F to `unit`, °C to the nearest 0.5 (2 °F -> 1.0 °C, 3 °F -> 1.5 °C)."""
    return delta_f if unit == "°F" else round(delta_f * 5 / 9 * 2) / 2


def preset(name: str, unit: str) -> list[dict[str, Any]]:
    """A preset program in `unit`, with labels."""
    return [dict(s, label=LABELS[s["key"]], temp=f_to_unit(s["temp"], unit)) for s in PRESETS[name]]


def validate(steps: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Check a user-edited program; return it with labels filled in. Raises ValueError with a readable reason."""
    if not isinstance(steps, list) or [s.get("key") for s in steps if isinstance(s, dict)] != list(PHASES):
        raise ValueError(f"the program needs exactly these phases, in order: {', '.join(PHASES)}")
    out = []
    for s in steps:
        temp = s.get("temp")
        if not isinstance(temp, (int, float)):
            raise ValueError(f"{s['key']}: temp must be a number")
        fan = s.get("fan")
        if fan is not None and not (isinstance(fan, (int, float)) and 0 <= fan <= 100):
            raise ValueError(f"{s['key']}: fan must be 0-100 or empty")
        minutes = s.get("minutes")
        if s["key"] == "late":
            minutes = None
        elif not (isinstance(minutes, int) and 0 <= minutes <= 600):
            raise ValueError(f"{s['key']}: minutes must be a whole number 0-600")
        out.append({"key": s["key"], "label": s.get("label") or LABELS[s["key"]], "temp": temp, "fan": fan,
                    "minutes": minutes})
    return out


def fit(minutes: list[int | None], available: int) -> list[int]:
    """Each phase's minutes so the program fills `available` minutes exactly.

    The late night takes what's left. If even that doesn't fit (a late start), phases shrink in SHRINK_ORDER."""
    m = [int(x or 0) for x in minutes]
    v = [m[0], m[1], m[2], max(available - (m[0] + m[1] + m[2] + m[4] + m[5]), 0), m[4], m[5]]
    over = sum(v) - available
    for i in SHRINK_ORDER:
        if over <= 0:
            break
        cut = min(over, v[i])
        v[i] -= cut
        over -= cut
    return v


def add(t: dt.datetime, minutes: float) -> dt.datetime:
    """`minutes` of real time after `t`. (A plain `+` on a local time counts on the clock face, so a night across a
    daylight-saving change would come out an hour short or long.)"""
    return (t.astimezone(dt.UTC) + dt.timedelta(minutes=minutes)).astimezone(t.tzinfo)


def minutes_between(a: dt.datetime, b: dt.datetime) -> float:
    """The real time from `a` to `b`, in minutes (see `add`)."""
    return (b.astimezone(dt.UTC) - a.astimezone(dt.UTC)).total_seconds() / 60


def _at(day: dt.datetime, hhmm: str) -> dt.datetime:
    h, m = (int(x) for x in hhmm.split(":"))
    return day.replace(hour=h, minute=m, second=0, microsecond=0)


def morning_end(mornings: dict[str, Any] | None, now: dt.datetime, default_minutes: int,
                default_wake: str | None = None, ahead_min: int = 5) -> tuple[dt.datetime | None, str]:
    """The next morning's wake-up and its kind ("weekday" / "weekend"), or (None, "") if none in 3 days.

    The first morning (today, tomorrow, the day after) whose end is `ahead_min`+ minutes away (5: a run needs a little
    time; 0: any wake-up still ahead), by that day's own rule:
      {"wake": "HH:MM"}                      a clock time
      {"minutes": n}                          n minutes from the start, if that falls on this day (a Sunday-night
                                              start ends on Monday: Monday's rule decides, not Sunday's)
      {"wake":, "sleep_min":, "latency":,
       "earliest":, "latest":}                sleep_min after you'd fall asleep, kept in [earliest, latest]
    No plan (mornings None): `default_wake` if given, else `default_minutes` from the start.
    `now` must be timezone-aware local time."""
    soon = add(now, ahead_min)
    end, kind = None, ""
    for d in (0, 1, 2):
        day = now + dt.timedelta(days=d)
        k = "weekend" if day.weekday() >= 5 else "weekday"
        mo = (mornings or {}).get(k) if mornings else ({"wake": default_wake} if default_wake else
                                                        {"minutes": default_minutes})
        if not mo:
            mo = {"minutes": default_minutes}
        if mo.get("minutes") is not None:
            t = add(now, int(mo["minutes"]))
            if t.date() != day.date():
                continue  # it ends on another day: that day's rule decides
        else:
            t = _at(day, mo["wake"])
        if mo.get("sleep_min") is not None:
            want = add(now, int(mo.get("latency") or 15) + int(mo["sleep_min"]))
            lo, hi = _at(day, mo["earliest"]), _at(day, mo["latest"])
            t = min(max(want, lo), hi)
            t = t - dt.timedelta(minutes=t.minute % 5, seconds=t.second, microseconds=t.microsecond)
            if t <= soon:
                t = hi
        if t > soon:
            end, kind = t, k
            break
    return end, kind


def resolve_end(mornings: dict[str, Any] | None, now: dt.datetime, default_minutes: int,
                default_wake: str | None = None) -> tuple[dt.datetime, str]:
    """When tonight's program ends, and which kind of night it is: "weekday" or "weekend" (it ends at that morning's
    wake-up, morning_end), "day" (the wake-up is more than 15 h away: a daytime start) or "lie_in" (it's less than an
    hour away: started at 7:50 for an 8:00 wake-up, say). "day" and "lie_in" run mornings["day"]["minutes"] (the usual
    time in bed; else default_minutes) from now."""
    end, kind = morning_end(mornings, now, default_minutes, default_wake)
    # Any wake-up still ahead, even in the next 5 minutes (which the run itself skips to the next morning).
    near, _ = morning_end(mornings, now, default_minutes, default_wake, ahead_min=0)
    lie_in = near is not None and near < add(now, SHORT_NIGHT_MIN)
    if end is not None and not lie_in and end <= add(now, DAYTIME_START_MIN):
        return end, kind
    day_min = ((mornings or {}).get("day") or {}).get("minutes") or default_minutes
    return add(now, int(day_min)), ("lie_in" if lie_in else "day")


def fallback_mornings(rules: dict[str, Any] | None, length: int) -> dict[str, Any]:
    """Mornings without Oura data (no plan yet, or a stale one), from the sleeper's rules:
    fixed -> that time; best -> the window's latest time; sleep_target -> 7 h 30 asleep within the window;
    usual -> `length` minutes from the start."""
    out: dict[str, Any] = {"day": {"minutes": length}}
    for kind in ("weekday", "weekend"):
        rule = (rules or {}).get(kind) or {"type": "usual"}
        typ = rule.get("type")
        if typ == "fixed":
            out[kind] = {"wake": rule["time"]}
        elif typ == "best":
            out[kind] = {"wake": rule["latest"]}
        elif typ == "sleep_target":
            out[kind] = {"wake": rule["earliest"], "earliest": rule["earliest"], "latest": rule["latest"],
                         "sleep_min": 450, "latency": 15}
        else:
            out[kind] = {"minutes": length}
    return out


def schedule(steps: list[dict[str, Any]], now: dt.datetime, end: dt.datetime) -> list[dict[str, Any]]:
    """Tonight's timed steps: each phase with its start and end. Phases that got no time are left out."""
    avail = round(minutes_between(now, end))
    mins = fit([s.get("minutes") for s in steps], avail)
    out, t = [], now
    for s, m in zip(steps, mins, strict=True):
        e = add(t, m)
        if m > 0:
            out.append(dict(s, minutes=m, start=t.isoformat(), end=e.isoformat()))
        t = e
    return out
