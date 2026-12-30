from __future__ import annotations

import unittest
from types import SimpleNamespace

from uma_assistant.domain.models import TrainerAbilityAutoPreset, TrainerAbilityRule
from uma_assistant.workflows.trainer_ability import TrainerAbilitySnapshot, TrainerAbilityWorkflow


TOP_ABILITIES = {
    0: "study_helper",
    1: "mental_guard",
    2: "recovery_spirit",
    3: "compatibility_bonus",
}
LOWER_ABILITIES = {
    0: "unique_factor_activation",
    1: "general_factor_lottery",
    2: "acquired_factor_boost",
    3: "race_retry_increase",
}


class FakeBackend:
    def __init__(self) -> None:
        self.scrolls = []

    def scroll(self, point, direction, amount=1):
        self.scrolls.append((point.x, point.y, direction, amount))


class FakeClickExecutor:
    def __init__(self) -> None:
        self.clicks = []

    def click(self, point, *, action_id, label, expected_page):
        self.clicks.append((action_id, round(point.x, 4), round(point.y, 4)))


class SequenceObserver:
    def __init__(self, snapshots):
        self.snapshots = list(snapshots)

    def __call__(self):
        if not self.snapshots:
            raise AssertionError("observer called more times than expected")
        return self.snapshots.pop(0)


def _preset(*ability_ids: str, duration: int = 60, policy: str = "pause"):
    points = {
        "study_helper": 8,
        "mental_guard": 2,
        "recovery_spirit": 2,
        "compatibility_bonus": 2,
        "unique_factor_activation": 3,
        "general_factor_lottery": 4,
        "acquired_factor_boost": 4,
        "race_retry_increase": 1,
    }
    rules = [TrainerAbilityRule(ability_id, ability_id, points[ability_id], 12) for ability_id in ability_ids]
    return TrainerAbilityAutoPreset(
        preset_id="preset",
        account_id="account",
        name="组合",
        enabled=True,
        selected_abilities=rules,
        duration_minutes=duration,
        required_total_points=sum(item.required_points for item in rules),
        insufficient_points_policy=policy,
    )


