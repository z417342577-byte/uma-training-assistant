from __future__ import annotations

import json
import os
import re
import shutil
from collections.abc import Callable
from datetime import datetime, timezone
from pathlib import Path
from typing import Any


class RuntimeUpgradeError(RuntimeError):
    pass


class RuntimeManager:
    """Transactional manager for immutable versioned runtime directories."""

    VERSION_PATTERN = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,80}$")

    def __init__(self, root: str | Path) -> None:
        self.root = Path(root)
        self.root.mkdir(parents=True, exist_ok=True)
        self.current_file = self.root / "current.json"
        self.pending_file = self.root / "upgrade.pending.json"

    def validate_version(self, version: str) -> str:
        if not self.VERSION_PATTERN.match(version):
            raise ValueError(f"非法运行环境版本号：{version}")
        return version

    def version_dir(self, version: str) -> Path:
        return self.root / self.validate_version(version)

    def create_staging(self, label: str = "build") -> Path:
        safe = re.sub(r"[^A-Za-z0-9._-]+", "-", label).strip("-") or "build"
        staging = self.root / f"staging-{safe}-{os.getpid()}"
        if staging.exists():
            shutil.rmtree(staging)
        staging.mkdir(parents=True)
        return staging

    @staticmethod
    def _atomic_json(path: Path, data: dict[str, Any]) -> None:
        temporary = path.with_suffix(path.suffix + ".tmp")
        temporary.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
        os.replace(temporary, path)

    def current(self) -> dict[str, Any] | None:
        if not self.current_file.exists():
            return None
        try:
            data = json.loads(self.current_file.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            return None
        candidate = self.root / str(data.get("directory", ""))
        if not data.get("directory") or not candidate.is_dir():
            return None
        return data

    def install(
        self,
        version: str,
        staging: str | Path,
        *,
        stop_processes: Callable[[], None],
        wait_until_released: Callable[[], bool],
        self_test: Callable[[Path], bool],
        cleanup_old: bool = True,
        wait_timeout_seconds: float = 20.0,
    ) -> dict[str, Any]:
        version = self.validate_version(version)
        staging_path = Path(staging).resolve()
        if staging_path.parent != self.root.resolve():
            raise RuntimeUpgradeError("暂存目录必须位于 runtime 根目录")
        final_path = self.version_dir(version)
        if final_path.exists():
            raise RuntimeUpgradeError(f"运行环境版本已存在：{version}")
        old = self.current()
        pending = {
            "version": version,
            "staging": staging_path.name,
            "directory": version,
            "old": old,
            "started_at": datetime.now(timezone.utc).isoformat(),
        }
        self._atomic_json(self.pending_file, pending)
        stop_processes()
        if not wait_until_released():
            self.pending_file.unlink(missing_ok=True)
            raise RuntimeUpgradeError("后台进程或文件锁未在超时时间内释放")
        try:
            os.replace(staging_path, final_path)
            if not self_test(final_path):
                raise RuntimeUpgradeError("新运行环境自检失败")
            current = {
                "version": version,
                "directory": version,
                "activated_at": datetime.now(timezone.utc).isoformat(),
                "previous": old.get("version") if old else None,
            }
            self._atomic_json(self.current_file, current)
            self.pending_file.unlink(missing_ok=True)
        except Exception:
            # Keep a failed directory for diagnosis, but never point active runtime to it.
            if final_path.exists() and (old is None or old.get("directory") != version):
                failed = self.root / f"failed-{version}"
                if failed.exists():
                    shutil.rmtree(failed)
                try:
                    os.replace(final_path, failed)
                except OSError:
                    pass
            self.pending_file.unlink(missing_ok=True)
            raise
        if cleanup_old and old and old.get("directory") != version:
            old_path = self.root / str(old.get("directory", ""))
            if old_path.is_dir() and old_path.parent.resolve() == self.root.resolve():
                shutil.rmtree(old_path, ignore_errors=True)
        return current

    def recover(self) -> str:
        """Resolve an interrupted switch without selecting a half-installed runtime."""
        if not self.pending_file.exists():
            return "clean"
        try:
            pending = json.loads(self.pending_file.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            self.pending_file.unlink(missing_ok=True)
            return "discarded_invalid_marker"
        version = str(pending.get("directory", ""))
        final_path = self.root / version if version else None
        current = self.current()
        if current and current.get("directory") == version and final_path and final_path.is_dir():
            self.pending_file.unlink(missing_ok=True)
            return "completed"
        if final_path and final_path.exists():
            failed = self.root / f"interrupted-{version}"
            if failed.exists():
                shutil.rmtree(failed, ignore_errors=True)
            try:
                os.replace(final_path, failed)
            except OSError:
                pass
        staging_name = str(pending.get("staging", ""))
        if staging_name:
            staging_path = self.root / staging_name
            if staging_path.exists() and staging_path.parent.resolve() == self.root.resolve():
                shutil.rmtree(staging_path, ignore_errors=True)
        self.pending_file.unlink(missing_ok=True)
        return "rolled_back"

    def cleanup_staging(self) -> list[Path]:
        removed: list[Path] = []
        for directory in self.root.glob("staging-*"):
            if directory.is_dir():
                shutil.rmtree(directory, ignore_errors=True)
                removed.append(directory)
        return removed
