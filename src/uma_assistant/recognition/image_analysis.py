from __future__ import annotations

import json
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import cv2
import numpy as np
from PIL import Image

from uma_assistant.assets.ui_pack import UiPack, UiTemplate


ImageSource = str | Path | np.ndarray

PACK_PAGE_NAMES = {
    "home": "home",
    "home_menu": "home_menu",
    "training_menu": "training_menu",
    "training_uma_menu": "training_uma_menu",
    "support_menu": "support_menu",
    "support_list": "support_card_list",
    "support_detail": "support_card_detail",
    "character_list": "character_list",
    "hall_list": "hall_list",
    "hall_menu": "hall_menu",
    "profile": "profile",
    "items": "items",
    "display_settings": "display_settings",
}


def image_dependency_versions() -> dict[str, str]:
    import PIL

    return {
        "numpy": str(np.__version__),
        "opencv": str(cv2.__version__),
        "pillow": str(PIL.__version__),
    }

PAGE_SPECIFICITY = {
    "home_menu": 1,
    "home": 1,
    "training_menu": 3,
    "training_uma_menu": 3,
    "support_menu": 3,
    "support_card_list": 3,
    "support_card_detail": 3,
    "character_list": 3,
    "hall_list": 3,
    "hall_menu": 3,
    "profile": 3,
    "items": 3,
    "display_settings": 3,
}

NON_PAGE_TEMPLATES = {
    "TrainingMenu.FormationEntry",
}


def load_bgr(path: str | Path) -> np.ndarray:
    source = Path(path)
    data = np.fromfile(str(source), dtype=np.uint8)
    image = cv2.imdecode(data, cv2.IMREAD_COLOR) if data.size else None
    if image is None:
        raise ValueError(f"无法读取图像：{source}")
    return image


def captured_to_bgr(captured) -> np.ndarray:
    width = int(captured.width)
    height = int(captured.height)
    stride = int(captured.stride)
    if width <= 0 or height <= 0 or len(captured.data) < stride * height:
        raise ValueError("截图尺寸或像素数据无效")
    raw = np.frombuffer(captured.data, dtype=np.uint8, count=stride * height).reshape(height, stride)
    bgra = raw[:, : width * 4].reshape(height, width, 4)
    if getattr(captured, "pixel_format", "BGRA").upper() != "BGRA":
        raise ValueError(f"不支持的截图像素格式：{getattr(captured, 'pixel_format', '')}")
    return cv2.cvtColor(bgra, cv2.COLOR_BGRA2BGR)


def as_bgr(source: ImageSource | Any) -> np.ndarray:
    if isinstance(source, (str, Path)):
        return load_bgr(source)
    if isinstance(source, np.ndarray):
        if source.ndim == 2:
            return cv2.cvtColor(source, cv2.COLOR_GRAY2BGR)
        if source.shape[2] == 4:
            return cv2.cvtColor(source, cv2.COLOR_BGRA2BGR)
        return source
    if hasattr(source, "data") and hasattr(source, "width") and hasattr(source, "height"):
        return captured_to_bgr(source)
    raise TypeError("不支持的图像来源")


def _pixel_box(image: np.ndarray, box: tuple[float, float, float, float] | None) -> tuple[int, int, int, int]:
    height, width = image.shape[:2]
    if box is None:
        return 0, 0, width, height
    x, y, box_width, box_height = box
    left = max(0, min(width - 1, round(x * width)))
    top = max(0, min(height - 1, round(y * height)))
    right = max(left + 1, min(width, round((x + box_width) * width)))
    bottom = max(top + 1, min(height, round((y + box_height) * height)))
    return left, top, right, bottom


def crop_region(image: np.ndarray, box: tuple[float, float, float, float]) -> np.ndarray:
    left, top, right, bottom = _pixel_box(image, box)
    return image[top:bottom, left:right].copy()


def roi_mean_difference(first: np.ndarray, second: np.ndarray, box: tuple[float, float, float, float] | None = None) -> float:
    if first.shape[:2] != second.shape[:2]:
        left = min(first.shape[1], second.shape[1])
        top = min(first.shape[0], second.shape[0])
        first = first[:top, :left]
        second = second[:top, :left]
    left, top, right, bottom = _pixel_box(first, box)
    a = cv2.cvtColor(first[top:bottom, left:right], cv2.COLOR_BGR2GRAY).astype(np.float32)
    b = cv2.cvtColor(second[top:bottom, left:right], cv2.COLOR_BGR2GRAY).astype(np.float32)
    return float(np.abs(a - b).mean())


