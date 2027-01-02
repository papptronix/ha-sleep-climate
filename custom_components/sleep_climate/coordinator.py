"""Fetches the sleeper's Oura nights and works out tonight's plan."""
from __future__ import annotations

import asyncio
import datetime as dt
import hashlib
import json
import logging
from functools import partial
from typing import Any

from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import ConfigEntryAuthFailed, HomeAssistantError
from homeassistant.const import ATTR_DEVICE_CLASS, ATTR_UNIT_OF_MEASUREMENT, STATE_UNAVAILABLE, STATE_UNKNOWN, UnitOfTemperature
from homeassistant.helpers.entity import get_device_class
from homeassistant.helpers.storage import Store
from homeassistant.helpers.update_coordinator import DataUpdateCoordinator, UpdateFailed
from homeassistant.util import dt as dt_util
from homeassistant.util.unit_conversion import TemperatureConverter

from .const import (
    AWAY_DAYS,
    BASELINE_DAYS,
    CONF_AI_PROGRAM,
    CONF_AI_TASK,
    CONF_AWAY,
    CONF_FAN_MAX,
    CONF_FAN_MIN,
    CONF_GOAL,
    CONF_GOAL_SINCE,
    CONF_LENGTH,
    CONF_MORNINGS,
    CONF_MY_PROGRAM,
    CONF_PROGRAM,
    CONF_PROGRAM_SOURCE,
    CONF_ROOM_SENSOR,
    CONF_TEMP_MAX,
    CONF_TEMP_MIN,
    DEFAULT_FAN_RANGE,
    DEFAULT_LENGTH,
    DOMAIN,
    HISTORY_DAYS,
    RECENT_DAYS,
    UPDATE_MINUTES,
)
from .devices import ClimateBed
from .engine import ai_program, away, learn, planner, sick
from .oura import OuraAuthError, OuraClient, OuraError

_LOGGER = logging.getLogger(__name__)
AI_TIMEOUT_S = 150  # the AI designing a night (a long answer)
AI_FRESH = dt.timedelta(hours=36)  # an AI night older than this isn't used (the sleeper's own program runs)
# After a failed design, the next try for the same night: the next update (a start tries at once, and so does a new
# version of the integration, which may have fixed the cause).
AI_RETRY = dt.timedelta(minutes=30)
# The fields of an Oura sleep document the planner reads: the history is saved with just these (2 years of full
# documents would be megabytes), so a restart doesn't read two years of nights from Oura again.
SLEEP_KEYS = ("id", "day", "type", "bedtime_start", "bedtime_end", "sleep_phase_5_min", "latency", "deep_sleep_duration",
              "rem_sleep_duration", "awake_time", "total_sleep_duration", "efficiency", "average_heart_rate",
              "lowest_heart_rate", "average_hrv", "average_breath")
# Raised when SLEEP_KEYS gains a field: a history saved with fewer fields is read from Oura once more, whole (the old
# nights stay in use until that has worked).
KEYS_VERSION = 2
# "My regular plan" holds for the illness: a fever-like night more than this long after the last one is a new one.
EPISODE_GAP = dt.timedelta(days=7)


def _read_version() -> str:
    from pathlib import Path

    try:
        return json.loads((Path(__file__).parent / "manifest.json").read_text())["version"]
    except (OSError, ValueError, KeyError):
        return ""


_VERSION = _read_version()  # read once, at import (not in the event loop)


def integration_version() -> str:
    """This integration's version (manifest.json)."""
    return _VERSION


