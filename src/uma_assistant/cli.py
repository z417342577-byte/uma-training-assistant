from __future__ import annotations

import argparse
import json
import platform
import sys
from pathlib import Path

from uma_assistant.service import AppService
from uma_assistant.domain.serialization import to_primitive
from uma_assistant.version import APP_NAME, VERSION


def _print_json(value) -> None:
    print(json.dumps(to_primitive(value), ensure_ascii=False, indent=2, default=str))


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="uma-assistant", description=f"{APP_NAME} {VERSION}")
    sub = parser.add_subparsers(dest="command")
    sub.add_parser("ui", help="启动桌面界面")
    sub.add_parser("doctor", help="检查本地数据库、数据目录和设备后端")
    sub.add_parser("devices", help="列出已注册的平台后端")
    devices_scan = sub.add_parser("scan-devices", help="刷新某个后端的设备")
    devices_scan.add_argument("backend_id")
    accounts = sub.add_parser("accounts", help="账号管理")
    accounts_sub = accounts.add_subparsers(dest="account_command")
    account_add = accounts_sub.add_parser("add")
    account_add.add_argument("name")
    accounts_sub.add_parser("list")
    tasks = sub.add_parser("tasks", help="查看多轮任务")
    tasks_sub = tasks.add_subparsers(dest="task_command")
    tasks_sub.add_parser("list")
    catalog = sub.add_parser("catalog", help="目录包预览与导入")
    catalog_sub = catalog.add_subparsers(dest="catalog_command")
    preview = catalog_sub.add_parser("preview")
    preview.add_argument("package")
    importer = catalog_sub.add_parser("import")
    importer.add_argument("package")
    importer.add_argument("--confirm", action="store_true")
    catalog_sub.add_parser("status")
    visual_index = sub.add_parser("visual-index", help="本地图标与卡面指纹索引")
    visual_index_sub = visual_index.add_subparsers(dest="visual_index_command")
    visual_index_sub.add_parser("status")
    visual_rebuild = visual_index_sub.add_parser("rebuild")
    visual_rebuild.add_argument("--account", default="")
    visual_query = visual_index_sub.add_parser("query")
    visual_query.add_argument("image")
    visual_query.add_argument("--limit", type=int, default=5)
    visual_query.add_argument("--min-similarity", type=float, default=0.0)
    visual_build = visual_index_sub.add_parser("build")
    visual_build.add_argument("manifest")
    visual_build.add_argument("--output", default="")
    visual_build.add_argument("--merge", action="store_true")
    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    if args.command in (None, "ui"):
        from uma_assistant.ui import DesktopApp

        app = DesktopApp()
        app.mainloop()
        return 0
    service = AppService()
    if args.command == "doctor":
        from uma_assistant.recognition.image_analysis import image_dependency_versions

        _print_json(
            {
                "app": APP_NAME,
                "version": VERSION,
                "python": sys.version,
                "os": platform.platform(),
                "image_dependencies": image_dependency_versions(),
                "dashboard": service.dashboard(),
                "backends": service.list_backends(),
            }
        )
        return 0
    if args.command == "devices":
        _print_json(service.list_backends())
        return 0
    if args.command == "scan-devices":
        _print_json(service.refresh_devices(args.backend_id))
        return 0
    if args.command == "accounts":
        if args.account_command == "add":
            identifier = service.accounts.create(args.name)
            _print_json({"account_id": identifier})
        else:
            _print_json(service.accounts.list())
        return 0
    if args.command == "tasks":
        _print_json(service.tasks.list())
        return 0
    if args.command == "catalog":
        if args.catalog_command == "preview":
            from uma_assistant.data.catalog import load_catalog_package

            package = load_catalog_package(Path(args.package))
            _print_json(service.catalog.preview(package).as_dict())
        elif args.catalog_command == "import":
            diff = service.import_catalog_package(args.package, confirm=args.confirm)
            _print_json(diff.as_dict())
        else:
            _print_json({"active": service.catalog.active_version(), "counts": service.catalog.counts(), "versions": service.catalog.versions()})
        return 0
    if args.command == "visual-index":
        from uma_assistant.recognition.image_analysis import VisualFingerprintIndex

        if args.visual_index_command == "rebuild":
            _print_json(service.rebuild_library_fingerprint_index(args.account or None))
            return 0
        index = service.visual_fingerprint_index()
        if args.visual_index_command == "query":
            _print_json(index.query(args.image, limit=args.limit, min_similarity=args.min_similarity))
            return 0
        if args.visual_index_command == "build":
            manifest_path = Path(args.manifest).resolve()
            manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
            if args.merge:
                index = index
            else:
                index = VisualFingerprintIndex()
            entries = manifest.get("entries", manifest) if isinstance(manifest, dict) else manifest
            if isinstance(entries, dict):
                rows = [(str(key), value) for key, value in entries.items()]
            else:
                rows = [(str(item["key"]), item) for item in entries]
            added = 0
            for key, value in rows:
                if not isinstance(value, dict) or not value.get("image"):
                    continue
                image_path = Path(value["image"])
                if not image_path.is_absolute():
                    image_path = manifest_path.parent / image_path
                index.add_image(
                    key,
                    image_path,
                    label=str(value.get("label", "")),
                    metadata=dict(value.get("metadata") or {}),
                )
                added += 1
            output = Path(args.output).resolve() if args.output else service.paths.shared_icon_index_file
            index.save(output)
            _print_json({"added": added, "total": len(index.entries), "path": str(output)})
            return 0
        _print_json(
            {
                "path": str(service.paths.shared_icon_index_file),
                "exists": service.paths.shared_icon_index_file.is_file(),
                "entries": len(index.entries),
            }
        )
        return 0
    parser.print_help()
    return 2
