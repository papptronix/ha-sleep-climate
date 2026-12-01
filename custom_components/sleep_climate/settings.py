"""The settings screen (frontend/sleep-climate-settings.js, at /sleep-climate): read and save a sleeper's settings.

Home Assistant's own settings dialog (config_flow.py's options flow, kept as a fallback) has a Submit button on every
page, no Back button and no warning before changes are lost. This screen keeps the changes in the page until Save, so
the page only needs: what's set now (`sleep_climate/settings/get`) and the checked save (`sleep_climate/settings/save`).
Both are for administrators only, like the options flow.
"""
from __future__ import annotations

from typing import Any

import voluptuous as vol

from homeassistant.components import websocket_api
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers import entity_registry as er

from .const import (
    CONF_AI_PROGRAM,
    CONF_AI_TASK,
    CONF_CLIMATE,
    CONF_FAN_MAX,
    CONF_FAN_MIN,
    CONF_LENGTH,
    CONF_MORNINGS,
    CONF_POPUP,
    CONF_POPUP_PEOPLE,
    CONF_POPUP_TO,
    CONF_PRESET,
    CONF_PROGRAM,
    CONF_PROGRAM_SOURCE,
    CONF_ROOM_SENSOR,
    CONF_TEMP_MAX,
    CONF_TEMP_MIN,
    DEFAULT_FAN_RANGE,
    DEFAULT_LENGTH,
    DOMAIN,
)
from .engine import program

RULES = ("best", "usual", "sleep_target", "fixed")
KINDS = ("weekday", "weekend")


@callback
def async_setup_settings(hass: HomeAssistant) -> None:
    websocket_api.async_register_command(hass, ws_get)
    websocket_api.async_register_command(hass, ws_save)


def _entries(hass: HomeAssistant):
    return [e for e in hass.config_entries.async_entries(DOMAIN) if e.state.name == "LOADED"]


def _sleeper(hass: HomeAssistant, entry) -> dict[str, Any]:
    from .config_flow import _has_fan, _provider, _recommended

    o = entry.options
    ai_tasks = sorted(hass.states.async_entity_ids("ai_task"))
    kind = o.get(CONF_PRESET) or _recommended(hass, o[CONF_CLIMATE])
    unit = hass.config.units.temperature_unit
    source = "ai" if o.get(CONF_AI_PROGRAM) and ai_tasks else (o.get(CONF_PROGRAM_SOURCE) or "mine")
    switch = er.async_get(hass).async_get_entity_id("switch", DOMAIN, f"{entry.unique_id}_night_program")
    return {
        "entry_id": entry.entry_id,
        "title": entry.title,
        "switch": switch,
        "unit": unit,
        "has_fan": _has_fan(hass, o[CONF_CLIMATE], o[CONF_PROGRAM]),
        "recommended": program.preset(kind, unit),
        "ai_tasks": [{"entity_id": t, "provider": _provider(hass, t)} for t in ai_tasks],
        "settings": {
            "source": source,
            CONF_PROGRAM: o[CONF_PROGRAM],
            CONF_MORNINGS: o.get(CONF_MORNINGS) or {},
            CONF_LENGTH: o.get(CONF_LENGTH, DEFAULT_LENGTH),
            CONF_ROOM_SENSOR: o.get(CONF_ROOM_SENSOR),
            CONF_TEMP_MIN: o.get(CONF_TEMP_MIN),
            CONF_TEMP_MAX: o.get(CONF_TEMP_MAX),
            CONF_FAN_MIN: o.get(CONF_FAN_MIN, DEFAULT_FAN_RANGE[0]),
            CONF_FAN_MAX: o.get(CONF_FAN_MAX, DEFAULT_FAN_RANGE[1]),
            CONF_POPUP: o.get(CONF_POPUP, True),
            CONF_POPUP_TO: o.get(CONF_POPUP_TO) or ("people" if o.get(CONF_POPUP_PEOPLE) else "starter"),
            CONF_POPUP_PEOPLE: o.get(CONF_POPUP_PEOPLE) or [],
            CONF_AI_TASK: o.get(CONF_AI_TASK),
        },
    }


@websocket_api.websocket_command({vol.Required("type"): f"{DOMAIN}/settings/get"})
@websocket_api.require_admin
@callback
def ws_get(hass: HomeAssistant, connection: websocket_api.ActiveConnection, msg: dict[str, Any]) -> None:
    connection.send_result(msg["id"], {"sleepers": [_sleeper(hass, e) for e in _entries(hass)]})


def _hhmm(v: Any) -> str:
    return str(v or "")[:5]


