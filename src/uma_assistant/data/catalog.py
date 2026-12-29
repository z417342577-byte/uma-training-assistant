from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from .database import Database


@dataclass(slots=True)
class CatalogItem:
    internal_id: str
    canonical_name: str
    category: str
    aliases: list[str] = field(default_factory=list)
    provenance: list[dict[str, Any]] = field(default_factory=list)
    enabled: bool = True
    metadata: dict[str, Any] = field(default_factory=dict)


@dataclass(slots=True)
class CatalogPackage:
    version: str
    source: str
    items: list[CatalogItem]
    notes: str = ""
    content_hash: str = ""


@dataclass(slots=True)
class CatalogDiff:
    version: str
    base_version: str | None
    added: list[str]
    changed: list[str]
    missing: list[str]
    unchanged: int

    def as_dict(self) -> dict[str, Any]:
        return {
            "version": self.version,
            "base_version": self.base_version,
            "added": self.added,
            "changed": self.changed,
            "missing": self.missing,
            "unchanged": self.unchanged,
        }


def load_catalog_package(path: str | Path) -> CatalogPackage:
    file_path = Path(path)
    raw = file_path.read_bytes()
    try:
        data = json.loads(raw.decode("utf-8-sig"))
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise ValueError(f"无法解析目录数据包：{file_path}") from exc
    version = str(data.get("version", "")).strip()
    source = str(data.get("source", "imported_package")).strip()
    if not version:
        raise ValueError("目录数据包缺少 version")
    items_raw = data.get("items")
    if not isinstance(items_raw, list):
        raise ValueError("目录数据包 items 必须为数组")
    items: list[CatalogItem] = []
    seen: set[str] = set()
    for index, entry in enumerate(items_raw):
        if not isinstance(entry, dict):
            raise ValueError(f"items[{index}] 必须为对象")
        internal_id = str(entry.get("internal_id", "")).strip()
        canonical_name = str(entry.get("canonical_japanese_name", "")).strip()
        category = str(entry.get("category", "")).strip()
        if not internal_id or not canonical_name or not category:
            raise ValueError(f"items[{index}] 缺少 internal_id、canonical_japanese_name 或 category")
        if internal_id in seen:
            raise ValueError(f"目录数据包含重复 internal_id：{internal_id}")
        seen.add(internal_id)
        items.append(
            CatalogItem(
                internal_id=internal_id,
                canonical_name=canonical_name,
                category=category,
                aliases=[str(item) for item in entry.get("aliases", []) if str(item).strip()],
                provenance=list(entry.get("provenance", [])),
                enabled=bool(entry.get("enabled", True)),
                metadata=dict(entry.get("metadata", {})),
            )
        )
    return CatalogPackage(
        version=version,
        source=source,
        items=items,
        notes=str(data.get("notes", "")),
        content_hash=hashlib.sha256(raw).hexdigest(),
    )


