from __future__ import annotations

import json
import shutil
import unittest
import uuid
from pathlib import Path
from types import SimpleNamespace

from uma_assistant.assets.ui_pack import UiPack, UiPackError, UiTemplate, load_ui_pack
from uma_assistant.recognition.inventory_scanner import VisionInventoryScanner
from uma_assistant.runtime.screenshots import save_bgra_png


class UiPackTests(unittest.TestCase):
    def setUp(self) -> None:
        self.root = Path.cwd() / ".tmp_tests" / uuid.uuid4().hex
        self.root.mkdir(parents=True)
        (self.root / "templates").mkdir()
        captured = SimpleNamespace(width=2, height=2, stride=8, data=bytes(16))
        save_bgra_png(self.root / "templates" / "sample.png", captured)
        (self.root / "manifest.json").write_text(json.dumps({"schema": "uma.ui.pack.v1", "pack_version": "test-1"}), encoding="utf-8")
        (self.root / "templates.json").write_text(
            json.dumps(
                {
                    "templates": {"Sample.Button": {"file": "templates/sample.png", "page": "sample", "threshold": 0.9}},
                    "points": {"sample.click": [0.25, 0.75]},
                    "boxes": {"sample.box": [0.1, 0.2, 0.3, 0.4]},
                }
            ),
            encoding="utf-8",
        )

    def tearDown(self) -> None:
        shutil.rmtree(self.root, ignore_errors=True)

    def test_pack_loads_templates_points_and_boxes(self) -> None:
        pack = load_ui_pack(self.root)
        self.assertEqual(pack.version, "test-1")
        self.assertTrue(pack.template_path("Sample.Button").is_file())
        self.assertEqual(pack.point("sample.click"), (0.25, 0.75))
        self.assertEqual(pack.boxes["sample.box"], (0.1, 0.2, 0.3, 0.4))
        self.assertEqual(pack.box("sample.box"), (0.1, 0.2, 0.3, 0.4))
        self.assertEqual(pack.display_mode, "landscape")
        self.assertTrue(pack.calibrated)

    def test_missing_template_file_is_rejected(self) -> None:
        (self.root / "templates" / "sample.png").unlink()
        with self.assertRaises(UiPackError):
            load_ui_pack(self.root)

    def test_scanner_uses_pack_click_points(self) -> None:
        pack = UiPack(
            self.root,
            {"pack_version": "test-1"},
            templates={"Sample": UiTemplate("Sample", "templates/sample.png", "sample")},
            points={
                "support_list.first_card": (0.2, 0.25),
                "support_detail.next_arrow": (0.4, 0.35),
                "support_detail.close": (0.6, 0.75),
            },
        )

        class Backend:
            def __init__(self):
                self.taps = []

            def capture_game_viewport(self):
                return SimpleNamespace(width=2, height=2, stride=8, data=bytes(16))

            def tap(self, point):
                self.taps.append((point.x, point.y))

        class Llm:
            def __init__(self):
                self.responses = [
                    {"page_type": "support_card_detail", "support_card": {"display_name": "[一]", "rarity": "SSR", "card_type": "速度"}},
                    {"page_type": "support_card_detail", "support_card": {"display_name": "[一]", "rarity": "SSR", "card_type": "速度"}},
                ]

            def complete_json(self, *args, **kwargs):
                return self.responses.pop(0)

        backend = Backend()
        VisionInventoryScanner(Llm(), settle_seconds=0, ui_pack=pack).scan("support_cards", "acc", backend, self.root / "screens")
        self.assertEqual(backend.taps, [(0.2, 0.25), (0.4, 0.35), (0.6, 0.75)])


if __name__ == "__main__":
    unittest.main()
