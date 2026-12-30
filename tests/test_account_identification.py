from __future__ import annotations

import shutil
import sqlite3
import unittest
import uuid
from pathlib import Path

from uma_assistant.data.database import Database
from uma_assistant.domain.models import MultiRoundTask
from uma_assistant.runtime.paths import AppPaths
from uma_assistant.service import AppService


class AccountIdentificationTests(unittest.TestCase):
    def setUp(self) -> None:
        self.root = Path.cwd() / ".tmp_tests" / uuid.uuid4().hex
        self.root.mkdir(parents=True)
        self.service = AppService(AppPaths(self.root), bundled_catalog_path=self.root / "missing.json")

    def tearDown(self) -> None:
        shutil.rmtree(self.root, ignore_errors=True)

    def test_task_can_be_saved_without_account_and_bound_after_identification(self) -> None:
        task = MultiRoundTask(task_id="task_unbound", name="育成任务", account_id=None)
        self.service.save_task(task)
        loaded = self.service.tasks.get("task_unbound")
        self.assertIsNone(loaded.account_id)
        result, bound = self.service.identify_and_bind_task("task_unbound", "123 456 789", "测试训练员")
        self.assertEqual(result.status, "created")
        self.assertEqual(result.trainer_id, "123456789")
        self.assertEqual(bound.account_id, result.account_id)
        account = self.service.accounts.find_by_trainer_id("123456789")
        self.assertEqual(account["trainer_name"], "测试训练员")

    def test_account_can_be_registered_without_any_task(self) -> None:
        self.assertIsNone(self.service.active_task())
        result = self.service.identify_and_register_account("987654321", "独立账号")
        self.assertEqual(result.status, "created")
        current = self.service.current_account()
        self.assertEqual(current["account_id"], result.account_id)
        self.assertEqual(current["trainer_id"], "987654321")

    def test_same_trainer_id_and_nickname_matches_existing_account(self) -> None:
        first = self.service.identify_account("123456789", "测试训练员")
        second = self.service.identify_account("123 456 789", "测试训练员")
        self.assertEqual(first.status, "created")
        self.assertEqual(second.status, "matched")
        self.assertEqual(first.account_id, second.account_id)
        self.assertEqual(len(self.service.accounts.list()), 1)

    def test_existing_trainer_id_with_different_nickname_requires_confirmation(self) -> None:
        first = self.service.identify_account("123456789", "旧昵称")
        mismatch = self.service.identify_account("123456789", "新昵称")
        self.assertEqual(first.status, "created")
        self.assertEqual(mismatch.status, "confirmation_required")
        self.assertTrue(mismatch.requires_confirmation)
        confirmed = self.service.identify_account("123456789", "新昵称", confirm_mismatch=True)
        self.assertEqual(confirmed.status, "matched")
        self.assertEqual(self.service.accounts.find_by_trainer_id("123456789")["trainer_name"], "新昵称")

    def test_old_database_is_migrated_for_nullable_task_account_and_trainer_columns(self) -> None:
        legacy_path = self.root / "legacy.sqlite3"
        connection = sqlite3.connect(legacy_path)
        connection.executescript(
            """
            CREATE TABLE accounts (
                account_id TEXT PRIMARY KEY, display_name TEXT NOT NULL UNIQUE,
                platform_hint TEXT NOT NULL DEFAULT '', notes TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL, updated_at TEXT NOT NULL
            );
            CREATE TABLE tasks (
                task_id TEXT PRIMARY KEY, account_id TEXT NOT NULL, name TEXT NOT NULL,
                task_version INTEGER NOT NULL, payload TEXT NOT NULL,
                created_at TEXT NOT NULL, updated_at TEXT NOT NULL,
                FOREIGN KEY (account_id) REFERENCES accounts(account_id) ON DELETE CASCADE
            );
            INSERT INTO accounts VALUES ('acc','Old','', '', 'now', 'now');
            INSERT INTO tasks VALUES ('t','acc','Old task',1,'{}','now','now');
            """
        )
        connection.commit()
        connection.close()
        database = Database(legacy_path)
        database.initialize()
        with database.connection() as migrated:
            account_columns = {row["name"] for row in migrated.execute("PRAGMA table_info(accounts)").fetchall()}
            task_column = next(row for row in migrated.execute("PRAGMA table_info(tasks)").fetchall() if row["name"] == "account_id")
            task_count = migrated.execute("SELECT COUNT(*) FROM tasks").fetchone()[0]
        self.assertIn("trainer_id", account_columns)
        self.assertIn("trainer_name", account_columns)
        self.assertEqual(int(task_column["notnull"]), 0)
        self.assertEqual(task_count, 1)


if __name__ == "__main__":
    unittest.main()
