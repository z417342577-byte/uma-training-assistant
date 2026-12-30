from __future__ import annotations

import json
import shutil
import unittest
import uuid
import zipfile
from pathlib import Path
from types import SimpleNamespace

from uma_assistant.recognition.windows_ocr import OcrLine, OcrResult
from uma_assistant.replay import replay_page_classification, replay_support_detail_recognition
from uma_assistant.runtime.diagnostics import DiagnosticPackageBuilder, sanitize_diagnostic_value
from uma_assistant.runtime.paths import AppPaths
from uma_assistant.runtime.screenshots import save_bgra_png
from uma_assistant.service import AppService


class DiagnosticsAndReplayTests(unittest.TestCase):
    def setUp(self) -> None:
        self.root = Path.cwd() / ".tmp_tests" / uuid.uuid4().hex
        self.root.mkdir(parents=True)
        self.service = AppService(AppPaths(self.root / "app"), bundled_catalog_path=self.root / "missing.json")

    def tearDown(self) -> None:
        shutil.rmtree(self.root, ignore_errors=True)

    @staticmethod
    def _png(path: Path) -> None:
        captured = SimpleNamespace(width=2, height=2, stride=8, data=bytes(16))
        save_bgra_png(path, captured)

    def test_diagnostic_bundle_redacts_secrets_and_includes_trace_and_screenshots(self) -> None:
        screenshot = self.service.paths.screenshots_dir / "scan-support-detail-0001.png"
        self._png(screenshot)
        self.service.event_log.write(
            "llm.trace",
            "Bearer abcdefghijklmnop sk-1234567890abcdef",
            api_key="hidden-value",
            total_tokens=123,
            response_snippet="sk-1234567890abcdef",
        )
        target = self.service.export_diagnostic_bundle()
        self.assertTrue(target.is_file())
        with zipfile.ZipFile(target) as archive:
            names = set(archive.namelist())
            self.assertIn("manifest.json", names)
            self.assertIn("events.jsonl", names)
            self.assertIn("settings.json", names)
            self.assertIn("screenshots/scan-support-detail-0001.png", names)
            events_text = archive.read("events.jsonl").decode("utf-8")
            settings = json.loads(archive.read("settings.json").decode("utf-8"))
        self.assertNotIn("sk-1234567890abcdef", events_text)
        self.assertNotIn("abcdefghijklmnop", events_text)
        self.assertIn("[REDACTED]", events_text)
        self.assertEqual(settings["llm_api_key_env"], "[REDACTED]")
        event = next(
            json.loads(line) for line in events_text.splitlines() if json.loads(line).get("kind") == "llm.trace"
        )
        self.assertEqual(event["details"]["total_tokens"], 123)
        self.assertEqual(event["details"]["api_key"], "[REDACTED]")

    def test_sanitize_diagnostic_value_keeps_non_secret_usage_counts(self) -> None:
        value = sanitize_diagnostic_value(
            {"prompt_tokens": 10, "total_tokens": 20, "access_token": "secret", "Authorization": "Bearer abcdefghijk"}
        )
        self.assertEqual(value["prompt_tokens"], 10)
        self.assertEqual(value["total_tokens"], 20)
        self.assertEqual(value["access_token"], "[REDACTED]")
        self.assertEqual(value["Authorization"], "[REDACTED]")

    def test_offline_page_replay_classifies_saved_frames(self) -> None:
        directory = self.root / "frames"
        directory.mkdir()
        self._png(directory / "navigation-001.png")
        self._png(directory / "navigation-002.png")

        class FakeOcr:
            def recognize(self, image_path, *, language="ja", crop=None, scale=1.0):
                texts = {
                    1: ["固有ホーナス", "サポト効果", "閉じる"],
                    2: ["プロフィール", "トレーナーID", "123 456 789"],
                }
                return OcrResult(language, 1881, 1058, [OcrLine(text) for text in texts[1 if image_path.name.endswith("001.png") else 2]])

        output = directory / "report.json"
        report = replay_page_classification(directory, ocr_engine=FakeOcr(), output_path=output)
        self.assertEqual([item["page"] for item in report["frames"]], ["support_card_detail", "profile"])
        self.assertEqual(report["counts"], {"profile": 1, "support_card_detail": 1})
        self.assertTrue(output.is_file())

    def test_offline_page_replay_uses_visual_template_evidence(self) -> None:
        directory = self.root / "frames"
        directory.mkdir()
        self._png(directory / "navigation-001.png")

        class FakeOcr:
            def recognize(self, image_path, *, language="ja", crop=None, scale=1.0):
                return OcrResult(language, 1881, 1058, [OcrLine("育成ウマ娘 一覧")])

        class FakeMatcher:
            def best_page(self, source):
                return SimpleNamespace(page="support_card_list", score=0.98)

        report = replay_page_classification(
            directory,
            ocr_engine=FakeOcr(),
            template_matcher=FakeMatcher(),
        )
        frame = report["frames"][0]
        self.assertEqual(frame["page"], "support_card_list")
        self.assertEqual(frame["visual_page"], "support_card_list")
        self.assertEqual(frame["visual_score"], 0.98)

    def test_offline_support_detail_replay_uses_saved_screenshots_without_game(self) -> None:
        directory = self.root / "details"
        directory.mkdir()
        self._png(directory / "scan-support-detail-0001.png")

        class FakeOcr:
            def recognize(self, image_path, *, language="ja", crop=None, scale=1.0):
                return OcrResult(language, 1881, 1058, [OcrLine("固有ボーナス"), OcrLine("閉じる")])

        class FakeLlm:
            def complete_json(self, image_path, *, system_prompt, user_prompt, **kwargs):
                return {
                    "page_type": "support_card_detail",
                    "support_card": {
                        "display_name": "[离线卡] チーム",
                        "rarity": "SSR",
                        "card_type": "速度",
                        "limit_break": 4,
                    },
                }

        output = directory / "replay.json"
        report = replay_support_detail_recognition(
            directory,
            FakeLlm(),
            ocr_engine=FakeOcr(),
            output_path=output,
            parse_attempts=1,
        )
        self.assertEqual(report["frames"], 1)
        self.assertEqual(report["parsed"], 1)
        self.assertEqual(report["failed"], 0)
        self.assertEqual(report["records"][0]["display_name"], "[离线卡]チーム")
        self.assertEqual(report["records"][0]["metadata"]["replay_file"], "scan-support-detail-0001.png")
        self.assertTrue(output.is_file())


if __name__ == "__main__":
    unittest.main()
