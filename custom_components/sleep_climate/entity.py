"""Shared entity base: one device per sleeper."""
from __future__ import annotations

from homeassistant.helpers.device_registry import DeviceEntryType, DeviceInfo
from homeassistant.helpers.entity import Entity

from .const import DOMAIN


class SleepClimateEntity(Entity):
    _attr_has_entity_name = True

    def __init__(self, entry, key: str) -> None:
        self._entry = entry
        self._attr_unique_id = f"{entry.unique_id or entry.entry_id}_{key}"
        self._attr_translation_key = key
        self._attr_device_info = DeviceInfo(
            identifiers={(DOMAIN, entry.unique_id or entry.entry_id)},
            name=f"Sleep Climate {entry.title}",
            manufacturer="Sleep Climate",
            model="Night program",
            entry_type=DeviceEntryType.SERVICE,
        )

    @property
    def data(self):
        return self._entry.runtime_data

    async def async_added_to_hass(self) -> None:
        await super().async_added_to_hass()
        self.async_on_remove(self.data.runner.async_add_listener(self.async_write_ha_state))
        self.async_on_remove(self.data.coordinator.async_add_listener(self.async_write_ha_state))
