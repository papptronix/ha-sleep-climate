"""Setup: sign in to Oura, then pick the bed device and how mornings end. Options: the program and limits."""
from __future__ import annotations

import logging
from typing import Any

from aiohttp import ClientError
import voluptuous as vol

from homeassistant.components.climate import ATTR_HVAC_MODES, DOMAIN as CLIMATE_DOMAIN
from homeassistant.config_entries import ConfigFlowResult, OptionsFlow as OptionsFlow_
from homeassistant.core import HomeAssistant, callback
from homeassistant.data_entry_flow import section
from homeassistant.helpers import config_entry_oauth2_flow, entity_registry as er
from homeassistant.helpers.selector import (
    BooleanSelector,
    EntitySelector,
    EntitySelectorConfig,
    NumberSelector,
    NumberSelectorConfig,
    NumberSelectorMode,
    SelectSelector,
    SelectSelectorConfig,
    SelectSelectorMode,
    TextSelector,
    TimeSelector,
)
from homeassistant.util import dt as dt_util

from .const import (
    CONF_AI_PROGRAM,
    CONF_AI_TASK,
    CONF_AWAY,
    CONF_CLIMATE,
    CONF_FAN_MAX,
    CONF_FAN_MIN,
    CONF_GOAL,
    CONF_GOAL_SINCE,
    CONF_HVAC_MODE,
    CONF_LENGTH,
    CONF_MORNINGS,
    CONF_NAME,
    CONF_POPUP,
    CONF_POPUP_PEOPLE,
    CONF_POPUP_TO,
    CONF_PRESET,
    CONF_MY_PROGRAM,
    CONF_PROGRAM_SOURCE,
    CONF_PROGRAM,
    CONF_ROOM_SENSOR,
    CONF_TEMP_MAX,
    CONF_TEMP_MIN,
    DEFAULT_FAN_RANGE,
    DEFAULT_LENGTH,
    DOMAIN,
    OAUTH2_SCOPES,
    RULES,
)
from .devices import device_for, preferred_hvac_mode
from .engine import program
from .engine.away import HERE_WHEN_ON
from .engine.goal import GOALS
from .oura import OuraClient, OuraError

KINDS = ("weekday", "weekend")
DEFAULT_TIMES = {"weekday": ("06:00", "07:00"), "weekend": ("07:30", "09:00")}
DEFAULT_FAN = 35


def _num(v: float) -> float | int:
    v = float(v)
    return int(v) if v.is_integer() else v


def _program_schema(steps: list[dict[str, Any]], unit: str, has_fan: bool) -> dict:
    """The normal program as a form: one section per phase (temperature, fan if the bed has one, minutes)."""
    lo, hi, step = (4, 50, 0.5) if unit == "°C" else (40, 120, 1)
    schema: dict = {}
    for s in steps:
        fields: dict = {vol.Required("temp", default=s["temp"]): NumberSelector(NumberSelectorConfig(
            min=lo, max=hi, step=step, unit_of_measurement=unit, mode=NumberSelectorMode.BOX))}
        if has_fan:
            fan = s.get("fan")
            fields[vol.Required("fan", default=DEFAULT_FAN if fan is None else fan)] = NumberSelector(NumberSelectorConfig(
                min=0, max=100, step=5, unit_of_measurement="%", mode=NumberSelectorMode.BOX))
        if s["key"] != "late":
            fields[vol.Required("minutes", default=s.get("minutes") or 0)] = NumberSelector(NumberSelectorConfig(
                min=0, max=600, step=1, unit_of_measurement="min", mode=NumberSelectorMode.BOX))
        schema[vol.Required(s["key"])] = section(vol.Schema(fields), {"collapsed": False})
    return schema


def _program(user: dict[str, Any], has_fan: bool) -> list[dict[str, Any]]:
    """The form's answers as a program (raises ValueError if it doesn't make sense)."""
    steps = []
    for key in program.PHASES:
        v = user[key]
        steps.append({
            "key": key,
            "temp": _num(v["temp"]),
            "fan": int(v["fan"]) if has_fan and v.get("fan") is not None else None,
            "minutes": None if key == "late" else int(v.get("minutes") or 0),
        })
    return program.validate(steps)


