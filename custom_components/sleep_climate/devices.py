"""Bed heaters and coolers: one adapter per kind of device, all driven through Home Assistant entities.

ClimateBed works with any climate entity (Sleepme Dock Pro, Eight Sleep through a climate wrapper, a heated mattress
pad on a smart thermostat, ...): it sets the HVAC mode and target temperature, and a fan mode if the entity's fan
modes are percentages.

BedJetBed adds what a BedJet (the ha-bedjet integration) needs: its fan modes are percentages ("35%"), and it switches
itself off when its own run timer (number.*_runtime_remaining) runs out, so that timer is set to run a little past
each step. A BedJet won't run longer than its own limit at once (shorter the hotter and faster it blows, e.g. 2 hours),
so a longer step tops the timer up before it runs out.
"""
from __future__ import annotations

import asyncio
import datetime as dt
import logging
import math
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
from homeassistant.core import CALLBACK_TYPE, HomeAssistant
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers.event import async_call_later
from homeassistant.util import dt as dt_util

_LOGGER = logging.getLogger(__name__)
PERCENT = re.compile(r"^\s*(\d{1,3})\s*%\s*$")
TIMER_MARGIN_MIN = 5  # a BedJet's own timer runs this far past a step; the next step resets it
TIMER_TOP_UP_MIN = 10  # a step longer than the BedJet runs at once: its timer is topped up this long before it ends
TIMER_RETRY_S = 60  # a timer that couldn't be set (the Bluetooth link) is tried again this often
WORD = re.compile(r"[a-z]+")
# A temperature sensor with one of these words in its name or id measures the bed's air or water, not the room.
NOT_THE_ROOM = frozenset({"outlet", "inlet", "water", "exhaust", "supply", "coolant", "surface", "target", "setpoint"})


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
        """The bed's own bedroom-temperature sensor, if it has one: a temperature sensor on the same device called
        "ambient" (a BedJet's "ambient temperature"), else one whose own name has the word "room". Never one named for
        the bed's air or water (outlet, water, ...), and "room" inside another word doesn't count: a device called
        "Bedroom BedJet" has "bedroom" in every one of its sensors' ids, the outlet's too."""
        reg = er.async_get(self.hass)
        me = reg.async_get(self.entity_id)
        if not me or not me.device_id:
            return None
        ambient, room = None, None
        for e in er.async_entries_for_device(reg, me.device_id):
            if e.domain != "sensor" or e.disabled_by:
                continue
            if (e.device_class or e.original_device_class) != "temperature":
                continue
            # The sensor's own name. Its entity id starts with the device's name, so words from there count only for
            # "ambient", and tell what a sensor measures only when it has no name of its own.
            own = set(WORD.findall(f"{e.original_name or ''} {e.name or ''} {e.translation_key or ''}".lower()))
            in_id = set(WORD.findall(e.entity_id.split(".", 1)[-1].lower()))
            words = own | in_id
            if (own or in_id) & NOT_THE_ROOM:
                continue
            if "ambient" in words and ambient is None:
                ambient = e.entity_id
            elif "room" in own and room is None:
                room = e.entity_id
        return ambient or room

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

    def _state_limits(self) -> tuple[float | None, float | None]:
        """The range the entity reports right now, for the mode it is in right now."""
        s = self.state
        if not s or s.state in (STATE_UNAVAILABLE, STATE_UNKNOWN):
            return None, None
        return s.attributes.get(ATTR_MIN_TEMP), s.attributes.get(ATTR_MAX_TEMP)

    def temp_limits(self) -> tuple[float | None, float | None]:
        """The coolest and warmest a program can set, or (None, None) when that isn't known now.

        A bed reports the range of the mode it is in (a BedJet cooling by hand: up to 78 °F; heating: 66 to 104 °F), so
        the range counts only while the bed is off or in the program's mode: read in another mode, it squeezed every
        step of the next plan under that mode's ceiling."""
        s = self.state
        if s is None or s.state not in (HVACMode.OFF, self.hvac_mode):
            return None, None
        return self._state_limits()

    def clamp(self, temp: float) -> float:
        """`temp` inside the program's range, where that is known."""
        lo, hi = self.temp_limits()
        if lo is not None:
            temp = max(lo, temp)
        if hi is not None:
            temp = min(hi, temp)
        return temp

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

    def _temp_data(self, temp: float, limits: tuple[float | None, float | None]) -> dict[str, Any]:
        """The set_temperature data for `temp` kept inside `limits`: a single target, or a narrow range on devices
        that only take one."""
        lo, hi = limits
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
        # Inside the program mode's range. Right after a switch from another mode the entity may still show that
        # mode's range: then the temperature goes out as planned (if the bed refuses it, the step is tried again).
        await self._call(SERVICE_SET_TEMPERATURE, self._temp_data(step["temp"], self.temp_limits()))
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
        if change.get("temperature") is not None:  # by hand: whatever mode the bed is in, inside that mode's range
            await self._call(SERVICE_SET_TEMPERATURE,
                             self._temp_data(float(change["temperature"]), self._state_limits()))
        fan_mode = change.get("fan_mode")
        if fan_mode is None and change.get("fan") is not None:
            fan_mode = self._fan_mode(float(change["fan"]))
        if fan_mode is not None:
            await self._call(SERVICE_SET_FAN_MODE, {ATTR_FAN_MODE: fan_mode})

    async def async_keep(self, minutes: int, last: bool, on: bool = False) -> None:
        """A step while the program is held, or one already sent before a restart: the settings stay as they are.
        `on`: the bed switched itself off (its own timer ran out while it couldn't be reached): back on first."""
        if on and self.is_off:
            await self._call(SERVICE_SET_HVAC_MODE, {ATTR_HVAC_MODE: self.hvac_mode})

    async def async_run_for(self, minutes: int) -> None:
        """A run without a program lasts `minutes` from now. Sleep Climate switches the bed off at the end itself; a
        bed with its own run timer sets it to match."""

    def timer_entity(self) -> str | None:
        """The bed's own run timer (minutes left), if it has one."""
        return None

    def cancel(self) -> None:
        """The program is over or unloading: nothing of this bed's own is left waiting."""

    def ran_out(self) -> bool:
        """The bed's own run timer, as last set here, has run out (so a bed found off switched itself off; nobody
        did). False for beds without one."""
        return False

    async def async_turn_off(self) -> bool:
        """Switch the bed off. False when it can't be reached now (the caller tries again)."""
        if not self.available:
            return False
        if not self.is_off:
            await self._call(SERVICE_SET_HVAC_MODE, {ATTR_HVAC_MODE: HVACMode.OFF})
        return True