def _check(hass: HomeAssistant, entry, s: dict[str, Any]) -> tuple[dict[str, Any], dict[str, str]]:
    """The page's settings as options, and what's wrong ({section: message}); options untouched if anything is."""
    from .config_flow import _has_fan, _recommended

    o = dict(entry.options)
    errors: dict[str, str] = {}
    unit = hass.config.units.temperature_unit
    ai_tasks = sorted(hass.states.async_entity_ids("ai_task"))
    # Night program
    source = s.get("source") or "mine"
    if source == "recommended":
        kind = o.get(CONF_PRESET) or _recommended(hass, o[CONF_CLIMATE])
        o.update({CONF_PROGRAM: program.preset(kind, unit), CONF_PRESET: kind, CONF_PROGRAM_SOURCE: "recommended",
                  CONF_AI_PROGRAM: False})
    elif source == "mine":
        has_fan = _has_fan(hass, o[CONF_CLIMATE], o[CONF_PROGRAM])
        try:
            steps = [{"key": st["key"], "temp": float(st["temp"]),
                      "fan": int(st["fan"]) if has_fan and st.get("fan") is not None else None,
                      "minutes": None if st["key"] == "late" else int(st.get("minutes") or 0)}
                     for st in s.get(CONF_PROGRAM) or []]
            for st in steps:
                if st["temp"].is_integer():
                    st["temp"] = int(st["temp"])
            o.update({CONF_PROGRAM: program.validate(steps), CONF_PROGRAM_SOURCE: "mine", CONF_AI_PROGRAM: False})
        except (KeyError, TypeError, ValueError) as err:
            errors["program"] = f"Your biorhythm: {err}"
    elif source == "ai":
        if not ai_tasks:
            errors["program"] = "The AI biorhythm needs an AI task in Home Assistant."
        else:
            o[CONF_AI_PROGRAM] = True
    # Mornings
    mornings = {}
    for kind in KINDS:
        r = (s.get(CONF_MORNINGS) or {}).get(kind) or {}
        typ = r.get("type") if r.get("type") in RULES else "usual"
        if typ == "fixed":
            if not r.get("time"):
                errors["mornings"] = f"{kind.title()}s: pick the wake-up time."
            mornings[kind] = {"type": "fixed", "time": _hhmm(r.get("time"))}
        elif typ == "usual":
            mornings[kind] = {"type": "usual"}
        else:
            lo, hi = _hhmm(r.get("earliest")), _hhmm(r.get("latest"))
            if not lo or not hi or lo >= hi:
                errors["mornings"] = f"{kind.title()}s: the earliest time must come before the latest."
            mornings[kind] = {"type": typ, "earliest": lo, "latest": hi}
    o[CONF_MORNINGS] = mornings
    # Limits
    try:
        length = int(s.get(CONF_LENGTH) or DEFAULT_LENGTH)
        if not 240 <= length <= 720:
            raise ValueError
        o[CONF_LENGTH] = length
    except (TypeError, ValueError):
        errors["limits"] = "The night length must be 240-720 minutes."
    for k in (CONF_TEMP_MIN, CONF_TEMP_MAX):
        v = s.get(k)
        if v in (None, ""):
            o.pop(k, None)
        else:
            o[k] = float(v)
    if o.get(CONF_TEMP_MIN) is not None and o.get(CONF_TEMP_MAX) is not None and o[CONF_TEMP_MIN] >= o[CONF_TEMP_MAX]:
        errors["limits"] = "The coolest temperature must be below the warmest."
    if s.get(CONF_FAN_MIN) is not None and s.get(CONF_FAN_MAX) is not None:
        lo, hi = int(s[CONF_FAN_MIN]), int(s[CONF_FAN_MAX])
        if not 0 <= lo <= hi <= 100:
            errors["limits"] = "The fan range must be 0-100%, lowest first."
        o[CONF_FAN_MIN], o[CONF_FAN_MAX] = lo, hi
    if s.get(CONF_ROOM_SENSOR):
        o[CONF_ROOM_SENSOR] = s[CONF_ROOM_SENSOR]
    else:
        o.pop(CONF_ROOM_SENSOR, None)
    # Pop-up and AI
    o[CONF_POPUP] = bool(s.get(CONF_POPUP, True))
    o[CONF_POPUP_TO] = "people" if s.get(CONF_POPUP_TO) == "people" else "starter"
    people = [p for p in s.get(CONF_POPUP_PEOPLE) or [] if isinstance(p, str)]
    if o[CONF_POPUP_TO] == "people":
        if not people:
            errors["summary"] = "Pick at least one person to show the pop-up to."
        o[CONF_POPUP_PEOPLE] = people
    else:
        o.pop(CONF_POPUP_PEOPLE, None)
    task = s.get(CONF_AI_TASK)
    if task and task in ai_tasks:
        o[CONF_AI_TASK] = task
    elif o.get(CONF_AI_PROGRAM) and ai_tasks:
        o[CONF_AI_TASK] = ai_tasks[0]  # the AI biorhythm needs one: the one there is
    else:
        o.pop(CONF_AI_TASK, None)
    return o, errors


@websocket_api.websocket_command({vol.Required("type"): f"{DOMAIN}/settings/save", vol.Required("entry_id"): str,
                                  vol.Required("settings"): dict})
@websocket_api.require_admin
@callback
def ws_save(hass: HomeAssistant, connection: websocket_api.ActiveConnection, msg: dict[str, Any]) -> None:
    entry = hass.config_entries.async_get_entry(msg["entry_id"])
    if entry is None or entry.domain != DOMAIN:
        connection.send_error(msg["id"], "not_found", "No such sleeper")
        return
    options, errors = _check(hass, entry, msg["settings"])
    if errors:
        connection.send_result(msg["id"], {"ok": False, "errors": errors})
        return
    if options != dict(entry.options):
        hass.config_entries.async_update_entry(entry, options=options)
        hass.config_entries.async_schedule_reload(entry.entry_id)  # as saving HA's own settings does
    connection.send_result(msg["id"], {"ok": True, "sleeper": _sleeper(hass, entry)})
