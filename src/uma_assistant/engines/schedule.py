from __future__ import annotations

from dataclasses import dataclass, field


@dataclass(frozen=True, slots=True)
class ScheduleSlot:
    career_year: int
    month: int
    half: str


@dataclass(slots=True)
class RaceEntry:
    slot: ScheduleSlot
    race_id: str
    mandatory: bool = False


@dataclass(slots=True)
class ScheduleAction:
    slot: ScheduleSlot
    action: str  # set / remove / keep
    race_id: str | None
    reason: str


@dataclass(slots=True)
class SchedulePlan:
    actions: list[ScheduleAction] = field(default_factory=list)
    protected_conflicts: list[ScheduleAction] = field(default_factory=list)
    skipped_conflicts: list[ScheduleAction] = field(default_factory=list)


def build_schedule_plan(
    preset_entries: list[RaceEntry],
    existing_entries: list[RaceEntry],
    mandatory_entries: list[RaceEntry],
    *,
    known_race_ids: set[str],
    unavailable_race_ids: set[str] | None = None,
) -> SchedulePlan:
    unavailable = unavailable_race_ids or set()
    mandatory_by_slot = {entry.slot: entry for entry in mandatory_entries}
    existing_by_slot = {entry.slot: entry for entry in existing_entries}
    desired_by_slot = {entry.slot: entry for entry in preset_entries}
    plan = SchedulePlan()

    all_slots = sorted(
        set(existing_by_slot) | set(desired_by_slot) | set(mandatory_by_slot),
        key=lambda slot: (slot.career_year, slot.month, 0 if slot.half == "first" else 1),
    )
    for slot in all_slots:
        mandatory = mandatory_by_slot.get(slot)
        desired = desired_by_slot.get(slot)
        existing = existing_by_slot.get(slot)

        if mandatory is not None:
            if desired is not None and desired.race_id != mandatory.race_id:
                plan.protected_conflicts.append(
                    ScheduleAction(slot, "skip", desired.race_id, "mandatory_target_conflict")
                )
            if existing is None or existing.race_id != mandatory.race_id:
                plan.actions.append(ScheduleAction(slot, "set", mandatory.race_id, "mandatory_target"))
            else:
                plan.actions.append(ScheduleAction(slot, "keep", mandatory.race_id, "already_scheduled"))
            continue

        if desired is None:
            if existing is not None:
                plan.actions.append(ScheduleAction(slot, "remove", None, "not_in_preset"))
            continue

        if desired.race_id not in known_race_ids or desired.race_id in unavailable:
            plan.skipped_conflicts.append(ScheduleAction(slot, "skip", desired.race_id, "unavailable_or_conflict"))
            if existing is not None and existing.race_id != desired.race_id:
                plan.actions.append(ScheduleAction(slot, "remove", None, "conflicting_preset_skipped"))
            continue

        if existing is not None and existing.race_id == desired.race_id:
            plan.actions.append(ScheduleAction(slot, "keep", desired.race_id, "already_scheduled"))
        else:
            plan.actions.append(ScheduleAction(slot, "set", desired.race_id, "preset_difference"))

    return plan
