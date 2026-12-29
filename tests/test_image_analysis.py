from __future__ import annotations

import shutil
import unittest
import uuid
from pathlib import Path

import cv2
import numpy as np

from uma_assistant.assets.ui_pack import UiPack, UiTemplate
from uma_assistant.devices.base import CapturedViewport
from uma_assistant.recognition.image_analysis import (
    UiTemplateMatcher,
    VisualFingerprintIndex,
    captured_to_bgr,
    color_ratio,
    crop_region,
    difference_hash,
    hamming_distance_hex,
    roi_mean_difference,
)


def _save_png(path: Path, image: np.ndarray) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    ok, encoded = cv2.imencode(".png", image)
    if not ok:
        raise RuntimeError("png encode failed")
    encoded.tofile(str(path))


class ImageAnalysisTests(unittest.TestCase):
    def setUp(self) -> None:
        self.root = Path.cwd() / ".tmp_tests" / uuid.uuid4().hex
        self.root.mkdir(parents=True)

    def tearDown(self) -> None:
        shutil.rmtree(self.root, ignore_errors=True)

    def test_template_matching_prefers_specific_page_over_common_menu_overlay(self) -> None:
        screen = np.zeros((200, 320, 3), dtype=np.uint8)
        menu_box = (0.60, 0.10, 0.20, 0.20)
        page_box = (0.10, 0.15, 0.24, 0.22)
        menu_region = crop_region(screen, menu_box)
        menu_region[:] = (40, 180, 60)
        cv2.rectangle(menu_region, (8, 8), (35, 30), (20, 20, 220), -1)
        page_region = crop_region(screen, page_box)
        page_region[:] = (190, 90, 30)
        cv2.circle(page_region, (28, 24), 12, (230, 230, 20), -1)

        menu_path = self.root / "templates" / "menu.png"
        page_path = self.root / "templates" / "page.png"
        _save_png(menu_path, crop_region(screen, menu_box))
        _save_png(page_path, crop_region(screen, page_box))
        pack = UiPack(
            self.root,
            {"pack_version": "test"},
            templates={
                "Menu.Common": UiTemplate("Menu.Common", "templates/menu.png", "home_menu", threshold=0.9, region=menu_box),
                "Training.Page": UiTemplate(
                    "Training.Page", "templates/page.png", "training_menu", threshold=0.9, region=page_box
                ),
            },
        )
        matcher = UiTemplateMatcher(pack)
        hint = matcher.best_page(screen)
        self.assertIsNotNone(hint)
        self.assertEqual(hint.page, "training_menu")
        self.assertGreaterEqual(hint.score, 0.99)
        self.assertEqual(len([item for item in hint.matches if item.matched]), 1)
        self.assertEqual(len([item for item in matcher.matches(screen) if item.matched]), 2)

    def test_roi_difference_and_color_ratio(self) -> None:
        first = np.zeros((100, 100, 3), dtype=np.uint8)
        second = first.copy()
        first[20:60, 10:50] = (0, 0, 255)
        second[20:60, 10:50] = (0, 0, 200)
        self.assertGreater(roi_mean_difference(first, second, (0.1, 0.2, 0.4, 0.4)), 10)
        self.assertEqual(roi_mean_difference(first, first), 0)
        red_ratio = color_ratio(first, (0.1, 0.2, 0.4, 0.4), (0, 120, 100), (10, 255, 255))
        self.assertGreater(red_ratio, 0.98)

    def test_fingerprint_index_round_trip_and_similarity(self) -> None:
        first = np.zeros((80, 80, 3), dtype=np.uint8)
        cv2.rectangle(first, (5, 5), (50, 40), (255, 120, 20), -1)
        second = np.zeros((80, 80, 3), dtype=np.uint8)
        cv2.circle(second, (40, 40), 28, (20, 220, 80), -1)
        self.assertEqual(len(difference_hash(first)), 16)
        self.assertGreater(hamming_distance_hex(difference_hash(first), difference_hash(second)), 10)

        index = VisualFingerprintIndex()
        index.add_image("support.one", first, label="速度卡", metadata={"rarity": "SSR"})
        index.add_image("support.two", second, label="耐力卡")
        matches = index.query(first, min_similarity=0.9)
        self.assertEqual(matches[0].key, "support.one")
        self.assertEqual(matches[0].similarity, 1.0)
        path = index.save(self.root / "index.json")
        loaded = VisualFingerprintIndex.load(path)
        self.assertEqual(loaded.query(second)[0].key, "support.two")
        self.assertEqual(loaded.entries["support.one"].metadata["rarity"], "SSR")

    def test_captured_bgra_is_converted_to_bgr(self) -> None:
        bgr = np.zeros((2, 2, 3), dtype=np.uint8)
        bgr[0, 0] = (1, 2, 3)
        bgra = cv2.cvtColor(bgr, cv2.COLOR_BGR2BGRA)
        captured = CapturedViewport(2, 2, 8, "BGRA", bgra.tobytes())
        converted = captured_to_bgr(captured)
        self.assertTrue(np.array_equal(converted, bgr))


if __name__ == "__main__":
    unittest.main()
