from __future__ import annotations

from dataclasses import dataclass, field

from uma_assistant.domain.enums import FactorType


@dataclass(slots=True)
class FactorValue:
    factor_id: str
    name: str
    factor_type: FactorType
    level: int = 1
    stars: int = 0
    source: str = "current"


@dataclass(slots=True)
class FactorCandidate:
    candidate_id: str
    factors: list[FactorValue]
    parent_factors: list[FactorValue] = field(default_factory=list)


@dataclass(slots=True)
class FactorTarget:
    factor_id: str
    name: str
    priority: int
    factor_type: FactorType = FactorType.WHITE
    min_count: int = 1
    min_level: int = 1


@dataclass(slots=True)
class StarRequirement:
    factor_type: FactorType
    min_stars: int = 0
    factor_id: str | None = None


@dataclass(slots=True)
class FactorEvaluation:
    candidate_id: str
    eligible: bool
    meets_target: bool
    score: tuple[int, ...]
    misses: list[str]
    matched_white_count: int
    white_priority_score: int
    pink_stars: int
    green_stars: int


def _current_only(factors: list[FactorValue]) -> list[FactorValue]:
    return [factor for factor in factors if factor.source == "current"]


def evaluate_factor_candidates(
    candidates: list[FactorCandidate],
    white_targets: list[FactorTarget],
    *,
    star_requirements: list[StarRequirement] | None = None,
) -> list[FactorEvaluation]:
    star_requirements = star_requirements or []
    results: list[FactorEvaluation] = []
    for candidate in candidates:
        # Parent factors are never allowed to satisfy current-run targets.
        factors = _current_only(candidate.factors)
        white = [item for item in factors if item.factor_type is FactorType.WHITE]
        by_white_id: dict[str, list[FactorValue]] = {}
        for item in white:
            by_white_id.setdefault(item.factor_id, []).append(item)
        misses: list[str] = []
        matched_count = 0
        priority_score = 0
        for target in sorted(white_targets, key=lambda item: (item.priority, item.factor_id)):
            matches = [item for item in by_white_id.get(target.factor_id, []) if item.level >= target.min_level]
            if len(matches) < target.min_count:
                misses.append(f"white:{target.factor_id}")
            else:
                matched_count += 1
                priority_score += 1000 // max(target.priority, 1)
        pink_stars = sum(item.stars for item in factors if item.factor_type is FactorType.PINK)
        green_stars = sum(item.stars for item in factors if item.factor_type is FactorType.GREEN)
        blue_stars = sum(item.stars for item in factors if item.factor_type is FactorType.BLUE)
        eligible = True
        for requirement in star_requirements:
            if requirement.factor_type is FactorType.PINK:
                stars = pink_stars
            elif requirement.factor_type is FactorType.GREEN:
                stars = green_stars
            elif requirement.factor_type is FactorType.BLUE:
                stars = blue_stars
            else:
                stars = 0
            if stars < requirement.min_stars:
                eligible = False
                misses.append(f"stars:{requirement.factor_type.value}")
        white_quality = sum(min(item.level, 5) for item in white)
        score = (
            1 if eligible else 0,
            len(white_targets) - sum(1 for item in misses if item.startswith("white:")),
            priority_score,
            matched_count,
            white_quality,
            pink_stars,
            green_stars,
        )
        meets_target = eligible and not any(item.startswith("white:") for item in misses)
        results.append(
            FactorEvaluation(
                candidate_id=candidate.candidate_id,
                eligible=eligible,
                meets_target=meets_target,
                score=score,
                misses=misses,
                matched_white_count=matched_count,
                white_priority_score=priority_score,
                pink_stars=pink_stars,
                green_stars=green_stars,
            )
        )
    results.sort(key=lambda item: (item.score, item.candidate_id), reverse=True)
    return results


def select_best_factor_candidate(
    candidates: list[FactorCandidate],
    white_targets: list[FactorTarget],
    *,
    star_requirements: list[StarRequirement] | None = None,
) -> tuple[FactorEvaluation | None, bool]:
    evaluations = evaluate_factor_candidates(candidates, white_targets, star_requirements=star_requirements)
    eligible = [item for item in evaluations if item.eligible]
    if not eligible:
        return None, False
    best = eligible[0]
    return best, best.meets_target
