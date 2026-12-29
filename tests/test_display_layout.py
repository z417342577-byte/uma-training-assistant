from __future__ import annotations

import json
import shutil
import unittest
import uuid
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from uma_assistant.assets.ui_pack import UiPack
from uma_assistant.devices.base import CapturedViewport, ViewportGeometry
from uma_assistant.devices.registry import DeviceRegistry
from uma_assistant.domain.enums import BackendStatus, DeviceKind
from uma_assistant.domain.layout import normalize_display_mode, viewport_display_mode, viewport_mode_mismatch
from uma_assistant.domain.models import DeviceDescriptor
from uma_assistant.recognition.inventory_scanner import InventoryScanError, VisionInventoryScanner
from uma_assistant.runtime.paths import AppPaths
from uma_assistant.service import AppService
from uma_assistant.workflows.game_navigation import GamePageNavigator, NavigationClick, NavigationError


class DisplayLayoutTests(unittest.TestCase):
    def setUp(self) -> None:
        self.root = Path.cwd() / ".tmp_tests" / uuid.uuid4().hex
        self.root.mkdir(parents=True)

    def tearDown(self) -> None:
        shutil.rmtree(self.root, ignore_errors=True)

    def test_viewport_mode_detection_and_mismatch(self) -> None:
        self.assertEqual(viewport_display_mode(1881, 1058), "landscape")
        self.assertEqual(viewport_display_mode(1080, 1920), "portrait")
        self.assertEqual(normalize_display_mode("PORTRAIT"), "portrait")
        self.assertEqual(viewport_mode_mismatch("portrait", 1080, 1920), "")
        mismatch = viewport_mode_mismatch("landscape", 1080, 1920)
        self.assertIn("竖屏", mismatch)
        self.assertIn("横屏", mismatch)

    def test_portrait_navigation_requires_calibrated_points(self) -> None:
        with self.assertRaisesRegex(NavigationError, "竖屏"):
            GamePageNavigator(None, None, None, self.root, display_mode="portrait")
        pack = UiPack(
            self.root,
            {"display_mode": "portrait", "calibrated": True},
            points={"home.profile_button": (0.25, 0.35)},
        )
        navigator = GamePageNavigator(None, None, None, self.root, ui_pack=pack, display_mode="portrait")
        point = navigator._point(
            NavigationClick("profile", "open profile", "home.profile_button", (0.9, 0.9))
        )
        self.assertEqual((point.x, point.y), (0.25, 0.35))
        with self.assertRaisesRegex(NavigationError, "缺少点位"):
            navigator._point(NavigationClick("other", "other", "missing.point", (0.5, 0.5)))

    def test_portrait_scanner_rejects_landscape_fallbacks(self) -> None:
        with self.assertRaisesRegex(InventoryScanError, "竖屏"):
            VisionInventoryScanner(object(), display_mode="portrait")
        pack = UiPack(
            self.root,
            {"display_mode": "portrait", "calibrated": True},
            points={"support_list.first_card": (0.3, 0.2)},
            boxes={"support_detail.crop": (0.1, 0.2, 0.5, 0.6)},
        )
        scanner = VisionInventoryScanner(object(), ui_pack=pack, display_mode="portrait")
        self.assertEqual(scanner._point("support_list.first_card", (0.1, 0.1)).x, 0.3)
        self.assertEqual(scanner._box("support_detail.crop", (0.2, 0.2, 0.2, 0.2)), (0.1, 0.2, 0.5, 0.6))
        with self.assertRaisesRegex(InventoryScanError, "缺少点位"):
            scanner._point("support_detail.next_arrow", (0.4, 0.2))

    def test_service_selects_ui_pack_by_display_mode(self) -> None:
        paths = AppPaths(self.root / "app").ensure()
        for name, mode in (("uma-ui-2026.12.29.1", "landscape"), ("uma-ui-2026.12.29.1-portrait", "portrait")):
            pack_dir = paths.shared_assets_dir / name
            pack_dir.mkdir(parents=True)
            (pack_dir / "manifest.json").write_text(
                json.dumps({"schema": "uma.ui.pack.v1", "pack_version": name, "display_mode": mode, "calibrated": True}),
                encoding="utf-8",
            )
            (pack_dir / "templates.json").write_text(
                json.dumps({"templates": {}, "points": {}, "boxes": {}}),
                encoding="utf-8",
            )
        service = AppService(paths, bundled_catalog_path=self.root / "missing.json")
        self.assertEqual(service.ui_pack("landscape").display_mode, "landscape")
        self.assertEqual(service.ui_pack("portrait").display_mode, "portrait")

    def test_device_health_warns_when_viewport_direction_differs_from_setting(self) -> None:
        device = DeviceDescriptor(
            device_id="fake:1",
            backend_id="fake",
            display_name="Fake",
            kind=DeviceKind.WINDOWS_WINDOW,
        )

        class FakeBackend:
            descriptor = SimpleNamespace(
                display_name="Fake",
                backend_status=BackendStatus.AVAILABLE,
            )

            def connect(self, device_id):
                return device

            def get_viewport_geometry(self):
                return ViewportGeometry(1080, 1920)

            def capture_game_viewport(self):
                return CapturedViewport(1, 1, 4, "BGRA", bytes(4))

            def health_check(self):
                return True

        service = AppService(AppPaths(self.root / "health"), bundled_catalog_path=self.root / "missing.json")
        with patch.object(service.registry, "get", return_value=FakeBackend()):
            result = service.test_device("fake", "fake:1")
        self.assertTrue(result.ok)
        self.assertTrue(result.warnings)
        self.assertIn("竖屏", result.warnings[0])
        self.assertEqual(result.details["actual_display_mode"], "portrait")

    def test_preflight_blocks_orientation_mismatch_and_missing_portrait_pack(self) -> None:
        device = DeviceDescriptor(
            device_id="fake:1",
            backend_id="fake",
            display_name="Fake",
            kind=DeviceKind.WINDOWS_WINDOW,
        )

        class FakeBackend:
            descriptor = SimpleNamespace(
                backend_id="fake",
                display_name="Fake",
                backend_status=BackendStatus.AVAILABLE,
            )

            def connect(self, device_id):
                return device

            def get_viewport_geometry(self):
                return ViewportGeometry(1080, 1920)

        registry = DeviceRegistry()
        registry.register(FakeBackend())
        service = AppService(
            AppPaths(self.root / "preflight"),
            registry=registry,
            bundled_catalog_path=self.root / "missing.json",
        )
        settings = service.settings()
        settings.startup_backend_id = "fake"
        settings.startup_device_id = "fake:1"
        settings.display_mode = "landscape"
        service.save_settings(settings)
        task = service.create_task(
            character_id="char",
            scenario_id="scenario",
            support_loadout_id="support",
            inheritance_loadout_id="inherit",
        )
        mismatch = service.preflight(task)
        self.assertFalse(mismatch.ok)
        self.assertTrue(any("实际为竖屏" in error for error in mismatch.errors))

        settings = service.settings()
        settings.display_mode = "portrait"
        service.save_settings(settings)
        missing_pack = service.preflight(task)
        self.assertFalse(missing_pack.ok)
        self.assertTrue(any("竖屏 UI 素材包" in error for error in missing_pack.errors))


if __name__ == "__main__":
    unittest.main()
