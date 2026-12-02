"""AI-designed nights (the "AI program" option): instead of the sleeper's own program adjusted by the nightly rules,
the AI designs the whole night (the six phases' temperatures, fan speeds and lengths) from their recent Oura nights
and the study library, and says why.

Pure Python (no Home Assistant imports). `prompt` writes the request; `parse` checks the answer and makes it safe:
the six phases in order, temperatures inside the bed's limits (the sleeper's own limits, else the device's), night fan
speeds inside the night fan range, each phase's length inside a sane range. An answer that can't be read raises
ValueError, and the night falls back to the sleeper's own program (runner.py). The wake-up time is not the AI's: the
night still ends at the morning's wake-up from the Mornings settings.
"""
from __future__ import annotations

import datetime as dt
import json
import re
from typing import Any

from . import program
from .studies import cite, prompt_lines

NIGHTS = 14          # recent nights shown night by night
BASELINE = 60        # nights for the usual values
HYPNOGRAMS = 3       # the newest nights' 5-minute sleep stages
MINUTES = {          # each phase's allowed length (late fills the rest of the night)
    "warmup": (0, 30), "ease": (0, 120), "early": (60, 300), "prewake": (0, 90), "wake": (0, 30),
}
STUDY_TOPICS = ("early", "late", "warm_skin", "air", "timing", "wake", "room", "strain", "general")

PROMPT = """You design {name}'s night for a bed climate device ({device}), from their recent Oura ring nights and \
sleep research. You set the whole night: no fixed program to follow. The night has six phases, in this order:
- warmup: a short burst when they get into bed
- ease: easing down while they fall asleep
- early: the deep-sleep hours (most deep sleep comes in the first sleep cycles)
- late: the rest of the night (mostly REM); it has no length: it fills the time left until the wake-up
- prewake: getting ready to wake
- wake: a short burst at the wake-up time, then the bed turns off

Limits (stay inside them): temperature {tmin}-{tmax}{unit}{fanlimits}; minutes: warmup 0-30, ease 0-120, early \
60-300, prewake 0-90, wake 0-30.{room}
For comparison only, the program they set themselves: {normal}

Their nights (newest last; times are local; minutes; HR in bpm; HRV in ms; temp = Oura's body temperature deviation \
from their normal, in °C):
{nights}
Usual over the last {base_n} nights: {usual}
The newest nights' sleep stages, one character per 5 minutes from getting into bed (1 deep, 2 light, 3 REM, 4 awake):
{hypnograms}

Studies you may cite by number:
{studies}

Design tonight from what their data shows (when deep sleep and wakefulness happen, heart rate and HRV, body \
temperature) and what the studies found. Answer with JSON only, no other text:
{{"summary": "<what tonight is in 2 to 4 words, like Cooler deep sleep>",
 "steps": {{"warmup": {{"temp": <number>, "fan": {fanv}, "minutes": <whole number>}}, "ease": {{...}}, \
"early": {{...}}, "late": {{"temp": <number>, "fan": {fanv}}}, "prewake": {{...}}, "wake": {{...}}}},
 "reasons": [{{"steps": ["<phase>", ...], "short": "<at most 12 words>", "why": "<one or two plain sentences, from \
their data>", "cite": [<study numbers>]}}],
 "note": "<one or two short sentences (45 words at most) to {name} ("you") on tonight's design and why, citing \
studies like [2]>"}}
Two to four reasons. Temperatures in {unit}. Write the words in this language: {language}."""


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


def prompt(name: str, nights: list[dict[str, Any]], readiness: dict[str, dict[str, Any]], profile: dict[str, Any],
           studies: list[dict[str, Any]], language: str, device: str = "heated and cooled air") -> str:
    """The request to the AI. nights: planner.nights_by_day's result (oldest first)."""
    unit = profile.get("unit", "°F")
    has_fan = profile.get("fan_min") is not None
    recent = nights[-NIGHTS:]
    base = nights[-BASELINE:]
    usual = ", ".join(f"{k} {_r(_median([n[k] for n in base]))}" for k in
                      ("latency", "total", "deep", "rem", "awake", "late_awake", "hrv", "lowest_hr")) if base else "-"
    hyp = "\n".join(f"{n['day']} from {_clock(n['start'])}: {n['phases']}" for n in nights[-HYPNOGRAMS:] if n.get("phases"))
    room = profile.get("room_temp")
    tmin, tmax = limits(profile)
    return PROMPT.format(
        name=name, device=device, unit=unit, language=language,
        tmin=f"{tmin:g}", tmax=f"{tmax:g}",
        fanlimits=(f"; fan {profile['fan_min']}-{profile['fan_max']}% during the night (warmup and wake may go up "
                   "to 100%)") if has_fan else "; this bed has no fan",
        fanv="<whole number>" if has_fan else "null",
        room=f"\nThe bedroom is {room}{unit} now." if room is not None else "",
        normal="; ".join(_step_text(s, unit) for s in profile["normal"]),
        nights="\n".join(_night_line(n, readiness) for n in recent) or "none yet",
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
    if isinstance(x, bool):
        return None
    if isinstance(x, (int, float)):
        return float(x)
    if isinstance(x, str):
        try:
            return float(x.strip().rstrip("%°FC "))
        except ValueError:
            return None
    return None


def parse(text: str, profile: dict[str, Any], studies: list[dict[str, Any]]) -> dict[str, Any]:
    """The AI's answer, checked and made safe: {"steps", "changes", "summary", "note", "note_refs"}.
    Raises ValueError when it can't be used."""
    data = _json(text)
    raw = data.get("steps")
    if not isinstance(raw, dict):
        raise ValueError("no steps")
    unit = profile.get("unit", "°F")
    tmin, tmax = limits(profile)
    has_fan = profile.get("fan_min") is not None
    normal = {s["key"]: s for s in profile["normal"]}
    steps = []
    for key in program.PHASES:
        s = raw.get(key)
        if not isinstance(s, dict):
            raise ValueError(f"no {key} step")
        temp = _num(s.get("temp"))
        if temp is None:
            raise ValueError(f"{key}: no temperature")
        temp = min(max(temp, tmin), tmax)
        temp = round(temp * 2) / 2 if unit == "°C" else round(temp)
        fan = None
        if has_fan:
            f = _num(s.get("fan"))
            if f is None:
                f = normal[key].get("fan")
            lo = profile["fan_min"]
            hi = 100 if key in ("warmup", "wake") else profile["fan_max"]
            fan = int(min(max(round(f if f is not None else lo), lo), hi))
        minutes = None
        if key != "late":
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
    note, refs = cite(str(data.get("note") or "").strip()[:600], studies)
    return {"steps": steps, "changes": changes, "summary": str(data.get("summary") or "AI-designed night")[:60],
            "note": note or None, "note_refs": refs if note else []}


def study_asks() -> list[dict[str, Any]]:
    """The topics the AI gets studies on (one each): every part of the night it designs."""
    return [{"topics": [t], "why": "", "science": "", "short": ""} for t in STUDY_TOPICS]
