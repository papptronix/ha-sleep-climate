"""Runs tonight's program on the device, step by step.

Start: tonight's steps from the plan (or the normal program when there's no fresh plan), fitted so the program ends at
the morning's wake-up time; fires sleep_climate_started with the schedule (for cards and notifications). While the
sick plan is on (engine/sick.py) the sick night runs instead.
While it runs: each step is sent to the device at its time, once: a step that couldn't be sent is tried again while it
lasts, and a step already sent is never sent a second time (the sleeper's own changes stay). The device switched off
by hand for 30 s ends the program, and nothing is sent to a bed that was just switched off. A bed that switched
itself off because its own timer ran out while it couldn't be reached is switched back on.
At the end the bed is switched off; while it can't be reached that is tried again for half an hour.
The run is saved, so it carries on after a Home Assistant restart.
"""
from __future__ import annotations

import asyncio
import datetime as dt
import logging
import math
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
    CONF_GOAL,
    CONF_LENGTH,
    CONF_MORNINGS,
    CONF_MY_PROGRAM,
    CONF_PROGRAM,
    CONF_PROGRAM_SOURCE,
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
from .engine import learn, planner, program, sick as sick_plan, words
from .engine.studies import pmid
from .summary import WAIT, prompt, text_of

_LOGGER = logging.getLogger(__name__)
STORE_VERSION = 1
STEP_ATTEMPTS = 3  # a step's command is tried this many times
RETRY_S = 20  # seconds between tries
STEP_RETRY_S = 120  # a step that couldn't be sent is tried again this often, while the step lasts
OFF_RETRY_S = 60  # switching the bed off at the end while it can't be reached: tried again this often,
OFF_RETRY_FOR = dt.timedelta(minutes=30)  # for this long
AI_START_WAIT_S = 20  # a start while the AI is designing the night waits this long for it
WAKE = "wake"  # "Runs for": until the next wake-up
MANUAL_MAX_MIN = 720  # a run without a program lasts 12 hours at most, "until wake-up" included
# After a restart, a run that ended this recently is still switched off: a bed with a run timer of its own has
# switched itself off, so one found on later was started again by hand; a bed without one would stay on.
LATE_OFF = dt.timedelta(minutes=30)
LATE_OFF_NO_TIMER = dt.timedelta(hours=2)
RAN_OUT_NEAR_END = dt.timedelta(minutes=2)  # a bed off this close to the end isn't switched back on
GONE = (STATE_UNAVAILABLE, STATE_UNKNOWN)


def _ampm(t: dt.datetime) -> str:
    return t.strftime("%I:%M %p").lstrip("0")


