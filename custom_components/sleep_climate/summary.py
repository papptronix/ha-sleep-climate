"""The optional AI-written note for tonight's program: one or two sentences on what changes and why.

Written through Home Assistant's AI Task (any provider the user has set up), in the background when a program
starts. Only tonight's plan is sent: the steps against normal, the changes and their reasons, the end time, and the
studies picked for tonight (engine/studies.py: what each found, in one sentence), which the note cites as [1], [2]."""
from __future__ import annotations

import datetime as dt
from typing import Any

from homeassistant.util import dt as dt_util

from .engine.studies import prompt_lines

PROMPT = """You write the caption above a small chart in {name}'s Home Assistant app, shown once when their bed's \
night program starts. The chart has two lines: {base} (dashed) and tonight's (solid).

In one or two short sentences (45 words at most), say what is different tonight from {base} (temperature, fan, \
timing) and why, from the reasons below. Call it {base}, not "normal". Talk to {name} directly ("you"). \
Plain words, temperatures in {unit}, times \
like 8:40 AM. No greeting, no emoji, no markdown, no numbers you weren't given. {same} Write in this language: {language}.

Back the why with the studies listed at the end: put what a study found in your own plain words where it fits a \
reason, followed by its number in square brackets, like "since a cooler bed brings deeper sleep [2]". Cite one or \
two studies, three at most, and only for something the study's finding says; don't name the authors.

{shape}Tonight (step: from-to, temperature, fan; {base} in brackets):
{steps}
Tonight ends at {end}; {base} would end at {normal_end}.
Reasons for tonight's changes, from {name}'s Oura ring:
{reasons}
{studies}"""


def _clock(iso: str) -> str:
    return dt_util.as_local(dt_util.parse_datetime(iso)).strftime("%I:%M %p").lstrip("0")


def prompt(name: str, run: dict[str, Any], unit: str, language: str) -> str:
    """The instructions for the AI, from a run (NightRunner.preview's result)."""
    base = "the recommended program" if run.get("program_source") == "recommended" else "your biorhythm"
    lines = []
    for s in run["schedule"]:
        fan = f", fan {s['fan']}%" if s.get("fan") is not None else ""
        normal = s.get("normal_temp", s["temp"])
        nfan = f", fan {s.get('normal_fan', s.get('fan'))}%" if s.get("fan") is not None else ""
        lines.append(f"- {s['label']}: {_clock(s['start'])}-{_clock(s['end'])}, {s['temp']}{unit}{fan} "
                     f"[{normal}{unit}{nfan}]")
    normal_end = run["normal_schedule"][-1]["end"] if run.get("normal_schedule") else run["end"]
    reasons = [f"- {c.get('why') or c.get('short')}" for c in run.get("changes") or []]
    if not run.get("plan_used"):  # a lie-in is still said (it's about the start time, not the Oura data)
        reasons = [f"- none: no recent Oura data, so {base} runs as it is"] + [
            f"- {c['why']}" for c in run.get("changes") or [] if c.get("key") == "lie_in"]
    found = run.get("studies") or []
    cited = (("Studies (number, who, what kind, what it found):\n" + prompt_lines(found)) if found
             else "No studies tonight: don't cite any.")
    shape = ("The recommended program is built from sleep research, so don't say tonight \"matches\" or \"is the same "
             "as\" it. Say in one short sentence what its shape does for " + name + " (a warm start to fall asleep, "
             "cooler deep-sleep hours, a warm finish to wake up), citing the studies, then any change tonight.\n\n"
             if run.get("program_source") == "recommended" else "")
    same = "" if run.get("program_source") == "recommended" else f"If tonight is the same as {base}, say so in one sentence."
    return PROMPT.format(name=name, unit=unit, language=language, base=base, shape=shape, same=same,
                         steps="\n".join(lines), end=_clock(run["end"]),
                         normal_end=_clock(normal_end), reasons="\n".join(reasons) or f"- none: {base} as it is",
                         studies=cited)


def text_of(response: Any) -> str:
    """The sentence from an ai_task.generate_data response."""
    data = (response or {}).get("data") if isinstance(response, dict) else None
    text = data if isinstance(data, str) else ""
    return " ".join(text.split())[:500]


WAIT = dt.timedelta(seconds=30)  # longer than this and the note is left out
