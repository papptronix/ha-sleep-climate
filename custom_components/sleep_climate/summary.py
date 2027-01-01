"""The optional AI-written note for tonight's program: one short sentence on why it is as it is.

Written through Home Assistant's AI Task (any provider the user has set up), in the background when a program
starts, in Home Assistant's language. Only tonight's plan is sent: the steps against normal, the changes and their
reasons, and the end time. The reasons themselves and the studies stand under "Why" in the pop-up, as the plan has them."""
from __future__ import annotations

import datetime as dt
from typing import Any

from homeassistant.util import dt as dt_util

from .engine import words

PROMPT = """You write the caption above a small chart in {name}'s Home Assistant app, shown once when their bed's \
night program starts. The chart has two lines: {base} (dashed) and tonight's (solid).

In one sentence of at most 15 words, say why tonight differs from {base}, from the reasons below, like "You woke a \
lot last night and the bedroom is cool." Only the cause: the chart already shows what changes, and the numbers are \
elsewhere. Call it {base}, not "normal". Talk to {name} directly ("you"). Plain words, no greeting, no emoji, no \
markdown. {same} Write in this language: {language}.

{shape}Tonight (step: from-to, temperature, fan; {base} in brackets):
{steps}
Tonight ends at {end}; {base} would end at {normal_end}.
Reasons for tonight's changes, from {name}'s Oura ring:
{reasons}"""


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
    shape = ("The recommended program is built from sleep research, so don't say tonight \"matches\" or \"is the same "
             "as\" it. Without a change tonight, say in those 15 words what its shape does for " + name + " (a warm start to fall "
             "asleep, cooler deep-sleep hours, a warm finish to wake up).\n\n"
             if run.get("program_source") == "recommended" else "")
    same = "" if run.get("program_source") == "recommended" else f"If tonight is the same as {base}, say so in one sentence."
    return PROMPT.format(name=name, unit=unit, language=language, base=base, shape=shape, same=same,
                         steps="\n".join(lines), end=_clock(run["end"]),
                         normal_end=_clock(normal_end), reasons="\n".join(reasons) or f"- none: {base} as it is")


def text_of(response: Any) -> str | None:
    """The sentence from an ai_task.generate_data response; None when it is no single line (engine/words.py)."""
    data = (response or {}).get("data") if isinstance(response, dict) else None
    return words.brief(data if isinstance(data, str) else None)


WAIT = dt.timedelta(seconds=30)  # longer than this and the note is left out
