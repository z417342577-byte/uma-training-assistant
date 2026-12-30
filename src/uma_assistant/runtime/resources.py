from __future__ import annotations

import os
import sys
from pathlib import Path


def bundled_resources_directory() -> Path | None:
    override = os.environ.get("UMA_ASSISTANT_RESOURCES_DIR")
    if override:
        candidate = Path(override).expanduser().resolve()
        return candidate if candidate.is_dir() else None
    roots: list[Path] = []
    frozen_root = getattr(sys, "_MEIPASS", None)
    if frozen_root:
        roots.append(Path(frozen_root).resolve())
    module_path = Path(__file__).resolve()
    if len(module_path.parents) >= 4:
        roots.append(module_path.parents[3])
    for root in roots:
        candidate = root / "resources"
        if candidate.is_dir():
            return candidate
    return None


def bundled_catalog_directory() -> Path | None:
    override = os.environ.get("UMA_ASSISTANT_BUNDLED_CATALOG_DIR")
    if override:
        candidate = Path(override).expanduser().resolve()
        return candidate if candidate.is_dir() else None
    resources = bundled_resources_directory()
    if resources is None:
        return None
    candidate = resources / "catalog"
    return candidate if candidate.is_dir() else None


def bundled_catalog_package(filename: str = "base-catalog.json") -> Path | None:
    directory = bundled_catalog_directory()
    if directory is None:
        return None
    candidate = directory / filename
    return candidate if candidate.is_file() else None


def bundled_catalog_asset_path(relative: str | os.PathLike[str]) -> Path | None:
    """Resolve a packaged catalog asset relative to the runtime layout."""
    text = os.fspath(relative).strip()
    if not text:
        return None
    relative_path = Path(text)
    if relative_path.is_absolute() or ".." in relative_path.parts:
        return None
    resources = bundled_resources_directory()
    if resources is None:
        return None
    candidates = (
        resources / relative_path,
        resources.parent / relative_path,
        resources.parent / "data" / relative_path,
    )
    for candidate in candidates:
        if candidate.is_file():
            return candidate
    return None


def bundled_windows_ocr_script() -> Path | None:
    resources = bundled_resources_directory()
    if resources is None:
        return None
    candidate = resources / "ocr" / "windows_ocr.ps1"
    return candidate if candidate.is_file() else None


def bundled_image_convert_script() -> Path | None:
    resources = bundled_resources_directory()
    if resources is None:
        return None
    candidate = resources / "ocr" / "convert_to_png.ps1"
    return candidate if candidate.is_file() else None


def bundled_crop_script() -> Path | None:
    resources = bundled_resources_directory()
    if resources is None:
        return None
    candidate = resources / "ocr" / "crop_image.ps1"
    return candidate if candidate.is_file() else None
