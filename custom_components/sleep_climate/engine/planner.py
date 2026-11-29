"""Tonight's plan: the sleeper's normal program, adjusted from their recent Oura nights.

Pure Python (no Home Assistant imports). Input: Oura API v2 `sleep` and `daily_readiness` documents and a profile;
output: tonight's steps, the reasons for each change (with the studies behind them), and how the morning ends.

Each night, against the sleeper's own baseline (median and robust spread of their last 60 nights), a few small,
capped changes are made. Each rule was checked on 1,400 past Oura nights of two sleepers (replayed before any
adjustment ran): it fires only on a problem that carries over to the next night, the night it acts on, and only in
the direction their own nights and the published findings agree on:

  late    Awake in the second half of last night (carries over: +13-17 min the next night): late night +2 °F (+3 if
          2 of the last 3 nights), less air; only if last night's skin wasn't warm (under +0.15 °C) and the bedroom
          isn't warm, since warm-skin nights had MORE waking (Raymann 2008; Haskell 1981).
  early   Little deep sleep lately (carries over: 7-11 min less the next night): deep-sleep hours 2 °F cooler, more air
          (Haskell 1981; Okamoto-Mizuno 2012; Tsuzuki 2008).
  temp    Skin temperature well above baseline (those were the most broken nights): every night phase 2-3 °F cooler,
          more air overnight (Tsuzuki 2008).
  strain  Oura's HRV balance or resting heart rate score under 60 (carries over): deep-sleep hours 1 °F cooler
          (Okamoto-Mizuno 2012).
  room    A cool or warm bedroom (optional sensor): night steps 1-3 °F warmer or cooler.
  timing  When the deep-sleep hours are the cooler part tonight: they end where the sleeper's own nights have had 75%
          of their deep sleep (2-4 h). A program that starts the night warmer keeps its own length.

Changes the same way on one phase don't add up (the largest applies): several signals of one rough night (raised skin
temperature, low HRV, little deep sleep together when ill) would otherwise triple the response.
  wake    The end of the night, per weekday / weekend rule: a fixed time, the usual Oura wake time, the time in a
          window that most often finds them in light sleep, or a sleep amount after which their nights show little
          deep sleep and REM (Tassi & Muzet 2000; Hilditch & McHill 2019).

Left out after that check: slow-to-fall-asleep (didn't carry over), waking early for good (the nights after weren't
more broken; it peaks in spring, i.e. light), and warming for cool skin (cool-skin nights were the best ones).

Every night phase stays within 6 °F (3.5 °C) of normal and within the device's limits; fan (if any) within the
profile's night range; the warm-up and wake phases are never changed.
"""
from __future__ import annotations

import datetime as dt
import statistics
from typing import Any

from .program import NIGHT_PHASES, delta_f_to_unit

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
        "late_awake": late_awake, "end_min": end.hour * 60 + end.minute,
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
            return mins, (f"On your Oura nights, {mins // 60} h {mins % 60:02d} min after falling asleep you're rarely in "
                          f"deep sleep ({deep:.0%}) or REM ({rem:.0%}): mostly light sleep, the easiest to wake from.")
    return SLEEP_TARGET_DEFAULT, "Not enough Oura nights yet to tune it: 7 h 30 min is the default."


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
            "why": (f"Of your Oura mornings still asleep at {ampm(burst_at)} ({wf['nights']}), you were in light sleep "
                    f"{wf['light_pct']}% of the time, deep sleep {wf['deep_pct']}%, REM {wf['rem_pct']}%: the best moment "
                    f"in your {wf['window'][0]}-{wf['window'][1]} window to be woken. The warm burst starts then; off at "
                    f"{ampm(off)}."),
            "science": INERTIA, "refs": refs_for(INERTIA), "topics": ["wake"]}