def color_ratio(
    image: np.ndarray,
    box: tuple[float, float, float, float] | None,
    lower_hsv: tuple[int, int, int],
    upper_hsv: tuple[int, int, int],
) -> float:
    left, top, right, bottom = _pixel_box(image, box)
    region = cv2.cvtColor(image[top:bottom, left:right], cv2.COLOR_BGR2HSV)
    mask = cv2.inRange(region, np.array(lower_hsv, dtype=np.uint8), np.array(upper_hsv, dtype=np.uint8))
    return float(mask.mean() / 255.0)


def difference_hash(source: ImageSource | Any, *, hash_size: int = 8) -> str:
    image = as_bgr(source)
    rgb = cv2.cvtColor(image, cv2.COLOR_BGR2RGB)
    pil = Image.fromarray(rgb).convert("L").resize((hash_size + 1, hash_size), Image.Resampling.LANCZOS)
    pixels = np.asarray(pil, dtype=np.int16)
    bits = pixels[:, 1:] > pixels[:, :-1]
    value = 0
    for bit in bits.flatten():
        value = (value << 1) | int(bool(bit))
    return f"{value:0{(hash_size * hash_size + 3) // 4}x}"


def hamming_distance_hex(first: str, second: str) -> int:
    if len(first) != len(second):
        raise ValueError("指纹长度不一致")
    return sum((int(a, 16) ^ int(b, 16)).bit_count() for a, b in zip(first, second))


@dataclass(frozen=True, slots=True)
class TemplateMatch:
    name: str
    page: str
    score: float
    threshold: float
    bbox: tuple[int, int, int, int]
    center: tuple[float, float]
    normalized_center: tuple[float, float]

    @property
    def matched(self) -> bool:
        return self.score >= self.threshold


@dataclass(frozen=True, slots=True)
class VisualPageHint:
    page: str
    score: float
    matches: tuple[TemplateMatch, ...] = ()


class UiTemplateMatcher:
    def __init__(self, ui_pack: UiPack, *, search_margin: float = 0.025) -> None:
        self.ui_pack = ui_pack
        self.search_margin = max(0.0, float(search_margin))
        self._templates: dict[str, np.ndarray] = {}

    def _template(self, template: UiTemplate) -> np.ndarray:
        cached = self._templates.get(template.name)
        if cached is None:
            cached = load_bgr(self.ui_pack.template_path(template.name))
            self._templates[template.name] = cached
        return cached

    def match(self, screen: ImageSource | Any, template: UiTemplate) -> TemplateMatch | None:
        image = as_bgr(screen)
        if template.region is None:
            return None
        height, width = image.shape[:2]
        region_x, region_y, region_w, region_h = template.region
        left = max(0, min(width - 1, round(region_x * width)))
        top = max(0, min(height - 1, round(region_y * height)))
        target_width = max(2, min(width - left, round(region_w * width)))
        target_height = max(2, min(height - top, round(region_h * height)))
        resized = cv2.resize(self._template(template), (target_width, target_height), interpolation=cv2.INTER_AREA)
        margin_x = max(3, round(width * self.search_margin))
        margin_y = max(3, round(height * self.search_margin))
        search_left = max(0, left - margin_x)
        search_top = max(0, top - margin_y)
        search_right = min(width, left + target_width + margin_x)
        search_bottom = min(height, top + target_height + margin_y)
        search = image[search_top:search_bottom, search_left:search_right]
        if search.shape[0] < resized.shape[0] or search.shape[1] < resized.shape[1]:
            return None
        result = cv2.matchTemplate(search, resized, cv2.TM_CCOEFF_NORMED)
        _min_value, max_value, _min_location, max_location = cv2.minMaxLoc(result)
        score = float(max_value)
        if not np.isfinite(score):
            return None
        x = search_left + max_location[0]
        y = search_top + max_location[1]
        normalized_center = ((x + target_width / 2) / width, (y + target_height / 2) / height)
        return TemplateMatch(
            name=template.name,
            page=template.page,
            score=score,
            threshold=template.threshold,
            bbox=(x, y, target_width, target_height),
            center=(x + target_width / 2, y + target_height / 2),
            normalized_center=normalized_center,
        )

    def matches(self, screen: ImageSource | Any, *, page: str | None = None) -> list[TemplateMatch]:
        image = as_bgr(screen)
        result: list[TemplateMatch] = []
        for template in self.ui_pack.templates.values():
            if page is not None and template.page != page:
                continue
            matched = self.match(image, template)
            if matched is not None:
                result.append(matched)
        return sorted(result, key=lambda item: item.score, reverse=True)

    def best_page(self, screen: ImageSource | Any, *, known_pages: set[str] | None = None) -> VisualPageHint | None:
        grouped: dict[str, list[TemplateMatch]] = {}
        for match in self.matches(screen):
            if match.name in NON_PAGE_TEMPLATES:
                continue
            page = PACK_PAGE_NAMES.get(match.page)
            if not page or (known_pages is not None and page not in known_pages):
                continue
            grouped.setdefault(page, []).append(match)
        candidates: list[VisualPageHint] = []
        for page, matches in grouped.items():
            matched = [item for item in matches if item.matched]
            if not matched:
                continue
            best = max(matched, key=lambda item: item.score)
            bonus = min(0.04, max(0, len(matched) - 1) * 0.02)
            candidates.append(VisualPageHint(page, min(1.0, best.score + bonus), tuple(matches)))
        return (
            max(
                candidates,
                key=lambda item: (
                    PAGE_SPECIFICITY.get(item.page, 0),
                    sum(1 for match in item.matches if match.matched),
                    item.score,
                ),
            )
            if candidates
            else None
        )


