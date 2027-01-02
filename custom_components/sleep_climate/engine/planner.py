"""Tonight's plan: the sleeper's normal program, adjusted from their recent Oura nights.

Pure Python (no Home Assistant imports). Input: Oura API v2 `sleep` and `daily_readiness` documents and a profile;
output: tonight's steps, the reasons for each change (with the studies behind them), and how the morning ends.

Each night, against the sleeper's own baseline (median and robust spread of their last 60 nights), a few small,
capped changes are made. Each rule was checked on 1,400 past Oura nights of two sleepers (replayed before any
adjustment ran): it fires only on a problem that carries over to the next night, the night it acts on, and only in
the direction their own nights and the published findings agree on:

  late    Awake after the first 3 hours of last night's sleep (carries over: +13-17 min the next night): late night
          +2 °F (+3 if 2 of the last 3 nights), less air; only if last night's skin wasn't warm (under +0.15 °C) and
          the bedroom isn't warm, since warm-skin nights had MORE waking (Raymann 2008; Haskell 1981).
  early   Little deep sleep over the last nights (carries over: 7-11 min less the next night): deep-sleep hours 2 °F
          cooler, more air (Haskell 1981; Okamoto-Mizuno 2012; Tsuzuki 2008).
  temp    Last night's skin temperature 0.4 °C or more above baseline (the night after was more broken): every night
          phase 2-3 °F cooler, more air overnight (Tsuzuki 2008). Oura's slower "trend" figure isn't a trigger: on
          2,400 nights a raised trend without a raised night was followed by ordinary nights.
  strain  Oura's HRV balance or resting heart rate score under 60 (carries over): deep-sleep hours 1 °F cooler
          (Okamoto-Mizuno 2012).
  room    A cool or warm bedroom (optional sensor): the deep-sleep hours and the late night 1 °F warmer or cooler as
          soon as the room is outside 64-72 °F, 1 °F more for every further 3 °F, at most 3 °F.
  timing  When the deep-sleep hours are the cooler part tonight: they end where the sleeper's own nights have had 75%
          of their deep sleep (2-4 h). A program that starts the night warmer keeps its own length.

Changes the same way on one phase don't add up (the largest applies): several signals of one rough night (raised skin
temperature, low HRV, little deep sleep together when ill) would otherwise triple the response.
  wake    The end of the night, per weekday / weekend rule: a fixed time, the usual Oura wake time, the time in a
          window that most often finds them in light sleep, or a sleep amount after which their nights show little
          deep sleep and REM (Tassi & Muzet 2000; Hilditch & McHill 2019).
  goal    The one thing the sleeper picked as mattering most (engine/goal.py): a small standing lean that way, which
          gives way to the rules above. Not checked on past nights: a preference.

Left out after that check: slow-to-fall-asleep (didn't carry over), waking early for good (the nights after weren't
more broken; it peaks in spring, i.e. light), and warming for cool skin (cool-skin nights were the best ones).

Which nights count. A night that ended less than 3 hours ago isn't read yet (the ring may have synced in the middle
of it). "Last night" ended at most 24 hours ago; "the last nights" are up to three, within 4 days of it. A fever-like
night (engine/sick.py) is the sick plan's business: it is left out of "the last nights", and while the sick plan is on
it replaces these rules. A night spent away from home (engine/away.py, when the sleeper picked an entity that says so)
isn't used at all, but for two things that are about the body and not the bed: fever-like nights and the strain rule.

The changes stay within 6 °F (3.5 °C) of the sleeper's own program, and inside the temperature limits and the night
fan range; the sleeper's own settings are never moved by those limits (a program that is already outside them stays
as it is). A phase the sleeper keeps turning back up (or down) by hand isn't pushed that way: for three weeks after
they last did, once they did it twice (engine/learn.py). The warm-up and wake phases are never changed.
"""
from __future__ import annotations

import datetime as dt
import statistics
from typing import Any

from . import goal as goals, sick as sick_plan
from .program import LABELS, NIGHT_PHASES, delta_f_to_unit

BASELINE_NIGHTS = 60
WAKE_NIGHTS = 45
MAX_SHIFT_F = 6
ROOM_BAND_F = (64, 72)  # a comfortable bedroom: below it the bed adds warmth, above it the bed cools down
EARLY_RANGE = (120, 240)  # deep-sleep hours, minutes
DEEP_SHARE = 0.75
SLEEP_TARGET_DEFAULT = 450  # 7 h 30 min asleep until the sleeper's own nights say otherwise
WAKE_MIN_ASLEEP = 20  # nights still asleep at a candidate wake time, for it to count
WAKE_TOL = 0.03  # scores this close to the best count as equal: the later one wins (more sleep)
WARM_SKIN_C = 0.15  # skin this far over baseline (Oura, °C) or more: late waking isn't treated as a cold bed
HOT_SKIN_C = 0.4  # last night's skin this far over baseline or more: tonight runs cooler
SETTLE = dt.timedelta(hours=3)  # a night that ended less than this ago may still be going (a sync in the night)
LAST_NIGHT = dt.timedelta(hours=24)  # "last night" ended at most this long ago
AWAY_SAID = 14  # nights away are said while they are among the last this many days
RECENT = dt.timedelta(days=4)  # "the last nights": within this of last night