def lie_in_change(now: dt.datetime, end: dt.datetime, wake: dt.datetime | None) -> dict[str, Any]:
    """Why a run started just before the morning's wake-up lasts the usual time in bed instead."""
    mins = round(program.minutes_between(now, end))
    length = f"{mins // 60} h {mins % 60:02d} min" if mins % 60 else f"{mins // 60} h"
    before = (f"{max(1, round(program.minutes_between(now, wake)))} min before your {_ampm(wake)} wake-up"
              if wake else "just before your wake-up")
    return {"key": "lie_in", "steps": [], "temp": 0, "fan": 0, "minutes": 0, "topics": [], "refs": [],
            "short": f"A lie-in: your usual {length} in bed, until {_ampm(end)}",
            "why": f"Started {before}, so the program runs your usual {length} in bed, until {_ampm(end)}.",
            "science": "", "cause": ("how", f"a lie-in: your usual {length} in bed")}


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
        self._retry: CALLBACK_TYPE | None = None  # ... and tried again by itself meanwhile
        self._starting = False  # a start waiting for the AI's design: a second tap doesn't start a second run
        self._gen = 0  # counts starts and re-plans (a note written for an earlier one is dropped)
        self._was_on = False  # the bed was on when it was last seen reachable
        self._resume = False  # the bed's own timer ran out while it couldn't be reached: the step switches it back on
        self._off_retry: CALLBACK_TYPE | None = None  # the next try at switching the bed off after the end
        # A run without a program ("Runs for", the controls): how long the last one was picked to last (minutes or
        # WAKE, remembered for the next start from the controls) and when the one going now ends (also saved).
        self._manual_store: Store[dict[str, Any]] = Store(hass, STORE_VERSION, f"{DOMAIN}.{entry.entry_id}.manual")
        self.length: int | str | None = None
        self.manual_until: dt.datetime | None = None
        self._manual_end: CALLBACK_TYPE | None = None
        self._manual_unsub: CALLBACK_TYPE | None = None
        self._manual_off: CALLBACK_TYPE | None = None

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

    def _fresh_plan(self, now: dt.datetime) -> tuple[dict[str, Any] | None, bool]:
        """The last plan, and whether it is fresh: a failed Oura check since (Oura briefly down) doesn't make it
        unusable."""
        plan = self.coordinator.data
        return plan, bool(plan) and (now - dt_util.parse_datetime(plan["computed"])) < dt.timedelta(hours=PLAN_FRESH_HOURS)

    def wake_time(self, now: dt.datetime) -> dt.datetime:
        """The next wake-up, as tonight's program would end (the plan's morning, else the settings'): what "Runs for:
        until wake-up" runs to. At most MANUAL_MAX_MIN away."""
        length = int(self.entry.options.get(CONF_LENGTH, DEFAULT_LENGTH))
        plan, fresh = self._fresh_plan(now)
        mornings = plan["mornings"] if fresh else program.fallback_mornings(self.entry.options.get(CONF_MORNINGS), length)
        end, _ = program.morning_end(mornings, now, length)
        cap = program.add(now, MANUAL_MAX_MIN)
        return min(end, cap) if end else min(program.add(now, length), cap)

    # ----- start / stop -----
    def preview(self, now: dt.datetime, keep: dict[str, Any] | None = None) -> dict[str, Any]:
        """Tonight's run if it started at `now`: the sick night while the sick plan is on, else the plan's steps if it
        is fresh, else the normal program; fitted to the morning.
        `keep`: the run going now, planned again (the sick plan came on or went): its start, end and kind stay."""
        o = self.entry.options
        length = int(o.get(CONF_LENGTH, DEFAULT_LENGTH))
        normal, source = self.coordinator.normal()  # with the AI biorhythm on: its fallback
        plan, fresh = self._fresh_plan(now)
        fallback = program.fallback_mornings(o.get(CONF_MORNINGS), length)
        mornings = plan["mornings"] if fresh else fallback
        if keep:
            start = dt_util.as_local(dt_util.parse_datetime(keep["started"]))
            end, kind = dt_util.as_local(dt_util.parse_datetime(keep["end"])), keep["kind"]
            normal_end = (dt_util.as_local(dt_util.parse_datetime(keep["normal_schedule"][-1]["end"]))
                          if keep.get("normal_schedule") else end)
        else:
            start = now
            end, kind = program.resolve_end(mornings, now, length)
            normal_end, _ = program.resolve_end(fallback, now, length)
            if kind in ("day", "lie_in"):
                # A daytime start (a nap, a night shift) or a lie-in (started less than an hour before the morning's
                # wake-up) runs the sleeper's usual time in bed; "normal" compares like with like: the same length,
                # so only real differences (temperature, fan) show.
                normal_end = end
        sick = self.coordinator.sick_tonight(now)
        # (A plan made while the sick plan was still on isn't tonight's once it is off.)
        usable = fresh and not (plan.get("facts") or {}).get("sick")
        ai = ai_fallback = None
        basis: list[dict[str, Any]] = []
        if sick:
            # The sick plan: the sleeper's own program changed for a night with a fever (engine/sick.py), instead of
            # the nightly rules and the AI's night. Made from the program itself, so it needs no fresh Oura data.
            steps, done = sick_plan.night(normal, self.coordinator.profile())
            summary = sick_plan.summary(steps)
            changes = [sick_plan.change(sick, done)]
        else:
            steps = plan["steps"] if usable else normal
            summary = plan["summary"] if usable else "Normal (no fresh Oura plan)"
            changes = list(plan["changes"]) if usable else []
            # The AI program option: the AI's design of the whole night replaces the program and the nightly rules
            # (coordinator.py, engine/ai_program.py); the end time still comes from the mornings.
            if self.coordinator.ai_mode:
                ai = self.coordinator.ai_night(now)
                if not ai:
                    ai_fallback = self.coordinator.ai_missing_reason(now)
                    summary += " · AI design not ready"
            if ai:
                # Designed in the morning; the bedroom's temperature is read now.
                steps, room = planner.apply_room(ai["steps"], self.coordinator.room_temp(), self.coordinator.profile())
                summary = f"AI: {ai['summary']}"
                changes = list(ai["changes"]) + ([room] if room else [])
            ch = (mornings.get(kind) or {}).get("change") if fresh else None
            if ch:
                tm = _ampm(end)
                changes.append(dict(ch, short=ch["short"].replace("{time}", tm), why=ch["why"].replace("{time}", tm)))
            # Tonight's studies (studies.py): the few that fit tonight's changes, for the note and each change's
            # footnote.
            if not ai and (changes or source == "recommended"):  # (the AI named its own)
                # The recommended program: also a study for each part of its shape (falling asleep, the deep-sleep
                # hours, waking): why it is shaped as it is.
                shape = ([{"topics": [t], "why": "", "science": "", "short": ""} for t in ("ease", "early", "wake")]
                         if source == "recommended" else [])
                found, numbers = self._studies().pick(self.entry.entry_id, changes + shape, now.date())

                def refs(nums: list[int]) -> list[dict[str, str]]:
                    return [{"t": found[n - 1]["t"], "u": found[n - 1]["u"]} for n in nums]

                basis = refs(list(dict.fromkeys(n for nums in numbers[len(changes):] for n in nums))) if shape else []
                changes = [dict(c, refs=refs(nums) or c.get("refs") or [])
                           for c, nums in zip(changes, numbers[:len(changes)], strict=True)]
        if kind == "lie_in":
            summary += f" · lie-in until {_ampm(end)}"
            # Said in the pop-up and the AI note (no studies: it's about the clock, not the climate).
            said = next((c for c in (keep or {}).get("changes") or [] if c.get("key") == "lie_in"), None)
            changes.append(said or lie_in_change(now, end, program.morning_end(mornings, now, length, ahead_min=0)[0]))
        elif abs(program.minutes_between(normal_end, end)) > 1:
            summary += f" · until {_ampm(end)}"
        shown = {r["u"]: r for r in [r for c in changes for r in c.get("refs") or []] + basis}
        return {
            "started": start.isoformat(),
            "end": end.isoformat(),
            "kind": kind,
            "summary": summary,
            "plan_used": bool(sick) or usable or bool(ai),
            "program_source": source,  # the dashed line: your biorhythm or recommended (the AI's fallback in AI mode)
            "sick": sick,  # the sick plan runs tonight: {"signs", "since"}
            "ai": bool(ai),
            "ai_mode": self.coordinator.ai_mode,
            "ai_fallback": ai_fallback,
            "ai_designed": ai.get("computed") if ai else None,
            "schedule": program.schedule(steps, start, end),
            "normal_schedule": program.schedule(normal, start, normal_end),
            "why": words.lead(changes),  # the one line on why tonight is as it is; the rest is in `changes`
            "changes": changes,
            "basis": basis,  # the studies the recommended program's shape is built on
            # What matters most to the sleeper, and how it is going (not on a sick night: it isn't leaned anywhere).
            "goal": (None if sick or not o.get(CONF_GOAL) else
                     (plan.get("facts") or {}).get("goal") if fresh else {"goal": o[CONF_GOAL]}),
            # Nights in another bed that tonight leaves out: {"nights", "last": last night was one}.
            "away": (plan.get("facts") or {}).get("away") if fresh and not sick else None,
            "index": None,
            "sent": None,  # the last step the bed really got
            "started_by": None,
            "note": ai.get("note") if ai else None,  # the AI wrote it with the design
            "note_refs": list(shown.values()),  # every study shown with tonight's reasons
            "note_pending": False,
        }

    def _wants_note(self, run: dict[str, Any]) -> bool:
        """The AI's sentence on tonight is still to be written: not on the AI's own night (it wrote one with the
        design) or a sick night (the plan says it all)."""
        return (bool(self.entry.options.get(CONF_AI_TASK)) and not run.get("ai") and not run.get("sick")
                and self.hass.services.has_service("ai_task", "generate_data"))

    async def async_start(self, context: Context | None = None) -> None:
        if self.running or self._starting:
            return
        self._starting = True  # (the AI's design may take a while: a second tap meanwhile starts nothing)
        try:
            self._cancel_off_retry()
            await self._manual_stop()  # the program decides from now on
            if self.coordinator.ai_mode:
                await self.coordinator.async_design_now(AI_START_WAIT_S)
            now = dt_util.now()
            self.run = self.preview(now)
        finally:
            self._starting = False
        self._gen += 1
        self.run["started_by"] = context.user_id if context else None
        self.run["note_pending"] = self._wants_note(self.run)
        if self.run["note_refs"]:  # shown tonight: the library's other studies get their turn in the coming weeks
            await self._studies().async_cited(self.entry.entry_id, [pmid(r) for r in self.run["note_refs"]], now.date())
        await self._store.async_save(self.run)
        self.hass.bus.async_fire(
            EVENT_STARTED,
            {"entry_id": self.entry.entry_id, "name": self.entry.title, "sick": bool(self.run.get("sick")),
             **{k: self.run[k] for k in ("summary", "schedule", "normal_schedule", "changes", "end", "kind",
                                         "plan_used")}},
            context=context,
        )
        _LOGGER.info("%s: started, %s", self.entry.title, self.run["summary"])
        self._begin()
        self._note_if_wanted()

    def _note_if_wanted(self) -> None:
        if self.run and self.run.get("note_pending"):
            self.entry.async_create_background_task(
                self.hass, self._write_note(self.entry.options[CONF_AI_TASK], self.run["started"], self._gen),
                f"{DOMAIN} note")

    async def async_sick_changed(self) -> None:
        """The sleeper chose their regular plan or the sick plan: a program running now changes over to it."""
        if self.running and bool(self.run.get("sick")) != bool(self.coordinator.sick_tonight(dt_util.now())):
            await self.async_replan()

    async def async_replan(self) -> None:
        """Tonight's run planned again while it goes (the sick plan came on or went): the same start and end,
        the new steps from the one running now on. Nothing happens to a held bed until the hold ends."""
        if not self.running:
            return
        old = self.run
        self._cancel()
        self._unsent = None
        run = self.preview(dt_util.now(), keep=old)
        run.update(started_by=old.get("started_by"), hold=bool(old.get("hold")))
        self._gen += 1
        run["note_pending"] = self._wants_note(run)
        self.run = run
        await self._store.async_save(run)
        _LOGGER.info("%s: planned again, %s", self.entry.title, run["summary"])
        self._plan_from(0)
        self._notify()
        self._note_if_wanted()

    async def _write_note(self, ai_entity: str, started: str, gen: int) -> None:
        """The AI's sentence on tonight (optional): written in the background, never holding up the bed."""
        text = None
        try:
            async with asyncio.timeout(WAIT.total_seconds()):
                response = await self.hass.services.async_call(
                    "ai_task", "generate_data",
                    {"task_name": f"Sleep Climate {self.entry.title}", "entity_id": ai_entity,
                     "instructions": prompt(self.entry.title, self.run, self.hass.config.units.temperature_unit,
                                            self.hass.config.language)},
                    blocking=True, return_response=True)
            text = text_of(response)
        except asyncio.CancelledError:
            raise
        except Exception:  # noqa: BLE001 - the note is optional: the card shows the plan's own lines instead
            _LOGGER.warning("%s: the AI note couldn't be written", self.entry.title, exc_info=True)
        # (Nothing, or more than one line: the plan's own line stands.)
        if not self.run or self.run["started"] != started or gen != self._gen:
            return  # that run is over (or another one started, or it was planned again)
        self.run["note"] = text
        self.run["note_pending"] = False
        await self._store.async_save(self.run)
        if text:
            self.hass.bus.async_fire(EVENT_NOTE, {"entry_id": self.entry.entry_id, "name": self.entry.title,
                                                  "started": started, "text": text, "refs": self.run.get("note_refs") or []})
        self._notify()

    async def _remember(self, run: dict[str, Any], reason: str) -> None:
        self.last = {"started": run["started"], "ended": dt_util.now().isoformat(timespec="seconds"), "reason": reason,
                     "summary": run["summary"], "note": run.get("note") or run.get("why"),
                     "note_refs": run.get("note_refs") or [],
                     "plan_used": run.get("plan_used"), "sick": bool(run.get("sick"))}
        await self._last_store.async_save(self.last)

    async def async_restore(self) -> None:
        """After a restart: carry on with a run that should still be going."""
        self.last = await self._last_store.async_load()
        await self._manual_restore()
        self.observations = ((await self._learn_store.async_load()) or {}).get("observations") or []
        self._learned()
        self._notify()
        saved = await self._store.async_load()
        if not saved:
            return
        now = dt_util.now()
        end = dt_util.parse_datetime(saved["end"])
        if now >= end:
            # It ended while Home Assistant was down.
            await self._store.async_remove()
            await self._remember(saved, "finished")
            if now - end < (LATE_OFF if self.device.timer_entity() else LATE_OFF_NO_TIMER) and not self.device.is_off:
                _LOGGER.info("%s: the program ended during the restart: switched off", self.entry.title)
                await self._switch_off()
            if now - end < LATE_OFF_NO_TIMER:
                self.hass.bus.async_fire(EVENT_FINISHED, {"entry_id": self.entry.entry_id, "name": self.entry.title,
                                                          "reason": "finished", "started": saved["started"]})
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
        if "why" not in saved:  # started by a version whose notes were longer
            first = (saved.get("changes") or [{}])[0].get("short")
            saved.update(note=words.brief(saved.get("note")), why=first and first.rstrip(".") + ".")
        # The step that was running had been sent: it isn't sent again (the sleeper's changes since would be lost).
        saved.setdefault("sent", saved.get("index"))
        self.run = saved
        _LOGGER.info("%s: carrying on with tonight's program after a restart", self.entry.title)
        self._begin()

    def _begin(self) -> None:
        self._unsub_state = async_track_state_change_event(self.hass, self.device.entity_id, self._state_changed)
        self._was_on = self.device.available and not self.device.is_off
        self._resume = False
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
        self.device.cancel()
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
            await self._switch_off()
        _LOGGER.info("%s: program ended: %s", self.entry.title, reason)
        self.hass.bus.async_fire(EVENT_FINISHED, {"entry_id": self.entry.entry_id, "name": self.entry.title,
                                                  "reason": reason, "started": run and run["started"]})
        self._notify()

    async def _switch_off(self, since: dt.datetime | None = None) -> None:
        """Switch the bed off. While it can't be reached, or the command fails, that is tried again every OFF_RETRY_S
        for OFF_RETRY_FOR (a bed without a run timer of its own would stay on), unless it is started again meanwhile."""
        try:
            done = await self.device.async_turn_off()
        except Exception:  # noqa: BLE001 - tried again below
            _LOGGER.warning("%s: couldn't switch the device off", self.entry.title, exc_info=True)
            done = False
        if done:
            return
        since = since or dt_util.utcnow()
        if dt_util.utcnow() - since >= OFF_RETRY_FOR:
            _LOGGER.warning("%s: the device couldn't be switched off (not reachable)", self.entry.title)
            return
        self._cancel_off_retry()
        self._off_retry = async_call_later(self.hass, OFF_RETRY_S, partial(self._switch_off_again, since))

    async def _switch_off_again(self, since: dt.datetime, _now: dt.datetime) -> None:
        self._off_retry = None
        if self.running or self.manual_until is not None:
            return  # started again: that run decides
        await self._switch_off(since)

    def _cancel_off_retry(self) -> None:
        if self._off_retry:
            self._off_retry()
            self._off_retry = None

    async def async_shutdown(self) -> None:
        """Unloading (or HA stopping): leave the device and the saved run as they are."""
        self._cancel()
        self._cancel_off_retry()
        self._manual_unlisten()
        self.device.cancel()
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
        return step, max(1, round(program.minutes_between(dt_util.now(), dt_util.parse_datetime(step["end"]))))

    async def async_adjust(self, change: dict[str, Any]) -> None:
        """A change from the controls. During a program it holds for the step running now; the next step is set
        as planned."""
        self._cancel_off_retry()  # in use by hand again: no late switch-off of the program that ended
        if change.get("hvac_mode") == "off" and self.running:
            await self.async_stop("switched off by hand", turn_off=True)
            return
        was_off = self.device.is_off
        _, left = self._step_left()
        await self.device.async_adjust(change, left)
        if self.running:
            return
        # Without a program: "Runs for".
        mode, preset = change.get("hvac_mode"), change.get("preset_mode")
        if mode == "off":
            await self._manual_stop()
        elif (mode is not None or preset is not None) and was_off:
            # Started from the controls: it runs as long as last picked (none picked yet: the bed's own timer).
            if self.length is not None:
                await self._manual_begin(self.length, set_timer=preset is None)
        elif mode is not None and preset is None and self.manual_until:
            # A mode change restarts a BedJet's own timer: back to this run's end.
            await self.device.async_run_for(self._manual_left())

    # ----- a run without a program: "Runs for" -----
    async def async_run_for(self, length: int | str) -> None:
        """How long the bed runs without a program: minutes, or WAKE (the next wake-up). Applied now if the bed is on
        (from now), and remembered for the next start from the controls. Nothing during a program (it decides)."""
        if self.running:
            return
        self.length = WAKE if length == WAKE else min(int(length), MANUAL_MAX_MIN)
        if self.device.available and not self.device.is_off:
            await self._manual_begin(self.length)
        else:
            await self._manual_save()
            self._notify()

    def _manual_left(self) -> int:
        if not self.manual_until:
            return 0
        return max(1, math.ceil(program.minutes_between(dt_util.now(), self.manual_until)))

    async def _manual_begin(self, length: int | str, until: dt.datetime | None = None, set_timer: bool = True) -> None:
        now = dt_util.now()
        if until is None:
            until = self.wake_time(now) if length == WAKE else program.add(now, int(length))
        self._cancel_off_retry()
        self._manual_unlisten()
        self.manual_until = until
        self._manual_end = async_track_point_in_time(self.hass, self._manual_over, until)
        self._manual_unsub = async_track_state_change_event(self.hass, self.device.entity_id, self._manual_state)
        await self._manual_save()
        _LOGGER.info("%s: runs without a program until %s", self.entry.title, _ampm(dt_util.as_local(until)))
        self._notify()
        if set_timer:
            await self.device.async_run_for(self._manual_left())

    def _manual_unlisten(self) -> None:
        for name in ("_manual_end", "_manual_unsub", "_manual_off"):
            if unsub := getattr(self, name):
                unsub()
                setattr(self, name, None)

    async def _manual_stop(self) -> None:
        """The run without a program is over (switched off, its time up, or a program starting)."""
        if self.manual_until is None:
            return
        self._manual_unlisten()
        self.manual_until = None
        if not self.running:
            self.device.cancel()  # (a BedJet's timer top-up)
        await self._manual_save()
        self._notify()

    async def _manual_save(self) -> None:
        await self._manual_store.async_save(
            {"length": self.length, "until": self.manual_until.isoformat() if self.manual_until else None})

    async def _manual_restore(self) -> None:
        saved = await self._manual_store.async_load() or {}
        self.length = saved.get("length")
        until = dt_util.parse_datetime(saved["until"]) if saved.get("until") else None
        if until is None or (await self._store.async_load()):
            return
        now = dt_util.now()
        if until > now and not self.device.is_off:
            # Carry on: our end again, and the BedJet's timer in the background (its Bluetooth link may still be
            # connecting).
            await self._manual_begin(self.length, until=until, set_timer=False)
            self.entry.async_create_background_task(self.hass, self.device.async_run_for(self._manual_left()),
                                                    f"{DOMAIN} run for")
            return
        if until <= now and now - until < LATE_OFF and not self.device.is_off:
            _LOGGER.info("%s: its run without a program ended during the restart: switched off", self.entry.title)
            await self._switch_off()
        await self._manual_store.async_save({"length": self.length, "until": None})

    @callback
    def _manual_over(self, _now: dt.datetime) -> None:
        self._manual_end = None
        self.entry.async_create_background_task(self.hass, self._manual_finish(), f"{DOMAIN} run for")

    async def _manual_finish(self) -> None:
        if self.running or self.manual_until is None:
            return
        _LOGGER.info("%s: its run without a program is over", self.entry.title)
        await self._manual_stop()
        await self._switch_off()

    @callback
    def _manual_state(self, event: Event[EventStateChangedData]) -> None:
        """Switched off another way (its remote, its own timer): the run is over, after OFF_GRACE_S (not a blip)."""
        new = event.data["new_state"]
        if new is not None and new.state != "off":
            if self._manual_off:
                self._manual_off()
                self._manual_off = None
            return
        if new is not None and not self._manual_off:
            self._manual_off = async_call_later(self.hass, OFF_GRACE_S, self._manual_off_for_a_while)

    async def _manual_off_for_a_while(self, _now: dt.datetime) -> None:
        self._manual_off = None
        if self.device.is_off:
            await self._manual_stop()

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
        if self.run and self.run.get("index") == i:
            self._unsent, self.run["sent"] = None, i

    # ----- the program -----
    def _cancel(self, keep_task: bool = False) -> None:
        """Cancel the next scheduled step (and a step being sent, unless it is the caller)."""
        for name in ("_timer", "_retry"):
            if unsub := getattr(self, name):
                unsub()
                setattr(self, name, None)
        task = self._task
        if task and not keep_task and task is not asyncio.current_task() and not task.done():
            task.cancel()
        if not keep_task:
            self._task = None

    def _start(self, coro) -> None:
        """Run `coro` as the program's one task: a step still being sent (waiting for an unreachable bed, say) gives
        way to it."""
        old = self._task
        if old and old is not asyncio.current_task() and not old.done():
            old.cancel()
        self._task = self.entry.async_create_background_task(self.hass, coro, f"{DOMAIN} step")

    def _busy(self) -> bool:
        return self._task is not None and not self._task.done()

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
        # Not on a sick night: it isn't how they sleep when well. And not a step the bed never got.
        if (self.run.get("index") != i or step["key"] not in learn.OBSERVED or self.run.get("hold")
                or self.run.get("sick") or self.run.get("sent") != i):
            return
        night = dt_util.as_local(dt_util.parse_datetime(self.run["started"])).date().isoformat()
        # (Against what the bed can do: a phase planned over its range reads as that range's end, not as a change.)
        self.observations = learn.observe(self.observations, night, step["key"], self.device.clamp(step["temp"]),
                                          self.device.target_temp(),
                                          normal=self.device.clamp(step.get("normal_temp", step["temp"])))
        self._learn_store.async_delay_save(lambda: {"observations": self.observations}, 10)
        self._learned()

    @callback
    def _learned(self) -> None:
        """The observations changed: what they say goes to the planner and the AI (coordinator.profile), and to
        Repairs."""
        self.coordinator.observations = self.observations
        self.update_suggestions()

    @callback
    def update_suggestions(self) -> None:
        """A Repairs suggestion for each phase the sleeper keeps changing the same way; removed when that stops."""
        unit = self.hass.config.units.temperature_unit
        self.suggestions = learn.suggestions(self.observations, self.coordinator.base_program()[0], unit,
                                             self.device.temp_limits())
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
        """Make a phase's suggested temperature the sleeper's normal one (from Repairs): in their own biorhythm,
        which the suggestion was measured against."""
        o = self.entry.options
        prog = [dict(s, temp=to) if s["key"] == key else s for s in self.coordinator.base_program()[0]]
        if self.coordinator.ai_mode and (o.get(CONF_PROGRAM_SOURCE) or "mine") == "recommended" and o.get(CONF_MY_PROGRAM):
            # The AI biorhythm over the recommended program: their own biorhythm is its baseline.
            new = {**o, CONF_MY_PROGRAM: prog}
        else:
            # (A recommended program with a change of theirs is theirs from now on.)
            new = {**o, CONF_PROGRAM: prog, CONF_MY_PROGRAM: prog, CONF_PROGRAM_SOURCE: "mine"}
        self.hass.config_entries.async_update_entry(self.entry, options=new)
        self.observations = learn.forget(self.observations, key)
        await self._learn_store.async_save({"observations": self.observations})
        self._learned()
        await self.coordinator.async_request_refresh()

    async def _run_step(self, i: int, again: bool = False) -> None:
        """Send step i to the bed. A bed that can't be reached, or a command that fails (a Bluetooth link dropping),
        doesn't hold the program up: the step counts as begun, and it is sent when the bed is back (_state_changed)
        or at the next try (every STEP_RETRY_S while it lasts). `again`: such a later try."""
        sched = self.run["schedule"]
        step = sched[i]
        if not again:
            self._cancel_retry()
            if i > 0:
                self._observe_end_of(i - 1)
        end = dt_util.parse_datetime(step["end"])
        last = i == len(sched) - 1
        self._unsent = i
        resume = False
        for attempt in range(1, STEP_ATTEMPTS + 1):
            try:
                if not await self.device.async_wait_available(UNAVAILABLE_WAIT_S):
                    _LOGGER.log(logging.DEBUG if again else logging.WARNING,
                                "%s: the device can't be reached; step %s is sent when it is back", self.entry.title,
                                step["key"])
                    break
                resume, self._resume = resume or self._resume, False
                if self._off_timer and not resume:
                    # Switched off a moment ago, by hand for all we know: nothing is sent to it. Back on within
                    # OFF_GRACE_S, it gets the step then (_state_changed); still off after that, the program ends.
                    break
                minutes = max(1, round(program.minutes_between(dt_util.now(), end)))
                if self.run.get("hold") or (self.run.get("sent") == i and not resume):
                    # Held, or a step the bed already has (after a restart): its settings stay as they are, only its
                    # own timer runs on. (A held bed that switched itself off is switched back on.)
                    await self.device.async_keep(minutes, last, on=resume)
                else:
                    await self.device.async_apply(step, minutes, last)
                self._unsent, self.run["sent"] = None, i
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
        # The step counts as begun either way (the card and sensors show the planned step).
        self.run["index"] = i
        await self._store.async_save(self.run)
        self._notify()
        if self._unsent == i and not self._off_timer:
            self._retry_later(i)
        if not again:
            self._plan_from(i + 1)

    def _cancel_retry(self) -> None:
        if self._retry:
            self._retry()
            self._retry = None

    def _retry_later(self, i: int) -> None:
        self._cancel_retry()
        left = program.minutes_between(dt_util.now(), dt_util.parse_datetime(self.run["schedule"][i]["end"])) * 60
        if left > STEP_RETRY_S:
            self._retry = async_call_later(self.hass, STEP_RETRY_S, partial(self._try_again, i))

    @callback
    def _try_again(self, i: int, _now: dt.datetime) -> None:
        self._retry = None
        if self.running and self._unsent == i and self.run.get("index") == i and not self._busy():
            self._start(self._run_step(i, again=True))

    # ----- switched off by hand -----
    # Off for OFF_GRACE_S (not a blip while a Bluetooth link reconnects or the device changes mode) ends the program.
    @callback
    def _state_changed(self, event: Event[EventStateChangedData]) -> None:
        new, old = event.data["new_state"], event.data["old_state"]
        if new is None or not self.running:
            return
        if new.state in GONE:
            if self._off_timer:  # (when it is back and still off, the wait starts again)
                self._off_timer()
                self._off_timer = None
            return
        i = self.run.get("index")
        current = i is not None and i < len(self.run["schedule"])
        if new.state != "off":
            self._was_on = True
            if self._off_timer:
                self._off_timer()
                self._off_timer = None
            # On again (back after being unreachable, or switched on again within the wait) with a step it missed:
            # that step now.
            if self._unsent is not None and self._unsent == i and current and not self._busy():
                self._start(self._run_step(i, again=True))
            return
        back = old is not None and old.state in GONE
        was_on, self._was_on = self._was_on, False
        if (back and was_on and self.device.ran_out()
                and dt_util.now() < dt_util.parse_datetime(self.run["end"]) - RAN_OUT_NEAR_END):
            # It was on when it dropped out, and its own run timer has run out since (the top-up never arrived): it
            # switched itself off, nobody did. The step running now switches it back on.
            _LOGGER.info("%s: the bed's own timer ran out while it couldn't be reached; switching it back on",
                         self.entry.title)
            self._resume = True
            if current and not self._busy():
                self._start(self._run_step(i, again=True))
            return
        if not self._off_timer:
            self._off_timer = async_call_later(self.hass, OFF_GRACE_S, self._off_for_a_while)

    async def _off_for_a_while(self, _now: dt.datetime) -> None:
        self._off_timer = None
        if self.running and self.device.is_off:
            # A device's own timer may end the last step a little early: that's the program finishing.
            near_end = dt_util.now() >= dt_util.parse_datetime(self.run["end"]) - RAN_OUT_NEAR_END
            await self.async_stop("finished" if near_end else "switched off by hand", turn_off=False)
