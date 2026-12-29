from __future__ import annotations

import atexit
import json
import os
import queue
import subprocess
import threading
import time
import uuid
from collections import deque
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable

from uma_assistant.runtime.resources import bundled_windows_ocr_script


class OcrError(RuntimeError):
    pass


@dataclass(slots=True)
class OcrWord:
    text: str
    x: float
    y: float
    width: float
    height: float


@dataclass(slots=True)
class OcrLine:
    text: str
    words: list[OcrWord] = field(default_factory=list)


@dataclass(slots=True)
class OcrResult:
    language: str
    image_width: int
    image_height: int
    lines: list[OcrLine] = field(default_factory=list)


class PersistentOcrProcess:
    """Persistent PowerShell/WinRT OCR worker with stdin/stdout JSON protocol."""

    CREATE_NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)

    def __init__(
        self,
        script_path: str | Path,
        *,
        request_timeout: float = 30.0,
        process_factory: Callable[..., Any] = subprocess.Popen,
    ) -> None:
        self.script_path = Path(script_path).resolve()
        self.request_timeout = max(1.0, float(request_timeout))
        self._process_factory = process_factory
        self._lock = threading.RLock()
        self._process = None
        self._responses: queue.Queue[str | None] | None = None
        self._stderr: deque[str] = deque(maxlen=80)
        self._closed = False
        self.start_count = 0

    def _command(self) -> list[str]:
        return [
            "powershell.exe",
            "-NoLogo",
            "-NoProfile",
            "-NonInteractive",
            "-ExecutionPolicy",
            "Bypass",
            "-File",
            str(self.script_path),
            "-Server",
        ]

    @staticmethod
    def _startup_info():
        if os.name != "nt":
            return None
        info = subprocess.STARTUPINFO()
        info.dwFlags |= subprocess.STARTF_USESHOWWINDOW
        info.wShowWindow = 0
        return info

    def _start_locked(self) -> None:
        if self._closed:
            raise OcrError("Windows OCR 常驻进程已经关闭")
        responses: queue.Queue[str | None] = queue.Queue()
        stderr_lines: deque[str] = deque(maxlen=80)
        kwargs: dict[str, Any] = {
            "stdin": subprocess.PIPE,
            "stdout": subprocess.PIPE,
            "stderr": subprocess.PIPE,
            "text": True,
            "encoding": "utf-8",
            "errors": "replace",
            "bufsize": 1,
        }
        if os.name == "nt":
            kwargs["creationflags"] = self.CREATE_NO_WINDOW
            kwargs["startupinfo"] = self._startup_info()
        process = self._process_factory(self._command(), **kwargs)
        process_id = getattr(process, "pid", 0)
        self._process = process
        self._responses = responses
        self._stderr = stderr_lines
        self.start_count += 1
        self._stderr.append(f"started OCR worker pid={process_id} count={self.start_count}")

        def read_stdout() -> None:
            try:
                while True:
                    line = process.stdout.readline()
                    if line == "":
                        break
                    text = str(line).strip()
                    if text:
                        responses.put(text)
            except Exception as exc:
                stderr_lines.append(f"stdout reader failed: {exc}")
            finally:
                responses.put(None)

        def read_stderr() -> None:
            try:
                for line in iter(process.stderr.readline, ""):
                    text = str(line).strip()
                    if text:
                        stderr_lines.append(text)
            except Exception as exc:
                stderr_lines.append(f"stderr reader failed: {exc}")

        threading.Thread(target=read_stdout, name=f"uma-ocr-stdout-{process_id}", daemon=True).start()
        threading.Thread(target=read_stderr, name=f"uma-ocr-stderr-{process_id}", daemon=True).start()

    def _stop_locked(self) -> None:
        process = self._process
        self._process = None
        self._responses = None
        if process is None:
            return
        for method_name in ("terminate", "kill"):
            try:
                if process.poll() is None:
                    getattr(process, method_name)()
                    if method_name == "terminate":
                        process.wait(timeout=2)
                        break
            except Exception:
                continue
        for stream_name in ("stdin", "stdout", "stderr"):
            stream = getattr(process, stream_name, None)
            if stream is not None:
                try:
                    stream.close()
                except Exception:
                    pass

    def _ensure_started_locked(self) -> None:
        if self._process is None or self._process.poll() is not None:
            self._stop_locked()
            self._start_locked()

    def _error_detail_locked(self, fallback: str) -> str:
        tail = [line for line in list(self._stderr)[-8:] if line]
        detail = " | ".join(tail)
        process = self._process
        code = process.poll() if process is not None else None
        prefix = f"{fallback}（退出码 {code}）" if code is not None else fallback
        return f"{prefix}：{detail}" if detail else prefix

    def request(self, payload: dict[str, Any], *, timeout: float | None = None) -> dict[str, Any]:
        timeout_seconds = max(1.0, float(timeout or self.request_timeout))
        with self._lock:
            if self._closed:
                raise OcrError("Windows OCR 常驻进程已经关闭")
            last_error = "Windows OCR 请求失败"
            for transport_attempt in range(2):
                self._ensure_started_locked()
                request_id = uuid.uuid4().hex
                request = {**payload, "id": request_id}
                process = self._process
                responses = self._responses
                try:
                    assert process is not None and process.stdin is not None and responses is not None
                    process.stdin.write(json.dumps(request, ensure_ascii=False, separators=(",", ":")) + "\n")
                    process.stdin.flush()
                except Exception as exc:
                    last_error = self._error_detail_locked(f"写入 OCR 常驻进程失败：{exc}")
                    self._stop_locked()
                    if transport_attempt == 0:
                        continue
                    raise OcrError(last_error) from exc

                deadline = time.monotonic() + timeout_seconds
                while True:
                    remaining = deadline - time.monotonic()
                    if remaining <= 0:
                        last_error = self._error_detail_locked("Windows OCR 请求超时")
                        self._stop_locked()
                        break
                    try:
                        item = responses.get(timeout=remaining)
                    except queue.Empty:
                        last_error = self._error_detail_locked("Windows OCR 请求超时")
                        self._stop_locked()
                        break
                    if item is None:
                        last_error = self._error_detail_locked("Windows OCR 常驻进程意外退出")
                        self._stop_locked()
                        break
                    try:
                        data = json.loads(item.lstrip("\ufeff"))
                    except json.JSONDecodeError:
                        self._stderr.append(f"无法解析 OCR 输出：{item[:200]}")
                        continue
                    if str(data.get("id", "")) != request_id:
                        continue
                    if not data.get("ok", False):
                        raise OcrError(str(data.get("error") or "Windows OCR 请求失败"))
                    return data

                if transport_attempt == 0:
                    continue
                raise OcrError(last_error)
            raise OcrError(last_error)

    def close(self) -> None:
        with self._lock:
            self._closed = True
            self._stop_locked()


