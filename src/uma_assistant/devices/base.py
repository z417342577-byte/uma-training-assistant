from __future__ import annotations

from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Any

from uma_assistant.domain.models import (
    DeviceBackendDescriptor,
    DeviceCapabilities,
    DeviceDescriptor,
)


class DeviceBackendError(RuntimeError):
    """Base error raised by a device backend."""


class DeviceNotConnectedError(DeviceBackendError):
    pass


class BackendUnavailableError(DeviceBackendError):
    pass


class UnsupportedCapabilityError(DeviceBackendError):
    pass


@dataclass(slots=True)
class NormalizedPoint:
    x: float
    y: float

    def clamped(self) -> "NormalizedPoint":
        return NormalizedPoint(min(max(self.x, 0.0), 1.0), min(max(self.y, 0.0), 1.0))


@dataclass(slots=True)
class ViewportGeometry:
    width: int
    height: int
    offset_x: int = 0
    offset_y: int = 0
    dpi_scale: float = 1.0


@dataclass(slots=True)
class CapturedViewport:
    width: int
    height: int
    stride: int
    pixel_format: str
    data: bytes
    captured_at: datetime = field(default_factory=lambda: datetime.now(timezone.utc))
    metadata: dict[str, Any] = field(default_factory=dict)


class DeviceBackend(ABC):
    @property
    @abstractmethod
    def descriptor(self) -> DeviceBackendDescriptor:
        raise NotImplementedError

    @property
    def capabilities(self) -> DeviceCapabilities:
        return self.descriptor.capabilities

    @abstractmethod
    def list_devices(self) -> list[DeviceDescriptor]:
        raise NotImplementedError

    @abstractmethod
    def connect(self, device_id: str) -> DeviceDescriptor:
        raise NotImplementedError

    @abstractmethod
    def disconnect(self) -> None:
        raise NotImplementedError

    @abstractmethod
    def capture_game_viewport(self) -> CapturedViewport:
        raise NotImplementedError

    @abstractmethod
    def get_viewport_geometry(self) -> ViewportGeometry:
        raise NotImplementedError

    @abstractmethod
    def normalize_point(self, point: NormalizedPoint) -> tuple[int, int]:
        raise NotImplementedError

    @abstractmethod
    def tap(self, point: NormalizedPoint) -> None:
        raise NotImplementedError

    def double_tap(self, point: NormalizedPoint) -> None:
        self.tap(point)
        self.tap(point)

    @abstractmethod
    def drag(self, start: NormalizedPoint, end: NormalizedPoint, duration_ms: int = 300) -> None:
        raise NotImplementedError

    @abstractmethod
    def scroll(self, point: NormalizedPoint, direction: str, amount: int = 1) -> None:
        raise NotImplementedError

    @abstractmethod
    def long_press(self, point: NormalizedPoint, duration_ms: int = 800) -> None:
        raise NotImplementedError

    @abstractmethod
    def input_text(self, text: str) -> None:
        raise NotImplementedError

    @abstractmethod
    def restore_and_focus(self) -> None:
        raise NotImplementedError

    @abstractmethod
    def health_check(self) -> bool:
        raise NotImplementedError

    def reconnect(self) -> DeviceDescriptor:
        self.disconnect()
        devices = self.list_devices()
        if not devices:
            raise DeviceNotConnectedError("没有发现可重连的设备")
        return self.connect(devices[0].device_id)
