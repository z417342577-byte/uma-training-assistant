from __future__ import annotations

import json
import uuid
from datetime import datetime, timezone

from uma_assistant.domain.enums import RunStatus
from uma_assistant.domain.models import (
    AssistantSettings,
    DeviceProfile,
    MultiRoundTask,
    StaminaItemStock,
    utc_now,
)
from uma_assistant.domain.serialization import dataclass_from_dict, to_primitive

from .database import Database


def _json(value) -> str:
    return json.dumps(to_primitive(value), ensure_ascii=False, separators=(",", ":"))


def _iso(value: datetime | None = None) -> str:
    return (value or utc_now()).isoformat()


class SettingsRepository:
    def __init__(self, database: Database) -> None:
        self.database = database

    def get(self) -> AssistantSettings:
        with self.database.connection() as connection:
            row = connection.execute("SELECT payload FROM assistant_settings WHERE id = 1").fetchone()
        if row is None:
            return AssistantSettings()
        return dataclass_from_dict(AssistantSettings, json.loads(row["payload"]))

    def save(self, settings: AssistantSettings) -> None:
        with self.database.transaction() as connection:
            connection.execute(
                """
                INSERT INTO assistant_settings(id, startup_backend_id, startup_device_id, payload, updated_at)
                VALUES (1, ?, ?, ?, ?)
                ON CONFLICT(id) DO UPDATE SET
                    startup_backend_id=excluded.startup_backend_id,
                    startup_device_id=excluded.startup_device_id,
                    payload=excluded.payload,
                    updated_at=excluded.updated_at
                """,
                (settings.startup_backend_id, settings.startup_device_id, _json(settings), _iso()),
            )


class AccountRepository:
    def __init__(self, database: Database) -> None:
        self.database = database

    def create(self, display_name: str, platform_hint: str = "", notes: str = "", account_id: str | None = None) -> str:
        display_name = display_name.strip()
        if not display_name:
            raise ValueError("账号名称不能为空")
        identifier = account_id or f"acc_{uuid.uuid4().hex[:16]}"
        now = _iso()
        with self.database.transaction() as connection:
            connection.execute(
                """
                INSERT INTO accounts(account_id, display_name, platform_hint, notes, created_at, updated_at)
                VALUES (?, ?, ?, ?, ?, ?)
                """,
                (identifier, display_name, platform_hint, notes, now, now),
            )
        return identifier

    def list(self) -> list[dict]:
        with self.database.connection() as connection:
            rows = connection.execute("SELECT * FROM accounts ORDER BY display_name COLLATE NOCASE").fetchall()
        return [dict(row) for row in rows]

    def delete(self, account_id: str) -> None:
        with self.database.transaction() as connection:
            connection.execute("DELETE FROM accounts WHERE account_id = ?", (account_id,))


class DeviceProfileRepository:
    def __init__(self, database: Database) -> None:
        self.database = database

    def save(self, profile: DeviceProfile) -> None:
        now = _iso()
        with self.database.transaction() as connection:
            connection.execute(
                """
                INSERT INTO device_profiles(device_id, backend_id, display_name, payload, created_at, updated_at)
                VALUES (?, ?, ?, ?, ?, ?)
                ON CONFLICT(device_id) DO UPDATE SET
                    backend_id=excluded.backend_id, display_name=excluded.display_name,
                    payload=excluded.payload, updated_at=excluded.updated_at
                """,
                (profile.device_id, profile.backend_id, profile.display_name, _json(profile), now, now),
            )

    def get(self, device_id: str) -> DeviceProfile | None:
        with self.database.connection() as connection:
            row = connection.execute("SELECT payload FROM device_profiles WHERE device_id = ?", (device_id,)).fetchone()
        return dataclass_from_dict(DeviceProfile, json.loads(row["payload"])) if row else None

    def list(self) -> list[DeviceProfile]:
        with self.database.connection() as connection:
            rows = connection.execute("SELECT payload FROM device_profiles ORDER BY display_name").fetchall()
        return [dataclass_from_dict(DeviceProfile, json.loads(row["payload"])) for row in rows]


