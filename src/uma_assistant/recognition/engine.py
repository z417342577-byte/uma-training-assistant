from __future__ import annotations

from collections import deque
from enum import Enum

from .models import EvidenceKind, FrameEvidence, PageDecision, PageDefinition


class RecognitionStatus(str, Enum):
    MATCHED = "matched"
    STABILIZING = "stabilizing"
    UNKNOWN = "unknown"
    AMBIGUOUS = "ambiguous"


class RecognitionEngine:
    """Deterministic page consensus engine independent of image libraries."""

    def __init__(self) -> None:
        self._definitions: dict[str, PageDefinition] = {}
        self._history: deque[str | None] = deque(maxlen=12)

    def register(self, definition: PageDefinition) -> None:
        if definition.page_id in self._definitions:
            raise ValueError(f"页面定义已存在：{definition.page_id}")
        if not definition.title_evidence:
            raise ValueError(f"页面 {definition.page_id} 缺少标题证据")
        if not definition.structure_evidence:
            raise ValueError(f"页面 {definition.page_id} 缺少结构证据")
        if any(spec.kind is not EvidenceKind.TITLE for spec in definition.title_evidence):
            raise ValueError(f"页面 {definition.page_id} 的标题证据列表包含错误类型")
        if any(spec.kind is not EvidenceKind.STRUCTURE for spec in definition.structure_evidence):
            raise ValueError(f"页面 {definition.page_id} 的结构证据列表包含错误类型")
        if definition.stable_frames < 1:
            raise ValueError("stable_frames 必须大于 0")
        self._definitions[definition.page_id] = definition

    def definitions(self) -> list[PageDefinition]:
        return list(self._definitions.values())

    def reset(self) -> None:
        self._history.clear()

    @staticmethod
    def _score(definition: PageDefinition, frame: FrameEvidence) -> tuple[float, bool, dict[str, bool]]:
        result_map = {item.name: item for item in frame.results}
        total_weight = 0.0
        matched_weight = 0.0
        title_matched = False
        structure_matched = False
        evidence_state: dict[str, bool] = {}
        for spec in definition.evidence_specs():
            result = result_map.get(spec.name)
            matched = bool(
                result
                and result.matched
                and result.confidence >= spec.threshold
                and (spec.expected is None or spec.expected == result.value)
            )
            evidence_state[spec.name] = matched
            total_weight += spec.weight
            if matched:
                matched_weight += spec.weight
                if spec.kind is EvidenceKind.TITLE:
                    title_matched = True
                else:
                    structure_matched = True
            if spec.required and not matched:
                return 0.0, False, evidence_state
        confidence = matched_weight / total_weight if total_weight else 0.0
        return confidence, title_matched and structure_matched, evidence_state

    def observe(self, frame: FrameEvidence) -> PageDecision:
        scores: dict[str, float] = {}
        evidence_by_page: dict[str, dict[str, bool]] = {}
        for page_id, definition in self._definitions.items():
            confidence, dual_evidence, state = self._score(definition, frame)
            evidence_by_page[page_id] = state
            if dual_evidence and confidence >= definition.threshold:
                scores[page_id] = confidence
        if not scores:
            self._history.append(None)
            return PageDecision(None, RecognitionStatus.UNKNOWN.value, 0.0, False, reason="no_page_passed_title_and_structure")
        ranked = sorted(scores.items(), key=lambda item: item[1], reverse=True)
        if len(ranked) > 1 and ranked[0][1] - ranked[1][1] < 0.08:
            self._history.append(None)
            return PageDecision(
                None,
                RecognitionStatus.AMBIGUOUS.value,
                ranked[0][1],
                False,
                candidates=scores,
                reason="competing_pages_too_close",
            )
        page_id, confidence = ranked[0]
        definition = self._definitions[page_id]
        self._history.append(page_id)
        stable = len(self._history) >= definition.stable_frames and list(self._history)[-definition.stable_frames :] == [page_id] * definition.stable_frames
        return PageDecision(
            page_id,
            RecognitionStatus.MATCHED.value if stable else RecognitionStatus.STABILIZING.value,
            confidence,
            stable,
            evidence=evidence_by_page[page_id],
            candidates=scores,
            reason="stable" if stable else "waiting_for_stable_frames",
        )
