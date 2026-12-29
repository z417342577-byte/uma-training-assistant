from __future__ import annotations

import hashlib
import json
import shutil
import unittest
import uuid
import zipfile
from pathlib import Path

from uma_assistant.bootstrap import BootstrapError, BootstrapInstaller, load_release_manifest


class BootstrapTests(unittest.TestCase):
    def setUp(self) -> None:
        self.root = Path.cwd() / ".tmp_tests" / uuid.uuid4().hex
        self.root.mkdir(parents=True)

    def tearDown(self) -> None:
        shutil.rmtree(self.root, ignore_errors=True)

    def _component(self) -> tuple[Path, dict]:
        archive = self.root / "runtime.zip"
        with zipfile.ZipFile(archive, "w") as package:
            package.writestr("uma-assistant.exe", b"placeholder")
            package.writestr("marker.txt", b"ok")
        digest = hashlib.sha256(archive.read_bytes()).hexdigest()
        specification = {
            "schema": 1,
            "app_version": "0.1.0",
            "components": [
                {
                    "id": "app-runtime",
                    "version": "0.1.0",
                    "url": archive.as_uri(),
                    "sha256": digest,
                    "size": archive.stat().st_size,
                    "selftest_files": ["uma-assistant.exe"],
                    "launch": {"executable": "uma-assistant.exe", "arguments": []},
                }
            ],
        }
        manifest = self.root / "release-manifest.json"
        manifest.write_text(json.dumps(specification), encoding="utf-8")
        return manifest, specification

    def test_download_extract_verify_and_activate_runtime(self) -> None:
        manifest_path, _ = self._component()
        manifest = load_release_manifest(str(manifest_path))
        installer = BootstrapInstaller(self.root / "install")
        current = installer.install(manifest)
        self.assertEqual(current["version"], "0.1.0")
        runtime = self.root / "install" / "runtime" / "0.1.0"
        self.assertTrue((runtime / "uma-assistant.exe").exists())
        self.assertEqual(installer.runtime.current()["directory"], "0.1.0")

    def test_bad_hash_is_rejected_and_not_activated(self) -> None:
        manifest_path, specification = self._component()
        specification["components"][0]["sha256"] = "0" * 64
        manifest_path.write_text(json.dumps(specification), encoding="utf-8")
        with self.assertRaises(BootstrapError):
            BootstrapInstaller(self.root / "install").install(load_release_manifest(str(manifest_path)))
        self.assertIsNone(BootstrapInstaller(self.root / "install").runtime.current())

    def test_zip_path_traversal_is_rejected(self) -> None:
        archive = self.root / "evil.zip"
        with zipfile.ZipFile(archive, "w") as package:
            package.writestr("../outside.txt", "bad")
        destination = self.root / "extract"
        destination.mkdir()
        with self.assertRaises(BootstrapError):
            BootstrapInstaller.extract_zip_safely(archive, destination)
        self.assertFalse((self.root / "outside.txt").exists())

    def test_existing_verified_cache_is_reused(self) -> None:
        manifest_path, _ = self._component()
        manifest = load_release_manifest(str(manifest_path))
        installer = BootstrapInstaller(self.root / "install")
        component = manifest.components[0]
        first = installer.download_component(component)
        mtime = first.stat().st_mtime_ns
        second = installer.download_component(component)
        self.assertEqual(first, second)
        self.assertEqual(second.stat().st_mtime_ns, mtime)


if __name__ == "__main__":
    unittest.main()
