"""Runs tonight's program on the device, step by step.

Start: tonight's steps from the plan (or the normal program when there's no fresh plan), fitted so the program ends at
the morning's wake-up time; fires sleep_climate_started with the schedule (for cards and notifications).
While it runs: each step is sent to the device at its time. The device switched off by hand for 30 s ends the program.
The run is saved, so it carries on after a Home Assistant restart.
"""
from __future__ import annotations

import asyncio
import datetime as dt
import logging
from collections.abc import Callable
from functools import partial
from typing import Any

from homeassistant.config_entries import ConfigEntry
from homeassistant.const import STATE_UNAVAILABLE, STATE_UNKNOWN
from homeassistant.core import CALLBACK_TYPE, Context, Event, EventStateChangedData, HomeAssistant, callback
from homeassistant.helpers import issue_registry as ir
from homeassistant.helpers.event import async_call_later, async_track_point_in_time, async_track_state_change_event
from homeassistant.helpers.storage import Store
from homeassistant.util import dt as dt_util

from .const import (
    CONF_AI_TASK,
    CONF_LENGTH,
    CONF_MORNINGS,
    CONF_PROGRAM,
    DEFAULT_LENGTH,
    DOMAIN,
    EVENT_FINISHED,
    EVENT_NOTE,
    EVENT_STARTED,
    OFF_GRACE_S,
    PLAN_FRESH_HOURS,
    UNAVAILABLE_WAIT_S,
)
from .coordinator import PlanCoordinator
from .devices import ClimateBed
from .studies import StudyLibrary
from .engine import learn, program
from .engine.studies import cite
from .summary import WAIT, prompt, text_of

_LOGGER = logging.getLogger(__name__)
STORE_VERSION = 1
STEP_ATTEMPTS = 3  # a step's command is tried this many times
RETRY_S = 20  # seconds between tries
AI_START_WAIT_S = 20  # a start while the AI is designing the night waits this long for it


def _ampm(t: dt.datetime) -> str:
    return t.strftime("%I:%M %p").lstrip("0")


def lie_in_change(now: dt.datetime, end: dt.datetime, wake: dt.datetime | None) -> dict[str, Any]:
    """Why a run started just before the morning's wake-up lasts the usual time in bed instead."""
    mins = round((end - now).total_seconds() / 60)
    length = f"{mins // 60} h {mins % 60:02d} min" if mins % 60 else f"{mins // 60} h"
    before = (f"{max(1, round((wake - now).total_seconds() / 60))} min before your {_ampm(wake)} wake-up"
              if wake else "just before your wake-up")
    return {"key": "lie_in", "steps": [], "temp": 0, "fan": 0, "minutes": 0, "topics": [], "refs": [],
            "short": f"A lie-in: started {before}, so your usual {length} in bed, until {_ampm(end)}",
            "why": (f"Started at {_ampm(now)}, {before}: too little time for a night, so your program runs over your "
                    f"usual {length} in bed instead, until {_ampm(end)}. Tap the tile again to end it sooner."),
            "science": ""}


