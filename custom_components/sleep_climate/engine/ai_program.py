"""AI-designed nights (the "AI program" option): instead of the sleeper's own program adjusted by the nightly rules,
the AI designs the night (the six phases' temperatures, fan speeds and lengths) from their recent Oura nights and the
study library, and says why.

The sleeper's own program is the comfort baseline: it is what they chose to sleep in. The AI starts from it, changes
a phase only for a reason in the data, and stays within 6 °F (3.5 °C) of it in every phase. (Left free, its nights
drifted 5 to 15 °F from what the sleeper set by hand every evening.) Their goal, if they picked one (engine/goal.py), is
what it leans the night toward. It is told which signals carry over to the next
night and which don't, and where the sleeper keeps turning a phase back by hand (as a limit on that phase: "ease not
cooler than 90"; not the nights or what they set). Fever-like nights (engine/sick.py) and nights in another bed
(engine/away.py) are left out of what it is sent: they say nothing about an ordinary night in this one. After a night away
it gets that night's heart rate, HRV and body temperature alone.

Pure Python (no Home Assistant imports). `prompt` writes the request; `parse` checks the answer: the six phases in
order; every temperature a finite number near the bed's range (an answer in the wrong unit or far outside it is
refused, not squeezed into the range); each phase within 6 °F of the sleeper's own and inside the limits; not pushed
the way the sleeper keeps undoing by hand; night fan speeds inside the night fan range; each phase's length inside a
sane range, the wake step as long as the sleeper's own (a "best" wake-up is timed for it). When a phase had to be
kept where the sleeper keeps putting it, the AI's own words may no longer fit the night: its note is dropped, its
reasons for those phases too, and the title and a line say what runs instead. `tidy` keeps its words few: a note of one
sentence (engine/words.py), and no reason for what didn't change. A design that is the sleeper's own
program, step for step, is titled as that (the AI's title would read as a change). An answer that can't be
used raises ValueError, and the night falls back to the sleeper's own program (runner.py). The wake-up time is not
the AI's: the night still ends at the morning's wake-up from the Mornings settings.
"""
from __future__ import annotations

import datetime as dt
import json
import math
import re
from typing import Any

from . import planner, program, words
from .goal import AI_GOALS
from .studies import prompt_lines

NIGHTS = 14          # recent nights shown night by night
BASELINE = 60        # nights for the usual values
HYPNOGRAMS = 3       # the newest nights' 5-minute sleep stages
MINUTES = {          # each phase's allowed length (late fills the rest of the night; wake keeps the sleeper's own)
    "warmup": (0, 30), "ease": (0, 120), "early": (60, 300), "prewake": (0, 90),
}
# A temperature this far outside the limits isn't a design to trim: it is an answer in the wrong unit, or nonsense.
FAR_OUTSIDE = {"°F": 15, "°C": 8}
AS_IT_IS = "your program as it is"  # tonight's title when the night that runs is the sleeper's own program
STUDY_TOPICS = ("early", "late", "warm_skin", "air", "timing", "wake", "room", "strain", "general")

