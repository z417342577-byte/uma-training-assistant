from __future__ import annotations

import shutil
import unittest
import uuid
from pathlib import Path

from uma_assistant.devices.base import CapturedViewport, NormalizedPoint
from uma_assistant.recognition.llm import LlmError
from uma_assistant.recognition.image_analysis import VisualFingerprintIndex
from uma_assistant.recognition.inventory_scanner import InventoryScanError, InventoryScanResult, VisionInventoryScanner
from uma_assistant.recognition.windows_ocr import OcrLine, OcrResult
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
        self.calls = []

    def complete_json(self, image_path, *, system_prompt, user_prompt, **kwargs):
        self.calls.append(
            {
                "image_path": str(image_path),
                "system_prompt": system_prompt,
                "user_prompt": user_prompt,
                **kwargs,
            }
        )
        response = self.responses.pop(0)
        if isinstance(response, Exception):
            raise response
        return response


class FakeDetailOcr:
    def recognize(self, image_path, *, language="ja", crop=None, scale=1.0):
        return OcrResult(
            language,
            1881,
            1058,
            [OcrLine("固有ホーナス"), OcrLine("サポト効果"), OcrLine("閉じる")],
        )


class FakeMetaFactorOcr:
    def __init__(self, responses=None) -> None:
        self.responses = list(responses) if responses is not None else None

    def recognize(self, image_path, *, language="ja", crop=None, scale=1.0):
        if self.responses is not None:
            lines = self.responses.pop(0)
        else:
            lines = [
                OcrLine("ウマ娘詳細"),
                OcrLine("継承"),
                OcrLine("因子"),
                OcrLine("スタミナ"),
                OcrLine("Joy to the World"),
                OcrLine("閉じる"),
            ]
        return OcrResult(
            language,
            300,
            360,
            lines,
        )


