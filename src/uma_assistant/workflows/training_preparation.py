from __future__ import annotations

from dataclasses import dataclass
from enum import Enum
from typing import Any


class PreparationAction(str, Enum):
    CONFIGURE = "configure"
    SKIP_MANUAL_COMPLETE = "skip_manual_complete"


@dataclass(frozen=True, slots=True)
class TrainingPreparationStep:
    step_id: str
    label: str
    action: PreparationAction
    preset_id: str
    reason: str
    manual_completed: bool

    def as_dict(self) -> dict[str, Any]:
        return {
            "step_id": self.step_id,
            "label": self.label,
            "action": self.action.value,
            "preset_id": self.preset_id,
            "reason": self.reason,
            "manual_completed": self.manual_completed,
        }


def build_training_preparation_plan(task) -> list[TrainingPreparationStep]:
    """Build deterministic in-game preparation decisions for a training task."""
    inheritance_manual = bool(task.game_inheritance_preset_ready)
    support_manual = bool(task.game_support_preset_ready)
    return [
        TrainingPreparationStep(
            step_id="inheritance",
            label="种马预设",
            action=PreparationAction.SKIP_MANUAL_COMPLETE if inheritance_manual else PreparationAction.CONFIGURE,
            preset_id=str(task.inheritance_loadout_id or "").strip(),
            reason="manual_preset_ready" if inheritance_manual else "configure_in_preparation",
            manual_completed=inheritance_manual,
        ),
        TrainingPreparationStep(
            step_id="support_cards",
            label="支援卡编成",
            action=PreparationAction.SKIP_MANUAL_COMPLETE if support_manual else PreparationAction.CONFIGURE,
            preset_id=str(task.support_loadout_id or "").strip(),
            reason="manual_preset_ready" if support_manual else "configure_in_preparation",
            manual_completed=support_manual,
        ),
    ]


def executable_training_preparation_steps(task) -> list[TrainingPreparationStep]:
    """Return only steps that still require automated in-game configuration."""
    return [
        step
        for step in build_training_preparation_plan(task)
        if step.action is PreparationAction.CONFIGURE
    ]
