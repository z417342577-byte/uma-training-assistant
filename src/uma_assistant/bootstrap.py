from __future__ import annotations

import argparse
import hashlib
import json
import os
import shutil
import subprocess
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
import zipfile
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from uma_assistant.runtime.upgrade import RuntimeManager, RuntimeUpgradeError


class BootstrapError(RuntimeError):
    pass


@dataclass(slots=True)
class LaunchSpec:
    executable: str
    arguments: list[str] = field(default_factory=list)


@dataclass(slots=True)
class ComponentSpec:
    component_id: str
    version: str
    url: str
    sha256: str
    size: int
    selftest_files: list[str] = field(default_factory=lambda: ["uma-assistant.exe"])
    launch: LaunchSpec | None = None


@dataclass(slots=True)
class ReleaseManifest:
    schema: int
    app_version: str
    components: list[ComponentSpec]


def _url_bytes(source: str, timeout: float = 30.0) -> bytes:
    parsed = urllib.parse.urlparse(source)
    if parsed.scheme in ("http", "https", "file"):
        with urllib.request.urlopen(source, timeout=timeout) as response:
            return response.read()
    path = Path(source)
    if not path.exists():
        raise BootstrapError(f"清单不存在：{source}")
    return path.read_bytes()


def load_release_manifest(source: str) -> ReleaseManifest:
    try:
        raw = _url_bytes(source)
        data = json.loads(raw.decode("utf-8-sig"))
    except (OSError, UnicodeDecodeError, json.JSONDecodeError, urllib.error.URLError) as exc:
        raise BootstrapError(f"无法读取发布清单：{exc}") from exc
    if data.get("schema") != 1:
        raise BootstrapError("不支持的发布清单 schema")
    components: list[ComponentSpec] = []
    for entry in data.get("components", []):
        launch_data = entry.get("launch")
        launch = LaunchSpec(str(launch_data["executable"]), [str(item) for item in launch_data.get("arguments", [])]) if launch_data else None
        components.append(
            ComponentSpec(
                component_id=str(entry["id"]),
                version=str(entry["version"]),
                url=str(entry["url"]),
                sha256=str(entry["sha256"]).lower(),
                size=int(entry["size"]),
                selftest_files=[str(item) for item in entry.get("selftest_files", ["uma-assistant.exe"])],
                launch=launch,
            )
        )
    if not components:
        raise BootstrapError("发布清单没有可安装组件")
    return ReleaseManifest(int(data["schema"]), str(data.get("app_version", "")), components)


def sha256_file(path: str | Path, chunk_size: int = 1024 * 1024) -> str:
    digest = hashlib.sha256()
    with Path(path).open("rb") as handle:
        while chunk := handle.read(chunk_size):
            digest.update(chunk)
    return digest.hexdigest()