class BedJetBed(ClimateBed):
    """A BedJet through the ha-bedjet integration."""

    kind = "bedjet"

    def __init__(self, hass: HomeAssistant, entity_id: str, hvac_mode: str | None = None) -> None:
        super().__init__(hass, entity_id, hvac_mode or HVACMode.HEAT)
        self._top_up_later: CALLBACK_TYPE | None = None
        self._timer_until: dt.datetime | None = None  # how long the bed is meant to run (a step, a "Runs for")
        self._timer_ends: dt.datetime | None = None  # when its own timer, as last set, runs out

    def cancel(self) -> None:
        if self._top_up_later:
            self._top_up_later()
            self._top_up_later = None
        self._timer_until = None
        self._timer_ends = None

    def ran_out(self) -> bool:
        return self._timer_ends is not None and dt_util.utcnow() >= self._timer_ends - dt.timedelta(minutes=1)

    async def async_turn_off(self) -> bool:
        self.cancel()
        return await super().async_turn_off()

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

    async def async_keep(self, minutes: int, last: bool, on: bool = False) -> None:
        await super().async_keep(minutes, last, on)
        # Held: the BedJet's own timer still has to last to this step's end, or it switches off on its own.
        if on or not self.is_off:
            await self._set_timer(minutes + (0 if last else TIMER_MARGIN_MIN))

    async def async_run_for(self, minutes: int) -> None:
        # Just started: wait (up to 30 s) for it to report on; still off then (switched off again), leave it.
        loop = asyncio.get_running_loop()
        end = loop.time() + 30
        while self.is_off and loop.time() < end:
            await asyncio.sleep(1)
        if not self.is_off:
            await self._set_timer(minutes)

    def timer_entity(self) -> str | None:
        return self._timer()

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
        if self._top_up_later:
            self._top_up_later()
            self._top_up_later = None
        # How long the bed is meant to run from now. Kept until the timer is really set: a write that fails (the
        # Bluetooth link dropping) is tried again, or the BedJet switches itself off when its old timer runs out.
        self._timer_until = dt_util.utcnow() + dt.timedelta(minutes=want)
        try:
            await self.hass.services.async_call(
                "number", "set_value", {ATTR_ENTITY_ID: timer, "value": value}, blocking=True
            )
        except Exception:
            self._top_up_later = async_call_later(self.hass, TIMER_RETRY_S, self._top_up)
            raise
        self._timer_ends = dt_util.utcnow() + dt.timedelta(minutes=value)
        if top and want > top:
            # Longer than the BedJet runs at once: top its timer up before it runs out, or it switches itself off.
            self._top_up_later = async_call_later(self.hass, max(1, top - TIMER_TOP_UP_MIN) * 60, self._top_up)
        else:
            self._timer_until = None

    async def _top_up(self, _now: dt.datetime) -> None:
        self._top_up_later = None
        until = self._timer_until
        if until is None or self.is_off:
            return
        if not self.available:  # Bluetooth link down for a moment: try again in a minute
            self._top_up_later = async_call_later(self.hass, TIMER_RETRY_S, self._top_up)
            return
        left = math.ceil((until - dt_util.utcnow()).total_seconds() / 60)
        if left < 1:
            self._timer_until = None
            return
        try:
            await self._set_timer(left)
        except Exception:  # noqa: BLE001 - tried again in a minute (_set_timer has set that up)
            _LOGGER.warning("%s: couldn't set the bed's own timer; trying again", self.entity_id, exc_info=True)


def device_for(hass: HomeAssistant, entity_id: str, hvac_mode: str | None = None) -> ClimateBed:
    """The adapter for this entity, picked by the integration that provides it."""
    entry = er.async_get(hass).async_get(entity_id)
    if entry and entry.platform == "bedjet":
        return BedJetBed(hass, entity_id, hvac_mode)
    return ClimateBed(hass, entity_id, hvac_mode)
