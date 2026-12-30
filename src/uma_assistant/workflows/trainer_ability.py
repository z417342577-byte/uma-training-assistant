from __future__ import annotations

import re
import difflib
import tempfile
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable

import numpy as np
import cv2

from uma_assistant.devices.base import NormalizedPoint
from uma_assistant.domain.layout import display_mode_label, normalize_display_mode
from uma_assistant.domain.trainer_abilities import TRAINER_ABILITY_DEFINITIONS
from uma_assistant.recognition.image_analysis import captured_to_bgr
from uma_assistant.recognition.uma_pages import compact_ocr_text
from uma_assistant.runtime.control import RunStopped
from uma_assistant.runtime.screenshots import save_bgra_png


FINAL_AUTO_SETTING_BUTTON = (0.3385, 0.2405)
FINAL_START_BUTTON = (0.3560, 0.9250)
AUTO_OK_BUTTON = (0.3530, 0.9050)
AUTO_CANCEL_BUTTON = (0.2190, 0.9050)
AUTO_LIST_SCROLL = (0.2800, 0.4800)
ABILITY_CHECKBOX_X = 0.4014
ABILITY_CHECKBOX_YS = (0.2868, 0.3959, 0.5055, 0.6155)
DURATION_MINUS_10 = (0.1620, 0.7330)
DURATION_MINUS = (0.2130, 0.7330)
DURATION_PLUS = (0.3520, 0.7330)
DURATION_PLUS_10 = (0.4140, 0.7330)


@dataclass(slots=True)
class TrainerAbilitySnapshot:
    page: str = "unknown"
    auto_setting_on: bool | None = None
    visible_ability_ids: set[str] = field(default_factory=set)
    checked_ability_ids: set[str] = field(default_factory=set)
    ability_slots: dict[int, str] = field(default_factory=dict)
    checkbox_centers: dict[int, tuple[float, float]] = field(default_factory=dict)
    duration_minutes: int | None = None
    displayed_total_points: int | None = None
    end_time_valid: bool | None = None
    final_confirmation_ready: bool = True


@dataclass(slots=True)
class TrainerAbilityWorkflowResult:
    status: str
    reason: str = ""
    auto_setting_on: bool | None = None
    selected_ability_ids: list[str] = field(default_factory=list)
    required_total_points: int = 0
    displayed_total_points: int | None = None
    duration_minutes: int | None = None
    end_time_valid: bool | None = None
    clicked_start: bool = False
    steps: list[str] = field(default_factory=list)


class TrainerAbilityWorkflowError(RuntimeError):
    pass


