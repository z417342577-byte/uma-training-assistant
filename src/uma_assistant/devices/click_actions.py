from __future__ import annotations

import re
import threading
import time
import uuid
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path

from uma_assistant.devices.base import DeviceBackend, DeviceBackendError, NormalizedPoint, UnsupportedCapabilityError
from uma_assistant.runtime.event_log import EventLog
from uma_assistant.runtime.control import ExecutionControl
from uma_assistant.runtime.screenshots import save_bgra_png


class ClickActionError(DeviceBackendError):
    pass


@dataclass(slots=True)
class ClickExecutionResult:
    action_id: str
    label: str
    point: NormalizedPoint
    pixel: tuple[int, int] | None = None
    screen: tuple[int, int] | None = None
    viewport: tuple[int, int] | None = None
    before_screenshot: str = ""
    after_screenshot: str = ""
    status: str = "completed"
    error: str = ""
    duration_ms: int = 0
    started_at: str = field(default_factory=lambda: datetime.now(timezone.utc).isoformat())
    finished_at: str = ""


class GameClickExecutor:
    """Execute real window clicks with focus, hit-testing, screenshots and audit events."""

    def __init__(
        self,
        backend: DeviceBackend,
        screenshots_dir: str | Path,
        *,
        event_log: EventLog | None = None,
        task_id: str = "",
        settle_seconds: float = 0.25,
        min_interval_ms: int | None = None,
        control: ExecutionControl | None = None,
    ) -> None:
        self.backend = backend
        self.screenshots_dir = Path(screenshots_dir)
        self.event_log = event_log
        self.task_id = task_id
        self.control = control
        self.settle_seconds = max(0.0, float(settle_seconds))
        configured_interval = backend.capabilities.min_action_interval_ms if min_interval_ms is None else min_interval_ms
        self.min_interval_seconds = max(0, int(configured_interval)) / 1000.0
        self._lock = threading.Lock()
        self._last_click_at = 0.0
        self.last_result: ClickExecutionResult | None = None

    @staticmethod
    def _safe_action_id(action_id: str) -> str:
        compact = re.sub(r"[^0-9A-Za-z_.-]+", "-", action_id.strip()).strip("-.")
        return compact[:64] or "click"

    def _screenshot_path(self, action_id: str, phase: str) -> Path:
        token = uuid.uuid4().hex[:8]
        return self.screenshots_dir / f"click-{self._safe_action_id(action_id)}-{token}-{phase}.png"

    def _write_event(self, kind: str, message: str, **details) -> None:
        if self.event_log is not None:
            self.event_log.write(kind, message, **details)

    def _wait_for_interval(self) -> None:
        remaining = self.min_interval_seconds - (time.monotonic() - self._last_click_at)
        if remaining > 0:
            time.sleep(remaining)

    def _capture(self, action_id: str, phase: str) -> tuple[object, str]:
        captured = self.backend.capture_game_viewport()
        path = save_bgra_png(self._screenshot_path(action_id, phase), captured)
        return captured, str(path)

    def restore_window_position(self) -> bool:
        restore = getattr(self.backend, "restore_window_position", None)
        if restore is None:
            return False
        try:
            restored = bool(restore())
        except Exception as exc:
            self._write_event(
                "game_click.window_restore_failed",
                "恢复游戏窗口位置失败",
                task_id=self.task_id,
                error=str(exc),
            )
            return False
        if restored:
            self._write_event(
                "game_click.window_restored",
                "已恢复游戏窗口到任务前位置",
                task_id=self.task_id,
            )
        return restored

    def click(
        self,
        point: NormalizedPoint,
        *,
        action_id: str,
        label: str = "",
        expected_page: str = "",
        metadata: dict[str, str] | None = None,
    ) -> ClickExecutionResult:
        if not (0.0 <= point.x <= 1.0 and 0.0 <= point.y <= 1.0):
            raise ValueError("点击坐标必须位于 0～1 的归一化客户区范围内")
        if not self.backend.capabilities.input_tap:
            raise UnsupportedCapabilityError("当前设备后端不支持点击")

        normalized = point.clamped()
        action_name = self._safe_action_id(action_id)
        if self.control is not None:
            self.control.checkpoint(f"click:{action_name}")
        started = time.perf_counter()
        started_at = datetime.now(timezone.utc).isoformat()
        with self._lock:
            self._wait_for_interval()
            try:
                if not self.backend.health_check():
                    raise DeviceBackendError("游戏窗口不可用，已取消点击")
                _, before_path = self._capture(action_name, "before")
                geometry = self.backend.get_viewport_geometry()
                pixel_x, pixel_y = self.backend.normalize_point(normalized)
                screen = (geometry.offset_x + pixel_x, geometry.offset_y + pixel_y)
                self._write_event(
                    "game_click.started",
                    label or "准备自动点击游戏窗口",
                    action_id=action_name,
                    task_id=self.task_id,
                    point=normalized,
                    pixel=[pixel_x, pixel_y],
                    screen=list(screen),
                    viewport=[geometry.width, geometry.height],
                    expected_page=expected_page,
                    before_screenshot=before_path,
                    click_mode=getattr(self.backend, "click_mode", ""),
                    metadata=metadata or {},
                )
                self.backend.tap(normalized)
                self._last_click_at = time.monotonic()
                if self.settle_seconds > 0:
                    time.sleep(self.settle_seconds)
                after_path = ""
                try:
                    _, after_path = self._capture(action_name, "after")
                except Exception as exc:
                    self._write_event(
                        "game_click.capture_after_failed",
                        "点击已执行，但点击后截图失败",
                        action_id=action_name,
                        task_id=self.task_id,
                        error=str(exc),
                    )
                result = ClickExecutionResult(
                    action_id=action_name,
                    label=label,
                    point=normalized,
                    pixel=(pixel_x, pixel_y),
                    screen=screen,
                    viewport=(geometry.width, geometry.height),
                    before_screenshot=before_path,
                    after_screenshot=after_path,
                    duration_ms=round((time.perf_counter() - started) * 1000),
                    started_at=started_at,
                    finished_at=datetime.now(timezone.utc).isoformat(),
                )
                self.last_result = result
                self._write_event(
                    "game_click.completed",
                    label or "自动点击已完成",
                    action_id=action_name,
                    task_id=self.task_id,
                    point=normalized,
                    pixel=[pixel_x, pixel_y],
                    screen=list(screen),
                    duration_ms=result.duration_ms,
                    before_screenshot=before_path,
                    after_screenshot=after_path,
                    click_mode=getattr(self.backend, "click_mode", ""),
                )
                return result
            except Exception as exc:
                self._last_click_at = time.monotonic()
                self._write_event(
                    "game_click.failed",
                    "自动点击失败",
                    action_id=action_name,
                    task_id=self.task_id,
                    point=normalized,
                    error=str(exc),
                    duration_ms=round((time.perf_counter() - started) * 1000),
                )
                if isinstance(exc, ClickActionError):
                    raise
                raise ClickActionError(f"自动点击失败：{exc}") from exc

    def click_named(self, ui_pack, name: str, fallback: tuple[float, float], *, label: str = "") -> ClickExecutionResult:
        x, y = ui_pack.point(name, fallback)
        return self.click(NormalizedPoint(x, y), action_id=name, label=label or name)