PROMPT = """You design {name}'s night for a bed climate device ({device}), from their recent Oura ring nights and \
sleep research. The night has six phases, in this order:
- warmup: a short burst when they get into bed
- ease: easing down while they fall asleep
- early: the deep-sleep hours (most deep sleep comes in the first sleep cycles)
- late: the rest of the night (mostly REM); it has no length: it fills the time left until the wake-up
- prewake: getting ready to wake
- wake: a short burst at the wake-up time, then the bed turns off

The program {name} set themselves is what they find comfortable. Start from it: {normal}
Change a phase only for a reason their nights show{or_goal}, and keep every phase within {band}{unit} of theirs. A night \
that needs no change is their program as it is.{goal}

Limits (stay inside them): temperature {tmin}-{tmax}{unit}{fanlimits}; minutes: warmup 0-30, ease 0-120, early \
60-300, prewake 0-90; the wake step keeps their {wake_min} minutes.{keep}

Their nights (newest last; times are local; minutes; HR in bpm; HRV in ms; temp = Oura's body temperature deviation \
from their normal, in °C):
{nights}{away}
Usual over the last {base_n} nights: {usual}
The newest nights' sleep stages, one character per 5 minutes from getting into bed (1 deep, 2 light, 3 REM, 4 awake):
{hypnograms}

What carries over to the next night, in ring data like theirs: waking after the first 3 hours of sleep, little deep \
sleep over several nights in a row, a body temperature 0.4 °C or more over normal last night. What does not: one \
slow night to fall asleep, one early waking, one short night. Don't design tonight around a single odd night.

Studies you may cite by number:
{studies}

Design tonight from what their data shows (when deep sleep and wakefulness happen, heart rate and HRV, body \
temperature) and what the studies found. Answer with JSON only, no other text:
{{"summary": "<what tonight is in 2 to 4 words, like Cooler deep sleep>",
 "steps": {{"warmup": {{"temp": <number>, "fan": {fanv}, "minutes": <whole number>}}, "ease": {{...}}, \
"early": {{...}}, "late": {{"temp": <number>, "fan": {fanv}}}, "prewake": {{...}}, "wake": {{...}}}},
 "note": "<one sentence of at most 15 words to {name} ("you"): why tonight is as it is, like You ran warm and woke a \
lot last night.>",
 "reasons": [{{"steps": ["<phase>", ...], "short": "<at most 6 words>", "why": "<one sentence of at most 18 words: what \
their nights show, with the number, and what you changed for it>", "cite": [<study numbers>]}}]}}
The note stands under a chart of the night: say only the cause, not what the chart shows, no study numbers. One to three \
reasons, one for each phase or group of phases you changed, none for what stays as it was. Each reason must add \
something to the note. Plain words, no jargon. Temperatures in {unit}. Write the words in this language: {language}."""


def limits(profile: dict[str, Any]) -> tuple[float, float]:
    """The coolest and warmest temperatures the AI may use: the sleeper's own limits, else the bed's; when neither is
    known (the bed offline, nothing set), a range around the sleeper's own program (10 °F / 5 °C below its coolest,
    5 °F / 3 °C above its warmest)."""
    temps = [float(s["temp"]) for s in profile["normal"]]
    below, above = (5, 3) if profile.get("unit") == "°C" else (10, 5)
    lo = profile.get("temp_min")
    hi = profile.get("temp_max")
    return (float(lo) if lo is not None else min(temps) - below, float(hi) if hi is not None else max(temps) + above)


def _clock(t: dt.datetime) -> str:
    return t.strftime("%H:%M")


def _r(x: Any, nd: int = 0) -> Any:
    return None if x is None else (round(x, nd) if nd else round(x))


def _night_line(n: dict[str, Any], readiness: dict[str, dict[str, Any]]) -> str:
    temp = (readiness.get(n["day"]) or {}).get("temperature_deviation")
    return (f"{n['day']}: bed {_clock(n['start'])}-{_clock(n['end'])}, asleep after {_r(n['latency'])}, total sleep "
            f"{_r(n['total'])}, deep {_r(n['deep'])}, REM {_r(n['rem'])}, awake {_r(n['awake'])} (after the first 3 h: "
            f"{_r(n['late_awake'])}), efficiency {n.get('efficiency')}, HR avg {n.get('hr')} lowest {n.get('lowest_hr')}, "
            f"HRV {n.get('hrv')}" + (f", temp {temp:+.2f}" if isinstance(temp, (int, float)) else ""))


def _median(xs: list[float]) -> float | None:
    xs = sorted(x for x in xs if isinstance(x, (int, float)))
    if not xs:
        return None
    m = len(xs) // 2
    return xs[m] if len(xs) % 2 else (xs[m - 1] + xs[m]) / 2


