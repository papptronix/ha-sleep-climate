"""Sensors: tonight's plan, the step running now, and when the program ends."""
from __future__ import annotations

from typing import Any

from homeassistant.components.sensor import SensorDeviceClass, SensorEntity
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback
from homeassistant.util import dt as dt_util

from .engine.program import PHASES
from .entity import SleepClimateEntity

BIG = frozenset({"steps", "changes", "facts", "mornings", "schedule", "normal_schedule"})


async def async_setup_entry(hass: HomeAssistant, entry, async_add_entities: AddConfigEntryEntitiesCallback) -> None:
    async_add_entities([PlanSensor(entry), PhaseSensor(entry), EndSensor(entry)])


class PlanSensor(SleepClimateEntity, SensorEntity):
    """Tonight's plan, from the latest Oura data: a short summary; the steps, changes and reasons as attributes."""

    _unrecorded_attributes = BIG

    def __init__(self, entry) -> None:
        super().__init__(entry, "plan")

    @property
    def available(self) -> bool:
        return bool(self.data.coordinator.data)

    @property
    def native_value(self) -> str | None:
        d = self.data.coordinator.data
        return d["summary"] if d else None

    @property
    def extra_state_attributes(self) -> dict[str, Any] | None:
        d = self.data.coordinator.data
        if not d:
            return None
        out = {**{k: d[k] for k in ("computed", "for_night", "steps", "changes", "facts", "mornings")},
               "suggestions": self.data.runner.suggestions}
        c = self.data.coordinator
        out["sick_plan"] = c.sick_status(dt_util.now())  # {"on", "signs", "since"} while the ring says ill
        if c.ai_mode:  # the AI program option: its latest design
            a = c.ai or {}
            out.update(ai_summary=a.get("summary"), ai_designed=a.get("computed"), ai_for_night=a.get("for_night"),
                       ai_designing=c.ai_designing, ai_error=c.ai_error)
        return out


class PhaseSensor(SleepClimateEntity, SensorEntity):
    """The step running now ("Off" when no program runs); tonight's schedule as attributes."""

    _unrecorded_attributes = BIG
    _attr_device_class = SensorDeviceClass.ENUM
    _attr_options = ["off", "starting", *PHASES]

    def __init__(self, entry) -> None:
        super().__init__(entry, "phase")

    @property
    def native_value(self) -> str:
        step = self.data.runner.current
        if step:
            return step["key"]
        return "starting" if self.data.runner.running else "off"

    @property
    def extra_state_attributes(self) -> dict[str, Any] | None:
        run = self.data.runner.run
        if not run:
            last = self.data.runner.last
            return {f"last_{k}": v for k, v in last.items()} if last else None
        step = self.data.runner.current or {}
        return {"temperature": step.get("temp"), "fan": step.get("fan"), "step_ends": step.get("end"),
                **{k: run[k] for k in ("summary", "started", "end", "kind", "plan_used", "schedule",
                                        "normal_schedule", "changes")},
                "why": run.get("why"), "goal": run.get("goal"), "note": run.get("note"), "note_refs": run.get("note_refs") or [],
                "note_pending": run.get("note_pending", False), "ai": run.get("ai", False),
                "ai_fallback": run.get("ai_fallback"), "sick": bool(run.get("sick"))}


class EndSensor(SleepClimateEntity, SensorEntity):
    """When tonight's program ends (the wake-up time)."""

    _attr_device_class = SensorDeviceClass.TIMESTAMP

    def __init__(self, entry) -> None:
        super().__init__(entry, "ends")

    @property
    def native_value(self):
        run = self.data.runner.run
        return dt_util.parse_datetime(run["end"]) if run else None
