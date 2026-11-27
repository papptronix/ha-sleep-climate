"""Fetches the sleeper's Oura nights and works out tonight's plan."""
from __future__ import annotations

import datetime as dt
import logging
from typing import Any

from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import ConfigEntryAuthFailed
from homeassistant.helpers.update_coordinator import DataUpdateCoordinator, UpdateFailed
from homeassistant.util import dt as dt_util

from .const import (
    BASELINE_DAYS,
    CONF_FAN_MAX,
    CONF_FAN_MIN,
    CONF_LENGTH,
    CONF_MORNINGS,
    CONF_PROGRAM,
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
        }

    async def _async_update_data(self) -> dict[str, Any]:
        today = dt_util.now().date()
        try:
            if self._history_day != today:  # once a day: the full history (the best-wake search needs it)
                start = today - dt.timedelta(days=HISTORY_DAYS)
            else:
                start = today - dt.timedelta(days=RECENT_DAYS)
            sleeps = await self.oura.sleeps(start, today + dt.timedelta(days=1))
            ready = await self.oura.readiness(today - dt.timedelta(days=RECENT_DAYS), today + dt.timedelta(days=1))
        except OuraAuthError as err:
            raise ConfigEntryAuthFailed(str(err)) from err
        except OuraError as err:
            raise UpdateFailed(f"Oura: {err}") from err
        if self._history_day != today:
            self._sleeps = {}
            self._history_day = today
        for s in sleeps:
            self._sleeps[s.get("id") or f"{s.get('day')}-{s.get('bedtime_start')}"] = s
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
