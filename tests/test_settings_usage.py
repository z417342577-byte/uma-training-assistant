from __future__ import annotations

import os
import shutil
import unittest
import uuid
from types import SimpleNamespace
from datetime import datetime, timezone
from pathlib import Path
from unittest.mock import patch

from uma_assistant.domain.models import AssistantSettings
from uma_assistant.runtime.paths import AppPaths
from uma_assistant.service import AppService
from uma_assistant.runtime.screenshots import save_bgra_png


class SettingsAndUsageTests(unittest.TestCase):
    def setUp(self) -> None:
        self.root = Path.cwd() / ".tmp_tests" / uuid.uuid4().hex
        self.root.mkdir(parents=True)
        self.service = AppService(AppPaths(self.root), bundled_catalog_path=self.root / "missing.json")

    def tearDown(self) -> None:
        shutil.rmtree(self.root, ignore_errors=True)

    def test_usage_summary_groups_today_month_and_model(self) -> None:
        now = datetime(2026, 12, 29, 12, 0, tzinfo=timezone.utc)
        with patch("uma_assistant.data.repositories.utc_now", return_value=now):
            self.service.llm_usage.record(provider="deepseek", model="vision-a", purpose="account_identify", prompt_tokens=100, completion_tokens=20, total_tokens=120)
            self.service.llm_usage.record(provider="deepseek", model="vision-a", purpose="scan", prompt_tokens=300, completion_tokens=80, total_tokens=380)
        summary = self.service.llm_usage.summary(now)
        self.assertEqual(summary["today"]["calls"], 2)
        self.assertEqual(summary["month"]["tokens"], 500)
        self.assertEqual(summary["by_model"][0]["model"], "vision-a")
        self.assertEqual(summary["by_model"][0]["tokens"], 500)

    def test_llm_settings_round_trip_keeps_active_task_and_flags(self) -> None:
        settings = AssistantSettings(
            llm_scan_enabled=True,
            llm_provider="deepseek",
            llm_base_url="https://api.deepseek.com",
            llm_model="deepseek-vision",
            llm_use_library_scan=True,
            llm_use_account_identify=False,
            active_task_id="task_active",
            scan_parse_attempts=4,
            scan_page_retries=5,
            scan_consecutive_failures=2,
            scan_navigation_probes=8,
            scan_navigation_retries=4,
            scan_wait_seconds=1.7,
            scan_max_tokens=2400,
        )
        self.service.save_settings(settings)
        loaded = self.service.settings()
        self.assertEqual(loaded.llm_provider, "deepseek")
        self.assertEqual(loaded.llm_model, "deepseek-vision")
        self.assertFalse(loaded.llm_use_account_identify)
        self.assertEqual(loaded.active_task_id, "task_active")
        self.assertEqual(loaded.scan_parse_attempts, 4)
        self.assertEqual(loaded.scan_page_retries, 5)
        self.assertEqual(loaded.scan_consecutive_failures, 2)
        self.assertEqual(loaded.scan_navigation_probes, 8)
        self.assertEqual(loaded.scan_navigation_retries, 4)
        self.assertAlmostEqual(loaded.scan_wait_seconds, 1.7)
        self.assertEqual(loaded.scan_max_tokens, 2400)

    @unittest.skipUnless(os.name == "nt", "DPAPI is Windows-only")
    def test_api_key_is_dpapi_encrypted_and_round_trips(self) -> None:
        self.service.save_llm_api_key("unit-test-secret")
        self.assertEqual(self.service.llm_api_key(), "unit-test-secret")
        encrypted_file = self.root / "secrets" / "llm_api_key.dpapi"
        self.assertTrue(encrypted_file.is_file())
        self.assertNotIn(b"unit-test-secret", encrypted_file.read_bytes())
        self.service.save_llm_api_key("")
        self.assertEqual(self.service.llm_api_key(), "")

    def test_bgra_screenshot_is_written_as_valid_tk_loadable_png(self) -> None:
        import tkinter as tk

        captured = SimpleNamespace(width=2, height=2, stride=8, data=bytes([0, 0, 255, 0, 0, 255, 0, 0, 255, 0, 0, 0, 0, 0, 255, 0]))
        path = save_bgra_png(self.root / "sample.png", captured)
        self.assertEqual(path.read_bytes()[:8], b"\x89PNG\r\n\x1a\n")
        root = tk.Tk()
        root.withdraw()
        try:
            image = tk.PhotoImage(file=str(path))
            self.assertEqual((image.width(), image.height()), (2, 2))
        finally:
            root.destroy()


if __name__ == "__main__":
    unittest.main()
