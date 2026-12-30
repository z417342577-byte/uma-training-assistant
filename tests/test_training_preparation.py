from __future__ import annotations

import unittest

from uma_assistant.domain.models import MultiRoundTask
from uma_assistant.workflows.training_preparation import (
    PreparationAction,
    build_training_preparation_plan,
    executable_training_preparation_steps,
)


class TrainingPreparationPlanTests(unittest.TestCase):
    def test_manual_flags_skip_inheritance_and_support_configuration(self) -> None:
        task = MultiRoundTask(
            task_id="task_manual_preparation",
            name="手动准备",
            inheritance_loadout_id="",
            support_loadout_id="",
            game_inheritance_preset_ready=True,
            game_support_preset_ready=True,
        )
        plan = build_training_preparation_plan(task)
        self.assertEqual([step.step_id for step in plan], ["inheritance", "support_cards"])
        self.assertTrue(all(step.action is PreparationAction.SKIP_MANUAL_COMPLETE for step in plan))
        self.assertTrue(all(step.reason == "manual_preset_ready" for step in plan))
        self.assertEqual(executable_training_preparation_steps(task), [])

    def test_unchecked_step_remains_in_automated_preparation(self) -> None:
        task = MultiRoundTask(
            task_id="task_mixed_preparation",
            name="混合准备",
            inheritance_loadout_id="inherit_preset",
            support_loadout_id="support_preset",
            game_inheritance_preset_ready=True,
            game_support_preset_ready=False,
        )
        plan = {step.step_id: step for step in build_training_preparation_plan(task)}
        self.assertEqual(plan["inheritance"].action, PreparationAction.SKIP_MANUAL_COMPLETE)
        self.assertEqual(plan["support_cards"].action, PreparationAction.CONFIGURE)
        self.assertEqual(plan["support_cards"].preset_id, "support_preset")
        executable = executable_training_preparation_steps(task)
        self.assertEqual([step.step_id for step in executable], ["support_cards"])


if __name__ == "__main__":
    unittest.main()
