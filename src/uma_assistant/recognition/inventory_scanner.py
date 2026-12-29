from __future__ import annotations

import hashlib
import time
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from uma_assistant.devices.base import NormalizedPoint
from uma_assistant.runtime.screenshots import save_bgra_png


SCAN_SPECS: dict[str, dict[str, Any]] = {
    "support_cards": {
        "page_type": "support_card_list",
        "entries_key": "support_cards",
        "title": "支援卡库存列表",
        "fields": "card_id（可为空）、display_name、rarity、card_type、level、limit_break、fingerprint",
    },
    "characters": {
        "page_type": "character_list",
        "entries_key": "characters",
        "title": "马娘卡库存列表",
        "fields": "item_id（可为空）、display_name、rarity、variant、limit_break、fingerprint",
    },
    "hall_of_fame": {
        "page_type": "hall_of_fame_list",
        "entries_key": "hall_of_fame",
        "title": "殿堂马娘列表",
        "fields": "entry_id（可为空）、display_name、variant、rank、rating、scenario、fingerprint",
    },
}


@dataclass(slots=True)
class InventoryScanResult:
    scan_type: str
    account_id: str
    records: list[dict[str, Any]] = field(default_factory=list)
    screens: int = 0
    stopped_reason: str = ""
    success: bool = True
    warnings: list[str] = field(default_factory=list)
    screenshots: list[str] = field(default_factory=list)
    started_at: str = field(default_factory=lambda: datetime.now(timezone.utc).isoformat())
    finished_at: str = ""


class InventoryScanError(RuntimeError):
    pass


