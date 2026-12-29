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
                return ObservedPage("profile", "プロフィール 728980148", "profile.png")

            def goto_support_list(self):
                events.append("support_list")
                return ObservedPage("support_card_list", "持数 389/575 絞り込み", "list.png")

        class FakeReader:
            def read(self, image_path):
                return ProfileReadResult(
                    "profile",
                    "728980148",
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
        self.assertEqual(scanned, ["trainer_728980148"])
        self.assertEqual(result.account_id, "trainer_728980148")
        self.assertEqual(self.service.current_account()["trainer_id"], "728980148")


if __name__ == "__main__":
    unittest.main()
