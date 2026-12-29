from __future__ import annotations

import shutil
import unittest
import uuid
from pathlib import Path

from uma_assistant.devices.base import CapturedViewport
from uma_assistant.recognition.inventory_scanner import InventoryScanError, InventoryScanResult, VisionInventoryScanner
from uma_assistant.runtime.paths import AppPaths
from uma_assistant.service import AppService


class FakeBackend:
    def __init__(self) -> None:
        self.scrolls = []
        self.taps = []

    def capture_game_viewport(self):
        return CapturedViewport(2, 2, 8, "BGRA", bytes(16))

    def scroll(self, point, direction, amount=1):
        self.scrolls.append((direction, amount))

    def tap(self, point):
        self.taps.append((point.x, point.y))


class FakeSequenceLlm:
    def __init__(self, responses) -> None:
        self.responses = list(responses)

    def complete_json(self, image_path, *, system_prompt, user_prompt, **kwargs):
        return self.responses.pop(0)


class InventoryScannerTests(unittest.TestCase):
    def setUp(self) -> None:
        self.root = Path.cwd() / ".tmp_tests" / uuid.uuid4().hex
        self.root.mkdir(parents=True)

    def tearDown(self) -> None:
        shutil.rmtree(self.root, ignore_errors=True)

    def test_read_only_list_scan_scrolls_deduplicates_and_stops_at_model_end(self) -> None:
        backend = FakeBackend()
        llm = FakeSequenceLlm(
            [
                {
                    "page_type": "character_list",
                    "has_more": True,
                    "characters": [
                        {"display_name": "马娘甲", "rarity": "SSR", "variant": "通常", "limit_break": 4},
                        {"display_name": "马娘乙", "rarity": "SR", "variant": "服装", "limit_break": 2},
                    ],
                },
                {
                    "page_type": "character_list",
                    "has_more": False,
                    "characters": [
                        {"display_name": "马娘乙", "rarity": "SR", "variant": "服装", "limit_break": 2},
                        {"display_name": "马娘丙", "rarity": "SSR", "variant": "通常", "limit_break": 3},
                    ],
                },
            ]
        )
        scanner = VisionInventoryScanner(llm, max_screens=10, settle_seconds=0, model_name="vision-test")
        result = scanner.scan("characters", "acc_1", backend, self.root / "screens")
        self.assertEqual(result.screens, 2)
        self.assertEqual(len(result.records), 3)
        self.assertEqual(result.stopped_reason, "model_reported_end")
        self.assertEqual(backend.scrolls, [("down", 3)])
        self.assertEqual(len(result.screenshots), 2)

    def test_wrong_page_stops_without_scrolling(self) -> None:
        backend = FakeBackend()
        llm = FakeSequenceLlm([{"page_type": "unknown", "has_more": True, "characters": []}])
        scanner = VisionInventoryScanner(llm, settle_seconds=0)
        with self.assertRaises(InventoryScanError):
            scanner.scan("characters", "acc_1", backend, self.root / "screens")
        self.assertEqual(backend.scrolls, [])

    def test_accepts_alias_response_keys_and_visual_descriptions(self) -> None:
        backend = FakeBackend()
        llm = FakeSequenceLlm(
            [
                {
                    "page_type": "character list",
                    "has_more": False,
                    "data": {
                        "cards": [
                            {"name": "蓝色服装马娘", "variant": "蓝色服装", "uncap": "4凸", "rarity": "SSR"}
                        ]
                    },
                }
            ]
        )
        result = VisionInventoryScanner(llm, settle_seconds=0).scan("characters", "acc_1", backend, self.root / "screens")
        self.assertEqual(len(result.records), 1)
        self.assertEqual(result.records[0]["display_name"], "蓝色服装马娘")
        self.assertEqual(result.records[0]["variant"], "蓝色服装")
        self.assertEqual(result.records[0]["limit_break"], 4)

    def test_support_scan_clicks_first_card_next_arrows_and_close(self) -> None:
        backend = FakeBackend()
        llm = FakeSequenceLlm(
            [
                {
                    "page_type": "support_card_detail",
                    "support_card": {"display_name": "[卡一] チームA", "rarity": "SSR", "card_type": "速度", "level": 0, "limit_break": 4},
                },
                {
                    "page_type": "support_card_detail",
                    "support_card": {"display_name": "[卡二] チームB", "rarity": "SR", "card_type": "耐力", "level": 0, "limit_break": 2},
                },
                {
                    "page_type": "support_card_detail",
                    "support_card": {"display_name": "[卡二] チームB", "rarity": "SR", "card_type": "耐力", "level": 0, "limit_break": 2},
                },
            ]
        )
        result = VisionInventoryScanner(llm, settle_seconds=0).scan("support_cards", "acc_1", backend, self.root / "screens")
        self.assertEqual(len(result.records), 2)
        self.assertEqual(result.stopped_reason, "repeated_card_or_end")
        self.assertEqual(len(backend.taps), 4)
        self.assertAlmostEqual(backend.taps[0][0], 0.17)
        self.assertEqual(sum(1 for x, y in backend.taps if abs(x - 0.429) < 0.01), 2)
        self.assertAlmostEqual(backend.taps[-1][0], 0.276)

    def test_confirmed_scan_result_imports_into_account_library(self) -> None:
        service = AppService(AppPaths(self.root / "app"), bundled_catalog_path=self.root / "missing.json")
        account_id = service.accounts.create("扫描账号")
        result = InventoryScanResult(
            scan_type="support_cards",
            account_id=account_id,
            records=[
                {
                    "card_id": "scan_support_1",
                    "display_name": "速度卡",
                    "rarity": "SSR",
                    "card_type": "速度",
                    "level": 50,
                    "limit_break": 4,
                    "fingerprint": "fp",
                    "metadata": {"source": "vision_inventory_scan"},
                }
            ],
            screens=1,
            stopped_reason="model_reported_end",
        )
        with self.assertRaises(ValueError):
            service.import_inventory_scan(result, confirm=False)
        report = service.import_inventory_scan(result, confirm=True)
        self.assertEqual(report["imported"], 1)
        cards = service.account_library.list_support_cards(account_id)
        self.assertEqual(cards[0].card_id, "scan_support_1")
        self.assertEqual(cards[0].limit_break, 4)


if __name__ == "__main__":
    unittest.main()
