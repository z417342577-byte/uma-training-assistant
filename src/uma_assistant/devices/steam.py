from __future__ import annotations

import time

from uma_assistant.domain.enums import BackendFamily, BackendStatus, DeviceKind, ScopeStatus
from uma_assistant.domain.models import (
    DeviceBackendDescriptor,
    DeviceCapabilities,
    DeviceDescriptor,
)

from . import win32
from .base import (
    CapturedViewport,
    DeviceBackend,
    DeviceNotConnectedError,
    NormalizedPoint,
    UnsupportedCapabilityError,
    ViewportGeometry,
)


class SteamBackend(DeviceBackend):
    TITLE_HINTS = ("UmamusumePrettyDerby_Jpn", "ウマ娘")
    PROCESS_HINTS = ("UmamusumePrettyDerby_Jpn", "umamusume")

    def __init__(self) -> None:
        self._hwnd: int | None = None
        self._device: DeviceDescriptor | None = None

    @property
    def descriptor(self) -> DeviceBackendDescriptor:
        return DeviceBackendDescriptor(
            backend_id="steam_pc",
            display_name="Steam PC",
            family=BackendFamily.WINDOWS_CLIENT,
            scope_status=ScopeStatus.IN_SCOPE,
            backend_status=BackendStatus.AVAILABLE,
            transport_summary="Win32 客户区捕获与键鼠输入",
            supported_device_kinds=[DeviceKind.WINDOWS_WINDOW],
            capabilities=DeviceCapabilities(
                supported_resolutions=["自适应窗口客户区"],
                min_action_interval_ms=90,
            ),
            implementation_version="0.1.0",
        )

    @classmethod
    def _matches(cls, window: win32.WindowInfo) -> bool:
        title = window.title.casefold()
        path = window.process_path.casefold()
        title_match = any(hint.casefold() in title for hint in cls.TITLE_HINTS)
        process_match = any(hint.casefold() in path for hint in cls.PROCESS_HINTS)
        return title_match or process_match

    def list_devices(self) -> list[DeviceDescriptor]:
        devices: list[DeviceDescriptor] = []
        for window in win32.enumerate_windows():
            if not self._matches(window):
                continue
            try:
                width, height = win32.client_rect(window.hwnd)
                resolution = f"{width}x{height}"
            except OSError:
                resolution = ""
            device_id = f"steam:{window.pid}:{window.hwnd}"
            title = window.title or window.process_path.rsplit("\\", 1)[-1] or "Umamusume"
            devices.append(
                DeviceDescriptor(
                    device_id=device_id,
                    backend_id="steam_pc",
                    display_name=title,
                    kind=DeviceKind.WINDOWS_WINDOW,
                    serial_reference=str(window.pid),
                    connected=self._hwnd == window.hwnd,
                    resolution=resolution,
                    details={"hwnd": window.hwnd, "pid": window.pid, "process_path": window.process_path},
                )
            )
        return devices

    def connect(self, device_id: str) -> DeviceDescriptor:
        matches = [device for device in self.list_devices() if device.device_id == device_id]
        if not matches:
            raise DeviceNotConnectedError(f"未找到 Steam 游戏窗口：{device_id}")
        device = matches[0]
        hwnd = int(device.details["hwnd"])
        if not win32.is_window(hwnd):
            raise DeviceNotConnectedError("游戏窗口已经关闭")
        self._hwnd = hwnd
        self._device = device
        return device

    def disconnect(self) -> None:
        self._hwnd = None
        self._device = None

    def _require_hwnd(self) -> int:
        if self._hwnd is None or not win32.is_window(self._hwnd):
            self._hwnd = None
            raise DeviceNotConnectedError("Steam 后端尚未连接或游戏窗口已关闭")
        return self._hwnd

    def capture_game_viewport(self) -> CapturedViewport:
        hwnd = self._require_hwnd()
        width, height, data = win32.capture_client_bgra(hwnd)
        return CapturedViewport(
            width=width,
            height=height,
            stride=width * 4,
            pixel_format="BGRA",
            data=data,
            metadata={"backend_id": "steam_pc", "hwnd": hwnd},
        )

    def get_viewport_geometry(self) -> ViewportGeometry:
        return win32.geometry_for_window(self._require_hwnd())

    def normalize_point(self, point: NormalizedPoint) -> tuple[int, int]:
        geometry = self.get_viewport_geometry()
        clamped = point.clamped()
        return round(clamped.x * (geometry.width - 1)), round(clamped.y * (geometry.height - 1))

    def _screen_point(self, point: NormalizedPoint) -> tuple[int, int]:
        x, y = self.normalize_point(point)
        geometry = self.get_viewport_geometry()
        return geometry.offset_x + x, geometry.offset_y + y

    def tap(self, point: NormalizedPoint) -> None:
        self.restore_and_focus()
        x, y = self._screen_point(point)
        win32.move_cursor(x, y)
        win32.mouse_down()
        time.sleep(0.06)
        win32.mouse_up()

    def double_tap(self, point: NormalizedPoint) -> None:
        self.tap(point)
        time.sleep(0.12)
        self.tap(point)

    def drag(self, start: NormalizedPoint, end: NormalizedPoint, duration_ms: int = 300) -> None:
        self.restore_and_focus()
        x1, y1 = self._screen_point(start)
        x2, y2 = self._screen_point(end)
        steps = max(2, min(30, duration_ms // 25))
        win32.move_cursor(x1, y1)
        win32.mouse_down()
        try:
            for index in range(1, steps + 1):
                ratio = index / steps
                win32.move_cursor(round(x1 + (x2 - x1) * ratio), round(y1 + (y2 - y1) * ratio))
                time.sleep((duration_ms / 1000.0) / steps)
        finally:
            win32.mouse_up()

    def scroll(self, point: NormalizedPoint, direction: str, amount: int = 1) -> None:
        if direction not in {"up", "down"}:
            raise ValueError("direction 必须为 up 或 down")
        self.restore_and_focus()
        x, y = self._screen_point(point)
        win32.move_cursor(x, y)
        delta = int(amount) * 120 * (1 if direction == "up" else -1)
        win32.mouse_wheel(delta)

    def long_press(self, point: NormalizedPoint, duration_ms: int = 800) -> None:
        self.restore_and_focus()
        x, y = self._screen_point(point)
        win32.move_cursor(x, y)
        win32.mouse_down()
        try:
            time.sleep(max(duration_ms, 0) / 1000.0)
        finally:
            win32.mouse_up()

    def input_text(self, text: str) -> None:
        if not self.capabilities.text_input:
            raise UnsupportedCapabilityError("当前后端不支持文本输入")
        self.restore_and_focus()
        win32.send_unicode_text(text)

    def restore_and_focus(self) -> None:
        win32.restore_and_focus_window(self._require_hwnd())

    def health_check(self) -> bool:
        if self._hwnd is None or not win32.is_window(self._hwnd):
            return False
        try:
            width, height = win32.client_rect(self._hwnd)
            return width > 0 and height > 0
        except OSError:
            return False
