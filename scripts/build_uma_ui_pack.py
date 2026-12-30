from __future__ import annotations

import argparse
import json
import subprocess
from datetime import datetime, timezone
from pathlib import Path

from uma_assistant.runtime.resources import bundled_crop_script


TEMPLATES = [
    ("Common.MenuTitle", "home_menu_open.png", (0.658, 0.039, 0.104, 0.045), "home_menu", "菜单标题"),
    ("Menu.HeldItemsButton", "home_menu_open.png", (0.563, 0.139, 0.142, 0.069), "home_menu", "持有物/变换"),
    ("Menu.ProfileButton", "home_menu_open.png", (0.715, 0.139, 0.142, 0.069), "home_menu", "资料/训练员名片"),
    ("Menu.TrainerAbilityButton", "home_menu_open.png", (0.715, 0.43, 0.142, 0.074), "home_menu", "训练员能力"),
    ("TrainingMenu.FormationEntry", "training_formation_menu.png", (0.139, 0.93, 0.046, 0.065), "home", "强化编成入口"),
    ("TrainingMenu.UmaButton", "training_formation_menu.png", (0.162, 0.595, 0.127, 0.156), "training_menu", "育成马娘"),
    ("TrainingMenu.SupportCardsButton", "training_formation_menu.png", (0.297, 0.595, 0.121, 0.156), "training_menu", "支援卡"),
    ("TrainingMenu.HallButton", "training_formation_menu.png", (0.162, 0.764, 0.127, 0.131), "training_menu", "殿堂入马娘"),
    ("TrainingMenu.InheritanceButton", "training_formation_menu.png", (0.297, 0.764, 0.121, 0.131), "training_menu", "继承专用马娘"),
    ("TrainingMenu.UmaListUnlockButton", "training_formation_submenu.png", (0.29, 0.643, 0.12, 0.08), "training_uma_menu", "一览/解放"),
    ("SupportMenu.FormationButton", "support_card_menu.png", (0.164, 0.642, 0.125, 0.088), "support_menu", "支援卡编成"),
    ("SupportMenu.ListButton", "support_card_menu.png", (0.164, 0.734, 0.125, 0.075), "support_menu", "支援卡一览"),
    ("HallMenu.ListButton", "hall_menu.png", (0.163, 0.588, 0.249, 0.087), "hall_menu", "殿堂入马娘一览"),
    ("SupportCardList.Title", "support_card_list_full.png", (0.078, 0.028, 0.19, 0.052), "support_list", "支援卡一览标题"),
    ("SupportCardList.FilterBar", "support_card_list_full.png", (0.14, 0.757, 0.31, 0.042), "support_list", "持有数/筛选/排序栏"),
    ("CharacterList.Title", "character_list_top.png", (0.085, 0.025, 0.18, 0.055), "character_list", "育成马娘一览标题"),
    ("CharacterList.FilterBar", "character_list_top.png", (0.14, 0.75, 0.31, 0.05), "character_list", "筛选/入手顺序栏"),
    ("HallList.Title", "hall_list.png", (0.085, 0.025, 0.18, 0.055), "hall_list", "殿堂入马娘一览标题"),
    ("HallList.FilterBar", "hall_list.png", (0.13, 0.755, 0.31, 0.05), "hall_list", "登录数/筛选栏"),
    ("Common.ListBackButton", "support_card_list_full.png", (0.082, 0.806, 0.052, 0.059), "list", "返回按钮"),
    ("SupportCardDetail.Title", "support_card_detail.png", (0.125, 0.052, 0.318, 0.044), "support_detail", "支援卡详情标题"),
    ("SupportCardDetail.NextArrow", "support_card_detail.png", (0.418, 0.195, 0.022, 0.055), "support_detail", "下一张箭头"),
    ("SupportCardDetail.CloseButton", "support_card_detail.png", (0.213, 0.878, 0.13, 0.06), "support_detail", "关闭按钮"),
    ("Profile.Title", "profile.png", (0.079, 0.029, 0.113, 0.034), "profile", "个人资料标题"),
    ("DisplaySettings.Title", "support_display_sort.png", (0.24, 0.055, 0.1, 0.04), "display_settings", "显示设置标题"),
    ("DisplaySettings.SortTab", "support_display_sort.png", (0.135, 0.108, 0.15, 0.045), "display_settings", "排序页签"),
    ("DisplaySettings.FilterTab", "support_display_filter_top.png", (0.286, 0.108, 0.15, 0.045), "display_settings", "筛选页签"),
    ("DisplaySettings.CancelButton", "support_display_sort.png", (0.157, 0.882, 0.127, 0.058), "display_settings", "取消按钮"),
    ("DisplaySettings.OkButton", "support_display_sort.png", (0.296, 0.882, 0.126, 0.058), "display_settings", "OK按钮"),
    ("DisplaySettings.ResetButton", "support_display_filter_top.png", (0.30, 0.826, 0.14, 0.042), "display_settings", "重置筛选"),
    ("Items.Title", "items_consumption.png", (0.079, 0.034, 0.113, 0.032), "items", "持有物/变换标题"),
    ("Items.ConsumptionTab", "items_consumption.png", (0.138, 0.086, 0.079, 0.042), "items", "消费道具页签"),
    ("Item.Toughness30", "items_consumption.png", (0.148, 0.365, 0.038, 0.085), "items", "タフネス30（TP 恢复 30）"),
]

