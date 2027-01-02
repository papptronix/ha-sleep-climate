"""The sleeper's goal: the one thing that matters most to them, and how it is going.

Pure Python (no Home Assistant imports).

One goal at a time, picked in the settings (or none): fall asleep faster, deeper sleep, fewer wake-ups, easier
mornings. It does two things.

It leans the night that way: one small standing change to the phase that goal is about, on top of what the nightly
rules find. It is a preference drawn from the studies, not a rule checked on past nights like those in planner.py, so
it gives way to them: a change the same way on a phase doesn't add up (the larger one applies, the rule's when they are
equal), and it stays inside the same limits.

  asleep    falling asleep 2 °F warmer: warm skin speeds falling asleep (Kräuchi 1999; Raymann 2005)
  deep      deep-sleep hours 2 °F cooler, a little more air: early heat cuts deep sleep (Haskell 1981; Okamoto-Mizuno 2012)
  awake     the late night, by last night's skin and the bedroom: warm = 2 °F cooler with more air (Tsuzuki 2008),
            otherwise 1 °F warmer with less air (Raymann 2008; Haskell 1981); nothing while the ring didn't say
  mornings  before waking 2 °F warmer and 15 minutes longer; waking from light sleep leaves the least grogginess (Tassi &
            Muzet 2000), and a gentle lead-up is the part of that a bed can do

The AI's night gets the goal in its request instead (engine/ai_program.py).

And it is measured, from the ring: last night against the usual (the 60 nights before the goal was set); after
LATELY nights with the goal, the median of the newest LATELY against that. (A week is too short: on 1,000 past nights the
median of 7 nights moved 10 to 25 minutes by itself.) The numbers are shown as they are, also when they got worse."""
from __future__ import annotations

import statistics
from typing import Any

GOALS = ("asleep", "deep", "awake", "mornings")
LATELY = 14       # nights with the goal before "lately" is said, and how many of the newest it is taken from
USUAL = 60        # nights before the goal was set
MIN_USUAL = 5     # ... at least this many with a value
WARM_SKIN_C = 0.15  # last night's skin this far over baseline or more (as planner.WARM_SKIN_C)


def awake_min(phases: str) -> int | None:
    """Minutes awake between falling asleep and the last sleep of the night, from Oura's 5-minute stages."""
    asleep = [i for i, c in enumerate(phases) if c in "123"]
    return 5 * phases[asleep[0]:asleep[-1] + 1].count("4") if asleep else None


def woke_light(phases: str) -> bool | None:
    """The last sleep before waking up was light sleep."""
    last = next((c for c in reversed(phases) if c in "123"), None)
    return None if last is None else last == "2"


def _value(goal: str, n: dict[str, Any]) -> float | None:
    if goal == "asleep":
        return n["latency"] if n["phases"] else None
    if goal == "deep":
        return n["deep"]
    if goal == "awake":
        return awake_min(n["phases"])
    light = woke_light(n["phases"])
    return None if light is None else float(light)


def _middle(goal: str, values: list[float]) -> int:
    """The nights' median; for the mornings, how many of LATELY were from light sleep."""
    return round(statistics.mean(values) * LATELY) if goal == "mornings" else round(statistics.median(values))


def progress(goal: str | None, since: str | None, nights: list[dict[str, Any]], last: dict[str, Any] | None,
             ill: set[str] | frozenset[str] = frozenset()) -> dict[str, Any] | None:
    """How the goal is going: {"goal", "since", "last", "usual", "lately"}; each number is None while there is nothing
    to say. Minutes, but for "mornings": how many of LATELY mornings started from light sleep ("last" stays None).

    since: the day the goal was set (ISO); nights: oldest first, only ones that are over; last: last night, if it is a
    recent one; ill: days that say nothing about an ordinary night here (fever-like nights, nights away)."""
    if goal not in GOALS:
        return None
    seen = [(n["day"], v) for n in nights if n["day"] not in ill and (v := _value(goal, n)) is not None]
    before = [v for d, v in seen if not since or d <= since][-USUAL:]
    after = [v for d, v in seen if since and d > since]
    newest = _value(goal, last) if last else None
    if goal == "mornings":  # one morning is no number: the newest ones, until there are enough with the goal
        newest = None
        if len(after) < LATELY and len(seen) >= LATELY:
            newest = _middle(goal, [v for _, v in seen[-LATELY:]])
    return {"goal": goal, "since": since,
            "last": None if newest is None else round(newest),
            "usual": _middle(goal, before) if len(before) >= MIN_USUAL else None,
            "lately": _middle(goal, after[-LATELY:]) if len(after) >= LATELY else None}


def lean(goal: str | None, steps: dict[str, dict[str, Any]], *, has_fan: bool, skin: float | None,
         warm_room: bool) -> dict[str, Any] | None:
    """Tonight's standing change for the goal, or None: the phase it is for, how far it goes (°F, fan %, minutes), and
    its words.

    steps: the night's steps by key; skin: last night's skin temperature over baseline (°C), None when the ring didn't
    say."""
    if goal == "asleep" and steps["ease"]["minutes"]:
        return {"phase": "ease", "dtemp_f": 2, "topics": ["ease"], "name": "falling asleep", "aim": "to fall asleep faster",
                "science": "Warm skin, hands and feet first, speeds falling asleep (Kräuchi 1999; Raymann 2005)."}
    if goal == "deep" and steps["early"]["minutes"]:
        return {"phase": "early", "dtemp_f": -2, "dfan": 5, "topics": ["early"], "name": "deep-sleep hours",
                "aim": "for deeper sleep",
                "science": "Early heat load cuts deep sleep (Haskell 1981; Okamoto-Mizuno 2012)."}
    if goal == "awake" and (warm_room or skin is not None):
        warm = warm_room or skin >= WARM_SKIN_C
        return {"phase": "late", "dtemp_f": -2 if warm else 1, "dfan": 5 if warm else -5, "name": "late night",
                "aim": "for fewer wake-ups", "topics": ["warm_skin", "late"] if warm else ["late"],
                "because": ("the bedroom is warm" if warm_room else "your skin ran warm last night") if warm
                else "your skin didn't run warm last night",
                "science": ("In warmth, more air and less heat cut the time awake" + (" (Tsuzuki 2008)." if has_fan else
                                                                                       " (Okamoto-Mizuno 2012)."))
                if warm else "Gently warming the skin cuts night-time waking, and cold disturbs sleep more than warmth "
                             "(Raymann 2008; Haskell 1981)."}
    if goal == "mornings" and steps["prewake"]["minutes"]:
        return {"phase": "prewake", "dtemp_f": 2, "dmin": 15, "topics": ["wake"], "name": "before waking",
                "aim": "for an easier morning",
                "science": "Waking from light sleep leaves the least grogginess (Tassi & Muzet 2000)."}
    return None


# What the goal means for the AI that designs a night: the words, and where a bed can help.
AI_GOALS = {
    "asleep": "fall asleep faster. The warm-up and ease phases matter most",
    "deep": "get more deep sleep. The early phase matters most: heat in it cuts deep sleep",
    "awake": "wake up less at night. The late phase matters most: after nights with warm skin a cooler bed with moving air "
             "helps, otherwise cold wakes more than gentle warmth",
    "mornings": "wake up easier. The prewake phase matters most: a gentle lead-up to the wake-up (its time is not yours to "
                "choose)",
}