def _step_text(s: dict[str, Any], unit: str) -> str:
    fan = f", fan {s['fan']}%" if s.get("fan") is not None else ""
    mins = f", {s['minutes']} min" if s.get("minutes") is not None else ", rest of the night"
    return f"{s['key']} {s['temp']}{unit}{fan}{mins}"


def _keep_text(profile: dict[str, Any], unit: str) -> str:
    """Where the sleeper keeps turning a phase back by hand (profile["comfort"], learn.comfort's result), as limits
    for the prompt ("" when there are none). Only the limit is sent: not the nights, nor what was planned or set."""
    own = {s["key"]: s["temp"] for s in profile["normal"]}
    parts = []
    for key in program.PHASES:
        held = (profile.get("comfort") or {}).get(key) or {}
        if "min" in held:
            parts.append(f"{key} not cooler than {min(held['min'], own[key]):g}{unit}")
        if "max" in held:
            parts.append(f"{key} not warmer than {max(held['max'], own[key]):g}{unit}")
    return f" They keep turning these back by hand, so: {'; '.join(parts)}." if parts else ""


def _away_text(nights: list[dict[str, Any]], readiness: dict[str, dict[str, Any]], ill: frozenset[str] | set[str],
               away: frozenset[str] | set[str], today: dt.date | None) -> str:
    """The nights in another bed among the newest NIGHTS: how many, and when last night was one, how the body did ("" when
    there are none). Not when the newest night is an older one (a ring that hasn't synced since the trip)."""
    gone = [n for n in nights[-NIGHTS:] if n["day"] in away]
    if not gone:
        return ""
    last = nights[-1]
    n = len(gone)
    text = ("\n1 recent night in another bed is" if n == 1 else f"\n{n} recent nights in another bed are") + (
        " not listed: read nothing into the gap.")
    recent = today is not None and last["day"] >= (today - dt.timedelta(days=1)).isoformat()
    if recent and last["day"] in away and last["day"] not in ill:
        temp = (readiness.get(last["day"]) or {}).get("temperature_deviation")
        text += (f" Last night was one: only how their body did counts from it: HR avg {last.get('hr')} lowest "
                 f"{last.get('lowest_hr')}, HRV {last.get('hrv')}"
                 + (f", temp {temp:+.2f}" if isinstance(temp, (int, float)) else "") + ".")
    return text


def prompt(name: str, nights: list[dict[str, Any]], readiness: dict[str, dict[str, Any]], profile: dict[str, Any],
           studies: list[dict[str, Any]], language: str, device: str = "heated and cooled air",
           ill: frozenset[str] | set[str] = frozenset(), away: frozenset[str] | set[str] = frozenset(),
           today: dt.date | None = None) -> str:
    """The request to the AI. nights: planner.nights_by_day's result (oldest first, only nights that are over);
    ill: the days of fever-like nights (engine/sick.py), which are left out of everything sent; away: those of nights in
    another bed (engine/away.py), of which the AI only gets how many there were and, when last night (as of `today`) was
    one, the body's own numbers.

    The bedroom's temperature isn't in it: a design is made in the morning, and the room at bedtime is what counts
    (planner.apply_room moves the night for it when the program starts)."""
    unit = profile.get("unit", "°F")
    has_fan = profile.get("fan_min") is not None
    well = [n for n in nights if n["day"] not in ill and n["day"] not in away]
    recent = well[-NIGHTS:]
    base = well[-BASELINE:]
    usual = ", ".join(f"{k} {_r(_median([n[k] for n in base]))}" for k in
                      ("latency", "total", "deep", "rem", "awake", "late_awake", "hrv", "lowest_hr")) if base else "-"
    hyp = "\n".join(f"{n['day']} from {_clock(n['start'])}: {n['phases']}" for n in well[-HYPNOGRAMS:] if n.get("phases"))
    tmin, tmax = limits(profile)
    goal = AI_GOALS.get(profile.get("goal") or "")
    return PROMPT.format(
        name=name, device=device, unit=unit, language=language,
        or_goal=" or their goal asks for" if goal else "",
        goal=(f"\n\nWhat matters most to {name}: to {goal}. Lean the night toward it, a little, where their nights don't speak "
              "against it; don't trade the rest of the night for it.") if goal else "",
        tmin=f"{tmin:g}", tmax=f"{tmax:g}", band=f"{program.delta_f_to_unit(planner.MAX_SHIFT_F, unit):g}",
        fanlimits=(f"; fan {profile['fan_min']}-{profile['fan_max']}% during the night (warmup and wake may go up "
                   "to 100%)") if has_fan else "; this bed has no fan",
        fanv="<whole number>" if has_fan else "null",
        keep=_keep_text(profile, unit),
        wake_min=int(profile["normal"][-1].get("minutes") or 0),
        normal="; ".join(_step_text(s, unit) for s in profile["normal"]),
        nights="\n".join(_night_line(n, readiness) for n in recent) or "none yet",
        away=_away_text(nights, readiness, ill, away, today),
        base_n=len(base), usual=usual, hypnograms=hyp or "none",
        studies=prompt_lines(studies) if studies else "none: don't cite any",
    )


