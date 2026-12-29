from __future__ import annotations

import hashlib
import re
import time
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from uma_assistant.devices.base import NormalizedPoint
from uma_assistant.domain.layout import display_mode_label, normalize_display_mode
from uma_assistant.recognition.image_analysis import captured_to_bgr, crop_region, difference_hash
from uma_assistant.recognition.uma_pages import classify_uma_page, compact_ocr_text, is_support_detail_text, normalize_ocr_marks
from uma_assistant.runtime.screenshots import crop_rgb_png, save_bgra_png
from uma_assistant.runtime.control import RunStopped


SCAN_SPECS: dict[str, dict[str, Any]] = {
    "support_cards": {
        "page_type": "support_card_list",
        "entries_key": "support_cards",
        "title": "支援卡库存列表",
        "fields": "card_id（可为空）、display_name、rarity、card_type、level、limit_break、fingerprint",
        "crop": (0.055, 0.02, 0.45, 0.86),
    },
    "characters": {
        "page_type": "character_list",
        "entries_key": "characters",
        "title": "马娘卡库存列表",
        "fields": "item_id（可为空）、display_name、rarity、variant、limit_break、fingerprint",
        "crop": None,
    },
    "hall_of_fame": {
        "page_type": "hall_of_fame_list",
        "entries_key": "hall_of_fame",
        "title": "殿堂马娘列表",
        "fields": "entry_id（可为空）、display_name、variant、rank、rating、scenario、fingerprint",
        "crop": None,
    },
}

