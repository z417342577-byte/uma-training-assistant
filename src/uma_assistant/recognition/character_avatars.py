from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import cv2
import numpy as np
from PIL import Image


@dataclass(frozen=True, slots=True)
class CharacterAvatarMatch:
    card_id: str
    dress_id: str
    character_name: str
    title: str
    canonical_name: str
    local_image: str
    score: float
    second_score: float


class CharacterAvatarMatcher:
    """Match captured Uma card portraits against the bundled avatar catalog."""

    def __init__(
        self,
        items: list[dict[str, Any]],
        data_root: str | Path,
        *,
        asset_resolver: Callable[[str], Path | None] | None = None,
        nfeatures: int = 220,
        min_score: float = 6.0,
        min_margin: float = 1.5,
        min_ratio: float = 1.25,
    ) -> None:
        self.data_root = Path(data_root)
        self.asset_resolver = asset_resolver
        self.nfeatures = max(64, int(nfeatures))
        self.min_score = max(0.0, float(min_score))
        self.min_margin = max(0.0, float(min_margin))
        self.min_ratio = max(1.0, float(min_ratio))
        self.orb = cv2.ORB_create(
            nfeatures=self.nfeatures,
            scaleFactor=1.2,
            nlevels=5,
            edgeThreshold=10,
            patchSize=15,
        )
        self.matcher = cv2.BFMatcher(cv2.NORM_HAMMING)
        self.entries: list[dict[str, Any]] = []
        descriptors: list[np.ndarray] = []
        owners: list[int] = []
        for raw_item in items:
            item = dict(raw_item)
            relative = str(item.get("local_image") or "").strip()
            if not relative:
                continue
            image_path = self.data_root / relative
            if not image_path.is_file() and self.asset_resolver is not None:
                image_path = self.asset_resolver(relative)
            if image_path is None or not image_path.is_file():
                continue
            try:
                with Image.open(image_path) as image:
                    gray = self._reference_gray(image)
                _keypoints, desc = self.orb.detectAndCompute(gray, None)
            except Exception:
                continue
            if desc is None or len(desc) == 0:
                continue
            entry_index = len(self.entries)
            self.entries.append(item)
            descriptors.append(desc.astype(np.uint8))
            owners.extend([entry_index] * len(desc))
        self._descriptors = np.vstack(descriptors) if descriptors else np.empty((0, 32), dtype=np.uint8)
        self._owners = np.asarray(owners, dtype=np.int32)

    @staticmethod
    def _reference_gray(image: Image.Image) -> np.ndarray:
        rgba = image.convert("RGBA")
        background = Image.new("RGB", rgba.size, (160, 160, 160))
        background.paste(rgba, mask=rgba.getchannel("A"))
        return cv2.cvtColor(np.asarray(background), cv2.COLOR_RGB2GRAY)

    @property
    def available_count(self) -> int:
        return len(self.entries)

    def match(self, tile_bgr: np.ndarray) -> CharacterAvatarMatch | None:
        if not self.entries or tile_bgr is None or tile_bgr.size == 0:
            return None
        gray = cv2.cvtColor(tile_bgr, cv2.COLOR_BGR2GRAY) if tile_bgr.ndim == 3 else tile_bgr
        _keypoints, desc = self.orb.detectAndCompute(gray, None)
        if desc is None or len(desc) == 0:
            return None
        try:
            matches = self.matcher.knnMatch(desc, self._descriptors, k=2)
        except cv2.error:
            return None
        scores = np.zeros(len(self.entries), dtype=np.float64)
        for pair in matches:
            if not pair:
                continue
            nearest = pair[0]
            weight = 1.0 - float(nearest.distance) / 256.0
            if weight > 0:
                scores[self._owners[int(nearest.trainIdx)]] += weight
        order = np.argsort(scores)[::-1]
        best_index = int(order[0])
        best_score = float(scores[best_index])
        second_score = float(scores[int(order[1])]) if len(order) > 1 else 0.0
        if best_score < self.min_score:
            return None
        if best_score - second_score < self.min_margin:
            return None
        if second_score > 0 and best_score < second_score * self.min_ratio:
            return None
        entry = self.entries[best_index]
        return CharacterAvatarMatch(
            card_id=str(entry.get("card_id") or ""),
            dress_id=str(entry.get("dress_id") or ""),
            character_name=str(entry.get("character_name") or ""),
            title=str(entry.get("title") or ""),
            canonical_name=str(entry.get("canonical_name") or ""),
            local_image=str(entry.get("local_image") or ""),
            score=best_score,
            second_score=second_score,
        )
