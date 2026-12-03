"""Fetches the sleeper's Oura nights and works out tonight's plan."""
from __future__ import annotations

import asyncio
import datetime as dt
import hashlib
import json
import logging
from typing import Any

from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import ConfigEntryAuthFailed
from homeassistant.const import STATE_UNAVAILABLE, STATE_UNKNOWN
from homeassistant.helpers.storage import Store
from homeassistant.helpers.update_coordinator import DataUpdateCoordinator, UpdateFailed
from homeassistant.util import dt as dt_util

from .const import (
    BASELINE_DAYS,
    CONF_AI_PROGRAM,
    CONF_AI_TASK,
    CONF_FAN_MAX,
    CONF_FAN_MIN,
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
from .engine import ai_program, planner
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
              "lowest_heart_rate", "average_hrv")


def _read_version() -> str:
    from pathlib import Path

    try:
        return json.loads((Path(__file__).parent / "manifest.json").read_text())["version"]
    except (OSError, ValueError, KeyError):
        return ""


_VERSION = _read_version()  # read once, at import (not in the event loop)


def _version() -> str:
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

    async def async_load_history(self) -> None:
        """The Oura nights saved by the last run (today's full read, if it happened today)."""
        self.ai = await self._ai_store.async_load()
        saved = await self._store.async_load()
        if not saved:
            return
        self._sleeps = saved.get("sleeps") or {}
        day = saved.get("day")
        self._history_day = dt.date.fromisoformat(day) if day else None

    def _save_history(self) -> None:
        self._store.async_delay_save(
            lambda: {"day": self._history_day.isoformat() if self._history_day else None, "sleeps": self._sleeps}, 30)

    def room_temp(self) -> float | None:
        # The sensor picked in Limits, else the bed's own (a BedJet's ambient temperature).
        entity = self.config_entry.options.get(CONF_ROOM_SENSOR) or self.device.room_sensor()
        st = self.hass.states.get(entity) if entity else None
        if st is None or st.state in (STATE_UNAVAILABLE, STATE_UNKNOWN):
            return None
        try:
            return round(float(st.state), 1)
        except ValueError:
            return None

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
        newest = dt.date.fromisoformat(nights[-1]["day"]) if nights else None
        if newest and (now.date() - newest).days >= 2:
            return f"no new Oura night since {newest.strftime('%b')} {newest.day}"
        return "not designed yet"

    def profile(self) -> dict[str, Any]:
        o = self.config_entry.options
        lo, hi = self.device.temp_limits()
        # The device's state says whether it has a fan, but not while it is unreachable: a program saved with fan
        # speeds says so too.
        normal, _ = self.base_program()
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
            "room_temp": self.room_temp(),
        }

    async def _async_update_data(self) -> dict[str, Any]:
        today = dt_util.now().date()
        try:
            # Two years of nights once (the best-wake search reads them), saved; after that only the recent nights
            # (Oura can still revise the last few) and any days missed since the last read.
            if not self._sleeps:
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
        self._save_history()
        nights = planner.nights_by_day(list(self._sleeps.values()))
        profile = self.profile()
        windows = {k: (r["earliest"], r["latest"]) for k, r in profile["mornings"].items()
                   if r.get("type") == "best"}
        if windows and self._wake_day != today:
            burst = int(profile["normal"][-1]["minutes"] or 10)
            self._wake = await self.hass.async_add_executor_job(planner.best_wake, nights, windows, burst)
            self._wake_day = today
        cut = (today - dt.timedelta(days=BASELINE_DAYS)).isoformat()
        result = await self.hass.async_add_executor_job(
            planner.plan, [n for n in nights if n["day"] >= cut], {r["day"]: r for r in ready}, profile, today,
            self._wake,
        )
        result["computed"] = dt_util.now().isoformat(timespec="seconds")
        if self.ai_mode:
            self._design_if_due(nights, {r["day"]: r for r in ready}, profile, today)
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
        """The AI-designed night to run now, if there is a recent one for the current settings."""
        a = self.ai
        if not (self.ai_mode and a and a.get("steps")):
            return None
        if now - dt_util.parse_datetime(a["computed"]) > AI_FRESH or a.get("settings") != self._settings_key():
            return None
        return a

    def _settings_key(self) -> str:
        """What the AI's design depends on besides the nights: a changed limit or program asks for a new design."""
        # Only what the sleeper set: the bed's own limits come and go with its connection (an offline BedJet reports
        # none), which mustn't throw away a good design.
        o = self.config_entry.options
        keep = {"normal": self.base_program()[0], "unit": self.hass.config.units.temperature_unit,
                **{k: o.get(k) for k in (CONF_TEMP_MIN, CONF_TEMP_MAX, CONF_FAN_MIN, CONF_FAN_MAX)}}
        return hashlib.sha1(json.dumps(keep, sort_keys=True, default=str).encode()).hexdigest()[:12]

    def _design_if_due(self, nights: list[dict[str, Any]], readiness: dict[str, dict[str, Any]],
                       profile: dict[str, Any], today: dt.date, force: bool = False) -> None:
        self._ai_inputs = (nights, readiness, profile, today)
        newest = nights[-1]["day"] if nights else None
        key = f"{newest}|{self._settings_key()}"
        if self.ai_designing or (self.ai and self.ai.get("key") == key):
            return
        if not force and self.ai_retry_at() and dt_util.now() < self.ai_retry_at():
            return  # it failed for this night lately: tried again in a while (or at a start)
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
                                     else "a heated or cooled pad or cover")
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
                           failed_version=_version())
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
        nights = self._ai_inputs[0]
        key = f"{nights[-1]['day'] if nights else None}|{self._settings_key()}"
        if a.get("failed_key") != key or a.get("key") == key or a.get("failed_version") != _version():
            return None  # a newer night, other settings or a new version (tried at once), or it has worked since
        return dt_util.parse_datetime(a["failed_at"]) + AI_RETRY

    async def async_design_now(self, timeout: float) -> None:
        """A start with the AI biorhythm on and no design for the latest night: ask for one now (even within the
        retry wait after a failure) and wait for it a little (a design takes seconds)."""
        if self.ai_mode and not self.ai_night(dt_util.now()) and not self.ai_designing and self._ai_inputs:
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