POINTS = {
    "home.menu_button": [0.955, 0.90],
    "home.bottom_button": [0.287, 0.955],
    "home.held_items_button": [0.62, 0.145],
    "home.profile_button": [0.79, 0.145],
    "home.trainer_ability_button": [0.79, 0.42],
    "home.formation_entry": [0.17, 0.955],
    "training.uma_button": [0.235, 0.61],
    "training.support_button": [0.38, 0.61],
    "training.hall_button": [0.235, 0.83],
    "training.inheritance_button": [0.38, 0.83],
    "support_menu.formation_button": [0.235, 0.655],
    "support_menu.list_button": [0.235, 0.772],
    "hall_menu.list_button": [0.30, 0.635],
    "support_list.first_card": [0.17, 0.165],
    "support_list.scroll": [0.28, 0.65],
    "support_list.back": [0.12, 0.85],
    "support_detail.next_arrow": [0.429, 0.201],
    "support_detail.close": [0.276, 0.923],
    "character_list.scroll_start": [0.28, 0.68],
    "character_list.scroll_end": [0.28, 0.36],
    "inventory.scroll": [0.28, 0.65],
    "display_settings.cancel": [0.21, 0.92],
    "display_settings.ok": [0.36, 0.92],
    "display_settings.reset": [0.36, 0.84],
    "items.back": [0.12, 0.85],
}

BOXES = {
    "support_list.grid": [0.11, 0.08, 0.37, 0.73],
    "character_list.grid": [0.13, 0.08, 0.31, 0.67],
    "hall_list.grid": [0.13, 0.08, 0.31, 0.68],
    "support_detail.info": [0.115, 0.04, 0.36, 0.90],
    "support_detail.crop": [0.115, 0.04, 0.36, 0.90],
    "support_detail.art": [0.14, 0.11, 0.105, 0.21],
    "profile.trainer_id": [0.255, 0.285, 0.12, 0.04],
    "profile.trainer_name": [0.22, 0.05, 0.11, 0.085],
    "display_settings.dialog": [0.13, 0.05, 0.32, 0.93],
    "items.list": [0.14, 0.15, 0.30, 0.68],
}

PORTRAIT_REQUIRED_TEMPLATES = {
    "Common.MenuTitle",
    "Menu.ProfileButton",
    "TrainingMenu.FormationEntry",
    "TrainingMenu.SupportCardsButton",
    "SupportMenu.ListButton",
    "SupportCardList.Title",
    "SupportCardDetail.Title",
    "SupportCardDetail.NextArrow",
    "SupportCardDetail.CloseButton",
    "Profile.Title",
}

PORTRAIT_REQUIRED_POINTS = {
    "home.menu_button",
    "home.bottom_button",
    "home.profile_button",
    "home.formation_entry",
    "training.support_button",
    "support_menu.list_button",
    "support_list.first_card",
    "support_list.back",
    "support_detail.next_arrow",
    "support_detail.close",
    "character_list.scroll_start",
    "character_list.scroll_end",
    "inventory.scroll",
}

PORTRAIT_REQUIRED_BOXES = {
    "support_detail.crop",
    "support_detail.art",
}


def _safe_json(path: Path, data: dict) -> None:
    path.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")


def _load_layout_config(path: str | Path) -> tuple[list[tuple], dict, dict]:
    config_path = Path(path).resolve()
    data = json.loads(config_path.read_text(encoding="utf-8"))
    raw_templates = data.get("templates", [])
    templates: list[tuple] = []
    if isinstance(raw_templates, dict):
        for name, entry in raw_templates.items():
            templates.append(
                (
                    str(name),
                    str(entry["source"]),
                    tuple(float(value) for value in entry["box"]),
                    str(entry.get("page", "")),
                    str(entry.get("description", "")),
                )
            )
    else:
        for entry in raw_templates:
            templates.append(
                (
                    str(entry["name"]),
                    str(entry["source"]),
                    tuple(float(value) for value in entry["box"]),
                    str(entry.get("page", "")),
                    str(entry.get("description", "")),
                )
            )
    points = {str(key): [float(value[0]), float(value[1])] for key, value in (data.get("points") or {}).items()}
    boxes = {
        str(key): [float(value[0]), float(value[1]), float(value[2]), float(value[3])]
        for key, value in (data.get("boxes") or {}).items()
    }
    return templates, points, boxes


