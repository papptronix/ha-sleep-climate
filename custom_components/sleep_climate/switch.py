"""The switch: Night program (on = tonight's program is running)."""
from __future__ import annotations

import datetime as dt
import logging
from typing import Any

from homeassistant.components.switch import SwitchEntity
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback
from homeassistant.util import dt as dt_util

from .entity import SleepClimateEntity

_LOGGER = logging.getLogger(__name__)
DOUBLE_TAP = dt.timedelta(seconds=3)


async def async_setup_entry(hass: HomeAssistant, entry, async_add_entities: AddConfigEntryEntitiesCallback) -> None:
    async_add_entities([NightProgramSwitch(entry)])


class NightProgramSwitch(SleepClimateEntity, SwitchEntity):
    def __init__(self, entry) -> None:
        super().__init__(entry, "night_program")

    @property
    def is_on(self) -> bool:
        return self.data.runner.running

    @property
    def extra_state_attributes(self) -> dict[str, Any] | None:
        runner = self.data.runner
        # Without a program: how long a run from the controls lasts (run_length: minutes or "wake") and when the one
        # going now ends (turns_off_at).
        manual = {"run_length": runner.length,
                  "turns_off_at": runner.manual_until.isoformat() if runner.manual_until else None}
        run = runner.run
        if not run:
            return manual
        return {"started": run["started"], "ends": run["end"], "summary": run["summary"], "hold": bool(run.get("hold")),
                "sick": bool(run.get("sick")), **manual}

    async def async_turn_on(self, **kwargs: Any) -> None:
        await self.data.runner.async_start(self._context)

    async def async_turn_off(self, **kwargs: Any) -> None:
        run = self.data.runner.run
        # A double tap on the button must not start the program and end it again: an "off" within a few seconds
        # of the start is ignored.
        if run and dt_util.now() - dt_util.parse_datetime(run["started"]) < DOUBLE_TAP:
            _LOGGER.info("%s: off right after the start ignored (a double tap)", self._entry.title)
            return
        await self.data.runner.async_stop("switched off", turn_off=True)
