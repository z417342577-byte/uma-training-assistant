from __future__ import annotations

import shutil
import threading
import time
import unittest
import uuid
from pathlib import Path
from unittest.mock import patch

from uma_assistant.domain.models import MultiRoundTask
from uma_assistant.runtime.control import ExecutionControl, RunStopped
from uma_assistant.runtime.paths import AppPaths
from uma_assistant.service import AppService, PreflightResult


class ExecutionControlTests(unittest.TestCase):
    def test_pause_blocks_checkpoint_and_resume_continues(self) -> None:
        control = ExecutionControl("task:demo")
        control.request_pause()
        progressed = threading.Event()

        def worker():
            control.checkpoint("before-click")
            progressed.set()

        thread = threading.Thread(target=worker)
        thread.start()
        time.sleep(0.15)
        self.assertFalse(progressed.is_set())
        self.assertEqual(control.snapshot().state, "paused")
        control.request_resume()
        thread.join(timeout=2)
        self.assertTrue(progressed.is_set())
        self.assertEqual(control.snapshot().state, "running")

    def test_stop_wakes_paused_checkpoint_and_raises(self) -> None:
        control = ExecutionControl("scan:support_cards")
        control.request_pause()
        error: list[BaseException] = []

        def worker():
            try:
                control.checkpoint("before-click")
            except BaseException as exc:
                error.append(exc)

        thread = threading.Thread(target=worker)
        thread.start()
        time.sleep(0.1)
        control.request_stop("user stop")
        thread.join(timeout=2)
        self.assertEqual(len(error), 1)
        self.assertIsInstance(error[0], RunStopped)
        self.assertEqual(control.snapshot().state, "stopping")


class UnifiedOperationControlTests(unittest.TestCase):
    def setUp(self) -> None:
        self.root = Path.cwd() / ".tmp_tests" / uuid.uuid4().hex
        self.root.mkdir(parents=True)
        self.service = AppService(AppPaths(self.root), bundled_catalog_path=self.root / "missing.json")

    def tearDown(self) -> None:
        shutil.rmtree(self.root, ignore_errors=True)

    def test_scan_controls_use_unified_runtime_operation(self) -> None:
        control = self.service.begin_scan_control("support_cards")
        snapshot = self.service.current_operation_snapshot()
        self.assertEqual(snapshot["kind"], "scan")
        self.assertEqual(snapshot["state"], "running")
        self.assertEqual(self.service.pause_current_operation()["state"], "paused")
        self.assertEqual(self.service.resume_current_operation()["state"], "running")
        self.assertEqual(self.service.stop_current_operation()["state"], "stopping")
        self.service._finish_scan_control(control, "stopped", "user stop")
        self.assertEqual(self.service.current_operation_snapshot()["state"], "stopped")

    def test_training_task_controls_use_same_unified_operation(self) -> None:
        task = MultiRoundTask(task_id="task_demo", name="育成任务")
        self.service.save_task(task)
        with patch.object(self.service, "preflight", return_value=PreflightResult(True)):
            self.assertTrue(self.service.start_task(task.task_id).ok)
        snapshot = self.service.current_operation_snapshot()
        self.assertEqual(snapshot["kind"], "task")
        self.assertEqual(snapshot["state"], "running")
        self.assertEqual(self.service.pause_current_operation()["state"], "paused")
        self.assertEqual(self.service.resume_current_operation()["state"], "running")
        stopped = self.service.stop_current_operation()
        self.assertEqual(stopped["state"], "stopped")
        self.assertIsNone(self.service.active_task())


if __name__ == "__main__":
    unittest.main()
