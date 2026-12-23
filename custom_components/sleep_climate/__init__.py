"""Sleep Climate: a bed heater or cooler that follows a night program, adjusted each night from your Oura ring."""
from __future__ import annotations

from dataclasses import dataclass
import datetime as dt
import hashlib
import logging
import random
from pathlib import Path

from homeassistant.config_entries import ConfigEntry
from homeassistant.const import Platform
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers import config_entry_oauth2_flow, config_validation as cv, entity_registry as er
from homeassistant.helpers.event import async_call_later, async_track_time_interval
from homeassistant.helpers.typing import ConfigType
from homeassistant.util import dt as dt_util

from .const import CONF_AI_TASK, CONF_CLIMATE, CONF_HVAC_MODE, DOMAIN
from .coordinator import PlanCoordinator, integration_version
from .devices import ClimateBed, device_for
from .oura import OuraClient
from .runner import NightRunner
from .services import async_setup_services
from .studies import StudyLibrary
from .websocket import async_setup_websocket

_LOGGER = logging.getLogger(__name__)
PLATFORMS = [Platform.SENSOR, Platform.SWITCH]
CONFIG_SCHEMA = cv.config_entry_only_config_schema(DOMAIN)
CARD = Path(__file__).parent / "frontend" / "sleep-climate-card.js"
CARD_URL = f"/{DOMAIN}/sleep-climate-card.js"


# A few minutes after startup (a random delay, so installs restarted together don't all ask PubMed at once), then
# every 12 h: the study library is refreshed when due (weekly).
STUDIES_FIRST_S = (120, 1200)
STUDIES_EVERY = dt.timedelta(hours=12)


async def async_setup(hass: HomeAssistant, config: ConfigType) -> bool:
    studies = StudyLibrary(hass)
    await studies.async_load()
    hass.data.setdefault(DOMAIN, {})["studies"] = studies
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


@callback
def _remove_sick_switch(hass: HomeAssistant, entry: ConfigEntry) -> None:
    """Up to 0.7 the sick plan had a switch and a setting. It is always automatic now: neither is left behind."""
    reg = er.async_get(hass)
    old = reg.async_get_entity_id("switch", DOMAIN, f"{entry.unique_id or entry.entry_id}_sick_plan")
    if old:
        reg.async_remove(old)
    if "sick_auto" in entry.options:
        hass.config_entries.async_update_entry(
            entry, options={k: v for k, v in entry.options.items() if k != "sick_auto"})


async def async_setup_entry(hass: HomeAssistant, entry: SleepClimateConfigEntry) -> bool:
    _remove_sick_switch(hass, entry)
    implementation = await config_entry_oauth2_flow.async_get_config_entry_implementation(hass, entry)
    session = config_entry_oauth2_flow.OAuth2Session(hass, entry, implementation)
    device = device_for(hass, entry.options[CONF_CLIMATE], entry.options.get(CONF_HVAC_MODE))
    oura = OuraClient(session, agent=f"SleepClimate/{integration_version()}")
    coordinator = PlanCoordinator(hass, entry, oura, device)
    await coordinator.async_load_history()
    runner = NightRunner(hass, entry, device, coordinator)
    entry.runtime_data = SleepClimateData(coordinator, runner, device)
    # A run in progress (saved) carries on first: after a restart, or a reload when the options change. It mustn't
    # wait for Oura (a night's steps are due whether Oura answers or not).
    await runner.async_restore()
    try:
        # Not async_config_entry_first_refresh: with Oura down the bed still runs its normal program. A failed
        # sign-in still starts re-authentication.
        await coordinator.async_refresh()
        await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)
    except BaseException:
        await runner.async_shutdown()
        raise

    @callback
    def refresh_studies(_now: dt.datetime | None = None) -> None:
        studies: StudyLibrary = hass.data[DOMAIN]["studies"]
        ai = entry.options.get(CONF_AI_TASK)
        if studies.due(dt_util.utcnow()) or (ai and studies.needs_gists()):
            entry.async_create_background_task(hass, studies.async_refresh(ai), f"{DOMAIN} studies")

    entry.async_on_unload(async_call_later(hass, random.uniform(*STUDIES_FIRST_S), refresh_studies))
    entry.async_on_unload(async_track_time_interval(hass, refresh_studies, STUDIES_EVERY))
    return True


async def async_unload_entry(hass: HomeAssistant, entry: SleepClimateConfigEntry) -> bool:
    await entry.runtime_data.runner.async_shutdown()
    return await hass.config_entries.async_unload_platforms(entry, PLATFORMS)
