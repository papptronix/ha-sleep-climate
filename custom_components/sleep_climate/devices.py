"""Bed heaters and coolers: one adapter per kind of device, all driven through Home Assistant entities.

ClimateBed works with any climate entity (Sleepme Dock Pro, Eight Sleep through a climate wrapper, a heated mattress
pad on a smart thermostat, ...): it sets the HVAC mode and target temperature, and a fan mode if the entity's fan
modes are percentages.

BedJetBed adds what a BedJet (the ha-bedjet integration) needs: its fan modes are percentages ("35%"), and it switches
itself off when its own run timer (number.*_runtime_remaining) runs out, so that timer is set to run a little past
each step.
"""
from __future__ import annotations

import asyncio
import logging
import re
from typing import Any

from homeassistant.components.climate import (
    ATTR_FAN_MODE,
    ATTR_FAN_MODES,
    ATTR_HVAC_MODE,
    ATTR_HVAC_MODES,
    ATTR_MAX_TEMP,
    ATTR_MIN_TEMP,
    ATTR_PRESET_MODE,
    ATTR_PRESET_MODES,
    ATTR_TARGET_TEMP_HIGH,
    ATTR_TARGET_TEMP_LOW,
    DOMAIN as CLIMATE_DOMAIN,
    SERVICE_SET_FAN_MODE,
    SERVICE_SET_HVAC_MODE,
    SERVICE_SET_PRESET_MODE,
    SERVICE_SET_TEMPERATURE,
    ClimateEntityFeature,
    HVACMode,
)
from homeassistant.const import ATTR_ENTITY_ID, ATTR_SUPPORTED_FEATURES, ATTR_TEMPERATURE, STATE_UNAVAILABLE, STATE_UNKNOWN
from homeassistant.core import HomeAssistant
from homeassistant.helpers import entity_registry as er

_LOGGER = logging.getLogger(__name__)
PERCENT = re.compile(r"^\s*(\d{1,3})\s*%\s*$")
TIMER_MARGIN_MIN = 5  # a BedJet's own timer runs this far past a step; the next step resets it


def preferred_hvac_mode(modes: list[str]) -> str:
    """The mode a program runs in when the user hasn't picked one."""
    for m in (HVACMode.HEAT_COOL, HVACMode.AUTO, HVACMode.HEAT, HVACMode.COOL):
        if m in modes:
            return m
    return next((m for m in modes if m != HVACMode.OFF), HVACMode.HEAT)


