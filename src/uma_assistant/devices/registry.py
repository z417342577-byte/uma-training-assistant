from __future__ import annotations

from collections.abc import Iterable

from uma_assistant.domain.enums import BackendFamily, BackendStatus, ScopeStatus
from uma_assistant.domain.models import DeviceBackendDescriptor

from .base import BackendUnavailableError, DeviceBackend
from .reserved import ReservedBackend, reserved_backend_descriptor
from .steam import SteamBackend


class DeviceRegistry:
    def __init__(self) -> None:
        self._backends: dict[str, DeviceBackend] = {}

    def register(self, backend: DeviceBackend) -> None:
        backend_id = backend.descriptor.backend_id
        if backend_id in self._backends:
            raise ValueError(f"backend already registered: {backend_id}")
        self._backends[backend_id] = backend

    def get(self, backend_id: str) -> DeviceBackend:
        try:
            return self._backends[backend_id]
        except KeyError as exc:
            raise BackendUnavailableError(f"未注册设备后端：{backend_id}") from exc

    def descriptors(self, include_reserved: bool = True) -> list[DeviceBackendDescriptor]:
        items = [backend.descriptor for backend in self._backends.values()]
        if not include_reserved:
            items = [item for item in items if item.backend_status is BackendStatus.AVAILABLE]
        return sorted(items, key=lambda item: (item.backend_status is not BackendStatus.AVAILABLE, item.display_name))

    def available_descriptors(self) -> list[DeviceBackendDescriptor]:
        return self.descriptors(include_reserved=False)

    def backends(self) -> Iterable[DeviceBackend]:
        return self._backends.values()


def build_default_registry() -> DeviceRegistry:
    registry = DeviceRegistry()
    registry.register(SteamBackend())
    registry.register(
        ReservedBackend(
            reserved_backend_descriptor(
                "dmm_pc",
                "Windows · DMM",
                BackendFamily.WINDOWS_CLIENT,
                "Win32 窗口捕获与键鼠输入（预留）",
            )
        )
    )
    registry.register(
        ReservedBackend(
            reserved_backend_descriptor(
                "mumu_emulator",
                "MuMu 模拟器",
                BackendFamily.ANDROID_EMULATOR,
                "模拟器实例发现、截图与触控（预留）",
            )
        )
    )
    registry.register(
        ReservedBackend(
            reserved_backend_descriptor(
                "android_scrcpy",
                "Android · scrcpy",
                BackendFamily.ANDROID_DEVICE,
                "scrcpy 虚拟屏（后续扩展）",
                scope_status=ScopeStatus.FUTURE,
            )
        )
    )
    registry.register(
        ReservedBackend(
            reserved_backend_descriptor(
                "ldplayer_emulator",
                "雷电模拟器",
                BackendFamily.ANDROID_EMULATOR,
                "雷电模拟器实例（后续扩展）",
                scope_status=ScopeStatus.FUTURE,
            )
        )
    )
    registry.register(
        ReservedBackend(
            reserved_backend_descriptor(
                "adb_capture",
                "ADB 采集",
                BackendFamily.ANDROID_DEVICE,
                "ADB 兼容通道（后续扩展）",
                scope_status=ScopeStatus.FUTURE,
            )
        )
    )
    registry.register(
        ReservedBackend(
            reserved_backend_descriptor(
                "mac_playcover_maatools",
                "Mac · PlayCover MaaTools",
                BackendFamily.MAC_WRAPPER,
                "macOS 封装后端（后续扩展）",
                scope_status=ScopeStatus.FUTURE,
            )
        )
    )
    return registry
