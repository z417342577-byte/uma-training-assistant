from __future__ import annotations

import os
import sys
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path


@dataclass(frozen=True, slots=True)
class AppPaths:
    root: Path
    application_root: Path | None = None

    @classmethod
    def for_application_root(cls, application_root: str | os.PathLike[str]) -> "AppPaths":
        base = Path(application_root).expanduser().resolve()
        return cls(root=base / "data", application_root=base)

    @classmethod
    def discover(
        cls,
        root: str | os.PathLike[str] | None = None,
        *,
        environ: Mapping[str, str] | None = None,
        module_file: str | os.PathLike[str] | None = None,
        executable: str | os.PathLike[str] | None = None,
        frozen: bool | None = None,
    ) -> "AppPaths":
        if root is not None:
            return cls(Path(root).expanduser().resolve())
        env = os.environ if environ is None else environ

        override = env.get("UMA_ASSISTANT_DATA_DIR")
        app_root_value = env.get("UMA_ASSISTANT_APP_ROOT")
        application_root = Path(app_root_value).expanduser().resolve() if app_root_value else None
        if override:
            return cls(Path(override).expanduser().resolve(), application_root)

        if application_root is not None:
            return cls.for_application_root(application_root)

        source_root_value = env.get("UMA_ASSISTANT_SOURCE_ROOT")
        if source_root_value:
            return cls.for_application_root(source_root_value)

        module_path = Path(module_file or __file__).expanduser().resolve()
        if len(module_path.parents) >= 4:
            checkout_root = module_path.parents[3]
            if (checkout_root / "pyproject.toml").is_file() and (checkout_root / "src").is_dir():
                return cls.for_application_root(checkout_root)

        is_frozen = bool(getattr(sys, "frozen", False) if frozen is None else frozen)
        executable_path = Path(executable or sys.executable).expanduser().resolve()
        for parent in executable_path.parents:
            if parent.name.casefold() == "runtime":
                return cls.for_application_root(parent.parent)
        if is_frozen:
            return cls.for_application_root(executable_path.parent)

        local = env.get("LOCALAPPDATA")
        if local:
            base = Path(local) / "UmaTrainingAssistant"
            return cls(base / "data", base)
        base = Path.home() / ".uma-training-assistant"
        return cls(base / "data", base)

    @property
    def database_file(self) -> Path:
        return self.root / "uma-assistant.sqlite3"

    @property
    def logs_dir(self) -> Path:
        return self.root / "logs"

    @property
    def screenshots_dir(self) -> Path:
        return self.root / "screenshots"

    @property
    def reports_dir(self) -> Path:
        return self.root / "reports"

    @property
    def cache_dir(self) -> Path:
        return self.root / "cache"

    @property
    def runtime_dir(self) -> Path:
        return (self.application_root or self.root) / "runtime"

    @property
    def shared_assets_dir(self) -> Path:
        return self.root / "shared" / "assets-pack"

    @property
    def shared_icon_index_file(self) -> Path:
        return self.root / "shared" / "icon-index" / "fingerprints.json"

    @property
    def exports_dir(self) -> Path:
        return self.root / "exports"

    def ensure(self) -> "AppPaths":
        for directory in (
            self.root,
            self.logs_dir,
            self.screenshots_dir,
            self.reports_dir,
            self.cache_dir,
            self.runtime_dir,
            self.shared_assets_dir,
            self.shared_icon_index_file.parent,
            self.exports_dir,
        ):
            directory.mkdir(parents=True, exist_ok=True)
        return self