class TrainerAbilityScreenInterpreter:
    """OCR plus checkbox-color observer for the two trainer ability screens."""

    def __init__(
        self,
        backend,
        ocr_engine,
        screenshots_dir: str | Path | None = None,
    ) -> None:
        self.backend = backend
        self.ocr_engine = ocr_engine
        self.screenshots_dir = Path(screenshots_dir) if screenshots_dir else None
        self._capture_index = 0

    @staticmethod
    def _compact(value: str) -> str:
        return re.sub(r"\s+", "", str(value or "")).replace("０", "0").replace("１", "1")

    @staticmethod
    def _is_green_checked(bgr: np.ndarray, x: float, y: float) -> bool:
        height, width = bgr.shape[:2]
        cx = int(round(x * width))
        cy = int(round(y * height))
        radius = max(8, int(round(min(width, height) * 0.022)))
        left = max(0, cx - radius)
        right = min(width, cx + radius + 1)
        top = max(0, cy - radius)
        bottom = min(height, cy + radius + 1)
        if right <= left or bottom <= top:
            return False
        patch = bgr[top:bottom, left:right].astype(np.int16)
        blue = patch[:, :, 0]
        green = patch[:, :, 1]
        red = patch[:, :, 2]
        mask = (green > red * 1.25) & (green > blue * 1.20) & (green > 125)
        return float(mask.mean()) >= 0.075

    @staticmethod
    def _detect_checkbox_centers(bgr: np.ndarray) -> list[tuple[float, float]]:
        height, width = bgr.shape[:2]
        left = max(0, int(round(width * 0.36)))
        right = min(width, int(round(width * 0.44)))
        top = max(0, int(round(height * 0.22)))
        bottom = min(height, int(round(height * 0.69)))
        if right <= left or bottom <= top:
            return []
        gray = cv2.cvtColor(bgr[top:bottom, left:right], cv2.COLOR_BGR2GRAY)
        edges = cv2.Canny(gray, 20, 80)
        contours, _hierarchy = cv2.findContours(edges, cv2.RETR_LIST, cv2.CHAIN_APPROX_SIMPLE)
        centers: list[tuple[float, float]] = []
        for contour in contours:
            x, y, box_width, box_height = cv2.boundingRect(contour)
            if not (0.018 * width <= box_width <= 0.036 * width):
                continue
            if not (0.032 * height <= box_height <= 0.060 * height):
                continue
            aspect = box_width / max(1, box_height)
            if not 0.72 <= aspect <= 1.30:
                continue
            center_x = (left + x + box_width / 2) / width
            center_y = (top + y + box_height / 2) / height
            if any(abs(center_x - old_x) < 0.02 and abs(center_y - old_y) < 0.02 for old_x, old_y in centers):
                continue
            centers.append((center_x, center_y))
        centers.sort(key=lambda item: item[1])
        return centers[:4]

    def peek(self) -> TrainerAbilitySnapshot:
        captured = self.backend.capture_game_viewport()
        self._capture_index += 1
        if self.screenshots_dir is not None:
            self.screenshots_dir.mkdir(parents=True, exist_ok=True)
            screenshot_path = self.screenshots_dir / f"trainer-ability-observe-{self._capture_index:03d}.png"
        else:
            screenshot_path = Path(tempfile.gettempdir()) / f"uma-trainer-ability-observe-{self._capture_index:03d}.png"
        save_bgra_png(screenshot_path, captured)
        try:
            result = self.ocr_engine.recognize(screenshot_path, language="ja")
            lines = list(result.lines)
            image_width = max(1, int(result.image_width))
            image_height = max(1, int(result.image_height))
        except Exception:
            lines = []
            image_width = max(1, int(captured.width))
            image_height = max(1, int(captured.height))
        raw_text = " ".join(line.text for line in lines)
        compact = self._compact(raw_text)
        snapshot = TrainerAbilitySnapshot()
        if "自動発動設定" in compact or "自動発動設" in compact:
            snapshot.page = "auto_settings"
        elif any(mark in compact for mark in ("最終確認", "最経確認", "最終確")) and "トレーナーアビリティ" in compact:
            snapshot.page = "final_confirm"

        if snapshot.page == "final_confirm":
            auto_on = "自動設定ON" in compact or "自動設定0N" in compact
            explicit_off = (
                "自動設定OFF" in compact
                or "自動設定0FF" in compact
                or "発動中のトレーナーアビリティはありません" in compact
            )
            for line in lines:
                line_compact = self._compact(line.text)
                if not line.words:
                    continue
                y_center = (min(w.y for w in line.words) + max(w.y + w.height for w in line.words)) / 2 / image_height
                if y_center > 0.85 and "消費" in line_compact:
                    match = re.search(r"消費(\d+)", line_compact)
                    if match:
                        snapshot.displayed_total_points = int(match.group(1))
                        auto_on = True
            if explicit_off:
                snapshot.auto_setting_on = False
            elif auto_on or snapshot.displayed_total_points is not None:
                snapshot.auto_setting_on = True

        if snapshot.page == "auto_settings":
            bgr = captured_to_bgr(captured)
            checkbox_centers = self._detect_checkbox_centers(bgr)
            for line in lines:
                line_compact = self._compact(line.text)
                if not line.words:
                    continue
                y_center = (min(w.y for w in line.words) + max(w.y + w.height for w in line.words)) / 2 / image_height
                definition = None
                best_ratio = 0.0
                for item in TRAINER_ABILITY_DEFINITIONS:
                    candidate = self._compact(item.display_name)
                    if candidate in line_compact:
                        definition = item
                        best_ratio = 1.0
                        break
                    ratio = difflib.SequenceMatcher(None, line_compact, candidate).ratio()
                    if ratio > best_ratio:
                        best_ratio = ratio
                        definition = item if ratio >= 0.72 else None
                if definition is not None:
                    slot = min(
                        range(len(checkbox_centers)),
                        key=lambda index: abs(checkbox_centers[index][1] - y_center),
                    ) if checkbox_centers else 0
                    if checkbox_centers and abs(checkbox_centers[slot][1] - y_center) <= 0.070:
                        checkbox_x, checkbox_y = checkbox_centers[slot]
                        snapshot.ability_slots[slot] = definition.ability_id
                        snapshot.checkbox_centers[slot] = (checkbox_x, checkbox_y)
                        snapshot.visible_ability_ids.add(definition.ability_id)
                        if self._is_green_checked(bgr, checkbox_x, checkbox_y):
                            snapshot.checked_ability_ids.add(definition.ability_id)
                if y_center > 0.70 and y_center < 0.80:
                    duration_match = re.search(r"(\d+)時間", line_compact)
                    if duration_match:
                        snapshot.duration_minutes = int(duration_match.group(1)) * 60
                    else:
                        minute_match = re.search(r"(\d+)分", line_compact)
                        if minute_match:
                            snapshot.duration_minutes = int(minute_match.group(1))
            snapshot.end_time_valid = any(mark in compact for mark in ("終了日時", "経了日時", "終了時")) and bool(
                re.search(r"\d{4}/\d{1,2}/\d{1,2}\d{1,2}:\d{2}", compact)
            )
        return snapshot