class TaskRepository:
    def __init__(self, database: Database) -> None:
        self.database = database

    def save(self, task: MultiRoundTask) -> None:
        task.updated_at = utc_now()
        payload = _json(task)
        now = _iso()
        with self.database.transaction() as connection:
            connection.execute(
                """
                INSERT INTO tasks(task_id, account_id, name, task_version, payload, created_at, updated_at)
                VALUES (?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(task_id) DO UPDATE SET
                    account_id=excluded.account_id, name=excluded.name,
                    task_version=excluded.task_version, payload=excluded.payload,
                    updated_at=excluded.updated_at
                """,
                (task.task_id, task.account_id, task.name, task.task_version, payload, _iso(task.created_at), now),
            )

    def get(self, task_id: str) -> MultiRoundTask | None:
        with self.database.connection() as connection:
            row = connection.execute("SELECT payload FROM tasks WHERE task_id = ?", (task_id,)).fetchone()
        return dataclass_from_dict(MultiRoundTask, json.loads(row["payload"])) if row else None

    def list(self, account_id: str | None = None) -> list[MultiRoundTask]:
        with self.database.connection() as connection:
            if account_id:
                rows = connection.execute("SELECT payload FROM tasks WHERE account_id = ? ORDER BY updated_at DESC", (account_id,)).fetchall()
            else:
                rows = connection.execute("SELECT payload FROM tasks ORDER BY updated_at DESC").fetchall()
        return [dataclass_from_dict(MultiRoundTask, json.loads(row["payload"])) for row in rows]

    def delete(self, task_id: str) -> None:
        with self.database.transaction() as connection:
            connection.execute("DELETE FROM tasks WHERE task_id = ?", (task_id,))


class StaminaInventoryRepository:
    def __init__(self, database: Database) -> None:
        self.database = database

    def upsert(self, item: StaminaItemStock) -> None:
        with self.database.transaction() as connection:
            connection.execute(
                """
                INSERT INTO stamina_items(account_id, item_id, display_name, quantity, icon_fingerprint, effect, expires_at, last_checked_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(account_id, item_id) DO UPDATE SET
                    display_name=excluded.display_name, quantity=excluded.quantity,
                    icon_fingerprint=excluded.icon_fingerprint, effect=excluded.effect,
                    expires_at=excluded.expires_at, last_checked_at=excluded.last_checked_at
                """,
                (
                    item.account_id,
                    item.item_id,
                    item.display_name,
                    item.quantity,
                    item.icon_fingerprint,
                    item.effect,
                    item.expires_at.isoformat() if item.expires_at else None,
                    _iso(item.last_checked_at),
                ),
            )

    def list(self, account_id: str) -> list[StaminaItemStock]:
        with self.database.connection() as connection:
            rows = connection.execute(
                "SELECT * FROM stamina_items WHERE account_id = ? ORDER BY display_name",
                (account_id,),
            ).fetchall()
        items: list[StaminaItemStock] = []
        for row in rows:
            expires = datetime.fromisoformat(row["expires_at"]) if row["expires_at"] else None
            items.append(
                StaminaItemStock(
                    account_id=row["account_id"],
                    item_id=row["item_id"],
                    display_name=row["display_name"],
                    quantity=row["quantity"],
                    icon_fingerprint=row["icon_fingerprint"],
                    effect=row["effect"],
                    expires_at=expires,
                    last_checked_at=datetime.fromisoformat(row["last_checked_at"]),
                )
            )
        return items


class RunRepository:
    def __init__(self, database: Database) -> None:
        self.database = database

    def create_pending(self, task: MultiRoundTask, round_number: int, payload: dict, run_id: str | None = None) -> str:
        identifier = run_id or f"run_{uuid.uuid4().hex}"
        with self.database.transaction() as connection:
            connection.execute(
                """
                INSERT INTO runs(run_id, task_id, account_id, round_number, status, payload, created_at)
                VALUES (?, ?, ?, ?, ?, ?, ?)
                """,
                (identifier, task.task_id, task.account_id, round_number, RunStatus.PENDING.value, _json(payload), _iso()),
            )
        return identifier

    def commit(self, run_id: str, result_payload: dict) -> None:
        with self.database.transaction() as connection:
            row = connection.execute("SELECT status FROM runs WHERE run_id = ?", (run_id,)).fetchone()
            if row is None:
                raise KeyError(run_id)
            if row["status"] == RunStatus.COMMITTED.value:
                return
            connection.execute(
                "UPDATE runs SET status = ?, result_payload = ?, committed_at = ? WHERE run_id = ?",
                (RunStatus.COMMITTED.value, _json(result_payload), _iso(), run_id),
            )

    def abort(self, run_id: str, reason: str) -> None:
        with self.database.transaction() as connection:
            connection.execute(
                "UPDATE runs SET status = ?, result_payload = ? WHERE run_id = ? AND status = ?",
                (RunStatus.ABORTED.value, _json({"reason": reason}), run_id, RunStatus.PENDING.value),
            )

    def get(self, run_id: str) -> dict | None:
        with self.database.connection() as connection:
            row = connection.execute("SELECT * FROM runs WHERE run_id = ?", (run_id,)).fetchone()
        if row is None:
            return None
        result = dict(row)
        result["payload"] = json.loads(result["payload"])
        result["result_payload"] = json.loads(result["result_payload"]) if result["result_payload"] else None
        return result

    def pending(self) -> list[dict]:
        with self.database.connection() as connection:
            rows = connection.execute("SELECT run_id FROM runs WHERE status = ? ORDER BY created_at", (RunStatus.PENDING.value,)).fetchall()
        return [self.get(row["run_id"]) for row in rows if row]


