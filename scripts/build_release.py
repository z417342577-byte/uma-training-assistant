from __future__ import annotations

import argparse
import hashlib
import json
import os
import shutil
import zipfile
from pathlib import Path


def sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        while chunk := handle.read(1024 * 1024):
            digest.update(chunk)
    return digest.hexdigest()


def zip_directory(source: Path, target: Path) -> None:
    target.parent.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(target, "w", compression=zipfile.ZIP_DEFLATED, compresslevel=9) as archive:
        for path in sorted(source.rglob("*")):
            if path.is_file():
                archive.write(path, path.relative_to(source).as_posix())


def main() -> int:
    parser = argparse.ArgumentParser(description="构建运行时组件包和发布清单")
    parser.add_argument("--artifact-dir", required=True)
    parser.add_argument("--version", required=True)
    parser.add_argument("--base-url", required=True)
    parser.add_argument("--output-dir", default="release")
    parser.add_argument("--executable", default="uma-assistant.exe")
    parser.add_argument("--selftest-file", action="append", dest="selftest_files")
    parser.add_argument("--launch-executable")
    parser.add_argument("--launch-arg", action="append", dest="launch_args")
    parser.add_argument("--relative-urls", action="store_true")
    args = parser.parse_args()
    artifact_dir = Path(args.artifact_dir).resolve()
    if not (artifact_dir / args.executable).exists():
        raise SystemExit(f"缺少构建入口：{artifact_dir / args.executable}")
    output_dir = Path(args.output_dir).resolve()
    output_dir.mkdir(parents=True, exist_ok=True)
    archive = output_dir / f"app-runtime-{args.version}.zip"
    zip_directory(artifact_dir, archive)
    digest = sha256(archive)
    selftest_files = args.selftest_files or [args.executable]
    launch_executable = args.launch_executable or args.executable
    component_url = archive.name if args.relative_urls else args.base_url.rstrip("/") + "/" + archive.name
    manifest = {
        "schema": 1,
        "app_version": args.version,
        "components": [
            {
                "id": "app-runtime",
                "version": args.version,
                "url": component_url,
                "sha256": digest,
                "size": archive.stat().st_size,
                "selftest_files": selftest_files,
                "launch": {"executable": launch_executable, "arguments": args.launch_args or []},
            }
        ],
    }
    manifest_path = output_dir / "release-manifest.json"
    manifest_path.write_text(json.dumps(manifest, ensure_ascii=False, indent=2), encoding="utf-8")
    checksums = [
        f"{digest}  {archive.name}",
        f"{sha256(manifest_path)}  {manifest_path.name}",
    ]
    (output_dir / "SHA256SUMS.txt").write_text("\n".join(checksums) + "\n", encoding="utf-8")
    print(f"runtime archive: {archive}")
    print(f"manifest: {manifest_path}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