# ---------- tonight's plan ----------
def plan(nights: list[dict[str, Any]], readiness: dict[str, dict[str, Any]], profile: dict[str, Any],
         today: dt.date, wake: dict[str, Any] | None = None) -> dict[str, Any]:
    """Tonight's plan for one sleeper.

    profile:
      normal        the normal program (program.validate'd steps, temperatures in `unit`)
      unit          "°F" or "°C"
      temp_min/max  the device's limits (optional)
      fan_min/max   the night fan range (devices with a fan), e.g. 20 / 50
      mornings      {"weekday": rule, "weekend": rule}; rule = {"type": "fixed", "time": "HH:MM"} |
                    {"type": "usual"} | {"type": "best", "earliest": "HH:MM", "latest": "HH:MM"} |
                    {"type": "sleep_target", "earliest": "HH:MM", "latest": "HH:MM"}
      length        minutes from the start when a morning has no time yet (and for daytime starts without data)
      room_temp     the bedroom's temperature now, in `unit` (optional: a room sensor)
    wake: best_wake()'s result for the profile's "best" windows (computed less often: it reads 2 years of nights).
    """
    unit = profile.get("unit", "°F")
    has_fan = profile.get("fan_min") is not None and all(s.get("fan") is not None for s in profile["normal"])
    hist = [n for n in nights if n["day"] < today.isoformat()]
    past = [n for n in nights if n["day"] <= today.isoformat()]
    last = past[-1] if past and past[-1]["day"] >= (today - dt.timedelta(days=1)).isoformat() else None
    recent = past[-3:]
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

    def change(keys, dtemp_f=0, dmin=0, why="", science="", short="", dfan=0, topics=()):
        dfan = dfan if has_fan else 0
        for k in keys:
            if dtemp_f:
                pending[k]["temp"].append((deg(dtemp_f), len(changes)))
            if dfan:
                pending[k]["fan"].append((dfan, len(changes)))
            if dmin:
                by[k]["minutes"] += dmin
        topics = list(topics) + (["air"] if dfan else [])  # the studies tonight's note can cite (engine/studies.py)
        changes.append({"steps": list(keys), "temp": deg(dtemp_f), "fan": dfan, "minutes": dmin, "why": why,
                        "science": science, "short": short, "refs": refs_for(science), "topics": topics})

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
                           "why": (f"Wake at {{time}}: about {target // 60} h {target % 60:02d} min after you'd fall asleep "
                                   f"(you usually take {lat_usual} min), the earliest your {rule['earliest']}-"
                                   f"{rule['latest']} window allows. " + why_sleep),
                           "science": INERTIA, "refs": refs_for(INERTIA), "topics": ["wake"]}}
        elif typ == "best" and wake and kind in wake:
            end, burst_at, wf = wake[kind]
            facts.setdefault("best_wake", {})[kind] = {"end": end, **wf}
            mornings[kind] = {"wake": end, "change": wake_change(kind, end, burst_at, wf)}
        else:  # "usual", or "best" without enough nights yet
            w = usual[weekend]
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

    # (No "slow to fall asleep" rule: on 1,400 replayed Oura nights of two sleepers, a few slow nights in a row
    # didn't predict a slow night next (next-night latency +0.4 / +2.4 min, both within noise), so lengthening
    # tonight's warm ease-down would answer noise. The normal program's ease-down stays.)

    # Last night's Oura readiness: skin temperature against the sleeper's baseline, HRV balance, resting heart rate.
    r = readiness.get(today.isoformat()) or (readiness.get(last["day"]) if last else None) or {}
    dev, trend = r.get("temperature_deviation"), r.get("temperature_trend_deviation")
    contrib = r.get("contributors") or {}
    facts.update({"temp_deviation": dev, "temp_trend": trend, "readiness": r.get("score"),
                  "hrv_balance": contrib.get("hrv_balance"), "resting_hr_score": contrib.get("resting_heart_rate")})
    room = profile.get("room_temp")
    room_f = None if room is None else (room if unit == "°F" else room * 9 / 5 + 32)

    # late: awake in the second half of the night. It carries over (next night +13-17 min awake late, on 1,400
    # replayed nights) and is worst in winter. The bed is warmed only when nothing points to heat: on nights with warm
    # skin the sleepers woke MORE, so warming then would be the wrong way (the skin rule below cools those nights).
    # Waking up early for good isn't a trigger: the nights after it weren't more broken, and it peaks in spring
    # (light), not winter.
    def restless(n: dict[str, Any]) -> bool:
        return late_med is not None and n["late_awake"] >= late_med + max(10, late_sd)

    flagged = [n for n in recent if restless(n)]
    if last and restless(last):
        bump = 3 if len(flagged) >= 2 else 2
        warm_skin = dev is None or dev >= WARM_SKIN_C
        warm_room = room_f is not None and room_f > ROOM_BAND_F[1]
        if warm_skin or warm_room:
            facts["late_held"] = ("no skin temperature from Oura" if dev is None else
                                  f"skin {dev:+.1f} °C over baseline" if warm_skin else "warm bedroom")
        else:
            change(["late"], dtemp_f=bump, dfan=-5,
                   why=f"Last night you were awake {last['late_awake']} min in the second half (usually {late_med:.0f})"
                       + (f"; {len(flagged)} of the last 3 nights" if len(flagged) >= 2 else "")
                       + f", with your skin no warmer than usual: late night {fmt(bump)} warmer"
                       + air("", " and fan 5% lower (less cool air over you)", -5) + ".",
                   science="Gently warming the skin cuts night-time waking and early-morning awakenings, and a cool "
                           "bed disturbs sleep more than a warm one" + ("; less air draws less heat off the skin" if has_fan
                                                                         else "") + " (Raymann 2008; Haskell 1981).",
                   short=f"Late night +{fmt(bump)}: restless late last night", topics=["late"])

    # early: little deep sleep.
    if deep_med is not None and recent:
        m = statistics.mean([n["deep"] for n in recent])
        if m < deep_med - deep_sd:
            change(["early"], dtemp_f=-2, dfan=5,
                   why=f"Less deep sleep lately ({m:.0f} min, usually {deep_med:.0f}): deep-sleep hours {fmt(2)} cooler"
                       + air(", fan 5% higher", "", 5) + ".",
                   science="Deep sleep comes with the core temperature falling; early heat load cuts it"
                           + (", and more air carries more heat off the skin" if has_fan else "")
                           + " (Haskell 1981; Okamoto-Mizuno 2012" + ("; Tsuzuki 2008" if has_fan else "") + ").",
                   short=f"Deep-sleep hours −{fmt(2)}: less deep sleep lately", topics=["early"])

    # temp: skin temperature well above baseline (Oura). Warm-skin nights were the most broken (more wake, less deep
    # sleep) for both sleepers on 1,700 nights; the whole night runs cooler.
    if dev is not None:
        if dev >= 0.4 or (trend or 0) >= 0.3:
            cut = 3 if dev >= 0.7 else 2
            more = (15 if dev >= 0.7 else 10) if has_fan else 0
            change(list(NIGHT_PHASES), dtemp_f=-cut,
                   why=f"Skin temperature {dev:+.1f} °C over your baseline (trend {(trend or 0):+.1f}): every night phase "
                       f"{fmt(cut)} cooler" + (f", fan {more}% higher through the night" if more else "") + ".",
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
        change(["early"], dtemp_f=-1, why=f"Oura flags your {' and '.join(low)}: deep-sleep hours {fmt(1)} cooler.",
               science="Heat raises the night-time heart rate (Okamoto-Mizuno 2012).",
               short=f"Deep-sleep hours −{fmt(1)}: low {' and '.join(low).replace('HRV balance', 'HRV')}",
               topics=["strain"])

    # room: the bedroom's temperature (an optional sensor). A cool room draws heat from the sleeper, a warm one holds
    # it in: the night steps make up 1 °F for every 3 °F outside a comfortable band, at most 3 °F.
    if room is not None:
        facts["room_temp"] = room
        lo_f, hi_f = ROOM_BAND_F
        science = ("A cool or warm bedroom shifts the bed's microclimate; sleep is deepest and least broken near "
                   "thermoneutral, and the bed can make up for the room (Okamoto-Mizuno 2012).")
        shown = f"{room:.0f}°" if unit == "°F" else f"{room:.1f}°".replace(".0°", "°")
        if room_f < lo_f:
            add = min(3, 1 + int((lo_f - room_f) // 3))
            change(["early", "late"], dtemp_f=add, science=science,
                   why=f"The bedroom is cool ({shown}): deep-sleep hours and late night {fmt(add)} warmer.",
                   short=f"Night +{fmt(add)}: cool bedroom ({shown})", topics=["room"])
        elif room_f > hi_f:
            cut = min(3, 1 + int((room_f - hi_f) // 3))
            change(["early", "late"], dtemp_f=-cut, science=science,
                   why=f"The bedroom is warm ({shown}): deep-sleep hours and late night {fmt(cut)} cooler.",
                   short=f"Night −{fmt(cut)}: warm bedroom ({shown})", topics=["room"])

    # ----- one response -----
    # Changes the same way on a phase don't add up: the largest applies. A rough night often trips several signals of
    # one cause (raised skin temperature, low HRV and little deep sleep together when ill): on ~10% of past nights two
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
    covered = [c["short"] for i, c in enumerate(changes) if i not in binding and (c["temp"] or c["fan"])]
    if covered:
        facts["covered"] = covered  # a larger change tonight already does what these would
        changes[:] = [c for i, c in enumerate(changes) if i in binding or not (c["temp"] or c["fan"])]

    # ----- caps -----
    shift = deg(MAX_SHIFT_F)
    for s in steps:
        if s["key"] in NIGHT_PHASES:
            hi = s["normal_temp"] + shift
            lo = s["normal_temp"] - shift
            if profile.get("temp_max") is not None:
                hi = min(hi, profile["temp_max"])
            if profile.get("temp_min") is not None:
                lo = max(lo, profile["temp_min"])
            s["temp"] = max(lo, min(hi, s["temp"]))
    # The phase before waking warms toward getting up: never cooler than the late night it follows.
    if by["prewake"]["temp"] < by["late"]["temp"]:
        by["prewake"]["temp"] = by["late"]["temp"]
    if has_fan:
        for s in steps:
            if s["key"] in NIGHT_PHASES:
                s["fan"] = max(profile["fan_min"], min(profile["fan_max"], s["fan"]))

    # ----- timing: the deep-sleep hours end where this sleeper's nights have had most of their deep sleep -----
    # Only when tonight's deep-sleep hours are the cooler part (cooler, or as warm with more air): that's what sizing
    # them to deep sleep is for. A program that's warmer early (a sleeper who starts the night warm) keeps its own
    # length: shortening it would cool the REM-rich later night sooner.
    d75 = deep_window(hist)
    facts["deep_75_min"] = d75
    e, la = by["early"], by["late"]
    cooler = e["temp"] < la["temp"] or (has_fan and e["temp"] == la["temp"] and e["fan"] > la["fan"])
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
                "why": (f"The deep-sleep hours run {mins // 60} h {mins % 60:02d} min instead of {old // 60} h"
                        f"{f' {old % 60:02d} min' if old % 60 else ''}: on your Oura nights three quarters of your deep "
                        f"sleep is done about {int(d75) // 60} h {int(d75) % 60:02d} min after you fall asleep."),
                "science": science, "refs": refs_for(science), "topics": ["timing"],
                "short": f"Deep-sleep hours {'shorter' if mins < old else 'longer'}: fits when your deep sleep happens"})

    parts = [f"{s['label'].lower()} {s['temp'] - s['normal_temp']:+g}°" for s in steps if s["temp"] != s["normal_temp"]]
    if has_fan:
        parts += [f"{s['label'].lower()} fan {s['fan'] - s['normal_fan']:+d}%" for s in steps if s["fan"] != s["normal_fan"]]
    if by["ease"]["minutes"] != by["ease"]["normal_minutes"]:
        parts.append(f"ease-down +{by['ease']['minutes'] - by['ease']['normal_minutes']} min")
    return {
        "summary": (", ".join(parts) or "Normal")[:250],
        "for_night": today.isoformat(),
        "mornings": mornings,
        "steps": steps,
        "changes": changes,
        "facts": facts,
    }
