from __future__ import annotations

import unittest
from datetime import datetime, timedelta, timezone

from uma_assistant.domain.enums import FactorType, NoItemPolicy, StaminaTriggerMode
from uma_assistant.domain.models import StaminaItemRule, StaminaItemStock, StaminaRecoveryPreset
from uma_assistant.engines.factors import (
    FactorCandidate,
    FactorTarget,
    FactorValue,
    StarRequirement,
    evaluate_factor_candidates,
    select_best_factor_candidate,
)
from uma_assistant.engines.schedule import RaceEntry, ScheduleSlot, build_schedule_plan
from uma_assistant.engines.skills import SkillOffer, SkillRule, plan_ending_stage, plan_retry_purchases
from uma_assistant.engines.stamina import DecisionAction, decide_stamina_recovery, verify_stamina_use


class SkillEngineTests(unittest.TestCase):
    def test_retry_prefers_hint_level_five_then_user_order(self) -> None:
        offers = [
            SkillOffer("lv4_high", "Lv4 High", hint_level=4, price=100),
            SkillOffer("lv5_low", "Lv5 Low", hint_level=5, price=140),
            SkillOffer("lv5_high", "Lv5 High", hint_level=5, price=120),
            SkillOffer("owned", "Owned", hint_level=5, price=10, owned=True),
        ]
        plan = plan_retry_purchases(offers, ["lv5_high", "lv5_low", "lv4_high", "owned"], 260)
        self.assertEqual([item.skill_id for item in plan.selected], ["lv5_high", "lv5_low"])
        self.assertEqual(plan.remaining_points, 0)
        self.assertEqual(plan.skipped_reason["owned"], "already_owned")
        self.assertEqual(plan.skipped_reason["lv4_high"], "insufficient_points")

    def test_ending_stage_reserves_points_for_priority_targets_before_upgrade(self) -> None:
        offers = [
            SkillOffer("base", "Base", 1, 0, owned=True),
            SkillOffer("upgrade", "Upgrade", 1, 100),
            SkillOffer("new_skill", "New", 1, 80),
        ]
        rules = [
            SkillRule("new_skill", priority=1, stage_level=2, kind="purchase"),
            SkillRule("upgrade", priority=2, stage_level=2, kind="upgrade", upgrade_from_id="base"),
        ]
        plan = plan_ending_stage(offers, rules, 130, stage_level=2)
        self.assertEqual([item.skill_id for item in plan.selected], ["new_skill"])
        self.assertEqual(plan.remaining_points, 50)
        self.assertEqual(plan.skipped_reason["upgrade"], "reserved_or_insufficient_points")

    def test_ending_upgrade_uses_surplus_after_reserve(self) -> None:
        offers = [
            SkillOffer("base", "Base", 1, 0, owned=True),
            SkillOffer("upgrade", "Upgrade", 1, 60),
        ]
        rules = [SkillRule("upgrade", priority=1, stage_level=2, kind="upgrade", upgrade_from_id="base")]
        plan = plan_ending_stage(offers, rules, 100, stage_level=2, higher_priority_reserve=30)
        self.assertEqual([item.skill_id for item in plan.selected], ["upgrade"])
        self.assertEqual(plan.remaining_points, 40)
        self.assertEqual(plan.reserved_points, 30)


class FactorEngineTests(unittest.TestCase):
    def test_parent_factor_never_satisfies_target(self) -> None:
        candidate = FactorCandidate(
            "candidate",
            factors=[],
            parent_factors=[FactorValue("speed_spark", "Speed Spark", FactorType.WHITE, level=4, source="parent")],
        )
        target = FactorTarget("speed_spark", "Speed Spark", priority=1, min_count=1, min_level=3)
        evaluation = evaluate_factor_candidates([candidate], [target])[0]
        self.assertFalse(evaluation.meets_target)
        self.assertIn("white:speed_spark", evaluation.misses)

    def test_best_candidate_respects_hard_star_requirements(self) -> None:
        candidates = [
            FactorCandidate(
                "high_white_bad_stars",
                factors=[
                    FactorValue("speed_spark", "Speed Spark", FactorType.WHITE, level=4),
                    FactorValue("pink_a", "Pink A", FactorType.PINK, stars=1),
                ],
            ),
            FactorCandidate(
                "balanced",
                factors=[
                    FactorValue("speed_spark", "Speed Spark", FactorType.WHITE, level=3),
                    FactorValue("pink_a", "Pink A", FactorType.PINK, stars=3),
                    FactorValue("green_a", "Green A", FactorType.GREEN, stars=2),
                ],
            ),
        ]
        targets = [FactorTarget("speed_spark", "Speed Spark", priority=1, min_level=3)]
        stars = [StarRequirement(FactorType.PINK, 3), StarRequirement(FactorType.GREEN, 2)]
        best, meets = select_best_factor_candidate(candidates, targets, star_requirements=stars)
        self.assertIsNotNone(best)
        self.assertEqual(best.candidate_id, "balanced")
        self.assertTrue(meets)

    def test_no_eligible_candidate_returns_none_and_false(self) -> None:
        candidates = [FactorCandidate("c", [FactorValue("pink", "Pink", FactorType.PINK, stars=1)])]
        best, meets = select_best_factor_candidate(
            candidates,
            [],
            star_requirements=[StarRequirement(FactorType.PINK, 3)],
        )
        self.assertIsNone(best)
        self.assertFalse(meets)


