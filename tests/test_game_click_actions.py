from __future__ import annotations

import shutil
import unittest
import uuid
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from uma_assistant.devices.base import NormalizedPoint, ViewportGeometry
from uma_assistant.devices.click_actions import ClickActionError, GameClickExecutor
from uma_assistant.devices.steam import SteamBackend
from uma_assistant.devices import win32
from uma_assistant.domain.enums import DeviceKind
from uma_assistant.domain.models import DeviceDescriptor
from uma_assistant.runtime.event_log import EventLog
from uma_assistant.runtime.control import ExecutionControl, RunStopped


class FakeClickBackend:
    def __init__(self, *, fail: bool = False) -> None:
        self.capabilities = SimpleNamespace(input_tap=True, min_action_interval_ms=0)
        self.click_mode = "window_message"
        self.taps: list[NormalizedPoint] = []
        self.fail = fail
        self.restored = 0

    def capture_game_viewport(self):
        return SimpleNamespace(width=2, height=2, stride=8, data=bytes(16))

    def health_check(self) -> bool:
        return True

    def get_viewport_geometry(self) -> ViewportGeometry:
        return ViewportGeometry(width=100, height=50, offset_x=10, offset_y=20)

    def normalize_point(self, point: NormalizedPoint) -> tuple[int, int]:
        return round(point.x * 99), round(point.y * 49)

    def tap(self, point: NormalizedPoint) -> None:
        if self.fail:
            raise OSError("tap failed")
        self.taps.append(point)

    def restore_window_position(self) -> bool:
        self.restored += 1
        return True


