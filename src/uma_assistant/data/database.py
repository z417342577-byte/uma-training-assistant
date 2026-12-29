from __future__ import annotations

import contextlib
import shutil
import sqlite3
from collections.abc import Iterator
from pathlib import Path

from uma_assistant.version import SCHEMA_VERSION

SCHEMA_SQL = """
CREATE TABLE IF NOT EXISTS schema_migrations (
    version INTEGER PRIMARY KEY,
    applied_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS assistant_settings (
    id INTEGER PRIMARY KEY CHECK (id = 1),
    startup_backend_id TEXT NOT NULL,
    startup_device_id TEXT NOT NULL,
    payload TEXT NOT NULL,
    updated_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS accounts (
    account_id TEXT PRIMARY KEY,
    display_name TEXT NOT NULL UNIQUE,
    platform_hint TEXT NOT NULL DEFAULT '',
    notes TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS device_profiles (
    device_id TEXT PRIMARY KEY,
    backend_id TEXT NOT NULL,
    display_name TEXT NOT NULL,
    payload TEXT NOT NULL,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS tasks (
    task_id TEXT PRIMARY KEY,
    account_id TEXT NOT NULL,
    name TEXT NOT NULL,
    task_version INTEGER NOT NULL,
    payload TEXT NOT NULL,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    FOREIGN KEY (account_id) REFERENCES accounts(account_id) ON DELETE CASCADE
);

CREATE INDEX IF NOT EXISTS idx_tasks_account ON tasks(account_id);

CREATE TABLE IF NOT EXISTS stamina_items (
    account_id TEXT NOT NULL,
    item_id TEXT NOT NULL,
    display_name TEXT NOT NULL,
    quantity INTEGER NOT NULL CHECK (quantity >= 0),
    icon_fingerprint TEXT NOT NULL DEFAULT '',
    effect TEXT NOT NULL DEFAULT '',
    expires_at TEXT,
    last_checked_at TEXT NOT NULL,
    PRIMARY KEY (account_id, item_id),
    FOREIGN KEY (account_id) REFERENCES accounts(account_id) ON DELETE CASCADE
);

CREATE TABLE IF NOT EXISTS runs (
    run_id TEXT PRIMARY KEY,
    task_id TEXT NOT NULL,
    account_id TEXT NOT NULL,
    round_number INTEGER NOT NULL,
    status TEXT NOT NULL CHECK (status IN ('pending', 'committed', 'aborted')),
    payload TEXT NOT NULL,
    result_payload TEXT,
    created_at TEXT NOT NULL,
    committed_at TEXT,
    FOREIGN KEY (task_id) REFERENCES tasks(task_id),
    FOREIGN KEY (account_id) REFERENCES accounts(account_id)
);

CREATE INDEX IF NOT EXISTS idx_runs_task_status ON runs(task_id, status);

CREATE TABLE IF NOT EXISTS stamina_usage (
    usage_id INTEGER PRIMARY KEY AUTOINCREMENT,
    run_id TEXT NOT NULL,
    task_id TEXT NOT NULL,
    account_id TEXT NOT NULL,
    round_number INTEGER NOT NULL,
    item_id TEXT NOT NULL,
    quantity INTEGER NOT NULL,
    stamina_before INTEGER,
    stamina_after INTEGER,
    status TEXT NOT NULL CHECK (status IN ('pending', 'verified', 'failed')),
    reason TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL,
    verified_at TEXT
);

CREATE INDEX IF NOT EXISTS idx_stamina_usage_task ON stamina_usage(task_id, status);

CREATE TABLE IF NOT EXISTS catalog_versions (
    version TEXT PRIMARY KEY,
    source TEXT NOT NULL,
    active INTEGER NOT NULL DEFAULT 0,
    created_at TEXT NOT NULL,
    notes TEXT NOT NULL DEFAULT ''
);

CREATE TABLE IF NOT EXISTS catalog_items (
    version TEXT NOT NULL,
    internal_id TEXT NOT NULL,
    canonical_name TEXT NOT NULL,
    category TEXT NOT NULL,
    aliases_json TEXT NOT NULL DEFAULT '[]',
    provenance_json TEXT NOT NULL DEFAULT '[]',
    enabled INTEGER NOT NULL DEFAULT 1,
    metadata_json TEXT NOT NULL DEFAULT '{}',
    PRIMARY KEY (version, internal_id),
    FOREIGN KEY (version) REFERENCES catalog_versions(version) ON DELETE CASCADE
);

CREATE INDEX IF NOT EXISTS idx_catalog_items_name ON catalog_items(canonical_name);

CREATE TABLE IF NOT EXISTS account_characters (
    account_id TEXT NOT NULL,
    item_id TEXT NOT NULL,
    display_name TEXT NOT NULL,
    rarity TEXT NOT NULL DEFAULT '',
    variant TEXT NOT NULL DEFAULT '',
    limit_break INTEGER NOT NULL DEFAULT 0,
    fingerprint TEXT NOT NULL DEFAULT '',
    payload TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    PRIMARY KEY (account_id, item_id),
    FOREIGN KEY (account_id) REFERENCES accounts(account_id) ON DELETE CASCADE
);

CREATE TABLE IF NOT EXISTS account_support_cards (
    account_id TEXT NOT NULL,
    card_id TEXT NOT NULL,
    display_name TEXT NOT NULL,
    rarity TEXT NOT NULL DEFAULT '',
    card_type TEXT NOT NULL DEFAULT '',
    level INTEGER NOT NULL DEFAULT 0,
    limit_break INTEGER NOT NULL DEFAULT 0,
    fingerprint TEXT NOT NULL DEFAULT '',
    payload TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    PRIMARY KEY (account_id, card_id),
    FOREIGN KEY (account_id) REFERENCES accounts(account_id) ON DELETE CASCADE
);

CREATE INDEX IF NOT EXISTS idx_account_support_type ON account_support_cards(account_id, card_type);

CREATE TABLE IF NOT EXISTS account_hall_of_fame (
    account_id TEXT NOT NULL,
    entry_id TEXT NOT NULL,
    display_name TEXT NOT NULL,
    variant TEXT NOT NULL DEFAULT '',
    rank TEXT NOT NULL DEFAULT '',
    rating INTEGER NOT NULL DEFAULT 0,
    scenario TEXT NOT NULL DEFAULT '',
    fingerprint TEXT NOT NULL DEFAULT '',
    payload TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    PRIMARY KEY (account_id, entry_id),
    FOREIGN KEY (account_id) REFERENCES accounts(account_id) ON DELETE CASCADE
);

CREATE TABLE IF NOT EXISTS race_definitions (
    race_id TEXT PRIMARY KEY,
    display_name TEXT NOT NULL,
    grade TEXT NOT NULL DEFAULT '',
    venue TEXT NOT NULL DEFAULT '',
    surface TEXT NOT NULL DEFAULT '',
    distance INTEGER NOT NULL DEFAULT 0,
    direction TEXT NOT NULL DEFAULT '',
    fan_count INTEGER NOT NULL DEFAULT 0,
    payload TEXT NOT NULL,
    updated_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS race_schedule_presets (
    preset_id TEXT PRIMARY KEY,
    name TEXT NOT NULL,
    game_binding_slot INTEGER,
    payload TEXT NOT NULL,
    updated_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS support_formations (
    preset_id TEXT PRIMARY KEY,
    account_id TEXT NOT NULL,
    name TEXT NOT NULL,
    payload TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    FOREIGN KEY (account_id) REFERENCES accounts(account_id) ON DELETE CASCADE
);

CREATE TABLE IF NOT EXISTS inheritance_formations (
    preset_id TEXT PRIMARY KEY,
    account_id TEXT NOT NULL,
    name TEXT NOT NULL,
    payload TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    FOREIGN KEY (account_id) REFERENCES accounts(account_id) ON DELETE CASCADE
);

CREATE TABLE IF NOT EXISTS audit_events (
    event_id INTEGER PRIMARY KEY AUTOINCREMENT,
    timestamp TEXT NOT NULL,
    kind TEXT NOT NULL,
    payload TEXT NOT NULL
);
"""