def _registry_name(hass: HomeAssistant, entity_id: str) -> str:
    """An entity's name without its state (an offline BedJet's sensor has none): device name + entity name."""
    from homeassistant.helpers import device_registry as dr

    e = er.async_get(hass).async_get(entity_id)
    if not e:
        return entity_id
    own = e.name or e.original_name
    d = dr.async_get(hass).async_get(e.device_id) if e.device_id else None
    dev = (d.name_by_user or d.name) if d else None
    return " ".join(x for x in (dev, own) if x) or entity_id


def _room_state(hass: HomeAssistant, o: dict[str, Any]) -> str:
    """Which bedroom sensor counts and what it reads now, for the Limits page: the one picked there, else the bed's
    own (a BedJet's ambient temperature), else a hint to pick one."""
    picked = o.get(CONF_ROOM_SENSOR)
    entity = picked or device_for(hass, o[CONF_CLIMATE]).room_sensor()
    if not entity:
        return ("No room sensor found on the bed: pick a bedroom temperature sensor below to let a cool or warm "
                "bedroom count.")
    st = hass.states.get(entity)
    name = (st.attributes.get("friendly_name") if st else None) or _registry_name(hass, entity)
    try:
        now = f"{round(float(st.state)):g} {st.attributes.get('unit_of_measurement') or ''}".strip() if st else None
    except ValueError:
        now = None
    reading = f"{now} now" if now else "no reading right now (the bed may be offline)"
    return (f"Bedroom temperature from {name}: {reading}." if picked
            else f"Bedroom temperature from the bed's own sensor, {name}: {reading}. Pick another below to use it instead.")


PROVIDERS = {  # integration -> who gets the data
    "anthropic": "Claude (Anthropic)", "openai_conversation": "ChatGPT (OpenAI)",
    "google_generative_ai_conversation": "Gemini (Google)", "ollama": "Ollama (your own server)",
    "openrouter": "OpenRouter", "mistral": "Mistral AI", "azure_openai_conversation": "Azure OpenAI",
}


def _provider(hass: HomeAssistant, ai_task: str | None) -> str:
    """Who an AI task sends its requests to, in words (its integration), e.g. "Claude (Anthropic)"."""
    e = er.async_get(hass).async_get(ai_task) if ai_task else None
    if e is None:
        return f"the AI provider behind {ai_task}"
    return PROVIDERS.get(e.platform) or f"the AI provider of the {e.platform.replace('_', ' ').title()} integration"


def _recommended(hass: HomeAssistant, entity_id: str) -> str:
    """The recommended program (engine/program.py PRESETS) that fits the bed: heated air for beds that blow air (they
    have a fan), a cooled pad or cover for beds without one that can cool, else heated air."""
    if device_for(hass, entity_id).has_fan:
        return "warm_air"
    st = hass.states.get(entity_id)
    modes = (st.attributes.get(ATTR_HVAC_MODES) if st else None) or []
    return "cool_pad" if any(m in modes for m in ("cool", "heat_cool", "auto")) else "warm_air"


def _has_fan(hass: HomeAssistant, entity_id: str, steps: list[dict[str, Any]] | None = None) -> bool:
    """Whether to ask for fan speeds: the device has a fan, or (while it can't be reached) the program already has
    them."""
    return device_for(hass, entity_id).has_fan or bool(steps) and all(s.get("fan") is not None for s in steps)


def _hhmm(value: str) -> str:
    return value[:5]


def _mornings_schema(current: dict[str, Any] | None) -> dict:
    schema: dict = {}
    for kind in KINDS:
        rule = (current or {}).get(kind) or {}
        lo, hi = DEFAULT_TIMES[kind]
        schema[vol.Required(f"{kind}_rule", default=rule.get("type", "best"))] = SelectSelector(
            SelectSelectorConfig(options=RULES, translation_key="rule", mode=SelectSelectorMode.DROPDOWN))
        schema[vol.Required(f"{kind}_earliest", default=rule.get("earliest", lo))] = TimeSelector()
        schema[vol.Required(f"{kind}_latest", default=rule.get("latest", rule.get("time", hi)))] = TimeSelector()
    return schema


