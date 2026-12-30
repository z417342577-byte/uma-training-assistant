from __future__ import annotations

import shutil
import unittest
import uuid
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from uma_assistant.recognition.inventory_scanner import InventoryScanResult
from uma_assistant.recognition.profile import ProfileReadResult
from uma_assistant.devices.base import ViewportGeometry
from uma_assistant.runtime.paths import AppPaths
from uma_assistant.service import AppService
from uma_assistant.workflows.game_navigation import ObservedPage


class AutomaticSupportScanTests(unittest.TestCase):
    def setUp(self) -> None:
        self.root = Path.cwd() / ".tmp_tests" / uuid.uuid4().hex
        self.root.mkdir(parents=True)
        self.service = AppService(AppPaths(self.root), bundled_catalog_path=self.root / "missing.json")

    def tearDown(self) -> None:
        shutil.rmtree(self.root, ignore_errors=True)

    def test_automatic_scan_confirms_profile_account_before_support_list(self) -> None:
        settings = self.service.settings()
        settings.llm_scan_enabled = True
        settings.llm_use_library_scan = True
        settings.llm_base_url = "https://llm.example.invalid/v1"
        settings.llm_model = "vision-test"
        self.service.save_settings(settings)

        backend = SimpleNamespace(
            capabilities=SimpleNamespace(min_action_interval_ms=0),
            get_viewport_geometry=lambda: ViewportGeometry(1881, 1058),
        )
        events: list[str] = []
        scanned: list[str] = []

        class FakeNavigator:
            def __init__(self, *args, **kwargs):
                pass

            def goto_profile(self):
                events.append("profile")
                return ObservedPage("profile", "プロフィール 123456789", "profile.png")

            def goto_support_list(self):
                events.append("support_list")
                return ObservedPage("support_card_list", "持数 389/575 絞り込み", "list.png")

        class FakeReader:
            def read(self, image_path):
                return ProfileReadResult(
                    "profile",
                    "123456789",
                    "测试训练员",
                    0.99,
                    str(image_path),
                    [],
                    source="local_ocr",
                )

        class FakeScanner:
            def __init__(self, *args, **kwargs):
                pass

            def scan(self, scan_type, account_id, backend_arg, screenshots_dir):
                events.append("scan")
                scanned.append(account_id)
                return InventoryScanResult(
                    scan_type=scan_type,
                    account_id=account_id,
                    records=[],
                    screens=0,
                    stopped_reason="completed",
                )

        with (
            patch.object(self.service, "connect_startup_backend", return_value=(backend, SimpleNamespace())),
            patch.object(self.service, "account_profile_reader", return_value=FakeReader()),
            patch.object(self.service, "create_llm_client", return_value=SimpleNamespace()),
            patch("uma_assistant.workflows.game_navigation.GamePageNavigator", FakeNavigator),
            patch("uma_assistant.recognition.inventory_scanner.VisionInventoryScanner", FakeScanner),
        ):
            result = self.service.run_automatic_support_card_scan()

        self.assertEqual(events, ["profile", "support_list", "scan"])
        self.assertEqual(scanned, ["trainer_123456789"])
        self.assertEqual(result.account_id, "trainer_123456789")
        self.assertEqual(self.service.current_account()["trainer_id"], "123456789")

    def _profile_reader(self):
        class FakeReader:
            def read(self, image_path):
                return ProfileReadResult(
                    "profile",
                    "123456789",
                    "测试训练员",
                    0.99,
                    str(image_path),
                    [],
                    source="local_ocr",
                )

        return FakeReader()

    def test_automatic_character_scan_confirms_account_and_skips_llm(self) -> None:
        backend = SimpleNamespace(
            capabilities=SimpleNamespace(min_action_interval_ms=0),
            get_viewport_geometry=lambda: ViewportGeometry(1883, 1090),
        )
        events: list[str] = []
        scanner_clients: list[object] = []
        scanner_matchers: list[object] = []
        synthetic_matcher = SimpleNamespace(available_count=278)

        class FakeNavigator:
            def __init__(self, *args, **kwargs):
                pass

            def goto_profile(self):
                events.append("profile")
                return ObservedPage("profile", "プロフィール 123456789", "profile.png")

            def goto_character_list(self):
                events.append("character_list")
                return ObservedPage("character_list", "育成ウマ娘一覧 絞り込み", "characters.png")

        class FakeScanner:
            def __init__(self, client, **kwargs):
                scanner_clients.append(client)
                scanner_matchers.append(kwargs.get("character_avatar_matcher"))

            def scan(self, scan_type, account_id, backend_arg, screenshots_dir):
                events.append(f"scan:{scan_type}")
                return InventoryScanResult(scan_type, account_id, [], 1, "no_new_avatars")

        with (
            patch.object(self.service, "connect_startup_backend", return_value=(backend, SimpleNamespace())),
            patch.object(self.service, "account_profile_reader", return_value=self._profile_reader()),
            patch.object(self.service, "character_avatar_matcher", return_value=synthetic_matcher),
            patch.object(self.service, "create_llm_client", side_effect=AssertionError("马娘头像扫描不应调用 LLM")),
            patch("uma_assistant.workflows.game_navigation.GamePageNavigator", FakeNavigator),
            patch("uma_assistant.recognition.inventory_scanner.VisionInventoryScanner", FakeScanner),
        ):
            result = self.service.run_automatic_library_scan("characters", max_screens=600)

        self.assertEqual(events, ["profile", "character_list", "scan:characters"])
        self.assertIsNone(scanner_clients[0])
        self.assertIs(scanner_matchers[0], synthetic_matcher)
        self.assertEqual(result.scan_type, "characters")

    def test_automatic_hall_scan_confirms_account_and_navigates_to_hall_list(self) -> None:
        settings = self.service.settings()
        settings.llm_scan_enabled = True
        settings.llm_use_library_scan = True
        settings.llm_base_url = "https://llm.example.invalid/v1"
        settings.llm_model = "vision-test"
        self.service.save_settings(settings)
        backend = SimpleNamespace(
            capabilities=SimpleNamespace(min_action_interval_ms=0),
            get_viewport_geometry=lambda: ViewportGeometry(1883, 1090),
        )
        events: list[str] = []

        class FakeNavigator:
            def __init__(self, *args, **kwargs):
                pass

            def goto_profile(self):
                events.append("profile")
                return ObservedPage("profile", "プロフィール 123456789", "profile.png")

            def goto_hall_list(self):
                events.append("hall_list")
                return ObservedPage("hall_list", "殿堂入りウマ娘一覧 登録数 RANK", "hall.png")

        class FakeScanner:
            def __init__(self, *args, **kwargs):
                pass

            def scan(self, scan_type, account_id, backend_arg, screenshots_dir):
                events.append(f"scan:{scan_type}")
                return InventoryScanResult(scan_type, account_id, [], 1, "completed")

        with (
            patch.object(self.service, "connect_startup_backend", return_value=(backend, SimpleNamespace())),
            patch.object(self.service, "account_profile_reader", return_value=self._profile_reader()),
            patch.object(self.service, "create_llm_client", return_value=SimpleNamespace()),
            patch("uma_assistant.workflows.game_navigation.GamePageNavigator", FakeNavigator),
            patch("uma_assistant.recognition.inventory_scanner.VisionInventoryScanner", FakeScanner),
        ):
            result = self.service.run_automatic_library_scan("hall_of_fame", max_screens=600)

        self.assertEqual(events, ["profile", "hall_list", "scan:hall_of_fame"])
        self.assertEqual(result.scan_type, "hall_of_fame")


if __name__ == "__main__":
    unittest.main()
