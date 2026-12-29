from __future__ import annotations

import os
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
    DeviceBackendError,
    DeviceNotConnectedError,
    NormalizedPoint,
    UnsupportedCapabilityError,
    ViewportGeometry,
)


class SteamBackend(DeviceBackend):
    TITLE_HINTS = ("UmamusumePrettyDerby_Jpn", "ウマ娘")
    PROCESS_HINTS = ("UmamusumePrettyDerby_Jpn", "umamusume")
    CLICK_MODES = ("window_message", "physical_cursor")

    def __init__(self, click_mode: str | None = None) -> None:
        self._hwnd: int | None = None
        self._device: DeviceDescriptor | None = None
        selected = (click_mode or os.environ.get("UMA_CLICK_MODE") or "window_message").strip().lower()
        self.click_mode = selected if selected in self.CLICK_MODES else "window_message"
        self._automation_window_rect: tuple[int, int, int, int] | None = None

    @property
    def descriptor(self) -> DeviceBackendDescriptor:
        return DeviceBackendDescriptor(
            backend_id="steam_pc",
            display_name="Steam PC",
            family=BackendFamily.WINDOWS_CLIENT,
            scope_status=ScopeStatus.IN_SCOPE,
            backend_status=BackendStatus.AVAILABLE,
            transport_summary="Win32 客户区捕获、后台窗口消息点击与真实光标回退",
            supported_device_kinds=[DeviceKind.WINDOWS_WINDOW],
            capabilities=DeviceCapabilities(
                supported_resolutions=["自适应窗口客户区"],
                min_action_interval_ms=90,
            ),
            implementation_version="0.1.0",
        )

    @classmethod
    def _matches(cls, window: win32.WindowInfo) -> bool:
        if not window.visible:
            return False
        title = window.title.casefold()
        path = window.process_path.casefold()
        if title in {"default ime", "msctfime ui"}:
            return False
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
                if width <= 0 or height <= 0:
                    continue
                resolution = f"{width}x{height}"
            except OSError:
                continue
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
        devices = self.list_devices()
        if not devices:
            raise DeviceNotConnectedError(f"未找到 Steam 游戏窗口：{device_id}")
        match = next((device for device in devices if device.device_id == device_id), None)
        if match is None and device_id.startswith("steam:"):
            if len(devices) == 1:
                match = devices[0]
            else:
                parts = device_id.split(":")
                old_pid = parts[1] if len(parts) > 1 else ""
                same_pid = [device for device in devices if device.serial_reference == old_pid]
                match = same_pid[0] if len(same_pid) == 1 else None
        if match is None:
            raise DeviceNotConnectedError(f"未找到 Steam 游戏窗口：{device_id}")
        device = match
        hwnd = int(device.details["hwnd"])
        if not win32.is_window(hwnd):
            raise DeviceNotConnectedError("游戏窗口已经关闭")
        self._hwnd = hwnd
        self._device = device
        return device

    def disconnect(self) -> None:
        self.restore_window_position()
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

    def _clickable_screen_point(self, point: NormalizedPoint) -> tuple[int, int]:
        self.restore_and_focus()
        hwnd = self._require_hwnd()
        x, y = self._screen_point(point)
        if not win32.point_targets_window(hwnd, x, y):
            raise DeviceBackendError(f"目标坐标 ({x}, {y}) 当前未命中游戏窗口，已取消鼠标操作")
        return x, y

    @staticmethod
    def aligned_window_position(
        window_rect: tuple[int, int, int, int],
        client_origin: tuple[int, int],
        cursor: tuple[int, int],
        target_pixel: tuple[int, int],
    ) -> tuple[int, int]:
        """Return the window origin that places a client pixel under the stationary cursor."""
        window_x, window_y, _window_width, _window_height = window_rect
        client_x, client_y = client_origin
        cursor_x, cursor_y = cursor
        target_x, target_y = target_pixel
        frame_x = client_x - window_x
        frame_y = client_y - window_y
        return cursor_x - target_x - frame_x, cursor_y - target_y - frame_y

    def _remember_window_position(self, hwnd: int) -> None:
        if self._automation_window_rect is None:
            self._automation_window_rect = win32.window_rect(hwnd)

    def restore_window_position(self) -> bool:
        if self._automation_window_rect is None:
            return False
        rect = self._automation_window_rect
        if self._hwnd is None or not win32.is_window(self._hwnd):
            self._automation_window_rect = None
            return False
        win32.move_window(self._hwnd, *rect)
        self._automation_window_rect = None
        return True

    def _wait_cursor_idle(self, timeout_seconds: float = 2.0) -> None:
        previous = win32.cursor_pos()
        started = time.monotonic()
        while time.monotonic() - started < timeout_seconds:
            time.sleep(0.05)
            current = win32.cursor_pos()
            elapsed = max(time.monotonic() - started, 0.05)
            distance = ((current[0] - previous[0]) ** 2 + (current[1] - previous[1]) ** 2) ** 0.5
            if distance / elapsed <= 50.0:
                return
            previous = current
            started = time.monotonic()

    def _align_client_point_under_cursor(self, hwnd: int, pixel: tuple[int, int]) -> None:
        cursor = win32.cursor_pos()
        rect = win32.window_rect(hwnd)
        origin = win32.client_to_screen(hwnd, 0, 0)
        x, y = self.aligned_window_position(rect, origin, cursor, pixel)
        win32.move_window(hwnd, x, y, rect[2], rect[3])

    def _prepare_window_message_input(self, hwnd: int) -> None:
        if win32.is_hung(hwnd):
            raise DeviceBackendError("游戏窗口当前无响应，已取消后台窗口点击")
        if win32.is_foreground(hwnd):
            win32.release_foreground(hwnd)

    def _window_message_tap(self, point: NormalizedPoint) -> None:
        hwnd = self._require_hwnd()
        self._prepare_window_message_input(hwnd)
        pixel_x, pixel_y = self.normalize_point(point)
        self._remember_window_position(hwnd)
        win32.post_message(hwnd, win32.WM_ACTIVATE, win32.WA_ACTIVE, 0)
        self._wait_cursor_idle()
        self._align_client_point_under_cursor(hwnd, (pixel_x, pixel_y))
        lparam = (pixel_y << 16) | (pixel_x & 0xFFFF)
        win32.post_message(hwnd, win32.WM_LBUTTONDOWN, win32.MK_LBUTTON, lparam)
        time.sleep(0.06)
        win32.post_message(hwnd, win32.WM_LBUTTONUP, 0, lparam)

    def _physical_tap(self, point: NormalizedPoint) -> None:
        x, y = self._clickable_screen_point(point)
        win32.move_cursor(x, y)
        time.sleep(0.04)
        win32.mouse_down()
        time.sleep(0.06)
        win32.mouse_up()

    def tap(self, point: NormalizedPoint) -> None:
        if self.click_mode == "window_message":
            self._window_message_tap(point)
        else:
            self._physical_tap(point)

    def double_tap(self, point: NormalizedPoint) -> None:
        self.tap(point)
        time.sleep(0.12)
        self.tap(point)

    def drag(self, start: NormalizedPoint, end: NormalizedPoint, duration_ms: int = 300) -> None:
        if self.click_mode == "window_message":
            hwnd = self._require_hwnd()
            self._prepare_window_message_input(hwnd)
            pixel_start = self.normalize_point(start)
            pixel_end = self.normalize_point(end)
            self._remember_window_position(hwnd)
            win32.post_message(hwnd, win32.WM_ACTIVATE, win32.WA_ACTIVE, 0)
            self._wait_cursor_idle()
            self._align_client_point_under_cursor(hwnd, pixel_start)
            x1, y1 = pixel_start
            x2, y2 = pixel_end
            win32.post_message(hwnd, win32.WM_LBUTTONDOWN, win32.MK_LBUTTON, (y1 << 16) | (x1 & 0xFFFF))
            steps = max(2, min(30, max(duration_ms, 0) // 25))
            try:
                for index in range(1, steps + 1):
                    ratio = index / steps
                    current = (round(x1 + (x2 - x1) * ratio), round(y1 + (y2 - y1) * ratio))
                    win32.post_message(hwnd, win32.WM_MOUSEMOVE, win32.MK_LBUTTON, (current[1] << 16) | (current[0] & 0xFFFF))
                    self._align_client_point_under_cursor(hwnd, current)
                    time.sleep((duration_ms / 1000.0) / steps)
            finally:
                win32.post_message(hwnd, win32.WM_LBUTTONUP, 0, (y2 << 16) | (x2 & 0xFFFF))
            return
        x1, y1 = self._clickable_screen_point(start)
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
        delta = int(amount) * 120 * (1 if direction == "up" else -1)
        if self.click_mode == "window_message":
            hwnd = self._require_hwnd()
            self._prepare_window_message_input(hwnd)
            pixel = self.normalize_point(point)
            self._remember_window_position(hwnd)
            self._wait_cursor_idle()
            self._align_client_point_under_cursor(hwnd, pixel)
            cursor_x, cursor_y = win32.cursor_pos()
            wparam = (delta & 0xFFFF) << 16
            lparam = ((cursor_y & 0xFFFF) << 16) | (cursor_x & 0xFFFF)
            win32.post_message(hwnd, win32.WM_MOUSEWHEEL, wparam, lparam)
            return
        x, y = self._clickable_screen_point(point)
        win32.move_cursor(x, y)
        win32.mouse_wheel(delta)

    def long_press(self, point: NormalizedPoint, duration_ms: int = 800) -> None:
        if self.click_mode == "window_message":
            hwnd = self._require_hwnd()
            self._prepare_window_message_input(hwnd)
            pixel_x, pixel_y = self.normalize_point(point)
            self._remember_window_position(hwnd)
            self._wait_cursor_idle()
            self._align_client_point_under_cursor(hwnd, (pixel_x, pixel_y))
            lparam = (pixel_y << 16) | (pixel_x & 0xFFFF)
            win32.post_message(hwnd, win32.WM_LBUTTONDOWN, win32.MK_LBUTTON, lparam)
            try:
                time.sleep(max(duration_ms, 0) / 1000.0)
            finally:
                win32.post_message(hwnd, win32.WM_LBUTTONUP, 0, lparam)
            return
        x, y = self._clickable_screen_point(point)
        win32.move_cursor(x, y)
        time.sleep(0.04)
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
