"""What the card shows, in one call: tonight's run (or the run if started now), and the bed's entities."""
from __future__ import annotations

from typing import Any

import voluptuous as vol

from homeassistant.components import websocket_api
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers import entity_registry as er
from homeassistant.util import dt as dt_util

from .const import CONF_CLIMATE, CONF_POPUP, CONF_POPUP_PEOPLE, DOMAIN


@callback
def async_setup_websocket(hass: HomeAssistant) -> None:
    websocket_api.async_register_command(hass, ws_card)


def _entities(hass: HomeAssistant, entry) -> dict[str, str]:
    reg = er.async_get(hass)
    return {e.translation_key: e.entity_id for e in er.async_entries_for_config_entry(reg, entry.entry_id)
            if e.translation_key}


@websocket_api.websocket_command({vol.Required("type"): f"{DOMAIN}/card", vol.Required("entity_id"): str})
@callback
def ws_card(hass: HomeAssistant, connection: websocket_api.ActiveConnection, msg: dict[str, Any]) -> None:
    ent = er.async_get(hass).async_get(msg["entity_id"])
    entry = hass.config_entries.async_get_entry(ent.config_entry_id) if ent and ent.platform == DOMAIN else None
    if entry is None or not hasattr(entry, "runtime_data") or entry.state.name != "LOADED":
        connection.send_error(msg["id"], "not_found", "Not a loaded Sleep Climate entity")
        return
    data = entry.runtime_data
    runner, plan = data.runner, data.coordinator.data
    run = runner.run or runner.preview(dt_util.now())
    connection.send_result(msg["id"], {
        "entry_id": entry.entry_id,
        "title": entry.title,
        "climate_entity": entry.options[CONF_CLIMATE],
        "entities": _entities(hass, entry),
        "running": runner.running,
        "index": run.get("index") if runner.running else None,
        "run": {k: run.get(k) for k in ("started", "end", "kind", "summary", "plan_used", "schedule", "normal_schedule",
                                        "why", "changes", "basis", "goal", "away", "note", "note_refs", "note_pending",
                                        "started_by", "ai", "ai_mode", "ai_fallback", "ai_designed", "program_source", "sick")},
        # While the ring says ill: the sick plan is on, or the sleeper went back to their regular plan.
        "sick_plan": data.coordinator.sick_status(dt_util.now()),
        "popup": entry.options.get(CONF_POPUP, True),
        # Who sees the pop-up when nobody in particular started the program (an automation, a voice assistant):
        # these people's logins, or everyone when none are picked.
        "popup_users": [u for u in (
            (hass.states.get(p).attributes.get("user_id") if hass.states.get(p) else None)
            for p in entry.options.get(CONF_POPUP_PEOPLE) or []) if u],
        "plan_computed": plan.get("computed") if plan else None,
        "plan_ok": data.coordinator.last_update_success,
        "unit": hass.config.units.temperature_unit,
        "presets": data.device.remote_presets(),
        "has_fan": data.device.has_fan,
        "device_kind": data.device.kind,
        # "Runs for" without a program: the next wake-up, and the bed's own run timer (a BedJet's minutes left).
        "wake": runner.wake_time(dt_util.now()).isoformat(),
        "timer_entity": data.device.timer_entity(),
    })
