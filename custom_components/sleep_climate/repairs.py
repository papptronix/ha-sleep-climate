"""Repairs: the suggestions Sleep Climate makes from the sleeper's own changes ("make the late night 84° normally?")."""
from __future__ import annotations

from typing import Any

from homeassistant import data_entry_flow
from homeassistant.components.repairs import RepairsFlow
from homeassistant.core import HomeAssistant


class ApplySuggestion(RepairsFlow):
    """Confirm, and the phase's normal temperature becomes the suggested one."""

    def __init__(self, data: dict[str, Any]) -> None:
        self._data = data

    async def async_step_init(self, user_input: dict[str, str] | None = None) -> data_entry_flow.FlowResult:
        return await self.async_step_confirm()

    async def async_step_confirm(self, user_input: dict[str, str] | None = None) -> data_entry_flow.FlowResult:
        if user_input is not None:
            entry = self.hass.config_entries.async_get_entry(self._data["entry_id"])
            if entry is not None and hasattr(entry, "runtime_data"):
                await entry.runtime_data.runner.async_apply_suggestion(self._data["key"], self._data["to"])
            return self.async_create_entry(data={})
        return self.async_show_form(step_id="confirm")


async def async_create_fix_flow(hass: HomeAssistant, issue_id: str, data: dict[str, Any] | None) -> RepairsFlow:
    return ApplySuggestion(data or {})