SUPPORT_FIRST_CARD_TARGET = NormalizedPoint(0.17, 0.165)
SUPPORT_NEXT_ARROW_TARGET = NormalizedPoint(0.429, 0.201)
SUPPORT_DETAIL_CLOSE_TARGET = NormalizedPoint(0.276, 0.923)
SUPPORT_DETAIL_CROP = (0.115, 0.04, 0.36, 0.90)
SUPPORT_DETAIL_ART_CROP = (0.14, 0.11, 0.105, 0.21)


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
        ocr_engine=None,
        ui_pack=None,
        click_executor=None,
        parse_attempts: int = 3,
        page_retries: int = 3,
        max_consecutive_failures: int = 3,
        event_log=None,
        control=None,
        fingerprint_index=None,
        display_mode: str = "landscape",
        max_tokens: int = 1600,
    ) -> None:
        self.llm_client = llm_client
        self.max_screens = max(1, int(max_screens))
        self.no_new_limit = max(1, int(no_new_limit))
        self.settle_seconds = max(0.0, float(settle_seconds))
        self.model_name = model_name
        self.ocr_engine = ocr_engine
        self.ui_pack = ui_pack
        self.click_executor = click_executor
        self.parse_attempts = max(1, int(parse_attempts))
        self.page_retries = max(1, int(page_retries))
        self.max_consecutive_failures = max(1, int(max_consecutive_failures))
        self.event_log = event_log
        self.control = control
        self.fingerprint_index = fingerprint_index
        self.display_mode = normalize_display_mode(display_mode)
        self.max_tokens = min(8192, max(256, int(max_tokens)))
        if self.display_mode == "portrait" and self.ui_pack is None:
            raise InventoryScanError(
                f"缺少已标定的{display_mode_label(self.display_mode)} UI 素材包，已取消扫描"
            )

    def _event(self, kind: str, message: str, **details) -> None:
        if self.event_log is not None:
            self.event_log.write(kind, message, **details)

    def _checkpoint(self, name: str) -> None:
        if self.control is not None:
            self.control.checkpoint(name)

    def _point(self, name: str, default: tuple[float, float]) -> NormalizedPoint:
        if self.ui_pack is not None:
            if name in self.ui_pack.points:
                x, y = self.ui_pack.points[name]
                return NormalizedPoint(x, y)
            if self.display_mode == "portrait":
                raise InventoryScanError(f"{display_mode_label(self.display_mode)}素材包缺少点位：{name}")
        elif self.display_mode == "portrait":
            raise InventoryScanError(f"缺少{display_mode_label(self.display_mode)} UI 素材包点位")
        return NormalizedPoint(*default)

    def _box(self, name: str, default: tuple[float, float, float, float]) -> tuple[float, float, float, float]:
        if self.ui_pack is not None:
            if name in self.ui_pack.boxes:
                return self.ui_pack.boxes[name]
            if self.display_mode == "portrait":
                raise InventoryScanError(f"{display_mode_label(self.display_mode)}素材包缺少区域：{name}")
        elif self.display_mode == "portrait":
            raise InventoryScanError(f"缺少{display_mode_label(self.display_mode)} UI 素材包区域")
        return default

    def _click(self, backend, name: str, default: tuple[float, float], label: str, expected_page: str = "") -> None:
        point = self._point(name, default)
        if self.click_executor is not None:
            self.click_executor.click(point, action_id=name, label=label, expected_page=expected_page)
        else:
            backend.tap(point)

    @staticmethod
    def _int(value: Any, default: int = 0) -> int:
        try:
            return int(value)
        except (TypeError, ValueError):
            match = re.search(r"\d+", str(value or ""))
            return int(match.group()) if match else default

    @staticmethod
    def _generated_id(scan_type: str, entry: dict[str, Any]) -> str:
        basis = "|".join(
            [
                scan_type,
                str(entry.get("display_name") or entry.get("character_name") or entry.get("name") or ""),
                str(entry.get("rarity", "")),
                str(entry.get("variant", "")),
                str(entry.get("card_type", "")),
            ]
        )
        return f"scan_{scan_type}_{hashlib.sha1(basis.encode('utf-8')).hexdigest()[:12]}"

    def _normalize_entry(self, scan_type: str, entry: dict[str, Any]) -> dict[str, Any] | None:
        name_keys = (
            ("character_name", "display_name", "name", "card_name", "title", "visual_description", "description")
            if scan_type == "characters"
            else ("display_name", "name", "card_name", "title", "visual_description", "description")
        )
        name_source = next(
            (
                entry.get(key)
                for key in name_keys
                if entry.get(key)
            ),
            "",
        )
        name = "".join(str(name_source).split())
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
            card_type = next(
                (entry.get(key) for key in ("card_type", "type", "attribute", "attr", "training_type") if entry.get(key)),
                "",
            )
            limit_break = next(
                (entry.get(key) for key in ("limit_break", "limit_break_count", "limitBreak", "uncap", "uncap_level", "breaks") if entry.get(key) is not None),
                0,
            )
            return {
                **common,
                "card_id": str(entry.get("card_id", "")).strip() or self._generated_id(scan_type, entry),
                "card_type": str(card_type).strip(),
                "level": max(0, self._int(entry.get("level"))),
                "limit_break": max(0, self._int(limit_break)),
            }
        if scan_type == "characters":
            limit_break = next(
                (entry.get(key) for key in ("limit_break", "limit_break_count", "limitBreak", "uncap", "uncap_level", "breaks") if entry.get(key) is not None),
                0,
            )
            variant_source = next(
                (entry.get(key) for key in ("variant", "skin", "skin_name", "costume", "outfit", "title") if entry.get(key)),
                "",
            )
            return {
                **common,
                "item_id": str(entry.get("item_id", "")).strip() or self._generated_id(scan_type, entry),
                "variant": str(variant_source).strip(),
                "limit_break": max(0, self._int(limit_break)),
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
        if scan_type == "support_cards":
            system = (
                "你是《赛马娘》日语客户端的支援卡列表视觉抽取器。截图左侧卡牌网格才是列表，右侧メニュー和底部导航全部忽略。"
                "卡牌格通常不显示文字卡名，必须根据卡面插画识别对应的日文官方卡名；无法可靠识别时用简短画面描述并标记 confidence。"
                "右上角彩色图标表示速度、耐力、力量、毅力、智力、友人、グループ等类型；左上角读稀有度；底部菱形数量读突破数；列表未显示等级时 level 填 0，不能猜。"
                "只返回紧凑 JSON，不要 Markdown、推理过程或解释。固定结构："
                '{"page_type":"support_card_list","support_cards":[{"display_name":"日文卡名或画面描述","rarity":"SSR/SR/R","card_type":"类型","level":0,"limit_break":0,"confidence":0.0}],"has_more":true,"confidence":0.0}。'
            )
            user = "提取左侧网格中所有基本完整可见的支援卡，忽略右侧菜单。必须返回 support_cards 数组。"
        elif scan_type == "characters":
            system = (
                "你是《赛马娘》日语客户端的育成马娘列表视觉抽取器。只读取当前屏幕完整可见的育成马娘卡片。"
                "同一角色的不同服装必须作为独立条目输出：display_name 填马娘本名，variant 填方括号内的皮肤/衣装标题（保留方括号），例如 display_name=スペシャルウィーク、variant=[スペシャルドリーマー]。"
                "如果画面只把完整标题和角色名连在一起，也要拆成马娘本名与皮肤标题；看不清的 variant 留空，不能猜。"
                "只返回紧凑 JSON，不要 Markdown、推理过程或解释。固定结构："
                '{"page_type":"character_list","characters":[{"item_id":"","display_name":"马娘本名","variant":"[皮肤标题]","rarity":"1/2/3","limit_break":0,"confidence":0.0}],"has_more":true,"confidence":0.0}。'
            )
            user = "提取当前屏幕中所有完整可见的育成马娘，并把马娘本名与皮肤名分别写入 display_name 和 variant。"
        else:
            user = f"提取当前屏幕中所有完整可见的{spec['title']}条目，并严格返回 JSON。"
        return system, user

    @staticmethod
    def _entry_list(data: dict[str, Any], spec: dict[str, Any]) -> list[Any]:
        containers: list[Any] = [data]
        for key in ("data", "result", "response"):
            if isinstance(data.get(key), dict):
                containers.append(data[key])
        for container in containers:
            for key in (spec["entries_key"], "entries", "cards", "items", "results", "support_cards", "characters", "hall_of_fame"):
                value = container.get(key) if isinstance(container, dict) else None
                if isinstance(value, list):
                    return value
                if isinstance(value, dict):
                    for nested_key in ("entries", "cards", "items", "results"):
                        nested = value.get(nested_key)
                        if isinstance(nested, list):
                            return nested
            if isinstance(container, list):
                return container
        return []

    @staticmethod
    def _page_matches(scan_type: str, page_type: str) -> bool:
        value = page_type.casefold()
        expected = SCAN_SPECS[scan_type]["page_type"].casefold()
        if value == expected or value == "list":
            return True
        if scan_type == "support_cards":
            return "support" in value or "サポート" in value or "支援" in value
        if scan_type == "characters":
            return "character" in value or "idol" in value or "马娘" in value
        return "hall" in value or "殿堂" in value

    def scan(self, scan_type: str, account_id: str, backend, screenshots_dir: str | Path) -> InventoryScanResult:
        self._checkpoint("scan:start")
        if scan_type not in SCAN_SPECS:
            raise ValueError(f"不支持的库存扫描类型：{scan_type}")
        if scan_type == "support_cards":
            return self._scan_support_card_details(account_id, backend, screenshots_dir)
        spec = SCAN_SPECS[scan_type]
        result = InventoryScanResult(scan_type=scan_type, account_id=account_id)
        seen: dict[str, dict[str, Any]] = {}
        no_new = 0
        system_prompt, user_prompt = self._prompt(scan_type)
        directory = Path(screenshots_dir)
        for screen_index in range(self.max_screens):
            self._checkpoint(f"scan:screen:{screen_index + 1}")
            captured = backend.capture_game_viewport()
            screenshot = save_bgra_png(directory / f"scan-{scan_type}-{screen_index + 1:03d}.png", captured)
            result.screenshots.append(str(screenshot))
            result.screens += 1
            model_image = screenshot
            if spec.get("crop"):
                model_image = crop_rgb_png(
                    screenshot,
                    directory / f"scan-{scan_type}-{screen_index + 1:03d}-crop.png",
                    spec["crop"],
                )
            try:
                data = self.llm_client.complete_json(model_image, system_prompt=system_prompt, user_prompt=user_prompt)
            except Exception as exc:
                raise InventoryScanError(f"第 {screen_index + 1} 屏视觉模型解析失败：{exc}") from exc
            self._checkpoint(f"scan:after_llm:{screen_index + 1}")
            page_type = str(data.get("page_type", "unknown")).strip()
            if not self._page_matches(scan_type, page_type):
                if screen_index == 0:
                    raise InventoryScanError(
                        f"当前页面不是已确认的{spec['title']}，模型返回 page_type={page_type}。未执行滚动或点击。"
                    )
                result.stopped_reason = "left_list_page"
                break
            raw_entries = self._entry_list(data, spec)
            if screen_index == 0 and not raw_entries:
                keys = ", ".join(str(item) for item in data.keys())
                result.warnings.append(f"模型返回 JSON 键为 [{keys}]，但条目数组为空")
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
            self._checkpoint(f"scan:before_scroll:{screen_index + 1}")
            backend.scroll(self._point("inventory.scroll", (0.50, 0.65)), "down", amount=3)
            time.sleep(self.settle_seconds)
        if not result.stopped_reason:
            result.stopped_reason = "max_screens"
        result.finished_at = datetime.now(timezone.utc).isoformat()
        return result

    @staticmethod
    def _first_dict(data: dict[str, Any], keys: tuple[str, ...]) -> dict[str, Any] | None:
        containers: list[Any] = [data]
        for container_key in ("data", "result", "response"):
            if isinstance(data.get(container_key), dict):
                containers.append(data[container_key])
        for container in containers:
            if not isinstance(container, dict):
                continue
            for key in keys:
                value = container.get(key)
                if isinstance(value, dict):
                    return value
                if isinstance(value, list) and value and isinstance(value[0], dict):
                    return value[0]
        return None

    def _support_detail_prompt(self) -> tuple[str, str]:
        system = (
            "你是《赛马娘》日语客户端的単张支援卡详情页抽取器。只读取当前详情弹窗，不读取右侧模糊菜单。"
            "返回紧凑 JSON，不要 Markdown、解释或推理过程。固定结构："
            '{"page_type":"support_card_detail","support_card":{"display_name":"完整日文卡名","rarity":"SSR/SR/R","card_type":"速度/耐力/力量/毅力/智力/友人/グループ等","level":0,"limit_break":0,"confidence":0.0},"confidence":0.0}。'
            "support_card 必须是 JSON 对象，不能是字符串、数组或 null；看不清的字段填 0 或空字符串，不要输出额外说明。"
            "只要画面有“固有ボーナス”“サポート効果”或“閉じる”等详情弹窗特征，page_type 就必须为 support_card_detail。"
            "display_name 要合并方括号内的卡名和下方角色/团队名，例如 `[卡名] チーム＜シリウス＞`；不能只返回团队名。"
            "稀有度从左上角 SSR/SR/R 读取；突破数数卡面下方已点亮的菱形，最多 4；详情页没有显示等级时 level 填 0。"
        )
        return system, "读取当前这一张支援卡的详情并严格返回 JSON。"

    def _detail_ocr_context(self, screenshot: str | Path) -> tuple[str, str]:
        if self.ocr_engine is None:
            return "", ""
        try:
            result = self.ocr_engine.recognize(screenshot, language="ja")
        except Exception:
            return "", ""
        hints: list[str] = []
        raw_lines: list[str] = []
        for line in result.lines:
            text = line.text.strip()
            if not text or "UmamusumePrettyDerby" in text:
                continue
            raw_lines.append(text)
            if line.words:
                min_x = min(word.x for word in line.words)
                min_y = min(word.y for word in line.words)
                if min_y > result.image_height * 0.35 or min_x > result.image_width * 0.58:
                    continue
            hints.append(text)
        return "；".join(hints[:12]), compact_ocr_text(raw_lines)

    def _detail_ocr_hint(self, screenshot: str | Path) -> str:
        hint, _raw = self._detail_ocr_context(screenshot)
        return hint

    def _support_card_payload(self, data: dict[str, Any]) -> dict[str, Any] | None:
        raw = self._first_dict(data, ("support_card", "card", "support_cards", "entries", "data"))
        if raw is not None:
            return dict(raw)
        value = data.get("support_card", data.get("card"))
        if isinstance(value, str) and value.strip():
            return {
                "display_name": value.strip(),
                "rarity": data.get("rarity", ""),
                "card_type": data.get("card_type", data.get("type", "")),
                "limit_break": data.get("limit_break", data.get("uncap_level", 0)),
                "level": data.get("level", 0),
            }
        if isinstance(data.get("display_name"), str):
            return dict(data)
        return None

    def _analyze_support_detail(
        self,
        backend,
        directory: Path,
        index: int,
        system_prompt: str,
        user_prompt: str,
    ) -> tuple[dict[str, Any] | None, bool, str, Path]:
        self._checkpoint(f"support_detail:capture:{index + 1}")
        captured = backend.capture_game_viewport()
        screenshot = save_bgra_png(directory / f"scan-support-detail-{index + 1:04d}.png", captured)
        crop = crop_rgb_png(
            screenshot,
            directory / f"scan-support-detail-{index + 1:04d}-crop.png",
            self._box("support_detail.crop", SUPPORT_DETAIL_CROP),
        )
        ocr_hint, ocr_text = self._detail_ocr_context(screenshot)
        try:
            art_fingerprint = difference_hash(
                crop_region(
                    captured_to_bgr(captured),
                    self._box("support_detail.art", SUPPORT_DETAIL_ART_CROP),
                )
            )
        except Exception:
            art_fingerprint = ""
        fingerprint_hint = ""
        matched_fingerprint_key = ""
        matched_fingerprint_similarity = 0.0
        if self.fingerprint_index is not None and art_fingerprint:
            try:
                matches = self.fingerprint_index.query_fingerprint(art_fingerprint, limit=1, min_similarity=0.9)
            except Exception:
                matches = []
            if matches:
                hit = matches[0]
                matched_fingerprint_key = hit.key
                matched_fingerprint_similarity = hit.similarity
                metadata = hit.metadata or {}
                parts = [
                    str(metadata.get("display_name") or hit.label or "").strip(),
                    str(metadata.get("rarity", "")).strip(),
                    str(metadata.get("card_type", "")).strip(),
                ]
                detail = " / ".join(part for part in parts if part)
                if detail:
                    fingerprint_hint = (
                        f"\n本地图标指纹库相似记录（仅作辅助，请以当前图片为准）：{detail}；"
                        f"相似度 {hit.similarity:.2f}"
                    )
        normalized_ocr = normalize_ocr_marks(ocr_text)
        ocr_is_detail = classify_uma_page(ocr_text) == "support_card_detail" or is_support_detail_text(normalized_ocr)
        last_error = "模型没有返回可用的支援卡对象"
        request_max_tokens = self.max_tokens
        for attempt in range(self.parse_attempts):
            self._checkpoint(f"support_detail:llm:{index + 1}:{attempt + 1}")
            retry_note = ""
            if attempt:
                retry_note = "\n上一次回复未通过结构校验；请重新读取当前图片，只返回规定的 JSON 对象，support_card 必须是对象。"
            detail_user_prompt = user_prompt + retry_note
            if ocr_hint:
                detail_user_prompt += f"\nWindows OCR 辅助线索（可能有误，请与图像核对）：{ocr_hint}"
            if fingerprint_hint:
                detail_user_prompt += fingerprint_hint
            try:
                data = self.llm_client.complete_json(
                    crop,
                    system_prompt=system_prompt,
                    user_prompt=detail_user_prompt,
                    max_tokens=request_max_tokens,
                    attempts=1,
                )
            except Exception as exc:
                if isinstance(exc, RunStopped):
                    raise
                last_error = str(exc)
                if "达到 max_tokens" in last_error:
                    request_max_tokens = min(4096, max(request_max_tokens * 2, request_max_tokens + 400))
                self._event(
                    "inventory_scan.parse_retry",
                    "支援卡详情模型解析失败，准备重试",
                    card_index=index + 1,
                    attempt=attempt + 1,
                    error=last_error[:300],
                )
                if attempt + 1 < self.parse_attempts:
                    time.sleep(min(0.6 * (attempt + 1), 2.0))
                continue
            self._checkpoint(f"support_detail:after_llm:{index + 1}:{attempt + 1}")
            page_type = str(data.get("page_type", "unknown")).strip().casefold()
            model_is_detail = "detail" in page_type or "詳細" in page_type or "详情" in page_type
            if not ocr_is_detail and not model_is_detail:
                keys = ", ".join(str(item) for item in data.keys())
                return None, False, f"当前画面不是支援卡详情页（page_type={page_type}，字段=[{keys}]）", screenshot
            raw_card = self._support_card_payload(data)
            if raw_card is None:
                keys = ", ".join(str(item) for item in data.keys())
                last_error = f"详情页响应缺少 support_card 对象，响应字段=[{keys}]"
                self._event(
                    "inventory_scan.parse_retry",
                    "支援卡详情响应结构不完整，准备重试",
                    card_index=index + 1,
                    attempt=attempt + 1,
                    error=last_error,
                )
                if attempt + 1 < self.parse_attempts:
                    time.sleep(min(0.6 * (attempt + 1), 2.0))
                continue
            raw_card.setdefault("card_name", raw_card.get("display_name") or raw_card.get("name") or raw_card.get("title"))
            if art_fingerprint:
                raw_card["fingerprint"] = art_fingerprint
            entry = self._normalize_entry("support_cards", raw_card)
            if entry is None:
                last_error = "详情页卡名缺失、过长或结构无效"
                self._event(
                    "inventory_scan.parse_retry",
                    "支援卡详情卡名无效，准备重试",
                    card_index=index + 1,
                    attempt=attempt + 1,
                    error=last_error,
                )
                if attempt + 1 < self.parse_attempts:
                    time.sleep(min(0.6 * (attempt + 1), 2.0))
                continue
            if matched_fingerprint_key:
                entry.setdefault("metadata", {})["local_fingerprint_match"] = {
                    "key": matched_fingerprint_key,
                    "similarity": matched_fingerprint_similarity,
                }
            return entry, True, "", screenshot
        return None, True, last_error, screenshot

    def _scan_support_card_details(self, account_id: str, backend, screenshots_dir: str | Path) -> InventoryScanResult:
        result = InventoryScanResult(scan_type="support_cards", account_id=account_id)
        directory = Path(screenshots_dir)
        system_prompt, user_prompt = self._support_detail_prompt()
        seen: set[str] = set()
        opened = False
        current_entry: dict[str, Any] | None = None
        current_error = ""
        consecutive_failures = 0
        try:
            for open_attempt in range(self.page_retries):
                self._checkpoint(f"support_detail:open:{open_attempt + 1}")
                self._click(
                    backend,
                    "support_list.first_card",
                    (SUPPORT_FIRST_CARD_TARGET.x, SUPPORT_FIRST_CARD_TARGET.y),
                    "点击支援卡列表首张卡",
                    "support_card_list",
                )
                time.sleep(self.settle_seconds)
                entry, is_detail, error, screenshot = self._analyze_support_detail(
                    backend, directory, 0, system_prompt, user_prompt
                )
                if is_detail:
                    opened = True
                    current_entry = entry
                    current_error = error
                    result.screenshots.append(str(screenshot))
                    result.screens += 1
                    break
                result.warnings.append(f"第 {open_attempt + 1} 次点击首卡未进入详情页：{error}")
                self._event(
                    "inventory_scan.open_detail_retry",
                    "点击首张支援卡后未进入详情页，准备重试",
                    attempt=open_attempt + 1,
                    error=error,
                )
                if open_attempt + 1 < self.page_retries:
                    time.sleep(min(0.8 * (open_attempt + 1), 2.0))
            if not opened:
                result.stopped_reason = "could_not_open_detail"
                result.warnings.append(f"连续 {self.page_retries} 次点击首卡仍未进入支援卡详情页")
                return self._finish_scan_result(result)

            for index in range(self.max_screens):
                self._checkpoint(f"support_detail:card:{index + 1}")
                if current_entry is not None:
                    identity = self._identity("support_cards", current_entry)
                    if identity in seen:
                        result.stopped_reason = "repeated_card_or_end"
                        break
                    seen.add(identity)
                    result.records.append(current_entry)
                    consecutive_failures = 0
                else:
                    consecutive_failures += 1
                    result.warnings.append(f"第 {index + 1} 张支援卡解析失败：{current_error}")
                    self._event(
                        "inventory_scan.card_failed",
                        "单张支援卡多次解析失败，保留警告并继续下一张",
                        card_index=index + 1,
                        consecutive_failures=consecutive_failures,
                        error=current_error[:300],
                    )
                    if consecutive_failures >= self.max_consecutive_failures:
                        result.stopped_reason = "consecutive_parse_failures"
                        break
                if index + 1 >= self.max_screens:
                    result.stopped_reason = "max_cards"
                    break
                self._click(
                    backend,
                    "support_detail.next_arrow",
                    (SUPPORT_NEXT_ARROW_TARGET.x, SUPPORT_NEXT_ARROW_TARGET.y),
                    "点击支援卡详情下一张",
                    "support_card_detail",
                )
                time.sleep(self.settle_seconds)
                self._checkpoint(f"support_detail:next:{index + 1}")
                entry, is_detail, error, screenshot = self._analyze_support_detail(
                    backend, directory, index + 1, system_prompt, user_prompt
                )
                if not is_detail:
                    result.stopped_reason = "left_detail_page"
                    result.warnings.append(error)
                    break
                result.screenshots.append(str(screenshot))
                result.screens += 1
                current_entry = entry
                current_error = error
        finally:
            if opened and not (self.control is not None and self.control.stop_requested):
                try:
                    self._click(
                        backend,
                        "support_detail.close",
                        (SUPPORT_DETAIL_CLOSE_TARGET.x, SUPPORT_DETAIL_CLOSE_TARGET.y),
                        "关闭支援卡详情页",
                        "support_card_detail",
                    )
                    time.sleep(min(self.settle_seconds, 0.8))
                except RunStopped:
                    raise
                except Exception as exc:
                    result.warnings.append(f"关闭支援卡详情页失败：{exc}")
        if not result.stopped_reason:
            result.stopped_reason = "completed"
        return self._finish_scan_result(result)

    @staticmethod
    def _finish_scan_result(result: InventoryScanResult) -> InventoryScanResult:
        result.finished_at = datetime.now(timezone.utc).isoformat()
        return result