class FakeCurrentScreenBackend:
    def __init__(self, screen: str = "detail_inheritance") -> None:
        self.screen = screen
        self.taps = []
        self.capture_count = 0

    def capture_game_viewport(self):
        width, height = 640, 360
        self.capture_count += 1
        data = bytearray([80, 150, 220, 255]) * (width * height)
        if self.screen == "detail_inheritance":
            self._fill_patch(data, width, height, 0.288, 0.430, (8, 204, 127, 255))
        elif self.screen == "result":
            self._fill_patch(data, width, height, 0.421, 0.416, (238, 235, 238, 255), radius=18)
        return CapturedViewport(width, height, width * 4, "BGRA", bytes(data))

    @staticmethod
    def _fill_patch(data, width, height, x_norm, y_norm, bgra, radius=10):
        center_x = round((width - 1) * x_norm)
        center_y = round((height - 1) * y_norm)
        for y in range(max(0, center_y - radius), min(height, center_y + radius + 1)):
            for x in range(max(0, center_x - radius), min(width, center_x + radius + 1)):
                offset = (y * width + x) * 4
                data[offset : offset + 4] = bytes(bgra)

    def tap(self, point):
        self.taps.append((point.x, point.y))
        if self.screen == "result" and abs(point.x - 0.421) < 0.02 and abs(point.y - 0.416) < 0.02:
            self.screen = "detail_skill"
        elif self.screen == "detail_skill" and abs(point.x - 0.288) < 0.02 and abs(point.y - 0.430) < 0.02:
            self.screen = "detail_inheritance"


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

    def test_character_scan_keeps_character_name_and_skin_title_separate(self) -> None:
        backend = FakeBackend()
        llm = FakeSequenceLlm(
            [
                {
                    "page_type": "character_list",
                    "has_more": False,
                    "characters": [
                        {
                            "character_name": "スペシャルウィーク",
                            "variant": "[スペシャルドリーマー]",
                            "rarity": "3",
                            "limit_break": 4,
                        }
                    ],
                }
            ]
        )
        result = VisionInventoryScanner(llm, settle_seconds=0).scan(
            "characters", "acc_1", backend, self.root / "screens"
        )
        self.assertEqual(len(result.records), 1)
        self.assertEqual(result.records[0]["display_name"], "スペシャルウィーク")
        self.assertEqual(result.records[0]["variant"], "[スペシャルドリーマー]")
        self.assertIn("皮肤/衣装标题", llm.calls[0]["system_prompt"])

    def test_character_avatar_scan_scrolls_deduplicates_and_stops_at_end(self) -> None:
        from uma_assistant.recognition.character_avatars import CharacterAvatarMatch

        class EventLog:
            def __init__(self) -> None:
                self.entries = []

            def write(self, kind, message, **details):
                self.entries.append((kind, message, details))

        class AvatarBackend:
            def __init__(self) -> None:
                self.drags = []
                self.page = 0

            def capture_game_viewport(self):
                marker = 40 + self.page * 30
                return CapturedViewport(
                    640,
                    360,
                    640 * 4,
                    "BGRA",
                    bytes([120, 60, marker, 255]) * (640 * 360),
                )

            def drag(self, start, end, duration_ms=300):
                self.drags.append((start, end, duration_ms))
                if self.page < 2:
                    self.page += 1

        class FakeAvatarMatcher:
            available_count = 278

            def match(self, tile):
                marker = int(tile[0, 0, 2])
                card_id = {40: "105101", 70: "105102", 100: "105103"}.get(marker, "")
                if not card_id:
                    return None
                return CharacterAvatarMatch(
                    card_id=card_id,
                    dress_id=card_id,
                    character_name=f"ニシノフラワー{card_id[-1]}",
                    title=f"[ティアード・ペタル{card_id[-1]}]",
                    canonical_name=f"[ティアード・ペタル{card_id[-1]}] ニシノフラワー{card_id[-1]}",
                    local_image=f"catalog-assets/character-cards/{card_id}.png",
                    score=20.0,
                    second_score=4.0,
                )

        backend = AvatarBackend()
        events = EventLog()
        scanner = VisionInventoryScanner(
            None,
            max_screens=10,
            no_new_limit=2,
            settle_seconds=0,
            character_avatar_matcher=FakeAvatarMatcher(),
            event_log=events,
        )
        result = scanner.scan("characters", "acc_1", backend, self.root / "screens")
        self.assertEqual(len(result.records), 3)
        self.assertEqual(result.records[0]["item_id"], "105101")
        self.assertEqual(result.records[0]["display_name"], "ニシノフラワー1")
        self.assertEqual(result.records[0]["variant"], "[ティアード・ペタル1]")
        self.assertEqual(result.records[0]["metadata"]["source"], "avatar_catalog_match")
        self.assertEqual([item["metadata"]["screen"] for item in result.records], [1, 2, 3])
        self.assertEqual(result.screens, 5)
        self.assertEqual(result.stopped_reason, "no_new_avatars")
        self.assertEqual(len(backend.drags), 4)
        start, end, duration_ms = backend.drags[0]
        self.assertAlmostEqual(start.x, 0.28)
        self.assertAlmostEqual(start.y, 0.68)
        self.assertAlmostEqual(end.x, 0.28)
        self.assertAlmostEqual(end.y, 0.36)
        self.assertEqual(duration_ms, 500)
        drag_events = [entry for entry in events.entries if entry[0] == "inventory_scan.character_avatar_drag"]
        self.assertEqual(len(drag_events), 4)
        self.assertEqual(drag_events[0][2]["start"], [0.28, 0.68])
        self.assertEqual(drag_events[0][2]["end"], [0.28, 0.36])

    def test_character_avatar_drag_points_are_clamped_inside_grid(self) -> None:
        box = (0.13, 0.08, 0.31, 0.67)
        top_left = VisionInventoryScanner._clamp_box_point(NormalizedPoint(-0.2, -0.2), box)
        bottom_right = VisionInventoryScanner._clamp_box_point(NormalizedPoint(0.95, 0.95), box)
        self.assertGreaterEqual(top_left.x, 0.138)
        self.assertGreaterEqual(top_left.y, 0.088)
        self.assertLessEqual(bottom_right.x, 0.432)
        self.assertLessEqual(bottom_right.y, 0.742)

    def test_character_avatar_scan_stops_at_owned_separator_without_scanning_gray_rows(self) -> None:
        from uma_assistant.recognition.character_avatars import CharacterAvatarMatch

        class SeparatorBackend:
            def __init__(self) -> None:
                self.drags = []

            def capture_game_viewport(self):
                width, height = 640, 360
                data = bytearray([120, 80, 50, 255]) * (width * height)
                separator_top = round(height * 0.33)
                separator_bottom = round(height * 0.35)
                for y in range(separator_bottom, height):
                    start = y * width * 4
                    data[start : start + width * 4] = bytes([120, 80, 100, 255]) * width
                for y in range(separator_top, separator_bottom):
                    start = (y * width + round(width * 0.13)) * 4
                    count = round(width * 0.31)
                    data[start : start + count * 4] = bytes([8, 204, 127, 255]) * count
                return CapturedViewport(width, height, width * 4, "BGRA", bytes(data))

            def drag(self, start, end, duration_ms=300):
                self.drags.append((start, end, duration_ms))

        class GrayAwareMatcher:
            available_count = 2

            def __init__(self) -> None:
                self.markers = []

            def match(self, tile):
                marker = int(tile[tile.shape[0] // 2, tile.shape[1] // 2, 2])
                self.markers.append(marker)
                if marker == 100:
                    card_id = "gray_unowned"
                    name = "未拥有"
                else:
                    card_id = "owned_avatar"
                    name = "已拥有"
                return CharacterAvatarMatch(
                    card_id=card_id,
                    dress_id=card_id,
                    character_name=name,
                    title="[测试皮肤]",
                    canonical_name=f"[测试皮肤] {name}",
                    local_image=f"catalog-assets/character-cards/{card_id}.png",
                    score=20.0,
                    second_score=2.0,
                )

        backend = SeparatorBackend()
        matcher = GrayAwareMatcher()
        scanner = VisionInventoryScanner(
            None,
            max_screens=10,
            settle_seconds=0,
            character_avatar_matcher=matcher,
        )
        result = scanner.scan("characters", "acc_1", backend, self.root / "screens")
        self.assertEqual(result.stopped_reason, "owned_separator_reached")
        self.assertEqual(result.screens, 1)
        self.assertEqual(backend.drags, [])
        self.assertEqual([item["item_id"] for item in result.records], ["owned_avatar"])
        self.assertNotIn(100, matcher.markers)

    def test_hall_scan_reads_inheritance_factors_and_uses_arrow(self) -> None:
        backend = FakeBackend()
        detail = {
            "page_type": "uma_detail",
            "hall_of_fame": {
                "display_name": "ナリタトップロード",
                "variant": "[Celestial Road]",
                "rank": "UF6",
                "rating": 52155,
                "factors": [
                    {"name": "スピード", "stars": 2, "kind": "blue"},
                    {"name": "Joy to the World", "stars": 3, "kind": "green"},
                ],
            },
        }
        llm = FakeSequenceLlm([detail, detail])
        result = VisionInventoryScanner(llm, settle_seconds=0).scan(
            "hall_of_fame", "acc_1", backend, self.root / "screens"
        )
        self.assertEqual(len(result.records), 1)
        record = result.records[0]
        self.assertEqual(record["display_name"], "ナリタトップロード")
        self.assertEqual(record["variant"], "[Celestial Road]")
        self.assertEqual(record["rating"], 52155)
        self.assertEqual([factor["name"] for factor in record["factors"]], ["スピード", "Joy to the World"])
        self.assertEqual(record["factors"][1]["stars"], 3)
        self.assertEqual(result.stopped_reason, "repeated_entry_or_end")
        self.assertEqual(len(backend.taps), 5)
        self.assertAlmostEqual(backend.taps[0][0], 0.17)
        self.assertAlmostEqual(backend.taps[0][1], 0.18)
        self.assertAlmostEqual(backend.taps[1][0], 0.288)
        self.assertAlmostEqual(backend.taps[1][1], 0.448)
        self.assertAlmostEqual(backend.taps[2][0], 0.432)
        self.assertAlmostEqual(backend.taps[2][1], 0.347)
        self.assertAlmostEqual(backend.taps[-1][0], 0.289)
        self.assertAlmostEqual(backend.taps[-1][1], 0.936)

    def test_meta_factor_detail_scans_current_uma_without_navigation(self) -> None:
        backend = FakeCurrentScreenBackend()
        llm = FakeSequenceLlm(
            [
                {
                    "page_type": "uma_detail",
                    "hall_of_fame": {
                        "display_name": "ナリタトップロード",
                        "variant": "[Celestial Road]",
                        "rank": "UF6",
                        "rating": 54781,
                        "factors": [
                            {"name": "スタミナ", "stars": 2, "kind": "blue"},
                            {"name": "Joy to the World", "stars": 3, "kind": "green"},
                            {"name": "大阪杯", "stars": 3, "kind": "white"},
                        ],
                    },
                }
            ]
        )
        scanner = VisionInventoryScanner(
            llm,
            settle_seconds=0,
            ocr_engine=FakeMetaFactorOcr(),
            model_name="vision-test",
        )
        result = scanner.scan_completed_training_horse("acc_1", backend, self.root / "screens")
        self.assertEqual(result.screens, 1)
        self.assertEqual(result.stopped_reason, "completed")
        self.assertEqual(len(result.records), 1)
        record = result.records[0]
        self.assertEqual(record["display_name"], "ナリタトップロード")
        self.assertEqual(record["variant"], "[Celestial Road]")
        self.assertEqual(record["rating"], 54781)
        self.assertEqual(record["metadata"]["detail_source"], "training_meta_factor_detail")
        self.assertEqual(record["factors"][1]["name"], "Joy to the World")
        self.assertEqual(record["factors"][2]["stars"], 3)
        self.assertIn("元因子选择后", llm.calls[0]["system_prompt"])
        self.assertIn("ウマ娘詳細", llm.calls[0]["user_prompt"])
        self.assertTrue(llm.calls[0]["image_path"].endswith("scan-completed-uma-detail-crop.png"))
        self.assertEqual(backend.taps, [])

    def test_meta_factor_scan_rejects_unrelated_screen(self) -> None:
        class HomeOcr:
            def recognize(self, image_path, *, language="ja", crop=None, scale=1.0):
                return OcrResult(language, 300, 360, [OcrLine("ホーム"), OcrLine("育成")])

        backend = FakeCurrentScreenBackend(screen="home")
        llm = FakeSequenceLlm(
            [
                {"page_type": "unknown", "hall_of_fame": None},
                {"page_type": "unknown", "hall_of_fame": None},
            ]
        )
        scanner = VisionInventoryScanner(
            llm,
            settle_seconds=0,
            ocr_engine=HomeOcr(),
            parse_attempts=2,
        )
        result = scanner.scan_completed_training_horse("acc_1", backend, self.root / "screens")
        self.assertEqual(result.records, [])
        self.assertEqual(result.stopped_reason, "could_not_open_meta_factor_detail")
        self.assertIn("未能进入元因子选择后的马娘详细继承页", result.warnings[0])
        self.assertEqual(backend.taps, [])

    def test_meta_factor_scan_recovers_from_result_screen_via_detail_and_inheritance(self) -> None:
        backend = FakeCurrentScreenBackend(screen="result")
        llm = FakeSequenceLlm(
            [
                {
                    "page_type": "uma_detail",
                    "hall_of_fame": {
                        "display_name": "ナリタトップロード",
                        "variant": "[Celestial Road]",
                        "rank": "UF6",
                        "rating": 54781,
                        "factors": [{"name": "スタミナ", "stars": 2, "kind": "blue"}],
                    },
                }
            ]
        )
        ocr = FakeMetaFactorOcr(
            [
                [OcrLine("評価点"), OcrLine("54,781"), OcrLine("次へ")],
                [OcrLine("ウマ娘詳細"), OcrLine("スキル"), OcrLine("育成情報"), OcrLine("閉じる")],
                [OcrLine("ウマ娘詳細"), OcrLine("継承"), OcrLine("因子"), OcrLine("閉じる")],
            ]
        )
        scanner = VisionInventoryScanner(llm, settle_seconds=0, ocr_engine=ocr)
        result = scanner.scan_completed_training_horse("acc_1", backend, self.root / "screens")
        self.assertEqual(result.stopped_reason, "completed")
        self.assertEqual(len(result.records), 1)
        self.assertEqual(result.records[0]["metadata"]["detail_source"], "training_meta_factor_detail")
        self.assertEqual(result.screens, 3)
        self.assertEqual(backend.capture_count, 3)
        self.assertEqual(len(backend.taps), 2)
        self.assertAlmostEqual(backend.taps[0][0], 0.421)
        self.assertAlmostEqual(backend.taps[0][1], 0.416)
        self.assertAlmostEqual(backend.taps[1][0], 0.288)
        self.assertAlmostEqual(backend.taps[1][1], 0.430)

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
        self.assertEqual(len(result.records[0]["fingerprint"]), 16)
        self.assertEqual(result.stopped_reason, "repeated_card_or_end")
        self.assertEqual(len(backend.taps), 4)
        self.assertAlmostEqual(backend.taps[0][0], 0.17)
        self.assertEqual(sum(1 for x, y in backend.taps if abs(x - 0.429) < 0.01), 2)
        self.assertAlmostEqual(backend.taps[-1][0], 0.276)

    def test_support_scan_retries_invalid_models_and_keeps_scanning(self) -> None:
        backend = FakeBackend()
        card1 = {
            "page_type": "support_card_detail",
            "support_card": {"display_name": "[卡一] チームA", "rarity": "SSR", "card_type": "速度", "limit_break": 4},
        }
        card3 = {
            "page_type": "other",
            "support_card": {"display_name": "[卡三] チームC", "rarity": "SR", "card_type": "力量", "limit_break": 1},
        }
        llm = FakeSequenceLlm(
            [
                {"page_type": "support_card_detail", "support_card": None},
                card1,
                LlmError("视觉大模型没有返回 JSON 对象"),
                LlmError("视觉大模型没有返回 JSON 对象"),
                card3,
                card3,
            ]
        )
        scanner = VisionInventoryScanner(
            llm,
            settle_seconds=0,
            ocr_engine=FakeDetailOcr(),
            parse_attempts=2,
            max_consecutive_failures=3,
        )
        result = scanner.scan("support_cards", "acc_1", backend, self.root / "screens")
        self.assertEqual([item["display_name"] for item in result.records], ["[卡一]チームA", "[卡三]チームC"])
        self.assertEqual(result.stopped_reason, "repeated_card_or_end")
        self.assertTrue(any("第 2 张支援卡解析失败" in warning for warning in result.warnings))

    def test_support_scan_stops_only_after_consecutive_parse_failures(self) -> None:
        backend = FakeBackend()
        llm = FakeSequenceLlm([LlmError("bad json")] * 6)
        scanner = VisionInventoryScanner(
            llm,
            settle_seconds=0,
            ocr_engine=FakeDetailOcr(),
            parse_attempts=2,
            max_consecutive_failures=3,
        )
        result = scanner.scan("support_cards", "acc_1", backend, self.root / "screens")
        self.assertEqual(result.records, [])
        self.assertEqual(result.stopped_reason, "consecutive_parse_failures")
        self.assertEqual(len(result.warnings), 3)

    def test_support_scan_retries_opening_first_card(self) -> None:
        backend = FakeBackend()
        llm = FakeSequenceLlm(
            [
                {"page_type": "support_card_list"},
                {
                    "page_type": "support_card_detail",
                    "support_card": {"display_name": "[卡一] チームA", "rarity": "SSR", "card_type": "速度"},
                },
                {
                    "page_type": "support_card_detail",
                    "support_card": {"display_name": "[卡一] チームA", "rarity": "SSR", "card_type": "速度"},
                },
            ]
        )
        scanner = VisionInventoryScanner(llm, settle_seconds=0, page_retries=2)
        result = scanner.scan("support_cards", "acc_1", backend, self.root / "screens")
        self.assertEqual(len(result.records), 1)
        self.assertEqual(result.stopped_reason, "repeated_card_or_end")
        self.assertTrue(any("第 1 次点击首卡" in warning for warning in result.warnings))
        self.assertEqual(len(backend.taps), 4)

    def test_support_scan_uses_local_fingerprint_as_model_hint(self) -> None:
        backend = FakeBackend()
        card = {
            "page_type": "support_card_detail",
            "support_card": {"display_name": "[本地卡] チーム", "rarity": "SSR", "card_type": "速度"},
        }
        llm = FakeSequenceLlm([card, card])
        fingerprint_index = VisualFingerprintIndex()
        fingerprint_index.add_fingerprint(
            "support:acc:known",
            "0000000000000000",
            label="本地速度卡",
            metadata={"display_name": "[本地卡] チーム", "rarity": "SSR", "card_type": "速度"},
        )
        result = VisionInventoryScanner(
            llm,
            settle_seconds=0,
            fingerprint_index=fingerprint_index,
        ).scan("support_cards", "acc_1", backend, self.root / "screens")
        self.assertIn("本地图标指纹库相似记录", llm.calls[0]["user_prompt"])
        self.assertEqual(result.records[0]["metadata"]["local_fingerprint_match"]["key"], "support:acc:known")

    def test_support_scan_reuses_current_account_fingerprint_without_llm(self) -> None:
        backend = FakeBackend()
        llm = FakeSequenceLlm([])
        fingerprint_index = VisualFingerprintIndex()
        fingerprint_index.add_fingerprint(
            "support:acc_1:known_card",
            "0000000000000000",
            label="[已有卡] チーム",
            metadata={
                "kind": "support_card",
                "account_id": "acc_1",
                "card_id": "known_card",
                "display_name": "[已有卡] チーム",
                "rarity": "SSR",
                "card_type": "速度",
                "level": 50,
                "limit_break": 4,
            },
        )
        result = VisionInventoryScanner(
            llm,
            settle_seconds=0,
            ocr_engine=FakeDetailOcr(),
            fingerprint_index=fingerprint_index,
        ).scan("support_cards", "acc_1", backend, self.root / "screens")
        self.assertEqual(llm.calls, [])
        self.assertEqual(result.records, [])
        self.assertEqual(len(result.reused_existing), 1)
        reused = result.reused_existing[0]
        self.assertEqual(reused["card_id"], "known_card")
        self.assertEqual(reused["metadata"]["source"], "account_library_fingerprint_reuse")
        self.assertTrue(reused["metadata"]["account_library_fingerprint_reuse"])
        self.assertEqual(result.stopped_reason, "repeated_card_or_end")
        self.assertEqual(len(backend.taps), 3)

    def test_support_scan_session_cache_prevents_model_call_when_looping_to_first_new_card(self) -> None:
        class EventLog:
            def __init__(self) -> None:
                self.entries = []

            def write(self, kind, message, **details):
                self.entries.append((kind, message, details))

        class VaryingBackend:
            def __init__(self) -> None:
                self.sequence = iter([0, 1, 0])
                self.taps = []

            def capture_game_viewport(self):
                variant = next(self.sequence, 0)
                width, height = 128, 80
                data = bytearray(width * height * 4)
                for y in range(height):
                    for x in range(width):
                        value = 230 if ((x // 8 + y // 8 + variant) % 2) else 30
                        offset = (y * width + x) * 4
                        data[offset : offset + 4] = bytes([value, value, value, 255])
                return CapturedViewport(width, height, width * 4, "BGRA", bytes(data))

            def tap(self, point):
                self.taps.append((point.x, point.y))

        backend = VaryingBackend()
        llm = FakeSequenceLlm(
            [
                {
                    "page_type": "support_card_detail",
                    "support_card": {"display_name": "[新卡一] チーム", "rarity": "SR", "card_type": "速度"},
                },
                {
                    "page_type": "support_card_detail",
                    "support_card": {"display_name": "[新卡二] チーム", "rarity": "SSR", "card_type": "耐力"},
                },
            ]
        )
        events = EventLog()
        scanner = VisionInventoryScanner(
            llm,
            settle_seconds=0,
            ocr_engine=FakeDetailOcr(),
            fingerprint_index=VisualFingerprintIndex(),
            event_log=events,
        )
        result = scanner.scan("support_cards", "acc_1", backend, self.root / "screens")
        self.assertEqual(len(result.records), 2)
        self.assertEqual(len(llm.calls), 2)
        self.assertEqual(result.stopped_reason, "repeated_card_or_end")
        reused_events = [entry for entry in events.entries if entry[0] == "inventory_scan.support_card_reused"]
        self.assertEqual(len(reused_events), 1)
        self.assertEqual(reused_events[0][2]["cache_scope"], "scan_session")

    def test_support_scan_does_not_reuse_fingerprint_from_other_account(self) -> None:
        backend = FakeBackend()
        card = {
            "page_type": "support_card_detail",
            "support_card": {"display_name": "[新卡] チーム", "rarity": "SR", "card_type": "耐力"},
        }
        llm = FakeSequenceLlm([card, card])
        fingerprint_index = VisualFingerprintIndex()
        fingerprint_index.add_fingerprint(
            "support:acc_other:known_card",
            "0000000000000000",
            label="[其他账号已有卡] チーム",
            metadata={
                "kind": "support_card",
                "account_id": "acc_other",
                "card_id": "known_card",
                "display_name": "[其他账号已有卡] チーム",
                "rarity": "SSR",
                "card_type": "速度",
                "level": 50,
                "limit_break": 4,
            },
        )
        result = VisionInventoryScanner(
            llm,
            settle_seconds=0,
            ocr_engine=FakeDetailOcr(),
            fingerprint_index=fingerprint_index,
        ).scan("support_cards", "acc_1", backend, self.root / "screens")
        self.assertEqual(len(llm.calls), 1)
        self.assertEqual(result.reused_existing, [])
        self.assertEqual([item["display_name"] for item in result.records], ["[新卡]チーム"])

    def test_support_scan_raises_token_budget_after_length_truncation(self) -> None:
        backend = FakeBackend()
        card = {
            "page_type": "support_card_detail",
            "support_card": {"display_name": "[重试卡] チーム", "rarity": "SSR", "card_type": "速度"},
        }
        llm = FakeSequenceLlm(
            [
                LlmError("视觉大模型输出达到 max_tokens=1600 上限并被截断（finish_reason=length）"),
                card,
                card,
            ]
        )
        result = VisionInventoryScanner(
            llm,
            settle_seconds=0,
            max_tokens=1600,
            parse_attempts=2,
        ).scan("support_cards", "acc_1", backend, self.root / "screens")
        self.assertEqual(len(result.records), 1)
        self.assertEqual(llm.calls[0]["max_tokens"], 1600)
        self.assertEqual(llm.calls[1]["max_tokens"], 3200)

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
        hall_result = InventoryScanResult(
            scan_type="hall_of_fame",
            account_id=account_id,
            records=[
                {
                    "entry_id": "hall_1",
                    "display_name": "ナリタトップロード",
                    "variant": "[Celestial Road]",
                    "rank": "UF6",
                    "rating": 52155,
                    "scenario": "",
                    "factors": [{"name": "スピード", "stars": 2, "kind": "blue"}],
                    "fingerprint": "",
                    "metadata": {"source": "avatar_catalog_match"},
                }
            ],
            screens=1,
            stopped_reason="completed",
        )
        hall_report = service.import_inventory_scan(hall_result, confirm=True)
        self.assertEqual(hall_report["imported"], 1)
        hall_entries = service.account_library.list_hall_of_fame(account_id)
        self.assertEqual(hall_entries[0].factors[0]["name"], "スピード")
        self.assertEqual(hall_entries[0].factors[0]["stars"], 2)


if __name__ == "__main__":
    unittest.main()
