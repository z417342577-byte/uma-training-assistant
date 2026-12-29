from __future__ import annotations

import threading
import time
from dataclasses import asdict, dataclass
from enum import Enum


class ControlState(str, Enum):
    RUNNING = "running"
    PAUSED = "paused"
    STOPPING = "stopping"
    STOPPED = "stopped"
    COMPLETED = "completed"
    FAILED = "failed"


TERMINAL_STATES = {ControlState.STOPPED, ControlState.COMPLETED, ControlState.FAILED}


class RunStopped(RuntimeError):
    def __init__(self, reason: str = "用户停止任务") -> None:
        super().__init__(reason)
        self.reason = reason or "用户停止任务"


@dataclass(slots=True)
class ControlSnapshot:
    name: str
    kind: str
    state: str
    reason: str
    created_at: float
    updated_at: float
    elapsed_seconds: float
    paused_seconds: float
    checkpoint: str = ""

    def as_dict(self) -> dict:
        return asdict(self)


class ExecutionControl:
    """Thread-safe pause/resume/stop control checked before automated actions."""

    def __init__(self, name: str) -> None:
        self.name = name
        self.kind = name.split(":", 1)[0]
        self._condition = threading.Condition()
        self._state = ControlState.RUNNING
        self._stop_requested = False
        self._reason = ""
        self._created_at = time.time()
        self._updated_at = self._created_at
        self._paused_at: float | None = None
        self._paused_total = 0.0
        self._checkpoint = ""

    @property
    def state(self) -> ControlState:
        with self._condition:
            return self._state

    @property
    def stop_requested(self) -> bool:
        with self._condition:
            return self._stop_requested

    @property
    def terminal(self) -> bool:
        with self._condition:
            return self._state in TERMINAL_STATES

    def _accumulate_pause(self, now: float) -> None:
        if self._paused_at is not None:
            self._paused_total += max(0.0, now - self._paused_at)
            self._paused_at = None

    def request_pause(self, reason: str = "用户暂停") -> bool:
        with self._condition:
            if self._stop_requested or self._state is not ControlState.RUNNING:
                return False
            self._state = ControlState.PAUSED
            self._reason = reason
            self._paused_at = time.time()
            self._updated_at = self._paused_at
            self._condition.notify_all()
            return True

    def request_resume(self) -> bool:
        with self._condition:
            if self._stop_requested or self._state is not ControlState.PAUSED:
                return False
            now = time.time()
            self._accumulate_pause(now)
            self._state = ControlState.RUNNING
            self._reason = "已继续运行"
            self._updated_at = now
            self._condition.notify_all()
            return True

    def request_stop(self, reason: str = "用户停止任务") -> bool:
        with self._condition:
            if self._state in TERMINAL_STATES or self._stop_requested:
                return False
            now = time.time()
            self._accumulate_pause(now)
            self._stop_requested = True
            self._state = ControlState.STOPPING
            self._reason = reason or "用户停止任务"
            self._updated_at = now
            self._condition.notify_all()
            return True

    def checkpoint(self, name: str = "") -> None:
        with self._condition:
            if name:
                self._checkpoint = name
            while self._state is ControlState.PAUSED and not self._stop_requested:
                self._condition.wait(0.2)
            if self._stop_requested or self._state is ControlState.STOPPING:
                raise RunStopped(self._reason or "用户停止任务")

    def finish(self, state: str | ControlState = ControlState.COMPLETED, reason: str = "") -> ControlSnapshot:
        target = ControlState(state)
        with self._condition:
            if target not in TERMINAL_STATES:
                raise ValueError(f"非终止控制状态：{target.value}")
            now = time.time()
            self._accumulate_pause(now)
            if self._stop_requested or target is ControlState.STOPPED:
                self._state = ControlState.STOPPED
            else:
                self._state = target
            if reason:
                self._reason = reason
            self._updated_at = now
            self._condition.notify_all()
            return self._snapshot(now)

    def _snapshot(self, now: float) -> ControlSnapshot:
        paused = self._paused_total + (max(0.0, now - self._paused_at) if self._paused_at is not None else 0.0)
        return ControlSnapshot(
            name=self.name,
            kind=self.kind,
            state=self._state.value,
            reason=self._reason,
            created_at=self._created_at,
            updated_at=self._updated_at,
            elapsed_seconds=round(max(0.0, now - self._created_at - paused), 3),
            paused_seconds=round(paused, 3),
            checkpoint=self._checkpoint,
        )

    def snapshot(self) -> ControlSnapshot:
        with self._condition:
            return self._snapshot(time.time())
