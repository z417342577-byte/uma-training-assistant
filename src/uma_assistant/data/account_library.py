from __future__ import annotations

import json
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from uma_assistant.domain.models import HallOfFameEntry, OwnedCharacterCard, OwnedSupportCard, RaceDefinition, RaceSchedulePreset
from uma_assistant.domain.serialization import dataclass_from_dict


@dataclass(slots=True)
class AccountLibraryPackage:
    package_version: str = ""
    characters: list[OwnedCharacterCard] = field(default_factory=list)
    support_cards: list[OwnedSupportCard] = field(default_factory=list)
    hall_of_fame: list[HallOfFameEntry] = field(default_factory=list)
    race_definitions: list[RaceDefinition] = field(default_factory=list)
    race_schedules: list[RaceSchedulePreset] = field(default_factory=list)

    def counts(self) -> dict[str, int]:
        return {
            "characters": len(self.characters),
            "support_cards": len(self.support_cards),
            "hall_of_fame": len(self.hall_of_fame),
            "race_definitions": len(self.race_definitions),
            "race_schedules": len(self.race_schedules),
        }


def _require_text(entry: dict[str, Any], key: str, context: str) -> str:
    value = str(entry.get(key, "")).strip()
    if not value:
        raise ValueError(f"{context} 缺少 {key}")
    return value


def load_account_library_package(path: str | Path, account_id: str) -> AccountLibraryPackage:
    file_path = Path(path)
    try:
        data = json.loads(file_path.read_text(encoding="utf-8-sig"))
    except (OSError, UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise ValueError(f"无法读取账号资料包：{file_path}") from exc
    if not isinstance(data, dict):
        raise ValueError("账号资料包根节点必须为对象")
    package = AccountLibraryPackage(package_version=str(data.get("package_version", "")))

    for index, entry in enumerate(data.get("characters", [])):
        context = f"characters[{index}]"
        item = dict(entry)
        item["account_id"] = account_id
        item["item_id"] = _require_text(entry, "item_id", context)
        item["display_name"] = _require_text(entry, "display_name", context)
        package.characters.append(dataclass_from_dict(OwnedCharacterCard, item))

    for index, entry in enumerate(data.get("support_cards", [])):
        context = f"support_cards[{index}]"
        item = dict(entry)
        item["account_id"] = account_id
        item["card_id"] = _require_text(entry, "card_id", context)
        item["display_name"] = _require_text(entry, "display_name", context)
        package.support_cards.append(dataclass_from_dict(OwnedSupportCard, item))

    for index, entry in enumerate(data.get("hall_of_fame", [])):
        context = f"hall_of_fame[{index}]"
        item = dict(entry)
        item["account_id"] = account_id
        item["entry_id"] = _require_text(entry, "entry_id", context)
        item["display_name"] = _require_text(entry, "display_name", context)
        package.hall_of_fame.append(dataclass_from_dict(HallOfFameEntry, item))

    for index, entry in enumerate(data.get("race_definitions", [])):
        context = f"race_definitions[{index}]"
        item = dict(entry)
        item["race_id"] = _require_text(entry, "race_id", context)
        item["display_name"] = _require_text(entry, "display_name", context)
        package.race_definitions.append(dataclass_from_dict(RaceDefinition, item))

    for index, entry in enumerate(data.get("race_schedules", [])):
        context = f"race_schedules[{index}]"
        item = dict(entry)
        item["preset_id"] = _require_text(entry, "preset_id", context)
        item["name"] = _require_text(entry, "name", context)
        package.race_schedules.append(dataclass_from_dict(RaceSchedulePreset, item))

    return package