class PlanCoordinator(DataUpdateCoordinator[dict[str, Any]]):
    """data = tonight's plan (planner.plan's result) plus "computed"."""

    def __init__(self, hass: HomeAssistant, entry: ConfigEntry, oura: OuraClient, device: ClimateBed) -> None:
        super().__init__(
            hass, _LOGGER, config_entry=entry, name=f"{DOMAIN} {entry.title}",
            update_interval=dt.timedelta(minutes=UPDATE_MINUTES),
        )
        self.oura = oura
        self.device = device
        self._sleeps: dict[str, dict[str, Any]] = {}  # by Oura document id
        self._history_day: dt.date | None = None  # when the full history was last read
        self._wake: dict[str, Any] = {}
        self._wake_day: dt.date | None = None
        self._store: Store[dict[str, Any]] = Store(hass, 1, f"{DOMAIN}.{entry.entry_id}.oura")
        # The AI-designed night (the AI program option): designed once a new Oura night is in, saved.
        self._ai_store: Store[dict[str, Any]] = Store(hass, 1, f"{DOMAIN}.{entry.entry_id}.ai")
        self.ai: dict[str, Any] | None = None
        self.ai_error: str | None = None
        self._ai_task: asyncio.Task | None = None
        self._ai_inputs: tuple | None = None  # the last nights etc., for a design asked for at a start
        self._refill = False  # the saved history lacks a field: read it all once more
        self._plan_inputs: tuple | None = None  # the nights and readiness of the last update (for a new plan at once)
        self._fetched: str | None = None  # when Oura was last read
        # The sick plan (engine/sick.py): what the ring said about last night, and whether the sleeper went
        # back to their regular plan for this illness.
        self._sick_store: Store[dict[str, Any]] = Store(hass, 1, f"{DOMAIN}.{entry.entry_id}.sick")
        self.ring: dict[str, Any] | None = None
        self._regular: dict[str, Any] = {}  # {"at": ISO, "night": the illness's newest fever-like night so far}
        # The nights spent in another bed (engine/away.py), from the history of the entity picked in the settings, by day:
        # {"away": bool | None, "by": the entity, "end": when that night ended}. Kept, since the recorder forgets.
        self._away_store: Store[dict[str, Any]] = Store(hass, 1, f"{DOMAIN}.{entry.entry_id}.away")
        self._away: dict[str, dict[str, Any]] = {}
        # From the runner: what the bed was set to at the end of each phase, against the plan (engine/learn.py).
        self.observations: list[dict[str, Any]] = []

    async def async_load_history(self) -> None:
        """The Oura nights saved by the last run (today's full read, if it happened today)."""
        self.ai = await self._ai_store.async_load()
        saved_sick = await self._sick_store.async_load() or {}
        self.ring = saved_sick.get("ring")
        self._regular = saved_sick.get("regular") or {}  # ("override", up to 0.7, was the switch's: not read)
        self._follow_illness(dt_util.now())
        self._away = (await self._away_store.async_load() or {}).get("nights") or {}
        saved = await self._store.async_load()
        if not saved:
            return
        self._sleeps = saved.get("sleeps") or {}
        self._refill = bool(self._sleeps) and saved.get("keys") != KEYS_VERSION
        day = saved.get("day")
        self._history_day = dt.date.fromisoformat(day) if day else None

    def _save_history(self) -> None:
        self._store.async_delay_save(
            lambda: {"day": self._history_day.isoformat() if self._history_day else None, "sleeps": self._sleeps,
                     "keys": 1 if self._refill else KEYS_VERSION}, 30)

    def room_temp(self) -> float | None:
        """The bedroom's temperature in Home Assistant's unit: the sensor picked in Limits, else the bed's own (a
        BedJet's ambient temperature)."""
        entity = self.config_entry.options.get(CONF_ROOM_SENSOR) or self.device.room_sensor()
        st = self.hass.states.get(entity) if entity else None
        if st is None or st.state in (STATE_UNAVAILABLE, STATE_UNKNOWN):
            return None
        try:
            value = float(st.state)
        except ValueError:
            return None
        # A sensor keeps its own unit when the entity's display unit was changed, or when it has no device class.
        unit = st.attributes.get(ATTR_UNIT_OF_MEASUREMENT)
        want = self.hass.config.units.temperature_unit
        if unit in (UnitOfTemperature.CELSIUS, UnitOfTemperature.FAHRENHEIT, UnitOfTemperature.KELVIN) and unit != want:
            value = TemperatureConverter.convert(value, unit, want)
        return round(value, 1)

    def base_program(self) -> tuple[list[dict[str, Any]], str]:
        """The program the nightly rules start from, and whose it is ("mine" or "recommended"). With the AI biorhythm
        on, its fallback is the sleeper's own biorhythm when one is stored, else the program chosen before it."""
        o = self.config_entry.options
        source = o.get(CONF_PROGRAM_SOURCE) or "mine"
        if self.ai_mode and source == "recommended" and o.get(CONF_MY_PROGRAM):
            return o[CONF_MY_PROGRAM], "mine"
        return o[CONF_PROGRAM], source

    def ai_missing_reason(self, now: dt.datetime) -> str:
        """Why there is no AI night to run, in a few words (the details are in the log and the ai_error attribute)."""
        if self.ai_designing:
            return "still designing"
        retry = self.ai_retry_at()
        if self.ai_error or retry:
            return "the AI failed" + (f", retry at {retry.astimezone(now.tzinfo).strftime('%I:%M %p').lstrip('0')}"
                                       if retry else "")
        nights = self._ai_inputs[0] if self._ai_inputs else []
        if nights and nights[-1]["day"] in self.away_days and self.away_now():
            return "designed once you're home"
        newest = dt.date.fromisoformat(nights[-1]["day"]) if nights else None
        if newest and (now.date() - newest).days >= 2:
            return f"no new Oura night since {newest.strftime('%b')} {newest.day}"
        return "not designed yet"

    def normal(self) -> tuple[list[dict[str, Any]], str]:
        """base_program(), as the bed can run it: each temperature inside the bed's own range, where that is known
        (a phase saved at 105 on a bed that stops at 104 is planned and drawn at 104, as it runs)."""
        steps, source = self.base_program()
        return [dict(s, temp=self.device.clamp(s["temp"])) for s in steps], source

    def profile(self) -> dict[str, Any]:
        o = self.config_entry.options
        lo, hi = self.device.temp_limits()
        # The device's state says whether it has a fan, but not while it is unreachable: a program saved with fan
        # speeds says so too.
        normal, _ = self.normal()
        fan = self.device.has_fan or all(s.get("fan") is not None for s in normal)
        return {
            "normal": normal,
            "unit": self.hass.config.units.temperature_unit,
            "temp_min": o.get(CONF_TEMP_MIN, lo),
            "temp_max": o.get(CONF_TEMP_MAX, hi),
            "fan_min": o.get(CONF_FAN_MIN, DEFAULT_FAN_RANGE[0]) if fan else None,
            "fan_max": o.get(CONF_FAN_MAX, DEFAULT_FAN_RANGE[1]) if fan else None,
            "mornings": o.get(CONF_MORNINGS) or {},
            "length": o.get(CONF_LENGTH, DEFAULT_LENGTH),
            "goal": o.get(CONF_GOAL),
            "goal_since": o.get(CONF_GOAL_SINCE),
            "room_temp": self.room_temp(),
            # Where the sleeper keeps turning a phase back by hand (as of today: it lets go with time).
            "comfort": learn.comfort(self.observations, self.hass.config.units.temperature_unit, dt_util.now().date(),
                                     self.away_days),
        }

    # ----- nights away -----
    @property
    def away_days(self) -> frozenset[str]:
        """The days (ISO) of the nights spent in another bed; none while no entity is picked."""
        if not self.config_entry.options.get(CONF_AWAY):
            return frozenset()
        return frozenset(day for day, v in self._away.items() if v.get("away"))

    def away_now(self) -> bool:
        """The picked entity says the sleeper is away right now. (A bed or presence sensor can't tell: by day nobody is in
        bed at home either.)"""
        entity = self.config_entry.options.get(CONF_AWAY)
        st = self.hass.states.get(entity) if entity else None
        if st is None or st.attributes.get(ATTR_DEVICE_CLASS) in away.HERE_WHEN_ON:
            return False
        return away.is_away(entity, st.state) is True

    async def _async_read_away(self, nights: list[dict[str, Any]], now: dt.datetime) -> None:
        """Where the sleeper was during each of the last nights, from the recorder: asked only for nights that aren't
        told yet (a new one, one that Oura revised, or another entity was picked). A day without a night from the ring
        is told from midnight to 6 AM: the days at home are counted (engine/learn.py)."""
        entity = self.config_entry.options.get(CONF_AWAY)
        if not entity or "recorder" not in self.hass.config.components:
            return
        by_day = {n["day"]: n for n in nights}
        over = {n["day"] for n in planner.settled(nights, now)}
        todo: dict[str, tuple[dt.datetime, dt.datetime]] = {}
        for k in range(AWAY_DAYS):
            date = now.date() - dt.timedelta(days=k)
            day = date.isoformat()
            if day in by_day:
                if day not in over:
                    continue  # it may still be going
                span = by_day[day]["start"], by_day[day]["end"]
            else:
                midnight = dt_util.start_of_local_day(date)
                span = midnight, midnight.replace(hour=6)
                if span[1] > now:
                    continue
            had = self._away.get(day) or {}
            if had.get("by") != entity or had.get("end") != span[1].isoformat():
                todo[day] = span
        if not todo:
            return
        kind = None
        if entity.startswith("binary_sensor."):
            try:
                kind = get_device_class(self.hass, entity)
            except HomeAssistantError:
                return  # not there (yet, after a restart): what its "on" means isn't known
        from homeassistant.components.recorder import get_instance, history

        first, last = min(a for a, _ in todo.values()), max(b for _, b in todo.values())
        try:
            found = await get_instance(self.hass).async_add_executor_job(partial(
                history.state_changes_during_period, self.hass, dt_util.as_utc(first), dt_util.as_utc(last), entity,
                no_attributes=True, include_start_time_state=True))
        except Exception as err:  # noqa: BLE001 - asked again at the next update; those nights count until then
            _LOGGER.warning("%s: couldn't read where %s was (%s)", self.config_entry.title, entity, err)
            return
        readings = [(s.last_changed, away.is_away(entity, s.state, kind)) for s in found.get(entity) or []]
        if not readings:
            return  # a helper made just now, say: there is nothing to tell a night by yet
        for day, (start, end) in todo.items():
            said = away.night(readings, start, end)
            if said is None:  # (what the entity picked before had said still holds)
                said = (self._away.get(day) or {}).get("away")
            self._away[day] = {"away": said, "by": entity, "end": end.isoformat()}
        cut = (now.date() - dt.timedelta(days=HISTORY_DAYS)).isoformat()
        self._away = {d: v for d, v in self._away.items() if d >= cut}
        self._away_store.async_delay_save(lambda: {"nights": self._away}, 5)

    # ----- the sick plan -----
    def ring_sick(self, now: dt.datetime) -> bool:
        """The ring's newest night was fever-like, and its verdict still counts (sick.VALID after it ended)."""
        r = self.ring
        if not r or not r.get("sick") or not r.get("ended"):
            return False
        return now - dt_util.parse_datetime(r["ended"]) <= sick.VALID

    def sick_tonight(self, now: dt.datetime) -> dict[str, Any] | None:
        """The sick plan, if it is on now: {"signs", "since"} after a fever-like night. None after a clear one, and when
        the sleeper went back to their regular plan for this illness."""
        return None if self._regular else self._illness(now)

    def _illness(self, now: dt.datetime) -> dict[str, Any] | None:
        return {"signs": self.ring.get("signs"), "since": self.ring.get("since")} if self.ring_sick(now) else None

    def sick_status(self, now: dt.datetime) -> dict[str, Any] | None:
        """For the card and the plan sensor, while the ring says ill: {"on": the sick plan is on (False: their regular
        plan was asked for), "signs": what the ring showed, "since": the first fever-like night}. Else None."""
        ill = self._illness(now)
        return ill and {"on": not self._regular, "signs": sick.signs_text(ill["signs"]) or None, "since": ill["since"]}

    def _follow_illness(self, now: dt.datetime) -> None:
        """"My regular plan" lasts as long as the illness it was asked for: until a clear night. A fever-like night
        with a clear one before it, or long after the last one, is a new illness: the sick plan is on again."""
        o, r = self._regular, self.ring or {}
        if not o:
            return
        try:
            at, last = dt_util.parse_datetime(o["at"]), dt.date.fromisoformat(o["night"])
            if r.get("sick"):
                night = dt.date.fromisoformat(r["night"])
                over = dt.date.fromisoformat(r["since"]) > last or night - last > EPISODE_GAP
                if not over and night > last:
                    self._regular = {**o, "night": r["night"]}
            else:
                over = bool(r.get("ended")) and dt_util.parse_datetime(r["ended"]) > at or now.date() - last > EPISODE_GAP
        except (KeyError, TypeError, ValueError):
            over = True
        if over:
            self._regular = {}

    def _save_sick(self) -> None:
        self._sick_store.async_delay_save(lambda: {"ring": self.ring, "regular": self._regular}, 5)

    async def async_regular_plan(self, regular: bool) -> None:
        """The sleeper's own word while the ring says ill: their regular plan instead of the sick plan, for this
        illness; or the sick plan after all. Without a fever-like night there is nothing to choose."""
        now = dt_util.now()
        if not self.ring_sick(now):
            return
        self._regular = {"at": now.isoformat(timespec="seconds"), "night": self.ring["night"]} if regular else {}
        self._save_sick()
        _LOGGER.info("%s: %s for this illness", self.config_entry.title, "their regular plan" if regular else "the sick plan")
        await self.async_replan()

    async def async_replan(self) -> None:
        """Tonight's plan again from the nights already read (the sick plan came on or went), without asking Oura."""
        if self._plan_inputs is None:
            self.async_update_listeners()
            return
        nights, ready = self._plan_inputs
        now = dt_util.now()
        result = await self._plan(nights, ready, now)
        result["computed"] = self._fetched or now.isoformat(timespec="seconds")
        self.data = result
        self.async_update_listeners()

    async def _plan(self, nights: list[dict[str, Any]], ready: dict[str, dict[str, Any]], now: dt.datetime
                    ) -> dict[str, Any]:
        cut = (now.date() - dt.timedelta(days=BASELINE_DAYS)).isoformat()
        return await self.hass.async_add_executor_job(partial(
            planner.plan, [n for n in nights if n["day"] >= cut], ready, self.profile(), now.date(), self._wake,
            now=now, sick=self.sick_tonight(now), away=self.away_days))

    async def _async_update_data(self) -> dict[str, Any]:
        now = dt_util.now()
        today = now.date()
        try:
            # Two years of nights once (the best-wake search reads them), saved; after that only the recent nights
            # (Oura can still revise the last few) and any days missed since the last read.
            if not self._sleeps or self._refill:
                start = today - dt.timedelta(days=HISTORY_DAYS)
            else:
                newest = max(dt.date.fromisoformat(s["day"]) for s in self._sleeps.values())
                start = min(today - dt.timedelta(days=RECENT_DAYS), newest - dt.timedelta(days=2))
            sleeps = await self.oura.sleeps(start, today + dt.timedelta(days=1))
            ready = await self.oura.readiness(today - dt.timedelta(days=RECENT_DAYS), today + dt.timedelta(days=1))
        except OuraAuthError as err:
            raise ConfigEntryAuthFailed(str(err)) from err
        except OuraError as err:
            raise UpdateFailed(f"Oura: {err}") from err
        for s in sleeps:
            self._sleeps[s.get("id") or f"{s.get('day')}-{s.get('bedtime_start')}"] = {k: s.get(k) for k in SLEEP_KEYS}
        cut_day = (today - dt.timedelta(days=HISTORY_DAYS)).isoformat()
        self._sleeps = {k: v for k, v in self._sleeps.items() if (v.get("day") or "") >= cut_day}
        self._history_day = today
        self._refill = False
        self._save_history()
        nights = planner.nights_by_day(list(self._sleeps.values()))
        ready_by_day = {r["day"]: r for r in ready}
        await self._async_read_away(nights, now)
        profile = self.profile()
        windows = {k: (r["earliest"], r["latest"]) for k, r in profile["mornings"].items()
                   if r.get("type") == "best"}
        if windows and self._wake_day != today:
            burst = int(profile["normal"][-1]["minutes"] or 10)
            gone = self.away_days
            self._wake = await self.hass.async_add_executor_job(
                planner.best_wake, [n for n in nights if n["day"] not in gone], windows, burst)
            self._wake_day = today
        # What the ring says (the sick plan), from the nights that are over: the newest one's verdict, which holds
        # through the hours in which the following night has ended but isn't read yet.
        over = planner.settled(nights, now)
        ring = sick.ring_status(over, sick.newest(over, now), ready_by_day)
        if ring != self.ring:
            first = ring.get("sick") and not (self.ring or {}).get("sick")
            self.ring = ring
            self._follow_illness(now)
            self._save_sick()
            if first:
                _LOGGER.info("%s: last night was fever-like (%s): the sick plan is %s", self.config_entry.title,
                             sick.signs_text(ring.get("signs")), "on" if self.sick_tonight(now) else "off")
        self._plan_inputs = (nights, ready_by_day)
        self._fetched = now.isoformat(timespec="seconds")
        result = await self._plan(nights, ready_by_day, now)
        result["computed"] = self._fetched
        if self.ai_mode and not self.sick_tonight(now):  # no AI night while the sick plan is on
            self._design_if_due(over, ready_by_day, profile, today)
        return result

    # ----- the AI program option -----
    @property
    def ai_mode(self) -> bool:
        o = self.config_entry.options
        return bool(o.get(CONF_AI_PROGRAM) and o.get(CONF_AI_TASK))

    @property
    def ai_designing(self) -> bool:
        return bool(self._ai_task and not self._ai_task.done())

    def ai_night(self, now: dt.datetime) -> dict[str, Any] | None:
        """The AI-designed night to run now, if there is a recent one for the current settings: as the bed can run
        it, like normal() (a design made while the bed couldn't be reached, after a restart say, didn't know the
        bed's range: its 105 on a bed that stops at 104 would be drawn a degree over the sleeper's own program)."""
        a = self.ai
        if not (self.ai_mode and a and a.get("steps")):
            return None
        if now - dt_util.parse_datetime(a["computed"]) > AI_FRESH or a.get("settings") != self._settings_key():
            return None
        clamp = self.device.clamp
        return dict(ai_program.tidy(a), steps=[dict(s, temp=clamp(s["temp"]), normal_temp=clamp(s.get("normal_temp", s["temp"])))
                              for s in a["steps"]])

    def _settings_key(self) -> str:
        """What the AI's design depends on besides the nights: a changed limit or program asks for a new design."""
        # Only what the sleeper set: the bed's own limits come and go with its connection (an offline BedJet reports
        # none), which mustn't throw away a good design.
        o = self.config_entry.options
        keep = {"normal": self.base_program()[0], "unit": self.hass.config.units.temperature_unit,
                **{k: o.get(k) for k in (CONF_TEMP_MIN, CONF_TEMP_MAX, CONF_FAN_MIN, CONF_FAN_MAX)},
                **({"goal": o[CONF_GOAL]} if o.get(CONF_GOAL) else {})}
        return hashlib.sha1(json.dumps(keep, sort_keys=True, default=str).encode()).hexdigest()[:12]

    def _design_key(self, nights: list[dict[str, Any]]) -> str:
        """What a design was made for: the newest night that is over, as it ended (Oura revises a night while it
        still syncs: a design made from the first half of a night is made again from the whole one), and the
        settings."""
        n = nights[-1] if nights else None
        end = n.get("end") if n else None
        night = f"{n['day']}@{end.isoformat() if end else ''}" if n else "none"
        # (Also which of the nights it is shown were away: told after a design was made, they ask for a new one.)
        gone = self.away_days.intersection(n["day"] for n in nights[-2 * ai_program.NIGHTS:])
        return f"{night}|{self._settings_key()}" + (f"|away {','.join(sorted(gone))}" if gone else "")

    def _design_if_due(self, nights: list[dict[str, Any]], readiness: dict[str, dict[str, Any]],
                       profile: dict[str, Any], today: dt.date, force: bool = False) -> None:
        self._ai_inputs = (nights, readiness, profile, today)
        key = self._design_key(nights)
        if self.ai_designing or (self.ai and self.ai.get("key") == key):
            return
        if not force and self.ai_retry_at() and dt_util.now() < self.ai_retry_at():
            return  # it failed for this night lately: tried again in a while (or at a start)
        if not force and nights and nights[-1]["day"] in self.away_days and self.away_now():
            return  # still away: nobody sleeps in this bed tonight (designed once they are back, or at a start)
        self._ai_task = self.config_entry.async_create_background_task(
            self.hass, self._design(nights, readiness, profile, today, key), f"{DOMAIN} AI night")

    async def _design(self, nights: list[dict[str, Any]], readiness: dict[str, dict[str, Any]],
                      profile: dict[str, Any], today: dt.date, key: str) -> None:
        o = self.config_entry.options
        try:
            lib = self.hass.data[DOMAIN]["studies"]
            found, _ = lib.pick(self.config_entry.entry_id, ai_program.study_asks(), today, per_change=1,
                                limit=len(ai_program.STUDY_TOPICS))
            text = ai_program.prompt(self.config_entry.title, nights, readiness, profile, found,
                                     self.hass.config.language,
                                     "heated or cooled air with a fan" if self.device.has_fan
                                     else "a heated or cooled pad or cover",
                                     ill=set((self.ring or {}).get("flagged") or []), away=self.away_days,
                                     today=today)
            async with asyncio.timeout(AI_TIMEOUT_S):
                resp = await self.hass.services.async_call(
                    "ai_task", "generate_data",
                    {"task_name": f"Sleep Climate {self.config_entry.title} night design",
                     "entity_id": o[CONF_AI_TASK], "instructions": text},
                    blocking=True, return_response=True)
            data = (resp or {}).get("data") if isinstance(resp, dict) else None
            night = ai_program.parse(data if isinstance(data, str) else "", profile, found)
        except asyncio.CancelledError:
            raise
        except Exception as err:  # noqa: BLE001 - the sleeper's own program runs instead
            self.ai_error = str(err)[:200] or err.__class__.__name__
            _LOGGER.warning("%s: the AI couldn't design tonight (%s); the normal program runs",
                            self.config_entry.title, self.ai_error)
            self.ai = dict(self.ai or {}, failed_key=key, failed_at=dt_util.now().isoformat(timespec="seconds"),
                           failed_version=integration_version())
            await self._ai_store.async_save(self.ai)
            self.async_update_listeners()
            return
        self.ai_error = None
        self.ai = dict(night, key=key, settings=self._settings_key(), studies=found,
                       computed=dt_util.now().isoformat(timespec="seconds"),
                       for_night=nights[-1]["day"] if nights else None)
        await self._ai_store.async_save(self.ai)
        _LOGGER.info("%s: the AI designed tonight: %s", self.config_entry.title, night["summary"])
        self.async_update_listeners()

    def ai_retry_at(self) -> dt.datetime | None:
        """When a failed design for the current night is tried again by itself (None: it didn't fail)."""
        a = self.ai or {}
        if not a.get("failed_at") or not self._ai_inputs:
            return None
        key = self._design_key(self._ai_inputs[0])
        if a.get("failed_key") != key or a.get("key") == key or a.get("failed_version") != integration_version():
            return None  # a newer night, other settings or a new version (tried at once), or it has worked since
        return dt_util.parse_datetime(a["failed_at"]) + AI_RETRY

    async def async_design_now(self, timeout: float) -> None:
        """A start with the AI biorhythm on and no usable design (none yet, an old one, or one for other settings):
        ask for one now (even within the retry wait after a failure) and wait for it a little (a design takes
        seconds). Not while the sick plan is on: it runs instead of the AI's night."""
        now = dt_util.now()
        if self.sick_tonight(now):
            return
        if self.ai_mode and not self.ai_night(now) and not self.ai_designing and self._ai_inputs:
            self._design_if_due(*self._ai_inputs, force=True)
        await self.async_ai_ready(timeout)

    async def async_ai_ready(self, timeout: float) -> None:
        """Wait (a little) for a design in progress, so a start right after a new night gets it."""
        task = self._ai_task
        if task and not task.done():
            try:
                async with asyncio.timeout(timeout):
                    await asyncio.shield(task)
            except (TimeoutError, Exception):  # noqa: BLE001 - started with what there is
                pass
