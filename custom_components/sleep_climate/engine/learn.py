"""Learning from the sleeper's own changes.

Pure Python (no Home Assistant imports). An observation is taken at the end of the warm-up and of each night phase
while a program runs: the temperature the bed was set to then, against what was planned and against the sleeper's
own program. A change made from the remote, the app or the controls during that phase shows up as the difference.
Nothing is noted while the night is held or the sick plan runs.

Two things come out of it:
  suggestions  a night phase set warmer (or cooler) than both the plan and their own program on 3 of its last 5
               nights: "make that your normal?" (Repairs), at the temperature they actually set.
  comfort      a phase turned back up (or down) from the plan: the nightly changes and the AI's design stop pushing
               it that way (planner.comfort_hold, ai_program.parse). It holds while they did so within the last 3
               weeks, on 2 nights or more of the last 60 days. So after two corrections a phase is left alone for
               three weeks; then it is tried once more, and a single correction leaves it alone for another three.
               (Counting only the last few nights let go after two nights: on a held night nothing is corrected, so
               the correcting never ended.)
"""
from __future__ import annotations

import datetime as dt
import math
import statistics
from typing import Any

from .program import LABELS, NIGHT_PHASES

OBSERVED = ("warmup", *NIGHT_PHASES)  # the warm-up too: the AI designs it, and the sleeper may turn it back
WINDOW = 5  # the last this many nights of a phase count
MIN_NIGHTS = 3  # changed the same way on at least this many of them
COMFORT_NIGHTS = 2  # turned back on this many nights ...
COMFORT_SPAN = 60  # ... of the last this many days,
COMFORT_FRESH = 21  # the newest of them at most this many days ago
KEEP = 400  # observations kept (five phases a night: more than the comfort span)


def step_of(unit: str) -> float:
    return 0.5 if unit == "°C" else 1.0


def observe(obs: list[dict[str, Any]], night: str, key: str, planned: float, setting: float | None,
            normal: float | None = None) -> list[dict[str, Any]]:
    """Add one observation (a phase ended with the bed set to `setting`); one per phase per night. `normal`: the
    sleeper's own temperature for that phase that night."""
    if setting is None or key not in OBSERVED:
        return obs
    out = [o for o in obs if not (o["night"] == night and o["key"] == key)]
    out.append({"night": night, "key": key, "planned": planned, "set": setting,
                "normal": planned if normal is None else normal})
    return out[-KEEP:]


def forget(obs: list[dict[str, Any]], key: str) -> list[dict[str, Any]]:
    """After the normal program changed for a phase, its old observations no longer count."""
    return [o for o in obs if o["key"] != key]


def _snap(value: float, step: float) -> float:
    """To the nearest step (halves up)."""
    v = math.floor(value / step + 0.5) * step
    return int(v) if float(v).is_integer() else v


def suggestions(obs: list[dict[str, Any]], normal: list[dict[str, Any]], unit: str,
                limits: tuple[float | None, float | None] = (None, None)) -> list[dict[str, Any]]:
    """[{key, label, from, to, nights, of}] for each night phase the sleeper set warmer (or cooler) than both the
    plan and their own program on MIN_NIGHTS of its last WINDOW nights. `to` is what they set (the median), inside
    `limits`: the temperature they keep choosing, not their program moved by a difference. (A plan can sit far from
    their program, on an AI night say; a difference from it says little about where their program should be.)"""
    step = step_of(unit)
    by = {s["key"]: s for s in normal}
    lo, hi = limits
    out = []
    for key in NIGHT_PHASES:
        if key not in by:
            continue
        frm = by[key]["temp"]
        last = [o for o in obs if o["key"] == key][-WINDOW:]
        both = [(o["set"], o["set"] - o["planned"], o["set"] - o.get("normal", o["planned"])) for o in last]
        warmer = [t for t, from_plan, from_own in both if from_plan >= step and from_own >= step]
        cooler = [t for t, from_plan, from_own in both if from_plan <= -step and from_own <= -step]
        for group, sign in ((warmer, 1), (cooler, -1)):
            if len(group) < MIN_NIGHTS:
                continue
            to = statistics.median(group)
            if lo is not None:
                to = max(to, lo)
            if hi is not None:
                to = min(to, hi)
            to = _snap(to, step)
            if (to - frm) * sign < step:
                continue  # their program is already there
            out.append({"key": key, "label": LABELS[key], "from": frm, "to": to, "nights": len(group), "of": len(last)})
    return out


def _days_ago(night: Any, today: dt.date, away: set[str] | frozenset[str]) -> int | None:
    """Days from `night` to today, without the nights away in between."""
    try:
        days = (today - dt.date.fromisoformat(str(night))).days
    except ValueError:
        return None
    return days - sum(str(night) < d <= today.isoformat() for d in away) if days > 0 else days


def comfort(obs: list[dict[str, Any]], unit: str, today: dt.date,
            away: set[str] | frozenset[str] = frozenset()) -> dict[str, dict[str, float]]:
    """Per phase, where the sleeper's hand changes stop tonight's changes: {"min": t} while they keep setting it
    warmer than planned (t: the lowest they set), {"max": t} while cooler (the highest they set); both when they do
    both. "Keep": on COMFORT_NIGHTS nights or more of the last COMFORT_SPAN days, the newest at most COMFORT_FRESH days
    ago. The planner and the AI check apply it no further than the sleeper's own program.

    away: the days (ISO) of nights spent in another bed (engine/away.py). They don't count as time gone by: nothing can
    be turned back in a bed nobody is in."""
    step = step_of(unit)
    out: dict[str, dict[str, float]] = {}
    for key in OBSERVED:
        seen = [(o, _days_ago(o["night"], today, away)) for o in obs if o["key"] == key]
        span = [(o, ago) for o, ago in seen if ago is not None and 0 <= ago <= COMFORT_SPAN]
        held: dict[str, float] = {}
        for name, sign, pick in (("min", 1, min), ("max", -1, max)):
            turned = [(o["set"], ago) for o, ago in span if (o["set"] - o["planned"]) * sign >= step]
            if len(turned) >= COMFORT_NIGHTS and min(ago for _, ago in turned) <= COMFORT_FRESH:
                held[name] = pick(t for t, _ in turned)
        if held:
            out[key] = held
    return out