class VisionInventoryScanner:
    def __init__(
        self,
        llm_client,
        *,
        max_screens: int = 30,
        no_new_limit: int = 2,
        settle_seconds: float = 1.2,
        model_name: str = "",
    ) -> None:
        self.llm_client = llm_client
        self.max_screens = max(1, int(max_screens))
        self.no_new_limit = max(1, int(no_new_limit))
        self.settle_seconds = max(0.0, float(settle_seconds))
        self.model_name = model_name

    @staticmethod
    def _int(value: Any, default: int = 0) -> int:
        try:
            return int(value)
        except (TypeError, ValueError):
            return default

    @staticmethod
    def _generated_id(scan_type: str, entry: dict[str, Any]) -> str:
        basis = "|".join(
            [
                scan_type,
                str(entry.get("display_name", "")),
                str(entry.get("rarity", "")),
                str(entry.get("variant", "")),
                str(entry.get("card_type", "")),
            ]
        )
        return f"scan_{scan_type}_{hashlib.sha1(basis.encode('utf-8')).hexdigest()[:12]}"

    def _normalize_entry(self, scan_type: str, entry: dict[str, Any]) -> dict[str, Any] | None:
        name = "".join(str(entry.get("display_name", "")).split())
        if not name or len(name) > 80:
            return None
        common = {
            "display_name": name,
            "rarity": str(entry.get("rarity", "")).strip(),
            "fingerprint": str(entry.get("fingerprint", "")).strip(),
            "metadata": {
                "source": "vision_inventory_scan",
                "scanned_at": datetime.now(timezone.utc).isoformat(),
                "model": self.model_name,
            },
        }
        if scan_type == "support_cards":
            return {
                **common,
                "card_id": str(entry.get("card_id", "")).strip() or self._generated_id(scan_type, entry),
                "card_type": str(entry.get("card_type", "")).strip(),
                "level": max(0, self._int(entry.get("level"))),
                "limit_break": max(0, self._int(entry.get("limit_break"))),
            }
        if scan_type == "characters":
            return {
                **common,
                "item_id": str(entry.get("item_id", "")).strip() or self._generated_id(scan_type, entry),
                "variant": str(entry.get("variant", "")).strip(),
                "limit_break": max(0, self._int(entry.get("limit_break"))),
            }
        if scan_type == "hall_of_fame":
            return {
                **common,
                "entry_id": str(entry.get("entry_id", "")).strip() or self._generated_id(scan_type, entry),
                "variant": str(entry.get("variant", "")).strip(),
                "rank": str(entry.get("rank", "")).strip(),
                "rating": max(0, self._int(entry.get("rating"))),
                "scenario": str(entry.get("scenario", "")).strip(),
            }
        return None

    @staticmethod
    def _identity(scan_type: str, entry: dict[str, Any]) -> str:
        if scan_type == "support_cards":
            return "|".join([entry["display_name"], entry.get("rarity", ""), entry.get("card_type", "")])
        if scan_type == "characters":
            return "|".join([entry["display_name"], entry.get("rarity", ""), entry.get("variant", "")])
        return "|".join([entry["display_name"], entry.get("variant", ""), entry.get("rank", ""), str(entry.get("rating", 0))])

    def _prompt(self, scan_type: str) -> tuple[str, str]:
        spec = SCAN_SPECS[scan_type]
        system = (
            "你是《赛马娘》日语客户端的库存列表视觉抽取器。只读取截图里清晰可见的条目，不猜测、不补全被遮挡的内容。"
            "只返回 JSON，不要 Markdown。JSON 固定包含 page_type、entries、has_more、confidence。"
            f"当前扫描类型：{spec['title']}。page_type 必须是 {spec['page_type']} 或 unknown。"
            f"entries 位于字段 {spec['entries_key']} 中，每项字段为：{spec['fields']}。"
            "has_more=true 表示列表下方可能还有更多内容；已经到底返回 false。"
        )
        user = f"提取当前屏幕中所有完整可见的{spec['title']}条目，并严格返回 JSON。"
        return system, user

    def scan(self, scan_type: str, account_id: str, backend, screenshots_dir: str | Path) -> InventoryScanResult:
        if scan_type not in SCAN_SPECS:
            raise ValueError(f"不支持的库存扫描类型：{scan_type}")
        spec = SCAN_SPECS[scan_type]
        result = InventoryScanResult(scan_type=scan_type, account_id=account_id)
        seen: dict[str, dict[str, Any]] = {}
        no_new = 0
        system_prompt, user_prompt = self._prompt(scan_type)
        directory = Path(screenshots_dir)
        for screen_index in range(self.max_screens):
            captured = backend.capture_game_viewport()
            screenshot = save_bgra_png(directory / f"scan-{scan_type}-{screen_index + 1:03d}.png", captured)
            result.screenshots.append(str(screenshot))
            result.screens += 1
            try:
                data = self.llm_client.complete_json(screenshot, system_prompt=system_prompt, user_prompt=user_prompt)
            except Exception as exc:
                raise InventoryScanError(f"第 {screen_index + 1} 屏视觉模型解析失败：{exc}") from exc
            page_type = str(data.get("page_type", "unknown")).strip()
            if screen_index == 0 and page_type != spec["page_type"]:
                raise InventoryScanError(
                    f"当前页面不是已确认的{spec['title']}，模型返回 page_type={page_type}。未执行滚动或点击。"
                )
            raw_entries = data.get(spec["entries_key"], data.get("entries", []))
            if not isinstance(raw_entries, list):
                raw_entries = []
            added = 0
            for raw_entry in raw_entries:
                if not isinstance(raw_entry, dict):
                    continue
                entry = self._normalize_entry(scan_type, raw_entry)
                if entry is None:
                    result.warnings.append(f"第 {screen_index + 1} 屏存在缺少名称的候选，已跳过")
                    continue
                identity = self._identity(scan_type, entry)
                if identity not in seen:
                    seen[identity] = entry
                    result.records.append(entry)
                    added += 1
            no_new = no_new + 1 if added == 0 else 0
            has_more = bool(data.get("has_more", False))
            if not has_more:
                result.stopped_reason = "model_reported_end"
                break
            if no_new >= self.no_new_limit:
                result.stopped_reason = "no_new_entries"
                break
            if screen_index + 1 >= self.max_screens:
                result.stopped_reason = "max_screens"
                break
            backend.scroll(NormalizedPoint(0.50, 0.65), "down", amount=3)
            time.sleep(self.settle_seconds)
        if not result.stopped_reason:
            result.stopped_reason = "max_screens"
        result.finished_at = datetime.now(timezone.utc).isoformat()
        return result
