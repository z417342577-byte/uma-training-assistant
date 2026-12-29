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
        _print_json(
            {
                "app": APP_NAME,
                "version": VERSION,
                "python": sys.version,
                "os": platform.platform(),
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
    parser.print_help()
    return 2