class TrainerAbilityWorkflow:
    def __init__(
        self,
        backend,
        click_executor,
        observer: Callable[[], TrainerAbilitySnapshot],
        preset,
        *,
        ui_pack=None,
        display_mode: str = "landscape",
        settle_seconds: float = 0.7,
        event_log=None,
        control=None,
        sleep: Callable[[float], None] = time.sleep,
    ) -> None:
        self.backend = backend
        self.click_executor = click_executor
        self.observer = observer
        self.preset = preset
        self.ui_pack = ui_pack
        self.display_mode = normalize_display_mode(display_mode)
        self.settle_seconds = max(0.0, float(settle_seconds))
        self.event_log = event_log
        self.control = control
        self.sleep = sleep

    def _point(self, name: str, fallback: tuple[float, float]) -> NormalizedPoint:
        if self.ui_pack is not None:
            if name in self.ui_pack.points:
                x, y = self.ui_pack.points[name]
                return NormalizedPoint(x, y)
            if self.display_mode == "portrait":
                raise TrainerAbilityWorkflowError(f"{display_mode_label(self.display_mode)}素材包缺少点位：{name}")
        elif self.display_mode == "portrait":
            raise TrainerAbilityWorkflowError("竖屏模式缺少训练员能力工作流点位")
        return NormalizedPoint(*fallback)

    def _checkpoint(self, name: str) -> None:
        if self.control is not None:
            self.control.checkpoint(name)

    def _click(self, name: str, fallback: tuple[float, float], label: str, expected_page: str = "") -> None:
        self._checkpoint(f"trainer_ability:click:{name}")
        point = self._point(name, fallback)
        if self.click_executor is not None:
            self.click_executor.click(point, action_id=name, label=label, expected_page=expected_page)
        else:
            self.backend.tap(point)
        if self.settle_seconds:
            self.sleep(self.settle_seconds)

    def _observe(self) -> TrainerAbilitySnapshot:
        self._checkpoint("trainer_ability:observe")
        return self.observer()

    def _scroll(self, direction: str, amount: int = 3) -> None:
        self._checkpoint(f"trainer_ability:scroll:{direction}")
        self.backend.scroll(self._point("trainer_ability.auto.scroll", AUTO_LIST_SCROLL), direction, amount=amount)
        if self.settle_seconds:
            self.sleep(self.settle_seconds)

    def _selected_ids(self) -> list[str]:
        if self.preset is None:
            return []
        return [str(item.ability_id) for item in self.preset.selected_abilities]

    def _finish(self, status: str, reason: str, snapshot: TrainerAbilitySnapshot | None, steps: list[str], **kwargs) -> TrainerAbilityWorkflowResult:
        result = TrainerAbilityWorkflowResult(
            status=status,
            reason=reason,
            auto_setting_on=snapshot.auto_setting_on if snapshot else None,
            selected_ability_ids=self._selected_ids(),
            required_total_points=int(getattr(self.preset, "required_total_points", 0) or 0),
            displayed_total_points=snapshot.displayed_total_points if snapshot else None,
            duration_minutes=snapshot.duration_minutes if snapshot else None,
            end_time_valid=snapshot.end_time_valid if snapshot else None,
            clicked_start=bool(kwargs.get("clicked_start", False)),
            steps=steps,
        )
        if self.event_log is not None:
            self.event_log.write(
                "trainer_ability.workflow",
                f"训练员能力自动设置：{status}",
                reason=reason,
                preset_id=getattr(self.preset, "preset_id", ""),
                auto_setting_on=result.auto_setting_on,
                displayed_total_points=result.displayed_total_points,
                required_total_points=result.required_total_points,
                steps=steps,
            )
        return result

    def prepare(self, *, click_start: bool = False) -> TrainerAbilityWorkflowResult:
        steps: list[str] = []
        if self.preset is None or not bool(getattr(self.preset, "enabled", False)):
            return self._finish("ready", "preset_disabled_or_not_selected", None, steps)
        desired = self._selected_ids()
        if not desired:
            return self._finish("paused", "preset_has_no_abilities", None, steps)
        required_points = sum(
            next((item.required_points for item in TRAINER_ABILITY_DEFINITIONS if item.ability_id == ability_id), 0)
            for ability_id in desired
        )
        if required_points != int(getattr(self.preset, "required_total_points", 0) or 0):
            return self._finish("paused", "preset_points_mismatch", None, steps)

        snapshot = self._observe()
        if snapshot.page not in {"final_confirm", "auto_settings"}:
            return self._finish("paused", "not_on_final_confirmation", snapshot, steps)
        if snapshot.page == "final_confirm":
            self._click(
                "trainer_ability.final.auto_setting_button",
                FINAL_AUTO_SETTING_BUTTON,
                "打开训练员能力自动发动设置",
                "final_confirm",
            )
            steps.append("open_auto_settings")
            snapshot = self._observe()
            if snapshot.page != "auto_settings":
                return self._finish("paused", "could_not_open_auto_settings", snapshot, steps)

        configured, dialog_snapshot, config_reason, config_steps = self._configure_dialog(snapshot, set(desired), required_points)
        steps.extend(config_steps)
        if not configured:
            return self._finish("paused", config_reason, dialog_snapshot, steps)
        self._click(
            "trainer_ability.auto.ok",
            AUTO_OK_BUTTON,
            "确认训练员能力自动发动设置",
            "auto_settings",
        )
        steps.append("click_ok")
        final_snapshot = self._observe()
        if final_snapshot.page != "final_confirm":
            return self._finish("paused", "did_not_return_to_final_confirmation", final_snapshot, steps)
        final_snapshot.duration_minutes = dialog_snapshot.duration_minutes
        final_snapshot.end_time_valid = dialog_snapshot.end_time_valid
        if not final_snapshot.auto_setting_on:
            policy = str(getattr(self.preset, "insufficient_points_policy", "pause"))
            if policy == "disable_auto":
                steps.append("game_disabled_auto_due_to_insufficient_points")
                if not final_snapshot.final_confirmation_ready:
                    return self._finish("paused", "final_confirmation_other_checks_incomplete", final_snapshot, steps)
                clicked = False
                if click_start:
                    self._click(
                        "trainer_ability.final.start",
                        FINAL_START_BUTTON,
                        "点数不足但按预设关闭自动设定并开始育成",
                        "final_confirm",
                    )
                    clicked = True
                    steps.append("clicked_start_without_auto")
                return self._finish(
                    "ready_without_auto",
                    "insufficient_points_auto_disabled",
                    final_snapshot,
                    steps,
                    clicked_start=clicked,
                )
            return self._finish("paused", "insufficient_points_auto_disabled", final_snapshot, steps)
        if final_snapshot.displayed_total_points is not None and final_snapshot.displayed_total_points != required_points:
            return self._finish("paused", "displayed_points_mismatch", final_snapshot, steps)
        if not bool(getattr(self.preset, "enabled", False)):
            return self._finish("paused", "unexpected_state", final_snapshot, steps)
        if not final_snapshot.final_confirmation_ready:
            return self._finish("paused", "final_confirmation_other_checks_incomplete", final_snapshot, steps)
        clicked = False
        if click_start:
            self._click(
                "trainer_ability.final.start",
                FINAL_START_BUTTON,
                "点击育成开始",
                "final_confirm",
            )
            clicked = True
            steps.append("clicked_start")
        return self._finish("ready", "auto_setting_verified", final_snapshot, steps, clicked_start=clicked)

    def _configure_dialog(
        self,
        snapshot: TrainerAbilitySnapshot,
        desired: set[str],
        required_points: int,
    ) -> tuple[bool, TrainerAbilitySnapshot, str, list[str]]:
        steps: list[str] = []
        all_checked: set[str] = set(snapshot.checked_ability_ids)
        top_toggled = False
        for slot, ability_id in sorted(snapshot.ability_slots.items()):
            should_check = ability_id in desired
            currently_checked = ability_id in snapshot.checked_ability_ids
            if should_check != currently_checked:
                x, y = snapshot.checkbox_centers.get(slot, (ABILITY_CHECKBOX_X, ABILITY_CHECKBOX_YS[slot]))
                self._click(
                    f"trainer_ability.auto.checkbox.{slot}",
                    (x, y),
                    f"切换训练员能力 {ability_id}",
                    "auto_settings",
                )
                if should_check:
                    all_checked.add(ability_id)
                else:
                    all_checked.discard(ability_id)
                steps.append(f"toggle_{ability_id}")
                top_toggled = True
        if top_toggled:
            top_snapshot = self._observe()
            if top_snapshot.page != "auto_settings":
                return False, top_snapshot, "left_auto_settings_after_checkbox", steps
            expected_visible = desired & top_snapshot.visible_ability_ids
            if top_snapshot.checked_ability_ids != expected_visible:
                return False, top_snapshot, "ability_checkbox_not_applied", steps
            all_checked = (all_checked - top_snapshot.visible_ability_ids) | top_snapshot.checked_ability_ids

        self._scroll("down", amount=3)
        steps.append("scroll_auto_abilities_down")
        lower_snapshot = self._observe()
        if lower_snapshot.page != "auto_settings":
            return False, lower_snapshot, "left_auto_settings_while_scrolling", steps
        lower_toggled = False
        for slot, ability_id in sorted(lower_snapshot.ability_slots.items()):
            should_check = ability_id in desired
            currently_checked = ability_id in lower_snapshot.checked_ability_ids
            if should_check != currently_checked:
                x, y = lower_snapshot.checkbox_centers.get(slot, (ABILITY_CHECKBOX_X, ABILITY_CHECKBOX_YS[slot]))
                self._click(
                    f"trainer_ability.auto.checkbox.{slot}",
                    (x, y),
                    f"切换训练员能力 {ability_id}",
                    "auto_settings",
                )
                if should_check:
                    all_checked.add(ability_id)
                else:
                    all_checked.discard(ability_id)
                steps.append(f"toggle_{ability_id}")
                lower_toggled = True
        if lower_toggled:
            lower_snapshot = self._observe()
            if lower_snapshot.page != "auto_settings":
                return False, lower_snapshot, "left_auto_settings_after_checkbox", steps
            expected_visible = desired & lower_snapshot.visible_ability_ids
            if lower_snapshot.checked_ability_ids != expected_visible:
                return False, lower_snapshot, "ability_checkbox_not_applied", steps
            all_checked = (all_checked - lower_snapshot.visible_ability_ids) | lower_snapshot.checked_ability_ids

        desired_duration = max(10, min(240, int(getattr(self.preset, "duration_minutes", 60) or 60)))
        current_duration = lower_snapshot.duration_minutes
        if current_duration is None:
            return False, lower_snapshot, "duration_not_recognized", steps
        if current_duration != desired_duration:
            delta = desired_duration - current_duration
            steps.extend(self._adjust_duration(delta))
            steps.append(f"set_duration_{desired_duration}")

        final_dialog = self._observe()
        if final_dialog.page != "auto_settings":
            return False, final_dialog, "left_auto_settings_before_ok", steps
        final_dialog.checked_ability_ids = set(all_checked)
        if all_checked != desired:
            missing = sorted(desired - all_checked)
            extra = sorted(all_checked - desired)
            return False, final_dialog, f"ability_selection_mismatch:missing={missing},extra={extra}", steps
        if final_dialog.duration_minutes != desired_duration:
            return False, final_dialog, "duration_mismatch", steps
        if not final_dialog.end_time_valid:
            return False, final_dialog, "end_time_invalid", steps
        return True, final_dialog, "", steps

    def _adjust_duration(self, delta_minutes: int) -> list[str]:
        steps: list[str] = []
        remaining = int(delta_minutes)
        if remaining > 0:
            click_plan = (
                (10, "trainer_ability.auto.plus_10", DURATION_PLUS_10),
                (1, "trainer_ability.auto.plus_1", DURATION_PLUS),
            )
            magnitude = remaining
        else:
            click_plan = (
                (10, "trainer_ability.auto.minus_10", DURATION_MINUS_10),
                (1, "trainer_ability.auto.minus_1", DURATION_MINUS),
            )
            magnitude = -remaining
        sign = 1 if remaining > 0 else -1
        for step_size, name, fallback in click_plan:
            count = magnitude // step_size
            magnitude %= step_size
            for _ in range(min(count, 24)):
                self._click(name, fallback, "调整自动发动持续时间", "auto_settings")
                steps.append(f"duration_{sign * step_size:+d}")
        return steps
