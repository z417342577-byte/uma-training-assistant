from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass

from uma_assistant.domain.enums import SupervisorState


class InvalidTransitionError(RuntimeError):
    pass


ALLOWED_TRANSITIONS: dict[SupervisorState, set[SupervisorState]] = {
    SupervisorState.IDLE: {SupervisorState.PRECHECK},
    SupervisorState.PRECHECK: {SupervisorState.OBSERVING, SupervisorState.WAITING_USER, SupervisorState.FAILED},
    SupervisorState.OBSERVING: {
        SupervisorState.OBSERVING,
        SupervisorState.TAKING_OVER,
        SupervisorState.WAITING_USER,
        SupervisorState.COMPLETED,
        SupervisorState.FAILED,
    },
    SupervisorState.TAKING_OVER: {
        SupervisorState.OBSERVING,
        SupervisorState.WAITING_USER,
        SupervisorState.COMPLETED,
        SupervisorState.FAILED,
    },
    SupervisorState.WAITING_USER: {
        SupervisorState.PRECHECK,
        SupervisorState.OBSERVING,
        SupervisorState.TAKING_OVER,
        SupervisorState.FAILED,
    },
    SupervisorState.COMPLETED: {SupervisorState.IDLE},
    SupervisorState.FAILED: {SupervisorState.IDLE},
}


@dataclass(slots=True)
class TransitionRecord:
    previous: SupervisorState
    current: SupervisorState
    reason: str


class WorkflowStateMachine:
    def __init__(
        self,
        initial: SupervisorState = SupervisorState.IDLE,
        on_transition: Callable[[TransitionRecord], None] | None = None,
    ) -> None:
        self.state = initial
        self.on_transition = on_transition
        self.history: list[TransitionRecord] = []

    def can_transition(self, target: SupervisorState) -> bool:
        return target in ALLOWED_TRANSITIONS[self.state]

    def transition(self, target: SupervisorState, reason: str) -> TransitionRecord:
        if not self.can_transition(target):
            raise InvalidTransitionError(f"不允许状态转换：{self.state.value} -> {target.value}")
        record = TransitionRecord(self.state, target, reason)
        self.state = target
        self.history.append(record)
        if self.on_transition:
            self.on_transition(record)
        return record