def _mornings(user: dict[str, Any]) -> dict[str, Any]:
    out = {}
    for kind in KINDS:
        typ, lo, hi = user[f"{kind}_rule"], _hhmm(user[f"{kind}_earliest"]), _hhmm(user[f"{kind}_latest"])
        if typ == "fixed":
            out[kind] = {"type": "fixed", "time": hi}
        elif typ == "usual":
            out[kind] = {"type": "usual"}
        else:
            out[kind] = {"type": typ, "earliest": lo, "latest": hi}
    return out


def _check_mornings(user: dict[str, Any]) -> dict[str, str]:
    errors = {}
    for kind in KINDS:
        if user[f"{kind}_rule"] in ("best", "sleep_target") and _hhmm(user[f"{kind}_earliest"]) >= _hhmm(user[f"{kind}_latest"]):
            errors[f"{kind}_latest"] = "window"
    return errors


AWAY_DOMAINS = ["person", "device_tracker", "input_boolean", "switch", "binary_sensor", "calendar", "schedule"]


def _away_problem(hass: HomeAssistant, entity_id: str) -> str | None:
    """Why an entity can't say when the sleeper is away: a sensor of another kind (a motion sensor is off all night at home
    too), or one without a history (the nights are read from it)."""
    st = hass.states.get(entity_id)
    kind = st.attributes.get("device_class") if st else None
    if entity_id.startswith("binary_sensor.") and kind and kind not in HERE_WHEN_ON:
        return "away_kind"
    if "recorder" in hass.config.components:
        from homeassistant.components.recorder import is_entity_recorded

        if not is_entity_recorded(hass, entity_id):
            return "away_history"
    return None


NO_GOAL = "none"  # the goal page's first choice (not saved: no goal set)
SOURCE = "source"  # the night program choice: "recommended", "mine" (your biorhythm), "ai" (CONF_AI_PROGRAM)


