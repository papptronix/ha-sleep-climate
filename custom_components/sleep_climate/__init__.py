"""Sleep Climate: a bed heater or cooler that follows a night program, adjusted each night from your Oura ring."""
from __future__ import annotations

from dataclasses import dataclass
import hashlib
import logging
from pathlib import Path

from homeassistant.config_entries import ConfigEntry
from homeassistant.const import Platform
from homeassistant.core import HomeAssistant
from homeassistant.helpers import config_entry_oauth2_flow, config_validation as cv
from homeassistant.helpers.typing import ConfigType

from .const import CONF_CLIMATE, CONF_HVAC_MODE, DOMAIN
from .coordinator import PlanCoordinator
from .devices import ClimateBed, device_for
from .oura import OuraClient
from .runner import NightRunner
from .services import async_setup_services
from .websocket import async_setup_websocket

_LOGGER = logging.getLogger(__name__)
PLATFORMS = [Platform.SENSOR, Platform.SWITCH]
CONFIG_SCHEMA = cv.config_entry_only_config_schema(DOMAIN)
CARD = Path(__file__).parent / "frontend" / "sleep-climate-card.js"
CARD_URL = f"/{DOMAIN}/sleep-climate-card.js"


async def async_setup(hass: HomeAssistant, config: ConfigType) -> bool:
    async_setup_services(hass)
    async_setup_websocket(hass)
    await _async_register_card(hass)
    return True


async def _async_register_card(hass: HomeAssistant) -> None:
    """Serve the dashboard card and load it on every dashboard (no resource to add by hand)."""
    if getattr(hass, "http", None) is None or "frontend" not in hass.config.components:
        return
    from homeassistant.components.frontend import add_extra_js_url
    from homeassistant.components.http import StaticPathConfig

    version = await hass.async_add_executor_job(lambda: hashlib.sha256(CARD.read_bytes()).hexdigest()[:8])
    await hass.http.async_register_static_paths([StaticPathConfig(CARD_URL, str(CARD), cache_headers=False)])
    add_extra_js_url(hass, f"{CARD_URL}?v={version}")


@dataclass
class SleepClimateData:
    coordinator: PlanCoordinator
    runner: NightRunner
    device: ClimateBed


type SleepClimateConfigEntry = ConfigEntry[SleepClimateData]


async def async_setup_entry(hass: HomeAssistant, entry: SleepClimateConfigEntry) -> bool:
    implementation = await config_entry_oauth2_flow.async_get_config_entry_implementation(hass, entry)
    session = config_entry_oauth2_flow.OAuth2Session(hass, entry, implementation)
    device = device_for(hass, entry.options[CONF_CLIMATE], entry.options.get(CONF_HVAC_MODE))
    coordinator = PlanCoordinator(hass, entry, OuraClient(session), device)
    await coordinator.async_load_history()
    # Not async_config_entry_first_refresh: with Oura down the bed still runs its normal program. A failed sign-in
    # still starts re-authentication.
    await coordinator.async_refresh()
    runner = NightRunner(hass, entry, device, coordinator)
    entry.runtime_data = SleepClimateData(coordinator, runner, device)
    await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)
    # A run in progress (saved) carries on: after a restart, or a reload when the options change.
    await runner.async_restore()
    return True


async def async_unload_entry(hass: HomeAssistant, entry: SleepClimateConfigEntry) -> bool:
    await entry.runtime_data.runner.async_shutdown()
    return await hass.config_entries.async_unload_platforms(entry, PLATFORMS)
