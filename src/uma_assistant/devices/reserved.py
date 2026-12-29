from __future__ import annotations

from uma_assistant.domain.enums import BackendFamily, BackendStatus, ScopeStatus
from uma_assistant.domain.models import DeviceBackendDescriptor, DeviceCapabilities, DeviceDescriptor

from .base import BackendUnavailableError, DeviceBackend


class ReservedBackend(DeviceBackend):
    """A registered but intentionally non-operational backend placeholder."""

    def __init__(self, descriptor: DeviceBackendDescriptor) -> None:
        if descriptor.backend_status is BackendStatus.AVAILABLE:
            raise ValueError("reserved backend cannot be marked available")
        self._descriptor = descriptor

    @property
    def descriptor(self) -> DeviceBackendDescriptor:
        return self._descriptor

    def _unavailable(self) -> BackendUnavailableError:
        return BackendUnavailableError(f"{self._descriptor.display_name} 后端尚未接入")

    def list_devices(self) -> list[DeviceDescriptor]:
        return []

    def connect(self, device_id: str) -> DeviceDescriptor:
        raise self._unavailable()

    def disconnect(self) -> None:
        return None

    def capture_game_viewport(self):
        raise self._unavailable()

    def get_viewport_geometry(self):
        raise self._unavailable()

    def normalize_point(self, point):
        raise self._unavailable()

    def tap(self, point):
        raise self._unavailable()

    def drag(self, start, end, duration_ms: int = 300):
        raise self._unavailable()

    def scroll(self, point, direction: str, amount: int = 1):
        raise self._unavailable()

    def long_press(self, point, duration_ms: int = 800):
        raise self._unavailable()

    def input_text(self, text: str):
        raise self._unavailable()

    def restore_and_focus(self):
        raise self._unavailable()

    def health_check(self) -> bool:
        return False


def reserved_backend_descriptor(
    backend_id: str,
    display_name: str,
    family: BackendFamily,
    transport_summary: str,
    *,
    scope_status: ScopeStatus = ScopeStatus.RESERVED,
) -> DeviceBackendDescriptor:
    return DeviceBackendDescriptor(
        backend_id=backend_id,
        display_name=display_name,
        family=family,
        scope_status=scope_status,
        backend_status=BackendStatus.RESERVED,
        transport_summary=transport_summary,
        capabilities=DeviceCapabilities(
            capture=False,
            input_tap=False,
            input_drag=False,
            input_scroll=False,
            input_long_press=False,
            text_input=False,
            restore_and_focus=False,
            reconnect=False,
            credential_autofill=False,
        ),
        implementation_version="reserved",
    )
