from __future__ import annotations

import shutil
import unittest
import uuid
from pathlib import Path

from uma_assistant.devices.base import BackendUnavailableError, NormalizedPoint
from uma_assistant.devices.registry import build_default_registry
from uma_assistant.domain.enums import BackendStatus, SelectionMode, SupervisorState
from uma_assistant.domain.models import ExecutionTarget, MultiRoundTask
from uma_assistant.runtime.upgrade import RuntimeManager, RuntimeUpgradeError
from uma_assistant.workflows.rounds import NextAction, RoundOutcome, decide_next_action
from uma_assistant.workflows.state_machine import InvalidTransitionError, WorkflowStateMachine


class DeviceRegistryTests(unittest.TestCase):
    def test_registry_contains_available_steam_and_reserved_future_backends(self) -> None:
        registry = build_default_registry()
        descriptors = {item.backend_id: item for item in registry.descriptors()}
        self.assertEqual(descriptors["steam_pc"].backend_status, BackendStatus.AVAILABLE)
        self.assertEqual(descriptors["dmm_pc"].backend_status, BackendStatus.RESERVED)
        self.assertEqual(descriptors["mumu_emulator"].backend_status, BackendStatus.RESERVED)
        self.assertIn("android_scrcpy", descriptors)

    def test_reserved_backend_has_no_fake_devices(self) -> None:
        backend = build_default_registry().get("dmm_pc")
        self.assertEqual(backend.list_devices(), [])
        with self.assertRaises(BackendUnavailableError):
            backend.connect("fake")

    def test_normalized_point_is_clamped(self) -> None:
        self.assertEqual(NormalizedPoint(-1, 2).clamped(), NormalizedPoint(0.0, 1.0))


class RuntimeUpgradeTests(unittest.TestCase):
    def setUp(self) -> None:
        self.temp_path = Path.cwd() / ".tmp_tests" / uuid.uuid4().hex
        self.temp_path.mkdir(parents=True)
        self.manager = RuntimeManager(self.temp_path / "runtime")

    def tearDown(self) -> None:
        shutil.rmtree(self.temp_path, ignore_errors=True)

    def _stage(self, name: str) -> Path:
        stage = self.manager.create_staging(name)
        (stage / "ready.txt").write_text(name, encoding="utf-8")
        return stage

    def test_install_switches_pointer_only_after_self_test(self) -> None:
        calls: list[str] = []
        stage = self._stage("v1")
        current = self.manager.install(
            "1.0.0",
            stage,
            stop_processes=lambda: calls.append("stop"),
            wait_until_released=lambda: calls.append("wait") or True,
            self_test=lambda path: calls.append(f"test:{path.name}") or True,
        )
        self.assertEqual(current["version"], "1.0.0")
        self.assertEqual(calls, ["stop", "wait", "test:1.0.0"])
        self.assertEqual(self.manager.current()["directory"], "1.0.0")

    def test_failed_self_test_preserves_old_runtime(self) -> None:
        first = self._stage("v1")
        self.manager.install("1.0.0", first, stop_processes=lambda: None, wait_until_released=lambda: True, self_test=lambda _p: True)
        second = self._stage("v2")
        with self.assertRaises(RuntimeUpgradeError):
            self.manager.install("2.0.0", second, stop_processes=lambda: None, wait_until_released=lambda: True, self_test=lambda _p: False)
        self.assertEqual(self.manager.current()["version"], "1.0.0")
        self.assertFalse((self.manager.root / "2.0.0").exists())
        self.assertTrue((self.manager.root / "failed-2.0.0").exists())

    def test_wait_failure_does_not_move_staging(self) -> None:
        stage = self._stage("locked")
        with self.assertRaises(RuntimeUpgradeError):
            self.manager.install("2.0.0", stage, stop_processes=lambda: None, wait_until_released=lambda: False, self_test=lambda _p: True)
        self.assertTrue(stage.exists())
        self.assertFalse((self.manager.root / "2.0.0").exists())

    def test_recover_rolls_back_interrupted_switch(self) -> None:
        stage = self._stage("v1")
        self.manager.install("1.0.0", stage, stop_processes=lambda: None, wait_until_released=lambda: True, self_test=lambda _p: True)
        partial = self.manager.version_dir("2.0.0")
        partial.mkdir()
        self.manager.pending_file.write_text('{"directory":"2.0.0","staging":"staging-x"}', encoding="utf-8")
        self.assertEqual(self.manager.recover(), "rolled_back")
        self.assertEqual(self.manager.current()["version"], "1.0.0")
        self.assertFalse(partial.exists())


class WorkflowTests(unittest.TestCase):
    def _task(self, max_rounds: int = 3, max_alarm: int = 5) -> MultiRoundTask:
        return MultiRoundTask(task_id="t", name="t", account_id="a", max_rounds=max_rounds, max_alarm_per_run=max_alarm)

    def test_target_met_and_saved_stops_successfully(self) -> None:
        action, reason = decide_next_action(self._task(), RoundOutcome(1, True, True, alarms_used=2))
        self.assertEqual(action, NextAction.GO_HOME_SUCCESS)
        self.assertEqual(reason, "target_met_and_saved")

    def test_unmet_target_starts_next_round_until_max(self) -> None:
        action, _ = decide_next_action(self._task(max_rounds=3), RoundOutcome(1, False, True))
        self.assertEqual(action, NextAction.RUN_AGAIN)
        action, reason = decide_next_action(self._task(max_rounds=3), RoundOutcome(3, False, True))
        self.assertEqual(action, NextAction.GO_HOME_STOP)
        self.assertEqual(reason, "max_rounds_reached")

    def test_unsaved_result_pauses(self) -> None:
        action, _ = decide_next_action(self._task(), RoundOutcome(1, True, False))
        self.assertEqual(action, NextAction.PAUSE)

    def test_state_machine_rejects_invalid_transition(self) -> None:
        machine = WorkflowStateMachine()
        machine.transition(SupervisorState.PRECHECK, "start")
        machine.transition(SupervisorState.OBSERVING, "preflight ok")
        machine.transition(SupervisorState.COMPLETED, "done")
        with self.assertRaises(InvalidTransitionError):
            machine.transition(SupervisorState.OBSERVING, "invalid")


if __name__ == "__main__":
    unittest.main()