_SHARED_LOCK = threading.RLock()
_SHARED_PROCESSES: dict[str, PersistentOcrProcess] = {}


def _shared_process(script_path: Path) -> PersistentOcrProcess:
    key = str(script_path.resolve())
    with _SHARED_LOCK:
        process = _SHARED_PROCESSES.get(key)
        if process is None or process._closed:
            process = PersistentOcrProcess(script_path)
            _SHARED_PROCESSES[key] = process
        return process


def shutdown_windows_ocr_services() -> None:
    with _SHARED_LOCK:
        processes = list(_SHARED_PROCESSES.values())
        _SHARED_PROCESSES.clear()
    for process in processes:
        process.close()


atexit.register(shutdown_windows_ocr_services)


class WindowsOcrEngine:
    def __init__(
        self,
        script_path: str | Path | None = None,
        *,
        shared: bool = True,
        request_timeout: float = 30.0,
        process: PersistentOcrProcess | None = None,
    ) -> None:
        self.script_path = Path(script_path) if script_path else bundled_windows_ocr_script()
        self.request_timeout = request_timeout
        self._shared = shared
        if process is not None:
            self._process = process
        elif self.script_path is not None and shared:
            self._process = _shared_process(self.script_path)
        elif self.script_path is not None:
            self._process = PersistentOcrProcess(self.script_path, request_timeout=request_timeout)
        else:
            self._process = None

    def available(self) -> bool:
        return os.name == "nt" and self.script_path is not None and self.script_path.is_file()

    def recognize(
        self,
        image_path: str | Path,
        *,
        language: str = "ja",
        crop: tuple[int, int, int, int] | None = None,
        scale: float = 1.0,
    ) -> OcrResult:
        if not self.available() or self._process is None:
            raise OcrError("Windows OCR 资源不可用")
        payload: dict[str, Any] = {
            "image_path": str(Path(image_path).resolve()),
            "language": language,
        }
        if crop:
            x, y, width, height = crop
            payload["crop"] = [int(x), int(y), int(width), int(height)]
            payload["scale"] = float(scale)
        data = self._process.request(payload, timeout=self.request_timeout)
        lines = [
            OcrLine(
                str(line.get("text", "")),
                [
                    OcrWord(
                        str(word.get("text", "")),
                        float(word.get("x", 0)),
                        float(word.get("y", 0)),
                        float(word.get("width", 0)),
                        float(word.get("height", 0)),
                    )
                    for word in line.get("words", [])
                ],
            )
            for line in data.get("lines", [])
        ]
        return OcrResult(
            str(data.get("language", language)),
            int(data.get("image_width", 0)),
            int(data.get("image_height", 0)),
            lines,
        )

    def close(self) -> None:
        if self._process is not None and not self._shared:
            self._process.close()
