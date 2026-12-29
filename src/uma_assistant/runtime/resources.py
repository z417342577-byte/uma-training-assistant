from __future__ import annotations

import os
import sys
from pathlib import Path


def bundled_catalog_directory() -> Path | None:
    override = os.environ.get("UMA_ASSISTANT_BUNDLED_CATALOG_DIR")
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
        candidate = root / "resources" / "catalog"
        if candidate.is_dir():
            return candidate
    return None


def bundled_catalog_package(filename: str = "base-catalog.json") -> Path | None:
    directory = bundled_catalog_directory()
    if directory is None:
        return None
    candidate = directory / filename
    return candidate if candidate.is_file() else None