class ClimateBed:
    """Any climate entity."""

    kind = "climate"

    def __init__(self, hass: HomeAssistant, entity_id: str, hvac_mode: str | None = None) -> None:
        self.hass = hass
        self.entity_id = entity_id
        self._hvac_mode = hvac_mode

    # ----- what the device can do -----
    def room_sensor(self) -> str | None:
        """The bed's own bedroom-temperature sensor, if it has one: a temperature sensor on the same device named for
        the room or the air around it (a BedJet's "ambient temperature"). Not a water or outlet temperature."""
        reg = er.async_get(self.hass)
        me = reg.async_get(self.entity_id)
        if not me or not me.device_id:
            return None
        for e in er.async_entries_for_device(reg, me.device_id):
            if e.domain != "sensor" or e.disabled_by:
                continue
            if (e.device_class or e.original_device_class) != "temperature":
                continue
            words = f"{e.entity_id} {e.original_name or ''} {e.name or ''}".lower()
            if "ambient" in words or "room" in words:
                return e.entity_id
        return None

    @property
    def state(self):
        return self.hass.states.get(self.entity_id)

    @property
    def available(self) -> bool:
        s = self.state
        return s is not None and s.state not in (STATE_UNAVAILABLE, STATE_UNKNOWN)

    @property
    def is_off(self) -> bool:
        s = self.state
        return s is not None and s.state == HVACMode.OFF

    @property
    def hvac_mode(self) -> str:
        s = self.state
        modes = list((s.attributes.get(ATTR_HVAC_MODES) if s else None) or [])
        if self._hvac_mode and (not modes or self._hvac_mode in modes):
            return self._hvac_mode
        return preferred_hvac_mode(modes)

    def fan_percents(self) -> dict[int, str]:
        """{percent: fan mode} if the entity's fan modes are percentages, else {}."""
        s = self.state
        out = {}
        for m in (s.attributes.get(ATTR_FAN_MODES) if s else None) or []:
            hit = PERCENT.match(str(m))
            if hit:
                out[int(hit.group(1))] = m
        return out

    @property
    def has_fan(self) -> bool:
        return bool(self.fan_percents())

    def temp_limits(self) -> tuple[float | None, float | None]:
        s = self.state
        if not s:
            return None, None
        return s.attributes.get(ATTR_MIN_TEMP), s.attributes.get(ATTR_MAX_TEMP)

    def target_temp(self) -> float | None:
        """The temperature the device is set to now (None while it is off or can't be reached)."""
        s = self.state
        if s is None or s.state in (STATE_UNAVAILABLE, STATE_UNKNOWN, HVACMode.OFF):
            return None
        t = s.attributes.get(ATTR_TEMPERATURE)
        if t is None:
            lo, hi = s.attributes.get(ATTR_TARGET_TEMP_LOW), s.attributes.get(ATTR_TARGET_TEMP_HIGH)
            t = (float(lo) + float(hi)) / 2 if lo is not None and hi is not None else None
        try:
            return float(t) if t is not None else None
        except (TypeError, ValueError):
            return None

    def remote_presets(self) -> list[str]:
        """Preset modes the card's controls offer (e.g. a boost mode)."""
        s = self.state
        return [p for p in (s.attributes.get(ATTR_PRESET_MODES) if s else None) or [] if str(p).lower() != "none"]

    def _temp_data(self, temp: float) -> dict[str, Any]:
        """The set_temperature data for `temp`: a single target, or a narrow range on devices that only take one."""
        lo, hi = self.temp_limits()
        if lo is not None:
            temp = max(lo, temp)
        if hi is not None:
            temp = min(hi, temp)
        s = self.state
        features = int((s.attributes.get(ATTR_SUPPORTED_FEATURES) if s else 0) or 0)
        if features & ClimateEntityFeature.TARGET_TEMPERATURE_RANGE and not features & ClimateEntityFeature.TARGET_TEMPERATURE:
            half = 0.5 if self.hass.config.units.temperature_unit == "°C" else 1
            return {ATTR_TARGET_TEMP_LOW: temp - half, ATTR_TARGET_TEMP_HIGH: temp + half}
        return {ATTR_TEMPERATURE: temp}

    def _fan_mode(self, fan: float) -> str | None:
        fans = self.fan_percents()
        return fans[min(fans, key=lambda p: abs(p - fan))] if fans else None

    # ----- commands -----
    async def _call(self, service: str, data: dict[str, Any]) -> None:
        await self.hass.services.async_call(
            CLIMATE_DOMAIN, service, {ATTR_ENTITY_ID: self.entity_id, **data}, blocking=True
        )

    async def async_wait_available(self, timeout: float) -> bool:
        """Wait up to `timeout` seconds for the device to be reachable (a Bluetooth proxy may be reconnecting)."""
        loop = asyncio.get_running_loop()
        end = loop.time() + timeout
        while not self.available:
            if loop.time() >= end:
                return False
            await asyncio.sleep(5)
        return True

    async def async_apply(self, step: dict[str, Any], minutes: int, last: bool) -> None:
        """Run one step: mode, target temperature, fan (if any). `minutes` is how long it runs from now."""
        mode = self.hvac_mode
        s = self.state
        if s is None or s.state != mode:
            await self._call(SERVICE_SET_HVAC_MODE, {ATTR_HVAC_MODE: mode})
        await self._call(SERVICE_SET_TEMPERATURE, self._temp_data(step["temp"]))
        if step.get("fan") is not None and (mode := self._fan_mode(step["fan"])):
            await self._call(SERVICE_SET_FAN_MODE, {ATTR_FAN_MODE: mode})

    async def async_adjust(self, change: dict[str, Any], step_minutes: int | None) -> None:
        """A change from the controls: any of hvac_mode, preset_mode, temperature, fan (a percentage) or fan_mode.

        `step_minutes`: how long the step running now has left (None without a program). The next step sets the
        device as planned again."""
        if (mode := change.get("hvac_mode")) is not None:
            await self._call(SERVICE_SET_HVAC_MODE, {ATTR_HVAC_MODE: mode})
        if (preset := change.get("preset_mode")) is not None:
            await self._call(SERVICE_SET_PRESET_MODE, {ATTR_PRESET_MODE: preset})
        if change.get("temperature") is not None:
            await self._call(SERVICE_SET_TEMPERATURE, self._temp_data(float(change["temperature"])))
        fan_mode = change.get("fan_mode")
        if fan_mode is None and change.get("fan") is not None:
            fan_mode = self._fan_mode(float(change["fan"]))
        if fan_mode is not None:
            await self._call(SERVICE_SET_FAN_MODE, {ATTR_FAN_MODE: fan_mode})

    async def async_keep(self, minutes: int, last: bool) -> None:
        """A step while the program is held: the settings stay as they are."""

    async def async_turn_off(self) -> None:
        if self.available and not self.is_off:
            await self._call(SERVICE_SET_HVAC_MODE, {ATTR_HVAC_MODE: HVACMode.OFF})


