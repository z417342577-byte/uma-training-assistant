from __future__ import annotations

import json
import shutil
import unittest
import uuid
from pathlib import Path

from uma_assistant.domain.models import (
    HallOfFameEntry,
    InheritanceFormationPreset,
    OwnedCharacterCard,
    OwnedSupportCard,
    RaceDefinition,
    RaceSchedulePreset,
    ScheduleEntry,
    SupportFormationPreset,
)
from uma_assistant.runtime.paths import AppPaths
from uma_assistant.service import AppService


class FormationTests(unittest.TestCase):
    def setUp(self) -> None:
        self.root = Path.cwd() / ".tmp_tests" / uuid.uuid4().hex
        self.root.mkdir(parents=True)
        self.service = AppService(AppPaths(self.root), bundled_catalog_path=self.root / "missing.json")
        self.account = self.service.accounts.create("主账号")
        self.other = self.service.accounts.create("副账号")

    def tearDown(self) -> None:
        shutil.rmtree(self.root, ignore_errors=True)

    def test_owned_characters_support_cards_and_hall_are_account_isolated(self) -> None:
        self.service.account_library.upsert_character(OwnedCharacterCard(self.account, "char_special", "特别周", "SSR", "通常", 4))
        self.service.account_library.upsert_support_card(OwnedSupportCard(self.account, "support_speed", "速度援助", "SSR", "速度", 50, 4))
        self.service.account_library.upsert_hall_of_fame(HallOfFameEntry(self.account, "hof_1", "特别周", "通常", "UD", 18000, "URA"))
        self.assertEqual(len(self.service.account_library.list_characters(self.account)), 1)
        self.assertEqual(len(self.service.account_library.list_support_cards(self.account)), 1)
        self.assertEqual(len(self.service.account_library.list_hall_of_fame(self.account)), 1)
        self.assertEqual(self.service.account_library.list_characters(self.other), [])
        self.assertEqual(self.service.account_library.list_support_cards(self.other), [])
        self.assertEqual(self.service.account_library.list_hall_of_fame(self.other), [])

    def test_support_and_inheritance_formation_presets_round_trip(self) -> None:
        support = SupportFormationPreset(
            "support_1",
            self.account,
            "速度编成",
            ["c1", "c2", "c3", "c4", "c5"],
            "friend_ssr",
        )
        inheritance = InheritanceFormationPreset(
            "inherit_1",
            self.account,
            "继承方案",
            ["hof_1", "hof_2"],
            game_set_index=2,
            slot_index=4,
        )
        self.service.formations.save_support(support)
        self.service.formations.save_inheritance(inheritance)
        self.assertEqual(self.service.formations.list_support(self.account)[0].own_card_ids, support.own_card_ids)
        loaded = self.service.formations.list_inheritance(self.account)[0]
        self.assertEqual(loaded.parent_entry_ids, ["hof_1", "hof_2"])
        self.assertEqual((loaded.game_set_index, loaded.slot_index), (2, 4))

    def test_account_package_requires_confirmation_and_imports_all_sections(self) -> None:
        package_path = self.root / "account-library.json"
        package_path.write_text(
            json.dumps(
                {
                    "package_version": "test-1",
                    "characters": [{"item_id": "char_1", "display_name": "特别周", "rarity": "SSR", "variant": "通常"}],
                    "support_cards": [{"card_id": "support_1", "display_name": "速度卡", "rarity": "SSR", "card_type": "速度", "level": 50, "limit_break": 4}],
                    "hall_of_fame": [{"entry_id": "hof_1", "display_name": "特别周", "rank": "UD", "rating": 18000, "scenario": "URA"}],
                    "race_definitions": [{"race_id": "race_1", "display_name": "测试比赛", "grade": "GⅠ", "venue": "东京", "surface": "草地", "distance": 2400}],
                    "race_schedules": [
                        {
                            "preset_id": "schedule_1",
                            "name": "三年日程",
                            "game_binding_slot": 3,
                            "entries": [{"career_year": 1, "month": 6, "half": "first", "race_id": "race_1"}],
                        }
                    ],
                },
                ensure_ascii=False,
            ),
            encoding="utf-8",
        )
        preview = self.service.preview_account_library(self.account, package_path)
        self.assertEqual(preview["incoming"]["support_cards"], 1)
        with self.assertRaises(ValueError):
            self.service.import_account_library(self.account, package_path, confirm=False)
        report = self.service.import_account_library(self.account, package_path, confirm=True)
        self.assertEqual(report["hall_of_fame"], 1)
        self.assertEqual(self.service.account_library.list_characters(self.account)[0].item_id, "char_1")
        self.assertEqual(self.service.account_library.list_support_cards(self.account)[0].card_id, "support_1")
        self.assertEqual(self.service.account_library.list_hall_of_fame(self.account)[0].entry_id, "hof_1")
        self.assertEqual(self.service.races.list_definitions()[0].race_id, "race_1")
        schedule = self.service.races.get_schedule("schedule_1")
        self.assertIsNotNone(schedule)
        self.assertEqual(schedule.entries[0].race_id, "race_1")

    def test_race_schedule_preset_keeps_game_binding_slot(self) -> None:
        preset = RaceSchedulePreset(
            "schedule_test",
            "赛事方案",
            [ScheduleEntry(1, 6, "first", "race_1")],
            game_binding_slot=7,
        )
        self.service.races.save_schedule(preset)
        loaded = self.service.races.get_schedule("schedule_test")
        self.assertEqual(loaded.game_binding_slot, 7)
        self.assertEqual(loaded.entries[0].career_year, 1)

    def test_scan_is_paused_when_adapter_and_calibration_are_missing(self) -> None:
        result = self.service.scan_account_library("support_cards", self.account)
        self.assertEqual(result.status, "paused")
        self.assertTrue(any("尚未标定" in error for error in result.errors))
        events = self.service.event_log.tail(10)
        self.assertTrue(any(item["kind"] == "account_library.scan" for item in events))


if __name__ == "__main__":
    unittest.main()
