"""Services for the card's controls (and automations): change the bed now, hold it for the night, put it back to the
plan, say how long it runs without a program, or use the regular plan instead of the sick plan."""
from __future__ import annotations

import voluptuous as vol

from homeassistant.components.switch import DOMAIN as SWITCH_DOMAIN
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers import config_validation as cv, service

from .const import DOMAIN
from .runner import MANUAL_MAX_MIN, WAKE

ADJUST_SCHEMA = {
    vol.Optional("temperature"): vol.Coerce(float),
    vol.Optional("fan"): vol.All(vol.Coerce(int), vol.Range(min=0, max=100)),
    vol.Optional("fan_mode"): cv.string,
    vol.Optional("hvac_mode"): cv.string,
    vol.Optional("preset_mode"): cv.string,
}


async def _adjust(entity, call) -> None:
    change = {k: v for k, v in call.data.items() if k in ("temperature", "fan", "fan_mode", "hvac_mode", "preset_mode")}
    await entity.data.runner.async_adjust(change)


async def _hold(entity, call) -> None:
    await entity.data.runner.async_hold(call.data.get("hold", True))


async def _run_for(entity, call) -> None:
    await entity.data.runner.async_run_for(call.data["length"])


async def _back_to_plan(entity, call) -> None:
    await entity.data.runner.async_back_to_plan()


async def _regular_plan(entity, call) -> None:
    await entity.data.coordinator.async_regular_plan(call.data["regular"])
    await entity.data.runner.async_sick_changed()  # a program running now follows


@callback
def async_setup_services(hass: HomeAssistant) -> None:
    # Targets: the sleeper's Night program switch.
    service.async_register_platform_entity_service(
        hass, DOMAIN, "adjust", entity_domain=SWITCH_DOMAIN, schema=ADJUST_SCHEMA, func=_adjust)
    service.async_register_platform_entity_service(
        hass, DOMAIN, "hold", entity_domain=SWITCH_DOMAIN, schema={vol.Optional("hold", default=True): cv.boolean},
        func=_hold)
    service.async_register_platform_entity_service(
        hass, DOMAIN, "run_for", entity_domain=SWITCH_DOMAIN,
        schema={vol.Required("length"): vol.Any(WAKE, vol.All(vol.Coerce(int), vol.Range(min=5, max=MANUAL_MAX_MIN)))},
        func=_run_for)
    service.async_register_platform_entity_service(
        hass, DOMAIN, "back_to_plan", entity_domain=SWITCH_DOMAIN, schema=None, func=_back_to_plan)
    service.async_register_platform_entity_service(
        hass, DOMAIN, "regular_plan", entity_domain=SWITCH_DOMAIN,
        schema={vol.Optional("regular", default=True): cv.boolean}, func=_regular_plan)
