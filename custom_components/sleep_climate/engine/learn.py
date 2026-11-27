"""Learning from the sleeper's own changes: when they keep setting a phase warmer or cooler than planned, suggest
making that their normal.

Pure Python (no Home Assistant imports). An observation is taken at the end of each night phase while a program
runs: the temperature the bed was set to then, against the plan's. A change made from the remote, the app or the
controls during that phase shows up as the difference.
"""
from __future__ import annotations

import statistics
from typing import Any

from .program import LABELS, NIGHT_PHASES

WINDOW = 5  # the last this many nights of a phase count
MIN_NIGHTS = 3  # changed the same way on at least this many of them
KEEP = 60  # observations kept


def step_of(unit: str) -> float:
    return 0.5 if unit == "°C" else 1.0


def observe(obs: list[dict[str, Any]], night: str, key: str, planned: float, setting: float | None) -> list[dict[str, Any]]:
    """Add one observation (a phase ended with the bed set to `setting`); one per phase per night."""
    if setting is None or key not in NIGHT_PHASES:
        return obs
    out = [o for o in obs if not (o["night"] == night and o["key"] == key)]
    out.append({"night": night, "key": key, "planned": planned, "set": setting})
    return out[-KEEP:]


def forget(obs: list[dict[str, Any]], key: str) -> list[dict[str, Any]]:
    """After the normal program changed for a phase, its old observations no longer count."""
    return [o for o in obs if o["key"] != key]


def suggestions(obs: list[dict[str, Any]], normal: list[dict[str, Any]], unit: str) -> list[dict[str, Any]]:
    """[{key, label, from, to, nights, of}] for each night phase set the same way on MIN_NIGHTS of its last WINDOW
    nights. `to` is the normal temperature moved by the median of those changes."""
    step = step_of(unit)
    by = {s["key"]: s for s in normal}
    out = []
    for key in NIGHT_PHASES:
        last = [o for o in obs if o["key"] == key][-WINDOW:]
        deltas = [o["set"] - o["planned"] for o in last]
        for group in ([d for d in deltas if d >= step], [d for d in deltas if d <= -step]):
            if len(group) < MIN_NIGHTS or key not in by:
                continue
            delta = round(statistics.median(group) / step) * step
            frm = by[key]["temp"]
            to = frm + delta
            to = int(to) if float(to).is_integer() else to
            out.append({"key": key, "label": LABELS[key], "from": frm, "to": to, "nights": len(group), "of": len(last)})
    return out
