from __future__ import annotations

import json
import os
import subprocess
from dataclasses import dataclass, field
from pathlib import Path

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


class WindowsOcrEngine:
    def __init__(self, script_path: str | Path | None = None) -> None:
        self.script_path = Path(script_path) if script_path else bundled_windows_ocr_script()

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
        if not self.available():
            raise OcrError("Windows OCR 资源不可用")
        command = [
            "powershell.exe",
            "-NoLogo",
            "-NoProfile",
            "-ExecutionPolicy",
            "Bypass",
            "-File",
            str(self.script_path),
            "-ImagePath",
            str(Path(image_path).resolve()),
            "-Language",
            language,
        ]
        if crop:
            x, y, width, height = crop
            command.extend(["-CropX", str(x), "-CropY", str(y), "-CropWidth", str(width), "-CropHeight", str(height), "-Scale", str(scale)])
        completed = subprocess.run(command, capture_output=True, timeout=30, check=False)
        stdout = completed.stdout.decode("utf-8-sig", errors="replace").strip()
        stderr = completed.stderr.decode("utf-8", errors="replace").strip()
        if completed.returncode != 0 or not stdout:
            raise OcrError(stderr or f"Windows OCR 失败，退出码 {completed.returncode}")
        try:
            data = json.loads(stdout)
        except json.JSONDecodeError as exc:
            raise OcrError("Windows OCR 返回了无法解析的数据") from exc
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
        return OcrResult(str(data.get("language", language)), int(data.get("image_width", 0)), int(data.get("image_height", 0)), lines)