class CatalogService:
    def __init__(self, database: Database) -> None:
        self.database = database

    def active_version(self) -> str | None:
        with self.database.connection() as connection:
            row = connection.execute("SELECT version FROM catalog_versions WHERE active = 1 LIMIT 1").fetchone()
        return row["version"] if row else None

    def versions(self) -> list[dict[str, Any]]:
        with self.database.connection() as connection:
            rows = connection.execute("SELECT * FROM catalog_versions ORDER BY created_at DESC").fetchall()
        return [dict(row) for row in rows]

    def version_info(self, version: str) -> dict[str, Any] | None:
        with self.database.connection() as connection:
            row = connection.execute("SELECT * FROM catalog_versions WHERE version = ?", (version,)).fetchone()
        return dict(row) if row else None

    def list_models(self, category: str | None = None) -> list[CatalogItem]:
        version = self.active_version()
        if not version:
            return []
        sql = "SELECT * FROM catalog_items WHERE version = ?"
        parameters: list[Any] = [version]
        if category:
            sql += " AND category = ?"
            parameters.append(category)
        sql += " ORDER BY category, internal_id"
        with self.database.connection() as connection:
            rows = connection.execute(sql, parameters).fetchall()
        result: list[CatalogItem] = []
        for row in rows:
            result.append(
                CatalogItem(
                    internal_id=row["internal_id"],
                    canonical_name=row["canonical_name"],
                    category=row["category"],
                    aliases=json.loads(row["aliases_json"]),
                    provenance=json.loads(row["provenance_json"]),
                    enabled=bool(row["enabled"]),
                    metadata=json.loads(row["metadata_json"]),
                )
            )
        return result

    def _items_for_version(self, version: str | None) -> dict[str, dict[str, Any]]:
        if not version:
            return {}
        with self.database.connection() as connection:
            rows = connection.execute("SELECT * FROM catalog_items WHERE version = ?", (version,)).fetchall()
        return {row["internal_id"]: dict(row) for row in rows}

    @staticmethod
    def _normalized(item: CatalogItem | dict[str, Any]) -> dict[str, Any]:
        if isinstance(item, CatalogItem):
            return {
                "canonical_name": item.canonical_name,
                "category": item.category,
                "aliases": item.aliases,
                "provenance": item.provenance,
                "enabled": item.enabled,
                "metadata": item.metadata,
            }
        return {
            "canonical_name": item["canonical_name"],
            "category": item["category"],
            "aliases": json.loads(item["aliases_json"]),
            "provenance": json.loads(item["provenance_json"]),
            "enabled": bool(item["enabled"]),
            "metadata": json.loads(item["metadata_json"]),
        }

    def preview(self, package: CatalogPackage) -> CatalogDiff:
        base_version = self.active_version()
        previous = self._items_for_version(base_version)
        incoming = {item.internal_id: item for item in package.items}
        added = sorted(set(incoming) - set(previous))
        missing = sorted(set(previous) - set(incoming))
        changed: list[str] = []
        unchanged = 0
        for internal_id in sorted(set(incoming) & set(previous)):
            if self._normalized(incoming[internal_id]) != self._normalized(previous[internal_id]):
                changed.append(internal_id)
            else:
                unchanged += 1
        return CatalogDiff(package.version, base_version, added, changed, missing, unchanged)

    def import_package(self, package: CatalogPackage, *, confirm: bool = False) -> CatalogDiff:
        diff = self.preview(package)
        if not confirm:
            if diff.added or diff.changed or diff.missing:
                raise ValueError("目录存在差异，必须先确认差异预览")
            return diff
        created_at = datetime.now(timezone.utc).isoformat()
        with self.database.transaction() as connection:
            existing = connection.execute("SELECT 1 FROM catalog_versions WHERE version = ?", (package.version,)).fetchone()
            if existing:
                raise ValueError(f"目录版本已存在：{package.version}")
            connection.execute(
                "INSERT INTO catalog_versions(version, source, active, created_at, notes) VALUES (?, ?, 0, ?, ?)",
                (package.version, package.source, created_at, package.notes),
            )
            for item in package.items:
                connection.execute(
                    """
                    INSERT INTO catalog_items(version, internal_id, canonical_name, category, aliases_json, provenance_json, enabled, metadata_json)
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        package.version,
                        item.internal_id,
                        item.canonical_name,
                        item.category,
                        json.dumps(item.aliases, ensure_ascii=False),
                        json.dumps(item.provenance, ensure_ascii=False),
                        int(item.enabled),
                        json.dumps(item.metadata, ensure_ascii=False),
                    ),
                )
            connection.execute("UPDATE catalog_versions SET active = 0 WHERE active = 1")
            connection.execute("UPDATE catalog_versions SET active = 1 WHERE version = ?", (package.version,))
        return diff

    def rollback(self, version: str) -> None:
        with self.database.transaction() as connection:
            exists = connection.execute("SELECT 1 FROM catalog_versions WHERE version = ?", (version,)).fetchone()
            if not exists:
                raise KeyError(version)
            connection.execute("UPDATE catalog_versions SET active = 0 WHERE active = 1")
            connection.execute("UPDATE catalog_versions SET active = 1 WHERE version = ?", (version,))

    def list_items(self, category: str | None = None, query: str | None = None) -> list[dict[str, Any]]:
        version = self.active_version()
        if not version:
            return []
        sql = "SELECT * FROM catalog_items WHERE version = ?"
        parameters: list[Any] = [version]
        if category:
            sql += " AND category = ?"
            parameters.append(category)
        if query:
            sql += " AND (canonical_name LIKE ? OR aliases_json LIKE ? OR internal_id LIKE ?)"
            pattern = f"%{query}%"
            parameters.extend([pattern, pattern, pattern])
        sql += " ORDER BY category, canonical_name"
        with self.database.connection() as connection:
            rows = connection.execute(sql, parameters).fetchall()
        return [dict(row) for row in rows]

    def counts(self) -> dict[str, int]:
        version = self.active_version()
        if not version:
            return {}
        with self.database.connection() as connection:
            rows = connection.execute(
                "SELECT category, COUNT(*) AS count FROM catalog_items WHERE version = ? GROUP BY category",
                (version,),
            ).fetchall()
        return {row["category"]: row["count"] for row in rows}