# The studies the rules cite, on PubMed.
REFS = {
    "Kräuchi 1999": "10485703", "Raymann 2005": "15677527", "Raymann 2008": "18192289", "Haghayegh 2019": "31102877",
    "Haskell 1981": "6165549", "Okamoto-Mizuno 2012": "22738673", "Tsuzuki 2008": "17899214",
    "Tassi & Muzet 2000": "12531174", "Hilditch & McHill 2019": "31692489",
}
INERTIA = ("Waking from deep sleep gives the worst grogginess, REM the next worst; light sleep the least "
           "(Tassi & Muzet 2000; Hilditch & McHill 2019).")


def refs_for(science: str) -> list[dict[str, str]]:
    return [{"t": k, "u": f"https://pubmed.ncbi.nlm.nih.gov/{v}/"} for k, v in REFS.items() if k in science]


# ---------- Oura nights ----------
def night_metrics(s: dict[str, Any]) -> dict[str, Any]:
    """One Oura `sleep` document -> the numbers the rules use."""
    start = dt.datetime.fromisoformat(s["bedtime_start"])
    end = dt.datetime.fromisoformat(s["bedtime_end"])
    ph = s.get("sleep_phase_5_min") or ""
    asleep = [i for i, c in enumerate(ph) if c in "123"]
    late_awake = 0
    if asleep:
        onset, last = asleep[0], asleep[-1]
        late_awake = 5 * sum(1 for c in ph[onset + 36:last + 1] if c == "4")  # after the first 3 h asleep
    return {
        "day": s["day"], "start": start, "end": end,
        "latency": (s.get("latency") or 0) / 60, "deep": (s.get("deep_sleep_duration") or 0) / 60,
        "rem": (s.get("rem_sleep_duration") or 0) / 60, "awake": (s.get("awake_time") or 0) / 60,
        "total": (s.get("total_sleep_duration") or 0) / 60, "efficiency": s.get("efficiency"),
        "hr": s.get("average_heart_rate"), "lowest_hr": s.get("lowest_heart_rate"), "hrv": s.get("average_hrv"),
        "breath": s.get("average_breath"), "late_awake": late_awake, "end_min": end.hour * 60 + end.minute,
        "weekend": dt.date.fromisoformat(s["day"]).weekday() >= 5, "phases": ph,
    }