def main() -> int:
    parser = argparse.ArgumentParser(description="Build Uma Musume local UI recognition asset pack")
    parser.add_argument("--capture-dir", default="data/reference-captures/uma")
    parser.add_argument("--output-root", default="data/shared/assets-pack")
    parser.add_argument("--version", default="2026.12.29.1")
    parser.add_argument("--display-mode", choices=("landscape", "portrait"), default="landscape")
    parser.add_argument("--layout-config", default="")
    args = parser.parse_args()
    templates = TEMPLATES
    points = POINTS
    boxes = BOXES
    if args.layout_config:
        templates, points, boxes = _load_layout_config(args.layout_config)
    elif args.display_mode == "portrait":
        raise SystemExit("竖屏素材包必须通过 --layout-config 提供独立的模板裁剪框、点位和区域")
    if args.display_mode == "portrait":
        missing_templates = sorted(PORTRAIT_REQUIRED_TEMPLATES - {item[0] for item in templates})
        missing_points = sorted(PORTRAIT_REQUIRED_POINTS - set(points))
        missing_boxes = sorted(PORTRAIT_REQUIRED_BOXES - set(boxes))
        if missing_templates or missing_points or missing_boxes:
            raise SystemExit(
                "竖屏素材包缺少必要标定；"
                f"模板={missing_templates or '无'}，点位={missing_points or '无'}，区域={missing_boxes or '无'}"
            )
    capture_dir = Path(args.capture_dir).resolve()
    folder_name = f"uma-ui-{args.version}" if args.display_mode == "landscape" else f"uma-ui-{args.version}-{args.display_mode}"
    output = Path(args.output_root).resolve() / folder_name
    templates_dir = output / "templates"
    templates_dir.mkdir(parents=True, exist_ok=True)
    for stale in templates_dir.glob("*.png"):
        stale.unlink()
    crop_script = bundled_crop_script()
    if crop_script is None:
        raise SystemExit("缺少 crop_image.ps1")
    template_index = {}
    for name, source_name, box, page, description in templates:
        source = capture_dir / source_name
        if not source.is_file():
            print(f"skip missing source: {source_name} -> {name}")
            continue
        relative = f"templates/{name}.png"
        target = output / relative
        completed = subprocess.run(
            [
                "powershell.exe", "-NoLogo", "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", str(crop_script),
                "-InputPath", str(source), "-OutputPath", str(target),
                "-X", str(box[0]), "-Y", str(box[1]), "-Width", str(box[2]), "-Height", str(box[3]),
            ],
            capture_output=True,
            check=False,
        )
        if completed.returncode != 0 or not target.is_file():
            raise SystemExit(f"裁剪失败：{name}: {completed.stderr.decode('utf-8', errors='replace')}")
        template_index[name] = {
            "file": relative,
            "page": page,
            "description": description,
            "method": "template",
            "threshold": 0.84,
            "region": list(box),
            "source": source_name,
        }
    template_data = {
        "schema": "uma.ui.templates.v1",
        "display_mode": args.display_mode,
        "coordinate_space": "normalized_game_client",
        "templates": template_index,
        "points": points,
        "boxes": boxes,
    }
    _safe_json(output / "templates.json", template_data)
    _safe_json(
        output / "layout.json",
        {"schema": "uma.ui.layout.v1", "display_mode": args.display_mode, "points": points, "boxes": boxes},
    )
    manifest = {
        "schema": "uma.ui.pack.v1",
        "pack_version": args.version,
        "client": "UmamusumePrettyDerby_Jpn",
        "display_mode": args.display_mode,
        "calibrated": True,
        "built_at": datetime.now(timezone.utc).isoformat(),
        "counts": {"templates": len(template_index), "points": len(points), "boxes": len(boxes)},
        "usage": "local_recognition_only",
        "redistribution": "Game-derived image crops require rights-holder permission before redistribution.",
    }
    _safe_json(output / "manifest.json", manifest)
    (output / "README.md").write_text(
        "# Uma UI recognition pack\n\n"
        f"Display mode: `{args.display_mode}`.\n\n"
        "Generated locally from project-owned game captures for the assistant's account registration, "
        "inventory scan, formation navigation, filter settings and stamina recovery flows. "
        "Only the TP recovery item Toughness 30 is included; RP race points and unrelated inventory items are excluded.\n\n"
        "- `templates.json`: template index, normalized points and regions.\n"
        "- `layout.json`: click points and stable regions.\n"
        "- `templates/`: cropped recognition templates.\n\n"
        "Do not commit this directory or redistribute game-derived crops without permission.\n",
        encoding="utf-8",
    )
    print(f"built {output} ({len(template_index)} templates)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