class BedJetBed(ClimateBed):
    """A BedJet through the ha-bedjet integration."""

    kind = "bedjet"

    def __init__(self, hass: HomeAssistant, entity_id: str, hvac_mode: str | None = None) -> None:
        super().__init__(hass, entity_id, hvac_mode or HVACMode.HEAT)

    def _timer(self) -> str | None:
        """The BedJet's run timer: the number entity on the same device whose id ends in runtime_remaining."""
        reg = er.async_get(self.hass)
        me = reg.async_get(self.entity_id)
        if not me or not me.device_id:
            return None
        for e in er.async_entries_for_device(reg, me.device_id):
            if e.domain == "number" and e.entity_id.endswith("runtime_remaining"):
                return e.entity_id
        return None

    @property
    def has_fan(self) -> bool:
        # A BedJet always has one, even while its Bluetooth link is down and its state has no fan modes.
        return True

    def remote_presets(self) -> list[str]:
        # A BedJet's other presets are its own saved programs ("biorhythms"), which would take over from this one.
        return [p for p in super().remote_presets() if str(p).lower() == "turbo"]

    async def async_adjust(self, change: dict[str, Any], step_minutes: int | None) -> None:
        await super().async_adjust(change, step_minutes)
        # A mode change restarts the BedJet's own timer, which would switch it off before the step ends.
        if step_minutes and change.get("hvac_mode") not in (None, HVACMode.OFF) and change.get("preset_mode") is None:
            await self._set_timer(step_minutes + TIMER_MARGIN_MIN)

    async def async_apply(self, step: dict[str, Any], minutes: int, last: bool) -> None:
        await super().async_apply(step, minutes, last)
        await self._set_timer(minutes + (0 if last else TIMER_MARGIN_MIN))

    async def async_keep(self, minutes: int, last: bool) -> None:
        # Held: the BedJet's own timer still has to last to this step's end, or it switches off on its own.
        if not self.is_off:
            await self._set_timer(minutes + (0 if last else TIMER_MARGIN_MIN))

    async def _set_timer(self, want: int) -> None:
        timer = self._timer()
        if not timer:
            return
        # The BedJet sets its own timer when it starts heating: wait for that (up to 30 s), then set ours.
        loop = asyncio.get_running_loop()
        end = loop.time() + 30
        while loop.time() < end:
            t = self.hass.states.get(timer)
            if self.available and not self.is_off and t and float(t.attributes.get("max") or 0) >= 1:
                break
            await asyncio.sleep(1)
        t = self.hass.states.get(timer)
        top = int(float(t.attributes.get("max") or 0)) if t else 0
        value = min(want, top) if top else want
        await self.hass.services.async_call(
            "number", "set_value", {ATTR_ENTITY_ID: timer, "value": value}, blocking=True
        )


def device_for(hass: HomeAssistant, entity_id: str, hvac_mode: str | None = None) -> ClimateBed:
    """The adapter for this entity, picked by the integration that provides it."""
    entry = er.async_get(hass).async_get(entity_id)
    if entry and entry.platform == "bedjet":
        return BedJetBed(hass, entity_id, hvac_mode)
    return ClimateBed(hass, entity_id, hvac_mode)
