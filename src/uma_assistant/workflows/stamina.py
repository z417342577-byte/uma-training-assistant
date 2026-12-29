from __future__ import annotations

from dataclasses import dataclass

from uma_assistant.data.repositories import StaminaInventoryRepository, StaminaUsageRepository
from uma_assistant.domain.models import MultiRoundTask
from uma_assistant.engines.stamina import DecisionAction, StaminaDecision, decide_stamina_recovery, verify_stamina_use


@dataclass(slots=True)
class PendingStaminaUse:
    usage_id: int
    item_id: str
    quantity: int
    stamina_before: int
    item_quantity_before: int


class StaminaWorkflow:
    def __init__(self, inventory: StaminaInventoryRepository, usage: StaminaUsageRepository) -> None:
        self.inventory = inventory
        self.usage = usage

    def decide(self, task: MultiRoundTask, run_id: str, round_number: int, *, current_stamina: int | None, shortage_detected: bool) -> StaminaDecision:
        round_used, batch_used = self.usage.used_counts(task.task_id, round_number)
        stock = self.inventory.list(task.account_id)
        return decide_stamina_recovery(
            task.stamina_recovery_preset,
            stock,
            current_stamina=current_stamina,
            shortage_detected=shortage_detected,
            round_used=round_used,
            batch_used=batch_used,
        )

    def begin(self, task: MultiRoundTask, run_id: str, round_number: int, decision: StaminaDecision, stamina_before: int) -> PendingStaminaUse:
        if decision.action is not DecisionAction.USE_ITEM or not decision.item_id or decision.quantity <= 0:
            raise ValueError("当前决策不是可执行的道具使用")
        stock = {item.item_id: item for item in self.inventory.list(task.account_id)}
        if decision.item_id not in stock:
            raise ValueError("目标道具不在账号库存中")
        usage_id = self.usage.begin(run_id, task, round_number, decision.item_id, decision.quantity, stamina_before)
        return PendingStaminaUse(usage_id, decision.item_id, decision.quantity, stamina_before, stock[decision.item_id].quantity)

    def finish(self, pending: PendingStaminaUse, *, stamina_after: int, item_quantity_after: int) -> tuple[bool, list[str]]:
        ok, errors = verify_stamina_use(
            stamina_before=pending.stamina_before,
            stamina_after=stamina_after,
            item_quantity_before=pending.item_quantity_before,
            item_quantity_after=item_quantity_after,
            expected_quantity=pending.quantity,
        )
        if ok:
            self.usage.verify(pending.usage_id, stamina_after=stamina_after, quantity_after=item_quantity_after)
        else:
            self.usage.fail(pending.usage_id, ",".join(errors))
        return ok, errors