class OAuth2FlowHandler(config_entry_oauth2_flow.AbstractOAuth2FlowHandler, domain=DOMAIN):
    DOMAIN = DOMAIN
    VERSION = 1

    def __init__(self) -> None:
        super().__init__()
        self._oauth: dict[str, Any] = {}
        self._title = ""
        self._options: dict[str, Any] = {}

    @property
    def logger(self) -> logging.Logger:
        return logging.getLogger(__name__)

    @property
    def extra_authorize_data(self) -> dict[str, Any]:
        return {"scope": " ".join(OAUTH2_SCOPES)}

    async def async_oauth_create_entry(self, data: dict[str, Any]) -> ConfigFlowResult:
        """Signed in to Oura: one sleeper per Oura account; then the bed."""
        try:
            user_id = await OuraClient(_TokenSession(self.hass, data["token"])).user_id()  # type: ignore[arg-type]
        except (OuraError, ClientError, KeyError):
            return self.async_abort(reason="cannot_connect")
        await self.async_set_unique_id(user_id)
        if self.source == "reauth":
            self._abort_if_unique_id_mismatch(reason="wrong_account")
            return self.async_update_reload_and_abort(self._get_reauth_entry(), data_updates=data)
        self._abort_if_unique_id_configured()
        self._oauth = data
        return await self.async_step_bed()

    async def async_step_bed(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        errors: dict[str, str] = {}
        if user_input is not None:
            errors = _check_mornings(user_input)
            if not errors:
                entity = user_input[CONF_CLIMATE]
                unit = self.hass.config.units.temperature_unit
                kind = _recommended(self.hass, entity)
                choice = user_input.get(SOURCE) or "recommended"
                options = {
                    CONF_CLIMATE: entity,
                    CONF_PRESET: kind,
                    CONF_PROGRAM_SOURCE: choice,
                    CONF_PROGRAM: program.preset(kind, unit),
                    CONF_MORNINGS: _mornings(user_input),
                    CONF_LENGTH: DEFAULT_LENGTH,
                    CONF_FAN_MIN: DEFAULT_FAN_RANGE[0],
                    CONF_FAN_MAX: DEFAULT_FAN_RANGE[1],
                }
                state = self.hass.states.get(entity)
                options[CONF_HVAC_MODE] = (
                    "heat" if _is_bedjet(self.hass, entity)
                    else preferred_hvac_mode(list((state.attributes.get(ATTR_HVAC_MODES) if state else None) or []))
                )
                self._title, self._options = user_input[CONF_NAME], options
                if choice == "recommended":  # ready: the research-based program, changeable any time
                    return self.async_create_entry(title=self._title, data=self._oauth, options=options)
                return await self.async_step_program()
        schema = {
            vol.Required(CONF_NAME): TextSelector(),
            vol.Required(CONF_CLIMATE): EntitySelector(EntitySelectorConfig(domain=CLIMATE_DOMAIN)),
            vol.Required(SOURCE, default="recommended"): SelectSelector(SelectSelectorConfig(
                options=["recommended", "mine"], translation_key="start_program", mode=SelectSelectorMode.LIST)),
            **_mornings_schema(None),
        }
        return self.async_show_form(step_id="bed", data_schema=vol.Schema(schema), errors=errors)

    async def async_step_program(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        """The sleeper's own program, unchanged: what their bed runs on an ordinary night (a BedJet biorhythm, a
        Sleepme schedule, ...). Starts from the recommended program."""
        o = self._options
        unit = self.hass.config.units.temperature_unit
        has_fan = _has_fan(self.hass, o[CONF_CLIMATE])
        errors: dict[str, str] = {}
        if user_input is not None:
            try:
                o[CONF_PROGRAM] = _program(user_input, has_fan)
            except ValueError:
                errors["base"] = "program"
            else:
                return self.async_create_entry(title=self._title, data=self._oauth, options=o)
        return self.async_show_form(
            step_id="program", data_schema=vol.Schema(_program_schema(o[CONF_PROGRAM], unit, has_fan)), errors=errors,
            description_placeholders={"name": self._title})

    async def async_step_reauth(self, entry_data: dict[str, Any]) -> ConfigFlowResult:
        return await self.async_step_reauth_confirm()

    async def async_step_reauth_confirm(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        if user_input is None:
            return self.async_show_form(step_id="reauth_confirm")
        return await self.async_step_user()

    @staticmethod
    @callback
    def async_get_options_flow(config_entry):
        return OptionsFlow()


def _is_bedjet(hass, entity_id: str) -> bool:
    e = er.async_get(hass).async_get(entity_id)
    return bool(e and e.platform == "bedjet")


class _TokenSession:
    """Just enough of an OAuth2Session for one request with a token we've just been given."""

    def __init__(self, hass, token: dict[str, Any]) -> None:
        from homeassistant.helpers.aiohttp_client import async_get_clientsession

        self._http = async_get_clientsession(hass)
        self._token = token

    async def async_request(self, method: str, url: str, **kwargs):
        headers = {**kwargs.pop("headers", {}), "authorization": f"Bearer {self._token['access_token']}"}
        return await self._http.request(method, url, headers=headers, **kwargs)


class OptionsFlow(OptionsFlow_):
    """Settings: the night program, how mornings end, limits, pop-up and AI.

    HA's settings dialog has no Back button, so submitting a page saves it at once (the sleeper reloads with it) and
    brings you back to the menu; close the dialog when you're done. Nothing waits for a final save."""

    _ai_task: str | None = None
    _saved: str = ""

    @property
    def _o(self) -> dict[str, Any]:
        return dict(self.config_entry.options)

    async def async_step_init(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        return self.async_show_menu(step_id="init", menu_options=["program", "goal", "mornings", "limits", "away", "summary"],
                                    description_placeholders={"saved": self._saved})

    async def _save(self, part: str, whole: dict[str, Any] | None = None, **changes: Any) -> ConfigFlowResult:
        """Save a page (`changes` on top of the settings, or the `whole` settings when the page removes some) and go
        back to the menu."""
        new = whole if whole is not None else {**self.config_entry.options, **changes}
        if new != dict(self.config_entry.options):
            self.hass.config_entries.async_update_entry(self.config_entry, options=new)
            self.hass.config_entries.async_schedule_reload(self.config_entry.entry_id)
            self._saved = f"✓ {part} saved."
        else:
            self._saved = ""
        return await self.async_step_init()

    async def async_step_program(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        """The night program, one choice: the recommended program (from the studies), your own biorhythm (the next
        page), or the AI biorhythm (a whole night designed by the AI from your Oura data; offered once an AI task is
        set up). The first two are fine-tuned each night from Oura; the program in use is the AI's fallback."""
        o = self._o
        ai_tasks = sorted(self.hass.states.async_entity_ids("ai_task"))
        if user_input is not None:
            src = user_input.get(SOURCE)
            if src == "mine":
                return await self.async_step_biorhythm()
            if src == "recommended":
                kind = o.get(CONF_PRESET) or _recommended(self.hass, o[CONF_CLIMATE])
                # Your biorhythm, kept for when you come back to it: the program in use if that is yours (a copy
                # stored earlier may be older), else the one stored when you left it.
                mine = (o[CONF_PROGRAM] if (o.get(CONF_PROGRAM_SOURCE) or "mine") == "mine"
                        else o.get(CONF_MY_PROGRAM))
                return await self._save("Night program", **{
                    CONF_PROGRAM: program.preset(kind, self.hass.config.units.temperature_unit), CONF_PRESET: kind,
                    CONF_PROGRAM_SOURCE: "recommended", CONF_AI_PROGRAM: False,
                    **({CONF_MY_PROGRAM: mine} if mine else {})})
            if src == "ai" and ai_tasks:
                self._ai_task = o.get(CONF_AI_TASK) if o.get(CONF_AI_TASK) in ai_tasks else ai_tasks[0]
                if o.get(CONF_AI_PROGRAM):
                    return await self.async_step_init()  # already on
                return await self.async_step_ai_confirm()  # a warning first: the data goes to the AI provider
        current = "ai" if o.get(CONF_AI_PROGRAM) and ai_tasks else (o.get(CONF_PROGRAM_SOURCE) or "mine")
        schema = {vol.Required(SOURCE, default=current): SelectSelector(SelectSelectorConfig(
            options=["recommended", "mine", *(["ai"] if ai_tasks else [])], translation_key=SOURCE,
            mode=SelectSelectorMode.LIST))}
        return self.async_show_form(
            step_id="program", data_schema=vol.Schema(schema),
            description_placeholders={"name": self.config_entry.title, "ai_state": "" if ai_tasks else (
                "\n\nThe AI biorhythm appears here once an AI is set up in Home Assistant: add an AI provider with an "
                "AI task (OpenAI, Anthropic, Google Gemini, Ollama, ...) under Settings > Devices & services.")})

    async def async_step_ai_confirm(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        """Turning the AI biorhythm on: say plainly that the sleeper's Oura data goes to the AI provider, which one,
        and what exactly; on only after a yes."""
        return self.async_show_menu(step_id="ai_confirm", menu_options=["ai_on", "init"],
                                    description_placeholders={"provider": _provider(self.hass, self._ai_task),
                                                              "name": self.config_entry.title})

    async def async_step_ai_on(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        return await self._save("Night program (AI biorhythm)", **{CONF_AI_PROGRAM: True, CONF_AI_TASK: self._ai_task})

    async def async_step_biorhythm(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        """Your own biorhythm, phase by phase: what your bed runs on an ordinary night."""
        o = self._o
        unit = self.hass.config.units.temperature_unit
        has_fan = _has_fan(self.hass, o[CONF_CLIMATE], o[CONF_PROGRAM])
        errors: dict[str, str] = {}
        if user_input is not None:
            try:
                steps = _program(user_input, has_fan)
            except ValueError:
                errors["base"] = "program"
            else:
                return await self._save("Your biorhythm", **{CONF_PROGRAM: steps, CONF_PROGRAM_SOURCE: "mine",
                                                             CONF_MY_PROGRAM: steps, CONF_AI_PROGRAM: False})
        # Coming back from the recommended program: your own steps, as you left them.
        shown = (o[CONF_PROGRAM] if (o.get(CONF_PROGRAM_SOURCE) or "mine") == "mine"
                 else o.get(CONF_MY_PROGRAM) or o[CONF_PROGRAM])
        return self.async_show_form(
            step_id="biorhythm", data_schema=vol.Schema(_program_schema(shown, unit, has_fan)),
            errors=errors, description_placeholders={"name": self.config_entry.title})

    async def async_step_goal(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        """What matters most to the sleeper (engine/goal.py), or nothing in particular. How it goes is measured from the
        day it is set; choosing the same one again changes nothing."""
        o = self._o
        current = o.get(CONF_GOAL) or NO_GOAL
        if user_input is not None:
            picked = user_input.get(CONF_GOAL) or NO_GOAL
            if picked != current:
                o.pop(CONF_GOAL, None)
                o.pop(CONF_GOAL_SINCE, None)
                if picked != NO_GOAL:
                    o.update({CONF_GOAL: picked, CONF_GOAL_SINCE: dt_util.now().date().isoformat()})
            return await self._save("Goal", o)
        return self.async_show_form(
            step_id="goal", description_placeholders={"name": self.config_entry.title},
            data_schema=vol.Schema({vol.Required(CONF_GOAL, default=current): SelectSelector(SelectSelectorConfig(
                options=[NO_GOAL, *GOALS], translation_key="goal", mode=SelectSelectorMode.LIST))}))

    async def async_step_mornings(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        o = self._o
        errors: dict[str, str] = {}
        if user_input is not None:
            errors = _check_mornings(user_input)
            if not errors:
                return await self._save("Mornings", **{CONF_MORNINGS: _mornings(user_input)})
        return self.async_show_form(step_id="mornings", data_schema=vol.Schema(_mornings_schema(o.get(CONF_MORNINGS))),
                                    errors=errors)

    async def async_step_away(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        """What says that the sleeper is away: those nights aren't used (engine/away.py). Empty: every night counts."""
        o = self._o
        errors: dict[str, str] = {}
        if user_input is not None:
            picked = user_input.get(CONF_AWAY)
            o.pop(CONF_AWAY, None)
            if picked:
                o[CONF_AWAY] = picked
                if problem := _away_problem(self.hass, picked):
                    errors[CONF_AWAY] = problem
            if not errors:
                return await self._save("Nights away", o)
        return self.async_show_form(
            step_id="away", errors=errors, description_placeholders={"name": self.config_entry.title},
            data_schema=vol.Schema({vol.Optional(CONF_AWAY, description={"suggested_value": o.get(CONF_AWAY)}): EntitySelector(
                EntitySelectorConfig(domain=AWAY_DOMAINS))}))

    async def async_step_summary(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        """The pop-up when a program starts and the AI task (for the AI note and the AI biorhythm). Without any AI
        task in Home Assistant the AI field is greyed out, with a note on what to set up."""
        o = self._o
        has_ai = bool(self.hass.states.async_entity_ids("ai_task"))
        errors: dict[str, str] = {}
        if user_input is not None:
            new = {**o, CONF_POPUP: bool(user_input.get(CONF_POPUP, True)),
                   CONF_POPUP_TO: user_input.get(CONF_POPUP_TO) or "starter"}
            for k in (CONF_AI_TASK, CONF_POPUP_PEOPLE):
                if user_input.get(k):
                    new[k] = user_input[k]
                else:
                    new.pop(k, None)
            if new[CONF_POPUP_TO] == "starter":
                new.pop(CONF_POPUP_PEOPLE, None)
            elif not new.get(CONF_POPUP_PEOPLE):
                errors[CONF_POPUP_PEOPLE] = "pick_people"
            if new.get(CONF_AI_PROGRAM) and not new.get(CONF_AI_TASK):
                errors[CONF_AI_TASK] = "ai_program_needs_task"  # the AI biorhythm is on (Night program)
            if not errors:
                return await self._save("Pop-up and AI", new)
            o = new
        popup_to = o.get(CONF_POPUP_TO) or ("people" if o.get(CONF_POPUP_PEOPLE) else "starter")
        schema = {
            vol.Required(CONF_POPUP, default=o.get(CONF_POPUP, True)): BooleanSelector(),
            vol.Required(CONF_POPUP_TO, default=popup_to): SelectSelector(SelectSelectorConfig(
                options=["starter", "people"], translation_key="popup_to", mode=SelectSelectorMode.LIST)),
            vol.Optional(CONF_POPUP_PEOPLE, description={"suggested_value": o.get(CONF_POPUP_PEOPLE)}): EntitySelector(
                EntitySelectorConfig(domain="person", multiple=True)),
            vol.Optional(CONF_AI_TASK, description={"suggested_value": o.get(CONF_AI_TASK)}): EntitySelector(
                EntitySelectorConfig(domain="ai_task", read_only=not has_ai)),
        }
        return self.async_show_form(
            step_id="summary", data_schema=vol.Schema(schema), errors=errors,
            description_placeholders={"ai_state": "" if has_ai else (
                "The AI task is greyed out: no AI is set up in Home Assistant yet. Add an AI provider with an AI task (OpenAI, "
                "Anthropic, Google Gemini, Ollama, ...) under Settings > Devices & services, then come back here.\n\n")})

    async def async_step_limits(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        o = self._o
        if user_input is not None:
            new = {**o, CONF_LENGTH: int(user_input[CONF_LENGTH])}
            if user_input.get(CONF_ROOM_SENSOR):
                new[CONF_ROOM_SENSOR] = user_input[CONF_ROOM_SENSOR]
            else:
                new.pop(CONF_ROOM_SENSOR, None)
            for k in (CONF_FAN_MIN, CONF_FAN_MAX):
                if k in user_input:
                    new[k] = int(user_input[k])
            for k in (CONF_TEMP_MIN, CONF_TEMP_MAX):
                if user_input.get(k) is not None:
                    new[k] = _num(user_input[k])
                else:
                    new.pop(k, None)
            return await self._save("Limits", new)
        schema = {
            vol.Required(CONF_LENGTH, default=o.get(CONF_LENGTH, DEFAULT_LENGTH)): NumberSelector(
                NumberSelectorConfig(min=240, max=720, step=5, unit_of_measurement="min", mode=NumberSelectorMode.BOX)),
            vol.Optional(CONF_ROOM_SENSOR, description={"suggested_value": o.get(CONF_ROOM_SENSOR)}): EntitySelector(
                EntitySelectorConfig(domain="sensor", device_class="temperature")),
            vol.Optional(CONF_TEMP_MIN, description={"suggested_value": o.get(CONF_TEMP_MIN)}): NumberSelector(
                NumberSelectorConfig(min=4, max=120, step=0.5, mode=NumberSelectorMode.BOX)),
            vol.Optional(CONF_TEMP_MAX, description={"suggested_value": o.get(CONF_TEMP_MAX)}): NumberSelector(
                NumberSelectorConfig(min=4, max=120, step=0.5, mode=NumberSelectorMode.BOX)),
        }
        if _has_fan(self.hass, o[CONF_CLIMATE], o[CONF_PROGRAM]):
            schema.update({
                vol.Required(CONF_FAN_MIN, default=o.get(CONF_FAN_MIN, DEFAULT_FAN_RANGE[0])): NumberSelector(
                    NumberSelectorConfig(min=0, max=100, step=5, unit_of_measurement="%", mode=NumberSelectorMode.BOX)),
                vol.Required(CONF_FAN_MAX, default=o.get(CONF_FAN_MAX, DEFAULT_FAN_RANGE[1])): NumberSelector(
                    NumberSelectorConfig(min=0, max=100, step=5, unit_of_measurement="%", mode=NumberSelectorMode.BOX)),
            })
        return self.async_show_form(step_id="limits", data_schema=vol.Schema(schema),
                                    description_placeholders={"room_state": _room_state(self.hass, o)})