class ScheduleEngineTests(unittest.TestCase):
    def test_mandatory_target_is_preserved(self) -> None:
        slot = ScheduleSlot(1, 6, "first")
        plan = build_schedule_plan(
            preset_entries=[RaceEntry(slot, "extra", mandatory=False)],
            existing_entries=[],
            mandatory_entries=[RaceEntry(slot, "target", mandatory=True)],
            known_race_ids={"target", "extra"},
        )
        self.assertEqual([(a.action, a.race_id) for a in plan.actions], [("set", "target")])
        self.assertEqual(len(plan.protected_conflicts), 1)
        self.assertEqual(plan.protected_conflicts[0].race_id, "extra")

    def test_unavailable_extra_race_is_skipped_without_stopping(self) -> None:
        slot = ScheduleSlot(1, 7, "second")
        plan = build_schedule_plan(
            preset_entries=[RaceEntry(slot, "blocked")],
            existing_entries=[],
            mandatory_entries=[],
            known_race_ids={"blocked"},
            unavailable_race_ids={"blocked"},
        )
        self.assertEqual(len(plan.skipped_conflicts), 1)
        self.assertEqual(plan.skipped_conflicts[0].reason, "unavailable_or_conflict")
        self.assertEqual(plan.actions, [])

    def test_extra_existing_race_is_removed(self) -> None:
        slot = ScheduleSlot(2, 3, "first")
        plan = build_schedule_plan(
            preset_entries=[],
            existing_entries=[RaceEntry(slot, "old")],
            mandatory_entries=[],
            known_race_ids={"old"},
        )
        self.assertEqual([(a.action, a.race_id) for a in plan.actions], [("remove", None)])


class StaminaEngineTests(unittest.TestCase):
    def test_shortage_uses_highest_priority_authorized_item(self) -> None:
        now = datetime(2026, 12, 29, tzinfo=timezone.utc)
        preset = StaminaRecoveryPreset(
            enabled=True,
            items=[
                StaminaItemRule("small", "Small", priority=20),
                StaminaItemRule("large", "Large", priority=1),
            ],
            per_round_limit=2,
            per_batch_limit=3,
        )
        stock = [
            StaminaItemStock("a", "small", "Small", 5),
            StaminaItemStock("a", "large", "Large", 2),
        ]
        decision = decide_stamina_recovery(
            preset, stock, current_stamina=10, shortage_detected=True, round_used=0, batch_used=0, now=now
        )
        self.assertEqual(decision.action, DecisionAction.USE_ITEM)
        self.assertEqual(decision.item_id, "large")
        self.assertEqual(decision.quantity, 1)

    def test_minimum_stock_and_expiry_are_respected(self) -> None:
        now = datetime(2026, 12, 29, tzinfo=timezone.utc)
        preset = StaminaRecoveryPreset(
            enabled=True,
            items=[
                StaminaItemRule("expired", "Expired", priority=1),
                StaminaItemRule("reserved", "Reserved", priority=2),
                StaminaItemRule("usable", "Usable", priority=3),
            ],
            minimum_stock_keep=2,
            no_item_policy=NoItemPolicy.STOP_BATCH,
        )
        stock = [
            StaminaItemStock("a", "expired", "Expired", 5, expires_at=now - timedelta(days=1)),
            StaminaItemStock("a", "reserved", "Reserved", 2),
            StaminaItemStock("a", "usable", "Usable", 3),
        ]
        decision = decide_stamina_recovery(
            preset, stock, current_stamina=0, shortage_detected=True, round_used=0, batch_used=0, now=now
        )
        self.assertEqual(decision.item_id, "usable")

    def test_no_item_policy_stops_batch(self) -> None:
        preset = StaminaRecoveryPreset(enabled=True, items=[], no_item_policy=NoItemPolicy.STOP_BATCH)
        decision = decide_stamina_recovery(
            preset, [], current_stamina=0, shortage_detected=True, round_used=0, batch_used=0
        )
        self.assertEqual(decision.action, DecisionAction.STOP_BATCH)
        self.assertEqual(decision.reason, "no_authorized_item")

    def test_threshold_requires_explicit_auto_stop_permission(self) -> None:
        preset = StaminaRecoveryPreset(
            enabled=True,
            trigger_mode=StaminaTriggerMode.THRESHOLD,
            stamina_threshold=30,
            items=[StaminaItemRule("large", "Large")],
            allow_temporarily_stop_auto=False,
        )
        stock = [StaminaItemStock("a", "large", "Large", 2)]
        decision = decide_stamina_recovery(
            preset, stock, current_stamina=20, shortage_detected=False, round_used=0, batch_used=0
        )
        self.assertEqual(decision.action, DecisionAction.PAUSE)
        self.assertEqual(decision.reason, "threshold_requires_auto_stop_permission")

    def test_verification_requires_increased_stamina_and_decreased_inventory(self) -> None:
        ok, errors = verify_stamina_use(
            stamina_before=20, stamina_after=70, item_quantity_before=3, item_quantity_after=2
        )
        self.assertTrue(ok)
        self.assertEqual(errors, [])
        ok, errors = verify_stamina_use(
            stamina_before=20, stamina_after=20, item_quantity_before=3, item_quantity_after=3
        )
        self.assertFalse(ok)
        self.assertIn("stamina_not_increased", errors)
        self.assertIn("item_quantity_mismatch", errors)


if __name__ == "__main__":
    unittest.main()
