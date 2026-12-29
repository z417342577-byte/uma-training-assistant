from __future__ import annotations

import json
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from uma_assistant.domain.layout import normalize_display_mode


class UiPackError(RuntimeError):
    pass


@dataclass(slots=True)
class UiTemplate:
    name: str
    file: str
    page: str
    method: str = "template"
    threshold: float = 0.82
    region: tuple[float, float, float, float] | None = None
    source: str = ""


@dataclass(slots=True)
class UiPack:
    root: Path
    manifest: dict[str, Any]
    templates: dict[str, UiTemplate] = field(default_factory=dict)
    points: dict[str, tuple[float, float]] = field(default_factory=dict)
    boxes: dict[str, tuple[float, float, float, float]] = field(default_factory=dict)

    @property
    def version(self) -> str:
        return str(self.manifest.get("pack_version", ""))

    @property
    def display_mode(self) -> str:
        return normalize_display_mode(self.manifest.get("display_mode") or self.manifest.get("orientation"))

    @property
    def calibrated(self) -> bool:
        return bool(self.manifest.get("calibrated", True))

    def template_path(self, name: str) -> Path:
        template = self.templates.get(name)
        if template is None:
            raise KeyError(name)
        return self.root / template.file

    def point(self, name: str, default: tuple[float, float] | None = None) -> tuple[float, float]:
        if name in self.points:
            return self.points[name]
        if default is not None:
            return default
        raise KeyError(name)

    def box(
        self,
        name: str,
        default: tuple[float, float, float, float] | None = None,
    ) -> tuple[float, float, float, float]:
        if name in self.boxes:
            return self.boxes[name]
        if default is not None:
            return default
        raise KeyError(name)


def load_ui_pack(root: str | Path) -> UiPack:
    pack_root = Path(root).resolve()
    manifest_path = pack_root / "manifest.json"
    templates_path = pack_root / "templates.json"
    if not manifest_path.is_file() or not templates_path.is_file():
        raise UiPackError("UI 素材包缺少 manifest.json 或 templates.json")
    try:
        manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
        template_data = json.loads(templates_path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise UiPackError(f"UI 素材包索引无法读取：{exc}") from exc
    templates: dict[str, UiTemplate] = {}
    for name, entry in template_data.get("templates", {}).items():
        relative = str(entry.get("file", ""))
        if not relative or not (pack_root / relative).is_file():
            raise UiPackError(f"UI 模板文件不存在：{name} -> {relative}")
        region_value = entry.get("region")
        region = tuple(float(item) for item in region_value) if isinstance(region_value, list) and len(region_value) == 4 else None
        templates[name] = UiTemplate(
            name=name,
            file=relative,
            page=str(entry.get("page", "")),
            method=str(entry.get("method", "template")),
            threshold=float(entry.get("threshold", 0.82)),
            region=region,
            source=str(entry.get("source", "")),
        )
    points: dict[str, tuple[float, float]] = {}
    for name, value in template_data.get("points", {}).items():
        if not isinstance(value, list) or len(value) != 2:
            raise UiPackError(f"UI 点位格式错误：{name}")
        points[name] = (float(value[0]), float(value[1]))
    boxes: dict[str, tuple[float, float, float, float]] = {}
    for name, value in template_data.get("boxes", {}).items():
        if not isinstance(value, list) or len(value) != 4:
            raise UiPackError(f"UI 区域格式错误：{name}")
        boxes[name] = tuple(float(item) for item in value)
    return UiPack(pack_root, manifest, templates, points, boxes)
