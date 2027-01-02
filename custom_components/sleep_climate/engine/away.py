"""Nights away: telling the nights slept in another bed from the ones in this one.

Pure Python (no Home Assistant imports).

The ring goes along on a trip, the bed doesn't: a night in another bed, another room and another climate says little about
how the sleeper does in this one. So with an entity that says when they are away (the "Nights away" setting: a person,
a helper such as input_boolean.away_mode, a calendar, a bed or presence sensor), those nights are left out of

  the usual values   the baseline, the usual wake-up, the deep-sleep hours, the sleep amount, the best wake-up
  the nightly rules  what last night and the last nights ask for
  the goal           how it is going
  the AI's night     they are not listed for it
  comfort            the days since the sleeper last turned a phase back by hand (engine/learn.py) stand still

Two things are about the body, not the bed, and still count: the fever-like nights of the sick plan, and Oura's HRV balance and
resting heart rate on the first night back.

A night was spent away when the entity said so for more than half of the time between going to bed and getting up, as
far as that is known; known for less than half of the night, it counts as any other night."""
from __future__ import annotations

import datetime as dt

UNKNOWN = ("unknown", "unavailable", "", None)
# A person or a device tracker is away in every zone but home ("not_home", "Work", "Grandma's").
TRACKED = ("person", "device_tracker")
# A sensor that is on while somebody is there; every other entity is on while they are away.
HERE_WHEN_ON = ("occupancy", "presence")

Reading = tuple[dt.datetime, bool | None]


def is_away(entity_id: str, state: str | None, device_class: str | None = None) -> bool | None:
    """What one state of the picked entity says; None when it says nothing."""
    if state in UNKNOWN:
        return None
    domain = entity_id.split(".", 1)[0]
    if domain in TRACKED:
        return state != "home"
    if domain == "binary_sensor" and device_class in HERE_WHEN_ON:
        return state == "off"
    return state == "on"


def night(readings: list[Reading], start: dt.datetime, end: dt.datetime) -> bool | None:
    """Whether the night from `start` to `end` was spent away. readings: (since when, is_away's answer), oldest first;
    each holds until the next. None: too little is known."""
    away = known = 0.0
    for i, (since, said) in enumerate(readings):
        until = readings[i + 1][0] if i + 1 < len(readings) else end
        seconds = (min(until, end) - max(since, start)).total_seconds()
        if said is None or seconds <= 0:
            continue
        known += seconds
        away += seconds if said else 0
    if known <= 0 or known < (end - start).total_seconds() / 2:
        return None
    return away > known / 2