class NightRunner:
    def __init__(self, hass: HomeAssistant, entry: ConfigEntry, device: ClimateBed, coordinator: PlanCoordinator) -> None:
        self.hass = hass
        self.entry = entry
        self.device = device
        self.coordinator = coordinator
        self.run: dict[str, Any] | None = None  # the current run (also saved)
        self._store: Store[dict[str, Any]] = Store(hass, STORE_VERSION, f"{DOMAIN}.{entry.entry_id}")
        # The last run that ended (for "what ran last night": the phase sensor shows it while no program runs).
        self._last_store: Store[dict[str, Any]] = Store(hass, STORE_VERSION, f"{DOMAIN}.{entry.entry_id}.last")
        self.last: dict[str, Any] | None = None
        # What the bed was set to at the end of each night phase (learning from the sleeper's own changes).
        self._learn_store: Store[dict[str, Any]] = Store(hass, STORE_VERSION, f"{DOMAIN}.{entry.entry_id}.learn")
        self.observations: list[dict[str, Any]] = []
        self.suggestions: list[dict[str, Any]] = []
        self._task: asyncio.Task | None = None
        self._timer: CALLBACK_TYPE | None = None
        self._off_timer: CALLBACK_TYPE | None = None
        self._unsub_state: CALLBACK_TYPE | None = None
        self._listeners: list[Callable[[], None]] = []
        self._unsent: int | None = None  # a step that couldn't be sent: sent as soon as the device is back

    # ----- for entities -----
    @property
    def running(self) -> bool:
        return self.run is not None

    @property
    def current(self) -> dict[str, Any] | None:
        if not self.run:
            return None
        i = self.run.get("index")
        return self.run["schedule"][i] if i is not None and i < len(self.run["schedule"]) else None

    @callback
    def async_add_listener(self, update: Callable[[], None]) -> CALLBACK_TYPE:
        self._listeners.append(update)
        return lambda: self._listeners.remove(update)

    @callback
    def _notify(self) -> None:
        for update in list(self._listeners):
            update()

    def _studies(self) -> StudyLibrary:
        return self.hass.data[DOMAIN]["studies"]

    # ----- start / stop -----
    def preview(self, now: dt.datetime) -> dict[str, Any]:
        """Tonight's run if it started at `now`: the plan's steps if it is fresh, else the normal program; fitted to
        the morning."""
        o = self.entry.options
        length = int(o.get(CONF_LENGTH, DEFAULT_LENGTH))
        normal, source = self.coordinator.base_program()  # with the AI biorhythm on: its fallback
        # The last plan, if it is fresh: a failed Oura check since (Oura briefly down) doesn't make it unusable.
        plan = self.coordinator.data
        fresh = bool(plan) and (now - dt_util.parse_datetime(plan["computed"])) < dt.timedelta(hours=PLAN_FRESH_HOURS)
        fallback = program.fallback_mornings(o.get(CONF_MORNINGS), length)
        mornings = plan["mornings"] if fresh else fallback
        steps = plan["steps"] if fresh else normal
        end, kind = program.resolve_end(mornings, now, length)
        normal_end, _ = program.resolve_end(fallback, now, length)
        if kind in ("day", "lie_in"):
            # A daytime start (a nap, a night shift) or a lie-in (started less than an hour before the morning's
            # wake-up) runs the sleeper's usual time in bed; "normal" compares like with like: the same length, so only
            # real differences (temperature, fan) show.
            normal_end = end
        summary = plan["summary"] if fresh else "Normal (no fresh Oura plan)"
        # The AI program option: the AI's design of the whole night replaces the program and the nightly rules
        # (coordinator.py, engine/ai_program.py); the end time still comes from the mornings.
        ai = self.coordinator.ai_night(now) if self.coordinator.ai_mode else None
        ai_fallback = None
        if self.coordinator.ai_mode and not ai:
            ai_fallback = self.coordinator.ai_missing_reason(now)
            summary += " · AI design not ready"
        if ai:
            steps = ai["steps"]
            summary = f"AI: {ai['summary']}"
        if kind == "lie_in":
            summary += f" · lie-in until {_ampm(end)}"
        elif abs((end - normal_end).total_seconds()) > 60:
            summary += f" · until {_ampm(end)}"
        changes = list(ai["changes"]) if ai else list(plan["changes"]) if fresh else []
        ch = (mornings.get(kind) or {}).get("change") if fresh else None
        if ch:
            tm = _ampm(end)
            changes.append(dict(ch, short=ch["short"].replace("{time}", tm), why=ch["why"].replace("{time}", tm)))
        # Tonight's studies (studies.py): the few that fit tonight's changes, for the note and each change's footnote.
        if ai:  # the AI picked and cited its own studies
            found = ai.get("studies") or []
        else:
            # The recommended program: also a study for each part of its shape (falling asleep, the deep-sleep
            # hours, waking), so the note can say why it is shaped as it is.
            shape = ([{"topics": [t], "why": "", "science": "", "short": ""} for t in ("ease", "early", "wake")]
                     if source == "recommended" else [])
            found, numbers = self._studies().pick(self.entry.entry_id, changes + shape, now.date())
            changes = [dict(c, refs=[{"t": found[n - 1]["t"], "u": found[n - 1]["u"]} for n in nums] or c.get("refs") or [])
                       for c, nums in zip(changes, numbers[:len(changes)], strict=True)]
        if kind == "lie_in":  # said in the pop-up and the AI note (no studies: it's about the clock, not the climate)
            changes.append(lie_in_change(now, end, program.morning_end(mornings, now, length, ahead_min=0)[0]))
        return {
            "started": now.isoformat(),
            "end": end.isoformat(),
            "kind": kind,
            "summary": summary,
            "plan_used": fresh or bool(ai),
            "program_source": source,  # the dashed line: your biorhythm or recommended (the AI's fallback in AI mode)
            "ai": bool(ai),
            "ai_mode": self.coordinator.ai_mode,
            "ai_fallback": ai_fallback,
            "ai_designed": ai.get("computed") if ai else None,
            "schedule": program.schedule(steps, now, end),
            "normal_schedule": program.schedule(normal, now, normal_end),
            "changes": changes,
            "index": None,
            "started_by": None,
            "studies": found,
            "note": ai.get("note") if ai else None,  # the AI wrote it with the design
            "note_refs": (ai.get("note_refs") or []) if ai else [],
            "note_pending": False,
        }

    async def async_start(self, context: Context | None = None) -> None:
        if self.running:
            return
        if self.coordinator.ai_mode:
            await self.coordinator.async_design_now(AI_START_WAIT_S)
        now = dt_util.now()
        self.run = self.preview(now)
        self.run["started_by"] = context.user_id if context else None
        ai = self.entry.options.get(CONF_AI_TASK)
        self.run["note_pending"] = (bool(ai) and not self.run.get("ai")
                                    and self.hass.services.has_service("ai_task", "generate_data"))
        if self.run.get("ai") and self.run.get("note_refs"):  # the AI night's cited studies: others get a turn later
            await self._studies().async_cited(self.entry.entry_id, [r["id"] for r in self.run["note_refs"]], now.date())
        await self._store.async_save(self.run)
        self.hass.bus.async_fire(
            EVENT_STARTED,
            {"entry_id": self.entry.entry_id, "name": self.entry.title, **{k: self.run[k] for k in (
                "summary", "schedule", "normal_schedule", "changes", "end", "kind", "plan_used")}},
            context=context,
        )
        _LOGGER.info("%s: started, %s", self.entry.title, self.run["summary"])
        self._begin()
        if self.run["note_pending"]:
            self.entry.async_create_background_task(self.hass, self._write_note(ai, self.run["started"]),
                                                    f"{DOMAIN} note")

    async def _write_note(self, ai_entity: str, started: str) -> None:
        """The AI's sentence on tonight (optional): written in the background, never holding up the bed."""
        text, refs = "", []
        try:
            async with asyncio.timeout(WAIT.total_seconds()):
                response = await self.hass.services.async_call(
                    "ai_task", "generate_data",
                    {"task_name": f"Sleep Climate {self.entry.title}", "entity_id": ai_entity,
                     "instructions": prompt(self.entry.title, self.run, self.hass.config.units.temperature_unit,
                                            self.hass.config.language)},
                    blocking=True, return_response=True)
            text, refs = cite(text_of(response), self.run.get("studies") or [])
        except asyncio.CancelledError:
            raise
        except Exception:  # noqa: BLE001 - the note is optional: the card shows the plan's own lines instead
            _LOGGER.warning("%s: the AI note couldn't be written", self.entry.title, exc_info=True)
        if not self.run or self.run["started"] != started:
            return  # that run is over (or another one started)
        self.run["note"] = text or None
        self.run["note_refs"] = refs if text else []
        self.run["note_pending"] = False
        await self._store.async_save(self.run)
        # Cited tonight: these give the library's other studies their turn in the coming weeks.
        shown = [r["id"] for r in refs] if text else [s["id"] for s in self.run.get("studies") or []]
        await self._studies().async_cited(self.entry.entry_id, shown, dt_util.parse_datetime(started).date())
        if text:
            self.hass.bus.async_fire(EVENT_NOTE, {"entry_id": self.entry.entry_id, "name": self.entry.title,
                                                  "started": started, "text": text, "refs": refs})
        self._notify()

    async def _remember(self, run: dict[str, Any], reason: str) -> None:
        self.last = {"started": run["started"], "ended": dt_util.now().isoformat(timespec="seconds"), "reason": reason,
                     "summary": run["summary"], "note": run.get("note"), "note_refs": run.get("note_refs") or [],
                     "plan_used": run.get("plan_used")}
        await self._last_store.async_save(self.last)

    async def async_restore(self) -> None:
        """After a restart: carry on with a run that should still be going."""
        self.last = await self._last_store.async_load()
        self.observations = ((await self._learn_store.async_load()) or {}).get("observations") or []
        self.update_suggestions()
        self._notify()  # the sensors were drawn before this was read
        saved = await self._store.async_load()
        if not saved:
            return
        if dt_util.now() >= dt_util.parse_datetime(saved["end"]):
            await self._store.async_remove()
            await self._remember(saved, "finished")
            return
        if self.device.is_off:
            # Switched off while Home Assistant was down: that ends the program. Never turn the bed back on.
            await self._store.async_remove()
            await self._remember(saved, "switched off by hand")
            _LOGGER.info("%s: the device was switched off during the restart; program ended", self.entry.title)
            self.hass.bus.async_fire(EVENT_FINISHED, {"entry_id": self.entry.entry_id, "name": self.entry.title,
                                                      "reason": "switched off by hand", "started": saved["started"]})
            return
        saved["note_pending"] = False
        self.run = saved
        _LOGGER.info("%s: carrying on with tonight's program after a restart", self.entry.title)
        self._begin()

    def _begin(self) -> None:
        self._unsub_state = async_track_state_change_event(self.hass, self.device.entity_id, self._state_changed)
        self._plan_from(0)
        self._notify()

    async def async_stop(self, reason: str, turn_off: bool = True) -> None:
        if not self.running:
            return
        self._cancel()
        await self._finish(reason, turn_off)

    async def _finish(self, reason: str, turn_off: bool) -> None:
        if not self.running:
            return
        self._cancel(keep_task=True)
        if self._unsub_state:
            self._unsub_state()
            self._unsub_state = None
        if self._off_timer:
            self._off_timer()
            self._off_timer = None
        run, self.run = self.run, None
        await self._store.async_remove()
        await self._remember(run, reason)
        if turn_off:
            try:
                await self.device.async_turn_off()
            except Exception:  # noqa: BLE001 - the program is over either way
                _LOGGER.warning("%s: couldn't switch the device off", self.entry.title, exc_info=True)
        _LOGGER.info("%s: program ended: %s", self.entry.title, reason)
        self.hass.bus.async_fire(EVENT_FINISHED, {"entry_id": self.entry.entry_id, "name": self.entry.title,
                                                  "reason": reason, "started": run and run["started"]})
        self._notify()

    async def async_shutdown(self) -> None:
        """Unloading (or HA stopping): leave the device and the saved run as they are."""
        self._cancel()
        if self._unsub_state:
            self._unsub_state()
            self._unsub_state = None
        if self._off_timer:
            self._off_timer()
            self._off_timer = None

    # ----- the controls -----
    def _step_left(self) -> tuple[dict[str, Any] | None, int | None]:
        step = self.current
        if not step:
            return None, None
        return step, max(1, round((dt_util.parse_datetime(step["end"]) - dt_util.now()).total_seconds() / 60))

    async def async_adjust(self, change: dict[str, Any]) -> None:
        """A change from the controls. During a program it holds for the step running now; the next step is set
        as planned."""
        if change.get("hvac_mode") == "off" and self.running:
            await self.async_stop("switched off by hand", turn_off=True)
            return
        _, left = self._step_left()
        await self.device.async_adjust(change, left)

    async def async_hold(self, hold: bool = True) -> None:
        """Hold the bed as it is now for the rest of the night: the next steps leave its settings alone (a BedJet's
        timer still runs to each step's end). Released, the next step sets the bed as planned again; Back to plan
        releases it and sets the planned step at once."""
        if not self.running or bool(self.run.get("hold")) == bool(hold):
            return
        self.run["hold"] = bool(hold)
        await self._store.async_save(self.run)
        _LOGGER.info("%s: %s", self.entry.title, "held as it is" if hold else "hold released")
        self._notify()

    async def async_back_to_plan(self) -> None:
        """The step running now, as planned (after changes from the controls or a remote); a hold ends."""
        step, left = self._step_left()
        if step is None:
            return
        if self.run.get("hold"):
            self.run["hold"] = False
            await self._store.async_save(self.run)
            self._notify()
        i = self.run["index"]
        await self.device.async_apply(step, left, last=i == len(self.run["schedule"]) - 1)

    # ----- the program -----
    def _cancel(self, keep_task: bool = False) -> None:
        """Cancel the next scheduled step (and a step being sent, unless it is the caller)."""
        if self._timer:
            self._timer()
            self._timer = None
        task = self._task
        if task and not keep_task and task is not asyncio.current_task() and not task.done():
            task.cancel()
        if not keep_task:
            self._task = None

    def _start(self, coro) -> None:
        self._task = self.entry.async_create_background_task(self.hass, coro, f"{DOMAIN} step")

    def _plan_from(self, i: int) -> None:
        """Schedule step i (or the first one not yet over); after the last step, the end."""
        if self._timer:
            self._timer()
            self._timer = None
        sched = self.run["schedule"]
        now = dt_util.now()
        while i < len(sched) and dt_util.parse_datetime(sched[i]["end"]) <= now:
            i += 1
        if i >= len(sched):
            end = dt_util.parse_datetime(self.run["end"])
            if end <= now:
                self._start(self._finish("finished", turn_off=True))
            else:
                self._timer = async_track_point_in_time(self.hass, self._at_end, end)
            return
        start = dt_util.parse_datetime(sched[i]["start"])
        if start <= now:
            self._start(self._run_step(i))
        else:
            self._timer = async_track_point_in_time(self.hass, partial(self._at_step, i), start)

    @callback
    def _at_step(self, i: int, _now: dt.datetime) -> None:
        self._timer = None
        self._start(self._run_step(i))

    @callback
    def _at_end(self, _now: dt.datetime) -> None:
        self._timer = None
        self._start(self._finish("finished", turn_off=True))

    # ----- learning from the sleeper's own changes -----
    def _observe_end_of(self, i: int) -> None:
        """Step i is over: note what the bed is set to, against the plan (a change from the remote, app or controls
        during the step shows up here)."""
        step = self.run["schedule"][i]
        # Not while held: the same setting across steps planned differently would read as a change to each of them.
        if self.run.get("index") != i or step["key"] not in program.NIGHT_PHASES or self.run.get("hold"):
            return
        night = dt_util.as_local(dt_util.parse_datetime(self.run["started"])).date().isoformat()
        self.observations = learn.observe(self.observations, night, step["key"], step["temp"], self.device.target_temp())
        self._learn_store.async_delay_save(lambda: {"observations": self.observations}, 10)
        self.update_suggestions()

    @callback
    def update_suggestions(self) -> None:
        """A Repairs suggestion for each phase the sleeper keeps changing the same way; removed when that stops."""
        unit = self.hass.config.units.temperature_unit
        self.suggestions = learn.suggestions(self.observations, self.entry.options[CONF_PROGRAM], unit)
        want = {s["key"]: s for s in self.suggestions}
        for key in program.NIGHT_PHASES:
            issue_id = f"adjust_{self.entry.entry_id}_{key}"
            s = want.get(key)
            if s is None:
                ir.async_delete_issue(self.hass, DOMAIN, issue_id)
                continue
            ir.async_create_issue(
                self.hass, DOMAIN, issue_id, is_fixable=True, is_persistent=False,
                severity=ir.IssueSeverity.WARNING, translation_key="adjust_suggestion",
                translation_placeholders={"name": self.entry.title, "phase": s["label"].lower(), "from": f"{s['from']}",
                                          "to": f"{s['to']}", "unit": unit, "nights": f"{s['nights']}", "of": f"{s['of']}",
                                          "direction": "warmer" if s["to"] > s["from"] else "cooler"},
                data={"entry_id": self.entry.entry_id, "key": key, "to": s["to"]})

    async def async_apply_suggestion(self, key: str, to: float) -> None:
        """Make a phase's suggested temperature the normal one (from Repairs)."""
        prog = [dict(s, temp=to) if s["key"] == key else s for s in self.entry.options[CONF_PROGRAM]]
        self.hass.config_entries.async_update_entry(self.entry, options={**self.entry.options, CONF_PROGRAM: prog})
        self.observations = learn.forget(self.observations, key)
        await self._learn_store.async_save({"observations": self.observations})
        self.update_suggestions()
        await self.coordinator.async_request_refresh()

    async def _run_step(self, i: int) -> None:
        """Send step i. A device that can't be reached, or a command that fails (a Bluetooth link dropping), skips
        this step: the program carries on and the next step tries again."""
        sched = self.run["schedule"]
        step = sched[i]
        if i > 0:
            self._observe_end_of(i - 1)
        end = dt_util.parse_datetime(step["end"])
        self._unsent = i
        for attempt in range(1, STEP_ATTEMPTS + 1):
            try:
                if not await self.device.async_wait_available(UNAVAILABLE_WAIT_S):
                    _LOGGER.warning("%s: the device can't be reached; step %s is sent when it is back", self.entry.title,
                                    step["key"])
                    break
                minutes = max(1, round((end - dt_util.now()).total_seconds() / 60))
                if self.run.get("hold"):   # held: the bed stays as it is, only its timer runs on
                    await self.device.async_keep(minutes, last=i == len(sched) - 1)
                else:
                    await self.device.async_apply(step, minutes, last=i == len(sched) - 1)
                self._unsent = None
                break
            except asyncio.CancelledError:
                raise
            except Exception:
                _LOGGER.warning("%s: couldn't send step %s (attempt %s of %s)", self.entry.title, step["key"], attempt,
                                STEP_ATTEMPTS, exc_info=True)
                if attempt < STEP_ATTEMPTS:
                    await asyncio.sleep(RETRY_S)
            if not self.running:
                return
        if not self.running:
            return
        # The step counts as begun either way (the card and sensors show the planned step); if it wasn't sent, the
        # next step sets the device again.
        self.run["index"] = i
        await self._store.async_save(self.run)
        self._notify()
        self._plan_from(i + 1)

    # ----- switched off by hand -----
    # Off for OFF_GRACE_S (not a blip while a Bluetooth link reconnects or the device changes mode) ends the program.
    @callback
    def _state_changed(self, event: Event[EventStateChangedData]) -> None:
        new, old = event.data["new_state"], event.data["old_state"]
        # Back after being unreachable, with a step it missed: send that step now.
        if (self.running and self._unsent is not None and new is not None and old is not None
                and old.state in (STATE_UNAVAILABLE, STATE_UNKNOWN) and new.state not in (STATE_UNAVAILABLE, STATE_UNKNOWN)
                and (self._task is None or self._task.done())):
            i, self._unsent = self._unsent, None
            if i == self.run.get("index") and i < len(self.run["schedule"]):
                self._start(self._run_step(i))
        if new is None or new.state != "off" or not self.running:
            if self._off_timer and new is not None and new.state != "off":
                self._off_timer()
                self._off_timer = None
            return
        if not self._off_timer:
            self._off_timer = async_call_later(self.hass, OFF_GRACE_S, self._off_for_a_while)

    async def _off_for_a_while(self, _now: dt.datetime) -> None:
        self._off_timer = None
        if self.running and self.device.is_off:
            # A device's own timer may end the last step a little early: that's the program finishing.
            near_end = dt_util.now() >= dt_util.parse_datetime(self.run["end"]) - dt.timedelta(minutes=2)
            await self.async_stop("finished" if near_end else "switched off by hand", turn_off=False)
