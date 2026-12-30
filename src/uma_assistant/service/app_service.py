from __future__ import annotations

import json
import difflib
import time
import threading
import unicodedata
import uuid
from dataclasses import dataclass, field, replace
from pathlib import Path
from typing import Any

from uma_assistant.data.account_library import AccountLibraryPackage, load_account_library_package
from uma_assistant.assets.ui_pack import UiPack, UiPackError, load_ui_pack
from uma_assistant.data.catalog import CatalogPackage, CatalogService, load_catalog_package
from uma_assistant.data.database import Database
from uma_assistant.data.repositories import (
    AccountRepository,
    AccountLibraryRepository,
    DeviceProfileRepository,
    FormationRepository,
    LlmUsageRepository,
    RaceRepository,
    RunRepository,
    SettingsRepository,
    StaminaInventoryRepository,
    StaminaUsageRepository,
    TaskRepository,
    TrainerAbilityPresetRepository,
)
from uma_assistant.devices.base import DeviceBackendError, NormalizedPoint
from uma_assistant.devices.click_actions import ClickExecutionResult, GameClickExecutor
from uma_assistant.devices.registry import DeviceRegistry, build_default_registry
from uma_assistant.domain.enums import BackendStatus, RunStatus, SelectionMode
from uma_assistant.domain.layout import display_mode_label, normalize_display_mode, viewport_mode_mismatch
from uma_assistant.domain.models import (
    AssistantSettings,
    DeviceDescriptor,
    DeviceProfile,
    ExecutionTarget,
    HallOfFameEntry,
    MultiRoundTask,
    OwnedCharacterCard,
    OwnedSupportCard,
    ScanResult,
    StaminaItemStock,
    TrainerAbilityAutoPreset,
)
from uma_assistant.runtime.event_log import EventLog
from uma_assistant.runtime.control import ExecutionControl, RunStopped
from uma_assistant.runtime.paths import AppPaths
from uma_assistant.runtime.resources import bundled_catalog_asset_path, bundled_catalog_package
from uma_assistant.runtime.secrets import DpapiSecretStore
from uma_assistant.workflows.stamina import StaminaWorkflow
from uma_assistant.workflows.training_preparation import build_training_preparation_plan


@dataclass(slots=True)
class PreflightResult:
    ok: bool
    errors: list[str] = field(default_factory=list)
    target: ExecutionTarget | None = None
    device: DeviceDescriptor | None = None
    details: dict[str, Any] = field(default_factory=dict)
    warnings: list[str] = field(default_factory=list)


def normalize_catalog_name(value: str) -> str:
    return "".join(unicodedata.normalize("NFKC", str(value or "")).casefold().split())


def compact_catalog_name(value: str) -> str:
    """Normalize symbols, spacing and kana diacritics for OCR-tolerant matches."""
    decomposed = unicodedata.normalize("NFKD", str(value or ""))
    return "".join(
        char.casefold()
        for char in decomposed
        if not unicodedata.combining(char) and char.isalnum()
    )


SUPPORT_COMMAND_LABELS = {
    "speed": "速度",
    "stamina": "耐力",
    "power": "力量",
    "guts": "根性",
    "wisdom": "智力",
    "friend": "友人",
    "group": "团队",
}


def support_command_label(value: object) -> str:
    text = str(value or "").strip()
    return SUPPORT_COMMAND_LABELS.get(text.casefold(), text)


@dataclass(slots=True)
class AccountIdentityResult:
    status: str
    account_id: str | None = None
    trainer_id: str = ""
    trainer_name: str = ""
    display_name: str = ""
    requires_confirmation: bool = False
    message: str = ""


