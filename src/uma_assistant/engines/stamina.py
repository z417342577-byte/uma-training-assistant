from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timezone
from enum import Enum

from uma_assistant.domain.enums import NoItemPolicy, StaminaTriggerMode
from uma_assistant.domain.models import StaminaItemStock, StaminaRecoveryPreset


class DecisionAction(str, Enum):
    NONE = "none"
    USE_ITEM = "use_item"
    PAUSE = "pause"
    STOP_BATCH = "stop_batch"


@dataclass(slots=True)
class StaminaDecision:
    action: DecisionAction
    reason: str
    item_id: str | None = None
    quantity: int = 0


def _expired(stock: StaminaItemStock, now: datetime) -> bool:
    if stock.expires_at is None:
        return False
    expires = stock.expires_at
    if expires.tzinfo is None:
        expires = expires.replace(tzinfo=timezone.utc)
    return expires <= now


def decide_stamina_recovery(
    preset: StaminaRecoveryPreset,
    stock_items: list[StaminaItemStock],
    *,
    current_stamina: int | None,
    shortage_detected: bool,
    round_used: int,
    batch_used: int,
    now: datetime | None = None,
) -> StaminaDecision:
    if not preset.enabled:
        return StaminaDecision(DecisionAction.NONE, "preset_disabled")
    now = now or datetime.now(timezone.utc)
    should_use = shortage_detected
    if preset.trigger_mode is StaminaTriggerMode.THRESHOLD:
        if preset.stamina_threshold is None or current_stamina is None:
            return StaminaDecision(DecisionAction.PAUSE, "threshold_or_stamina_unknown")
        should_use = current_stamina <= preset.stamina_threshold
        if should_use and not preset.allow_temporarily_stop_auto:
            return StaminaDecision(DecisionAction.PAUSE, "threshold_requires_auto_stop_permission")
    if not should_use:
        return StaminaDecision(DecisionAction.NONE, "stamina_sufficient")
    if current_stamina is not None and current_stamina >= 100:
        return StaminaDecision(DecisionAction.NONE, "stamina_full")
    if round_used >= preset.per_round_limit:
        return StaminaDecision(DecisionAction.PAUSE, "per_round_limit_reached")
    if batch_used >= preset.per_batch_limit:
        return StaminaDecision(DecisionAction.PAUSE, "per_batch_limit_reached")
    stock_by_id = {item.item_id: item for item in stock_items}
    for rule in sorted(preset.items, key=lambda item: (item.priority, item.item_id)):
        stock = stock_by_id.get(rule.item_id)
        if stock is None:
            continue
        if _expired(stock, now):
            continue
        remaining_round = preset.per_round_limit - round_used
        remaining_batch = preset.per_batch_limit - batch_used
        usable = stock.quantity - preset.minimum_stock_keep
        quantity = min(max(rule.max_per_use, 1), remaining_round, remaining_batch, usable)
        if quantity > 0:
            return StaminaDecision(DecisionAction.USE_ITEM, "shortage_and_authorized_item", rule.item_id, quantity)
    action = DecisionAction.STOP_BATCH if preset.no_item_policy is NoItemPolicy.STOP_BATCH else DecisionAction.PAUSE
    return StaminaDecision(action, "no_authorized_item")


def verify_stamina_use(
    *,
    stamina_before: int,
    stamina_after: int,
    item_quantity_before: int,
    item_quantity_after: int,
    expected_quantity: int = 1,
) -> tuple[bool, list[str]]:
    errors: list[str] = []
    if stamina_after <= stamina_before:
        errors.append("stamina_not_increased")
    consumed = item_quantity_before - item_quantity_after
    if consumed != expected_quantity:
        errors.append("item_quantity_mismatch")
    if item_quantity_after < 0:
        errors.append("negative_inventory")
    return not errors, errors
