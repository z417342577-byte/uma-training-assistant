from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True, slots=True)
class TrainerAbilityDefinition:
    ability_id: str
    display_name: str
    required_points: int
    valid_minutes: int = 12
    color: str = "#8A7F73"


TRAINER_ABILITY_DEFINITIONS: tuple[TrainerAbilityDefinition, ...] = (
    TrainerAbilityDefinition("study_helper", "勉強家付与", 8, 12, "#E79A38"),
    TrainerAbilityDefinition("mental_guard", "メンタルガード付与", 2, 12, "#E8794B"),
    TrainerAbilityDefinition("recovery_spirit", "リカバリー精神付与", 2, 12, "#E85D5D"),
    TrainerAbilityDefinition("compatibility_bonus", "相性ボーナス上昇", 2, 12, "#D86BAE"),
    TrainerAbilityDefinition("unique_factor_activation", "固有因子発動", 3, 12, "#E46FA6"),
    TrainerAbilityDefinition("general_factor_lottery", "汎用因子追加抽選", 4, 12, "#3FAE8A"),
    TrainerAbilityDefinition("acquired_factor_boost", "獲得因子強化", 4, 12, "#35A86B"),
    TrainerAbilityDefinition("race_retry_increase", "レース再挑戦回数増加", 1, 12, "#6389D8"),
)

_ABILITY_BY_ID = {item.ability_id: item for item in TRAINER_ABILITY_DEFINITIONS}


def trainer_ability_definition(ability_id: str) -> TrainerAbilityDefinition | None:
    return _ABILITY_BY_ID.get(str(ability_id or "").strip())


def trainer_ability_index(ability_id: str) -> int | None:
    target = str(ability_id or "").strip()
    for index, item in enumerate(TRAINER_ABILITY_DEFINITIONS):
        if item.ability_id == target:
            return index
    return None
