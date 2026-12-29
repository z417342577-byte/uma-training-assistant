from __future__ import annotations

from dataclasses import dataclass, field
from enum import Enum


class EvidenceKind(str, Enum):
    TITLE = "title"
    STRUCTURE = "structure"


@dataclass(slots=True)
class EvidenceSpec:
    name: str
    kind: EvidenceKind
    detector: str
    region: tuple[float, float, float, float] | None = None
    expected: str | None = None
    threshold: float = 0.80
    weight: float = 1.0
    required: bool = False
    metadata: dict = field(default_factory=dict)


@dataclass(slots=True)
class PageDefinition:
    page_id: str
    display_name: str
    title_evidence: list[EvidenceSpec]
    structure_evidence: list[EvidenceSpec]
    threshold: float = 0.85
    stable_frames: int = 2

    def evidence_specs(self) -> list[EvidenceSpec]:
        return [*self.title_evidence, *self.structure_evidence]


@dataclass(slots=True)
class EvidenceResult:
    name: str
    matched: bool
    confidence: float
    value: str = ""
    metadata: dict = field(default_factory=dict)


@dataclass(slots=True)
class FrameEvidence:
    results: list[EvidenceResult]
    frame_id: str = ""


@dataclass(slots=True)
class PageDecision:
    page_id: str | None
    status: str
    confidence: float
    stable: bool
    evidence: dict[str, bool] = field(default_factory=dict)
    candidates: dict[str, float] = field(default_factory=dict)
    reason: str = ""
