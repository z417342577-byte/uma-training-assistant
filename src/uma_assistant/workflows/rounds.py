from __future__ import annotations

from dataclasses import dataclass, field
from enum import Enum


class NextAction(str, Enum):
    GO_HOME_SUCCESS = "go_home_success"
    RUN_AGAIN = "run_again"
    GO_HOME_STOP = "go_home_stop"
    PAUSE = "pause"


@dataclass(slots=True)
class RoundOutcome:
    round_number: int
    factor_meets_target: bool
    saved_safely: bool
    alarms_used: int = 0
    status: str = "completed"
    reason: str = ""
    details: dict = field(default_factory=dict)


def decide_next_action(task, outcome: RoundOutcome) -> tuple[NextAction, str]:
    if outcome.status != "completed":
        return NextAction.PAUSE, "round_not_completed"
    if not outcome.saved_safely:
        return NextAction.PAUSE, "result_not_safely_saved"
    if outcome.factor_meets_target and outcome.saved_safely:
        return NextAction.GO_HOME_SUCCESS, "target_met_and_saved"
    if outcome.alarms_used >= task.max_alarm_per_run:
        return NextAction.GO_HOME_STOP, "alarm_limit_reached"
    if outcome.round_number >= task.max_rounds:
        return NextAction.GO_HOME_STOP, "max_rounds_reached"
    return NextAction.RUN_AGAIN, "continue_next_round"
