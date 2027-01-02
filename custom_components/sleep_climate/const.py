"""Constants for Sleep Climate."""
from __future__ import annotations

from typing import Final

DOMAIN: Final = "sleep_climate"

OAUTH2_AUTHORIZE: Final = "https://cloud.ouraring.com/oauth/authorize"
# Oura's live token endpoint for apps made in the current developer portal; the older one is kept as a fallback for
# apps from the legacy portal.
OAUTH2_TOKEN: Final = "https://moi.ouraring.com/oauth/v2/ext/oauth-token"
OAUTH2_TOKEN_LEGACY: Final = "https://api.ouraring.com/oauth/token"
OAUTH2_SCOPES: Final = ["personal", "daily"]
OURA_API: Final = "https://api.ouraring.com/v2/usercollection/"

# Options (one config entry = one sleeper: their Oura account and their side of the bed)
CONF_NAME: Final = "name"
CONF_CLIMATE: Final = "climate_entity"
CONF_PRESET: Final = "preset"
CONF_PROGRAM: Final = "program"
CONF_MY_PROGRAM: Final = "my_program"  # your own biorhythm, kept while the recommended program runs
CONF_PROGRAM_SOURCE: Final = "program_source"  # "recommended" (a PRESET, from the studies) or "mine" (your biorhythm)
CONF_MORNINGS: Final = "mornings"
CONF_HVAC_MODE: Final = "hvac_mode"
CONF_TEMP_MIN: Final = "temp_min"
CONF_TEMP_MAX: Final = "temp_max"
CONF_FAN_MIN: Final = "fan_min"
CONF_FAN_MAX: Final = "fan_max"
CONF_LENGTH: Final = "length"
CONF_AI_TASK: Final = "ai_task_entity"
CONF_AI_PROGRAM: Final = "ai_program"  # the AI designs the whole night (engine/ai_program.py) instead of the program
CONF_POPUP: Final = "popup"
CONF_POPUP_PEOPLE: Final = "popup_people"
CONF_POPUP_TO: Final = "popup_to"  # "starter" (default) or "people": who sees it when nobody in particular started it
CONF_ROOM_SENSOR: Final = "room_sensor"
CONF_GOAL: Final = "goal"  # what matters most to the sleeper (engine/goal.py GOALS); not set = no goal
CONF_GOAL_SINCE: Final = "goal_since"  # the day it was set
CONF_AWAY: Final = "away_entity"  # says when the sleeper is away: those nights aren't used (engine/away.py); not set = all are

RULES: Final = ["best", "usual", "sleep_target", "fixed"]
DEFAULT_LENGTH: Final = 480
DEFAULT_FAN_RANGE: Final = (20, 50)

UPDATE_MINUTES: Final = 30
PLAN_FRESH_HOURS: Final = 3
HISTORY_DAYS: Final = 730  # the best-wake search reads up to 2 years of nights
RECENT_DAYS: Final = 7  # refreshed every update
BASELINE_DAYS: Final = 150  # nights the nightly plan looks at
AWAY_DAYS: Final = 10  # how far back the recorder is asked where the sleeper was (it keeps 10 days unless told otherwise)

EVENT_STARTED: Final = f"{DOMAIN}_started"
EVENT_FINISHED: Final = f"{DOMAIN}_finished"
EVENT_NOTE: Final = f"{DOMAIN}_note"
OFF_GRACE_S: Final = 30  # off this long while a program runs = switched off by hand
UNAVAILABLE_WAIT_S: Final = 180
