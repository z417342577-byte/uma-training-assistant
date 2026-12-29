from __future__ import annotations

from dataclasses import dataclass, field


@dataclass(slots=True)
class SkillOffer:
    skill_id: str
    name: str
    hint_level: int
    price: int
    available: bool = True
    owned: bool = False
    selected: bool = False


@dataclass(slots=True)
class SkillRule:
    skill_id: str
    priority: int
    stage_level: int = 1
    kind: str = "purchase"  # purchase / upgrade
    upgrade_from_id: str | None = None
    reserve_first: bool = False


@dataclass(slots=True)
class PurchasePlan:
    selected: list[SkillOffer] = field(default_factory=list)
    remaining_points: int = 0
    reserved_points: int = 0
    skipped_reason: dict[str, str] = field(default_factory=dict)


def plan_retry_purchases(
    offers: list[SkillOffer],
    allowed_order: list[str],
    available_points: int,
    *,
    prefer_hints: tuple[int, ...] = (5, 4),
) -> PurchasePlan:
    """Plan alarm-race skill purchases: hint tier first, then user order."""
    if available_points < 0:
        raise ValueError("available_points 不能为负数")
    rank = {skill_id: index for index, skill_id in enumerate(allowed_order)}
    by_id = {offer.skill_id: offer for offer in offers}
    remaining = available_points
    selected: list[SkillOffer] = []
    skipped: dict[str, str] = {}
    selected_ids: set[str] = set()
    for hint in prefer_hints:
        tier_ids = sorted(
            [skill_id for skill_id in allowed_order if skill_id in by_id and by_id[skill_id].hint_level == hint],
            key=lambda skill_id: rank[skill_id],
        )
        for skill_id in tier_ids:
            offer = by_id[skill_id]
            if offer.owned or offer.selected or skill_id in selected_ids:
                skipped[skill_id] = "already_owned"
                continue
            if not offer.available:
                skipped[skill_id] = "unavailable"
                continue
            if offer.price < 0:
                raise ValueError("技能价格不能为负数")
            if offer.price <= remaining:
                selected.append(offer)
                selected_ids.add(skill_id)
                remaining -= offer.price
            else:
                skipped[skill_id] = "insufficient_points"
    for offer in offers:
        if offer.skill_id not in rank and offer.skill_id not in skipped:
            skipped[offer.skill_id] = "not_in_preset"
    return PurchasePlan(selected=selected, remaining_points=remaining, skipped_reason=skipped)


def plan_ending_stage(
    offers: list[SkillOffer],
    rules: list[SkillRule],
    available_points: int,
    *,
    stage_level: int,
    higher_priority_reserve: int = 0,
) -> PurchasePlan:
    """Plan one ending-skill stage while preserving points for higher-priority purchases."""
    if available_points < 0 or higher_priority_reserve < 0:
        raise ValueError("点数不能为负数")
    by_id = {offer.skill_id: offer for offer in offers}
    stage_rules = sorted(
        [rule for rule in rules if rule.stage_level == stage_level],
        key=lambda rule: (rule.priority, 0 if rule.kind == "purchase" else 1, rule.skill_id),
    )
    remaining = available_points
    protected = min(higher_priority_reserve, remaining)
    selected: list[SkillOffer] = []
    skipped: dict[str, str] = {}
    handled: set[str] = set()

    # Buy newly unlocked skills first. They create value immediately and must not lose
    # points to lower-priority upgrades that happen in the same ending stage.
    for rule in [item for item in stage_rules if item.kind == "purchase"]:
        handled.add(rule.skill_id)
        offer = by_id.get(rule.skill_id)
        if offer is None:
            skipped[rule.skill_id] = "not_visible"
            continue
        if offer.owned or offer.selected:
            skipped[rule.skill_id] = "already_owned"
            continue
        if not offer.available:
            skipped[rule.skill_id] = "unavailable"
            continue
        if offer.price <= remaining:
            selected.append(offer)
            remaining -= offer.price
        else:
            skipped[rule.skill_id] = "insufficient_points"

    # Upgrades may only use points left after protecting still-unbought higher-tier skills.
    spendable_for_upgrade = max(0, remaining - min(protected, remaining))
    for rule in [item for item in stage_rules if item.kind == "upgrade"]:
        handled.add(rule.skill_id)
        source = by_id.get(rule.upgrade_from_id or "")
        target = by_id.get(rule.skill_id)
        if target is None:
            skipped[rule.skill_id] = "not_visible"
            continue
        if target.owned or target.selected:
            skipped[rule.skill_id] = "already_owned"
            continue
        if source is None or (not source.owned and not source.selected):
            skipped[rule.skill_id] = "upgrade_source_missing"
            continue
        if not target.available:
            skipped[rule.skill_id] = "unavailable"
            continue
        if target.price <= spendable_for_upgrade:
            selected.append(target)
            remaining -= target.price
            spendable_for_upgrade = max(0, remaining - min(protected, remaining))
        else:
            skipped[rule.skill_id] = "reserved_or_insufficient_points"

    for offer in offers:
        if offer.skill_id not in handled:
            skipped[offer.skill_id] = "not_in_stage"
    return PurchasePlan(
        selected=selected,
        remaining_points=remaining,
        reserved_points=min(protected, remaining),
        skipped_reason=skipped,
    )