class BootstrapInstaller:
    def __init__(
        self,
        install_root: str | Path,
        *,
        progress: Callable[[str, int | None], None] | None = None,
    ) -> None:
        self.install_root = Path(install_root).resolve()
        self.cache_dir = self.install_root / "cache" / "components"
        self.runtime_root = self.install_root / "runtime"
        self.cache_dir.mkdir(parents=True, exist_ok=True)
        self.runtime_root.mkdir(parents=True, exist_ok=True)
        self.runtime = RuntimeManager(self.runtime_root)
        self.progress = progress or (lambda _message, _percent: None)

    def component_archive(self, component: ComponentSpec) -> Path:
        return self.cache_dir / f"{component.component_id}-{component.version}-{component.sha256[:12]}.zip"

    def download_component(self, component: ComponentSpec, *, retries: int = 3) -> Path:
        target = self.component_archive(component)
        if target.exists() and target.stat().st_size == component.size and sha256_file(target) == component.sha256:
            self.progress(f"使用缓存组件 {component.component_id} {component.version}", 100)
            return target
        last_error: Exception | None = None
        for attempt in range(1, retries + 1):
            temporary = target.with_suffix(target.suffix + ".part")
            try:
                existing = temporary.stat().st_size if temporary.exists() else 0
                headers = {"User-Agent": "UmaTrainingAssistantBootstrap/0.1"}
                if existing and existing < component.size:
                    headers["Range"] = f"bytes={existing}-"
                request = urllib.request.Request(component.url, headers=headers)
                with urllib.request.urlopen(request, timeout=30) as response:
                    mode = "ab" if existing and getattr(response, "status", 200) == 206 else "wb"
                    with temporary.open(mode) as output:
                        while chunk := response.read(1024 * 256):
                            output.write(chunk)
                if temporary.stat().st_size != component.size:
                    raise BootstrapError("组件大小与清单不一致")
                if sha256_file(temporary) != component.sha256:
                    temporary.unlink(missing_ok=True)
                    raise BootstrapError("组件 SHA-256 校验失败")
                os.replace(temporary, target)
                self.progress(f"已下载并校验 {component.component_id} {component.version}", 100)
                return target
            except (OSError, urllib.error.URLError, BootstrapError) as exc:
                last_error = exc
                self.progress(f"下载失败（{attempt}/{retries}）：{exc}", None)
                if attempt < retries:
                    time.sleep(min(attempt, 3))
        raise BootstrapError(f"组件下载失败：{component.component_id}：{last_error}")

    @staticmethod
    def extract_zip_safely(archive: Path, destination: Path) -> None:
        destination = destination.resolve()
        with zipfile.ZipFile(archive) as package:
            for member in package.infolist():
                target = (destination / member.filename).resolve()
                if destination != target and destination not in target.parents:
                    raise BootstrapError(f"压缩包包含非法路径：{member.filename}")
                if member.is_dir():
                    target.mkdir(parents=True, exist_ok=True)
                    continue
                target.parent.mkdir(parents=True, exist_ok=True)
                with package.open(member) as source, target.open("wb") as output:
                    shutil.copyfileobj(source, output)

    def install_component(self, component: ComponentSpec) -> dict[str, Any]:
        existing = self.runtime.current()
        if existing and existing.get("version") == component.version:
            existing_dir = self.runtime.version_dir(component.version)
            if all((existing_dir / name).exists() for name in component.selftest_files):
                self.progress(f"运行环境 {component.version} 已安装", 100)
                return existing
        archive = self.download_component(component)
        staging = self.runtime.create_staging(f"{component.component_id}-{component.version}")
        self.extract_zip_safely(archive, staging)
        self.progress(f"正在校验运行环境 {component.version}", None)

        def self_test(path: Path) -> bool:
            return all((path / name).exists() for name in component.selftest_files)

        self.progress(f"正在切换运行环境 {component.version}", None)
        return self.runtime.install(
            component.version,
            staging,
            stop_processes=lambda: None,  # the bootstrap owns no worker process
            wait_until_released=lambda: True,
            self_test=self_test,
            cleanup_old=False,
        )

    def install(self, manifest: ReleaseManifest) -> dict[str, Any]:
        current: dict[str, Any] | None = None
        for component in manifest.components:
            self.progress(f"安装组件 {component.component_id} {component.version}", 0)
            current = self.install_component(component)
        if current is None:
            raise BootstrapError("没有安装任何组件")
        return current

    def launch(self, manifest: ReleaseManifest) -> subprocess.Popen:
        current = self.runtime.current()
        if current is None:
            raise BootstrapError("运行环境尚未安装")
        component = next((item for item in manifest.components if item.version == current.get("version")), None)
        if component is None or component.launch is None:
            raise BootstrapError("发布清单缺少启动配置")
        executable = self.runtime.version_dir(str(current["directory"])) / component.launch.executable
        if not executable.exists():
            raise BootstrapError(f"程序入口不存在：{executable}")
        creationflags = 0x00000008 if os.name == "nt" else 0  # DETACHED_PROCESS
        environment = os.environ.copy()
        environment["PYTHONPATH"] = str(self.runtime.version_dir(str(current["directory"])) / "app")
        environment["UMA_ASSISTANT_APP_ROOT"] = str(self.install_root)
        environment["UMA_ASSISTANT_DATA_DIR"] = str(self.install_root / "data")
        return subprocess.Popen(
            [str(executable), *component.launch.arguments],
            cwd=executable.parent,
            env=environment,
            creationflags=creationflags,
        )


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="赛马娘育成助手轻量引导安装器")
    parser.add_argument("--manifest", required=True, help="发布清单 URL 或本地路径")
    parser.add_argument("--install-root", default=str(Path.home() / "AppData/Local/Programs/UmaTrainingAssistant"))
    parser.add_argument("--check-only", action="store_true")
    parser.add_argument("--no-launch", action="store_true")
    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    installer = BootstrapInstaller(args.install_root, progress=lambda message, _percent: print(message, flush=True))
    try:
        manifest = load_release_manifest(args.manifest)
        current = installer.install(manifest)
        print(f"运行环境 {current['version']} 已就绪", flush=True)
        if not args.check_only and not args.no_launch:
            installer.launch(manifest)
        return 0
    except (BootstrapError, RuntimeUpgradeError, OSError) as exc:
        print(f"安装失败：{exc}", file=sys.stderr, flush=True)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