class Database:
    def __init__(self, path: str | Path) -> None:
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)

    def connect(self) -> sqlite3.Connection:
        connection = sqlite3.connect(self.path, timeout=15.0)
        connection.row_factory = sqlite3.Row
        connection.execute("PRAGMA foreign_keys = ON")
        connection.execute("PRAGMA journal_mode = WAL")
        connection.execute("PRAGMA synchronous = NORMAL")
        return connection

    @contextlib.contextmanager
    def connection(self) -> Iterator[sqlite3.Connection]:
        connection = self.connect()
        try:
            yield connection
        finally:
            connection.close()

    @contextlib.contextmanager
    def transaction(self) -> Iterator[sqlite3.Connection]:
        connection = self.connect()
        try:
            connection.execute("BEGIN IMMEDIATE")
            yield connection
            connection.commit()
        except Exception:
            connection.rollback()
            raise
        finally:
            connection.close()

    def initialize(self) -> None:
        with self.transaction() as connection:
            connection.executescript(SCHEMA_SQL)
            connection.execute(
                "INSERT OR IGNORE INTO schema_migrations(version, applied_at) VALUES (?, datetime('now'))",
                (SCHEMA_VERSION,),
            )

    def backup(self, target: str | Path) -> Path:
        target_path = Path(target)
        target_path.parent.mkdir(parents=True, exist_ok=True)
        with self.connection() as source, sqlite3.connect(target_path) as destination:
            source.backup(destination)
        return target_path

    def copy_sidecars(self, target: str | Path) -> list[Path]:
        """Copy WAL sidecars for diagnostic exports; backup() is preferred for live data."""
        target_path = Path(target)
        copied: list[Path] = []
        for suffix in ("-wal", "-shm"):
            source = Path(str(self.path) + suffix)
            if source.exists():
                destination = Path(str(target_path) + suffix)
                shutil.copy2(source, destination)
                copied.append(destination)
        return copied
