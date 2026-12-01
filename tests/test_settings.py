"""The settings screen's two commands (settings.py): what's set now, and the checked save."""
from __future__ import annotations

from homeassistant.core import HomeAssistant
from homeassistant.helpers import entity_registry as er

from custom_components.sleep_climate.engine import program

from .test_init import entry  # noqa: F401 - the fixture


async def _get(client) -> dict:
    await client.send_json_auto_id({"type": "sleep_climate/settings/get"})
    msg = await client.receive_json()
    assert msg["success"], msg
    return msg["result"]["sleepers"][0]


async def _save(client, entry_id: str, settings: dict) -> dict:  # noqa: F811
    await client.send_json_auto_id({"type": "sleep_climate/settings/save", "entry_id": entry_id, "settings": settings})
    msg = await client.receive_json()
    assert msg["success"], msg
    return msg["result"]


async def test_get(hass: HomeAssistant, entry, hass_ws_client) -> None:  # noqa: F811
    er.async_get(hass).async_get_or_create("ai_task", "anthropic", "t1", suggested_object_id="claude")
    hass.states.async_set("ai_task.claude", "unknown")
    s = await _get(await hass_ws_client(hass))
    assert s["title"] == "Alex" and s["unit"] == "°F" and s["has_fan"] is True
    assert s["settings"]["source"] == "mine" and s["settings"]["popup_to"] == "starter"
    assert s["ai_tasks"] == [{"entity_id": "ai_task.claude", "provider": "Claude (Anthropic)"}]
    assert [st["temp"] for st in s["recommended"]] == [st["temp"] for st in program.preset("warm_air", "°F")]


async def test_save_changes_and_reloads(hass: HomeAssistant, entry, hass_ws_client) -> None:  # noqa: F811
    client = await hass_ws_client(hass)
    s = await _get(client)
    new = dict(s["settings"], source="recommended", length=500, popup=False,
               mornings={"weekday": {"type": "fixed", "time": "06:30"}, "weekend": {"type": "usual"}})
    r = await _save(client, entry.entry_id, new)
    await hass.async_block_till_done()
    assert r["ok"] is True and r["sleeper"]["settings"]["source"] == "recommended"
    assert entry.options["length"] == 500 and entry.options["popup"] is False
    assert entry.options["program_source"] == "recommended" and entry.options["preset"] == "warm_air"
    assert entry.options["mornings"] == {"weekday": {"type": "fixed", "time": "06:30"}, "weekend": {"type": "usual"}}
    assert entry.state.name == "LOADED"  # reloaded with the new settings


async def test_save_own_biorhythm(hass: HomeAssistant, entry, hass_ws_client) -> None:  # noqa: F811
    client = await hass_ws_client(hass)
    s = await _get(client)
    steps = [dict(st, temp=st["temp"] + 1) for st in s["settings"]["program"]]
    r = await _save(client, entry.entry_id, dict(s["settings"], program=steps))
    assert r["ok"] is True
    assert [st["temp"] for st in entry.options["program"]] == [st["temp"] + 1 for st in program.preset("warm_air", "°F")]


async def test_save_refuses_bad_settings(hass: HomeAssistant, entry, hass_ws_client) -> None:  # noqa: F811
    client = await hass_ws_client(hass)
    s = await _get(client)
    before = dict(entry.options)
    bad = dict(s["settings"], length=100, popup_to="people", popup_people=[],
               mornings={"weekday": {"type": "best", "earliest": "07:00", "latest": "06:00"}, "weekend": {"type": "usual"}})
    r = await _save(client, entry.entry_id, bad)
    assert r["ok"] is False and set(r["errors"]) == {"mornings", "limits", "summary"}
    assert dict(entry.options) == before


async def test_ai_biorhythm_needs_an_ai(hass: HomeAssistant, entry, hass_ws_client) -> None:  # noqa: F811
    client = await hass_ws_client(hass)
    s = await _get(client)
    r = await _save(client, entry.entry_id, dict(s["settings"], source="ai"))
    assert r["ok"] is False and "AI task" in r["errors"]["program"]
    hass.states.async_set("ai_task.claude", "unknown")
    r = await _save(client, entry.entry_id, dict(s["settings"], source="ai"))
    assert r["ok"] is True
    assert entry.options["ai_program"] is True and entry.options["ai_task_entity"] == "ai_task.claude"


async def test_admins_only(hass: HomeAssistant, entry, hass_ws_client, hass_read_only_access_token) -> None:  # noqa: F811
    client = await hass_ws_client(hass, hass_read_only_access_token)
    await client.send_json_auto_id({"type": "sleep_climate/settings/get"})
    msg = await client.receive_json()
    assert not msg["success"] and msg["error"]["code"] == "unauthorized"