class StaminaUsageRepository:
    def __init__(self, database: Database) -> None:
        self.database = database

    def used_counts(self, task_id: str, round_number: int) -> tuple[int, int]:
        with self.database.connection() as connection:
            round_row = connection.execute(
                "SELECT COALESCE(SUM(quantity), 0) AS total FROM stamina_usage WHERE task_id = ? AND round_number = ? AND status = 'verified'",
                (task_id, round_number),
            ).fetchone()
            batch_row = connection.execute(
                "SELECT COALESCE(SUM(quantity), 0) AS total FROM stamina_usage WHERE task_id = ? AND status = 'verified'",
                (task_id,),
            ).fetchone()
        return int(round_row["total"]), int(batch_row["total"])

    def begin(self, run_id: str, task: MultiRoundTask, round_number: int, item_id: str, quantity: int, stamina_before: int | None) -> int:
        with self.database.transaction() as connection:
            cursor = connection.execute(
                """
                INSERT INTO stamina_usage(run_id, task_id, account_id, round_number, item_id, quantity, stamina_before, status, created_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, 'pending', ?)
                """,
                (run_id, task.task_id, task.account_id, round_number, item_id, quantity, stamina_before, _iso()),
            )
            return int(cursor.lastrowid)

    def verify(self, usage_id: int, *, stamina_after: int, quantity_after: int) -> None:
        with self.database.transaction() as connection:
            row = connection.execute("SELECT * FROM stamina_usage WHERE usage_id = ?", (usage_id,)).fetchone()
            if row is None:
                raise KeyError(usage_id)
            if row["status"] == "verified":
                return
            current = connection.execute(
                "SELECT quantity FROM stamina_items WHERE account_id = ? AND item_id = ?",
                (row["account_id"], row["item_id"]),
            ).fetchone()
            if current is None or int(current["quantity"]) < row["quantity"]:
                raise ValueError("道具库存不足，无法完成验证")
            expected_after = int(current["quantity"]) - int(row["quantity"])
            if quantity_after != expected_after:
                raise ValueError("验证后的库存数量与实际消耗不一致")
            connection.execute(
                "UPDATE stamina_items SET quantity = ?, last_checked_at = ? WHERE account_id = ? AND item_id = ?",
                (quantity_after, _iso(), row["account_id"], row["item_id"]),
            )
            connection.execute(
                "UPDATE stamina_usage SET stamina_after = ?, status = 'verified', verified_at = ? WHERE usage_id = ?",
                (stamina_after, _iso(), usage_id),
            )

    def fail(self, usage_id: int, reason: str) -> None:
        with self.database.transaction() as connection:
            connection.execute(
                "UPDATE stamina_usage SET status = 'failed', reason = ?, verified_at = ? WHERE usage_id = ? AND status = 'pending'",
                (reason, _iso(), usage_id),
            )

    def pending(self, run_id: str | None = None) -> list[dict]:
        sql = "SELECT * FROM stamina_usage WHERE status = 'pending'"
        parameters: tuple = ()
        if run_id:
            sql += " AND run_id = ?"
            parameters = (run_id,)
        sql += " ORDER BY created_at"
        with self.database.connection() as connection:
            rows = connection.execute(sql, parameters).fetchall()
        return [dict(row) for row in rows]
