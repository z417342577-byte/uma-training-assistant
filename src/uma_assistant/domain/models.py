from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Any

from .enums import (
    BackendFamily,
    BackendStatus,
    DeviceKind,
    NoItemPolicy,
    ScopeStatus,
    SelectionMode,
    StaminaTriggerMode,
)


def utc_now() -> datetime:
    return datetime.now(timezone.utc)


@dataclass(slots=True)
class DeviceCapabilities:
    capture: bool = True
    input_tap: bool = True
    input_drag: bool = True
    input_scroll: bool = True
    input_long_press: bool = True
    text_input: bool = True
    restore_and_focus: bool = True
    reconnect: bool = True
    credential_autofill: bool = False
    supported_resolutions: list[str] = field(default_factory=list)
    min_action_interval_ms: int = 80


@dataclass(slots=True)
class DeviceDescriptor:
    device_id: str
    backend_id: str
    display_name: str
    kind: DeviceKind
    serial_reference: str = ""
    connected: bool = False
    resolution: str = ""
    details: dict[str, Any] = field(default_factory=dict)


@dataclass(slots=True)
class DeviceBackendDescriptor:
    backend_id: str
    display_name: str
    family: BackendFamily
    scope_status: ScopeStatus
    backend_status: BackendStatus
    transport_summary: str
    supported_device_kinds: list[DeviceKind] = field(default_factory=list)
    capabilities: DeviceCapabilities = field(default_factory=DeviceCapabilities)
    implementation_version: str = "0.1.0"


@dataclass(slots=True)
class DeviceProfile:
    device_id: str
    backend_id: str
    display_name: str
    viewport_profile_id: str = "default"
    instance_reference: str = ""
    transport_preference: str = ""
    resolution: str = ""
    dpi: int | None = None
    orientation: str = "landscape"
    input_timing_profile: str = "default"
    enabled_for_tasks: bool = True
    metadata: dict[str, Any] = field(default_factory=dict)


@dataclass(slots=True)
class ExecutionTarget:
    selection_mode: SelectionMode = SelectionMode.FOLLOW_STARTUP
    backend_id: str = ""
    backend_display_name_snapshot: str = ""
    device_id: str = ""
    device_display_name_snapshot: str = ""
    device_profile_id: str = ""
    device_profile_version: int = 1
    viewport_profile_id: str = ""


@dataclass(slots=True)
class StaminaItemRule:
    item_id: str
    display_name_snapshot: str = ""
    icon_fingerprint: str = ""
    priority: int = 100
    max_per_use: int = 1


@dataclass(slots=True)
class StaminaRecoveryPreset:
    enabled: bool = False
    trigger_mode: StaminaTriggerMode = StaminaTriggerMode.EXPLICIT_SHORTAGE
    stamina_threshold: int | None = None
    items: list[StaminaItemRule] = field(default_factory=list)
    per_round_limit: int = 1
    per_batch_limit: int = 5
    minimum_stock_keep: int = 0
    allow_temporarily_stop_auto: bool = False
    no_item_policy: NoItemPolicy = NoItemPolicy.PAUSE


@dataclass(slots=True)
class MultiRoundTask:
    task_id: str
    name: str
    account_id: str
    task_version: int = 1
    execution_target: ExecutionTarget = field(default_factory=ExecutionTarget)
    character_id: str = ""
    scenario_id: str = ""
    support_loadout_id: str = ""
    inheritance_loadout_id: str = ""
    game_inheritance_preset_ready: bool = False
    game_auto_setting_ready: bool = False
    race_schedule_preset_id: str = ""
    trainer_ability_preset_id: str = ""
    stamina_recovery_preset: StaminaRecoveryPreset = field(default_factory=StaminaRecoveryPreset)
    alarm_skill_preset_id: str = ""
    ending_skill_preset_id: str = ""
    inheritance_factor_preset_id: str = ""
    max_alarm_per_run: int = 5
    alarm_failure_policy: str = "pause"
    max_rounds: int = 1
    stop_on_target: bool = True
    created_at: datetime = field(default_factory=utc_now)
    updated_at: datetime = field(default_factory=utc_now)


@dataclass(slots=True)
class StaminaItemStock:
    account_id: str
    item_id: str
    display_name: str
    quantity: int
    icon_fingerprint: str = ""
    effect: str = ""
    expires_at: datetime | None = None
    last_checked_at: datetime = field(default_factory=utc_now)


@dataclass(slots=True)
class AssistantSettings:
    startup_backend_id: str = "steam_pc"
    startup_device_id: str = ""
    auto_reconnect: bool = True
    reconnect_interval_seconds: int = 5
    max_wait_seconds: int = 60
    screenshot_retention_days: int = 7
    log_retention_days: int = 7
