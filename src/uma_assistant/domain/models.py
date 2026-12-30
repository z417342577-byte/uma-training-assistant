from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Any

from .enums import (
    BackendFamily,
    BackendStatus,
    DeviceKind,
    GameDisplayMode,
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
    display_mode: str = ""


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
class TrainerAbilityRule:
    ability_id: str
    display_name: str = ""
    required_points: int = 0
    valid_minutes: int = 12


@dataclass(slots=True)
class TrainerAbilityAutoPreset:
    preset_id: str
    account_id: str
    name: str
    enabled: bool = False
    selected_abilities: list[TrainerAbilityRule] = field(default_factory=list)
    duration_minutes: int = 60
    required_total_points: int = 0
    insufficient_points_policy: str = "pause"
    updated_at: datetime = field(default_factory=utc_now)


@dataclass(slots=True)
class MultiRoundTask:
    task_id: str
    name: str
    account_id: str | None = None
    task_version: int = 1
    execution_target: ExecutionTarget = field(default_factory=ExecutionTarget)
    character_id: str = ""
    scenario_id: str = ""
    support_loadout_id: str = ""
    inheritance_loadout_id: str = ""
    game_inheritance_preset_ready: bool = False
    game_support_preset_ready: bool = False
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
    display_mode: str = GameDisplayMode.LANDSCAPE.value
    auto_reconnect: bool = True
    reconnect_interval_seconds: int = 5
    max_wait_seconds: int = 60
    screenshot_retention_days: int = 7
    log_retention_days: int = 7
    auto_add_completed_hall: bool = False
    active_task_id: str = ""
    current_account_id: str = ""
    llm_scan_enabled: bool = False
    llm_provider: str = "openai_compatible"
    llm_base_url: str = ""
    llm_model: str = ""
    llm_api_key_env: str = "UMA_ASSISTANT_LLM_API_KEY"
    llm_timeout_seconds: int = 60
    llm_use_library_scan: bool = True
    llm_use_account_identify: bool = True
    llm_use_error_analysis: bool = False
    scan_parse_attempts: int = 3
    scan_page_retries: int = 3
    scan_consecutive_failures: int = 3
    scan_navigation_probes: int = 6
    scan_navigation_retries: int = 3
    scan_wait_seconds: float = 1.2
    scan_max_tokens: int = 1600


@dataclass(slots=True)
class OwnedCharacterCard:
    account_id: str
    item_id: str
    display_name: str
    rarity: str = ""
    variant: str = ""
    limit_break: int = 0
    fingerprint: str = ""
    metadata: dict[str, Any] = field(default_factory=dict)
    updated_at: datetime = field(default_factory=utc_now)


@dataclass(slots=True)
class OwnedSupportCard:
    account_id: str
    card_id: str
    display_name: str
    rarity: str = ""
    card_type: str = ""
    level: int = 0
    limit_break: int = 0
    fingerprint: str = ""
    metadata: dict[str, Any] = field(default_factory=dict)
    updated_at: datetime = field(default_factory=utc_now)


@dataclass(slots=True)
class HallOfFameEntry:
    account_id: str
    entry_id: str
    display_name: str
    variant: str = ""
    rank: str = ""
    rating: int = 0
    scenario: str = ""
    parent_names: list[str] = field(default_factory=list)
    factors: list[dict[str, Any]] = field(default_factory=list)
    fingerprint: str = ""
    metadata: dict[str, Any] = field(default_factory=dict)
    recorded_at: datetime = field(default_factory=utc_now)


@dataclass(slots=True)
class RaceDefinition:
    race_id: str
    display_name: str
    grade: str = ""
    venue: str = ""
    surface: str = ""
    distance: int = 0
    direction: str = ""
    fan_count: int = 0
    aptitudes: list[str] = field(default_factory=list)
    metadata: dict[str, Any] = field(default_factory=dict)


@dataclass(slots=True)
class ScheduleEntry:
    career_year: int
    month: int
    half: str
    race_id: str


@dataclass(slots=True)
class RaceSchedulePreset:
    preset_id: str
    name: str
    entries: list[ScheduleEntry] = field(default_factory=list)
    game_binding_slot: int | None = None
    auto_call_required: bool = True
    fingerprint: str = ""
    metadata: dict[str, Any] = field(default_factory=dict)
    updated_at: datetime = field(default_factory=utc_now)


@dataclass(slots=True)
class SupportFormationPreset:
    preset_id: str
    account_id: str
    name: str
    own_card_ids: list[str] = field(default_factory=list)
    friend_card_id: str = ""
    fingerprint: str = ""
    metadata: dict[str, Any] = field(default_factory=dict)
    updated_at: datetime = field(default_factory=utc_now)


@dataclass(slots=True)
class InheritanceFormationPreset:
    preset_id: str
    account_id: str
    name: str
    parent_entry_ids: list[str] = field(default_factory=list)
    game_set_index: int = 1
    slot_index: int = 1
    fingerprint: str = ""
    metadata: dict[str, Any] = field(default_factory=dict)
    updated_at: datetime = field(default_factory=utc_now)


@dataclass(slots=True)
class ScanResult:
    scan_type: str
    status: str
    message: str
    errors: list[str] = field(default_factory=list)
    details: dict[str, Any] = field(default_factory=dict)