class TrainerAbilityWorkflowTests(unittest.TestCase):
    def test_configures_abilities_duration_and_verifies_final_confirm(self) -> None:
        desired = (
            "compatibility_bonus",
            "general_factor_lottery",
            "acquired_factor_boost",
            "race_retry_increase",
        )
        snapshots = [
            TrainerAbilitySnapshot(page="final_confirm", auto_setting_on=False),
            TrainerAbilitySnapshot(
                page="auto_settings",
                ability_slots=TOP_ABILITIES,
                visible_ability_ids=set(TOP_ABILITIES.values()),
                checked_ability_ids={"compatibility_bonus"},
                duration_minutes=60,
                end_time_valid=True,
            ),
            TrainerAbilitySnapshot(
                page="auto_settings",
                ability_slots=LOWER_ABILITIES,
                visible_ability_ids=set(LOWER_ABILITIES.values()),
                checked_ability_ids=set(),
                duration_minutes=60,
                end_time_valid=True,
            ),
            TrainerAbilitySnapshot(
                page="auto_settings",
                ability_slots=LOWER_ABILITIES,
                visible_ability_ids=set(LOWER_ABILITIES.values()),
                checked_ability_ids={"general_factor_lottery", "acquired_factor_boost", "race_retry_increase"},
                duration_minutes=60,
                end_time_valid=True,
            ),
            TrainerAbilitySnapshot(
                page="auto_settings",
                ability_slots=LOWER_ABILITIES,
                visible_ability_ids=set(LOWER_ABILITIES.values()),
                duration_minutes=90,
                end_time_valid=True,
            ),
            TrainerAbilitySnapshot(page="final_confirm", auto_setting_on=True, displayed_total_points=11),
        ]
        backend = FakeBackend()
        clicks = FakeClickExecutor()
        workflow = TrainerAbilityWorkflow(
            backend,
            clicks,
            SequenceObserver(snapshots),
            _preset(*desired, duration=90),
            settle_seconds=0,
            sleep=lambda _seconds: None,
        )
        result = workflow.prepare(click_start=True)
        self.assertEqual(result.status, "ready")
        self.assertTrue(result.auto_setting_on)
        self.assertEqual(result.displayed_total_points, 11)
        self.assertEqual(result.duration_minutes, 90)
        self.assertTrue(result.end_time_valid)
        self.assertTrue(result.clicked_start)
        self.assertEqual(
            [item[0] for item in clicks.clicks],
            [
                "trainer_ability.final.auto_setting_button",
                "trainer_ability.auto.checkbox.1",
                "trainer_ability.auto.checkbox.2",
                "trainer_ability.auto.checkbox.3",
                "trainer_ability.auto.plus_10",
                "trainer_ability.auto.plus_10",
                "trainer_ability.auto.plus_10",
                "trainer_ability.auto.ok",
                "trainer_ability.final.start",
            ],
        )
        self.assertEqual(backend.scrolls, [(0.28, 0.48, "down", 3)])

    def test_insufficient_points_policy_can_pause_before_start(self) -> None:
        snapshots = [
            TrainerAbilitySnapshot(page="final_confirm", auto_setting_on=False),
            TrainerAbilitySnapshot(
                page="auto_settings",
                ability_slots=TOP_ABILITIES,
                visible_ability_ids=set(TOP_ABILITIES.values()),
                checked_ability_ids={"compatibility_bonus"},
                duration_minutes=60,
                end_time_valid=True,
            ),
            TrainerAbilitySnapshot(
                page="auto_settings",
                ability_slots=LOWER_ABILITIES,
                visible_ability_ids=set(LOWER_ABILITIES.values()),
                duration_minutes=60,
                end_time_valid=True,
            ),
            TrainerAbilitySnapshot(
                page="auto_settings",
                ability_slots=LOWER_ABILITIES,
                visible_ability_ids=set(LOWER_ABILITIES.values()),
                duration_minutes=60,
                end_time_valid=True,
            ),
            TrainerAbilitySnapshot(page="final_confirm", auto_setting_on=False),
        ]
        clicks = FakeClickExecutor()
        workflow = TrainerAbilityWorkflow(
            FakeBackend(),
            clicks,
            SequenceObserver(snapshots),
            _preset("compatibility_bonus", policy="pause"),
            settle_seconds=0,
            sleep=lambda _seconds: None,
        )
        result = workflow.prepare(click_start=True)
        self.assertEqual(result.status, "paused")
        self.assertEqual(result.reason, "insufficient_points_auto_disabled")
        self.assertFalse(result.clicked_start)
        self.assertNotIn("trainer_ability.final.start", [item[0] for item in clicks.clicks])

    def test_insufficient_points_policy_can_disable_auto_and_continue(self) -> None:
        snapshots = [
            TrainerAbilitySnapshot(page="final_confirm", auto_setting_on=False),
            TrainerAbilitySnapshot(
                page="auto_settings",
                ability_slots=TOP_ABILITIES,
                visible_ability_ids=set(TOP_ABILITIES.values()),
                checked_ability_ids={"compatibility_bonus"},
                duration_minutes=60,
                end_time_valid=True,
            ),
            TrainerAbilitySnapshot(
                page="auto_settings",
                ability_slots=LOWER_ABILITIES,
                visible_ability_ids=set(LOWER_ABILITIES.values()),
                duration_minutes=60,
                end_time_valid=True,
            ),
            TrainerAbilitySnapshot(
                page="auto_settings",
                ability_slots=LOWER_ABILITIES,
                visible_ability_ids=set(LOWER_ABILITIES.values()),
                duration_minutes=60,
                end_time_valid=True,
            ),
            TrainerAbilitySnapshot(page="final_confirm", auto_setting_on=False),
        ]
        clicks = FakeClickExecutor()
        workflow = TrainerAbilityWorkflow(
            FakeBackend(),
            clicks,
            SequenceObserver(snapshots),
            _preset("compatibility_bonus", policy="disable_auto"),
            settle_seconds=0,
            sleep=lambda _seconds: None,
        )
        result = workflow.prepare(click_start=True)
        self.assertEqual(result.status, "ready_without_auto")
        self.assertEqual(result.reason, "insufficient_points_auto_disabled")
        self.assertTrue(result.clicked_start)
        self.assertEqual(clicks.clicks[-1][0], "trainer_ability.final.start")


if __name__ == "__main__":
    unittest.main()