def _json(text: str) -> dict[str, Any]:
    """The JSON object in the answer (also inside a ```json block or with words around it)."""
    m = re.search(r"\{.*\}", text or "", re.S)
    if not m:
        raise ValueError("no JSON in the answer")
    data = json.loads(m.group(0))
    if not isinstance(data, dict):
        raise ValueError("the answer isn't a JSON object")
    return data


def _num(x: Any) -> float | None:
    """A finite number from the answer (also "35%" or "98°F"), else None."""
    if isinstance(x, bool):
        return None
    if isinstance(x, str):
        try:
            x = float(x.strip().rstrip("%°FC "))
        except ValueError:
            return None
    if isinstance(x, (int, float)) and math.isfinite(x):
        return float(x)
    return None


def parse(text: str, profile: dict[str, Any], studies: list[dict[str, Any]]) -> dict[str, Any]:
    """The AI's answer, checked: {"steps", "changes", "summary", "note", "note_refs"}.
    Raises ValueError when it can't be used."""
    data = _json(text)
    raw = data.get("steps")
    if not isinstance(raw, dict):
        raise ValueError("no steps")
    unit = profile.get("unit", "°F")
    tmin, tmax = limits(profile)
    far = FAR_OUTSIDE.get(unit, 15)
    has_fan = profile.get("fan_min") is not None
    normal = {s["key"]: s for s in profile["normal"]}
    steps = []
    held: list[tuple[str, str]] = []
    for key in program.PHASES:
        s = raw.get(key)
        if not isinstance(s, dict):
            raise ValueError(f"no {key} step")
        temp = _num(s.get("temp"))
        if temp is None:
            raise ValueError(f"{key}: no temperature")
        if not tmin - far <= temp <= tmax + far:
            raise ValueError(f"{key}: {temp:g}{unit} is far outside {tmin:g}-{tmax:g}{unit} (the wrong unit?)")
        # Near the sleeper's own setting and inside the limits (which never move their own setting), and not the way
        # they keep undoing by hand.
        own = {"key": key, "label": program.LABELS[key], "normal_temp": normal[key]["temp"]}
        lo, hi = planner.bounds(own, profile)
        own["temp"] = min(max(temp, lo), hi)
        if text := planner.comfort_hold(own, profile):
            held.append((key, text))
        temp = round(own["temp"] * 2) / 2 if unit == "°C" else round(own["temp"])
        fan = None
        if has_fan:
            f = _num(s.get("fan"))
            if f is None:
                f = normal[key].get("fan")
            lo = profile["fan_min"]
            hi = 100 if key in ("warmup", "wake") else profile["fan_max"]
            fan = int(min(max(round(f if f is not None else lo), lo), hi))
        minutes = None
        if key == "wake":
            # The sleeper's own length: a "best" wake-up is timed so this burst starts at the best moment.
            minutes = int(normal[key].get("minutes") or 0)
        elif key != "late":
            m = _num(s.get("minutes"))
            if m is None:
                raise ValueError(f"{key}: no length")
            lo, hi = MINUTES[key]
            minutes = int(min(max(round(m), lo), hi))
        steps.append({"key": key, "label": program.LABELS[key], "temp": temp, "fan": fan, "minutes": minutes,
                      "normal_temp": normal[key]["temp"], "normal_fan": normal[key].get("fan"),
                      "normal_minutes": normal[key].get("minutes")})
    program.validate([{k: s[k] for k in ("key", "label", "temp", "fan", "minutes")} for s in steps])
    changes = []
    for i, r in enumerate(data.get("reasons") or []):
        if not isinstance(r, dict) or not (r.get("short") or r.get("why")):
            continue
        nums = [int(n) for n in (r.get("cite") or []) if isinstance(n, (int, float)) and 1 <= int(n) <= len(studies)]
        changes.append({
            "key": f"ai{i + 1}", "steps": [k for k in (r.get("steps") or []) if k in program.PHASES],
            "temp": 0, "fan": 0, "minutes": 0, "topics": [], "science": "",
            "short": str(r.get("short") or r.get("why"))[:160], "why": str(r.get("why") or r.get("short"))[:600],
            "refs": [{"t": studies[n - 1]["t"], "u": studies[n - 1]["u"]} for n in dict.fromkeys(nums)],
        })
        if len(changes) == 4:
            break
    note = str(data.get("note") or "")
    summary = str(data.get("summary") or "AI-designed night")[:60]
    if held:
        # A phase was kept where the sleeper keeps putting it by hand, so the AI's own words may describe a night
        # that isn't this one. What runs is said instead: its reasons for the other phases, what was kept, a title
        # from the steps themselves, and no note.
        kept = {key for key, _ in held}
        changes = [c for c in changes if not c["steps"] or set(c["steps"]) - kept]
        changes.extend(planner.held_change(key, text) for key, text in held)
        parts = [f"{s['label'].lower()} {s['temp'] - s['normal_temp']:+g}°" for s in steps if s["temp"] != s["normal_temp"]]
        summary = (", ".join(parts) or AS_IT_IS)[:60]
        note = ""
    elif all((s["temp"], s["fan"], s["minutes"]) == (s["normal_temp"], s["normal_fan"], s["normal_minutes"])
             for s in steps):
        # The AI kept the sleeper's program: its own title ("Warmer start, steady night") would read as a change.
        summary = AS_IT_IS
    return tidy({"steps": steps, "changes": changes, "summary": summary, "note": note})


def tidy(night: dict[str, Any]) -> dict[str, Any]:
    """The AI's words, kept few (also those of a night designed by an earlier version): the note as one sentence (None
    where it isn't one: its first reason's few words are said then), and no reason that is only about phases left as
    they were."""
    moved = {s["key"] for s in night["steps"]
             if (s["temp"], s.get("fan"), s.get("minutes")) != (s.get("normal_temp"), s.get("normal_fan"), s.get("normal_minutes"))}
    changes = [{"cause": ("ai", c["short"].strip(" .")), **c} for c in night["changes"]
               if c.get("key") == "comfort" or not c.get("steps") or moved & set(c["steps"])]
    return {**night, "changes": changes, "note": words.brief(night.get("note"))}


def study_asks() -> list[dict[str, Any]]:
    """The topics the AI gets studies on (one each): every part of the night it designs."""
    return [{"topics": [t], "why": "", "science": "", "short": ""} for t in STUDY_TOPICS]
