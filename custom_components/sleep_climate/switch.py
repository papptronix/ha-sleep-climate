"""The night program switch: on = tonight's program is running."""
from __future__ import annotations

from typing import Any

from homeassistant.components.switch import SwitchEntity
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from .entity import SleepClimateEntity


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
        run = self.data.runner.run
        if not run:
            return None
        return {"started": run["started"], "ends": run["end"], "summary": run["summary"]}

    async def async_turn_on(self, **kwargs: Any) -> None:
        await self.data.runner.async_start(self._context)

    async def async_turn_off(self, **kwargs: Any) -> None:
        await self.data.runner.async_stop("switched off", turn_off=True)
