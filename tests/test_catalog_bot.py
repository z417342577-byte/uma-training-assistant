from __future__ import annotations

import json
import shutil
import unittest
import uuid
from pathlib import Path

from PIL import Image

from uma_assistant.catalog_bot import (
    FetchRecord,
    build_catalog_package,
    download_support_card_assets,
    parse_pure_db_factors,
    parse_utools_skills,
    parse_utools_support_cards,
    SUPPORT_COMMANDS,
    write_catalog_package,
)
from uma_assistant.data.catalog import load_catalog_package
from uma_assistant.recognition.image_analysis import VisualFingerprintIndex


def _next_page(key: str, rows: list[dict]) -> str:
    stream = f'0:["$","div",null,{{"{key}":{json.dumps(rows, ensure_ascii=False)}}}]'
    return f'<html><script>self.__next_f.push([1,{json.dumps(stream, ensure_ascii=False)}])</script></html>'


def _pure_db_page(groups: dict[str, list[str]]) -> str:
    headings = {
        "common_skill": "白因子（共通スキル）",
        "race": "白因子（レース）",
        "scenario": "白因子（シナリオ）",
        "other": "その他因子",
    }
    sections = []
    for factor_type, heading in headings.items():
        labels = "".join(f"<div>{label}</div>" for label in groups.get(factor_type, []))
        sections.append(
            f'<div><div class="font-bold">{heading}</div></div><div class="hidden">{labels}</div>'
            '<div class="flex flex-col gap-y-0.5"><button>+</button></div>'
        )
    return "<html>" + "".join(sections) + "</html>"


class CatalogBotTests(unittest.TestCase):
    def setUp(self) -> None:
        self.root = Path.cwd() / ".tmp_tests" / uuid.uuid4().hex
        self.root.mkdir(parents=True)

    def tearDown(self) -> None:
        shutil.rmtree(self.root, ignore_errors=True)

    def test_parses_next_flight_skills_and_support_cards(self) -> None:
        skills = parse_utools_skills(
            _next_page(
                "skills",
                [{"id": 1001, "skillName": "右回り○", "skillNameKana": "ミギマワリ", "skillDesc": "説明"}],
            )
        )
        cards = parse_utools_support_cards(
            _next_page(
                "supportCards",
                [{"id": 30331, "name": "ツルマルツヨシ", "title": "[テスト]", "rarity": 3, "command": 4}],
            )
        )
        self.assertEqual(skills[0]["skillName"], "右回り○")
        self.assertEqual(cards[0]["id"], 30331)
        self.assertEqual(SUPPORT_COMMANDS[0], "speed")
        self.assertEqual(SUPPORT_COMMANDS[4], "wisdom")
        self.assertEqual(SUPPORT_COMMANDS[5], "friend")
        self.assertEqual(SUPPORT_COMMANDS[6], "group")

    def test_parses_pure_db_hidden_factor_groups(self) -> None:
        groups = parse_pure_db_factors(
            _pure_db_page(
                {
                    "common_skill": ["右回り○", "直線巧者"],
                    "race": ["フェブラリーS"],
                    "scenario": ["URAシナリオ"],
                    "other": ["芝の遺伝子"],
                }
            )
        )
        self.assertEqual(groups["common_skill"], ["右回り○", "直線巧者"])
        self.assertEqual(groups["race"], ["フェブラリーS"])
        self.assertEqual(groups["scenario"], ["URAシナリオ"])
        self.assertEqual(groups["other"], ["芝の遺伝子"])

    def test_builds_valid_normalized_catalog_package(self) -> None:
        record = FetchRecord("https://example.invalid/data", "cache.html", "a" * 64, "2026-12-30T00:00:00+00:00", True, 10)
        package, counts = build_catalog_package(
            version="test.1",
            skills=[
                {
                    "id": 1001,
                    "skillName": "右回り○",
                    "skillNameKana": "ミギマワリ",
                    "rarity": 1,
                    "skillDesc": "説明",
                    "effectPatterns": [],
                }
            ],
            support_cards=[
                {
                    "id": 30331,
                    "name": "ツルマルツヨシ",
                    "title": "[テスト]",
                    "rarity": 3,
                    "command": 4,
                    "ev": False,
                    "tables": [],
                }
            ],
            factor_groups={
                "common_skill": ["右回り○"],
                "race": ["フェブラリーS"],
                "scenario": ["URAシナリオ"],
                "other": ["芝の遺伝子"],
            },
            snapshots={"skills": record, "support_cards": record, "white_factors": record},
            fetched_urls={"skills": record.url, "support_cards": record.url, "white_factors": record.url},
        )
        self.assertEqual(counts["skill"], 1)
        self.assertEqual(counts["support_card"], 1)
        self.assertEqual(counts["white_factor"], 4)
        by_category: dict[str, list[dict]] = {}
        for item in package["items"]:
            by_category.setdefault(item["category"], []).append(item)
        card = by_category["support_card"][0]
        self.assertEqual(card["canonical_japanese_name"], "[テスト] ツルマルツヨシ")
        self.assertEqual(card["metadata"]["rarity"], "SSR")
        self.assertEqual(card["metadata"]["command"], "wisdom")
        common = next(
            item
            for item in by_category["white_factor"]
            if item["metadata"]["factor_type"] == "common_skill"
        )
        self.assertEqual(common["metadata"]["related_skill_internal_id"], "skill_1001")

        output = write_catalog_package(self.root / "catalog.json", package)
        loaded = load_catalog_package(output)
        self.assertEqual(loaded.version, "test.1")
        self.assertEqual(len(loaded.items), 6)

    def test_support_asset_download_builds_fingerprint_index(self) -> None:
        class FakeFetcher:
            def fetch_binary(self, url, target):
                image = Image.new("RGB", (32, 40), (120, 60, 20))
                image.save(target)
                return True, ""

        report = download_support_card_assets(
            [{"id": 30331, "name": "ツルマルツヨシ", "title": "[テスト]", "rarity": 3, "command": 4}],
            FakeFetcher(),
            self.root / "images",
            self.root / "support-index.json",
        )
        self.assertEqual(report["downloaded"], 1)
        self.assertEqual(report["failed"], [])
        index = VisualFingerprintIndex.load(self.root / "support-index.json")
        self.assertIn("support_catalog:30331:full", index.entries)


if __name__ == "__main__":
    unittest.main()
