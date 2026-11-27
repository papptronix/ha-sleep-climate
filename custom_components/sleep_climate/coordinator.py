"""Fetches the sleeper's Oura nights and works out tonight's plan."""
from __future__ import annotations

import datetime as dt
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
    CONF_FAN_MAX,
    CONF_FAN_MIN,
    CONF_LENGTH,
    CONF_MORNINGS,
    CONF_PROGRAM,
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
from .engine import planner
from .oura import OuraAuthError, OuraClient, OuraError

_LOGGER = logging.getLogger(__name__)
# The fields of an Oura sleep document the planner reads: the history is saved with just these (2 years of full
# documents would be megabytes), so a restart doesn't read two years of nights from Oura again.
SLEEP_KEYS = ("id", "day", "type", "bedtime_start", "bedtime_end", "sleep_phase_5_min", "latency", "deep_sleep_duration",
              "rem_sleep_duration", "awake_time", "total_sleep_duration", "efficiency", "average_heart_rate",
              "lowest_heart_rate", "average_hrv")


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

    async def async_load_history(self) -> None:
        """The Oura nights saved by the last run (today's full read, if it happened today)."""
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
        entity = self.config_entry.options.get(CONF_ROOM_SENSOR)
        st = self.hass.states.get(entity) if entity else None
        if st is None or st.state in (STATE_UNAVAILABLE, STATE_UNKNOWN):
            return None
        try:
            return round(float(st.state), 1)
        except ValueError:
            return None

    def profile(self) -> dict[str, Any]:
        o = self.config_entry.options
        lo, hi = self.device.temp_limits()
        # The device's state says whether it has a fan, but not while it is unreachable: a program saved with fan
        # speeds says so too.
        fan = self.device.has_fan or all(s.get("fan") is not None for s in o[CONF_PROGRAM])
        return {
            "normal": o[CONF_PROGRAM],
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
        return result
