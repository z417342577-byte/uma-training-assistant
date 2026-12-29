from __future__ import annotations

import struct
from pathlib import Path


def save_bgra_bmp(path: str | Path, captured) -> Path:
    target = Path(path)
    target.parent.mkdir(parents=True, exist_ok=True)
    width, height = captured.width, captured.height
    row_bytes = width * 4
    if len(captured.data) < row_bytes * height:
        raise ValueError("截图像素数据长度不足")
    file_size = 54 + row_bytes * height
    header = struct.pack("<2sIHHI", b"BM", file_size, 0, 0, 54)
    dib = struct.pack("<IiiHHIIiiII", 40, width, height, 1, 32, 0, row_bytes * height, 0, 0, 0, 0)
    with target.open("wb") as handle:
        handle.write(header)
        handle.write(dib)
        for y in range(height - 1, -1, -1):
            handle.write(captured.data[y * captured.stride : y * captured.stride + row_bytes])
    return target
