"""The switches: Night program (on = tonight's program is running) and Sick plan (on = the sick night runs instead
of the usual plan)."""
from __future__ import annotations

import datetime as dt
import logging
from typing import Any

from homeassistant.components.switch import SwitchEntity
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback
from homeassistant.util import dt as dt_util

from .engine import sick
from .entity import SleepClimateEntity

_LOGGER = logging.getLogger(__name__)
DOUBLE_TAP = dt.timedelta(seconds=3)


async def async_setup_entry(hass: HomeAssistant, entry, async_add_entities: AddConfigEntryEntitiesCallback) -> None:
    async_add_entities([NightProgramSwitch(entry), SickPlanSwitch(entry)])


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


class SickPlanSwitch(SleepClimateEntity, SwitchEntity):
    """On = the sick plan applies tonight (engine/sick.py): by itself after a fever-like night on the ring, off again
    after a clear one. Switching it on covers tonight (the first evening of an illness, which the ring can't know
    about yet); switching it off while the ring says ill keeps it off for that illness."""

    def __init__(self, entry) -> None:
        super().__init__(entry, "sick_plan")

    @property
    def is_on(self) -> bool:
        return self.data.coordinator.sick_tonight(dt_util.now()) is not None

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        c = self.data.coordinator
        now = dt_util.now()
        on = c.sick_tonight(now) or {}
        return {
            "source": on.get("source"),  # "ring" (a fever-like night) or "manual" (switched on)
            "signs": sick.signs_text(on.get("signs")) or None,  # what the ring showed, over the sleeper's usual
            "since": on.get("since"),  # the first fever-like night of this illness
            "until": on.get("until"),  # switched on by hand: when the ring decides again
            "ring_fever_like": c.ring_sick(now),  # the ring's last night, whatever the switch says
        }

    async def async_turn_on(self, **kwargs: Any) -> None:
        await self._set(True)

    async def async_turn_off(self, **kwargs: Any) -> None:
        await self._set(False)

    async def _set(self, on: bool) -> None:
        await self.data.coordinator.async_set_sick(on)
        await self.data.runner.async_sick_changed()  # a program running now follows