def nights_by_day(sleeps: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """The main (longest) sleep of each day, oldest first."""
    best: dict[str, dict[str, Any]] = {}
    for s in sleeps:
        if s.get("type") != "long_sleep":
            continue
        if s["day"] not in best or (s.get("total_sleep_duration") or 0) > (best[s["day"]].get("total_sleep_duration") or 0):
            best[s["day"]] = s
    return [night_metrics(best[d]) for d in sorted(best)]


def stats(values: list[float | None]) -> tuple[float | None, float | None]:
    """Median and robust SD (scaled MAD); (None, None) under 5 values."""
    v = [x for x in values if x is not None]
    if len(v) < 5:
        return None, None
    med = statistics.median(v)
    mad = statistics.median([abs(x - med) for x in v]) * 1.4826
    return med, max(mad, 1e-6)


def clock(minutes: float) -> str:
    h, m = divmod(int(round(minutes)) % (24 * 60), 60)
    return f"{h:02d}:{m:02d}"


def ampm(minutes: float) -> str:
    h, m = divmod(int(round(minutes)) % (24 * 60), 60)
    return f"{(h % 12) or 12}:{m:02d} {'AM' if h < 12 else 'PM'}"


def _hm(hhmm: str) -> int:
    return int(hhmm[:2]) * 60 + int(hhmm[3:5])


def sleep_target(nights: list[dict[str, Any]]) -> tuple[int, str]:
    """The first of 7 h, 7 h 30, 8 h after sleep onset at which these nights show deep sleep under 10% and REM under
    25% (10+ nights reaching it). Returns (minutes, reason)."""
    rows = []
    for n in nights[-BASELINE_NIGHTS:]:
        ph = n["phases"]
        asleep = [k for k, c in enumerate(ph) if c in "123"]
        if asleep:
            rows.append((asleep[0], ph))
    for mins in (420, 450, 480):
        st = [ph[o + mins // 5] for o, ph in rows if o + mins // 5 < len(ph)]
        if len(st) < 10:
            continue
        deep, rem = st.count("1") / len(st), st.count("3") / len(st)
        if deep < 0.10 and rem < 0.25:
            return mins, f"By then you're rarely in deep sleep ({deep:.0%}) or REM ({rem:.0%})."
    return SLEEP_TARGET_DEFAULT, "That is the default until your own nights can tell."


def deep_window(nights: list[dict[str, Any]]) -> float | None:
    """Minutes after sleep onset by which these nights have had DEEP_SHARE of their deep sleep (median, 10+ nights)."""
    v = []
    for n in nights[-BASELINE_NIGHTS:]:
        ph = n["phases"]
        asleep = [k for k, c in enumerate(ph) if c in "123"]
        seg = ph[asleep[0]:] if asleep else ""
        total, done = seg.count("1"), 0
        for i, c in enumerate(seg):
            done += c == "1"
            if total and done >= DEEP_SHARE * total:
                v.append(i * 5)
                break
    return statistics.median(v) if len(v) >= 10 else None


def best_wake(nights: list[dict[str, Any]], windows: dict[str, tuple[str, str]], burst: int) -> dict[str, Any]:
    """The best wake-up per window, from up to 2 years of nights: {"weekday"|"weekend": (end "HH:MM", burst start
    minutes, facts)}.

    Among the mornings the sleeper was asleep at the window's start, at each candidate burst start (5-min steps) only
    the nights still asleep then count: score = light share - 2 x deep - 0.5 x REM, smoothed over neighbouring slots
    (Oura's epochs are noisy); the latest within WAKE_TOL of the best wins (more sleep). Weekday windows use every
    night (nights that run past the window are mostly weekends); weekend windows only Saturday and Sunday mornings.
    A window with too few nights is left out."""

    def at(n: dict[str, Any], m: int) -> str | None:
        ph, s0 = n["phases"], n["start"]
        t = s0.replace(hour=m // 60, minute=m % 60, second=0, microsecond=0)
        if t < s0:
            t += dt.timedelta(days=1)
        k = int((t - s0).total_seconds() // 300)
        return ph[k] if 0 <= k < len(ph) else None

    result: dict[str, Any] = {}
    for kind, (a, b) in windows.items():
        lo, hi = _hm(a), _hm(b)
        pool = [n for n in nights if n["end"].hour < 13 and at(n, lo) in ("1", "2", "3")
                and (kind == "weekday" or n["weekend"])]
        rows = []
        for m in range(lo, hi - burst + 1, 5):
            st = [x for x in (at(n, m) for n in pool) if x in ("1", "2", "3")]
            if len(st) >= WAKE_MIN_ASLEEP:
                sh = {c: st.count(c) / len(st) for c in "123"}
                rows.append([m, sh["2"] - 2 * sh["1"] - 0.5 * sh["3"], len(st), sh])
        if not rows:
            continue
        for i, r in enumerate(rows):
            near = [x[1] for x in rows[max(0, i - 1):i + 2]]
            r.append(sum(near) / len(near))
        top = max(r[4] for r in rows)
        m, _, n, sh, _ = max((r for r in rows if r[4] >= top - WAKE_TOL), key=lambda r: r[0])
        result[kind] = (clock(m + burst), m, {"nights": n, "light_pct": round(100 * sh["2"]),
                                             "deep_pct": round(100 * sh["1"]), "rem_pct": round(100 * sh["3"]),
                                             "window": [a, b]})
    return result


def wake_change(kind: str, end: str, burst_at: int, wf: dict[str, Any]) -> dict[str, Any]:
    off = _hm(end)
    day = "Weekday" if kind == "weekday" else "Weekend"
    return {"steps": ["prewake", "wake"], "temp": 0, "fan": 0, "minutes": 0,
            "short": f"{day}: wakes you at {ampm(burst_at)}, off at {ampm(off)}",
            "why": (f"{ampm(burst_at)} finds you in light sleep most often in your {wf['window'][0]}-{wf['window'][1]} "
                    f"window: {wf['light_pct']}% of {wf['nights']} mornings."),
            "science": INERTIA, "refs": refs_for(INERTIA), "topics": ["wake"]}


# ---------- which nights count ----------
def settled(nights: list[dict[str, Any]], now: dt.datetime) -> list[dict[str, Any]]:
    """The nights that are over for sure: ended SETTLE or longer ago. (When the ring syncs in the middle of a night,
    Oura hands out the night so far as if it were whole.)"""
    return [n for n in nights if n["end"] <= now - SETTLE]


def last_night(nights: list[dict[str, Any]], today: dt.date, now: dt.datetime | None = None) -> dict[str, Any] | None:
    """The night the rules read as last night, or None when there is no recent one.

    With `now`: the newest night, if it ended within LAST_NIGHT. Without (a plan for a calendar day): the newest
    night, if it ended today or yesterday."""
    if not nights:
        return None
    n = nights[-1]
    if now is not None:
        return n if now - n["end"] <= LAST_NIGHT else None
    return n if n["day"] >= (today - dt.timedelta(days=1)).isoformat() else None


# ---------- the bedroom ----------
ROOM_SCIENCE = ("A cool or warm bedroom shifts the bed's microclimate; sleep is deepest and least broken near "
                "thermoneutral, and the bed can make up for the room (Okamoto-Mizuno 2012).")


def room_shift(room: float, unit: str) -> tuple[int, str]:
    """How far the deep-sleep hours and the late night move for a bedroom at `room` (in `unit`): (°F, warmer +,
    cooler -; 0 inside the comfortable band, the room's temperature as shown)."""
    room_f = room if unit == "°F" else room * 9 / 5 + 32
    shown = f"{room:.0f}°" if unit == "°F" else f"{room:.1f}°".replace(".0°", "°")
    lo_f, hi_f = ROOM_BAND_F
    if room_f < lo_f:
        return min(3, 1 + int((lo_f - room_f) // 3)), shown
    if room_f > hi_f:
        return -min(3, 1 + int((room_f - hi_f) // 3)), shown
    return 0, shown


def _room_words(delta_f: int, shown: str, unit: str) -> tuple[str, str, tuple[str, str]]:
    """(why, short, cause) for the room rule."""
    d = f"{abs(delta_f_to_unit(delta_f, unit)):g}°"
    if delta_f > 0:
        return (f"The bedroom is cool ({shown}): deep-sleep hours and late night {d} warmer.",
                f"Night +{d}: cool bedroom ({shown})", ("is", "the bedroom is cool"))
    return (f"The bedroom is warm ({shown}): deep-sleep hours and late night {d} cooler.",
            f"Night −{d}: warm bedroom ({shown})", ("is", "the bedroom is warm"))


def bounds(step: dict[str, Any], profile: dict[str, Any]) -> tuple[float, float]:
    """The coolest and warmest a night phase may be planned: within MAX_SHIFT_F of the sleeper's own setting and
    inside the temperature limits, which never move their own setting."""
    unit = profile.get("unit", "°F")
    own = step["normal_temp"]
    shift = delta_f_to_unit(MAX_SHIFT_F, unit)
    lo, hi = own - shift, own + shift
    if profile.get("temp_min") is not None:
        lo = min(own, max(lo, profile["temp_min"]))
    if profile.get("temp_max") is not None:
        hi = max(own, min(hi, profile["temp_max"]))
    return lo, hi


def comfort_hold(step: dict[str, Any], profile: dict[str, Any]) -> str | None:
    """Keep a phase from being planned the way the sleeper keeps undoing by hand (profile["comfort"], from
    learn.comfort): returns what was held, or None."""
    held = (profile.get("comfort") or {}).get(step["key"]) or {}
    own = step["normal_temp"]
    if "min" in held and step["temp"] < min(held["min"], own):
        step["temp"] = min(held["min"], own)
        return f"{step['label'].lower()} not cooler than {step['temp']:g}°: you turned it up on recent nights"
    if "max" in held and step["temp"] > max(held["max"], own):
        step["temp"] = max(held["max"], own)
        return f"{step['label'].lower()} not warmer than {step['temp']:g}°: you turned it down on recent nights"
    return None


def held_change(key: str, text: str) -> dict[str, Any]:
    """A phase kept where the sleeper keeps putting it by hand (comfort_hold's words), as one of tonight's lines: it
    is said in place of the change it undid."""
    line = text[0].upper() + text[1:]
    return {"key": "comfort", "steps": [key], "temp": 0, "fan": 0, "minutes": 0, "why": line + ".", "science": "",
            "short": line, "refs": [], "topics": [], "cause": ("how", f"{LABELS[key].lower()} kept where you keep setting it by hand")}


def apply_room(steps: list[dict[str, Any]], room: float | None, profile: dict[str, Any]
               ) -> tuple[list[dict[str, Any]], dict[str, Any] | None]:
    """The room rule on a night the rules didn't plan (the AI's), with the bedroom's temperature at the start:
    (steps, the change or None). Steps need normal_temp."""
    unit = profile.get("unit", "°F")
    if room is None:
        return steps, None
    delta_f, shown = room_shift(room, unit)
    if not delta_f:
        return steps, None
    out, moved = [], 0.0
    for s in steps:
        s = dict(s)
        if s["key"] in ("early", "late"):
            lo, hi = bounds(s, profile)
            new = max(lo, min(hi, s["temp"] + (1 if delta_f > 0 else -1) * delta_f_to_unit(abs(delta_f), unit)))
            was, s["temp"] = s["temp"], new
            comfort_hold(s, profile)
            if abs(s["temp"] - was) > abs(moved):
                moved = s["temp"] - was
        out.append(s)
    if not moved:
        return steps, None
    why, short, cause = _room_words(delta_f, shown, unit)
    return out, {"key": "room", "steps": ["early", "late"], "temp": moved, "fan": 0, "minutes": 0, "why": why,
                 "science": ROOM_SCIENCE, "short": short, "refs": refs_for(ROOM_SCIENCE), "topics": ["room"],
                 "cause": cause}


# ---------- tonight's plan ----------
def plan(nights: list[dict[str, Any]], readiness: dict[str, dict[str, Any]], profile: dict[str, Any],
         today: dt.date, wake: dict[str, Any] | None = None, now: dt.datetime | None = None,
         sick: dict[str, Any] | None = None, away: set[str] | frozenset[str] = frozenset()) -> dict[str, Any]:
    """Tonight's plan for one sleeper.

    profile:
      normal        the normal program (program.validate'd steps, temperatures in `unit`)
      unit          "°F" or "°C"
      temp_min/max  the coolest and warmest the changes may go (optional): the sleeper's limits, else the device's
      fan_min/max   the night fan range (devices with a fan), e.g. 20 / 50
      mornings      {"weekday": rule, "weekend": rule}; rule = {"type": "fixed", "time": "HH:MM"} |
                    {"type": "usual"} | {"type": "best", "earliest": "HH:MM", "latest": "HH:MM"} |
                    {"type": "sleep_target", "earliest": "HH:MM", "latest": "HH:MM"}
      length        minutes from the start when a morning has no time yet (and for daytime starts without data)
      room_temp     the bedroom's temperature now, in `unit` (optional: a room sensor)
      comfort       learn.comfort's result (optional): phases the sleeper keeps changing back by hand
      goal          one of goal.GOALS (optional), and goal_since: the day it was set (ISO)
    wake: best_wake()'s result for the profile's "best" windows (computed less often: it reads 2 years of nights).
    now: the time (timezone-aware). Nights that may still be going are left out, and "last night" is told by the
         clock; without it, by the calendar day.
    sick: the sick plan is on tonight ({"signs", "since"}): the sick night (engine/sick.py)
          instead of the rules.
    away: the days (ISO) of the nights spent in another bed (engine/away.py).
    """
    unit = profile.get("unit", "°F")
    has_fan = profile.get("fan_min") is not None and all(s.get("fan") is not None for s in profile["normal"])
    if now is not None:
        nights = settled(nights, now)
    every = [n for n in nights if n["day"] <= today.isoformat()]
    last = last_night(every, today, now)
    # A fever-like night is the sick plan's business: the rules don't read it. (A fever is one in any bed.)
    ring = sick_plan.ring_status(every, last, readiness)
    ill = set(ring["flagged"])
    # Everything else is told from the nights in this bed. After a night away only its strain is read (`read`).
    past = [n for n in every if n["day"] not in away]
    hist = [n for n in past if n["day"] < today.isoformat()]
    read = None if last is None or last["day"] in ill else last
    here = None if read is None or read["day"] in away else read
    recent = [n for n in past[-3:] if here is not None and here["end"] - n["end"] <= RECENT and n["day"] not in ill]
    base = [n for n in hist[-BASELINE_NIGHTS:] if not last or n["day"] != last["day"]]
    steps = [dict(s, normal_temp=s["temp"], normal_fan=s.get("fan"), normal_minutes=s["minutes"]) for s in profile["normal"]]
    by = {s["key"]: s for s in steps}
    changes: list[dict[str, Any]] = []
    facts: dict[str, Any] = {}

    def deg(delta_f: float) -> float:
        return delta_f_to_unit(delta_f, unit)

    def fmt(delta_f: float) -> str:
        d = deg(delta_f)
        return f"{abs(d):g}°"

    # Each rule's temperature and fan changes, per phase: applied together after the rules (see "one response").
    pending: dict[str, dict[str, list[tuple[float, int]]]] = {k: {"temp": [], "fan": []} for k in by}

    def change(keys, dtemp_f=0, dmin=0, why="", science="", short="", dfan=0, topics=(), cause=None, key=None):
        dfan = dfan if has_fan else 0
        for k in keys:
            if dtemp_f:
                pending[k]["temp"].append((deg(dtemp_f), len(changes)))
            if dfan:
                pending[k]["fan"].append((dfan, len(changes)))
            if dmin:
                by[k]["minutes"] += dmin
        topics = list(topics) + (["air"] if dfan else [])  # the studies tonight's note can cite (engine/studies.py)
        changes.append({**({"key": key} if key else {}), "steps": list(keys), "temp": deg(dtemp_f), "fan": dfan,
                        "minutes": dmin, "why": why, "science": science, "short": short, "refs": refs_for(science),
                        "topics": topics, "cause": cause})

    def air(more: str, less: str, dfan: int) -> str:
        """Wording for a fan change, only on devices with a fan."""
        if not has_fan or not dfan:
            return ""
        return more if dfan > 0 else less

    # ----- mornings -----
    def usual_wake(weekend: bool) -> int | None:
        w = [n["end_min"] for n in past[-WAKE_NIGHTS:] if 4 * 60 <= n["end_min"] <= 11 * 60 and n["weekend"] == weekend]
        return 5 * round(statistics.median(w) / 5) if len(w) >= 4 else None

    usual = {True: usual_wake(True), False: usual_wake(False)}
    lat_usual = round(statistics.median([n["latency"] for n in base])) if base else 15
    length = int(profile.get("length") or 480)
    mornings: dict[str, Any] = {}
    for kind, weekend in (("weekday", False), ("weekend", True)):
        rule = (profile.get("mornings") or {}).get(kind) or {"type": "usual"}
        typ = rule.get("type")
        if typ == "fixed":
            mornings[kind] = {"wake": rule["time"], "change": None}
        elif typ == "sleep_target":
            target, why_sleep = sleep_target(hist)
            facts["sleep_target_min"] = target
            mornings[kind] = {
                "wake": rule["earliest"], "earliest": rule["earliest"], "latest": rule["latest"], "sleep_min": target,
                "latency": lat_usual,
                "change": {"steps": ["prewake", "wake"], "temp": 0, "fan": 0, "minutes": 0,
                           "short": f"Up at {{time}}, about {target // 60} h {target % 60:02d} min after you fall asleep",
                           "why": (f"Up at {{time}}, about {target // 60} h {target % 60:02d} min after you'd fall asleep. "
                                   + why_sleep),
                           "science": INERTIA, "refs": refs_for(INERTIA), "topics": ["wake"]}}
        elif typ == "best" and wake and kind in wake:
            end, burst_at, wf = wake[kind]
            facts.setdefault("best_wake", {})[kind] = {"end": end, **wf}
            mornings[kind] = {"wake": end, "change": wake_change(kind, end, burst_at, wf)}
        else:  # "usual", or "best" without enough nights yet
            w = usual[weekend]
            if typ == "best":
                # Too few nights to search the window yet: the usual wake time, kept inside the window (its latest
                # time when there is no usual one either).
                lo_w, hi_w = _hm(rule["earliest"]), _hm(rule["latest"])
                w = hi_w if w is None else min(max(w, lo_w), hi_w)
            mornings[kind] = {"wake": clock(w), "change": None} if w is not None else {"minutes": length, "change": None}
            facts.setdefault("usual_wake", {})[kind] = clock(w) if w is not None else None
    # A daytime start (the next wake over 15 h away): the sleeper's usual time in bed from the start.
    tib = [(n["end"] - n["start"]).total_seconds() / 60 for n in hist[-BASELINE_NIGHTS:]]
    mornings["day"] = {"minutes": int(5 * round(statistics.median(tib) / 5)) if len(tib) >= 10 else length,
                       "change": None}

    # ----- baseline -----
    lat_med, lat_sd = stats([n["latency"] for n in base])
    late_med, late_sd = stats([n["late_awake"] for n in base])
    deep_med, deep_sd = stats([n["deep"] for n in base])
    if last:
        facts.update({"last_night": last["day"], "latency": round(last["latency"]), "late_awake": last["late_awake"],
                      "deep": round(last["deep"]), "woke": ampm(last["end_min"]), "hr": last["hr"], "hrv": last["hrv"]})
    facts.update({"usual_latency": lat_med and round(lat_med), "usual_late_awake": late_med and round(late_med),
                  "usual_deep": deep_med and round(deep_med), "baseline_nights": len(base)})
    if ill:
        facts["fever_like_nights"] = sorted(ill)
    since = (today - dt.timedelta(days=AWAY_SAID)).isoformat()
    if left_out := [n["day"] for n in every if n["day"] in away and n["day"] > since]:
        facts["away"] = {"nights": len(left_out), "last": bool(last) and last["day"] in away}
    goal = profile.get("goal")
    if going := goals.progress(goal, profile.get("goal_since"), past, None if last and last["day"] in away else last, ill):
        facts["goal"] = going

    # ----- the sick plan -----
    # On after a fever-like night: the sick night instead of the rules below.
    if sick:
        steps, done = sick_plan.night(profile["normal"], profile)
        facts["sick"] = {k: sick.get(k) for k in ("signs", "since") if sick.get(k) is not None}
        return {"summary": sick_plan.summary(steps), "for_night": today.isoformat(), "mornings": mornings,
                "steps": steps, "changes": [sick_plan.change(sick, done)], "facts": facts}

    # (No "slow to fall asleep" rule: on 1,400 replayed Oura nights of two sleepers, a few slow nights in a row
    # didn't predict a slow night next (next-night latency +0.4 / +2.4 min, both within noise), so lengthening
    # tonight's warm ease-down would answer noise. The normal program's ease-down stays.)

    # Last night's Oura readiness: skin temperature against the sleeper's baseline, HRV balance, resting heart rate.
    # (Oura files it under the day the night ended.)
    r = (readiness.get(read["day"]) if read else None) or {}
    dev, trend = r.get("temperature_deviation"), r.get("temperature_trend_deviation")
    contrib = r.get("contributors") or {}
    facts.update({"temp_deviation": dev, "temp_trend": trend, "readiness": r.get("score"),
                  "hrv_balance": contrib.get("hrv_balance"), "resting_hr_score": contrib.get("resting_heart_rate")})
    skin = dev if here else None  # (after a night away: another bed's warmth)
    room = profile.get("room_temp")
    room_f = None if room is None else (room if unit == "°F" else room * 9 / 5 + 32)

    # late: awake after the first 3 hours of sleep. It carries over (next night +13-17 min awake late, on 1,400
    # replayed nights) and is worst in winter. The bed is warmed only when nothing points to heat: on nights with warm
    # skin the sleepers woke MORE, so warming then would be the wrong way (the skin rule below cools those nights).
    # Waking up early for good isn't a trigger: the nights after it weren't more broken, and it peaks in spring
    # (light), not winter.
    def restless(n: dict[str, Any]) -> bool:
        return late_med is not None and n["late_awake"] >= late_med + max(10, late_sd)

    flagged = [n for n in recent if restless(n)]
    if here and restless(here):
        bump = 3 if len(flagged) >= 2 else 2
        warm_skin = dev is None or dev >= WARM_SKIN_C
        warm_room = room_f is not None and room_f > ROOM_BAND_F[1]
        if warm_skin or warm_room:
            facts["late_held"] = ("no skin temperature from Oura" if dev is None else
                                  f"skin {dev:+.1f} °C over baseline" if warm_skin else "warm bedroom")
        else:
            change(["late"], dtemp_f=bump, dfan=-5,
                   cause=("night", "woke a lot"),
                   why=f"Awake {here['late_awake']} min after your first 3 hours of sleep (usually {late_med:.0f})"
                       + (f", {len(flagged)} of the last 3 nights" if len(flagged) >= 2 else "")
                       + f": late night {fmt(bump)} warmer" + air("", ", fan 5% lower", -5) + ".",
                   science="Gently warming the skin cuts night-time waking and early-morning awakenings, and a cool "
                           "bed disturbs sleep more than a warm one" + ("; less air draws less heat off the skin" if has_fan
                                                                         else "") + " (Raymann 2008; Haskell 1981).",
                   short=f"Late night +{fmt(bump)}: restless late last night", topics=["late"])

    # early: little deep sleep over the last nights (two or three of them, none of them long ago).
    if deep_med is not None and len(recent) >= 2:
        m = statistics.mean([n["deep"] for n in recent])
        if m < deep_med - deep_sd:
            change(["early"], dtemp_f=-2, dfan=5, cause=("is", "you've had little deep sleep lately"),
                   why=f"Less deep sleep lately ({m:.0f} min, usually {deep_med:.0f}): deep-sleep hours {fmt(2)} cooler"
                       + air(", fan 5% higher", "", 5) + ".",
                   science="Deep sleep comes with the core temperature falling; early heat load cuts it"
                           + (", and more air carries more heat off the skin" if has_fan else "")
                           + " (Haskell 1981; Okamoto-Mizuno 2012" + ("; Tsuzuki 2008" if has_fan else "") + ").",
                   short=f"Deep-sleep hours −{fmt(2)}: less deep sleep lately", topics=["early"])

    # temp: last night's skin temperature well above baseline (Oura). The night after such a night was more broken
    # for both sleepers (2,400 nights, fever-like nights left out): the whole night runs cooler. Oura's slower "trend"
    # figure isn't a trigger: with the night itself not raised, the next nights were ordinary.
    if skin is not None and skin >= HOT_SKIN_C:
        cut = 3 if skin >= 0.7 else 2
        more = (15 if skin >= 0.7 else 10) if has_fan else 0
        change(list(NIGHT_PHASES), dtemp_f=-cut,
               cause=("night", "ran warm and woke a lot" if restless(here) else "ran warm"),
               why=f"Skin temperature {skin:+.1f} °C over your baseline last night: the night {fmt(cut)} cooler"
                   + (f", fan {more}% higher" if more else "") + ".",
               science="Raised skin temperature (illness, alcohol, a late workout) means the body is shedding heat "
                       "already" + ("; airflow lowers skin temperature and wake time in a warm bed" if has_fan else "")
                       + " (Tsuzuki 2008).",
               short=f"Night −{fmt(cut)}" + (", more air" if more else "") + ": skin temperature running high",
               topics=["warm_skin"] + (["air"] if more else []))
        if more:  # more air only overnight: the ease-down and pre-wake are there to warm
            for k in ("early", "late"):
                pending[k]["fan"].append((more, len(changes) - 1))
            changes[-1]["fan"] = more
    # (No warming for skin running cool: those were the sleepers' best nights, least wake. Nothing to fix.)

    # strain: HRV balance or resting heart rate low.
    low = [n for n, v in (("HRV balance", contrib.get("hrv_balance")),
                          ("resting heart rate", contrib.get("resting_heart_rate"))) if v is not None and v < 60]
    if low:
        change(["early"], dtemp_f=-1, cause=("is", f"Oura flags your {' and '.join(low)}"), why=f"Oura flags your {' and '.join(low)}: deep-sleep hours {fmt(1)} cooler.",
               science="Heat raises the night-time heart rate (Okamoto-Mizuno 2012).",
               short=f"Deep-sleep hours −{fmt(1)}: low {' and '.join(low).replace('HRV balance', 'HRV')}",
               topics=["strain"])

    # room: the bedroom's temperature (an optional sensor). A cool room draws heat from the sleeper, a warm one holds
    # it in: the deep-sleep hours and the late night move 1 °F as soon as the room is outside a comfortable band and
    # 1 °F more for every further 3 °F, at most 3 °F.
    if room is not None:
        facts["room_temp"] = room
        delta_f, shown = room_shift(room, unit)
        if delta_f:
            why, short, cause = _room_words(delta_f, shown, unit)
            change(["early", "late"], dtemp_f=delta_f, science=ROOM_SCIENCE, why=why, short=short, topics=["room"],
                   cause=cause)

    # goal: a small standing lean toward what matters most to the sleeper. Last, so that a rule as large on the same
    # phase is the one that is said.
    wish = goals.lean(goal, by, has_fan=has_fan, skin=skin, warm_room=room_f is not None and room_f > ROOM_BAND_F[1])
    if wish:  # (its words come after the limits: they say what is left of it)
        change([wish["phase"]], key="goal", dtemp_f=wish["dtemp_f"], dmin=wish.get("dmin", 0), dfan=wish.get("dfan", 0),
               science=wish["science"], topics=wish["topics"])

    # ----- one response -----
    # Changes the same way on a phase don't add up: the largest applies. A rough night often trips several signals of
    # one cause (raised skin temperature, low HRV and little deep sleep together): on ~10% of past nights two
    # or three cooling rules fired together, which summed to 4-6 °F. Opposite changes net out.
    binding: set[int] = set()
    for k, p in pending.items():
        for field in ("temp", "fan"):
            ups = [x for x in p[field] if x[0] > 0]
            downs = [x for x in p[field] if x[0] < 0]
            for x in (max(ups, key=lambda x: x[0]) if ups else None, min(downs, key=lambda x: x[0]) if downs else None):
                if x:
                    by[k][field] += x[0]
                    binding.add(x[1])
    covered = [c for i, c in enumerate(changes) if i not in binding and (c["temp"] or c["fan"])]
    if covered:
        changes[:] = [c for c in changes if c not in covered]
        if said := [c["short"] for c in covered if c["short"]]:
            facts["covered"] = said  # a larger change tonight already does what these would

    # ----- caps -----
    # The changes stay near the sleeper's own program and inside the limits; the limits never move a setting of
    # their own (a program that is already outside them runs as it is, as on a night without a plan).
    held: list[tuple[str, str]] = []
    for s in steps:
        if s["key"] in NIGHT_PHASES:
            lo, hi = bounds(s, profile)
            s["temp"] = max(lo, min(hi, s["temp"]))
            if text := comfort_hold(s, profile):
                held.append((s["key"], text))
                if s["temp"] == s["normal_temp"]:
                    s["fan"] = s["normal_fan"]  # ... and the air that came with that change

    # Tonight's lines say what runs: a change that no longer moves any of its phases is left out, and what was kept is
    # said instead.
    def acts(c: dict[str, Any]) -> bool:
        if not (c["temp"] or c["fan"]):
            return True
        return any((by[k]["temp"] - by[k]["normal_temp"]) * c["temp"] > 0
                   or ((by[k]["fan"] or 0) - (by[k]["normal_fan"] or 0)) * c["fan"] > 0 for k in c["steps"])

    if held:
        facts["comfort"] = [text for _, text in held]
        changes[:] = [c for c in changes if acts(c) or c.get("key") == "goal"]
        changes.extend(held_change(key, text) for key, text in held)
    # A program that warms toward getting up keeps doing so: its phase before waking is never cooler than the late
    # night it follows. (A program whose own before-waking phase is the cooler one is left that way.)
    if by["prewake"]["normal_temp"] >= by["late"]["normal_temp"] and by["prewake"]["temp"] < by["late"]["temp"]:
        by["prewake"]["temp"] = by["late"]["temp"]
        for c in changes:  # said with the change that warmed the late night
            if "late" in c["steps"] and c["temp"] > 0 and "prewake" not in c["steps"]:
                c["steps"] = [*c["steps"], "prewake"]
    if has_fan:
        for s in steps:
            if s["key"] in NIGHT_PHASES and s["fan"] != s["normal_fan"]:
                lo_fan, hi_fan = min(profile["fan_min"], s["normal_fan"]), max(profile["fan_max"], s["normal_fan"])
                s["fan"] = max(lo_fan, min(hi_fan, s["fan"]))
    # The goal's line: what the limits and the rules left of its lean (nothing left = no line).
    for c in [c for c in changes if c.get("key") == "goal"]:
        s = by[wish["phase"]]

        def left(field: str, now: float, own: float) -> float:
            """How much of the lean runs: all of it where a rule pushed back (that rule's line says so), else what fits
            inside the limits; 0 when the phase doesn't move that way."""
            asked, moved = c[field], now - own
            if moved * asked <= 0:
                return 0
            against = any(x[0] * asked < 0 for x in pending[s["key"]][field])
            return abs(asked) if against else min(abs(asked), abs(moved))

        d, f = left("temp", s["temp"], s["normal_temp"]), left("fan", s["fan"] or 0, s["normal_fan"] or 0)
        parts = ([f"{d:g}° {'warmer' if c['temp'] > 0 else 'cooler'}"] if d else []) + (
            [f"{c['minutes']} min longer"] if c["minutes"] else []) + (
            [f"with {'more' if c['fan'] > 0 else 'less'} air"] if f else [])
        if not parts:
            changes.remove(c)
            continue
        what = f"{wish['name']} {' and '.join(parts[:2]) if c['minutes'] else ' '.join(parts)}"
        c.update(temp=d if c["temp"] > 0 else -d, fan=int(f if c["fan"] > 0 else -f), cause=("goal", f"{what} {wish['aim']}"),
                 why=f"Your goal: {what} {wish['aim']}" + (f", since {wish['because']}" if wish.get("because") else "") + ".",
                 short=f"{what[0].upper()}{what[1:]}: your goal")

    # ----- timing: the deep-sleep hours end where this sleeper's nights have had most of their deep sleep -----
    # Only when tonight's deep-sleep hours are the cooler part (cooler, or as warm with more air): that's what sizing
    # them to deep sleep is for. A program that's warmer early (a sleeper who starts the night warm) keeps its own
    # length: shortening it would cool the REM-rich later night sooner. The small lean for a goal doesn't count: it
    # stands every night, and for deeper sleep it would end the cooler hours early.
    d75 = deep_window(hist)
    facts["deep_75_min"] = d75

    def unleaned(key: str) -> tuple[float, int]:
        off = next((c for c in changes if c.get("key") == "goal" and key in c["steps"]), {"temp": 0, "fan": 0})
        return by[key]["temp"] - off["temp"], (by[key]["fan"] or 0) - off["fan"]

    (e_temp, e_fan), (la_temp, la_fan) = unleaned("early"), unleaned("late")
    cooler = e_temp < la_temp or (has_fan and e_temp == la_temp and e_fan > la_fan)
    if d75 is not None and not cooler:
        facts["deep_window_held"] = "the deep-sleep hours aren't cooler than the late night tonight"
    elif d75 is not None:
        lat_now = max(lat_usual, statistics.median([n["latency"] for n in recent]) if recent else 0)
        mins = lat_now + d75 - by["warmup"]["minutes"] - by["ease"]["minutes"]
        mins = int(max(EARLY_RANGE[0], min(EARLY_RANGE[1], 5 * round(mins / 5))))
        old = by["early"]["minutes"]
        if abs(mins - old) >= 15:
            by["early"]["minutes"] = mins
            science = ("Deep sleep is concentrated in the first sleep cycles; the cooler hours end when most of it is "
                       "done, so the REM-rich later night isn't kept cool (Haskell 1981; Okamoto-Mizuno 2012).")
            changes.append({
                "steps": ["early", "late"], "temp": 0, "fan": 0, "minutes": mins - old,
                "why": (f"Deep-sleep hours {mins // 60} h {mins % 60:02d} min instead of {old // 60} h"
                        f"{f' {old % 60:02d} min' if old % 60 else ''}: three quarters of your deep sleep is done by then."),
                "cause": ("how", "the deep-sleep hours end when most of your deep sleep is done"),
                "science": science, "refs": refs_for(science), "topics": ["timing"],
                "short": f"Deep-sleep hours {'shorter' if mins < old else 'longer'}: fits when your deep sleep happens"})

    parts = [f"{s['label'].lower()} {s['temp'] - s['normal_temp']:+g}°" for s in steps if s["temp"] != s["normal_temp"]]
    if has_fan:
        parts += [f"{s['label'].lower()} fan {s['fan'] - s['normal_fan']:+d}%" for s in steps if s["fan"] != s["normal_fan"]]
    if by["ease"]["minutes"] != by["ease"]["normal_minutes"]:
        parts.append(f"ease-down +{by['ease']['minutes'] - by['ease']['normal_minutes']} min")
    if by["prewake"]["minutes"] != by["prewake"]["normal_minutes"]:
        parts.append(f"before waking +{by['prewake']['minutes'] - by['prewake']['normal_minutes']} min")
    return {
        "summary": (", ".join(parts) or "Normal")[:250],
        "for_night": today.isoformat(),
        "mornings": mornings,
        "steps": steps,
        "changes": changes,
        "facts": facts,
    }