@dataclass(slots=True)
class FingerprintEntry:
    key: str
    fingerprint: str
    label: str = ""
    metadata: dict[str, Any] = field(default_factory=dict)


@dataclass(frozen=True, slots=True)
class FingerprintMatch:
    key: str
    fingerprint: str
    label: str
    metadata: dict[str, Any]
    distance: int
    similarity: float


class VisualFingerprintIndex:
    def __init__(self, entries: dict[str, FingerprintEntry] | None = None) -> None:
        self.entries = entries or {}

    def add_image(
        self,
        key: str,
        source: ImageSource | Any,
        *,
        label: str = "",
        metadata: dict[str, Any] | None = None,
        hash_size: int = 8,
    ) -> FingerprintEntry:
        entry = FingerprintEntry(key, difference_hash(source, hash_size=hash_size), label, dict(metadata or {}))
        self.entries[key] = entry
        return entry

    def add_fingerprint(
        self,
        key: str,
        fingerprint: str,
        *,
        label: str = "",
        metadata: dict[str, Any] | None = None,
    ) -> FingerprintEntry:
        value = str(fingerprint).strip().lower()
        if not value:
            raise ValueError("指纹不能为空")
        entry = FingerprintEntry(str(key), value, label, dict(metadata or {}))
        self.entries[entry.key] = entry
        return entry

    def query(
        self,
        source: ImageSource | Any,
        *,
        limit: int = 5,
        min_similarity: float = 0.0,
        hash_size: int = 8,
    ) -> list[FingerprintMatch]:
        fingerprint = difference_hash(source, hash_size=hash_size)
        return self.query_fingerprint(
            fingerprint,
            limit=limit,
            min_similarity=min_similarity,
            hash_size=hash_size,
        )

    def query_fingerprint(
        self,
        fingerprint: str,
        *,
        limit: int = 5,
        min_similarity: float = 0.0,
        hash_size: int = 8,
    ) -> list[FingerprintMatch]:
        fingerprint = str(fingerprint).strip().lower()
        if not fingerprint:
            return []
        total_bits = hash_size * hash_size
        candidates: list[FingerprintMatch] = []
        for entry in self.entries.values():
            if len(entry.fingerprint) != len(fingerprint):
                continue
            distance = hamming_distance_hex(fingerprint, entry.fingerprint)
            similarity = 1.0 - distance / total_bits
            if similarity >= min_similarity:
                candidates.append(
                    FingerprintMatch(
                        entry.key,
                        entry.fingerprint,
                        entry.label,
                        dict(entry.metadata),
                        distance,
                        similarity,
                    )
                )
        return sorted(candidates, key=lambda item: (item.distance, item.key))[: max(1, int(limit))]

    def save(self, path: str | Path) -> Path:
        target = Path(path)
        target.parent.mkdir(parents=True, exist_ok=True)
        payload = {
            "schema": "uma.visual_fingerprint_index.v1",
            "entries": {
                key: {
                    "fingerprint": entry.fingerprint,
                    "label": entry.label,
                    "metadata": entry.metadata,
                }
                for key, entry in sorted(self.entries.items())
            },
        }
        target.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
        return target

    @classmethod
    def load(cls, path: str | Path) -> "VisualFingerprintIndex":
        source = Path(path)
        data = json.loads(source.read_text(encoding="utf-8"))
        entries: dict[str, FingerprintEntry] = {}
        for key, value in (data.get("entries") or {}).items():
            if not isinstance(value, dict) or not value.get("fingerprint"):
                continue
            entries[str(key)] = FingerprintEntry(
                str(key),
                str(value["fingerprint"]),
                str(value.get("label", "")),
                dict(value.get("metadata") or {}),
            )
        return cls(entries)
