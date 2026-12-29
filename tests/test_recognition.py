from __future__ import annotations

import unittest

from uma_assistant.recognition import (
    EvidenceKind,
    EvidenceResult,
    EvidenceSpec,
    FrameEvidence,
    PageDefinition,
    RecognitionEngine,
    RecognitionStatus,
)


class RecognitionEngineTests(unittest.TestCase):
    def setUp(self) -> None:
        self.engine = RecognitionEngine()
        self.page = PageDefinition(
            page_id="training_home",
            display_name="育成主画面",
            title_evidence=[EvidenceSpec("title", EvidenceKind.TITLE, "ocr_title", threshold=0.9)],
            structure_evidence=[
                EvidenceSpec("stamina", EvidenceKind.STRUCTURE, "anchor", threshold=0.8),
                EvidenceSpec("auto_button", EvidenceKind.STRUCTURE, "template", threshold=0.8),
            ],
            threshold=0.85,
            stable_frames=2,
        )
        self.engine.register(self.page)

    @staticmethod
    def _frame(title=True, stamina=True, auto=True) -> FrameEvidence:
        return FrameEvidence(
            [
                EvidenceResult("title", title, 0.97 if title else 0.1),
                EvidenceResult("stamina", stamina, 0.93 if stamina else 0.1),
                EvidenceResult("auto_button", auto, 0.91 if auto else 0.1),
            ]
        )

    def test_requires_both_title_and_structure(self) -> None:
        decision = self.engine.observe(self._frame(stamina=False, auto=False))
        self.assertEqual(decision.status, RecognitionStatus.UNKNOWN.value)
        self.assertIsNone(decision.page_id)

    def test_requires_multiple_stable_frames(self) -> None:
        first = self.engine.observe(self._frame())
        second = self.engine.observe(self._frame())
        self.assertEqual(first.status, RecognitionStatus.STABILIZING.value)
        self.assertFalse(first.stable)
        self.assertEqual(second.status, RecognitionStatus.MATCHED.value)
        self.assertTrue(second.stable)

    def test_unknown_frame_resets_stability(self) -> None:
        self.engine.observe(self._frame())
        self.engine.observe(self._frame(title=False))
        decision = self.engine.observe(self._frame())
        self.assertFalse(decision.stable)

    def test_competing_pages_with_close_scores_are_ambiguous(self) -> None:
        other = PageDefinition(
            page_id="other_home",
            display_name="另一主画面",
            title_evidence=[EvidenceSpec("title", EvidenceKind.TITLE, "ocr_title", threshold=0.9)],
            structure_evidence=[
                EvidenceSpec("stamina", EvidenceKind.STRUCTURE, "anchor", threshold=0.8),
                EvidenceSpec("auto_button", EvidenceKind.STRUCTURE, "template", threshold=0.8),
            ],
            threshold=0.85,
        )
        self.engine.register(other)
        decision = self.engine.observe(self._frame())
        self.assertEqual(decision.status, RecognitionStatus.AMBIGUOUS.value)
        self.assertIsNone(decision.page_id)

    def test_page_without_structure_cannot_be_registered(self) -> None:
        engine = RecognitionEngine()
        definition = PageDefinition(
            page_id="bad",
            display_name="Bad",
            title_evidence=[EvidenceSpec("t", EvidenceKind.TITLE, "ocr")],
            structure_evidence=[],
        )
        with self.assertRaises(ValueError):
            engine.register(definition)


if __name__ == "__main__":
    unittest.main()
