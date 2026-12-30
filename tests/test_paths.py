from __future__ import annotations

import shutil
import unittest
import uuid
from pathlib import Path
from unittest.mock import patch

from uma_assistant.runtime.paths import AppPaths
from uma_assistant.runtime.resources import bundled_catalog_asset_path


class AppPathsTests(unittest.TestCase):
    def setUp(self) -> None:
        self.root = Path.cwd() / ".tmp_tests" / uuid.uuid4().hex
        self.root.mkdir(parents=True)

    def tearDown(self) -> None:
        shutil.rmtree(self.root, ignore_errors=True)

    def test_explicit_root_has_highest_priority(self) -> None:
        explicit = self.root / "explicit"
        paths = AppPaths.discover(explicit, environ={"UMA_ASSISTANT_DATA_DIR": str(self.root / "ignored")})
        self.assertEqual(paths.root, explicit.resolve())
        self.assertIsNone(paths.application_root)

    def test_data_directory_override_is_exact(self) -> None:
        data_dir = self.root / "chosen-data"
        paths = AppPaths.discover(
            environ={"UMA_ASSISTANT_DATA_DIR": str(data_dir), "UMA_ASSISTANT_APP_ROOT": str(self.root / "app")}
        )
        self.assertEqual(paths.root, data_dir.resolve())
        self.assertEqual(paths.database_file, data_dir.resolve() / "uma-assistant.sqlite3")
        self.assertEqual(paths.runtime_dir, (self.root / "app").resolve() / "runtime")

    def test_application_root_puts_data_beside_runtime(self) -> None:
        app_root = self.root / "installed"
        paths = AppPaths.discover(environ={"UMA_ASSISTANT_APP_ROOT": str(app_root)})
        self.assertEqual(paths.root, app_root.resolve() / "data")
        self.assertEqual(paths.application_root, app_root.resolve())
        self.assertEqual(paths.database_file, app_root.resolve() / "data" / "uma-assistant.sqlite3")
        self.assertEqual(paths.runtime_dir, app_root.resolve() / "runtime")

    def test_source_checkout_is_detected_from_module_location(self) -> None:
        checkout = self.root / "repository"
        module = checkout / "src" / "uma_assistant" / "runtime" / "paths.py"
        module.parent.mkdir(parents=True)
        module.write_text("", encoding="utf-8")
        (checkout / "pyproject.toml").write_text("[project]\n", encoding="utf-8")
        paths = AppPaths.discover(environ={}, module_file=module, executable=self.root / "unused.exe")
        self.assertEqual(paths.root, checkout.resolve() / "data")
        self.assertEqual(paths.runtime_dir, checkout.resolve() / "runtime")

    def test_installed_runtime_layout_is_detected_without_environment(self) -> None:
        install_root = self.root / "installed"
        executable = install_root / "runtime" / "0.1.0" / "python" / "pythonw.exe"
        isolated_module = self.root / "isolated" / "a" / "b" / "c" / "paths.py"
        paths = AppPaths.discover(
            environ={},
            module_file=isolated_module,
            executable=executable,
        )
        self.assertEqual(paths.root, install_root.resolve() / "data")
        self.assertEqual(paths.application_root, install_root.resolve())
        self.assertEqual(paths.runtime_dir, install_root.resolve() / "runtime")

    def test_frozen_application_uses_executable_parent(self) -> None:
        app_root = self.root / "frozen-app"
        executable = app_root / "uma-assistant.exe"
        isolated_module = self.root / "isolated" / "a" / "b" / "c" / "paths.py"
        paths = AppPaths.discover(
            environ={},
            module_file=isolated_module,
            executable=executable,
            frozen=True,
        )
        self.assertEqual(paths.root, app_root.resolve() / "data")
        self.assertEqual(paths.runtime_dir, app_root.resolve() / "runtime")

    def test_bundled_asset_path_supports_installed_runtime_layout(self) -> None:
        version_root = self.root / "install" / "runtime" / "0.1.1"
        (version_root / "resources").mkdir(parents=True)
        asset = version_root / "data" / "catalog-assets" / "support-cards" / "10001.png"
        asset.parent.mkdir(parents=True)
        asset.write_bytes(b"png")
        with patch.dict(
            "os.environ",
            {"UMA_ASSISTANT_RESOURCES_DIR": str(version_root / "resources")},
            clear=False,
        ):
            self.assertEqual(
                bundled_catalog_asset_path("catalog-assets/support-cards/10001.png"),
                asset.resolve(),
            )
            self.assertIsNone(bundled_catalog_asset_path("../outside.png"))


if __name__ == "__main__":
    unittest.main()
