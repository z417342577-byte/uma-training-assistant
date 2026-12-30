from __future__ import annotations

import shutil
import unittest
import uuid
from pathlib import Path

import cv2
import numpy as np

from uma_assistant.recognition.character_avatars import CharacterAvatarMatcher


def _pattern(seed: int, background: tuple[int, int, int]) -> np.ndarray:
    rng = np.random.default_rng(seed)
    image = np.full((128, 128, 3), background, dtype=np.uint8)
    palette = [(20, 40, 230), (230, 60, 30), (30, 190, 80), (240, 210, 30), (200, 50, 200)]
    for index in range(28):
        color = palette[(index + seed) % len(palette)]
        p1 = (int(rng.integers(4, 124)), int(rng.integers(4, 124)))
        p2 = (int(rng.integers(4, 124)), int(rng.integers(4, 124)))
        if index % 3 == 0:
            cv2.circle(image, p1, int(rng.integers(6, 22)), color, -1)
        elif index % 3 == 1:
            cv2.rectangle(image, p1, p2, color, -1)
        else:
            cv2.line(image, p1, p2, color, int(rng.integers(3, 9)))
    cv2.putText(image, str(seed), (18, 112), cv2.FONT_HERSHEY_SIMPLEX, 1.6, (0, 0, 0), 5, cv2.LINE_AA)
    return image


class CharacterAvatarMatcherTests(unittest.TestCase):
    def setUp(self) -> None:
        self.root = Path.cwd() / ".tmp_tests" / uuid.uuid4().hex
        self.root.mkdir(parents=True)

    def tearDown(self) -> None:
        shutil.rmtree(self.root, ignore_errors=True)

    def test_matches_scaled_portrait_against_local_catalog(self) -> None:
        asset_dir = self.root / "catalog-assets" / "character-cards"
        asset_dir.mkdir(parents=True)
        first = _pattern(11, (235, 235, 235))
        second = _pattern(73, (210, 225, 240))
        cv2.imwrite(str(asset_dir / "100101.png"), first)
        cv2.imwrite(str(asset_dir / "100102.png"), second)
        matcher = CharacterAvatarMatcher(
            [
                {
                    "card_id": "100101",
                    "dress_id": "100101",
                    "character_name": "马娘甲",
                    "title": "[皮肤甲]",
                    "canonical_name": "[皮肤甲] 马娘甲",
                    "local_image": "catalog-assets/character-cards/100101.png",
                },
                {
                    "card_id": "100102",
                    "dress_id": "100102",
                    "character_name": "马娘乙",
                    "title": "[皮肤乙]",
                    "canonical_name": "[皮肤乙] 马娘乙",
                    "local_image": "catalog-assets/character-cards/100102.png",
                },
            ],
            self.root,
        )
        self.assertEqual(matcher.available_count, 2)
        query = cv2.resize(first, (108, 104), interpolation=cv2.INTER_AREA)
        match = matcher.match(query)
        self.assertIsNotNone(match)
        self.assertEqual(match.card_id, "100101")
        self.assertEqual(match.character_name, "马娘甲")
        self.assertEqual(match.title, "[皮肤甲]")
        self.assertIsNone(matcher.match(np.full((104, 108, 3), 127, dtype=np.uint8)))

    def test_packaged_runtime_asset_resolver_supplies_avatars(self) -> None:
        runtime_root = self.root / "runtime" / "0.1.1"
        asset_dir = runtime_root / "data" / "catalog-assets" / "character-cards"
        asset_dir.mkdir(parents=True)
        first = _pattern(29, (230, 230, 230))
        image_path = asset_dir / "100201.png"
        cv2.imwrite(str(image_path), first)
        item = {
            "card_id": "100201",
            "dress_id": "100201",
            "character_name": "运行时马娘",
            "title": "[运行时皮肤]",
            "canonical_name": "[运行时皮肤] 运行时马娘",
            "local_image": "catalog-assets/character-cards/100201.png",
        }
        matcher = CharacterAvatarMatcher(
            [item],
            self.root / "install" / "data",
            asset_resolver=lambda relative: runtime_root / "data" / relative,
        )
        self.assertEqual(matcher.available_count, 1)
        match = matcher.match(cv2.resize(first, (108, 104), interpolation=cv2.INTER_AREA))
        self.assertIsNotNone(match)
        self.assertEqual(match.card_id, "100201")


if __name__ == "__main__":
    unittest.main()