class GameClickExecutorTests(unittest.TestCase):
    def setUp(self) -> None:
        self.root = Path.cwd() / ".tmp_tests" / uuid.uuid4().hex
        self.root.mkdir(parents=True)
        self.log = EventLog(self.root / "events.jsonl")

    def tearDown(self) -> None:
        shutil.rmtree(self.root, ignore_errors=True)

    def test_click_captures_before_after_and_logs_real_action(self) -> None:
        backend = FakeClickBackend()
        executor = GameClickExecutor(backend, self.root / "screens", event_log=self.log, settle_seconds=0)
        result = executor.click(NormalizedPoint(0.25, 0.5), action_id="task.test_click", label="测试点击")

        self.assertEqual(backend.taps, [NormalizedPoint(0.25, 0.5)])
        self.assertEqual(result.pixel, (25, 24))
        self.assertEqual(result.screen, (35, 44))
        self.assertTrue(Path(result.before_screenshot).is_file())
        self.assertTrue(Path(result.after_screenshot).is_file())
        self.assertTrue(executor.restore_window_position())
        self.assertEqual(backend.restored, 1)
        kinds = [item["kind"] for item in self.log.tail()]
        self.assertEqual(kinds, ["game_click.started", "game_click.completed", "game_click.window_restored"])

    def test_click_failure_is_logged_and_does_not_claim_completion(self) -> None:
        backend = FakeClickBackend(fail=True)
        executor = GameClickExecutor(backend, self.root / "screens", event_log=self.log, settle_seconds=0)
        with self.assertRaises(ClickActionError):
            executor.click(NormalizedPoint(0.5, 0.5), action_id="task.fail")
        kinds = [item["kind"] for item in self.log.tail()]
        self.assertEqual(kinds, ["game_click.started", "game_click.failed"])

    def test_stopped_control_blocks_click_before_cursor_action(self) -> None:
        backend = FakeClickBackend()
        control = ExecutionControl("scan:test")
        control.request_stop("stop now")
        executor = GameClickExecutor(
            backend,
            self.root / "screens",
            event_log=self.log,
            settle_seconds=0,
            control=control,
        )
        with self.assertRaises(RunStopped):
            executor.click(NormalizedPoint(0.5, 0.5), action_id="blocked.click")
        self.assertEqual(backend.taps, [])

    def test_window_alignment_places_target_client_pixel_under_stationary_cursor(self) -> None:
        position = SteamBackend.aligned_window_position(
            window_rect=(100, 200, 800, 600),
            client_origin=(108, 231),
            cursor=(500, 400),
            target_pixel=(200, 100),
        )
        self.assertEqual(position, (292, 269))

    def test_window_message_tap_moves_window_not_real_cursor(self) -> None:
        backend = SteamBackend("window_message")
        backend._hwnd = 123
        backend.normalize_point = lambda _point: (100, 50)
        messages: list[tuple[int, int, int, int]] = []
        moves: list[tuple[int, int, int, int, int]] = []

        with (
            patch("uma_assistant.devices.steam.win32.is_window", return_value=True),
            patch("uma_assistant.devices.steam.win32.is_hung", return_value=False),
            patch("uma_assistant.devices.steam.win32.is_foreground", return_value=False),
            patch("uma_assistant.devices.steam.win32.window_rect", return_value=(10, 20, 800, 600)),
            patch("uma_assistant.devices.steam.win32.client_to_screen", return_value=(18, 51)),
            patch("uma_assistant.devices.steam.win32.cursor_pos", return_value=(500, 400)),
            patch("uma_assistant.devices.steam.win32.move_cursor") as move_cursor,
            patch("uma_assistant.devices.steam.win32.mouse_down") as mouse_down,
            patch("uma_assistant.devices.steam.win32.mouse_up") as mouse_up,
            patch(
                "uma_assistant.devices.steam.win32.post_message",
                side_effect=lambda hwnd, msg, wparam, lparam: messages.append((hwnd, msg, wparam, lparam)),
            ),
            patch(
                "uma_assistant.devices.steam.win32.move_window",
                side_effect=lambda hwnd, x, y, width, height: moves.append((hwnd, x, y, width, height)),
            ),
        ):
            backend.tap(NormalizedPoint(0.5, 0.5))
            self.assertTrue(backend.restore_window_position())

        move_cursor.assert_not_called()
        mouse_down.assert_not_called()
        mouse_up.assert_not_called()
        self.assertEqual(moves[0], (123, 392, 319, 800, 600))
        self.assertEqual(moves[1], (123, 10, 20, 800, 600))
        self.assertEqual(messages[0][1:], (0x0006, 1, 0))
        self.assertEqual(messages[1][1], 0x0201)
        self.assertEqual(messages[2][1], 0x0202)

    def test_steam_device_list_ignores_hidden_helper_windows(self) -> None:
        game = win32.WindowInfo(100, 10, "UmamusumePrettyDerby_Jpn", r"C:\Games\Uma\UmamusumePrettyDerby_Jpn.exe", True, False)
        ime = win32.WindowInfo(101, 10, "Default IME", r"C:\Games\Uma\UmamusumePrettyDerby_Jpn.exe", False, False)
        with (
            patch("uma_assistant.devices.steam.win32.enumerate_windows", return_value=[ime, game]),
            patch("uma_assistant.devices.steam.win32.client_rect", side_effect=lambda hwnd: (1881, 1058) if hwnd == 100 else (0, 0)),
        ):
            devices = SteamBackend().list_devices()
        self.assertEqual(len(devices), 1)
        self.assertEqual(devices[0].device_id, "steam:10:100")
        self.assertEqual(devices[0].resolution, "1881x1058")

    def test_stale_steam_device_id_reconnects_to_current_visible_window(self) -> None:
        current = DeviceDescriptor(
            device_id="steam:41624:11929768",
            backend_id="steam_pc",
            display_name="UmamusumePrettyDerby_Jpn",
            kind=DeviceKind.WINDOWS_WINDOW,
            serial_reference="41624",
            resolution="1881x1058",
            details={"hwnd": 11929768, "pid": 41624},
        )
        backend = SteamBackend()
        with (
            patch.object(backend, "list_devices", return_value=[current]),
            patch("uma_assistant.devices.steam.win32.is_window", return_value=True),
        ):
            connected = backend.connect("steam:51268:2296824")
        self.assertEqual(connected.device_id, current.device_id)
        self.assertEqual(backend._hwnd, 11929768)


if __name__ == "__main__":
    unittest.main()
