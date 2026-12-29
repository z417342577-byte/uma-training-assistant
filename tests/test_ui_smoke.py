from __future__ import annotations

import os
import shutil
import unittest
import uuid
from pathlib import Path

from uma_assistant.runtime.paths import AppPaths
from uma_assistant.service import AppService


@unittest.skipUnless(os.name == "nt", "desktop smoke test targets Windows")
class DesktopSmokeTests(unittest.TestCase):
    def test_all_pages_instantiate_and_refresh(self) -> None:
        temp_path = Path.cwd() / ".tmp_tests" / uuid.uuid4().hex
        temp_path.mkdir(parents=True)
        try:
            from uma_assistant.ui import DesktopApp

            app = DesktopApp(AppService(AppPaths(temp_path)))
            app.withdraw()
            try:
                app.update_idletasks()
                expected = {"home", "tasks", "formations", "devices", "stamina", "library", "runtime", "usage", "storage", "logs", "settings"}
                self.assertEqual(set(app.pages), expected)
                for page_id in expected:
                    app.show_page(page_id)
                    app.update_idletasks()
            finally:
                app.destroy()
        finally:
            shutil.rmtree(temp_path, ignore_errors=True)


if __name__ == "__main__":
    unittest.main()