class AppService:
    def __init__(
        self,
        paths: AppPaths | None = None,
        registry: DeviceRegistry | None = None,
        bundled_catalog_path: str | Path | None = None,
    ) -> None:
        self.paths = (paths or AppPaths.discover()).ensure()
        self.database = Database(self.paths.database_file)
        self.database.initialize()
        self.registry = registry or build_default_registry()
        self.event_log = EventLog(self.paths.logs_dir / "events.jsonl")
        self.settings_repo = SettingsRepository(self.database)
        self.accounts = AccountRepository(self.database)
        self.account_library = AccountLibraryRepository(self.database)
        self.races = RaceRepository(self.database)
        self.formations = FormationRepository(self.database)
        self.trainer_ability_presets = TrainerAbilityPresetRepository(self.database)
        self.llm_usage = LlmUsageRepository(self.database)
        self.secret_store = DpapiSecretStore(self.paths.root / "secrets")
        self.device_profiles = DeviceProfileRepository(self.database)
        self.tasks = TaskRepository(self.database)
        self.runs = RunRepository(self.database)
        self.stamina_inventory = StaminaInventoryRepository(self.database)
        self.stamina_usage = StaminaUsageRepository(self.database)
        self.catalog = CatalogService(self.database)
        self.library_scanners: dict[str, Any] = {}
        self.stamina_workflow = StaminaWorkflow(self.stamina_inventory, self.stamina_usage)
        self._scan_control_lock = threading.RLock()
        self._character_card_catalog_cache: list[dict[str, Any]] | None = None
        self._character_avatar_matcher_cache = None
        self._scan_control: ExecutionControl | None = None
        self._last_scan_control: dict[str, Any] | None = None
        self._task_control_lock = threading.RLock()
        self._task_control: ExecutionControl | None = None
        self._task_control_task_id = ""
        self._last_task_control: dict[str, Any] | None = None
        self._seed_bundled_catalog(bundled_catalog_path)
        try:
            self.repair_support_card_labels()
        except Exception as exc:
            self.event_log.write("support_cards.label_repair_failed", "支援卡标签修正失败", error=str(exc))
        try:
            self.deduplicate_legacy_support_cards()
        except Exception as exc:
            self.event_log.write("support_cards.deduplication_failed", "旧支援卡重复记录清理失败", error=str(exc))

    def begin_scan_control(self, scan_type: str) -> ExecutionControl:
        with self._scan_control_lock:
            if self._scan_control is not None and not self._scan_control.terminal:
                raise RuntimeError("当前已有扫描任务在运行")
            control = ExecutionControl(f"scan:{scan_type}")
            self._scan_control = control
            self.event_log.write("scan.control.started", "扫描任务进入可控制状态", scan_type=scan_type)
            return control

    def _acquire_scan_control(self, scan_type: str) -> ExecutionControl:
        with self._scan_control_lock:
            if self._scan_control is not None and not self._scan_control.terminal:
                return self._scan_control
        return self.begin_scan_control(scan_type)

    def _finish_scan_control(self, control: ExecutionControl, state: str, reason: str = "") -> dict[str, Any]:
        snapshot = control.finish(state, reason).as_dict()
        with self._scan_control_lock:
            self._last_scan_control = snapshot
            if self._scan_control is control:
                self._scan_control = None
        self.event_log.write(
            "scan.control.finished",
            "扫描任务控制状态结束",
            scan_type=control.name.removeprefix("scan:"),
            state=snapshot["state"],
            reason=snapshot["reason"],
        )
        return snapshot

    def scan_control_snapshot(self) -> dict[str, Any] | None:
        with self._scan_control_lock:
            if self._scan_control is not None:
                return self._scan_control.snapshot().as_dict()
            return dict(self._last_scan_control) if self._last_scan_control else None

    def pause_scan_control(self) -> dict[str, Any]:
        with self._scan_control_lock:
            control = self._scan_control
        if control is None or control.terminal or not control.request_pause("用户暂停扫描"):
            raise RuntimeError("当前没有可暂停的扫描任务")
        snapshot = control.snapshot().as_dict()
        self.event_log.write("scan.control.paused", "已请求暂停扫描，将在下一个检查点生效", operation=snapshot)
        return snapshot

    def resume_scan_control(self) -> dict[str, Any]:
        with self._scan_control_lock:
            control = self._scan_control
        if control is None or control.terminal or not control.request_resume():
            raise RuntimeError("当前扫描任务不在暂停状态")
        snapshot = control.snapshot().as_dict()
        self.event_log.write("scan.control.resumed", "已继续扫描任务", operation=snapshot)
        return snapshot

    def stop_scan_control(self) -> dict[str, Any]:
        with self._scan_control_lock:
            control = self._scan_control
        if control is None or control.terminal or not control.request_stop("用户停止扫描"):
            raise RuntimeError("当前没有可停止的扫描任务")
        snapshot = control.snapshot().as_dict()
        self.event_log.write("scan.control.stopping", "已请求停止扫描，将阻止后续游戏点击", operation=snapshot)
        return snapshot

    def task_control_snapshot(self) -> dict[str, Any] | None:
        with self._task_control_lock:
            if self._task_control is not None:
                return self._task_control.snapshot().as_dict()
            return dict(self._last_task_control) if self._last_task_control else None

    def pause_task_control(self) -> dict[str, Any]:
        with self._task_control_lock:
            control = self._task_control
        if control is None or control.terminal or not control.request_pause("用户暂停育成任务"):
            raise RuntimeError("当前没有可暂停的育成任务")
        snapshot = control.snapshot().as_dict()
        self.event_log.write("task.control.paused", "已请求暂停育成任务，将在下一个检查点生效", operation=snapshot)
        return snapshot

    def resume_task_control(self) -> dict[str, Any]:
        with self._task_control_lock:
            control = self._task_control
        if control is None or control.terminal or not control.request_resume():
            raise RuntimeError("当前育成任务不在暂停状态")
        snapshot = control.snapshot().as_dict()
        self.event_log.write("task.control.resumed", "已继续育成任务", operation=snapshot)
        return snapshot

    def stop_task_control(self) -> dict[str, Any]:
        with self._task_control_lock:
            control = self._task_control
        if control is None or control.terminal or not control.request_stop("用户停止育成任务"):
            raise RuntimeError("当前没有可停止的育成任务")
        snapshot = control.finish("stopped", "用户停止育成任务").as_dict()
        with self._task_control_lock:
            self._last_task_control = snapshot
            self._task_control = None
            self._task_control_task_id = ""
        settings = self.settings()
        settings.active_task_id = ""
        self.save_settings(settings)
        self.event_log.write("task.control.stopped", "育成任务已停止", operation=snapshot)
        return snapshot

    def complete_training_run(
        self,
        run_id: str,
        result_payload: dict[str, Any] | None = None,
        *,
        trigger_auto_hall_scan: bool = True,
    ) -> dict[str, Any]:
        """Commit a completed training run and optionally import its new hall entry."""
        run = self.runs.get(run_id)
        if run is None:
            raise KeyError(run_id)
        if run["status"] == RunStatus.COMMITTED.value:
            return {
                "run_id": run_id,
                "task_id": run.get("task_id", ""),
                "account_id": run.get("account_id") or "",
                "already_committed": True,
                "auto_hall_scan": {"status": "skipped", "reason": "already_committed"},
            }
        task = self.tasks.get(run.get("task_id", ""))
        account_id = run.get("account_id") or (task.account_id if task is not None else None)
        if not account_id:
            current = self.current_account()
            if current is not None:
                account_id = current.get("account_id")
        self.runs.commit(run_id, dict(result_payload or {}))

        auto_report: dict[str, Any] = {"status": "disabled"}
        if trigger_auto_hall_scan and self.settings().auto_add_completed_hall:
            try:
                if not account_id:
                    raise RuntimeError("当前育成运行没有可用的账号，无法登记新种马")
                result = self.run_completed_training_hall_scan(account_id)
                if not result.records:
                    raise RuntimeError(f"未读取到当前育成完成种马数据：{result.stopped_reason or 'empty_result'}")
                report = self.import_inventory_scan(result, confirm=True)
                account_id = result.account_id or account_id or ""
                auto_report = {
                    "status": "completed",
                    "scan_type": "hall_of_fame",
                    "source": "training_meta_factor_detail",
                    "records": len(result.records),
                    "imported": int(report.get("imported", 0)),
                    "entry_ids": [str(item.get("entry_id", "")) for item in result.records],
                    "stopped_reason": result.stopped_reason,
                }
                self.event_log.write(
                    "training.hall_auto_imported",
                    "育成完成后已自动扫描当前元因子页面并登记新种马",
                    run_id=run_id,
                    task_id=run.get("task_id", ""),
                    account_id=account_id,
                    **auto_report,
                )
            except Exception as exc:
                auto_report = {"status": "failed", "error": str(exc)}
                self.event_log.write(
                    "training.hall_auto_scan_failed",
                    "育成完成后自动扫描种马失败，已完成结果保持提交状态",
                    run_id=run_id,
                    task_id=run.get("task_id", ""),
                    account_id=account_id or "",
                    error=str(exc),
                )

        self.event_log.write(
            "training.run.completed",
            "育成运行已完成并提交",
            run_id=run_id,
            task_id=run.get("task_id", ""),
            account_id=account_id or "",
            auto_hall_status=auto_report.get("status", ""),
        )
        return {
            "run_id": run_id,
            "task_id": run.get("task_id", ""),
            "account_id": account_id or "",
            "already_committed": False,
            "auto_hall_scan": auto_report,
        }

    def finalize_training_round(self, task_id: str, run_id: str, outcome, result_payload: dict[str, Any] | None = None) -> dict[str, Any]:
        from uma_assistant.workflows.rounds import decide_next_action

        task = self.tasks.get(task_id)
        if task is None:
            raise KeyError(task_id)
        action, reason = decide_next_action(task, outcome)
        report: dict[str, Any] = {"action": action.value, "reason": reason}
        if outcome.status == "completed" and outcome.saved_safely:
            report["run_completion"] = self.complete_training_run(
                run_id,
                result_payload if result_payload is not None else dict(outcome.details),
            )
        else:
            report["auto_hall_scan"] = {"status": "skipped", "reason": "result_not_safely_saved"}
        return report

    def _active_operation_controls(self) -> list[ExecutionControl]:
        controls: list[ExecutionControl] = []
        with self._scan_control_lock:
            if self._scan_control is not None and not self._scan_control.terminal:
                controls.append(self._scan_control)
        with self._task_control_lock:
            if self._task_control is not None and not self._task_control.terminal:
                controls.append(self._task_control)
        return controls

    def current_operation_snapshot(self) -> dict[str, Any] | None:
        controls = self._active_operation_controls()
        if controls:
            current = max(controls, key=lambda item: item.snapshot().created_at)
            return current.snapshot().as_dict()
        candidates = [item for item in (self._last_scan_control, self._last_task_control) if item]
        if not candidates:
            return None
        last = max(candidates, key=lambda item: float(item.get("updated_at", 0) or 0))
        return dict(last)

    def _current_active_operation(self) -> ExecutionControl:
        controls = self._active_operation_controls()
        if not controls:
            raise RuntimeError("当前没有运行中的扫描或育成任务")
        return max(controls, key=lambda item: item.snapshot().created_at)

    def pause_current_operation(self) -> dict[str, Any]:
        control = self._current_active_operation()
        if control.kind == "scan":
            return self.pause_scan_control()
        return self.pause_task_control()

    def resume_current_operation(self) -> dict[str, Any]:
        control = self._current_active_operation()
        if control.kind == "scan":
            return self.resume_scan_control()
        return self.resume_task_control()

    def stop_current_operation(self) -> dict[str, Any]:
        control = self._current_active_operation()
        if control.kind == "scan":
            return self.stop_scan_control()
        return self.stop_task_control()

    def ui_pack(self, display_mode: str | None = None) -> UiPack | None:
        mode = normalize_display_mode(display_mode if display_mode is not None else self.settings().display_mode)
        if not hasattr(self, "_ui_pack_cache"):
            self._ui_pack_cache: dict[str, UiPack | None] = {}
        if mode in self._ui_pack_cache:
            return self._ui_pack_cache[mode]
        selected: UiPack | None = None
        candidates = sorted(self.paths.shared_assets_dir.glob("uma-ui-*"), key=lambda item: item.name, reverse=True)
        for candidate in candidates:
            try:
                pack = load_ui_pack(candidate)
            except UiPackError:
                continue
            if pack.display_mode == mode and pack.calibrated:
                selected = pack
                break
        self._ui_pack_cache[mode] = selected
        return selected

    def require_calibrated_ui_pack(self, display_mode: str | None = None) -> UiPack:
        mode = normalize_display_mode(display_mode if display_mode is not None else self.settings().display_mode)
        pack = self.ui_pack(mode)
        if pack is None:
            raise ValueError(
                f"未找到已标定的{display_mode_label(mode)} UI 素材包；请先按该模式截图并构建素材包，或切换回已标定模式"
            )
        return pack

    def visual_fingerprint_index(self):
        from uma_assistant.recognition.image_analysis import VisualFingerprintIndex

        result = VisualFingerprintIndex()
        catalog_index = self.paths.shared_icon_index_file.parent / "support-catalog.json"
        for path in (catalog_index, self.paths.shared_icon_index_file):
            if not path.is_file():
                continue
            try:
                loaded = VisualFingerprintIndex.load(path)
            except (OSError, ValueError, json.JSONDecodeError):
                continue
            result.entries.update(loaded.entries)
        return result

    def rebuild_library_fingerprint_index(self, account_id: str | None = None) -> dict[str, int]:
        from uma_assistant.recognition.image_analysis import VisualFingerprintIndex

        existing = VisualFingerprintIndex()
        if account_id and self.paths.shared_icon_index_file.is_file():
            try:
                existing = VisualFingerprintIndex.load(self.paths.shared_icon_index_file)
            except (OSError, ValueError, json.JSONDecodeError):
                existing = VisualFingerprintIndex()
            if account_id:
                existing.entries = {
                    key: entry
                    for key, entry in existing.entries.items()
                    if not (
                        str((entry.metadata or {}).get("account_id") or "") == account_id
                        or (len(key.split(":", 2)) >= 3 and key.split(":", 2)[1] == account_id)
                    )
                }
        accounts = self.accounts.list()
        if account_id:
            accounts = [item for item in accounts if item["account_id"] == account_id]
        counts = {"support_cards": 0, "characters": 0, "hall_of_fame": 0}
        for account in accounts:
            identifier = account["account_id"]
            for card in self.account_library.list_support_cards(identifier):
                if not card.fingerprint:
                    continue
                existing.add_fingerprint(
                    f"support:{identifier}:{card.card_id}",
                    card.fingerprint,
                    label=card.display_name,
                    metadata={
                        "kind": "support_card",
                        "account_id": identifier,
                        "card_id": card.card_id,
                        "display_name": card.display_name,
                        "rarity": card.rarity,
                        "card_type": card.card_type,
                        "level": card.level,
                        "limit_break": card.limit_break,
                    },
                )
                counts["support_cards"] += 1
            for character in self.account_library.list_characters(identifier):
                if not character.fingerprint:
                    continue
                existing.add_fingerprint(
                    f"character:{identifier}:{character.item_id}",
                    character.fingerprint,
                    label=character.display_name,
                    metadata={
                        "kind": "character_card",
                        "account_id": identifier,
                        "item_id": character.item_id,
                        "display_name": character.display_name,
                        "rarity": character.rarity,
                        "variant": character.variant,
                        "limit_break": character.limit_break,
                    },
                )
                counts["characters"] += 1
            for entry in self.account_library.list_hall_of_fame(identifier):
                if not entry.fingerprint:
                    continue
                existing.add_fingerprint(
                    f"hall:{identifier}:{entry.entry_id}",
                    entry.fingerprint,
                    label=entry.display_name,
                    metadata={
                        "kind": "hall_of_fame",
                        "account_id": identifier,
                        "entry_id": entry.entry_id,
                        "display_name": entry.display_name,
                        "variant": entry.variant,
                        "rank": entry.rank,
                        "rating": entry.rating,
                    },
                )
                counts["hall_of_fame"] += 1
        path = existing.save(self.paths.shared_icon_index_file)
        report = {"total": len(existing.entries), **counts, "path": str(path)}
        self.event_log.write("visual_index.rebuilt", "已重建本地图像指纹索引", **report)
        return report

    def task_click_executor(self, task: MultiRoundTask | None = None, *, settle_seconds: float = 0.25) -> GameClickExecutor:
        task = task or self.active_task()
        if task is None:
            raise ValueError("当前没有运行中的任务")
        target, errors = self.resolve_target(task)
        if errors:
            raise DeviceBackendError("；".join(errors))
        backend = self.registry.get(target.backend_id)
        backend.connect(target.device_id)
        return GameClickExecutor(
            backend,
            self.paths.screenshots_dir,
            event_log=self.event_log,
            task_id=task.task_id,
            settle_seconds=settle_seconds,
            control=self._task_control if self._task_control_task_id == task.task_id else None,
        )

    def clear_account_characters(self, account_id: str) -> dict[str, Any]:
        if not self._account_exists(account_id):
            raise ValueError("账号不存在")
        deleted = self.account_library.clear_characters(account_id)
        index_report = self.rebuild_library_fingerprint_index(account_id)
        report = {
            "account_id": account_id,
            "deleted": deleted,
            "fingerprint_entries": index_report.get("total", 0),
        }
        self.event_log.write(
            "account.characters_cleared",
            "已清理当前账号马娘库",
            **report,
        )
        return report

    def execute_task_click(self, action_id: str, point: NormalizedPoint, *, label: str = "") -> ClickExecutionResult:
        executor = self.task_click_executor()
        return executor.click(point, action_id=action_id, label=label or action_id)

    def _seed_bundled_catalog(self, explicit_path: str | Path | None) -> None:
        path = Path(explicit_path) if explicit_path is not None else bundled_catalog_package()
        if path is None or not path.is_file():
            return
        try:
            package = load_catalog_package(path)
            active = self.catalog.active_version()
            if active is not None:
                info = self.catalog.version_info(active)
                built_in_sources = {"bundled_seed", "utools+pure_db"}
                if active == package.version or not info or info.get("source") not in built_in_sources:
                    return
            self.catalog.import_package(package, confirm=True)
            self._catalog_lookup_cache = None
            self._support_catalog_fuzzy_cache = None
            action = "catalog.updated" if active is not None else "catalog.seeded"
            self.event_log.write(action, "已更新随应用分发的基础目录", version=package.version, items=len(package.items))
        except Exception as exc:
            self.event_log.write("catalog.seed_failed", "基础目录导入失败", error=str(exc), path=str(path))

    def support_card_catalog_lookup(self) -> dict[str, Any]:
        cached = getattr(self, "_catalog_lookup_cache", None)
        if cached is not None:
            return cached
        lookup: dict[str, Any] = {}
        for item in self.catalog.list_models("support_card"):
            metadata = item.metadata
            keys = [
                item.canonical_name,
                f"{metadata.get('title', '')}{metadata.get('character_name', '')}",
            ]
            for alias in item.aliases:
                keys.append(alias)
            for key in keys:
                normalized = normalize_catalog_name(key)
                if normalized:
                    lookup.setdefault(normalized, item)
        self._catalog_lookup_cache = lookup
        return lookup

    def _support_card_fuzzy_candidates(self) -> list[tuple[str, Any]]:
        cached = getattr(self, "_support_catalog_fuzzy_cache", None)
        if cached is not None:
            return cached
        candidates: list[tuple[str, Any]] = []
        for item in self.catalog.list_models("support_card"):
            metadata = item.metadata
            raw_values = [
                item.canonical_name,
                f"{metadata.get('title', '')}{metadata.get('character_name', '')}",
            ]
            seen: set[str] = set()
            for raw_value in raw_values:
                compact = compact_catalog_name(raw_value)
                if compact and compact not in seen:
                    candidates.append((compact, item))
                    seen.add(compact)
        self._support_catalog_fuzzy_cache = candidates
        return candidates

    def match_support_card_catalog(self, display_name: str):
        """Return an exact or uniquely high-scoring catalog/title match."""
        exact = self.support_card_catalog_lookup().get(normalize_catalog_name(display_name))
        if exact is not None:
            return exact
        query = compact_catalog_name(display_name)
        if not query:
            return None
        scores: dict[str, tuple[float, Any]] = {}
        for candidate, item in self._support_card_fuzzy_candidates():
            if candidate == query:
                score = 1.0
            else:
                score = difflib.SequenceMatcher(None, query, candidate).ratio()
            previous = scores.get(item.internal_id)
            if previous is None or score > previous[0]:
                scores[item.internal_id] = (score, item)
        ranked = sorted(scores.values(), key=lambda entry: entry[0], reverse=True)
        if not ranked or ranked[0][0] < 0.82:
            return None
        if len(ranked) > 1 and ranked[0][0] - ranked[1][0] < 0.12:
            return None
        return ranked[0][1]

    def canonicalize_support_card_fields(
        self,
        display_name: str,
        rarity: str = "",
        card_type: str = "",
    ) -> tuple[str, str, str]:
        """Use the catalog as the source of truth for known support cards."""
        item = self.match_support_card_catalog(display_name)
        if item is None:
            return display_name, str(rarity or "").upper(), support_command_label(card_type)
        metadata = item.metadata
        canonical_rarity = str(metadata.get("rarity") or rarity or "").upper()
        canonical_type = support_command_label(metadata.get("command") or card_type)
        return item.canonical_name, canonical_rarity, canonical_type

    def repair_support_card_labels(self, account_id: str | None = None) -> int:
        accounts = self.accounts.list()
        if account_id:
            accounts = [account for account in accounts if account["account_id"] == account_id]
        updated = 0
        for account in accounts:
            identifier = account["account_id"]
            for card in self.account_library.list_support_cards(identifier):
                display_name, rarity, card_type = self.canonicalize_support_card_fields(
                    card.display_name,
                    card.rarity,
                    card.card_type,
                )
                if (
                    display_name == card.display_name
                    and rarity == str(card.rarity or "").upper()
                    and card_type == support_command_label(card.card_type)
                ):
                    continue
                card.display_name = display_name
                card.rarity = rarity
                card.card_type = card_type
                self.account_library.upsert_support_card(card)
                updated += 1
        if updated:
            self.event_log.write(
                "support_cards.labels_repaired",
                "已按目录修正支援卡名称、稀有度与类型",
                updated=updated,
            )
        return updated

    def deduplicate_legacy_support_cards(self, account_id: str | None = None) -> int:
        """Remove old fingerprintless auto-scan rows superseded by fingerprinted rows."""
        accounts = self.accounts.list()
        if account_id:
            accounts = [account for account in accounts if account["account_id"] == account_id]
        removed = 0
        changed_accounts: list[str] = []
        for account in accounts:
            identifier = account["account_id"]
            cards = self.account_library.list_support_cards(identifier)
            fingerprint_keys = {
                (
                    normalize_catalog_name(card.display_name),
                    normalize_catalog_name(card.rarity),
                    normalize_catalog_name(support_command_label(card.card_type)),
                )
                for card in cards
                if card.fingerprint
            }
            account_removed = 0
            for card in cards:
                if card.fingerprint:
                    continue
                metadata = card.metadata if isinstance(card.metadata, dict) else {}
                if str(metadata.get("source") or "") != "vision_inventory_scan":
                    continue
                key = (
                    normalize_catalog_name(card.display_name),
                    normalize_catalog_name(card.rarity),
                    normalize_catalog_name(support_command_label(card.card_type)),
                )
                if key not in fingerprint_keys:
                    continue
                self.account_library.delete_support_card(identifier, card.card_id)
                account_removed += 1
            if account_removed:
                removed += account_removed
                changed_accounts.append(identifier)
        for identifier in changed_accounts:
            self.rebuild_library_fingerprint_index(identifier)
        if removed:
            self.event_log.write(
                "support_cards.legacy_duplicates_removed",
                "已清理被带指纹记录取代的旧支援卡重复项",
                removed=removed,
                accounts=len(changed_accounts),
            )
        return removed

    def character_card_catalog(self) -> list[dict[str, Any]]:
        cached = getattr(self, "_character_card_catalog_cache", None)
        if cached is not None:
            return cached
        path = bundled_catalog_package("character-cards.json")
        items: list[dict[str, Any]] = []
        if path is not None and path.is_file():
            try:
                data = json.loads(path.read_text(encoding="utf-8-sig"))
                raw_items = data.get("items", []) if isinstance(data, dict) else []
                items = [dict(item) for item in raw_items if isinstance(item, dict)]
            except (OSError, json.JSONDecodeError):
                items = []
        self._character_card_catalog_cache = items
        return items

    def character_card_local_image(self, item: dict[str, Any]) -> Path | None:
        relative = str(item.get("local_image") or "").strip()
        if not relative:
            return None
        candidate = self.paths.root / relative
        if candidate.is_file():
            return candidate
        return bundled_catalog_asset_path(relative)

    def character_avatar_matcher(self):
        cached = getattr(self, "_character_avatar_matcher_cache", None)
        if cached is not None:
            return cached
        from uma_assistant.recognition.character_avatars import CharacterAvatarMatcher

        matcher = CharacterAvatarMatcher(
            self.character_card_catalog(),
            self.paths.root,
            asset_resolver=bundled_catalog_asset_path,
        )
        self._character_avatar_matcher_cache = matcher
        return matcher

    def match_character_card_catalog(
        self,
        display_name: str,
        variant: str = "",
        item_id: str = "",
    ) -> dict[str, Any] | None:
        """Match a scanned Uma name/skin pair to the bundled local avatar catalog."""
        catalog = self.character_card_catalog()
        if not catalog:
            return None
        raw_id = str(item_id or "").strip()
        if raw_id:
            for item in catalog:
                if raw_id in {str(item.get("card_id", "")), str(item.get("dress_id", ""))}:
                    return item

        display = str(display_name or "").strip()
        skin = str(variant or "").strip()
        display_compact = compact_catalog_name(display)
        skin_compact = compact_catalog_name(skin)
        query_compacts = [
            compact_catalog_name(f"{display}{skin}"),
            compact_catalog_name(f"{skin}{display}"),
        ]
        query_compacts = [value for value in dict.fromkeys(query_compacts) if value]
        if not query_compacts:
            return None

        def item_names(item: dict[str, Any]) -> set[str]:
            values = {
                compact_catalog_name(item.get("canonical_name", "")),
                compact_catalog_name(
                    f"{item.get('character_name', '')}{item.get('title', '')}"
                ),
            }
            return {value for value in values if value}

        for query in query_compacts:
            matches = [item for item in catalog if query in item_names(item)]
            unique = {str(item.get("card_id", "")): item for item in matches}
            if len(unique) == 1:
                return next(iter(unique.values()))

        character_matches = [
            item
            for item in catalog
            if display_compact and compact_catalog_name(item.get("character_name", "")) == display_compact
        ]
        if character_matches and skin_compact:
            by_common_name = [
                item
                for item in character_matches
                if compact_catalog_name(item.get("common_name", "")) == skin_compact
            ]
            if len(by_common_name) == 1:
                return by_common_name[0]
        base_markers = {"", "通常", "默认", "原皮", "原版"}
        if character_matches and (not skin or skin in base_markers):
            return min(
                character_matches,
                key=lambda item: (
                    str(item.get("published_at") or ""),
                    str(item.get("card_id") or ""),
                ),
            )

        best_item: dict[str, Any] | None = None
        best_score = 0.0
        second_score = 0.0
        for item in catalog:
            names = item_names(item)
            if not names:
                continue
            score = max(
                difflib.SequenceMatcher(None, query, candidate).ratio()
                for query in query_compacts
                for candidate in names
            )
            if score > best_score:
                second_score = best_score
                best_score = score
                best_item = item
            elif score > second_score:
                second_score = score
        if best_item is not None and best_score >= 0.86 and best_score - second_score >= 0.08:
            return best_item
        return None

    def catalog_local_image(self, metadata: dict[str, Any]) -> Path | None:
        relative = str(metadata.get("local_image") or "").strip()
        if not relative:
            return None
        candidate = self.paths.root / relative
        if candidate.is_file():
            return candidate
        return bundled_catalog_asset_path(relative)

    def settings(self) -> AssistantSettings:
        return self.settings_repo.get()

    def save_settings(self, settings: AssistantSettings) -> None:
        if settings.startup_backend_id:
            backend = self.registry.get(settings.startup_backend_id)
            if settings.startup_device_id and backend.descriptor.backend_status is not BackendStatus.AVAILABLE:
                raise ValueError("预留或停用的后端不能保存为启动设备")
        self.settings_repo.save(settings)
        if settings.startup_device_id:
            profile = self.device_profiles.get(settings.startup_device_id)
            if profile is not None:
                profile.orientation = normalize_display_mode(settings.display_mode)
                self.device_profiles.save(profile)
        self.event_log.write("settings.saved", "已保存助手设置", backend_id=settings.startup_backend_id)

    def list_backends(self) -> list[dict[str, Any]]:
        result: list[dict[str, Any]] = []
        for descriptor in self.registry.descriptors():
            result.append(
                {
                    "backend_id": descriptor.backend_id,
                    "display_name": descriptor.display_name,
                    "family": descriptor.family.value,
                    "scope_status": descriptor.scope_status.value,
                    "backend_status": descriptor.backend_status.value,
                    "transport_summary": descriptor.transport_summary,
                    "implementation_version": descriptor.implementation_version,
                    "capabilities": descriptor.capabilities,
                }
            )
        return result

    def refresh_devices(self, backend_id: str) -> list[DeviceDescriptor]:
        backend = self.registry.get(backend_id)
        return backend.list_devices()

    def use_device(self, backend_id: str, device: DeviceDescriptor) -> AssistantSettings:
        descriptor = self.registry.get(backend_id).descriptor
        if descriptor.backend_status is not BackendStatus.AVAILABLE:
            raise ValueError("该平台尚未接入，不能设为启动设备")
        settings = self.settings()
        settings.startup_backend_id = backend_id
        settings.startup_device_id = device.device_id
        self.save_settings(settings)
        profile = DeviceProfile(
            device_id=device.device_id,
            backend_id=backend_id,
            display_name=device.display_name,
            instance_reference=device.serial_reference,
            resolution=device.resolution,
            orientation=normalize_display_mode(self.settings().display_mode),
            metadata=dict(device.details),
        )
        self.device_profiles.save(profile)
        self.event_log.write("device.selected", "已选择启动设备", backend_id=backend_id, device_id=device.device_id)
        return settings

    def _sync_connected_device(self, backend_id: str, requested_id: str, device: DeviceDescriptor) -> None:
        profile = DeviceProfile(
            device_id=device.device_id,
            backend_id=backend_id,
            display_name=device.display_name,
            instance_reference=device.serial_reference,
            resolution=device.resolution,
            orientation=normalize_display_mode(self.settings().display_mode),
            metadata=dict(device.details),
        )
        self.device_profiles.save(profile)
        if device.device_id == requested_id:
            return
        settings = self.settings()
        if settings.startup_backend_id == backend_id and settings.startup_device_id == requested_id:
            settings.startup_device_id = device.device_id
            self.save_settings(settings)
        self.event_log.write(
            "device.rediscovered",
            "游戏窗口已重启，自动改用当前主窗口",
            backend_id=backend_id,
            previous_device_id=requested_id,
            device_id=device.device_id,
            hwnd=device.details.get("hwnd"),
            pid=device.details.get("pid"),
        )

    def connect_startup_backend(self):
        settings = self.settings()
        if not settings.startup_backend_id or not settings.startup_device_id:
            raise ValueError("请先在设备连接页选择启动平台和设备")
        backend = self.registry.get(settings.startup_backend_id)
        device = backend.connect(settings.startup_device_id)
        self._sync_connected_device(settings.startup_backend_id, settings.startup_device_id, device)
        return backend, device

    def test_device(self, backend_id: str, device_id: str) -> PreflightResult:
        backend = self.registry.get(backend_id)
        errors: list[str] = []
        if backend.descriptor.backend_status is not BackendStatus.AVAILABLE:
            errors.append(f"{backend.descriptor.display_name} 接口待接入")
            return PreflightResult(False, errors)
        try:
            device = backend.connect(device_id)
            self._sync_connected_device(backend_id, device_id, device)
            geometry = backend.get_viewport_geometry()
            capture = backend.capture_game_viewport()
            settings_mode = normalize_display_mode(self.settings().display_mode)
            actual_mode = viewport_mode_mismatch(settings_mode, geometry.width, geometry.height)
            warnings = [actual_mode] if actual_mode else []
            if capture.width <= 0 or capture.height <= 0 or len(capture.data) < capture.stride * capture.height:
                errors.append("截图像素数据不完整")
            if not backend.health_check():
                errors.append("设备健康检查失败")
            details = {
                "viewport": f"{geometry.width}x{geometry.height}",
                "offset": [geometry.offset_x, geometry.offset_y],
                "dpi_scale": geometry.dpi_scale,
                "capture_format": capture.pixel_format,
                "expected_display_mode": settings_mode,
                "actual_display_mode": "portrait" if geometry.height > geometry.width else "landscape",
            }
            self.event_log.write("device.health", "设备连接测试完成", ok=not errors, backend_id=backend_id, device_id=device.device_id)
            return PreflightResult(not errors, errors, device=device, details=details, warnings=warnings)
        except (DeviceBackendError, OSError, RuntimeError, ValueError) as exc:
            errors.append(str(exc))
            self.event_log.write("device.health_failed", "设备连接测试失败", backend_id=backend_id, device_id=device_id, error=str(exc))
            return PreflightResult(False, errors)

    def resolve_target(self, task: MultiRoundTask) -> tuple[ExecutionTarget, list[str]]:
        errors: list[str] = []
        target = replace(task.execution_target)
        if target.selection_mode is SelectionMode.FOLLOW_STARTUP or (not target.backend_id and not target.device_id):
            settings = self.settings()
            target.backend_id = settings.startup_backend_id
            target.device_id = settings.startup_device_id
            target.display_mode = normalize_display_mode(settings.display_mode)
        else:
            target.display_mode = normalize_display_mode(target.display_mode or self.settings().display_mode)
        if not target.backend_id:
            errors.append("未选择育成平台")
            return target, errors
        try:
            backend = self.registry.get(target.backend_id)
        except DeviceBackendError as exc:
            errors.append(str(exc))
            return target, errors
        descriptor = backend.descriptor
        target.backend_display_name_snapshot = descriptor.display_name
        target.device_profile_version = 1
        if descriptor.backend_status is not BackendStatus.AVAILABLE:
            errors.append(f"{descriptor.display_name} 接口待接入，当前不能启动任务")
        if not target.device_id:
            errors.append("未选择设备")
            profile = self.device_profiles.get(target.device_id) if target.device_id else None
            target.device_profile_id = target.device_id
            target.viewport_profile_id = profile.viewport_profile_id if profile else "default"
            return target, errors
        if descriptor.backend_status is BackendStatus.AVAILABLE:
            try:
                device = backend.connect(target.device_id)
                self._sync_connected_device(target.backend_id, target.device_id, device)
                target.device_id = device.device_id
                target.device_display_name_snapshot = device.display_name
            except (DeviceBackendError, OSError, RuntimeError, ValueError) as exc:
                errors.append(str(exc))
        profile = self.device_profiles.get(target.device_id)
        target.device_profile_id = target.device_id
        target.viewport_profile_id = profile.viewport_profile_id if profile else "default"
        return target, errors

    def validate_trainer_ability_preset(self, preset: TrainerAbilityAutoPreset) -> list[str]:
        from uma_assistant.domain.trainer_abilities import trainer_ability_definition

        errors: list[str] = []
        seen: set[str] = set()
        required_points = 0
        for rule in preset.selected_abilities:
            ability_id = str(rule.ability_id or "").strip()
            definition = trainer_ability_definition(ability_id)
            if definition is None:
                errors.append(f"未知训练员能力：{ability_id or '空'}")
                continue
            if ability_id in seen:
                errors.append(f"训练员能力重复：{definition.display_name}")
                continue
            seen.add(ability_id)
            required_points += definition.required_points
        if preset.enabled and not seen:
            errors.append("已启用训练员能力自动发动但未选择任何能力")
        if required_points != int(preset.required_total_points or 0):
            errors.append("训练员能力预设所需点数合计不一致")
        if int(preset.duration_minutes or 0) < 10 or int(preset.duration_minutes or 0) > 240:
            errors.append("训练员能力持续时间必须在 10～240 分钟之间")
        if preset.insufficient_points_policy not in {"pause", "disable_auto"}:
            errors.append("训练员能力点数不足策略无效")
        return errors

    def trainer_ability_preset_for_task(self, task: MultiRoundTask) -> TrainerAbilityAutoPreset | None:
        preset_id = str(task.trainer_ability_preset_id or "").strip()
        return self.trainer_ability_presets.get(preset_id) if preset_id else None

    def prepare_trainer_ability_for_task(
        self,
        task_id: str,
        backend,
        click_executor,
        observer,
        *,
        click_start: bool = False,
        ui_pack=None,
        display_mode: str | None = None,
        control=None,
    ):
        from uma_assistant.workflows.trainer_ability import TrainerAbilityWorkflow

        task = self.tasks.get(task_id)
        if task is None:
            raise KeyError(task_id)
        preset = self.trainer_ability_preset_for_task(task)
        if preset is not None:
            preset_errors = self.validate_trainer_ability_preset(preset)
            if preset_errors:
                raise ValueError("；".join(preset_errors))
        settings = self.settings()
        mode = normalize_display_mode(display_mode or settings.display_mode)
        workflow = TrainerAbilityWorkflow(
            backend,
            click_executor,
            observer,
            preset,
            ui_pack=ui_pack if ui_pack is not None else self.ui_pack(mode),
            display_mode=mode,
            settle_seconds=min(max(0.2, settings.scan_wait_seconds * 0.6), 1.5),
            event_log=self.event_log,
            control=control,
        )
        return workflow.prepare(click_start=click_start)

    def training_preparation_plan(self, task: MultiRoundTask) -> list[dict[str, Any]]:
        return [step.as_dict() for step in build_training_preparation_plan(task)]

    def preflight(self, task: MultiRoundTask) -> PreflightResult:
        errors: list[str] = []
        if task.account_id is not None:
            accounts = {item["account_id"] for item in self.accounts.list()}
            if task.account_id not in accounts:
                errors.append("任务账号不存在")
        if not task.character_id:
            errors.append("未选择育成马娘")
        if not task.scenario_id:
            errors.append("未选择育成剧本")
        if not task.support_loadout_id and not task.game_support_preset_ready:
            errors.append("未选择支援卡编成")
        if not task.inheritance_loadout_id and not task.game_inheritance_preset_ready:
            errors.append("未选择继承编成")
        if task.trainer_ability_preset_id:
            preset = self.trainer_ability_presets.get(task.trainer_ability_preset_id)
            if preset is None:
                errors.append("训练员能力自动发动预设不存在")
            else:
                if task.account_id and preset.account_id != task.account_id:
                    errors.append("训练员能力预设不属于任务账号")
                ability_errors = self.validate_trainer_ability_preset(preset)
                errors.extend(ability_errors)
        if task.max_rounds < 1:
            errors.append("最大轮数必须大于 0")
        target, target_errors = self.resolve_target(task)
        errors.extend(target_errors)
        device: DeviceDescriptor | None = None
        details: dict[str, Any] = {"account_status": "bound" if task.account_id else "pending_identification"}
        if not errors:
            backend = self.registry.get(target.backend_id)
            try:
                device = backend.connect(target.device_id)
                geometry = backend.get_viewport_geometry()
                details = {
                    "viewport": f"{geometry.width}x{geometry.height}",
                    "dpi_scale": geometry.dpi_scale,
                    "display_mode": target.display_mode,
                }
                mismatch = viewport_mode_mismatch(target.display_mode, geometry.width, geometry.height)
                if mismatch:
                    errors.append(mismatch)
                if target.display_mode == "portrait" and self.ui_pack("portrait") is None:
                    errors.append("未找到已标定的竖屏 UI 素材包，竖屏任务暂不能启动")
            except (DeviceBackendError, OSError, RuntimeError, ValueError) as exc:
                errors.append(str(exc))
        details["preparation_plan"] = self.training_preparation_plan(task)
        result = PreflightResult(not errors, errors, target=target, device=device, details=details)
        self.event_log.write("task.preflight", "任务预检完成", ok=result.ok, errors=errors, task_id=task.task_id)
        return result

    def create_task(self, name: str = "育成任务", account_id: str | None = None, **values: Any) -> MultiRoundTask:
        identifier = values.pop("task_id", None) or f"task_{uuid.uuid4().hex[:16]}"
        task = MultiRoundTask(task_id=identifier, name=name.strip() or "未命名任务", account_id=account_id, **values)
        self.tasks.save(task)
        self.event_log.write("task.saved", "已保存多轮任务", task_id=task.task_id, account_id=account_id)
        return task

    def identify_account(
        self,
        trainer_id: str,
        trainer_name: str,
        *,
        confirm_mismatch: bool = False,
    ) -> AccountIdentityResult:
        normalized_id = "".join(char for char in trainer_id if char.isdigit())
        normalized_name = trainer_name.strip()
        if not normalized_id or not normalized_name:
            return AccountIdentityResult("paused", trainer_id=normalized_id, trainer_name=normalized_name, message="训练员 ID 或昵称无法识别")
        existing = self.accounts.find_by_trainer_id(normalized_id)
        if existing:
            stored_name = existing.get("trainer_name") or existing["display_name"]
            if stored_name == normalized_name or existing["display_name"] == normalized_name:
                self.event_log.write("account.identified", "已通过训练员 ID 和昵称确认账号", account_id=existing["account_id"], trainer_id=normalized_id)
                return AccountIdentityResult(
                    "matched",
                    existing["account_id"],
                    normalized_id,
                    normalized_name,
                    existing["display_name"],
                    message="账号匹配成功",
                )
            if not confirm_mismatch:
                return AccountIdentityResult(
                    "confirmation_required",
                    existing["account_id"],
                    normalized_id,
                    normalized_name,
                    existing["display_name"],
                    True,
                    f"训练员 ID 已绑定“{existing['display_name']}”，但昵称不同",
                )
            self.accounts.bind_trainer_identity(existing["account_id"], normalized_id, normalized_name)
            self.event_log.write("account.identity_confirmed", "用户确认并更新账号昵称", account_id=existing["account_id"], trainer_id=normalized_id)
            return AccountIdentityResult(
                "matched",
                existing["account_id"],
                normalized_id,
                normalized_name,
                existing["display_name"],
                message="昵称差异已确认",
            )

        name_matches = self.accounts.find_by_trainer_name(normalized_name)
        if len(name_matches) == 1 and not name_matches[0].get("trainer_id"):
            account = name_matches[0]
            self.accounts.bind_trainer_identity(account["account_id"], normalized_id, normalized_name)
            self.event_log.write("account.identity_bound", "已按昵称匹配并绑定训练员 ID", account_id=account["account_id"], trainer_id=normalized_id)
            return AccountIdentityResult(
                "matched",
                account["account_id"],
                normalized_id,
                normalized_name,
                account["display_name"],
                message="已绑定到原有同名账号",
            )

        all_accounts = self.accounts.list()
        display_name = normalized_name
        if any(item["display_name"] == display_name for item in all_accounts):
            display_name = f"{normalized_name} ({normalized_id[-4:]})"
        account_id = self.accounts.create(
            display_name=display_name,
            account_id=f"trainer_{normalized_id}",
            trainer_id=normalized_id,
            trainer_name=normalized_name,
            platform_hint=self.settings().startup_backend_id,
        )
        self.event_log.write("account.created", "已根据游戏资料创建账号", account_id=account_id, trainer_id=normalized_id)
        return AccountIdentityResult("created", account_id, normalized_id, normalized_name, display_name, message="已创建并匹配新账号")

    def identify_and_bind_task(
        self,
        task_id: str,
        trainer_id: str,
        trainer_name: str,
        *,
        confirm_mismatch: bool = False,
    ) -> tuple[AccountIdentityResult, MultiRoundTask | None]:
        task = self.tasks.get(task_id)
        if task is None:
            raise KeyError(task_id)
        result = self.identify_account(trainer_id, trainer_name, confirm_mismatch=confirm_mismatch)
        if result.account_id and result.status in {"matched", "created"}:
            task.account_id = result.account_id
            self.tasks.save(task)
            self.set_current_account(result.account_id)
            self.event_log.write("task.account_bound", "任务已绑定识别到的账号", task_id=task_id, account_id=result.account_id)
        return result, task

    def identify_and_register_account(
        self,
        trainer_id: str,
        trainer_name: str,
        *,
        confirm_mismatch: bool = False,
    ) -> AccountIdentityResult:
        result = self.identify_account(trainer_id, trainer_name, confirm_mismatch=confirm_mismatch)
        if result.account_id and result.status in {"matched", "created"}:
            self.set_current_account(result.account_id)
            self.event_log.write("account.registered", "当前账号已登记", account_id=result.account_id, trainer_id=result.trainer_id)
        return result

    def save_task(self, task: MultiRoundTask) -> None:
        if not task.task_id:
            task.task_id = f"task_{uuid.uuid4().hex[:16]}"
        self.tasks.save(task)
        self.event_log.write("task.saved", "已保存多轮任务", task_id=task.task_id)

    def start_task(self, task_id: str) -> PreflightResult:
        task = self.tasks.get(task_id)
        if task is None:
            raise KeyError(task_id)
        result = self.preflight(task)
        if not result.ok:
            return result
        settings = self.settings()
        settings.active_task_id = task.task_id
        self.save_settings(settings)
        with self._task_control_lock:
            previous = self._task_control
            if previous is not None and not previous.terminal:
                previous.request_stop("新任务启动")
                self._last_task_control = previous.finish("stopped", "新任务启动").as_dict()
            control = ExecutionControl(f"task:{task.task_id}")
            self._task_control = control
            self._task_control_task_id = task.task_id
            self._last_task_control = control.snapshot().as_dict()
        self.event_log.write("task.control.started", "育成任务进入可暂停/停止状态", task_id=task.task_id)
        self.event_log.write(
            "task.preparation_plan",
            "已生成育成准备跳过计划",
            task_id=task.task_id,
            plan=self.training_preparation_plan(task),
        )
        self.event_log.write(
            "task.started",
            "任务已启动，等待运行状态页确认账号",
            task_id=task.task_id,
            account_status="bound" if task.account_id else "pending_identification",
        )
        return result

    def active_task(self) -> MultiRoundTask | None:
        task_id = self.settings().active_task_id
        return self.tasks.get(task_id) if task_id else None

    def current_account(self) -> dict | None:
        settings = self.settings()
        accounts = self.accounts.list()
        if settings.current_account_id:
            account = next((item for item in accounts if item["account_id"] == settings.current_account_id), None)
            if account:
                return account
        if len(accounts) == 1:
            return accounts[0]
        return None

    def set_current_account(self, account_id: str) -> None:
        if not self._account_exists(account_id):
            raise ValueError("账号不存在")
        settings = self.settings()
        settings.current_account_id = account_id
        self.save_settings(settings)

    def account_profile_reader(self):
        from uma_assistant.recognition.llm import VisionLlmClient
        from uma_assistant.recognition.profile import ProfileOcrReader, VisionProfileInterpreter
        from uma_assistant.recognition.windows_ocr import WindowsOcrEngine

        settings = self.settings()
        interpreter = None
        if settings.llm_scan_enabled and settings.llm_use_account_identify:
            interpreter = VisionProfileInterpreter(
                self.create_llm_client(purpose="account_identify")
            )
        return ProfileOcrReader(WindowsOcrEngine(), interpreter)

    def open_profile_and_read(self):
        from uma_assistant.workflows.account_identification import AccountIdentificationWorkflow

        settings = self.settings()
        display_mode = normalize_display_mode(settings.display_mode)
        backend, _device = self.connect_startup_backend()
        geometry = backend.get_viewport_geometry()
        mismatch = viewport_mode_mismatch(display_mode, geometry.width, geometry.height)
        if mismatch:
            raise ValueError(mismatch)
        pack = self.ui_pack(display_mode)
        if display_mode == "portrait" and pack is None:
            raise ValueError("竖屏模式缺少已标定的竖屏 UI 素材包，已取消资料页自动点击")
        fallback = (0.79, 0.145)
        if pack is not None and ("home.profile_button" in pack.points or display_mode != "portrait"):
            profile_point = NormalizedPoint(*pack.point("home.profile_button", fallback))
        elif display_mode == "portrait":
            raise ValueError("竖屏 UI 素材包缺少点位：home.profile_button")
        else:
            profile_point = NormalizedPoint(*fallback)
        task = self.active_task()
        executor = GameClickExecutor(
            backend,
            self.paths.screenshots_dir,
            event_log=self.event_log,
            task_id=task.task_id if task else "",
            settle_seconds=0.25,
        )
        workflow = AccountIdentificationWorkflow(
            self.account_profile_reader(),
            click_executor=executor,
            profile_button=profile_point,
        )
        try:
            return workflow.read_current_or_open_profile(backend, self.paths.screenshots_dir)
        finally:
            executor.restore_window_position()

    def save_llm_api_key(self, api_key: str) -> None:
        self.secret_store.set("llm_api_key", api_key.strip())
        self.event_log.write("llm.key_saved", "已保存或清除模型 API Key", saved=bool(api_key.strip()))

    def llm_api_key(self) -> str:
        try:
            return self.secret_store.get("llm_api_key")
        except Exception:
            return ""

    def create_llm_client(self, *, purpose: str = "scan"):
        from uma_assistant.recognition.llm import VisionLlmClient

        settings = self.settings()
        return VisionLlmClient(
            base_url=settings.llm_base_url,
            model=settings.llm_model,
            api_key_env=settings.llm_api_key_env,
            timeout_seconds=settings.llm_timeout_seconds,
            api_key=self.llm_api_key(),
            usage_callback=lambda item: self.llm_usage.record(**item),
            trace_callback=lambda item: self.event_log.write("llm.trace", "视觉模型调用记录", **item),
            purpose=purpose,
            provider=settings.llm_provider,
        )

    def test_llm_connection(self) -> list[str]:
        return self.create_llm_client(purpose="connection_test").test_connection()

    def add_stamina_item(self, item: StaminaItemStock) -> None:
        self.stamina_inventory.upsert(item)

    def _account_exists(self, account_id: str) -> bool:
        return any(item["account_id"] == account_id for item in self.accounts.list())

    def preview_account_library(self, account_id: str, path: str | Path) -> dict[str, Any]:
        if not self._account_exists(account_id):
            raise ValueError("账号不存在")
        package = load_account_library_package(path, account_id)
        return {
            "package_version": package.package_version,
            "incoming": package.counts(),
            "existing": {
                "characters": len(self.account_library.list_characters(account_id)),
                "support_cards": len(self.account_library.list_support_cards(account_id)),
                "hall_of_fame": len(self.account_library.list_hall_of_fame(account_id)),
                "race_definitions": len(self.races.list_definitions()),
                "race_schedules": len(self.races.list_schedules()),
            },
        }

    def import_account_library(self, account_id: str, path: str | Path, *, confirm: bool = False) -> dict[str, Any]:
        if not self._account_exists(account_id):
            raise ValueError("账号不存在")
        package = load_account_library_package(path, account_id)
        if not confirm:
            raise ValueError("账号资料包必须先预览并确认导入")
        for item in package.characters:
            self.account_library.upsert_character(item)
        for item in package.support_cards:
            display_name, rarity, card_type = self.canonicalize_support_card_fields(
                item.display_name,
                item.rarity,
                item.card_type,
            )
            item.display_name = display_name
            item.rarity = rarity
            item.card_type = card_type
            self.account_library.upsert_support_card(item)
        for item in package.hall_of_fame:
            self.account_library.upsert_hall_of_fame(item)
        for race in package.race_definitions:
            self.races.upsert_definition(race)
        for schedule in package.race_schedules:
            self.races.save_schedule(schedule)
        report = {"account_id": account_id, "package_version": package.package_version, **package.counts()}
        self.event_log.write("account_library.imported", "账号资料包已导入", **report)
        return report

    def scan_account_library(self, scan_type: str, account_id: str) -> ScanResult:
        supported_types = {"characters", "support_cards", "hall_of_fame", "race_schedule"}
        if scan_type not in supported_types:
            raise ValueError(f"不支持的账号资料扫描类型：{scan_type}")
        if not self._account_exists(account_id):
            raise ValueError("账号不存在")
        settings = self.settings()
        errors: list[str] = []
        if not settings.startup_backend_id:
            errors.append("未配置启动平台")
        else:
            descriptor = self.registry.get(settings.startup_backend_id).descriptor
            if descriptor.backend_status is not BackendStatus.AVAILABLE:
                errors.append(f"{descriptor.display_name} 接口待接入")
        if not settings.startup_device_id:
            errors.append("未选择启动设备")
        scanner = self.library_scanners.get(scan_type)
        if scanner is None:
            if settings.llm_scan_enabled and settings.llm_use_library_scan:
                errors.append("该页面扫描导航适配器尚未标定；视觉大模型只负责低置信度页面解析，不能替代翻页、滚动和确认流程")
            else:
                errors.append("该页面扫描适配器与识别模板尚未标定，且未启用视觉大模型辅助扫描")
        if errors:
            result = ScanResult(scan_type, "paused", "扫描已暂停，未执行任何游戏点击", errors)
        else:
            value = scanner(account_id=account_id, backend_id=settings.startup_backend_id, device_id=settings.startup_device_id)
            result = value if isinstance(value, ScanResult) else ScanResult(scan_type, "completed", "扫描完成")
        self.event_log.write(
            "account_library.scan",
            result.message,
            account_id=account_id,
            scan_type=scan_type,
            status=result.status,
            errors=result.errors,
        )
        return result

    def run_inventory_scan(self, scan_type: str, account_id: str, *, max_screens: int = 30):
        from uma_assistant.recognition.inventory_scanner import InventoryScanError, VisionInventoryScanner
        from uma_assistant.recognition.windows_ocr import WindowsOcrEngine

        control = self._acquire_scan_control(scan_type)
        executor = None
        try:
            control.checkpoint("inventory_scan:start")
            if scan_type not in {"support_cards", "characters", "hall_of_fame"}:
                raise ValueError(f"不支持的库存扫描类型：{scan_type}")
            if not self._account_exists(account_id):
                raise ValueError("账号不存在")
            settings = self.settings()
            if not settings.llm_scan_enabled or not settings.llm_use_library_scan:
                raise InventoryScanError("库存扫描需要先在“助手设置 → AI 模型”中启用“资料库与库存扫描”")
            if not settings.llm_base_url or not settings.llm_model:
                raise InventoryScanError("请先配置视觉模型地址和模型名称")
            backend, _device = self.connect_startup_backend()
            display_mode = normalize_display_mode(settings.display_mode)
            geometry = backend.get_viewport_geometry()
            mismatch = viewport_mode_mismatch(display_mode, geometry.width, geometry.height)
            if mismatch:
                raise InventoryScanError(mismatch)
            pack = self.ui_pack(display_mode)
            if display_mode == "portrait" and pack is None:
                raise InventoryScanError("竖屏模式缺少已标定的竖屏 UI 素材包，已取消扫描")
            client = self.create_llm_client(purpose=f"library_scan_{scan_type}")
            effective_max_screens = 600 if scan_type == "support_cards" else max_screens
            active_task = self.active_task()
            executor = GameClickExecutor(
                backend,
                self.paths.screenshots_dir,
                event_log=self.event_log,
                task_id=active_task.task_id if active_task else "",
                settle_seconds=min(max(0.1, settings.scan_wait_seconds * 0.25), 0.5),
                control=control,
            )
            scanner = VisionInventoryScanner(
                client,
                max_screens=effective_max_screens,
                settle_seconds=settings.scan_wait_seconds,
                model_name=settings.llm_model,
                ocr_engine=WindowsOcrEngine(),
                ui_pack=pack,
                click_executor=executor,
                parse_attempts=settings.scan_parse_attempts,
                page_retries=settings.scan_page_retries,
                max_consecutive_failures=settings.scan_consecutive_failures,
                event_log=self.event_log,
                control=control,
                fingerprint_index=self.visual_fingerprint_index(),
                character_avatar_matcher=self.character_avatar_matcher() if scan_type == "characters" else None,
                display_mode=display_mode,
                max_tokens=settings.scan_max_tokens,
            )
            self.event_log.write(
                "inventory_scan.started",
                "库存只读扫描开始",
                scan_type=scan_type,
                account_id=account_id,
                display_mode=display_mode,
                max_tokens=settings.scan_max_tokens,
            )
            result = scanner.scan(scan_type, account_id, backend, self.paths.screenshots_dir)
            self.event_log.write(
                "inventory_scan.completed",
                "库存只读扫描完成",
                scan_type=scan_type,
                account_id=account_id,
                screens=result.screens,
                records=len(result.records),
                reused_existing=len(getattr(result, "reused_existing", [])),
                stopped_reason=result.stopped_reason,
                warnings=result.warnings[:10],
            )
            self._finish_scan_control(control, "completed", "扫描完成")
            return result
        except RunStopped as exc:
            self._finish_scan_control(control, "stopped", str(exc))
            self.event_log.write("inventory_scan.stopped", "库存扫描已被用户停止", scan_type=scan_type, reason=str(exc))
            raise
        except Exception as exc:
            self._finish_scan_control(control, "failed", str(exc))
            raise
        finally:
            if executor is not None:
                executor.restore_window_position()

    def run_automatic_library_scan(
        self,
        scan_type: str = "support_cards",
        *,
        max_screens: int = 600,
        expected_account_id: str | None = None,
    ):
        from uma_assistant.recognition.inventory_scanner import InventoryScanError, VisionInventoryScanner
        from uma_assistant.recognition.windows_ocr import WindowsOcrEngine
        from uma_assistant.workflows.game_navigation import GamePageNavigator, NavigationError

        if scan_type not in {"support_cards", "characters", "hall_of_fame"}:
            raise ValueError(f"不支持的自动库存扫描类型：{scan_type}")
        scan_labels = {"support_cards": "支援卡", "characters": "育成马娘", "hall_of_fame": "殿堂马娘"}
        scan_label = scan_labels[scan_type]
        control = self._acquire_scan_control(scan_type)
        executor = None
        try:
            control.checkpoint(f"{scan_type}_scan:start")
            settings = self.settings()
            requires_llm = scan_type != "characters"
            if requires_llm and (not settings.llm_scan_enabled or not settings.llm_use_library_scan):
                raise InventoryScanError("库存扫描需要先在“助手设置 → AI 模型”中启用“资料库与库存扫描”")
            if requires_llm and (not settings.llm_base_url or not settings.llm_model):
                raise InventoryScanError("请先配置视觉模型地址和模型名称")
            backend, _device = self.connect_startup_backend()
            display_mode = normalize_display_mode(settings.display_mode)
            geometry = backend.get_viewport_geometry()
            mismatch = viewport_mode_mismatch(display_mode, geometry.width, geometry.height)
            if mismatch:
                raise InventoryScanError(mismatch)
            pack = self.ui_pack(display_mode)
            if display_mode == "portrait" and pack is None:
                raise InventoryScanError("竖屏模式缺少已标定的竖屏 UI 素材包，已取消扫描")
            character_matcher = self.character_avatar_matcher() if scan_type == "characters" else None
            if scan_type == "characters" and (character_matcher is None or character_matcher.available_count <= 0):
                raise InventoryScanError(
                    "本地育成马娘头像目录不可用，请先运行 scripts/fetch_character_cards.py 下载头像"
                )
            task = self.active_task()
            executor = GameClickExecutor(
                backend,
                self.paths.screenshots_dir,
                event_log=self.event_log,
                task_id=task.task_id if task else "",
                settle_seconds=min(max(0.1, settings.scan_wait_seconds * 0.25), 0.5),
                control=control,
            )
            ocr_engine = WindowsOcrEngine()
            navigator = GamePageNavigator(
                backend,
                executor,
                ocr_engine,
                self.paths.screenshots_dir,
                ui_pack=pack,
                display_mode=display_mode,
                event_log=self.event_log,
                settle_seconds=min(max(0.3, settings.scan_wait_seconds * 0.75), 3.0),
                max_unknown_probes=settings.scan_navigation_probes,
                max_action_attempts=settings.scan_navigation_retries,
                control=control,
            )
            self.event_log.write(
                "inventory_scan.automatic_started",
                f"开始自动扫描{scan_label}：先确认账号，再导航到目标列表",
                scan_type=scan_type,
                task_id=task.task_id if task else "",
                display_mode=display_mode,
            )
            try:
                profile_page = navigator.goto_profile()
            except NavigationError as exc:
                raise InventoryScanError(f"无法自动进入游戏个人资料页：{exc}") from exc
            control.checkpoint(f"{scan_type}_scan:profile_read")
            reader = self.account_profile_reader()
            read = reader.read(profile_page.image_path)
            for attempt in range(2):
                if read.page == "profile" and read.trainer_id and read.trainer_name:
                    break
                time.sleep(0.7)
                control.checkpoint(f"{scan_type}_scan:retry_profile_read")
                try:
                    profile_page = navigator.goto_profile()
                except NavigationError as exc:
                    raise InventoryScanError(f"无法自动进入游戏个人资料页：{exc}") from exc
                read = reader.read(profile_page.image_path)
            if read.page != "profile" or not read.trainer_id:
                raise InventoryScanError("已打开个人资料页，但未能读取训练员 ID；已重试 3 次后停止")
            if not read.trainer_name:
                raise InventoryScanError("已读取训练员 ID，但昵称连续识别失败，无法安全确认当前账号")
            if task is not None:
                identity, _bound_task = self.identify_and_bind_task(task.task_id, read.trainer_id, read.trainer_name)
            else:
                identity = self.identify_and_register_account(read.trainer_id, read.trainer_name)
            if identity.status == "confirmation_required":
                raise InventoryScanError(identity.message + "；为避免账号混用，扫描已暂停")
            if identity.status not in {"matched", "created"} or not identity.account_id:
                raise InventoryScanError(identity.message or "无法确认当前账号")
            account_id = identity.account_id
            if expected_account_id and account_id != expected_account_id:
                raise InventoryScanError(
                    "当前游戏资料页确认的账号与已完成育成任务所属账号不一致，已停止自动殿堂扫描"
                )
            self.event_log.write(
                "inventory_scan.account_confirmed",
                "已通过游戏个人资料确认当前账号",
                account_id=account_id,
                trainer_id=identity.trainer_id,
                trainer_name=identity.trainer_name,
                status=identity.status,
            )
            navigation_methods = {
                "support_cards": ("goto_support_list", "支援卡一览"),
                "characters": ("goto_character_list", "育成马娘一览"),
                "hall_of_fame": ("goto_hall_list", "殿堂入り马娘一览"),
            }
            navigation_method, target_label = navigation_methods[scan_type]
            try:
                getattr(navigator, navigation_method)()
            except NavigationError as exc:
                raise InventoryScanError(f"无法自动进入{target_label}：{exc}") from exc
            self.event_log.write(
                "inventory_scan.navigation_completed",
                f"已进入{target_label}，开始扫描",
                scan_type=scan_type,
                account_id=account_id,
            )
            control.checkpoint(f"{scan_type}_scan:run")
            client = self.create_llm_client(purpose=f"library_scan_{scan_type}") if requires_llm else None
            scanner = VisionInventoryScanner(
                client,
                max_screens=max(1, int(max_screens)),
                settle_seconds=settings.scan_wait_seconds,
                model_name=settings.llm_model,
                ocr_engine=ocr_engine,
                ui_pack=pack,
                click_executor=executor,
                parse_attempts=settings.scan_parse_attempts,
                page_retries=settings.scan_page_retries,
                max_consecutive_failures=settings.scan_consecutive_failures,
                event_log=self.event_log,
                control=control,
                fingerprint_index=self.visual_fingerprint_index(),
                character_avatar_matcher=character_matcher,
                display_mode=display_mode,
                max_tokens=settings.scan_max_tokens,
            )
            result = scanner.scan(scan_type, account_id, backend, self.paths.screenshots_dir)
            self.event_log.write(
                "inventory_scan.completed",
                f"{scan_label}自动扫描结束",
                scan_type=scan_type,
                account_id=account_id,
                screens=result.screens,
                records=len(result.records),
                reused_existing=len(getattr(result, "reused_existing", [])),
                stopped_reason=result.stopped_reason,
                warnings=result.warnings[:10],
                display_mode=display_mode,
            )
            self._finish_scan_control(control, "completed", f"{scan_label}扫描完成")
            return result
        except RunStopped as exc:
            self._finish_scan_control(control, "stopped", str(exc))
            self.event_log.write(
                "inventory_scan.stopped",
                f"{scan_label}扫描已被用户停止",
                scan_type=scan_type,
                reason=str(exc),
            )
            raise
        except Exception as exc:
            self._finish_scan_control(control, "failed", str(exc))
            raise
        finally:
            if executor is not None:
                executor.restore_window_position()

    def run_automatic_support_card_scan(self, *, max_screens: int = 600):
        return self.run_automatic_library_scan("support_cards", max_screens=max_screens)

    def run_completed_training_hall_scan(self, account_id: str):
        """Scan the just-finished Uma directly on the training completion screen."""
        from uma_assistant.recognition.inventory_scanner import InventoryScanError, VisionInventoryScanner
        from uma_assistant.recognition.windows_ocr import WindowsOcrEngine

        if not self._account_exists(account_id):
            raise ValueError("账号不存在")
        control = self._acquire_scan_control("hall_of_fame")
        executor = None
        try:
            control.checkpoint("completed_hall_scan:start")
            settings = self.settings()
            if not settings.llm_scan_enabled or not settings.llm_use_library_scan:
                raise InventoryScanError("殿堂因子自动扫描需要先在“助手设置 → AI 模型”启用资料库扫描")
            if not settings.llm_base_url or not settings.llm_model:
                raise InventoryScanError("请先配置视觉模型地址和模型名称")
            backend, _device = self.connect_startup_backend()
            display_mode = normalize_display_mode(settings.display_mode)
            geometry = backend.get_viewport_geometry()
            mismatch = viewport_mode_mismatch(display_mode, geometry.width, geometry.height)
            if mismatch:
                raise InventoryScanError(mismatch)
            pack = self.ui_pack(display_mode)
            if display_mode == "portrait" and pack is None:
                raise InventoryScanError("竖屏模式缺少已标定的竖屏 UI 素材包，已取消殿堂因子扫描")
            client = self.create_llm_client(purpose="library_scan_completed_uma")
            task = self.active_task()
            executor = GameClickExecutor(
                backend,
                self.paths.screenshots_dir,
                event_log=self.event_log,
                task_id=task.task_id if task else "",
                settle_seconds=min(max(0.1, settings.scan_wait_seconds * 0.25), 0.5),
                control=control,
            )
            scanner = VisionInventoryScanner(
                client,
                max_screens=1,
                settle_seconds=max(0.3, float(settings.scan_wait_seconds)),
                model_name=settings.llm_model,
                ocr_engine=WindowsOcrEngine(),
                ui_pack=pack,
                click_executor=executor,
                parse_attempts=settings.scan_parse_attempts,
                page_retries=max(3, settings.scan_page_retries),
                max_consecutive_failures=settings.scan_consecutive_failures,
                event_log=self.event_log,
                control=control,
                fingerprint_index=self.visual_fingerprint_index(),
                display_mode=display_mode,
                max_tokens=settings.scan_max_tokens,
            )
            result = scanner.scan_completed_training_horse(account_id, backend, self.paths.screenshots_dir)
            self.event_log.write(
                "inventory_scan.completed",
                "元因子选择后的当前种马因子扫描完成",
                scan_type="hall_of_fame",
                account_id=account_id,
                screens=result.screens,
                records=len(result.records),
                stopped_reason=result.stopped_reason,
                warnings=result.warnings[:10],
                detail_source="training_meta_factor_detail",
            )
            self._finish_scan_control(control, "completed", "育成完成种马扫描完成")
            return result
        except RunStopped as exc:
            self._finish_scan_control(control, "stopped", str(exc))
            self.event_log.write("inventory_scan.stopped", "育成完成种马扫描已被用户停止", reason=str(exc))
            raise
        except Exception as exc:
            self._finish_scan_control(control, "failed", str(exc))
            raise
        finally:
            if executor is not None:
                executor.restore_window_position()

    def import_inventory_scan(self, result, *, confirm: bool = False) -> dict[str, Any]:
        if not confirm:
            raise ValueError("扫描结果必须先预览并确认导入")
        account_id = result.account_id
        if not self._account_exists(account_id):
            raise ValueError("账号不存在")
        count = 0
        if result.scan_type == "support_cards":
            for item in result.records:
                display_name, rarity, card_type = self.canonicalize_support_card_fields(
                    item["display_name"],
                    item.get("rarity", ""),
                    item.get("card_type", ""),
                )
                self.account_library.upsert_support_card(
                    OwnedSupportCard(
                        account_id=account_id,
                        card_id=item["card_id"],
                        display_name=display_name,
                        rarity=rarity,
                        card_type=card_type,
                        level=item.get("level", 0),
                        limit_break=item.get("limit_break", 0),
                        fingerprint=item.get("fingerprint", ""),
                        metadata=dict(item.get("metadata", {})),
                    )
                )
                count += 1
        elif result.scan_type == "characters":
            for item in result.records:
                self.account_library.upsert_character(
                    OwnedCharacterCard(
                        account_id=account_id,
                        item_id=item["item_id"],
                        display_name=item["display_name"],
                        rarity=item.get("rarity", ""),
                        variant=item.get("variant", ""),
                        limit_break=item.get("limit_break", 0),
                        fingerprint=item.get("fingerprint", ""),
                        metadata=dict(item.get("metadata", {})),
                    )
                )
                count += 1
        elif result.scan_type == "hall_of_fame":
            for item in result.records:
                self.account_library.upsert_hall_of_fame(
                    HallOfFameEntry(
                        account_id=account_id,
                        entry_id=item["entry_id"],
                        display_name=item["display_name"],
                        variant=item.get("variant", ""),
                        rank=item.get("rank", ""),
                        rating=item.get("rating", 0),
                        scenario=item.get("scenario", ""),
                        factors=list(item.get("factors") or []),
                        fingerprint=item.get("fingerprint", ""),
                        metadata=dict(item.get("metadata", {})),
                    )
                )
                count += 1
        else:
            raise ValueError(f"不支持的扫描类型：{result.scan_type}")
        report = {"scan_type": result.scan_type, "account_id": account_id, "imported": count, "screens": result.screens}
        if result.scan_type in {"support_cards", "characters", "hall_of_fame"}:
            self.rebuild_library_fingerprint_index(account_id)
        self.event_log.write("inventory_scan.imported", "扫描结果已导入账号库存", **report)
        return report

    def import_catalog_package(self, path: str | Path, *, confirm: bool = False):
        package: CatalogPackage = load_catalog_package(path)
        diff = self.catalog.import_package(package, confirm=confirm)
        self.event_log.write("catalog.imported", "目录数据包已导入", version=package.version, confirm=confirm)
        self._catalog_lookup_cache = None
        self._support_catalog_fuzzy_cache = None
        try:
            self.repair_support_card_labels()
        except Exception as exc:
            self.event_log.write("support_cards.label_repair_failed", "支援卡标签修正失败", error=str(exc))
        return diff

    def dashboard(self) -> dict[str, Any]:
        return {
            "accounts": len(self.accounts.list()),
            "tasks": len(self.tasks.list()),
            "pending_runs": len(self.runs.pending()),
            "catalog_version": self.catalog.active_version(),
            "catalog_counts": self.catalog.counts(),
            "data_dir": str(self.paths.root),
        }

    def export_diagnostic_bundle(self) -> Path:
        from uma_assistant.runtime.diagnostics import DiagnosticPackageBuilder

        builder = DiagnosticPackageBuilder(self.paths, self.event_log)
        target = builder.build(
            settings=self.settings(),
            dashboard=self.dashboard(),
            usage_summary=self.llm_usage.summary(),
        )
        self.event_log.write("diagnostics.exported", "已导出脱敏诊断包", path=str(target))
        return target

    def replay_page_directory(self, directory: str | Path) -> tuple[dict[str, Any], Path]:
        from uma_assistant.replay.offline import replay_page_classification

        timestamp = time.strftime("%Y%m%d-%H%M%S")
        output = self.paths.exports_dir / f"replay-pages-{timestamp}.json"
        report = replay_page_classification(directory, ui_pack=self.ui_pack(), output_path=output)
        self.event_log.write(
            "replay.pages.completed",
            "离线页面回放完成",
            directory=str(Path(directory).resolve()),
            frames=len(report["frames"]),
            report=str(output),
        )
        return report, output

    def replay_support_detail_directory(self, directory: str | Path) -> tuple[dict[str, Any], Path]:
        from uma_assistant.replay.offline import replay_support_detail_recognition

        settings = self.settings()
        if not settings.llm_base_url or not settings.llm_model:
            raise ValueError("尚未配置视觉模型地址和模型名称")
        timestamp = time.strftime("%Y%m%d-%H%M%S")
        output = self.paths.exports_dir / f"replay-support-details-{timestamp}.json"
        report = replay_support_detail_recognition(
            directory,
            self.create_llm_client(purpose="offline_support_detail_replay"),
            ui_pack=self.ui_pack(),
            display_mode=settings.display_mode,
            max_tokens=settings.scan_max_tokens,
            output_path=output,
            parse_attempts=settings.scan_parse_attempts,
        )
        self.event_log.write(
            "replay.support_details.completed",
            "离线支援卡详情回放完成",
            directory=str(Path(directory).resolve()),
            frames=report["frames"],
            parsed=report["parsed"],
            failed=report["failed"],
            report=str(output),
        )
        return report, output
